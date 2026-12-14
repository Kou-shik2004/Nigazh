# The AWS-side alerts (low-level 7): email through SNS. Grafana does not read CloudWatch (its reads cost money).
resource "aws_sns_topic" "alerts" {
  name = "concert-alerts"
}

# AWS sends a confirmation mail first; nothing arrives until its link is clicked.
resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

data "aws_iam_policy_document" "alerts_topic" {
  statement {
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.alerts.arn]
    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com", "cloudwatch.amazonaws.com"]
    }
    # Only this account's rules and alarms may publish (confused deputy, the aws-iam skill).
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.me.account_id]
    }
  }
}

resource "aws_sns_topic_policy" "alerts" {
  arn    = aws_sns_topic.alerts.arn
  policy = data.aws_iam_policy_document.alerts_topic.json
}

# A failed backup. The backup category also reports every daily start (0001) and finish (0002), so those two are left
# out; AWS lists no event ID for a failed one.
resource "aws_cloudwatch_event_rule" "backup" {
  name = "concert-database-backup-or-failure"
  event_pattern = jsonencode({
    source      = ["aws.rds"]
    detail-type = ["RDS DB Instance Event"]
    resources   = [aws_db_instance.main.arn]
    detail = {
      EventCategories = ["backup", "failure"]
      EventID         = [{ "anything-but" = ["RDS-EVENT-0001", "RDS-EVENT-0002"] }]
    }
  })
}

resource "aws_cloudwatch_event_target" "backup" {
  rule = aws_cloudwatch_event_rule.backup.name
  arn  = aws_sns_topic.alerts.arn
}

resource "aws_cloudwatch_metric_alarm" "database_cpu" {
  alarm_name          = "concert-database-cpu"
  alarm_description   = "RDS CPU above 80% for 15 minutes. See docs/runbooks/database-busy-or-full.md"
  namespace           = "AWS/RDS"
  metric_name         = "CPUUtilization"
  dimensions          = { DBInstanceIdentifier = aws_db_instance.main.identifier }
  statistic           = "Average"
  comparison_operator = "GreaterThanThreshold"
  threshold           = 80
  period              = 300
  evaluation_periods  = 3
  # No CPU figure does not mean a busy database: a stopped one (the sleeping database) sends none. A database that is
  # really down makes health answer 503, which fires Grafana's "Site down"; the RDS event rule reports its failures.
  treat_missing_data = "notBreaching"
  alarm_actions      = [aws_sns_topic.alerts.arn]
  ok_actions         = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "database_storage" {
  alarm_name          = "concert-database-storage"
  alarm_description   = "RDS free storage under 25% of 20 GB. See docs/runbooks/database-busy-or-full.md"
  namespace           = "AWS/RDS"
  metric_name         = "FreeStorageSpace"
  dimensions          = { DBInstanceIdentifier = aws_db_instance.main.identifier }
  statistic           = "Minimum"
  comparison_operator = "LessThanThreshold"
  threshold           = 5 * 1024 * 1024 * 1024
  period              = 300
  evaluation_periods  = 1
  # RDS reports this every period only while it runs: a database stopped on purpose (the sleeping database) sends none,
  # so no figure is not a full disk. A database that is really down is caught by Grafana's "Site down".
  treat_missing_data = "notBreaching"
  alarm_actions      = [aws_sns_topic.alerts.arn]
  ok_actions         = [aws_sns_topic.alerts.arn]
}

# db.t4g.micro has 1 GiB; under 10% of it free, Postgres starts to swap (the rds-oss skill names this metric).
resource "aws_cloudwatch_metric_alarm" "database_memory" {
  alarm_name          = "concert-database-memory"
  alarm_description   = "RDS freeable memory under 100 MiB for 15 minutes. See docs/runbooks/database-busy-or-full.md"
  namespace           = "AWS/RDS"
  metric_name         = "FreeableMemory"
  dimensions          = { DBInstanceIdentifier = aws_db_instance.main.identifier }
  statistic           = "Minimum"
  comparison_operator = "LessThanThreshold"
  threshold           = 100 * 1024 * 1024
  period              = 300
  evaluation_periods  = 3
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

# A failed EC2 status check: the host or the server's own system is broken (the EC2 launch skill). 2 of 2 minutes,
# so one late figure does not page.
resource "aws_cloudwatch_metric_alarm" "server_status" {
  alarm_name          = "concert-server-status-check"
  alarm_description   = "The server failed an EC2 status check for 2 minutes."
  namespace           = "AWS/EC2"
  metric_name         = "StatusCheckFailed"
  dimensions          = { InstanceId = aws_instance.server.id }
  statistic           = "Maximum"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1
  period              = 60
  evaluation_periods  = 2
  # A running server reports every minute: no figure means it is stopped or gone.
  treat_missing_data = "breaching"
  alarm_actions      = [aws_sns_topic.alerts.arn]
  ok_actions         = [aws_sns_topic.alerts.arn]
}
