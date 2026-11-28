"""Job 7: the cancel finder (13-05; 3.14), every 10 minutes and right after a cancel, on `refunds`.

Its own module, apart from `tasks.py`, for its 2-minute time limit (3.14): a worker's broker
visibility timeout must be above every time limit it loads (`JobTask`), and the tests that wait for
a lost task to come back load `tasks.py` with a short one, as they leave out job 12's module.

A worker loads this module; the API never imports it.
"""

from typing import Any, cast

from celery import Task, shared_task

from src.core.celery_app import ConcertCelery, JobTask
from src.payments import models as payments_models
from src.payments import refunds as payments_refunds


@shared_task(
    base=JobTask,
    name=payments_models.FIND_CANCEL_REFUNDS,
    bind=True,
    # None (3.14 job 7): the next run, 10 minutes later, repairs whatever this one did not.
    max_retries=0,
    # 3.14 job 7: 2 minutes, three statements and up to three batches of sends.
    time_limit=120,
)
def find_cancel_refunds(self: Task[Any, Any]) -> None:
    app = cast(ConcertCelery, self.app)
    payments_refunds.find_cancel_refunds(app.sync_engine, app, app.payments_settings)
