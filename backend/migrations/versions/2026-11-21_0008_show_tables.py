"""The show, show_block and show_seat tables and their status types (03-05; low-level 1, 3.4)

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-21 23:00:00.000000

A Show is one performance at one Venue, owned by one Organizer (the `account`). Its layout is its
Blocks (rectangles of rows and seats per row, with a price) and one `show_seat` per Seat, with the
Seat's index counted Block by Block, row by row, from 0 (low-level 2). `show_seat` carries
`show_id` as well as its Block, so "unique `seat_index` per Show" is one constraint (low-level 1).

Money is `numeric(12,2)` in rupees with no currency column (Koushik). There is no `draft` status:
a saved Show is listed (3.4). The `CHECK` rules on `show` are the database's own backstop for the
form rules the service checks (opens <= closes <= starts, refund deadline <= starts). The tables
are new and empty, so their indexes are plain `CREATE INDEX`; the indexes the Show queries need
come with the tickets that build the queries.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("CREATE TYPE show_status AS ENUM ('published', 'cancelled')")
    op.execute("CREATE TYPE seat_status AS ENUM ('available', 'booked')")
    op.execute(
        """
        CREATE TABLE show (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            organizer_id uuid NOT NULL,
            venue_id uuid NOT NULL,
            name text NOT NULL,
            performer text NOT NULL,
            description text,
            starts_at timestamptz NOT NULL,
            booking_opens_at timestamptz NOT NULL,
            booking_closes_at timestamptz NOT NULL,
            refund_deadline timestamptz NOT NULL,
            -- FR10: the Organizer sets it, 4 unless told otherwise.
            ticket_limit integer NOT NULL DEFAULT 4,
            -- Stored here; what it does is the queue's layer (B11).
            queue_enabled boolean NOT NULL DEFAULT false,
            status show_status NOT NULL DEFAULT 'published',
            -- The stale-edit guard: every update checks it in its WHERE and raises it.
            version integer NOT NULL DEFAULT 1,
            -- Set by the server in the update that changes the date or time (low-level 1).
            schedule_changed_at timestamptz,
            cancelled_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT show_pkey PRIMARY KEY (id),
            CONSTRAINT show_organizer_id_fkey FOREIGN KEY (organizer_id)
                REFERENCES account (id) ON DELETE RESTRICT,
            CONSTRAINT show_venue_id_fkey FOREIGN KEY (venue_id)
                REFERENCES venue (id) ON DELETE RESTRICT,
            CONSTRAINT show_ticket_limit_check CHECK (ticket_limit >= 1),
            CONSTRAINT show_booking_window_check CHECK (
                booking_opens_at <= booking_closes_at AND booking_closes_at <= starts_at
            ),
            CONSTRAINT show_refund_deadline_check CHECK (refund_deadline <= starts_at)
        )
        """
    )
    op.execute(
        "CREATE TRIGGER show_set_updated_at BEFORE UPDATE ON show "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )
    op.execute(
        """
        CREATE TABLE show_block (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            show_id uuid NOT NULL,
            -- The Organizer's order, from 0.
            position integer NOT NULL,
            name text NOT NULL,
            row_count integer NOT NULL,
            seats_per_row integer NOT NULL,
            price numeric(12, 2) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT show_block_pkey PRIMARY KEY (id),
            -- Also the Blocks of a Show in order.
            CONSTRAINT show_block_show_id_position_key UNIQUE (show_id, position),
            CONSTRAINT show_block_show_id_fkey FOREIGN KEY (show_id)
                REFERENCES show (id) ON DELETE RESTRICT,
            CONSTRAINT show_block_row_count_check CHECK (row_count >= 1),
            CONSTRAINT show_block_seats_per_row_check CHECK (seats_per_row >= 1),
            CONSTRAINT show_block_price_check CHECK (price > 0)
        )
        """
    )
    op.execute(
        "CREATE TRIGGER show_block_set_updated_at BEFORE UPDATE ON show_block "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )
    op.execute(
        """
        CREATE TABLE show_seat (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            show_id uuid NOT NULL,
            show_block_id uuid NOT NULL,
            row_label text NOT NULL,
            seat_number integer NOT NULL,
            seat_index integer NOT NULL,
            status seat_status NOT NULL DEFAULT 'available',
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT show_seat_pkey PRIMARY KEY (id),
            -- A Seat is named by its index in the API; also its lookup within a Show.
            CONSTRAINT show_seat_show_id_seat_index_key UNIQUE (show_id, seat_index),
            CONSTRAINT show_seat_show_id_fkey FOREIGN KEY (show_id)
                REFERENCES show (id) ON DELETE RESTRICT,
            CONSTRAINT show_seat_show_block_id_fkey FOREIGN KEY (show_block_id)
                REFERENCES show_block (id) ON DELETE RESTRICT,
            CONSTRAINT show_seat_seat_index_check CHECK (seat_index >= 0)
        )
        """
    )
    # Deleting a Block (a layout change before booking opens) checks, for each Block, that no Seat
    # still points to it: without this index each check reads every Seat of every Show.
    op.execute("CREATE INDEX show_seat_show_block_id_idx ON show_seat (show_block_id)")
    op.execute(
        "CREATE TRIGGER show_seat_set_updated_at BEFORE UPDATE ON show_seat "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TABLE show_seat")
    op.execute("DROP TABLE show_block")
    op.execute("DROP TABLE show")
    op.execute("DROP TYPE seat_status")
    op.execute("DROP TYPE show_status")
