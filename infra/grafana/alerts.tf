# The alert rules, read from the repo's files (low-level 7: "D uploads the same files to Grafana Cloud"). Each rule of
# Grafana's file format becomes one rule of the new alerting API (`rules.alerting.grafana.app/v1beta1`; the old
# provisioning API is deprecated): `data` becomes `expressions` keyed by `refId`, with the rule's `condition` as the
# source; the group's interval becomes each rule's trigger interval. A rule deleted from a file is deleted here.
locals {
  alert_files = [
    # The local Grafana reads its Prometheus data source's UID from the environment; Grafana Cloud's is fixed.
    replace(file("${path.module}/../../observability/grafana/alerting/concert.yaml"), "$${CONCERT_PROMETHEUS_UID}", "grafanacloud-prom"),
    file("${path.module}/../../observability/grafana/cloud/alerts.yaml"),
  ]
  alert_rules = merge(flatten([
    for text in local.alert_files : [
      for group in yamldecode(text).groups : {
        for rule in group.rules : rule.uid => merge(rule, { interval = group.interval })
      }
    ]
  ])...)
}

resource "grafana_folder" "concert" {
  uid   = "concert"
  title = "Concert"
}

resource "grafana_apps_rules_alertrule_v1beta1" "rule" {
  for_each = local.alert_rules

  metadata {
    uid        = each.key
    folder_uid = grafana_folder.concert.uid
  }
  spec {
    title          = each.value.title
    for            = each.value.for
    no_data_state  = each.value.noDataState
    exec_err_state = each.value.execErrState
    annotations    = each.value.annotations
    labels         = each.value.labels
    paused         = false
    trigger {
      interval = each.value.interval
    }
    # Every field of an expression is set (the provider's rule); a query has a time range, an expression none.
    expressions = {
      for step in each.value.data : step.refId => {
        model          = jsonencode(step.model)
        datasource_uid = step.datasourceUid
        query_type     = ""
        source         = step.refId == each.value.condition
        relative_time_range = try({
          from = "${step.relativeTimeRange.from}s"
          to   = "${step.relativeTimeRange.to}s"
        }, null)
      }
    }
  }
}
