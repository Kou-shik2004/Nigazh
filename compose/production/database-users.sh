#!/usr/bin/env bash
# Once, on the server, after the database exists: the three users of D38, as compose/postgres/init makes them locally.
# Their privileges are the first migration's (it also revokes CREATE on `public`).
set -euo pipefail

get() {
  aws ssm get-parameter --region ap-southeast-2 --with-decryption --name "/concert/production/$1" \
    --query Parameter.Value --output text
}

# Passwords go through the environment and psql variables, never the command line.
PGPASSWORD=$(get server/DATABASE_MASTER_PASSWORD)
MIGRATOR_PASSWORD=$(get migrate/CONCERT_MIGRATION_DATABASE_PASSWORD)
APP_PASSWORD=$(get app/CONCERT_CORE_DATABASE_PASSWORD)
READONLY_PASSWORD=$(get server/DATABASE_READONLY_PASSWORD)
PGHOST=$(get app/CONCERT_CORE_DATABASE_HOST)
export PGPASSWORD MIGRATOR_PASSWORD APP_PASSWORD READONLY_PASSWORD PGHOST

docker run --rm -i \
  -e PGPASSWORD -e PGHOST -e MIGRATOR_PASSWORD -e APP_PASSWORD -e READONLY_PASSWORD \
  -e PGSSLMODE=verify-full -e PGSSLROOTCERT=/rds-ca.pem \
  -v /opt/concert/rds-ca.pem:/rds-ca.pem:ro \
  postgres:18.7-trixie psql --set ON_ERROR_STOP=1 --username concert_admin --dbname concert <<'SQL'
\getenv migrator_password MIGRATOR_PASSWORD
\getenv app_password APP_PASSWORD
\getenv readonly_password READONLY_PASSWORD
CREATE ROLE concert_migrator LOGIN PASSWORD :'migrator_password';
CREATE ROLE concert_app LOGIN PASSWORD :'app_password';
CREATE ROLE concert_readonly LOGIN PASSWORD :'readonly_password';
-- RDS's master is not a superuser: to hand the database over it must be able to act as the new owner.
GRANT concert_migrator TO concert_admin;
ALTER DATABASE concert OWNER TO concert_migrator;
SQL
