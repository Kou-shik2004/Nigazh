"""Jobs 5, 6 and 8 (3.12, 3.14): `queue_email` claims a row just written and sends job 5;
`send_email` (job 5) sends it; `find_unsent` (job 6, every minute from the scheduler) claims what
was left; `find_reminders` (job 8, every 15 minutes) writes the reminder rows. Every
`notifications.*` task runs on the `email` queue (`core/celery_app.py`).

A worker loads this module; the API never imports it. Each task reads its clients from the pool
child through `self.app` (lessons: never through the task's module-level name).
"""

from typing import Any, cast
from uuid import UUID

from billiard.einfo import ExceptionInfo
from celery import Task, shared_task
from sqlalchemy.exc import OperationalError

from src.core.celery_app import ConcertCelery, JobTask
from src.notifications import models as notifications_models
from src.notifications import service as notifications_service


class SendEmailTask(JobTask):
    def on_failure(
        self, exc: Exception, task_id: str, args: Any, kwargs: Any, einfo: ExceptionInfo
    ) -> None:
        """The last try failed, or a bug: the round ends `failed` with its wait, and the finder
        takes the row again (3.14 job 5). A row that is not `sending` is left as it is."""
        app = cast(ConcertCelery, self.app)
        notifications_service.give_up_round(
            app.sync_engine, app.notifications_settings, UUID(args[0])
        )


@shared_task(
    base=JobTask,
    name=notifications_models.QUEUE_EMAIL,
    bind=True,
    # None: a claim that fails leaves the row `ready`, and the finder takes it (3.14 job 6).
    max_retries=0,
    # Two statements and one send to the broker.
    time_limit=10,
)
def queue_email(self: Task[Any, Any], email_id: str) -> None:
    app = cast(ConcertCelery, self.app)
    notifications_service.queue_email(
        app.sync_engine, app, app.notifications_settings, UUID(email_id)
    )


@shared_task(
    base=SendEmailTask,
    name=notifications_models.SEND_EMAIL,
    bind=True,
    # 3.14 job 5: transient errors and the provider's temporary refusals (SMTP 4xx, 3.20); a
    # permanent refusal is not raised (the row records it) and a bug is not retried.
    autoretry_for=(notifications_models.EmailUnavailable, OperationalError),
    # 5 tries, the first and four retries, each wait a random time up to 10, 20, 30 and 30 s
    # (the same numbers as job 1); about 5 minutes at most, inside the claim's 10-minute lease.
    max_retries=4,
    retry_backoff=10,
    retry_backoff_max=30,
    retry_jitter=True,
    # 3.14: one SMTP send, 10 s a command at most (`smtp_timeout_seconds`), and the database. A
    # ticket email also draws its PDF: 0.2 s for the largest Booking, 20 Tickets (10-03).
    time_limit=30,
)
def send_email(self: Task[Any, Any], email_id: str) -> None:
    app = cast(ConcertCelery, self.app)
    notifications_service.send_email(app.sync_engine, app.email, app.qr, UUID(email_id))


@shared_task(
    base=JobTask,
    name=notifications_models.FIND_UNSENT,
    bind=True,
    # None (3.14 job 6): the next run, a minute later, repairs whatever this one did not.
    max_retries=0,
    # 3.14: three statements and at most the batch limit of sends to the broker.
    time_limit=30,
)
def find_unsent(self: Task[Any, Any]) -> None:
    app = cast(ConcertCelery, self.app)
    notifications_service.find_unsent(app.sync_engine, app, app.notifications_settings)


@shared_task(
    base=JobTask,
    name=notifications_models.FIND_REMINDERS,
    bind=True,
    # None (3.14 job 8): the key makes a second run add nothing, and the next run repairs.
    max_retries=0,
    # 3.14: one statement.
    time_limit=30,
)
def find_reminders(self: Task[Any, Any]) -> None:
    app = cast(ConcertCelery, self.app)
    notifications_service.find_reminders(app.sync_engine, app.notifications_settings)
