# The AWS side of production

OpenTofu describes everything production runs on in AWS: the server, the database, CloudFront, DNS, the buckets, the
alarms and the deploy role. Why OpenTofu is in [ADR 0015](../docs/adr/0015-opentofu-describes-the-aws-side.md), and the
system it builds is in [DESIGN.md](../DESIGN.md). What the AWS free plan refuses is in
[aws-free-plan-limits.md](../docs/runbooks/aws-free-plan-limits.md); the first deploy, step by step, is
[first-deploy.md](../docs/runbooks/first-deploy.md).

## Once, before the first run

1. Sign in: `aws login --profile concert --region ap-southeast-2` (the project's sign-in, lasts 12 hours), then
   `export AWS_PROFILE=concert` in that shell. Every command here and in the runbooks needs it.
2. Install OpenTofu 1.11 or newer.
3. Make the state bucket:

   ```bash
   account=$(aws sts get-caller-identity --query Account --output text)
   bucket=concert-tofu-state-$account
   aws s3api create-bucket --bucket "$bucket" --region ap-southeast-2 \
     --create-bucket-configuration LocationConstraint=ap-southeast-2
   aws s3api put-public-access-block --bucket "$bucket" --public-access-block-configuration \
     BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
   aws s3api put-bucket-versioning --bucket "$bucket" --versioning-configuration Status=Enabled
   ```

4. Make the origin secret, which this code reads: `compose/production/put-setting.sh edge/ORIGIN_VERIFY_SECRET --generate`.
5. `tofu -chdir=infra init -backend-config="bucket=$bucket"`.

## Each run

The values of this account go in `infra/production.tfvars` (not committed): `domain`, `alert_email`,
`csp_report_uri`, `csp_sentry_host`, `csp_faro_host`, and `mail_dns_records` once Brevo has shown them.

The database master password is given each time, from the parameter store, and is never written down:

```bash
export TF_VAR_db_master_password=$(aws ssm get-parameter --region ap-southeast-2 --with-decryption \
  --name /concert/production/server/DATABASE_MASTER_PASSWORD --query Parameter.Value --output text)
tofu -chdir=infra plan -var-file=production.tfvars
tofu -chdir=infra apply -var-file=production.tfvars
```

Read the plan before saying yes. A plan that replaces the server or the database is a mistake unless it was meant.

The DNS zone of `nigazh.app` was made by hand before the first apply, and the registrar (name.com) points at it;
`dns.tf` imports it. `domain` in `production.tfvars` is `nigazh.app`.

## Grafana Cloud (`infra/grafana/`)

A second root with its own state (`concert/grafana.tfstate`, same bucket): production's alert rules and dashboards,
read from the same repo files the local Grafana loads (`observability/grafana/alerting/`, `dashboards/`), plus what
exists only in Grafana Cloud (`observability/grafana/cloud/alerts.yaml`: Site down and the usage warning; the uptime
check; the contact points and the policy). Its two tokens live under `/concert/grafana/` in the parameter store, which
the server cannot read; `infra/grafana/run.sh` reads them for the run. The values go in
`infra/grafana/production.tfvars` (not committed): `grafana_url`, `sm_url`, `site_url`, `alert_email`, `irm_username`.

```bash
infra/grafana/run.sh init     # once
infra/grafana/run.sh plan
infra/grafana/run.sh apply
```
A change to an alert or dashboard file is shown on the local stack first, then planned and applied here. This root
has not been applied yet: the rules run on staging's Grafana until it is.

## Shut down (when the credits end)

1. Set `deletion_protection = false` in `database.tf` and `disable_api_termination = false` in `server.tf`, and apply.
2. Empty the site and logs buckets: `aws s3 rm s3://<bucket> --recursive` for each.
3. `tofu -chdir=infra destroy -var-file=production.tfvars`. The database leaves a last snapshot, `concert-final`.
4. Delete the parameters under `/concert/production`, the state bucket, and the snapshot when it is no longer wanted.
