"""The venue table and its Venues (03-01; low-level 1, 3.4, 3.17)

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-21 20:00:00.000000

A Venue is a named place in a city, with no layout (low-level 1). The Venues are inserted here, by
a data migration (Koushik: "migration only"): the data the code depends on goes with the schema
(standard 05, Seed data). Real Indian Venues, picked at build time; the design fixes only name and
city. The table is new and empty when its indexes are made, so they are plain `CREATE INDEX`.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VENUES = [
    ("Jawaharlal Nehru Stadium", "New Delhi"),
    ("Indira Gandhi Arena", "New Delhi"),
    ("NSCI Dome", "Mumbai"),
    ("Jio World Convention Centre", "Mumbai"),
    ("DY Patil Stadium", "Navi Mumbai"),
    ("Palace Grounds", "Bengaluru"),
    ("Kanteerava Indoor Stadium", "Bengaluru"),
    ("Jawaharlal Nehru Indoor Stadium", "Chennai"),
    ("HITEX Exhibition Centre", "Hyderabad"),
    ("Gachibowli Indoor Stadium", "Hyderabad"),
    ("Vivekananda Yuba Bharati Krirangan", "Kolkata"),
    ("Netaji Indoor Stadium", "Kolkata"),
    ("Narendra Modi Stadium", "Ahmedabad"),
    ("Balewadi Sports Complex", "Pune"),
    ("Jawaharlal Nehru International Stadium", "Kochi"),
    ("Sawai Mansingh Stadium", "Jaipur"),
]


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        """
        CREATE TABLE venue (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            name text NOT NULL,
            city text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT venue_pkey PRIMARY KEY (id),
            -- The natural key, and the city filter's index with the name order (3.17).
            CONSTRAINT venue_city_name_key UNIQUE (city, name)
        )
        """
    )
    # `GET /venues` orders by name; the ID breaks ties, because the same name can be in two cities.
    op.execute("CREATE INDEX venue_name_id_idx ON venue (name, id)")
    op.execute(
        "CREATE TRIGGER venue_set_updated_at BEFORE UPDATE ON venue "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )
    values = ", ".join(f"('{name}', '{city}')" for name, city in VENUES)
    op.execute(f"INSERT INTO venue (name, city) VALUES {values}")  # noqa: S608


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    # The Venues go with the table: later tickets' Shows will point at them, and from then on
    # this downgrade is refused by the foreign key until those rows are gone.
    op.execute("DROP TABLE venue")
