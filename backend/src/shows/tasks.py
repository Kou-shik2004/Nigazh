"""Job 12 (3.12, 3.14): the weekly Poster cleanup, sent by the scheduler to the `default` queue.

A worker loads this module; the API never imports it. The Poster store's client exists only in the
`general` worker's children, the role that reads `default` (`src/worker.py`).
"""

from datetime import UTC, datetime
from typing import Any, cast

from celery import Task, shared_task

from src.core.celery_app import ConcertCelery, JobTask
from src.shows import models as shows_models
from src.shows import posters as shows_posters


@shared_task(
    base=JobTask,
    name=shows_models.CLEANUP_POSTERS,
    bind=True,
    # None (3.14 job 12): next week's run repairs whatever this one did not.
    max_retries=0,
    # 3.14: one list page of the store and one statement at a time.
    time_limit=120,
)
def cleanup_posters(self: Task[Any, Any]) -> None:
    app = cast(ConcertCelery, self.app)
    shows_posters.delete_unnamed(app.sync_engine, app.posters, now=datetime.now(UTC))
