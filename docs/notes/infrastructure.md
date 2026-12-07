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
