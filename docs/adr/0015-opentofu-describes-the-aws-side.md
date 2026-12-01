# OpenTofu describes the AWS side of production

Production is about thirty AWS resources: the server, its roles, the database, the bucket, CloudFront with its function
and header policies, DNS, two certificates, the deploy role and a few alarms (design 3.25). They are written in
`infra/` and made with OpenTofu.

## Decision

- **OpenTofu** (MPL-2.0), open source under the Linux Foundation. `tofu plan` shows every change before it is made, and one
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

- **Pulumi** (Apache-2.0). The same resources in Python or TypeScript, with real loops, functions and unit tests, and
  it can now also read HCL. Not taken: for about thirty fixed resources, a declarative file is easier to review than a
  program, and job postings name the Terraform language far more often (prepare.sh counted Terraform in 58% of 60,150
  DevOps postings on 17 Nov 2026; levstack.io puts it at about three times Pulumi).
- **AWS CDK** (Apache-2.0). TypeScript or Python that turns into CloudFormation, so it has the same second stack in
  us-east-1 for CloudFront's certificate, AWS only, and slower deploys.
- **Terraform** itself. The same language and providers, and the Community Edition CLI is free for this project: its
  BUSL licence (since August 2023) forbids only offering a product that competes with HashiCorp. So the licence is a
  preference for an open-source tool with neutral governance, not a blocker; HashiCorp also archived CDK for Terraform
  in December 2025. OpenTofu is a CNCF Sandbox project (over 10 million
  downloads by October 2026) and has features Terraform's free version lacks, such as state encryption.

Writing HCL for OpenTofu is the same skill as writing it for Terraform, so the work counts as Terraform experience.

Sources (1 Dec 2026): pulumi.com/blog/best-terraform-alternatives, cncf.io OpenTofu Day post (2 Oct 2026),
techlusion.io Terraform vs CDK vs Pulumi 2026, prepare.sh DevOps job market 2026, levstack.io IaC resume guide.

## Cost

One more tool to install, and a state bucket that must exist before the first run. A change made by hand in the console
shows up as a difference at the next plan.
