"""The Poster store: S3 through boto3, in one thin client of ours (3.18, low-level 5; 10-07).

The only way a service or a task reaches the store. boto3 is synchronous: the API calls it in the
thread pool, the cleanup job's worker directly. What is set here, read in scratch run S1 against
SeaweedFS 4.55 and in botocore 1.44.7's source (27 Nov):

- Our timeouts, and botocore's standard retry mode with 3 tries in all, the only retry layer
  (putting or deleting a key is safe to repeat). `total_max_attempts` counts every try;
  `max_attempts` counts only the retries, and 3 there made 4 tries in the scratch run.
- A put sends `Expect: 100-continue` and botocore waits a fixed 1 s for the answer before it sends
  the body, so a put try on a hung store lasts 1 s plus the read timeout.
- Path-style addresses for the local store, S3's own host names for AWS.
- A refused or hung store, or a 5xx after the tries, is `PostersUnavailable`. Any other S3 error
  (a missing bucket, a refused key) is our bug and leaves as it is, a 500.
"""

import asyncio
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

import boto3
import structlog
from botocore.config import Config
from botocore.exceptions import ClientError, HTTPClientError
from botocore.exceptions import ConnectionError as BotoConnectionError

from src.core import telemetry
from src.shows import models as shows_models

if TYPE_CHECKING:
    from types_boto3_s3 import S3Client

log = structlog.get_logger(__name__)

# Low-level 5: three tries, the first included.
TRIES = 3


@dataclass(frozen=True)
class StoredFile:
    key: str
    last_modified: datetime


class PosterStore:
    def __init__(self, settings: shows_models.ShowsSettings) -> None:
        self.bucket = settings.posters_bucket
        self.public_base_url = str(settings.posters_public_base_url).rstrip("/")
        # One re-encode at a time in this process: one 25-million-pixel picture takes up to
        # 234 MB (measured, 10-08) on a 2 GB server (3.25), and 40 threads could run at once.
        self.encoding = asyncio.Semaphore(1)
        # Pydantic writes a URL with a trailing slash; boto3 joins paths to it.
        endpoint = (
            str(settings.posters_endpoint_url).rstrip("/")
            if settings.posters_endpoint_url
            else None
        )
        secret = settings.posters_secret_access_key
        self.static_key = settings.posters_access_key_id is not None
        # A session of its own: boto3's default session is shared by the whole process and is not
        # safe to build clients from in several threads. The client itself is (boto3 docs).
        self.s3: S3Client = boto3.session.Session().client(
            "s3",
            region_name=settings.posters_region,
            endpoint_url=endpoint,
            aws_access_key_id=settings.posters_access_key_id,
            aws_secret_access_key=secret.get_secret_value() if secret else None,
            config=Config(
                connect_timeout=settings.posters_connect_timeout_seconds,
                read_timeout=settings.posters_read_timeout_seconds,
                retries={"mode": "standard", "total_max_attempts": TRIES},
                s3={"addressing_style": "path" if endpoint else "virtual"},
            ),
        )

    def url(self, key: str) -> str:
        """Where a browser loads the file from (never signed: Posters are public, ADR 0011)."""
        return f"{self.public_base_url}/{key}"

    def close(self) -> None:
        """Closes the client's pooled connections (the process is stopping)."""
        self.s3.close()

    def put(self, key: str, body: bytes, *, content_type: str, cache_control: str) -> None:
        with self._call("PutObject"):
            self.s3.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=body,
                ContentType=content_type,
                CacheControl=cache_control,
            )

    def delete(self, keys: Sequence[str]) -> None:
        """Delete up to 1,000 keys (S3's limit for one request); a key that is not there is not an
        error. S3 refuses a request with no key, so none is sent."""
        if not keys:
            return
        with self._call("DeleteObjects"):
            answer = self.s3.delete_objects(
                Bucket=self.bucket,
                Delete={"Objects": [{"Key": key} for key in keys], "Quiet": True},
            )
            # The request can succeed while some keys fail (S3 reports them one by one); the
            # files stay, and the weekly cleanup meets them again.
            if failed := answer.get("Errors"):
                codes = sorted({item.get("Code", "") for item in failed})
                raise shows_models.PostersUnavailable(f"{len(failed)} not deleted: {codes}")

    def pages(self, prefix: str) -> Iterator[list[StoredFile]]:
        """The files under `prefix`, one list per page of S3's answer (at most 1,000 each). The
        loop is written out, not botocore's paginator, so each page is exactly one counted call."""
        token: str | None = None
        while True:
            with self._call("ListObjectsV2"):
                page = (
                    self.s3.list_objects_v2(
                        Bucket=self.bucket, Prefix=prefix, ContinuationToken=token
                    )
                    if token
                    else self.s3.list_objects_v2(Bucket=self.bucket, Prefix=prefix)
                )
            yield [
                StoredFile(key=item["Key"], last_modified=item["LastModified"])
                for item in page.get("Contents", [])
            ]
            if not page.get("IsTruncated"):
                return
            token = page["NextContinuationToken"]

    @contextmanager
    def _call(self, operation: str) -> Iterator[None]:
        """One point of the outside call metric and one log line per S3 call, its tries included
        (low-level 7); the span is botocore's instrumentation's."""
        outcome: telemetry.CallOutcome = "error"
        started = time.perf_counter()
        try:
            yield
            outcome = "ok"
        except (BotoConnectionError, HTTPClientError) as error:
            # Refused, unreachable, a connect or read timeout, a connection closed midway. The
            # type's name only: its text holds the address.
            outcome = "unavailable"
            raise shows_models.PostersUnavailable(type(error).__name__) from error
        except ClientError as error:
            status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
            if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
                outcome = "unavailable"
                code = error.response.get("Error", {}).get("Code", "")
                raise shows_models.PostersUnavailable(f"{code} {status}") from error
            raise
        except shows_models.PostersUnavailable:
            outcome = "unavailable"
            raise
        finally:
            seconds = time.perf_counter() - started
            telemetry.record_outside_call("s3", outcome, seconds)
            (log.info if outcome == "ok" else log.warning)(
                "s3_call", operation=operation, outcome=outcome, seconds=round(seconds, 3)
            )


def build_client(settings: shows_models.ShowsSettings) -> PosterStore:
    """Built once per process that reaches the store (the lifespan, a worker's pool child). It opens
    no connection until the first call."""
    return PosterStore(settings)


def log_ready(store: PosterStore) -> None:
    """The start-up line of D26, read back from the built client, never the secret."""
    # The stubs declare no attributes on botocore's Config; botocore sets them in its constructor.
    config: Any = store.s3.meta.config
    log.info(
        "poster_store_ready",
        bucket=store.bucket,
        region=store.s3.meta.region_name,
        endpoint=store.s3.meta.endpoint_url,
        credentials="static key" if store.static_key else "the server's role",
        connect_timeout_seconds=config.connect_timeout,
        read_timeout_seconds=config.read_timeout,
        tries=(config.retries or {}).get("total_max_attempts"),
    )
