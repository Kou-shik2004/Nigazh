# Who hears an alert (low-level 7): a critical one is a push on the Grafana IRM phone app, a warning an email. The
# rules carry `severity`; the policy routes on it.

# IRM: the integration Grafana Alerting sends to, and its escalation, which notifies one person with their
# "important" notification rules (a louder push; set in the IRM app on the phone).
data "grafana_oncall_user" "on_call" {
  username = var.irm_username
}

resource "grafana_oncall_escalation_chain" "critical" {
  name = "Concert critical"
}

resource "grafana_oncall_escalation" "notify" {
  escalation_chain_id = grafana_oncall_escalation_chain.critical.id
  type                = "notify_persons"
  important           = true
  persons_to_notify   = [data.grafana_oncall_user.on_call.id]
  position            = 0
}

resource "grafana_oncall_integration" "alerting" {
  name = "Concert alerts"
  type = "grafana_alerting"
  default_route {
    escalation_chain_id = grafana_oncall_escalation_chain.critical.id
  }
}

resource "grafana_contact_point" "critical" {
  name = "Concert critical (IRM)"
  oncall {
    url = grafana_oncall_integration.alerting.link
  }
}

resource "grafana_contact_point" "warning" {
  name = "Concert warning (email)"
  email {
    addresses = [var.alert_email]
  }
}

# The stack's one policy tree. Its root keeps the stack's own receiver, `empty` (no integration, made by Grafana
# Cloud): Grafana Cloud's knowledge-graph rules ("Asserts", about 200) notify nobody, as before 18-09. Our rules are
# matched by their folder; a critical one goes to IRM, anything else is emailed.
resource "grafana_notification_policy" "tree" {
  contact_point = "empty"
  group_by      = ["grafana_folder", "alertname"]

  policy {
    contact_point = grafana_contact_point.warning.name
    group_by      = ["alertname"]
    matcher {
      label = "grafana_folder"
      match = "="
      value = grafana_folder.concert.title
    }

    policy {
      contact_point = grafana_contact_point.critical.name
      group_by      = ["alertname"]
      matcher {
        label = "severity"
        match = "="
        value = "critical"
      }
    }
  }
}
