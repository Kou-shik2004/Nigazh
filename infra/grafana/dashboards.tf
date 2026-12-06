# The dashboards, from the same files the local Grafana loads. Their data sources are dashboard variables (`prom`,
# `loki`); here each variable starts on Grafana Cloud's own data source instead of the local one's name.
locals {
  dashboard_dir = "${path.module}/../../observability/grafana/dashboards"
  cloud_datasources = {
    prometheus = "grafanacloud-prom"
    loki       = "grafanacloud-logs"
  }
  dashboards = {
    for name in fileset(local.dashboard_dir, "*.json") : trimsuffix(name, ".json") => jsondecode(file("${local.dashboard_dir}/${name}"))
  }
}

resource "grafana_dashboard" "file" {
  for_each = local.dashboards

  folder    = grafana_folder.concert.uid
  overwrite = true
  config_json = jsonencode(merge(each.value, {
    templating = merge(each.value.templating, {
      list = [
        for variable in each.value.templating.list : merge(variable, {
          for key, value in {
            current = {
              selected = true
              text     = try(local.cloud_datasources[variable.query], "")
              value    = try(local.cloud_datasources[variable.query], "")
            }
          } : key => value if variable.type == "datasource"
        })
      ]
    })
  }))
}
