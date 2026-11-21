#!/bin/sh
# Runs once, as the master user, when the data volume is first created (low-level 1, D38). It only creates the three
# users and hands the database to the migration user; their privileges are the first migration's, so they are the
# same in every database the migrations run on (the tests' databases too). On RDS, layer D does the same by hand.
set -eu

psql --set ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    --set migrator_password="$MIGRATOR_PASSWORD" \
    --set app_password="$APP_PASSWORD" \
    --set readonly_password="$READONLY_PASSWORD" \
    --set database="$POSTGRES_DB" <<'SQL'
-- Owns the tables and runs Alembic.
CREATE ROLE concert_migrator LOGIN PASSWORD :'migrator_password';
-- The app: reads and writes rows, never changes the schema.
CREATE ROLE concert_app LOGIN PASSWORD :'app_password';
-- Koushik inspecting the data (TablePlus).
CREATE ROLE concert_readonly LOGIN PASSWORD :'readonly_password';
-- The database owner also owns schema `public` (pg_database_owner), so the migrations can set its privileges.
ALTER DATABASE :"database" OWNER TO concert_migrator;
SQL
