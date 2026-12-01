# OpenTofu describes the AWS side of production

Production is about thirty AWS resources: the server, its roles, the database, the bucket, CloudFront with its function
and header policies, DNS, two certificates, the deploy role and a few alarms (design 3.25). They are written in
`infra/` and made with OpenTofu.

## Decision

- **OpenTofu** (MPL-2.0), not Terraform (BUSL). `tofu plan` shows every change before it is made, and one
  `tofu destroy` takes it all down when the credits end, which is the shutdown 3.25 asks for.
- **State in S3** with OpenTofu's own lock file (`use_lockfile`), so no DynamoDB table. The bucket is private,
  versioned and encrypted.
- **Secrets are not written by this code.** `compose/production/put-setting.sh` puts them in the parameter store. The
  database master password is a write-only argument, so it never reaches the state. The one exception is the origin
  secret: CloudFront's configuration holds it, so the state does too.

## Options not taken

- **A script of AWS CLI calls.** No state to keep, but no preview, no record of what exists, and CloudFront's settings
  are long JSON documents to keep by hand.
- **CloudFormation.** Free and with no state file, but CloudFront's certificate would need a second stack in us-east-1,
  and it is longer to write for the same resources.

## Cost

One more tool to install, and a state bucket that must exist before the first run. A change made by hand in the console
shows up as a difference at the next plan.
