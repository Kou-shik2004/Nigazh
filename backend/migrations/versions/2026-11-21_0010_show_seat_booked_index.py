"""The partial index of booked Seats (03-07; low-level 2, 3.4)

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-21 23:50:00.000000

`GET /shows/{showId}/seat-map` lists the booked Seats of one Show as indexes, ascending. A Show has
up to 15,000 Seats and only the booked ones are asked for, so the index holds only those rows: it
stays small while most Seats are available, and it already is in index order. `show_seat` has rows
by now (0008 ran in the development database), so it is built `CONCURRENTLY`, outside the
transaction, as `migrations/README.md` says.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY show_seat_show_id_seat_index_booked_idx "
            "ON show_seat (show_id, seat_index) WHERE status = 'booked'"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY show_seat_show_id_seat_index_booked_idx")
