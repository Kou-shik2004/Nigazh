# A shell on the server, and looking at production data

Use this page whenever another runbook says "on the server" or asks you to read the database. The other runbooks
write production commands with the two shell functions defined here, `dc` and `kept`.

## Before you start

- The AWS CLI, signed in with `aws login`, and its Session Manager plugin.
- The server has no SSH and no open port. Every shell and every database connection goes through AWS Systems Manager.

## Open a shell on the server

1. Start a session:

   ```bash
   server=$(aws ec2 describe-instances --region ap-southeast-2 --filters Name=tag:Name,Values=concert-server \
     Name=instance-state-name,Values=running --query 'Reservations[0].Instances[0].InstanceId' --output text)
   aws ssm start-session --region ap-southeast-2 --target "$server"
   ```

2. Become root and go to the live release, then define the two functions:

   ```bash
   sudo -i
   cd /opt/concert/current
   dc() { docker compose --project-name concert-production --env-file .env -f docker-compose.production.yml "$@"; }
   kept() { dc exec kept-store sh -c '. /run/concert/env; REDISCLI_AUTH="$CONCERT_CORE_STORE_PASSWORD" exec valkey-cli "$@"' sh "$@"; }
   ```

   `dc` is the same Compose call the deploy uses (`compose/production/deploy.sh`). The `.env` beside it holds no
   secret; the secrets are in memory under `/run/concert`. `kept` runs `valkey-cli` inside the kept store with its
   password.

3. Check it works: `dc ps` lists `kept-store`, `cache-store`, `api`, `worker`, `worker-critical`, `scheduler`, `edge`
   and `collector`. Production has no database container (the database is RDS) and no autoheal container (a systemd
   timer, `concert-restart-unhealthy.timer`, restarts a process that stops answering).

On staging or a development machine, the same commands are plain `docker compose ...` from the repository, and the
database is the `postgres` container.

## Read the database as the read-only user

1. Forward a local port through the server to the database:

   ```bash
   host=$(aws ssm get-parameter --region ap-southeast-2 --with-decryption \
     --name /concert/production/app/CONCERT_CORE_DATABASE_HOST --query Parameter.Value --output text)
   aws ssm start-session --region ap-southeast-2 --target "$server" \
     --document-name AWS-StartPortForwardingSessionToRemoteHost \
     --parameters "{\"host\":[\"$host\"],\"portNumber\":[\"5432\"],\"localPortNumber\":[\"15432\"]}"
   ```

2. Connect to `localhost:15432`, database `concert`, user `concert_readonly`, with the password in
   `/concert/production/server/DATABASE_READONLY_PASSWORD`, SSL required. This user cannot change anything.

Without the plugin, run one query through Run Command (`AWS-RunShellScript` on the server): `psql` in
`postgres:18.7-trixie`, as `compose/production/database-users.sh` runs it. The server reads the password from the
parameter store and passes it as an environment variable (`-e PGPASSWORD`), never as a value on the command line, with
`PGSSLMODE=verify-full` and `PGSSLROOTCERT` set to `/opt/concert/rds-ca.pem`.

## Change rows, when a runbook asks for it

Only a few runbooks change rows by hand (a webhook replay, a money fix). Use the migration user, which owns the tables:

1. Forward the port as above.
2. Connect as `concert_migrator`, with the password in `/concert/production/migrate/CONCERT_MIGRATION_DATABASE_PASSWORD`.
3. Run the statement inside `BEGIN;` and `COMMIT;`, and read what it changed before the `COMMIT`.

> [!WARNING]
> Write down every change and why in the incident log ([incident-log.md](incident-log.md)). A wrong fix to money is
> worse than a late one.

## The in-memory stores

Read their numbers on the dashboards first ("Server and stores"). When you must look inside the kept store, use only
commands that do not block it: `kept info memory`, `kept info keyspace`, `kept --scan --pattern 'reservations:*'`,
`kept memory usage <key>`.

> [!CAUTION]
> Never run `KEYS` (it stops the store for every Buyer) or `FLUSHALL` (it drops every Reservation and queue place).
> Delete a key with `kept del <key>` only after you have identified it.
