"""The email client (10-01): SMTP to Mailpit, STARTTLS checked, refusals sorted (3.20, H1,
low-level 7).

Expected values come from scratch runs against Mailpit 1.34 and Python's `smtplib` (27 Nov): a
recipient refusal arrives with its code only in `.recipients`; a 4xx at login arrives as an
authentication error.
"""

import asyncio
import datetime as dt
import ipaddress
import json
import ssl
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from structlog.testing import capture_logs

from src.notifications import client as email_client
from src.notifications import emails
from src.notifications import models as notifications_models
from tests.mail_catcher import CATCHER, FAULTS, FAULTS_GROUP, Catcher, new_address
from tests.support import finished_spans, metric_points, notifications_settings

BOOKING_ID = uuid.UUID("0b0c0d0e-0000-4000-8000-000000000001")
# 13 Dec 2026, 14:00 UTC is 7:30 pm in India.
STARTS_AT = dt.datetime(2026, 12, 13, 14, 0, tzinfo=dt.UTC)
PDF = b"%PDF-1.7 a stand-in, not a real document"


def ticket(**changes: object) -> emails.TicketEmail:
    values: dict[str, object] = {
        "buyer_name": "Asha Rao",
        "show_name": "Monsoon Nights",
        "performer": "Arijit Singh",
        "venue_name": "Jawaharlal Nehru Stadium",
        "starts_at": STARTS_AT,
        "booking_id": BOOKING_ID,
        "booking_code": "K7M2QX",
        "seats": ["Gold A-12", "Gold A-13"],
        "pdf": PDF,
    }
    return emails.TicketEmail(**(values | changes))  # type: ignore[arg-type]


def client_for(catcher: Catcher, **settings: object) -> email_client.EmailClient:
    return email_client.build_client(
        notifications_settings(smtp_host=catcher.host, smtp_port=catcher.smtp_port, **settings)
    )


def test_an_email_reaches_the_catcher_as_sent() -> None:
    to = new_address()

    client_for(CATCHER).send(ticket(), to=emails.Recipient(to, "Asha Rao"))

    [message] = CATCHER.wait_for(to)
    assert message["Subject"] == "Your tickets for Monsoon Nights (K7M2QX)"
    assert message["From"] == {"Name": "Concert Tickets", "Address": "tickets@concert.example"}
    assert message["To"] == [{"Name": "Asha Rao", "Address": to}]
    assert "Sun 13 Dec 2026, 7:30 pm IST" in message["Text"]
    assert "Seats: Gold A-12, Gold A-13" in message["Text"]
    [attachment] = message["Attachments"]
    assert (attachment["FileName"], attachment["ContentType"]) == (
        "tickets-K7M2QX.pdf",
        "application/pdf",
    )
    assert CATCHER.part(message["ID"], attachment["PartID"]) == PDF


def test_the_links_are_absolute_from_the_base_url() -> None:
    to = new_address()
    client = client_for(CATCHER, public_base_url="https://tickets.example.in")

    client.send(ticket(), to=emails.Recipient(to))

    [message] = CATCHER.wait_for(to)
    booking = "https://tickets.example.in/bookings/0b0c0d0e-0000-4000-8000-000000000001"
    assert f'href="{booking}"' in message["HTML"]
    assert 'href="https://tickets.example.in/bookings"' in message["HTML"]
    assert f"Your Booking: {booking}" in message["Text"]


def test_hostile_show_and_buyer_text_is_plain_text_in_the_html() -> None:
    to = new_address()
    hostile = ticket(
        show_name='<script>alert("x")</script>',
        performer="<img src=x onerror=alert(1)>",
        buyer_name="<b>Asha</b>",
    )

    client_for(CATCHER).send(hostile, to=emails.Recipient(to))

    [message] = CATCHER.wait_for(to)
    assert "&lt;script&gt;alert(&#34;x&#34;)&lt;/script&gt;" in message["HTML"]
    assert "&lt;img src=x onerror=alert(1)&gt;" in message["HTML"]
    assert "Hi &lt;b&gt;Asha&lt;/b&gt;," in message["HTML"]
    assert "<script>" not in message["HTML"]
    assert "<img" not in message["HTML"]


def test_a_line_break_in_show_or_buyer_text_never_makes_a_header() -> None:
    to = new_address()
    broken = ticket(show_name="Monsoon\r\nBcc: someone@else.example")

    client_for(CATCHER).send(broken, to=emails.Recipient(to, "Asha\r\nBcc: x@else.example"))

    [message] = CATCHER.wait_for(to)
    assert message["Subject"] == "Your tickets for Monsoon Bcc: someone@else.example (K7M2QX)"
    assert message["Bcc"] == []
    # The headers end at the first blank line; the body may show the text as it was written.
    headers = CATCHER.raw(message["ID"]).split(b"\r\n\r\n", 1)[0]
    assert b"Subject: Your tickets for Monsoon Bcc:" in headers
    assert b"\r\nBcc:" not in headers


def test_a_cr_or_lf_in_a_header_value_is_refused() -> None:
    # Low-level 3: the library refuses it; nothing of ours. `compose` takes the subject as given.
    rendered = emails.Rendered(subject="Hello\r\nBcc: someone@else.example", text="x", html="x")
    sender = client_for(CATCHER).sender

    with pytest.raises(ValueError, match="linefeed or carriage return"):
        emails.compose(rendered, sender=sender, to=emails.Recipient(new_address()))


def _self_signed() -> tuple[bytes, bytes]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = dt.datetime.now(dt.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=1))
        .not_valid_after(now + dt.timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    return (
        certificate.public_bytes(serialization.Encoding.PEM),
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
    )


@pytest.fixture
async def untrusted_smtp(tmp_path: Path) -> AsyncIterator[tuple[int, list[str]]]:
    """An SMTP server that offers STARTTLS with a certificate nobody signed. Yields its port and
    every command it read, so a test can see that no email was handed over."""
    certificate, key = _self_signed()
    (tmp_path / "cert.pem").write_bytes(certificate)
    (tmp_path / "key.pem").write_bytes(key)
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(tmp_path / "cert.pem", tmp_path / "key.pem")
    commands: list[str] = []

    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(b"220 untrusted ESMTP\r\n")
        try:
            while line := (await reader.readline()).decode().strip():
                commands.append(line)
                verb = line.split()[0].upper()
                if verb == "EHLO":
                    writer.write(b"250-untrusted\r\n250 STARTTLS\r\n")
                elif verb == "STARTTLS":
                    writer.write(b"220 go ahead\r\n")
                    await writer.drain()
                    await writer.start_tls(context)
                else:
                    writer.write(b"250 ok\r\n")
                await writer.drain()
        except ssl.SSLError, ConnectionError:
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    async with server:
        yield server.sockets[0].getsockname()[1], commands


async def test_a_certificate_we_do_not_trust_is_refused(
    untrusted_smtp: tuple[int, list[str]],
) -> None:
    port, commands = untrusted_smtp
    client = email_client.build_client(
        notifications_settings(smtp_host="127.0.0.1", smtp_port=port, smtp_plain=False)
    )

    with pytest.raises(notifications_models.EmailUnavailable, match="SSLCertVerificationError"):
        await asyncio.to_thread(client.send, ticket(), to=emails.Recipient(new_address()))

    # The TLS start failed before a login or an address was sent.
    assert [line.split()[0] for line in commands] == ["ehlo", "STARTTLS"]


def test_a_server_without_starttls_is_refused_never_used_in_plain_text() -> None:
    to = new_address()
    # Mailpit here has no certificate, so it offers no STARTTLS.
    client = client_for(CATCHER, smtp_plain=False)

    with pytest.raises(notifications_models.EmailUnavailable, match="SMTPNotSupportedError"):
        client.send(ticket(), to=emails.Recipient(to))

    assert CATCHER.messages_to(to) == []


@pytest.mark.xdist_group(FAULTS_GROUP)
@pytest.mark.parametrize(
    ("fault", "error", "code"),
    [
        ({"recipient": 451}, notifications_models.EmailUnavailable, 451),
        ({"recipient": 550}, notifications_models.EmailRefused, 550),
        ({"sender": 421}, notifications_models.EmailUnavailable, 421),
        ({"sender": 554}, notifications_models.EmailRefused, 554),
        ({"authentication": 454}, notifications_models.EmailUnavailable, 454),
        ({"authentication": 535}, notifications_models.EmailRefused, 535),
        # The edges of the two ranges.
        ({"recipient": 400}, notifications_models.EmailUnavailable, 400),
        ({"recipient": 499}, notifications_models.EmailUnavailable, 499),
        ({"recipient": 500}, notifications_models.EmailRefused, 500),
    ],
)
def test_a_4xx_is_a_refusal_that_passes_and_a_5xx_one_that_does_not(
    fault: dict[str, int], error: type[Exception], code: int
) -> None:
    to = new_address()
    FAULTS.set_faults(**fault)
    try:
        with pytest.raises(error) as caught:
            client_for(FAULTS).send(ticket(), to=emails.Recipient(to))
    finally:
        FAULTS.set_faults()

    assert caught.value.code == code  # type: ignore[attr-defined]
    assert FAULTS.messages_to(to) == []


@pytest.mark.xdist_group(FAULTS_GROUP)
def test_the_same_email_goes_through_once_the_fault_is_gone() -> None:
    # The proof the fault catcher sends at all, so the refusals above are its faults.
    to = new_address()
    FAULTS.set_faults()

    client_for(FAULTS).send(ticket(), to=emails.Recipient(to))

    assert len(FAULTS.wait_for(to)) == 1


def test_a_closed_port_is_unavailable(closed_port: int) -> None:
    client = email_client.build_client(
        notifications_settings(smtp_host="127.0.0.1", smtp_port=closed_port)
    )

    with pytest.raises(notifications_models.EmailUnavailable, match="ConnectionRefusedError"):
        client.send(ticket(), to=emails.Recipient(new_address()))


async def test_a_server_that_never_answers_is_unavailable_after_the_timeout(
    hung_port: int,
) -> None:
    client = email_client.build_client(
        notifications_settings(smtp_host="127.0.0.1", smtp_port=hung_port, smtp_timeout_seconds=1)
    )
    started = asyncio.get_running_loop().time()

    # smtplib turns a read that timed out into "Connection unexpectedly closed: timed out".
    async with asyncio.timeout(5):
        with pytest.raises(notifications_models.EmailUnavailable, match="SMTPServerDisconnected"):
            await asyncio.to_thread(client.send, ticket(), to=emails.Recipient(new_address()))

    # The 1 s was waited for (not a closed connection at once), and it was ours, not a default.
    assert 0.9 < asyncio.get_running_loop().time() - started < 2


def test_a_send_has_one_span_one_metric_point_and_no_address() -> None:
    to = new_address()

    with capture_logs() as logs:
        client_for(CATCHER).send(ticket(), to=emails.Recipient(to, "Asha Rao"))

    [span] = [item for item in finished_spans() if item.name == "smtp send"]
    assert dict(span.attributes or {}) == {"email.kind": "ticket"}
    [point] = metric_points("concert.outside_call.duration")
    assert dict(point.attributes) == {"client": "smtp", "outcome": "ok"}
    [line] = [item for item in logs if item["event"] == "smtp_call"]
    assert (line["kind"], line["outcome"]) == ("ticket", "ok")
    assert to not in json.dumps(logs, default=str)


def test_an_unavailable_send_is_counted_as_unavailable(closed_port: int) -> None:
    client = email_client.build_client(
        notifications_settings(smtp_host="127.0.0.1", smtp_port=closed_port)
    )

    with pytest.raises(notifications_models.EmailUnavailable):
        client.send(ticket(), to=emails.Recipient(new_address()))

    [point] = metric_points("concert.outside_call.duration")
    assert dict(point.attributes) == {"client": "smtp", "outcome": "unavailable"}


@pytest.mark.xdist_group(FAULTS_GROUP)
def test_a_refused_send_is_counted_as_an_error() -> None:
    FAULTS.set_faults(recipient=550)
    try:
        with pytest.raises(notifications_models.EmailRefused):
            client_for(FAULTS).send(ticket(), to=emails.Recipient(new_address()))
    finally:
        FAULTS.set_faults()

    [point] = metric_points("concert.outside_call.duration")
    assert dict(point.attributes) == {"client": "smtp", "outcome": "error"}
