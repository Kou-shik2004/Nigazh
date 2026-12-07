# OpenTofu describes the AWS side of production

Status: accepted on 1 Dec 2026.

## Context

Production is about thirty AWS resources: the server and its roles, the database, the bucket, CloudFront with its
function and header policies, DNS, two certificates, the deploy role and a few alarms. They have to be made, changed
and reviewed safely, and taken down in one step when the free credits end.

## Decision

The resources are written in [`infra/`](../../infra/) and made with OpenTofu (MPL-2.0, open source under the Linux
Foundation). `tofu plan` shows every change before it is made, and one `tofu destroy` takes it all down.

- State is kept in S3 with OpenTofu's own lock file (`use_lockfile`), so no DynamoDB table is needed. The bucket is
  private, versioned and encrypted.
- Secrets are not written by this code. [`put-setting.sh`](../../compose/production/put-setting.sh) puts them in the
  parameter store. The database master password is a write-only argument (`password_wo`), so it never reaches the
  state. The one exception is the origin secret: CloudFront's configuration holds it, so the state does too.

## Options considered

- A script of AWS CLI calls: no state to keep, but no preview, no record of what exists, and CloudFront's settings are
  long JSON documents to keep by hand.
- CloudFormation: free and with no state file, but CloudFront's certificate would need a second stack in us-east-1,
  and it is longer to write for the same resources.
- Pulumi (Apache-2.0): the same resources in Python or TypeScript, with loops, functions and unit tests. For about
  thirty fixed resources, a declarative file is easier to review than a program, and job postings name the Terraform
  language far more often (Terraform appeared in 58% of 60,150 DevOps postings counted by prepare.sh on 17 Nov 2026).
- AWS CDK (Apache-2.0): it turns into CloudFormation, so it has the same second stack for CloudFront's certificate,
  and it is AWS only.
- Terraform itself: the same language and providers, and its BUSL licence does not block this project. OpenTofu was
  chosen for its open-source licence and neutral governance, and for features Terraform's free version lacks, such as
  state encryption. Writing HCL for OpenTofu is the same skill as writing it for Terraform.

Sources, read 1 Dec 2026: pulumi.com's "best Terraform alternatives", the CNCF's OpenTofu Day post (2 Oct 2026),
techlusion.io's Terraform vs CDK vs Pulumi 2026, prepare.sh's DevOps job market 2026, levstack.io's IaC resume guide.

## Consequences

One more tool to install, and a state bucket that must exist before the first run. A change made by hand in the AWS
console shows up as a difference at the next plan.
