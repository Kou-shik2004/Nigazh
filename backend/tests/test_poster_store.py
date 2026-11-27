"""The Poster store's client (10-07): its settings, one boto3 client with our timeouts and its
own retries as the only layer, put, list and delete on the real local store, our typed error when
the store cannot be reached, and its span, metric point and log line (3.18, low-level 5, 6, 7).

Expected values come from scratch run S1 against SeaweedFS 4.55 with boto3 1.44.7 (27 Nov): a
refused store is `EndpointConnectionError` at once, a hung one `ReadTimeoutError`; botocore's
`max_attempts` counts retries after the first try, `total_max_attempts` every try.
"""

import asyncio
import dataclasses
import json
import time
from collections.abc import Callable
from typing import Any

import pytest
from botocore.exceptions import ClientError
from pydantic import ValidationError
from pytest_httpserver import HTTPServer
from structlog.testing import capture_logs
from types_boto3_s3 import S3Client

from src.core import config, telemetry
from src.shows import client as posters_client
from src.shows import models as shows_models
from tests.support import (
    POSTERS_BUCKET,
    PRODUCTION_READY,
    SERVICES,
    finished_spans,
    make_settings,
    metric_points,
    running,
    settings_env,
    shows_settings,
)
from tests.test_production_check import refusal

CACHE_CONTROL = "public, max-age=31536000, immutable"
PRODUCTION = PRODUCTION_READY | {
    "environment": "production",
    "use_sentry": True,
    "sentry_dsn": "https://0123456789abcdef0123456789abcdef@o1.ingest.example.invalid/42",
}
# What production asks of the Poster settings (S2): AWS itself and the server's role.
AWS_ITSELF = {
    "posters_endpoint_url": None,
    "posters_access_key_id": None,
    "posters_secret_access_key": None,
    "posters_public_base_url": "https://tickets.example.com",
}


def counting_tries(store: posters_client.PosterStore) -> list[float]:
    """The moment of every HTTP request the client sends, retries included."""
    sent: list[float] = []
    store.s3.meta.events.register("before-send.s3.*", lambda **_: sent.append(time.monotonic()))
    return sent


def put(store: posters_client.PosterStore, key: str) -> None:
    store.put(key, b"RIFF....WEBP", content_type="image/webp", cache_control=CACHE_CONTROL)


# --- settings ---------------------------------------------------------------------------------


def test_the_app_refuses_to_start_without_the_poster_bucket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in settings_env().items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("CONCERT_SHOWS_POSTERS_BUCKET")

    with pytest.raises(config.SettingsError) as caught:
        config.load_settings()

    assert [line.split(":")[0] for line in caught.value.lines] == ["CONCERT_SHOWS_POSTERS_BUCKET"]


def test_every_poster_setting_is_read_from_its_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in settings_env().items():
        monkeypatch.setenv(name, value)
    values = {
        "BUCKET": "staging-posters",
        "REGION": "eu-central-1",
        "ENDPOINT_URL": "http://store.example:9000",
        "ACCESS_KEY_ID": "staging-key",
        "SECRET_ACCESS_KEY": "staging-secret-example",
        "CONNECT_TIMEOUT_SECONDS": "0.5",
        "READ_TIMEOUT_SECONDS": "6.5",
    }
    for name, value in values.items():
        monkeypatch.setenv(f"CONCERT_SHOWS_POSTERS_{name}", value)

    shows = config.load_settings().shows

    secret = shows.posters_secret_access_key
    assert (
        shows.posters_bucket,
        shows.posters_region,
        str(shows.posters_endpoint_url),
        shows.posters_access_key_id,
        secret.get_secret_value() if secret else None,
        shows.posters_connect_timeout_seconds,
        shows.posters_read_timeout_seconds,
    ) == (
        "staging-posters",
        "eu-central-1",
        "http://store.example:9000/",
        "staging-key",
        "staging-secret-example",
        0.5,
        6.5,
    )


def test_the_defaults_are_aws_itself_in_mumbai_with_2_and_4_seconds() -> None:
    shows = shows_models.ShowsSettings.model_validate(
        {"posters_bucket": "posters", "posters_public_base_url": "https://tickets.example.com"}
    )

    assert (
        shows.posters_region,
        shows.posters_endpoint_url,
        shows.posters_access_key_id,
        shows.posters_secret_access_key,
        shows.posters_connect_timeout_seconds,
        shows.posters_read_timeout_seconds,
    ) == ("ap-south-1", None, None, None, 2.0, 4.0)


@pytest.mark.parametrize(
    "keys",
    [
        {"posters_access_key_id": "a-key", "posters_secret_access_key": None},
        {"posters_access_key_id": None, "posters_secret_access_key": "a-secret"},
    ],
)
def test_a_key_without_its_secret_is_refused(keys: dict[str, object]) -> None:
    with pytest.raises(ValidationError, match="CONCERT_SHOWS_POSTERS_ACCESS_KEY_ID"):
        shows_settings(**keys)


@pytest.mark.parametrize(("seconds", "accepted"), [(8, True), (8.01, False), (0, False)])
def test_the_read_timeout_keeps_three_tries_under_the_proxys_30_seconds(
    seconds: float, accepted: bool
) -> None:
    if accepted:
        assert (
            shows_settings(posters_read_timeout_seconds=seconds).posters_read_timeout_seconds == 8
        )
    else:
        with pytest.raises(ValidationError, match="posters_read_timeout_seconds"):
            shows_settings(posters_read_timeout_seconds=seconds)


def production_with(**shows: object) -> config.Settings:
    settings = make_settings(**PRODUCTION)
    return dataclasses.replace(settings, shows=shows_settings(**(AWS_ITSELF | shows)))


def test_production_takes_aws_itself_and_the_servers_role() -> None:
    config.check_production(production_with())


def test_production_refuses_a_local_store_and_static_keys() -> None:
    settings = production_with(
        posters_endpoint_url="http://posters-store:8333",
        posters_access_key_id="concert-dev-posters",
        # A readable stand-in, long enough that only the rule under test refuses it.
        posters_secret_access_key="example-not-a-real-posters-store-secret",  # noqa: S106
    )

    assert refusal(settings) == [
        "CONCERT_SHOWS_POSTERS_ENDPOINT_URL: production uses AWS itself; the endpoint must be "
        "empty",
        "CONCERT_SHOWS_POSTERS_ACCESS_KEY_ID: production uses the server's role; the keys must be "
        "empty",
    ]


def test_production_refuses_poster_links_over_plain_http() -> None:
    settings = production_with(posters_public_base_url="http://tickets.example.com")

    assert refusal(settings) == [
        "CONCERT_SHOWS_POSTERS_PUBLIC_BASE_URL: must be https in production"
    ]


# --- the client ---------------------------------------------------------------------------------


def test_the_client_is_built_from_every_setting() -> None:
    store = posters_client.build_client(shows_settings())

    meta = store.s3.meta
    built: Any = meta.config  # the stubs declare no attributes on botocore's Config
    assert (
        store.bucket,
        meta.region_name,
        meta.endpoint_url,
        built.connect_timeout,
        built.read_timeout,
        built.retries,
        built.s3,
    ) == (
        POSTERS_BUCKET,
        "eu-west-3",
        SERVICES.posters_store_url,
        1.5,
        3,
        {"mode": "standard", "total_max_attempts": 3},
        {"addressing_style": "path"},
    )


def test_aws_itself_is_reached_by_its_own_host_names() -> None:
    # No endpoint: boto3 builds AWS's address from the region, and the bucket goes in the host name,
    # S3's own style (path-style is only for the local store).
    store = posters_client.build_client(shows_settings(**AWS_ITSELF))

    built: Any = store.s3.meta.config
    assert store.s3.meta.endpoint_url == "https://s3.eu-west-3.amazonaws.com"
    assert built.s3 == {"addressing_style": "virtual"}


def test_the_start_up_line_reads_back_the_client_and_never_the_secret() -> None:
    store = posters_client.build_client(shows_settings())

    with capture_logs() as logs:
        posters_client.log_ready(store)

    [line] = logs
    assert {key: line[key] for key in line if key not in ("log_level",)} == {
        "event": "poster_store_ready",
        "bucket": POSTERS_BUCKET,
        "region": "eu-west-3",
        "endpoint": store.s3.meta.endpoint_url,
        "credentials": "static key",
        "connect_timeout_seconds": 1.5,
        "read_timeout_seconds": 3,
        "tries": 3,
    }
    assert SERVICES.posters_secret_access_key.get_secret_value() not in json.dumps(logs)


def test_the_start_up_line_names_the_role_when_there_are_no_keys() -> None:
    store = posters_client.build_client(shows_settings(**AWS_ITSELF))

    with capture_logs() as logs:
        posters_client.log_ready(store)

    assert logs[0]["credentials"] == "the server's role"


# --- the real store -----------------------------------------------------------------------------


def test_a_put_file_keeps_its_headers_and_is_listed_then_deleted(posters_bucket: S3Client) -> None:
    store = posters_client.build_client(shows_settings())

    put(store, "posters/a-1200.webp")

    head = posters_bucket.head_object(Bucket=POSTERS_BUCKET, Key="posters/a-1200.webp")
    assert (head["ContentType"], head["CacheControl"], head["ContentLength"]) == (
        "image/webp",
        CACHE_CONTROL,
        12,
    )
    [[stored]] = list(store.pages("posters/"))
    assert stored.key == "posters/a-1200.webp"
    assert stored.last_modified == head["LastModified"]

    store.delete(["posters/a-1200.webp"])

    assert list(store.pages("posters/")) == [[]]


def test_only_the_prefix_is_listed(posters_bucket: S3Client) -> None:
    store = posters_client.build_client(shows_settings())
    put(store, "posters/a-400.webp")
    put(store, "other/b-400.webp")

    assert [[item.key for item in page] for page in store.pages("posters/")] == [
        ["posters/a-400.webp"]
    ]


def test_more_files_than_one_page_are_all_reached(posters_bucket: S3Client) -> None:
    # S3 answers at most 1,000 keys a page; 1,001 make a second page (scratch run S1: [1000, 1]).
    keys = [f"posters/{number:04d}-400.webp" for number in range(1001)]
    for key in keys:
        posters_bucket.put_object(Bucket=POSTERS_BUCKET, Key=key, Body=b"x")
    store = posters_client.build_client(shows_settings())

    pages = list(store.pages("posters/"))

    assert [len(page) for page in pages] == [1000, 1]
    assert sorted(item.key for page in pages for item in page) == keys


def test_deleting_a_file_that_is_not_there_is_not_an_error(posters_bucket: S3Client) -> None:
    store = posters_client.build_client(shows_settings())

    store.delete(["posters/never-stored-1200.webp"])


def test_a_refused_key_is_our_bug_not_an_unavailable_store(posters_bucket: S3Client) -> None:
    # A 4xx from the store. Not a missing bucket: SeaweedFS makes one on a put with an admin key,
    # where AWS answers NoSuchBucket (scratch run, 27 Nov); a wrong secret is refused by both.
    store = posters_client.build_client(
        shows_settings(posters_secret_access_key="example-wrong-posters-secret")  # noqa: S106
    )

    with pytest.raises(ClientError, match="SignatureDoesNotMatch"):
        put(store, "posters/a-1200.webp")

    [point] = metric_points("concert.outside_call.duration")
    assert dict(point.attributes) == {"client": "s3", "outcome": "error"}


# --- an unreachable store -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "call",
    [
        lambda store: put(store, "posters/a-1200.webp"),
        lambda store: store.delete(["posters/a-1200.webp"]),
        lambda store: list(store.pages("posters/")),
    ],
    ids=["put", "delete", "list"],
)
def test_a_refused_store_is_unavailable_after_three_tries(
    closed_port: int, call: Callable[[posters_client.PosterStore], object]
) -> None:
    store = posters_client.build_client(
        shows_settings(posters_endpoint_url=f"http://127.0.0.1:{closed_port}")
    )
    tries = counting_tries(store)

    with pytest.raises(shows_models.PostersUnavailable, match="EndpointConnectionError"):
        call(store)

    assert len(tries) == 3


async def test_a_store_that_never_answers_is_unavailable_after_three_tries(hung_port: int) -> None:
    store = posters_client.build_client(
        shows_settings(
            posters_endpoint_url=f"http://127.0.0.1:{hung_port}", posters_read_timeout_seconds=0.5
        )
    )
    tries = counting_tries(store)
    started = time.monotonic()

    async with asyncio.timeout(10):
        with pytest.raises(shows_models.PostersUnavailable, match="ReadTimeoutError"):
            await asyncio.to_thread(put, store, "posters/a-1200.webp")

    # Each put try waits botocore's fixed 1 s for "100 Continue", then the 0.5 s read; at most
    # 0.15 s of backoff in all (standard mode after a timeout). 3 tries: 4.5 s; 2 would be 3 s, 4
    # would be 6 s (scratch run on a hung port, 27 Nov: 4.57 s).
    assert len(tries) == 3
    assert 4.4 < time.monotonic() - started < 5


def test_a_5xx_after_the_retries_is_unavailable(httpserver: HTTPServer) -> None:
    error = (
        "<?xml version='1.0' encoding='UTF-8'?><Error><Code>InternalError</Code>"
        "<Message>We encountered an internal error.</Message></Error>"
    )
    httpserver.expect_request(f"/{POSTERS_BUCKET}/posters/a-1200.webp").respond_with_data(
        error, status=500, content_type="application/xml"
    )
    store = posters_client.build_client(
        shows_settings(posters_endpoint_url=httpserver.url_for("/").rstrip("/"))
    )

    with pytest.raises(shows_models.PostersUnavailable, match="InternalError"):
        put(store, "posters/a-1200.webp")

    assert len(httpserver.log) == 3
    [point] = metric_points("concert.outside_call.duration")
    assert dict(point.attributes) == {"client": "s3", "outcome": "unavailable"}


def test_a_delete_with_keys_s3_could_not_delete_is_unavailable(httpserver: HTTPServer) -> None:
    # S3 answers 200 and reports each key it could not delete (its DeleteObjects reference).
    answer = (
        "<?xml version='1.0' encoding='UTF-8'?>"
        "<DeleteResult xmlns='http://s3.amazonaws.com/doc/2006-03-01/'>"
        "<Error><Key>posters/a-1200.webp</Key><Code>InternalError</Code>"
        "<Message>We encountered an internal error.</Message></Error></DeleteResult>"
    )
    httpserver.expect_request(f"/{POSTERS_BUCKET}", method="POST").respond_with_data(
        answer, content_type="application/xml"
    )
    store = posters_client.build_client(
        shows_settings(posters_endpoint_url=httpserver.url_for("/").rstrip("/"))
    )

    with pytest.raises(
        shows_models.PostersUnavailable, match=r"1 not deleted: \['InternalError'\]"
    ):
        store.delete(["posters/a-1200.webp", "posters/a-400.webp"])

    [point] = metric_points("concert.outside_call.duration")
    assert dict(point.attributes) == {"client": "s3", "outcome": "unavailable"}


def test_a_delete_of_no_keys_sends_nothing(closed_port: int) -> None:
    # S3 refuses a DeleteObjects with no key; a closed port shows that nothing was sent.
    store = posters_client.build_client(
        shows_settings(posters_endpoint_url=f"http://127.0.0.1:{closed_port}")
    )

    store.delete([])

    assert metric_points("concert.outside_call.duration") == []


# --- telemetry ----------------------------------------------------------------------------------


def test_a_call_makes_a_botocore_span_one_metric_point_and_one_line(
    posters_bucket: S3Client,
) -> None:
    telemetry.instrument()
    store = posters_client.build_client(shows_settings())

    with capture_logs() as logs:
        put(store, "posters/a-1200.webp")

    [span] = [item for item in finished_spans() if item.name == "S3.PutObject"]
    attributes = dict(span.attributes or {})
    assert (attributes["rpc.service"], attributes["rpc.method"]) == ("S3", "PutObject")
    [point] = metric_points("concert.outside_call.duration")
    assert dict(point.attributes) == {"client": "s3", "outcome": "ok"}
    [line] = [item for item in logs if item["event"] == "s3_call"]
    assert (line["operation"], line["outcome"]) == ("PutObject", "ok")


def test_an_unavailable_call_is_counted_as_unavailable(closed_port: int) -> None:
    store = posters_client.build_client(
        shows_settings(posters_endpoint_url=f"http://127.0.0.1:{closed_port}")
    )

    with pytest.raises(shows_models.PostersUnavailable):
        store.delete(["posters/a-1200.webp"])

    [point] = metric_points("concert.outside_call.duration")
    assert dict(point.attributes) == {"client": "s3", "outcome": "unavailable"}


# --- start-up and health (3.14: an outside service is never checked) -----------------------------


async def test_the_app_starts_and_is_healthy_with_the_store_down(closed_port: int) -> None:
    settings = dataclasses.replace(
        make_settings(),
        shows=shows_settings(posters_endpoint_url=f"http://127.0.0.1:{closed_port}"),
    )

    async with running(settings) as (_, client):
        response = await client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert (body["status"], sorted(body["checks"])) == (
        "ok",
        ["broker", "cache", "database", "kept"],
    )
