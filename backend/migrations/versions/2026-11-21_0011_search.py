"""Search: the extensions, the accent-free wrapper and the search indexes (03-08; 3.15)

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-21 23:59:00.000000

`GET /shows` matches the Show and performer names typo-tolerantly (`pg_trgm`) and the description by
whole words (full-text, the `simple` dictionary), with case and accents removed (`unaccent`) on both
sides (3.15). Both extensions are "trusted" in PostgreSQL 18, so the database owner, which the
migration user is (low-level 1), may create them without a superuser.

`unaccent()` is only STABLE, because it reads a rules file, so Postgres refuses it inside an index.
`immutable_unaccent` declares it IMMUTABLE, the usual fix (PeerTube and Firezone do the same). The
promise holds as long as the dictionary's rules do not change: if `unaccent.rules` ever does, the
three indexes below must be rebuilt. The wrapper names its schema and its dictionary, and has a
`RETURN` body that Postgres binds when the function is made, so a changed `search_path` (the safe
one that a restore and maintenance commands use) cannot make an index expression stop resolving.

`show` has rows by now (0008 ran in the development database), so the indexes are built
`CONCURRENTLY`, outside the transaction, as `migrations/README.md` says. The partial index serves
the list with no text (soonest first, `published` only) and the date filter; `show (venue_id)`
serves the city filter's join, which no earlier index covers.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("CREATE EXTENSION pg_trgm WITH SCHEMA public")
    op.execute("CREATE EXTENSION unaccent WITH SCHEMA public")
    op.execute(
        "CREATE FUNCTION public.immutable_unaccent(text) RETURNS text "
        "LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT "
        "RETURN public.unaccent('public.unaccent'::regdictionary, $1)"
    )
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY show_name_trgm_idx ON show "
            "USING gin (lower(public.immutable_unaccent(name)) public.gin_trgm_ops)"
        )
        op.execute(
            "CREATE INDEX CONCURRENTLY show_performer_trgm_idx ON show "
            "USING gin (lower(public.immutable_unaccent(performer)) public.gin_trgm_ops)"
        )
        op.execute(
            "CREATE INDEX CONCURRENTLY show_description_fts_idx ON show "
            "USING gin (to_tsvector("
            "'simple', public.immutable_unaccent(coalesce(description, ''))))"
        )
        op.execute(
            "CREATE INDEX CONCURRENTLY show_starts_at_id_published_idx ON show (starts_at, id) "
            "WHERE status = 'published'"
        )
        op.execute("CREATE INDEX CONCURRENTLY show_venue_id_idx ON show (venue_id)")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY show_venue_id_idx")
        op.execute("DROP INDEX CONCURRENTLY show_starts_at_id_published_idx")
        op.execute("DROP INDEX CONCURRENTLY show_description_fts_idx")
        op.execute("DROP INDEX CONCURRENTLY show_performer_trgm_idx")
        op.execute("DROP INDEX CONCURRENTLY show_name_trgm_idx")
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP FUNCTION public.immutable_unaccent(text)")
    op.execute("DROP EXTENSION unaccent")
    op.execute("DROP EXTENSION pg_trgm")
