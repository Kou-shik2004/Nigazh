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
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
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
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}
