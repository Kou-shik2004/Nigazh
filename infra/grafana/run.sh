#!/usr/bin/env bash
# OpenTofu on infra/grafana, with the two Grafana tokens read from the parameter store for this run only (they are
# kept under /concert/grafana/, which the server's role cannot read; put there by Koushik's Grafana wizard).
# Run from anywhere, signed in with `aws login --profile concert`:
#   infra/grafana/run.sh init        # once; finds the state bucket itself
#   infra/grafana/run.sh plan
#   infra/grafana/run.sh apply
set -euo pipefail
cd "$(dirname "$0")/../.."
export AWS_PROFILE=${AWS_PROFILE:-concert}
get() {
  aws ssm get-parameter --region ap-southeast-2 --with-decryption --name "/concert/grafana/$1" \
    --query Parameter.Value --output text
}
command=${1:?usage: infra/grafana/run.sh init|plan|apply|<tofu command> [arguments]}
shift
if [ "$command" = init ]; then
  account=$(aws sts get-caller-identity --query Account --output text)
  [ -n "$account" ] || { echo "no AWS account: run aws login --profile concert" >&2; exit 1; }
  exec tofu -chdir=infra/grafana init -backend-config="bucket=concert-tofu-state-$account" "$@"
fi
auth=$(get SERVICE_ACCOUNT_TOKEN)
[ -n "$auth" ] || { echo "empty /concert/grafana/SERVICE_ACCOUNT_TOKEN" >&2; exit 1; }
sm=$(get SM_ACCESS_TOKEN)
[ -n "$sm" ] || { echo "empty /concert/grafana/SM_ACCESS_TOKEN" >&2; exit 1; }
export GRAFANA_AUTH=$auth
export GRAFANA_SM_ACCESS_TOKEN=$sm
case "$command" in
  plan | apply | destroy | import | refresh) exec tofu -chdir=infra/grafana "$command" -var-file=production.tfvars "$@" ;;
  *) exec tofu -chdir=infra/grafana "$command" "$@" ;;
esac
