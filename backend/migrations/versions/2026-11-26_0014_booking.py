"""The booking and ticket tables, and what the settle task writes on payment (09-03)

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-26 12:00:00.000000

A `booking` is what one paid payment becomes (3.7 step 3): `booking_payment_id_key` makes it once
per payment. Its `code` is the short code a Buyer reads out (3.21): 8 characters of the 31-letter
alphabet, stored without `BK-`; `booking_code_key` is the real check against a repeat, and
`booking_code_check` keeps any other text out of the column. A `ticket` is one Seat of a Booking;
`ticket_show_seat_id_key` makes a Seat's Ticket once, a second guard behind the Seat's own
`available` to `booked` update (refunded Seats stay `booked`, 3.7, so a Seat is never sold again).

`payment` gets what settle learns: Razorpay's payment ID (written with `paid`; the capture and its
retries need it), `captured_at` (null on a `paid` row means the capture is not confirmed, which the
reconciliation of 09-06 looks for), and `failure_reason`, the check that failed (3.7 step 3).
`payment` has rows in the development database, so its unique index is built `CONCURRENTLY` and its
`CHECK` is added `NOT VALID`, then validated (`migrations/README.md`). The new tables are empty, so
their indexes are plain.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# 3.7 step 3: each check settle makes, and Razorpay's own `failed` after the Reservation ended.
FAILURE_REASONS = (
    "amount_mismatch",
    "order_mismatch",
    "currency_mismatch",
    "show_cancelled",
    "reservation_gone",
    "seat_taken",
    "payment_failed",
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("CREATE TYPE booking_status AS ENUM ('confirmed', 'refunded', 'cancelled')")
    op.execute(
        """
        CREATE TABLE booking (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            payment_id uuid NOT NULL,
            account_id uuid NOT NULL,
            code text NOT NULL,
            status booking_status NOT NULL DEFAULT 'confirmed',
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT booking_pkey PRIMARY KEY (id),
            CONSTRAINT booking_payment_id_key UNIQUE (payment_id),
            CONSTRAINT booking_code_key UNIQUE (code),
            -- 3.21: 8 of 23456789ABCDEFGHJKMNPQRSTUVWXYZ (no 0, O, 1, I, L), uppercase, no `BK-`.
            CONSTRAINT booking_code_check CHECK (code ~ '^[2-9A-HJKMNP-Z]{8}$'),
            CONSTRAINT booking_payment_id_fkey FOREIGN KEY (payment_id)
                REFERENCES payment (id) ON DELETE RESTRICT,
            CONSTRAINT booking_account_id_fkey FOREIGN KEY (account_id)
                REFERENCES account (id) ON DELETE RESTRICT
        )
        """
    )
    # The Buyer's Bookings: "My tickets" (09-07), the ticket limit at reserve, the account's key.
    op.execute("CREATE INDEX booking_account_id_idx ON booking (account_id)")
    op.execute(
        "CREATE TRIGGER booking_set_updated_at BEFORE UPDATE ON booking "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )
    op.execute(
        """
        CREATE TABLE ticket (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            booking_id uuid NOT NULL,
            show_seat_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ticket_pkey PRIMARY KEY (id),
            CONSTRAINT ticket_show_seat_id_key UNIQUE (show_seat_id),
            CONSTRAINT ticket_booking_id_fkey FOREIGN KEY (booking_id)
                REFERENCES booking (id) ON DELETE RESTRICT,
            CONSTRAINT ticket_show_seat_id_fkey FOREIGN KEY (show_seat_id)
                REFERENCES show_seat (id) ON DELETE RESTRICT
        )
        """
    )
    # A Booking's Tickets, and the Booking's key.
    op.execute("CREATE INDEX ticket_booking_id_idx ON ticket (booking_id)")
    op.execute(
        "CREATE TRIGGER ticket_set_updated_at BEFORE UPDATE ON ticket "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )
    op.execute("ALTER TABLE payment ADD COLUMN gateway_payment_id text")
    op.execute("ALTER TABLE payment ADD COLUMN captured_at timestamptz")
    op.execute("ALTER TABLE payment ADD COLUMN failure_reason text")
    reasons = ", ".join(f"'{reason}'" for reason in FAILURE_REASONS)
    op.execute(
        "ALTER TABLE payment ADD CONSTRAINT payment_failure_reason_check "
        f"CHECK (failure_reason IN ({reasons})) NOT VALID"
    )
    op.execute("ALTER TABLE payment VALIDATE CONSTRAINT payment_failure_reason_check")
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE UNIQUE INDEX CONCURRENTLY payment_gateway_payment_id_key "
            "ON payment (gateway_payment_id)"
        )
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "ALTER TABLE payment ADD CONSTRAINT payment_gateway_payment_id_key "
        "UNIQUE USING INDEX payment_gateway_payment_id_key"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE payment DROP CONSTRAINT payment_gateway_payment_id_key")
    op.execute("ALTER TABLE payment DROP CONSTRAINT payment_failure_reason_check")
    op.execute("ALTER TABLE payment DROP COLUMN failure_reason")
    op.execute("ALTER TABLE payment DROP COLUMN captured_at")
    op.execute("ALTER TABLE payment DROP COLUMN gateway_payment_id")
    op.execute("DROP TABLE ticket")
    op.execute("DROP TABLE booking")
    op.execute("DROP TYPE booking_status")
