"""Job 16 (3.14, 3.27): the nightly cancel of the shared demo Buyer's Bookings, sent by the
scheduler to the `default` queue.

A worker loads this module; the API never imports it. The Bookings' cancel is the async service the
Buyer's own route calls, so the task runs it with an async engine of its own, made and closed in
the run: once a night, so a pool kept in each child would only hold connections.
"""

import asyncio
from typing import Any, cast

from celery import Task, shared_task

from src.bookings import models as bookings_models
from src.bookings import service as bookings_service
from src.core import database
from src.core.celery_app import ConcertCelery, JobTask


@shared_task(
    base=JobTask,
    name=bookings_models.FREE_DEMO_BUYER,
    bind=True,
    # None (3.14 job 16): a Booking left tonight is cancelled the next night.
    max_retries=0,
    # 3.14: one statement and one cancel at a time; the demo Buyer holds a few Bookings.
    time_limit=120,
)
def free_demo_buyer(self: Task[Any, Any]) -> None:
    app = cast(ConcertCelery, self.app)
    email = app.bookings_settings.demo_buyer_email
    # Only production has the demo logins (3.27).
    if email is not None:
        asyncio.run(_free(app, email))


async def _free(app: ConcertCelery, email: str) -> None:
    engine = database.build_engine(app.core_settings)
    try:
        await bookings_service.free_demo_buyer(engine, app, app.bookings_settings, email)
    finally:
        await engine.dispose()
