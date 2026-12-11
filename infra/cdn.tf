# The one front door (3.25 C2, frontend design 10): /api/* to the server, everything else from the private bucket.
locals {
  # Frontend design 7, enforced since 18-13 after a week report-only (2 to 10 Dec); the same policy as
  # compose/edge/headers.conf with production's hosts. `lumberjack.razorpay.com` is Razorpay Checkout's tracking beacon,
  # the one host the week's reports named (18-13, Decisions). The `cdn.razorpay.com` folder is Checkout's risk-detection
  # script, which it loads on 5% of page loads (V1.1 23); only that folder, not the whole host. CloudFront allows 1,783 characters here (CloudFront quotas,
  # "Maximum length of the Content-Security-Policy header value", read 10 Dec).
  csp = join("; ", [
    "default-src 'self'",
    "script-src 'self' https://clerk.${var.domain} https://*.protect.clerk.com https://challenges.cloudflare.com https://checkout.razorpay.com https://cdn.razorpay.com/static/cx/razorpay-risk-detection/",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: https://img.clerk.com",
    "font-src 'self'",
    "connect-src 'self' https://clerk.${var.domain} https://*.protect.clerk.com:* https://lumberjack.razorpay.com ${var.csp_sentry_host} ${var.csp_faro_host}",
    "frame-src https://challenges.cloudflare.com https://*.protect.clerk.com https://api.razorpay.com https://checkout.razorpay.com",
    "worker-src 'self' blob:",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    "upgrade-insecure-requests",
    "report-uri ${var.csp_report_uri}",
  ])
}

data "aws_cloudfront_cache_policy" "disabled" {
  name = "Managed-CachingDisabled"
}

data "aws_cloudfront_cache_policy" "optimized" {
  name = "Managed-CachingOptimized"
}

# Every viewer header (Authorization and Host among them), every cookie (__Host-device), and CloudFront-Viewer-Address.
data "aws_cloudfront_origin_request_policy" "api" {
  name = "Managed-AllViewerAndCloudFrontHeaders-2022-06"
}

# The header only CloudFront knows (3.25 C2). Made once in the parameter store; the server reads the same value.
data "aws_ssm_parameter" "origin_verify" {
  name = "/concert/production/edge/ORIGIN_VERIFY_SECRET"
}

resource "aws_cloudfront_origin_access_control" "site" {
  name                              = "concert-site"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

resource "aws_cloudfront_function" "rewrite" {
  name    = "concert-page-rewrite"
  runtime = "cloudfront-js-2.0"
  code    = file("${path.module}/rewrite.js")
}

# The headers of every page and file (3.24, D19). `/api/*` keeps the backend's own.
resource "aws_cloudfront_response_headers_policy" "pages" {
  name = "concert-pages"
  security_headers_config {
    strict_transport_security {
      # A year (3.24, H7: in steps; 300 until 18-13, now that every path is HTTPS). No includeSubDomains or preload: the
      # design names neither, and a subdomain run by an outside service (Brevo's links) may not be HTTPS.
      access_control_max_age_sec = 31536000
      override                   = true
    }
    content_type_options {
      override = true
    }
    referrer_policy {
      referrer_policy = "strict-origin-when-cross-origin"
      override        = true
    }
    # CloudFront takes Content-Security-Policy only here: as a custom header it is refused ("is a security header").
    content_security_policy {
      content_security_policy = local.csp
      override                = true
    }
    # For browsers that ignore frame-ancestors (the cloudfront skill's secure default).
    frame_options {
      frame_option = "DENY"
      override     = true
    }
  }
  # S3's `Server: AmazonS3` names software; removed, CloudFront sends `Server: CloudFront` (D19; AWS re:Post, "How do I
  # remove or modify HTTP response headers in CloudFront?").
  remove_headers_config {
    items {
      header = "Server"
    }
  }
  custom_headers_config {
    items {
      header   = "Permissions-Policy"
      value    = "accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), microphone=(), usb=()"
      override = true
    }
    # V1.1 20: only our own pages load these files and posters, so no other site may embed them (ZAP 90004).
    items {
      header   = "Cross-Origin-Resource-Policy"
      value    = "same-origin"
      override = true
    }
    # V1.1 20: a site that opens ours gets no handle on our window. Not `same-origin`: Razorpay's bank window then
    # loses its opener and stays blank (tried on staging, 10 Dec). No Cross-Origin-Embedder-Policy: both values block
    # Razorpay's Checkout (low-level 10, H11).
    items {
      header   = "Cross-Origin-Opener-Policy"
      value    = "same-origin-allow-popups"
      override = true
    }
  }
}

# The API's answers keep the backend's own headers (D19); only Nginx's `Server: nginx` is removed, as on the pages.
resource "aws_cloudfront_response_headers_policy" "api" {
  name = "concert-api"
  remove_headers_config {
    items {
      header = "Server"
    }
  }
}

resource "aws_cloudfront_distribution" "site" {
  enabled             = true
  aliases             = [var.domain]
  default_root_object = "index.html"
  http_version        = "http2"
  is_ipv6_enabled     = true
  # The cheapest class that has India's edges.
  price_class = "PriceClass_200"

  origin {
    origin_id                = "bucket"
    domain_name              = aws_s3_bucket.site.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.site.id
  }

  origin {
    origin_id   = "server"
    domain_name = "origin.${var.domain}"
    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "https-only"
      origin_ssl_protocols   = ["TLSv1.2"]
      # Low-level 3, Edge and server settings.
      origin_read_timeout      = 30
      origin_keepalive_timeout = 5
    }
    custom_header {
      name  = "X-Origin-Verify"
      value = data.aws_ssm_parameter.origin_verify.value
    }
  }

  default_cache_behavior {
    target_origin_id           = "bucket"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.optimized.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.pages.id
    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.rewrite.arn
    }
  }

  ordered_cache_behavior {
    path_pattern               = "/api/*"
    target_origin_id           = "server"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods             = ["GET", "HEAD"]
    cache_policy_id            = data.aws_cloudfront_cache_policy.disabled.id
    origin_request_policy_id   = data.aws_cloudfront_origin_request_policy.api.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.api.id
  }

  ordered_cache_behavior {
    path_pattern               = "/posters/*"
    target_origin_id           = "bucket"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    cache_policy_id            = data.aws_cloudfront_cache_policy.optimized.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.pages.id
  }

  # No custom_error_response: it would turn the API's 401, 403 and 404 into HTML (frontend design 10).

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    acm_certificate_arn      = aws_acm_certificate_validation.site.certificate_arn
    ssl_support_method       = "sni-only"
    minimum_protocol_version = "TLSv1.2_2021"
  }
}

# Access logs (standard logging v2) to the logs bucket. CloudFront's logging API lives in us-east-1 only; the bucket
# stays in Sydney (cross-Region delivery to S3 is supported). No charge for delivery to S3, only its storage.
resource "aws_cloudwatch_log_delivery_source" "site" {
  region       = "us-east-1"
  name         = "concert-site"
  log_type     = "ACCESS_LOGS"
  resource_arn = aws_cloudfront_distribution.site.arn
}

resource "aws_cloudwatch_log_delivery_destination" "logs_bucket" {
  region        = "us-east-1"
  name          = "concert-logs-bucket"
  output_format = "w3c"
  delivery_destination_configuration {
    destination_resource_arn = aws_s3_bucket.logs.arn
  }
}

resource "aws_cloudwatch_log_delivery" "site" {
  region                   = "us-east-1"
  delivery_source_name     = aws_cloudwatch_log_delivery_source.site.name
  delivery_destination_arn = aws_cloudwatch_log_delivery_destination.logs_bucket.arn
  # AWS's default fields for CloudFront (DescribeConfigurationTemplates, read 10 Dec), in its order, less three that
  # carry what a person typed: `cs-uri-query` (the Admin's account search sends `?email=`), `cs(Referer)` (the page's
  # own address, query included: the referrer policy sends it whole on same-site calls) and `cs(Cookie)` (V1.1 21).
  # A change updates the delivery in place (UpdateDeliveryConfiguration).
  record_fields = [
    "date", "time", "x-edge-location", "sc-bytes", "c-ip", "cs-method", "cs(Host)", "cs-uri-stem", "sc-status",
    "cs(User-Agent)", "x-edge-result-type", "x-edge-request-id", "x-host-header", "cs-protocol", "cs-bytes",
    "time-taken", "x-forwarded-for", "ssl-protocol", "ssl-cipher", "x-edge-response-result-type",
    "cs-protocol-version", "fle-status", "fle-encrypted-fields", "c-port", "time-to-first-byte",
    "x-edge-detailed-result-type", "sc-content-type", "sc-content-len", "sc-range-start", "sc-range-end",
  ]
  depends_on = [aws_s3_bucket_policy.logs]
}
