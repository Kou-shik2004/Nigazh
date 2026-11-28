"""`PUT /organizer/shows/{showId}/poster` and the Poster links (10-08; 3.18, low-level 2, 10 H3)."""

import asyncio
import io
import json
import struct
import subprocess
import sys
import threading
import time
import zlib
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest
from asgi_lifespan import LifespanManager
from PIL import Image, ImageOps
from types_boto3_s3 import S3Client

from src import main
from src.shows import models as shows_models
from src.shows import posters as shows_posters
from tests.assertions import assert_error
from tests.auth import assert_hidden_from_other, assert_refused, clerk_refuses_every_call
from tests.shows import add_show, add_venue, organizer, query
from tests.support import (
    POSTERS_BUCKET,
    SERVICES,
    connect_as_migrator,
    make_settings,
    serving,
)

# What `make_settings` gives the app: the store's address, the worker's bucket as the path.
LINK_BASE = f"{SERVICES.posters_store_url}/{POSTERS_BUCKET}"


def path(show_id: str) -> str:
    return f"/api/v1/organizer/shows/{show_id}/poster"


def picture(width: int = 1600, height: int = 800, format: str = "JPEG", **save: Any) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), (200, 30, 30)).save(out, format, **save)
    return out.getvalue()


async def own_show() -> tuple[str, dict[str, str]]:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, headers = await organizer()
    return await add_show(account["id"], venue_id), headers


async def upload(
    http: httpx.AsyncClient, headers: dict[str, str], show_id: str, body: bytes
) -> httpx.Response:
    return await http.put(
        path(show_id), content=body, headers=headers | {"Content-Type": "image/jpeg"}
    )


def stored(s3: S3Client) -> list[str]:
    page = s3.list_objects_v2(Bucket=POSTERS_BUCKET)
    return sorted(item["Key"] for item in page.get("Contents", []))


async def row(show_id: str) -> dict[str, Any]:
    (found,) = await query("SELECT poster_id, version FROM show WHERE id = $1::uuid", show_id)
    return found


async def test_an_upload_stores_two_files_and_the_row_names_them(posters_bucket: S3Client) -> None:
    show_id, headers = await own_show()
    async with serving(main.create_app(make_settings())) as http:
        response = await upload(http, headers, show_id, picture())

    assert response.status_code == 200, response.text
    poster_id = (await row(show_id))["poster_id"]
    assert isinstance(poster_id, UUID)
    large, small = f"posters/{poster_id}-1200.webp", f"posters/{poster_id}-400.webp"
    assert stored(posters_bucket) == sorted([large, small])
    assert response.json() == {"large": f"{LINK_BASE}/{large}", "small": f"{LINK_BASE}/{small}"}
    assert (await row(show_id))["version"] == 1
    for key, size in ((large, (1200, 600)), (small, (400, 200))):
        found = posters_bucket.get_object(Bucket=POSTERS_BUCKET, Key=key)
        assert found["ContentType"] == "image/webp"
        assert found["CacheControl"] == "public, max-age=31536000, immutable"
        image = Image.open(io.BytesIO(found["Body"].read()))
        assert (image.format, image.size) == ("WEBP", size)


async def test_a_cancelled_shows_poster_is_not_replaced(posters_bucket: S3Client) -> None:
    # A cancel is final (13-01): nothing is edited after it, the Poster included.
    show_id, headers = await own_show()
    await query("UPDATE show SET status = 'cancelled' WHERE id = $1::uuid", show_id)
    async with serving(main.create_app(make_settings())) as http:
        response = await upload(http, headers, show_id, picture())

    assert_error(response, 409, "SHOW_CANCELLED")
    assert (await row(show_id))["poster_id"] is None
    assert stored(posters_bucket) == []


MIB_5 = 5 * 1024 * 1024
NOT_A_PICTURE = [{"field": "file", "error": "must be a JPEG, PNG or WebP picture"}]
TOO_MANY_PIXELS = [{"field": "file", "error": "must be at most 25 million pixels"}]


def png_header(width: int, height: int) -> bytes:
    """A PNG that declares a size and holds no pixels: a decode of it fails, so an answer about its
    size shows the size was checked before any decode."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"\x00"))
        + chunk(b"IEND", b"")
    )


def stored_picture(s3: S3Client, key: str) -> Image.Image:
    body = s3.get_object(Bucket=POSTERS_BUCKET, Key=key)["Body"].read()
    return Image.open(io.BytesIO(body))


async def send(body: bytes, **settings: Any) -> tuple[httpx.Response, str]:
    """One upload to a Show of the caller's own; the response and the Show."""
    show_id, headers = await own_show()
    async with serving(main.create_app(make_settings(**settings))) as http:
        return await upload(http, headers, show_id, body), show_id


async def assert_nothing_kept(s3: S3Client, show_id: str) -> None:
    assert stored(s3) == []
    assert (await row(show_id))["poster_id"] is None


# What is accepted


@pytest.mark.parametrize(
    ("mode", "format"),
    [
        ("RGB", "JPEG"),
        ("CMYK", "JPEG"),
        ("RGB", "PNG"),
        ("P", "PNG"),
        ("L", "PNG"),
        ("RGB", "WEBP"),
    ],
)
async def test_a_jpeg_png_or_webp_is_accepted_by_its_content(
    posters_bucket: S3Client, mode: str, format: str
) -> None:
    out = io.BytesIO()
    Image.new(mode, (50, 20)).save(out, format)

    response, _ = await send(out.getvalue())

    assert response.status_code == 200, response.text


async def test_transparency_is_kept(posters_bucket: S3Client) -> None:
    out = io.BytesIO()
    Image.new("RGBA", (50, 20), (0, 0, 0, 0)).save(out, "PNG")

    response, _ = await send(out.getvalue())

    assert response.status_code == 200, response.text
    assert stored_picture(posters_bucket, stored(posters_bucket)[0]).mode == "RGBA"


async def test_a_phone_photo_is_turned_upright_and_loses_its_metadata(
    posters_bucket: S3Client,
) -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # "turn a quarter to show it"
    exif[0x8825] = {1: "N", 2: (12.0, 58.0, 0.0)}  # GPS
    photo = picture(300, 100, exif=exif, xmp=b"<x>home address</x>")
    assert Image.open(io.BytesIO(photo)).getexif().get_ifd(0x8825)

    response, _ = await send(photo)

    assert response.status_code == 200, response.text
    for key in stored(posters_bucket):
        found = stored_picture(posters_bucket, key)
        # Upright, and not enlarged to 400 or 1200.
        assert found.size == (100, 300)
        assert dict(found.getexif()) == {}
        assert "xmp" not in found.info


async def test_a_very_tall_picture_fits_inside_webps_side_limit(posters_bucket: S3Client) -> None:
    response, _ = await send(picture(100, 20_000, "PNG"))

    assert response.status_code == 200, response.text
    sizes = {stored_picture(posters_bucket, key).height for key in stored(posters_bucket)}
    assert sizes == {16_383}


async def large_pixel(posters_bucket: S3Client, body: bytes) -> tuple[str, Any]:
    response, _ = await send(body)
    assert response.status_code == 200, response.text
    found = stored_picture(posters_bucket, stored(posters_bucket)[0])
    return found.mode, found.convert("RGBA").getpixel((0, 0))


async def test_a_16_bit_grey_picture_keeps_its_grey(posters_bucket: S3Client) -> None:
    out = io.BytesIO()
    Image.new("I;16", (20, 20), 20_000).save(out, "PNG")

    _, pixel = await large_pixel(posters_bucket, out.getvalue())

    # 20,000 of 65,535 is 78 of 255; WebP is lossy, so a little either way.
    assert all(76 <= channel <= 80 for channel in pixel[:3]), pixel


async def test_a_see_through_colour_stays_see_through(posters_bucket: S3Client) -> None:
    out = io.BytesIO()
    Image.new("RGB", (20, 20), (0, 255, 0)).save(out, "PNG", transparency=(0, 255, 0))

    mode, pixel = await large_pixel(posters_bucket, out.getvalue())

    assert (mode, pixel[3]) == ("RGBA", 0)


def damaged_exif(changes: list[tuple[int, int]]) -> bytes:
    """A small JPEG with a rotation flag and a few bytes of its EXIF block changed (found by
    changing bytes at random, 28 Nov)."""
    exif = Image.Exif()
    exif[0x0112] = 6
    exif[0x010F] = "maker"
    exif[0x8825] = {1: "N", 2: (1.0, 2.0, 3.0)}
    out = io.BytesIO()
    Image.new("RGB", (8, 4)).save(out, "JPEG", exif=exif)
    body = bytearray(out.getvalue())
    for at, value in changes:
        body[at] = value
    return bytes(body)


@pytest.mark.parametrize(
    ("changes", "raised"),
    [
        ([(41, 7)], struct.error),
        ([(78, 123), (86, 41)], TypeError),
        ([(43, 11), (98, 96)], AttributeError),
    ],
    ids=["struct", "type", "attribute"],
)
async def test_a_damaged_exif_block_is_a_field_error_not_a_crash(
    posters_bucket: S3Client, changes: list[tuple[int, int]], raised: type[Exception]
) -> None:
    body = damaged_exif(changes)
    # The premise: Pillow opens and decodes it, and the rotation raises.
    opened = Image.open(io.BytesIO(body))
    opened.load()
    with pytest.raises(raised):
        ImageOps.exif_transpose(opened)

    response, show_id = await send(body)

    assert assert_error(response, 400, "VALIDATION_FAILED")["errors"] == NOT_A_PICTURE
    await assert_nothing_kept(posters_bucket, show_id)


async def test_uploads_are_re_encoded_one_at_a_time(
    posters_bucket: S3Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One 25-million-pixel picture takes up to 234 MB on a 2 GB server (3.25).
    running, most = 0, 0
    lock = threading.Lock()
    encode = shows_posters.encode

    def watched(data: bytes) -> dict[int, bytes]:
        nonlocal running, most
        with lock:
            running += 1
            most = max(most, running)
        time.sleep(0.2)
        with lock:
            running -= 1
        return encode(data)

    monkeypatch.setattr(shows_posters, "encode", watched)
    show_id, headers = await own_show()
    async with serving(main.create_app(make_settings())) as http:
        answers = await asyncio.gather(
            *(upload(http, headers, show_id, picture(20, 20)) for _ in range(3))
        )

    assert [answer.status_code for answer in answers] == [200, 200, 200]
    assert most == 1


# What is refused


@pytest.mark.parametrize(
    "body",
    [
        picture(10, 10, "GIF"),
        picture(10, 10, "BMP"),
        b"MZ\x90\x00renamed program",
        picture()[: len(picture()) // 2],
        b"",
        # Low-level 10 C3: the body is a picture, so account fields change nothing.
        json.dumps(
            dict.fromkeys(
                ["role", "status", "price", "version", "accountId", "ownerId", "organizerId"], "x"
            )
        ).encode(),
    ],
    ids=["gif", "bmp", "program", "cut_short", "empty", "json_fields"],
)
async def test_anything_but_a_whole_jpeg_png_or_webp_is_a_field_error(
    posters_bucket: S3Client, body: bytes
) -> None:
    response, show_id = await send(body)

    assert assert_error(response, 400, "VALIDATION_FAILED")["errors"] == NOT_A_PICTURE
    await assert_nothing_kept(posters_bucket, show_id)
    assert (await row(show_id))["version"] == 1


async def test_a_file_of_exactly_5_mib_passes(posters_bucket: S3Client) -> None:
    photo = picture(20, 20)

    response, _ = await send(photo + b"\0" * (MIB_5 - len(photo)))

    assert response.status_code == 200, response.text


async def test_a_file_one_byte_over_5_mib_is_refused(posters_bucket: S3Client) -> None:
    photo = picture(20, 20)

    response, show_id = await send(photo + b"\0" * (MIB_5 + 1 - len(photo)))

    assert_error(response, 413, "PAYLOAD_TOO_LARGE")
    await assert_nothing_kept(posters_bucket, show_id)


async def test_the_cap_stops_the_reading() -> None:
    sent = 0

    async def endless() -> AsyncIterator[bytes]:
        nonlocal sent
        for _ in range(100):
            sent += 1
            yield b"\0" * (1024 * 1024)

    with pytest.raises(shows_models.PosterRefused):
        await shows_posters.read_capped(endless())

    assert sent == 6


async def test_25_million_pixels_pass(posters_bucket: S3Client) -> None:
    response, _ = await send(picture(5000, 5000, "PNG"))

    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    ("width", "height"),
    [
        (5000, 5001),  # one row over our cap
        (10_000, 10_000),  # past the size where Pillow warns
        (20_000, 20_000),  # past the size where Pillow raises
    ],
)
async def test_too_many_pixels_are_refused_before_any_decode(
    posters_bucket: S3Client, width: int, height: int
) -> None:
    response, show_id = await send(png_header(width, height))

    assert assert_error(response, 400, "VALIDATION_FAILED")["errors"] == TOO_MANY_PIXELS
    await assert_nothing_kept(posters_bucket, show_id)


def test_pillows_bomb_warning_is_an_error_once_the_module_is_loaded() -> None:
    # H3. pytest resets the warning filters around every test, so a fresh Python, like a server.
    code = (
        "import warnings, PIL.Image, src.shows.posters\n"
        "try:\n"
        "    warnings.warn('x', PIL.Image.DecompressionBombWarning)\n"
        "except PIL.Image.DecompressionBombWarning:\n"
        "    print('error')\n"
    )

    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=30, check=True
    )

    assert done.stdout == "error\n"


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (b"not a picture", "not_a_picture"),
        (png_header(5000, 5001), "too_many_pixels"),
        (b"\0" * (MIB_5 + 1), "too_large"),
    ],
    ids=["not_a_picture", "too_many_pixels", "too_large"],
)
async def test_a_refused_file_is_a_security_event(
    posters_bucket: S3Client, capsys: pytest.CaptureFixture[str], body: bytes, reason: str
) -> None:
    response, show_id = await send(body, log_format="json")

    assert response.status_code in (400, 413)
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line[:1] == "{"]
    (event,) = [line for line in lines if line["event"] == "poster_refused"]
    assert (event["level"], event["reason"], event["show_id"]) == ("warning", reason, show_id)
    assert event["request_id"] == response.headers["X-Request-ID"]
    assert event["account_id"]


# The row and the files


async def test_a_new_upload_takes_new_names_and_leaves_the_old_files(
    posters_bucket: S3Client, capsys: pytest.CaptureFixture[str]
) -> None:
    show_id, headers = await own_show()
    async with serving(main.create_app(make_settings(log_format="json"))) as http:
        await upload(http, headers, show_id, picture())
        first = (await row(show_id))["poster_id"]
        response = await upload(http, headers, show_id, picture())

    assert response.status_code == 200, response.text
    found = await row(show_id)
    assert found["poster_id"] != first
    assert found["version"] == 1
    assert len(stored(posters_bucket)) == 4
    assert capsys.readouterr().out.count('"poster_replaced"') == 2


async def test_the_poster_can_be_replaced_after_booking_opens(posters_bucket: S3Client) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, headers = await organizer()
    # Booking opened 30 days before the start, so it is open now.
    tomorrow = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    show_id = await add_show(account["id"], venue_id, starts_at=tomorrow)
    async with serving(main.create_app(make_settings())) as http:
        response = await upload(http, headers, show_id, picture())

    assert response.status_code == 200, response.text


async def break_row_updates(when: str) -> None:
    """The real database refuses the update: at once, or only at the commit."""
    conn = await connect_as_migrator()
    try:
        await conn.execute(
            "CREATE OR REPLACE FUNCTION test_refuse() RETURNS trigger LANGUAGE plpgsql "
            "AS $$ BEGIN RAISE EXCEPTION 'refused by the test'; END $$"
        )
        await conn.execute(f"CREATE {when} FOR EACH ROW EXECUTE FUNCTION test_refuse()")
    finally:
        await conn.close()


async def mend_row_updates() -> None:
    conn = await connect_as_migrator()
    try:
        await conn.execute("DROP TRIGGER IF EXISTS test_refuse ON show")
        await conn.execute("DROP FUNCTION IF EXISTS test_refuse()")
    finally:
        await conn.close()


@pytest.mark.parametrize(
    ("when", "files_left"),
    [
        ("TRIGGER test_refuse BEFORE UPDATE ON show", 0),
        # A commit that fails may have happened all the same, so its files are left to the cleanup.
        (
            "CONSTRAINT TRIGGER test_refuse AFTER UPDATE ON show DEFERRABLE INITIALLY DEFERRED",
            2,
        ),
    ],
    ids=["update_fails", "commit_fails"],
)
async def test_a_failed_row_update_never_leaves_the_row_naming_a_missing_file(
    posters_bucket: S3Client, when: str, files_left: int
) -> None:
    show_id, headers = await own_show()
    await break_row_updates(when)
    try:
        async with serving(main.create_app(make_settings())) as http:
            response = await upload(http, headers, show_id, picture())
    finally:
        await mend_row_updates()

    assert response.status_code == 500, response.text
    assert len(stored(posters_bucket)) == files_left
    assert (await row(show_id))["poster_id"] is None


async def test_a_store_that_is_down_answers_503_and_the_show_page_still_loads(
    closed_port: int,
) -> None:
    show_id, headers = await own_show()
    settings = make_settings()
    down = settings.shows.model_copy(
        update={"posters_endpoint_url": f"http://127.0.0.1:{closed_port}"}
    )
    async with serving(main.create_app(replace(settings, shows=down))) as http:
        response = await upload(http, headers, show_id, picture())
        page = await http.get(f"/api/v1/shows/{show_id}", headers=headers)

    assert assert_error(response, 503, "POSTERS_UNAVAILABLE")["message"] == "Try again later"
    assert (await row(show_id))["poster_id"] is None
    assert page.status_code == 200, page.text


async def test_a_browser_that_leaves_while_sending_is_no_bug(posters_bucket: S3Client) -> None:
    show_id, headers = await own_show()
    app = main.create_app(make_settings())
    messages: list[dict[str, Any]] = [
        {"type": "http.request", "body": b"\xff\xd8", "more_body": True},
        {"type": "http.disconnect"},
    ]
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return messages.pop(0)

    async def send_message(message: Any) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "PUT",
        "scheme": "http",
        "path": path(show_id),
        "raw_path": path(show_id).encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"test")]
        + [(name.lower().encode(), value.encode()) for name, value in headers.items()],
        "client": ("127.0.0.1", 5000),
        "server": ("test", 80),
    }
    async with LifespanManager(app) as manager:
        await manager.app(scope, receive, send_message)

    assert sent[0]["status"] == 400
    await assert_nothing_kept(posters_bucket, show_id)


# What the logs hold


async def test_at_debug_level_the_libraries_write_no_signature_and_no_photo_data(
    posters_bucket: S3Client, capsys: pytest.CaptureFixture[str]
) -> None:
    exif = Image.Exif()
    exif[0x8825] = {1: "N", 2: (12.0, 58.0, 0.0)}

    response, _ = await send(picture(exif=exif), log_level="DEBUG", log_format="json")

    assert response.status_code == 200, response.text
    out = capsys.readouterr().out
    lines = [json.loads(line) for line in out.splitlines() if line[:1] == "{"]
    # The premise: this run did write debug lines, the upload's among them.
    assert any(line["level"] == "debug" for line in lines)
    assert any(line["event"] == "poster_replaced" for line in lines)
    noisy = {
        line["logger"] for line in lines if line["logger"].split(".")[0] in ("botocore", "PIL")
    }
    assert noisy == set()
    # botocore writes the signed headers; SeaweedFS takes the same signature as AWS.
    assert "AWS4-HMAC" not in out


# Who may upload (low-level 10 C9: one Organizer at another's Show)


async def test_another_organizers_show_is_404_and_nothing_is_read_or_stored(
    posters_bucket: S3Client,
) -> None:
    show_id, _ = await own_show()
    _, other = await organizer()
    async with serving(main.create_app(make_settings())) as http:
        # Not a picture: a 404 and not a 400 shows the owner is checked first.
        await assert_hidden_from_other(
            http,
            "PUT",
            path(show_id),
            role="organizer",
            code="SHOW_NOT_FOUND",
            content=b"not a picture",
        )
        unknown = await upload(http, other, "0b0e7a0c-0000-4000-8000-000000000000", picture())

    assert_error(unknown, 404, "SHOW_NOT_FOUND")
    await assert_nothing_kept(posters_bucket, show_id)


async def test_only_an_organizer_may_upload(posters_bucket: S3Client) -> None:
    show_id, _ = await own_show()
    async with serving(main.create_app(make_settings())) as http:
        await assert_refused(http, "PUT", path(show_id), ["buyer", "admin"], content=picture())
        anonymous = await http.put(path(show_id), content=picture())

    assert_error(anonymous, 401, "UNAUTHORIZED")
    await assert_nothing_kept(posters_bucket, show_id)


# The links Buyers read


async def test_the_show_page_and_the_list_carry_the_links(posters_bucket: S3Client) -> None:
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, headers = await organizer()
    with_poster = await add_show(account["id"], venue_id, name="First")
    without = await add_show(account["id"], venue_id, name="Second")
    async with serving(main.create_app(make_settings())) as http:
        links = (await upload(http, headers, with_poster, picture())).json()
        with clerk_refuses_every_call():
            page = await http.get(f"/api/v1/shows/{with_poster}", headers=headers)
            bare = await http.get(f"/api/v1/shows/{without}", headers=headers)
            listed = await http.get("/api/v1/shows", headers=headers)

    poster_id = (await row(with_poster))["poster_id"]
    large = f"{LINK_BASE}/posters/{poster_id}-1200.webp"
    small = f"{LINK_BASE}/posters/{poster_id}-400.webp"
    assert links == {"large": large, "small": small}
    assert page.json()["poster"] == {"large": large, "small": small}
    assert bare.json()["poster"] is None
    found = {item["id"]: item["posterUrl"] for item in listed.json()["data"]}
    assert found == {with_poster: small, without: None}
