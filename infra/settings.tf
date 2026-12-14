# The settings the app reads that only this code knows. Secrets are never written here: `put-settings.sh` puts them.
locals {
  app_settings = {
    CONCERT_CORE_DATABASE_HOST            = aws_db_instance.main.address
    CONCERT_CORE_ALLOWED_HOSTS            = jsonencode([var.domain, "127.0.0.1"])
    CONCERT_ACCOUNTS_AUTHORIZED_PARTIES   = jsonencode(["https://${var.domain}"])
    CONCERT_ACCOUNTS_CLERK_ISSUER         = "https://clerk.${var.domain}"
    CONCERT_NOTIFICATIONS_PUBLIC_BASE_URL = "https://${var.domain}"
    CONCERT_NOTIFICATIONS_SENDER_ADDRESS  = "tickets@${var.domain}"
    CONCERT_SHOWS_POSTERS_PUBLIC_BASE_URL = "https://${var.domain}"
    CONCERT_SHOWS_POSTERS_BUCKET          = aws_s3_bucket.site.bucket
    CONCERT_QUEUE_TURNSTILE_HOSTNAME      = var.domain
    # HSTS on the API's answers: a year, as on the pages (3.24, 18-13).
    CONCERT_CORE_HSTS_MAX_AGE_SECONDS = "31536000"
    # The shared demo Buyer (3.27), whose Bookings job 16 cancels each night.
    CONCERT_BOOKINGS_DEMO_BUYER_EMAIL = "demo-buyer@${var.domain}"
    # The two demo logins, which a visitor must not delete (V1.1 03).
    CONCERT_ACCOUNTS_DEMO_EMAILS = jsonencode(["demo-buyer@${var.domain}", "demo-organizer@${var.domain}"])
    # The database's power (the sleeping database): health says `asleep`, not `down`, while RDS has it stopped.
    CONCERT_CORE_DATABASE_INSTANCE_ID = aws_db_instance.main.identifier
  }
  server_settings = {
    DOMAIN           = var.domain
    ALERTS_TOPIC_ARN = aws_sns_topic.alerts.arn
    CSP_REPORT_URI   = var.csp_report_uri
  }
}

resource "aws_ssm_parameter" "app" {
  for_each = local.app_settings
  name     = "/concert/production/app/${each.key}"
  type     = "String"
  value    = each.value
}

resource "aws_ssm_parameter" "server" {
  for_each = local.server_settings
  name     = "/concert/production/server/${each.key}"
  type     = "String"
  value    = each.value
}
