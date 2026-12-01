# A shell on the server, and looking at production data

There is no SSH and no open port (3.25 C2). Both go through AWS Systems Manager, after `aws login`. The Session Manager
plugin of the AWS CLI must be installed.

```bash
server=$(aws ec2 describe-instances --region ap-southeast-2 --filters Name=tag:Name,Values=concert-server \
  Name=instance-state-name,Values=running --query 'Reservations[0].Instances[0].InstanceId' --output text)
aws ssm start-session --region ap-southeast-2 --target "$server"
```

## The database, as the read-only user

Forward a local port through the server to the database:

```bash
host=$(aws ssm get-parameter --region ap-southeast-2 --with-decryption \
  --name /concert/production/app/CONCERT_CORE_DATABASE_HOST --query Parameter.Value --output text)
aws ssm start-session --region ap-southeast-2 --target "$server" \
  --document-name AWS-StartPortForwardingSessionToRemoteHost \
  --parameters "{\"host\":[\"$host\"],\"portNumber\":[\"5432\"],\"localPortNumber\":[\"15432\"]}"
```

Then connect to `localhost:15432`, database `concert`, user `concert_readonly`, password from
`/concert/production/server/DATABASE_READONLY_PASSWORD`, SSL required. Only this user: it cannot change anything.

**Never connect to a production store.** A command such as `KEYS` stops it for every Buyer, and a write can lose a
Reservation. Read its numbers on the dashboards (3.26).
