"""Job 13: the daily money check (13-11; 3.12, 3.14), on `default`.

Its own module, apart from `tasks.py`, for its 2-minute time limit (3.14), as job 7 is
(`cancel_tasks.py`): a worker's broker visibility timeout must be above every time limit it loads
(`JobTask`).

A worker loads this module; the API never imports it.
"""

from typing import Any, cast

from celery import Task, shared_task

from src.core.celery_app import ConcertCelery, JobTask
from src.payments import integrity as payments_integrity
from src.payments import models as payments_models


@shared_task(
    base=JobTask,
    name=payments_models.CHECK_MONEY,
    bind=True,
    # None (3.14 job 13): the next day's run checks again.
    max_retries=0,
    # 3.14: three read-only queries.
    time_limit=120,
)
def check_money(self: Task[Any, Any]) -> None:
    app = cast(ConcertCelery, self.app)
    payments_integrity.check_money(app.sync_engine)
