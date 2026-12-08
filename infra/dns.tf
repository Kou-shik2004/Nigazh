# The domain's DNS (C8). The registrar points the domain at this zone's name servers (the domain wizard).
resource "aws_route53_zone" "main" {
  name    = var.domain
  comment = "Managed by infra/ (OpenTofu)"
}

# The zone was made on 1 Dec, before the first apply, so that the domain could point at it.
import {
  to = aws_route53_zone.main
  id = "Z0646972G9KV3JYTCLS1"
}

resource "aws_route53_record" "origin" {
  zone_id = aws_route53_zone.main.zone_id
  name    = "origin.${var.domain}"
  type    = "A"
  ttl     = 300
  records = [aws_eip.server.public_ip]
}

resource "aws_route53_record" "site" {
  for_each = toset(["A", "AAAA"])
  zone_id  = aws_route53_zone.main.zone_id
  name     = var.domain
  type     = each.value
  alias {
    name                   = aws_cloudfront_distribution.site.domain_name
    zone_id                = aws_cloudfront_distribution.site.hosted_zone_id
    evaluate_target_health = false
  }
}

resource "aws_route53_record" "mail" {
  for_each = { for r in var.mail_dns_records : "${r.name} ${r.type}" => r }
  zone_id  = aws_route53_zone.main.zone_id
  name     = each.value.name
  type     = each.value.type
  ttl      = 300
  records  = [each.value.value]
}

# CloudFront's certificate: checked through DNS, renewed by AWS while the records stay (H7).
resource "aws_acm_certificate" "site" {
  provider          = aws.us_east_1
  domain_name       = var.domain
  validation_method = "DNS"
  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_route53_record" "site_certificate" {
  for_each = {
    for o in aws_acm_certificate.site.domain_validation_options : o.domain_name => o
  }
  zone_id         = aws_route53_zone.main.zone_id
  name            = each.value.resource_record_name
  type            = each.value.resource_record_type
  records         = [each.value.resource_record_value]
  ttl             = 300
  allow_overwrite = true
}

resource "aws_acm_certificate_validation" "site" {
  provider                = aws.us_east_1
  certificate_arn         = aws_acm_certificate.site.arn
  validation_record_fqdns = [for r in aws_route53_record.site_certificate : r.fqdn]
}

# Clerk's production records (its dashboard, Developer, Domains): public values, added on 1 Dec. `allow_overwrite`
# takes over the records that already exist. `_dmarc` also serves Brevo's mail: one domain has one DMARC record.
resource "aws_route53_record" "clerk" {
  for_each = {
    "clerk"           = { type = "CNAME", value = "frontend-api.clerk.services" }
    "accounts"        = { type = "CNAME", value = "accounts.clerk.services" }
    "clkmail"         = { type = "CNAME", value = "mail.wpvxes4p6jzm.clerk.services" }
    "clk._domainkey"  = { type = "CNAME", value = "dkim1.wpvxes4p6jzm.clerk.services" }
    "clk2._domainkey" = { type = "CNAME", value = "dkim2.wpvxes4p6jzm.clerk.services" }
    "_dmarc"          = { type = "TXT", value = "v=DMARC1; p=none; rua=mailto:rua@dmarc.brevo.com" }
    # Brevo's (its dashboard, Senders, domains).
    "brevo1._domainkey" = { type = "CNAME", value = "b1.nigazh-app.dkim.brevo.com" }
    "brevo2._domainkey" = { type = "CNAME", value = "b2.nigazh-app.dkim.brevo.com" }
  }
  zone_id         = aws_route53_zone.main.zone_id
  name            = "${each.key}.${var.domain}"
  type            = each.value.type
  ttl             = 300
  records         = [each.value.value]
  allow_overwrite = true
}

# The apex TXT set: Route 53 keeps one TXT record set per name, so every apex TXT value lives here. Brevo's proof that
# the domain is ours, and Forward Email's encrypted rule that forwards help@ (V1.1 17).
resource "aws_route53_record" "brevo_code" {
  zone_id         = aws_route53_zone.main.zone_id
  name            = var.domain
  type            = "TXT"
  ttl             = 300
  records         = ["brevo-code:693bc3d8004a4e8d9a2158ac18008b5f", var.forward_email_txt]
  allow_overwrite = true
}

# Mail to the domain goes to Forward Email, which forwards help@ by the rule above (V1.1 17). Both exchanges at
# priority 0, and no other MX record: its FAQ's setup steps (read 8 Dec, page modified 7 Dec).
resource "aws_route53_record" "mx" {
  zone_id = aws_route53_zone.main.zone_id
  name    = var.domain
  type    = "MX"
  ttl     = 300
  records = ["0 mx1.forwardemail.net", "0 mx2.forwardemail.net"]
}

# Only these CAs may issue for the domain and its names (the route53 skill): Amazon for CloudFront's certificate (ACM
# names these four), Let's Encrypt for the origin's (certbot), and Let's Encrypt or Google Trust Services for Clerk's
# clerk. and accounts. names (seen in one report only; both allowed so Clerk's renewals cannot fail).
resource "aws_route53_record" "caa" {
  zone_id = aws_route53_zone.main.zone_id
  name    = var.domain
  type    = "CAA"
  ttl     = 300
  records = [
    "0 issue \"amazon.com\"",
    "0 issue \"amazontrust.com\"",
    "0 issue \"awstrust.com\"",
    "0 issue \"amazonaws.com\"",
    "0 issue \"letsencrypt.org\"",
    "0 issue \"pki.goog\"",
    "0 issuewild \";\"",
  ]
}
