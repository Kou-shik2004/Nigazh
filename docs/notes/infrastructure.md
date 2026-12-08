# Infrastructure notes: what broke, and how the tools really behave

One entry per problem met while building [`infra/`](../../infra/README.md): the symptom, the cause, the fix. Decisions
with a trade-off are in the [ADRs](../adr/README.md).

## CloudFront

**`InvalidArgument: The parameter CustomHeaders contains Content-Security-Policy that is a security header and cannot
be set as custom header`** at the first apply of the response headers policy. CloudFront takes
`Content-Security-Policy` only in its own security-headers field (`security_headers_config.content_security_policy`
in OpenTofu), never in `custom_headers_config`. `Content-Security-Policy-Report-Only` is not on that list and stays a
custom header. Seen 1 Dec 2026 with AWS provider 6.74.0.

**Access logs (standard logging v2) are set up in `us-east-1` only**, whatever Region the bucket is in: the delivery
source, destination and delivery are CloudWatch Logs resources in `us-east-1`, and the bucket may be elsewhere (AWS,
"Configure standard logging (v2)"). The bucket policy must allow `delivery.logs.amazonaws.com` to write under
`AWSLogs/<account>/`, as AWS's "Logs sent to Amazon S3" page gives it; CloudFront adds `AWSLogs/<account>/CloudFront/`
itself.

## OpenTofu

**`No value for required variable` for `db_master_password` when applying a saved plan.** The variable is
`ephemeral` (the password never reaches the state or the plan file), so it must be given again at `apply`, even with
a saved plan. Export `TF_VAR_db_master_password` in the same shell for both `plan` and `apply` ([infra/README.md](../../infra/README.md)).

## CloudTrail

**`InsufficientS3BucketPolicyException: Incorrect S3 bucket policy is detected`** when creating the trail. The write
statement named `AWSLogs/<account>/CloudTrail/*`; CloudTrail checks for the path AWS's page gives,
`AWSLogs/<account>/*` ("Amazon S3 bucket policy for CloudTrail"). Use exactly that path, with `aws:SourceArn` set to
the trail's ARN.

## Account limits

**`AccessDenied: Your account must be verified before you can add new CloudFront resources`** on the first
distribution of a new account. AWS lifts it through a support case of type "Account and billing"; it is not a quota
and not a code error. Waits reported by others run from hours to weeks.

## The server's CPU credits

**A deploy failed with `container concert-production-api-1 is unhealthy`, and the site was slow for a day.** The
`t4g.small` runs on standard CPU credits: it earns 24 an hour and is held to 20% of each vCPU once the balance is 0.
Its balance fell from 177.9 (5 Dec) to 0 (7 Dec) on a quiet site; CPU steal then sat at 46-50% every hour, and the API
took about 2 min 30 s to start against a health window of about 40 s. The cause was the job containers' health
check: `python -m src.worker ping <role>` loaded every setting and client to send one ping, about 18 CPU-seconds and
167 MB a run (measured with `getrusage` through Systems Manager), three runs every 30 s. The check is now
`python -m src.ping <role>`, which loads only Celery (about 2.5 CPU-seconds and 49 MB on the same server). The fix
was deployed with the server in unlimited mode for a while, since no credit comes back while the cause runs. Celery
5.8 plans a built-in liveness file for this (celery/celery#10977). Watch `CPUCreditBalance`, not only `CPUUtilization`:
the second held at about 23.8% every hour, which looks harmless but is above the 20% baseline (about 28.6 credits an
hour spent against 24 earned, the 5 an hour the balance lost).

## The proxy's health check and `up --wait`
`docker compose up --wait` stops with an error as soon as a container it waits for is unhealthy; it does not wait for a
later check to pass. Production's proxy was checked through the API (`/api/health`). The deploy restarts the API copies
first, and meanwhile the proxy answers its "back soon" 502, as designed. On 8 Dec that restart took over 30 s, three
failed checks, so the proxy was unhealthy when the deploy reached it, and the deploy failed with the site already back
(the frontend upload was skipped). The proxy now answers `/edge-health` itself, with the same Host and origin-lock
headers, so the check proves Nginx serves with its rendered config and the current secret. The API is proven by its
copies' own checks and the smoke step. Tried on the production image: the check passes with either secret while no API
is reachable, a wrong secret gets 403, and only failed checks are logged.
