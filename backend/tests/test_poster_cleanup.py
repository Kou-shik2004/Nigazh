"""Job 12, the weekly Poster cleanup (10-09; 3.14 job 12): a file under `posters/` that no `show`
row names and is more than a day old is deleted; nothing else is."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from celery.schedules import crontab
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError
from structlog.testing import capture_logs
from types_boto3_s3 import S3Client

from src.core import celery_app, database
from src.shows import client as posters_client
from src.shows import models as shows_models
from src.shows import posters as shows_posters
from src.shows import tasks as _shows_tasks  # noqa: F401  (binds the task, as a worker does)
from tests.shows import add_show, add_venue, organizer, query
from tests.support import (
    POSTERS_BUCKET,
    make_settings,
    metric_snapshot,
    shows_settings,
    within,
)

CLEANUP = "shows.cleanup_posters"


@pytest.fixture
def engine() -> Iterator[Engine]:
    built = database.build_sync_engine(make_settings().core)
    yield built
    built.dispose()


@pytest.fixture
def store() -> Iterator[posters_client.PosterStore]:
    built = posters_client.build_client(shows_settings())
    yield built
    built.close()


def put(s3: S3Client, *keys: str) -> None:
    for key in keys:
        s3.put_object(Bucket=POSTERS_BUCKET, Key=key, Body=b"x")


def stored(s3: S3Client) -> set[str]:
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=POSTERS_BUCKET)
    return {item["Key"] for page in pages for item in page.get("Contents", [])}


def files(poster_id: UUID) -> list[str]:
    return [f"posters/{poster_id}-1200.webp", f"posters/{poster_id}-400.webp"]


async def named_poster() -> UUID:
    """A Show whose row names a Poster."""
    venue_id = await add_venue("Palace Grounds", "Bengaluru")
    account, _ = await organizer()
    show_id = await add_show(account["id"], venue_id)
    poster_id = uuid4()
    await query("UPDATE show SET poster_id = $2 WHERE id = $1::uuid", show_id, poster_id)
    return poster_id


def in_two_days() -> datetime:
    """A time by which every file put now is more than a day old."""
    return datetime.now(UTC) + timedelta(days=2)


async def test_only_old_files_that_no_row_names_are_deleted(
    posters_bucket: S3Client, engine: Engine, store: posters_client.PosterStore
) -> None:
    named = await named_poster()
    # A replaced Poster, a half-finished upload and something that is not one of our names.
    unnamed = [*files(uuid4()), f"posters/{uuid4()}-1200.webp", "posters/notes.txt"]
    put(posters_bucket, *files(named), *unnamed, "elsewhere/keep.txt")

    shows_posters.delete_unnamed(engine, store, now=datetime.now(UTC))
    assert stored(posters_bucket) == {*files(named), *unnamed, "elsewhere/keep.txt"}

    shows_posters.delete_unnamed(engine, store, now=in_two_days())
    assert stored(posters_bucket) == {*files(named), "elsewhere/keep.txt"}


def test_a_file_exactly_a_day_old_stays_and_one_second_later_it_goes(
    posters_bucket: S3Client, engine: Engine, store: posters_client.PosterStore
) -> None:
    put(posters_bucket, f"posters/{uuid4()}-400.webp")
    [[found]] = list(store.pages("posters/"))

    shows_posters.delete_unnamed(engine, store, now=found.last_modified + timedelta(days=1))
    assert stored(posters_bucket) == {found.key}

    shows_posters.delete_unnamed(
        engine, store, now=found.last_modified + timedelta(days=1, seconds=1)
    )
    assert stored(posters_bucket) == set()


async def test_more_files_than_one_page_are_all_reached(
    posters_bucket: S3Client, engine: Engine, store: posters_client.PosterStore
) -> None:
    named = await named_poster()
    # A list page holds 1,000: with the two named files, 1,003 make a second page.
    put(posters_bucket, *files(named), *(f"posters/{uuid4()}-400.webp" for _ in range(1001)))

    with capture_logs() as logs:
        shows_posters.delete_unnamed(engine, store, now=in_two_days())

    assert stored(posters_bucket) == set(files(named))
    [done] = [line for line in logs if line["event"] == "posters_cleaned"]
    assert (done["found"], done["deleted"]) == (1003, 1001)


def test_a_run_records_when_it_ran_and_that_it_runs_weekly(
    posters_bucket: S3Client, engine: Engine, store: posters_client.PosterStore
) -> None:
    metric_snapshot()
    before = datetime.now(UTC).timestamp()

    shows_posters.delete_unnamed(engine, store, now=datetime.now(UTC))

    found = metric_snapshot()
    [ran] = [
        point
        for point in found["concert.jobs.finder_last_run_seconds"]
        if point.attributes == {"finder": "posters"}
    ]
    [every] = [
        point
        for point in found["concert.jobs.finder_every_seconds"]
        if point.attributes == {"finder": "posters"}
    ]
    assert ran.value >= before
    assert every.value == 7 * 24 * 60 * 60


# A failed run deletes nothing wrong, and the next one repairs


def test_a_store_that_is_down_fails_the_run_and_the_next_run_repairs(
    posters_bucket: S3Client,
    engine: Engine,
    store: posters_client.PosterStore,
    closed_port: int,
) -> None:
    put(posters_bucket, f"posters/{uuid4()}-400.webp")
    down = posters_client.build_client(
        shows_settings(posters_endpoint_url=f"http://127.0.0.1:{closed_port}")
    )

    with pytest.raises(shows_models.PostersUnavailable):
        shows_posters.delete_unnamed(engine, down, now=in_two_days())
    assert len(stored(posters_bucket)) == 1

    shows_posters.delete_unnamed(engine, store, now=in_two_days())
    assert stored(posters_bucket) == set()


class RefusesTheFirstDelete(posters_client.PosterStore):
    """S3 can refuse single keys of one delete request; the local store cannot be made to."""

    refused = False

    def delete(self, keys: Sequence[str]) -> None:
        if keys and not self.refused:
            self.refused = True
            raise shows_models.PostersUnavailable("1 not deleted: ['AccessDenied']")
        super().delete(keys)


def test_a_refused_delete_does_not_stop_the_later_pages_and_still_fails_the_run(
    posters_bucket: S3Client, engine: Engine
) -> None:
    put(posters_bucket, *(f"posters/{uuid4()}-400.webp" for _ in range(1001)))
    before = datetime.now(UTC).timestamp()

    with pytest.raises(shows_models.PostersUnavailable):
        shows_posters.delete_unnamed(
            engine, RefusesTheFirstDelete(shows_settings()), now=in_two_days()
        )

    # The first page's 1,000 stay; the second page's one file is gone.
    assert len(stored(posters_bucket)) == 1000
    # A run that left files is not a good run: its time is not recorded. The gauge keeps an earlier
    # test's reading in this process, so only a reading from this run would be at or after `before`.
    assert [
        point.value
        for point in metric_snapshot().get("concert.jobs.finder_last_run_seconds", [])
        if point.attributes == {"finder": "posters"} and point.value >= before
    ] == []


def test_a_database_that_is_down_deletes_nothing(
    posters_bucket: S3Client, store: posters_client.PosterStore, closed_port: int
) -> None:
    put(posters_bucket, f"posters/{uuid4()}-400.webp")
    broken = database.build_sync_engine(
        make_settings(database_port=closed_port, database_host="127.0.0.1").core
    )

    with pytest.raises((OperationalError, OSError)):
        shows_posters.delete_unnamed(broken, store, now=in_two_days())

    assert len(stored(posters_bucket)) == 1


# The task and its schedule


def test_the_task_has_no_retries_two_minutes_and_the_default_queue() -> None:
    app = celery_app.build_celery(make_settings().core)
    task: Any = app.tasks[CLEANUP]

    assert (task.max_retries, task.time_limit) == (0, 120)
    assert app.amqp.router.route({}, CLEANUP)["queue"].name == "default"


def test_the_scheduler_sends_it_weekly_on_monday_3am_in_india() -> None:
    entry = celery_app.build_celery(make_settings().core).conf.beat_schedule["cleanup-posters"]

    # Sunday 21:30 UTC is Monday 03:00 in India, the quietest hour.
    assert entry == {
        "task": CLEANUP,
        "schedule": crontab(minute=30, hour=21, day_of_week="sunday"),
        "options": {"expires": 7 * 24 * 60 * 60},
    }


@dataclass
class Child:
    """What the task reads from its pool child (`src/worker.py`)."""

    engine: Engine
    store: posters_client.PosterStore


async def test_a_run_of_the_task_cleans_with_the_workers_clients(
    posters_bucket: S3Client, engine: Engine, store: posters_client.PosterStore
) -> None:
    named = await named_poster()
    put(posters_bucket, *files(named))
    app = celery_app.build_celery(make_settings().core)
    app.sync_engine = engine
    app.posters = store

    result = within(30, lambda: app.tasks[CLEANUP].apply())

    assert result.successful(), result.result
    # Young files, and named ones: nothing goes.
    assert stored(posters_bucket) == set(files(named))
