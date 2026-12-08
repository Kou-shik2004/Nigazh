# Migrations

Alembic with hand-written SQL: no autogenerate, so every statement is one we chose and read. New file:
`alembic revision --rev-id 0028 -m "what it does"` (the next number; from the repo root run it as your own user, so the new file is yours:
`docker compose run --rm --no-deps --user "$(id -u):$(id -g)" api alembic revision ...`), then write the SQL by hand: one `op.execute()` per statement, no autogenerate.

## Rules for every migration

- Up and down. Every `upgrade()` has a `downgrade()` that reverses it. CI runs up, down, up on an empty database.
  A change that cannot be undone without losing data raises in `downgrade()` with the reason.
- Never edit a migration that ran anywhere (another machine, CI, staging, production). Add a new one.
- Never block live traffic (the deploy migrates while the old copies still serve):
  - every migration that takes locks starts with `SET LOCAL lock_timeout = '5s'` (the template does);
  - an index on a table with rows is built `CONCURRENTLY`, outside a transaction (`with op.get_context().autocommit_block():`);
    a failed build leaves an `INVALID` index to drop before trying again;
  - that build has its own timeout, set inside the same block and reset after it, because migration sessions have
    none: a stuck build then fails the migration with Postgres's own error, instead of holding the deploy until
    its server step (900 s for pull, migrate, restart and the edge) is killed. 300 s leaves that step time to report.
    Measured on production on 8 Dec: every table's largest index rebuilt in 50 ms or less, the biggest
    (`show_seat`, 34,100 rows) in 49.5 ms, so 300 s is thousands of times today's build. Measure again when a table
    passes a million rows:

    ```python
    with op.get_context().autocommit_block():
        op.execute("SET statement_timeout = '300s'")
        op.execute("CREATE INDEX CONCURRENTLY show_seat_example_idx ON show_seat (show_id)")
        op.execute("RESET statement_timeout")
    ```

    the index migrations that ran before this rule (0006 to 0027) are not edited;
  - a new `NOT NULL` column is added nullable with a default, backfilled by a script, then made `NOT NULL`;
  - a `CHECK` or foreign key on a large table is added `NOT VALID`, then validated;
  - a unique constraint on a large table: the unique index `CONCURRENTLY`, then `ADD CONSTRAINT ... UNIQUE USING INDEX`;
  - a column is removed over two deploys: stop using it, then drop it.
- Every table has `id uuid PRIMARY KEY DEFAULT gen_random_uuid()`, `created_at` and `updated_at`
  (`timestamptz NOT NULL DEFAULT now()`), and a trigger
  `CREATE TRIGGER <table>_set_updated_at BEFORE UPDATE ON <table> FOR EACH ROW EXECUTE FUNCTION set_updated_at()`.
  One kind of table has no `id`: a table that only remembers an outside ID has that ID as its primary key, so the
  database refuses a second row for it (`clerk_webhook_event`, key `event_id`: the Svix event ID, 0012).
- Names (the error handlers read the entity from them): `<table>_pkey`, `<table>_<column>_key`,
  `<table>_<column>_fkey`, `<table>_<rule>_check`, `<table>_<columns>_idx`. Every foreign key is `ON DELETE RESTRICT`.
- Privileges come from the first migration's default privileges: a table the migration user makes can be read and
  written by `concert_app` and read by `concert_readonly`. A table with stricter rules revokes them in its own
  migration (`admin_action`: the app may only `INSERT` and `SELECT`).

## Running them

- Locally: `task migrate` (it asks first). It logs `migrated` with both versions, or
  `migrations_up_to_date`.
- On a deploy: once, before the new copies serve (`compose/production/deploy.sh`).
- They run as `concert_migrator` (`CONCERT_MIGRATION_DATABASE_USER` and `..._PASSWORD`); the app never holds that
  password.
