"""Job 13, the money check (3.12): rules no constraint can hold, checked once a day.

Read-only. Each check is one query that returns one row per broken thing, holding only IDs. A broken
row is logged and counted; nothing is repaired, because a wrong automatic fix to money is worse
than a late one (`docs/runbooks/money-and-tickets-disagree.md`).
"""

import structlog
from sqlalchemy import Engine, TextClause, text

from src.core import telemetry
from src.payments import models as payments_models

log = structlog.get_logger()

# The states of a payment whose money was taken: each has exactly one Booking, and no other has one.
_BOOKED_STATES = "('paid', 'refund_pending', 'refunded')"

CHECKS: dict[telemetry.IntegrityCheck, TextClause] = {
    # "At most one" is `booking_payment_id_key`; this finds none, and a Booking where there should
    # be none.
    "payment_booking": text(
        "SELECT p.id AS payment_id, NULL::uuid AS booking_id FROM payment p "  # noqa: S608
        f"WHERE p.status IN {_BOOKED_STATES} "
        "AND NOT EXISTS (SELECT 1 FROM booking b WHERE b.payment_id = p.id) "
        "UNION ALL "
        "SELECT p.id, b.id FROM booking b JOIN payment p ON p.id = b.payment_id "
        f"WHERE p.status NOT IN {_BOOKED_STATES}"
    ),
    # One row per wrong Seat, however many of the four ways it is wrong. A cancelled or refunded
    # Booking keeps its Tickets and its Seats stay `booked` (3.7), so no status is left out.
    "seat_ticket": text(
        "WITH wrong AS ("
        # A booked Seat with no Ticket ("at most one" is `ticket_show_seat_id_key`).
        "SELECT ss.id AS show_seat_id, NULL::uuid AS booking_id FROM show_seat ss "
        "WHERE ss.status = 'booked' "
        "AND NOT EXISTS (SELECT 1 FROM ticket t WHERE t.show_seat_id = ss.id) "
        "UNION ALL "
        # A Ticket whose Seat is not booked.
        "SELECT t.show_seat_id, t.booking_id FROM ticket t "
        "JOIN show_seat ss ON ss.id = t.show_seat_id WHERE ss.status <> 'booked' "
        "UNION ALL "
        # A Ticket for a Seat the Booking's payment did not pay for.
        "SELECT t.show_seat_id, t.booking_id FROM ticket t "
        "JOIN booking b ON b.id = t.booking_id WHERE NOT EXISTS (SELECT 1 FROM payment_seat ps "
        "WHERE ps.payment_id = b.payment_id AND ps.show_seat_id = t.show_seat_id) "
        "UNION ALL "
        # A paid Seat the Booking has no Ticket for.
        "SELECT ps.show_seat_id, b.id FROM booking b "
        "JOIN payment_seat ps ON ps.payment_id = b.payment_id WHERE NOT EXISTS "
        "(SELECT 1 FROM ticket t WHERE t.booking_id = b.id AND t.show_seat_id = ps.show_seat_id)"
        ") SELECT show_seat_id, "
        "(array_agg(booking_id) FILTER (WHERE booking_id IS NOT NULL))[1] AS booking_id "
        "FROM wrong GROUP BY show_seat_id"
    ),
    # Each part was rounded to the paisa per Seat before it was stored (low-level 1), so the sum
    # is exact: any difference is a bug. `ticket_gst` is inside the ticket price.
    "payment_total": text(
        "SELECT p.id AS payment_id FROM payment p "
        "LEFT JOIN payment_seat ps ON ps.payment_id = p.id GROUP BY p.id "
        "HAVING p.amount <> COALESCE(sum(ps.ticket_price + ps.fee + ps.fee_gst), 0)"
    ),
}

# One bug that breaks every payment would otherwise write a line per row into the log quota; the
# gauge still holds the whole count, and the runbook's queries list every row.
LOGGED_PER_CHECK = 100
# The label of this job on the finder gauges.
RUN_LABEL = "money-check"


def check_money(engine: Engine) -> dict[str, int]:
    """Run every check on one snapshot of the database and return the count of each."""
    # REPEATABLE READ: the checks see the same moment, so a sale that commits between two of them
    # is not half seen. READ ONLY: the database itself refuses any write here.
    snapshot = engine.connect().execution_options(
        isolation_level="REPEATABLE READ", postgresql_readonly=True
    )
    with snapshot as conn, conn.begin():
        broken = {name: conn.execute(query).mappings().all() for name, query in CHECKS.items()}
    for name, rows in broken.items():
        for row in rows[:LOGGED_PER_CHECK]:
            ids = {key: str(value) for key, value in row.items() if value is not None}
            log.warning("integrity_broken", check=name, **ids)
        telemetry.record_integrity(name, len(rows))
    telemetry.record_finder_run(RUN_LABEL, payments_models.CHECK_MONEY_EVERY_SECONDS)
    return {name: len(rows) for name, rows in broken.items()}
