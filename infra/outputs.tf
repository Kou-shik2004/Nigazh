output "name_servers" {
  description = "Give these to the domain's registrar."
  value       = aws_route53_zone.main.name_servers
}

# The four repository variables the deploy workflow reads.
output "github_variables" {
  value = {
    AWS_DEPLOY_ROLE_ARN = aws_iam_role.deploy.arn
    AWS_SERVER_ID       = aws_instance.server.id
    AWS_SITE_BUCKET     = aws_s3_bucket.site.bucket
    AWS_DISTRIBUTION_ID = aws_cloudfront_distribution.site.id
    PRODUCTION_SITE_URL = "https://${var.domain}"
  }
}
