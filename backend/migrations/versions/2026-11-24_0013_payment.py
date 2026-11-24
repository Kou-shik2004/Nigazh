"""The payment and payment_seat tables and the payment_status type (09-02; 3.4, low-level 1)

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-24 12:00:00.000000

A `payment` is one payment for the Seats of one Reservation (3.7): every try at Checkout uses the
same Razorpay order, so the Reservation has at most one payment (`payment_reservation_id_key`, the
database rule that stops a second payment when a retry, a double click or a lost idempotency key
asks again). `gateway_order_id` is null between the row and the order (3.14: a crash there leaves
a `created` row with no order). All five statuses exist now (3.4); `refund_pending` and `refunded`
are used by B12. Money is `numeric(12,2)` in rupees with no currency column (D5).

`payment_seat` holds the four price parts of each Seat (the fee percent is a setting and can
change, so the parts are copied, standard 05). The tables are new and empty, so their indexes are
plain `CREATE INDEX`. Both foreign keys of `payment_seat` and `payment.account_id` are `RESTRICT`
(the account deletion job keeps rows, 3.22); each has the index its check needs.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "CREATE TYPE payment_status AS ENUM "
        "('created', 'paid', 'failed', 'refund_pending', 'refunded')"
    )
    op.execute(
        """
        CREATE TABLE payment (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            account_id uuid NOT NULL,
            show_id uuid NOT NULL,
            -- The Reservation's own ID (the kept store holds the Reservation, not Postgres).
            reservation_id uuid NOT NULL,
            status payment_status NOT NULL DEFAULT 'created',
            amount numeric(12, 2) NOT NULL,
            gateway_order_id text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT payment_pkey PRIMARY KEY (id),
            CONSTRAINT payment_reservation_id_key UNIQUE (reservation_id),
            CONSTRAINT payment_gateway_order_id_key UNIQUE (gateway_order_id),
            CONSTRAINT payment_account_id_fkey FOREIGN KEY (account_id)
                REFERENCES account (id) ON DELETE RESTRICT,
            CONSTRAINT payment_show_id_fkey FOREIGN KEY (show_id)
                REFERENCES show (id) ON DELETE RESTRICT,
            CONSTRAINT payment_amount_check CHECK (amount > 0)
        )
        """
    )
    # "Has this account any payment" (an Organizer application, 3.22) and the account's foreign key.
    op.execute("CREATE INDEX payment_account_id_idx ON payment (account_id)")
    op.execute(
        "CREATE TRIGGER payment_set_updated_at BEFORE UPDATE ON payment "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )
    op.execute(
        """
        CREATE TABLE payment_seat (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            payment_id uuid NOT NULL,
            show_seat_id uuid NOT NULL,
            ticket_price numeric(12, 2) NOT NULL,
            ticket_gst numeric(12, 2) NOT NULL,
            fee numeric(12, 2) NOT NULL,
            fee_gst numeric(12, 2) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT payment_seat_pkey PRIMARY KEY (id),
            -- Standard 05, keys on join tables: its own ID, and the pair is unique.
            CONSTRAINT payment_seat_payment_id_show_seat_id_key UNIQUE (payment_id, show_seat_id),
            CONSTRAINT payment_seat_payment_id_fkey FOREIGN KEY (payment_id)
                REFERENCES payment (id) ON DELETE RESTRICT,
            CONSTRAINT payment_seat_show_seat_id_fkey FOREIGN KEY (show_seat_id)
                REFERENCES show_seat (id) ON DELETE RESTRICT,
            CONSTRAINT payment_seat_amounts_check CHECK (
                ticket_price > 0 AND ticket_gst >= 0 AND fee >= 0 AND fee_gst >= 0
            )
        )
        """
    )
    # Deleting a layout (before booking opens) checks each Seat for a payment_seat row.
    op.execute("CREATE INDEX payment_seat_show_seat_id_idx ON payment_seat (show_seat_id)")
    op.execute(
        "CREATE TRIGGER payment_seat_set_updated_at BEFORE UPDATE ON payment_seat "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TABLE payment_seat")
    op.execute("DROP TABLE payment")
    op.execute("DROP TYPE payment_status")
