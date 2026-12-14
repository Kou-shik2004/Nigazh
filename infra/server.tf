data "aws_ssm_parameter" "ubuntu" {
  name = "/aws/service/canonical/ubuntu/server/24.04/stable/current/arm64/hvm/ebs-gp3/ami-id"
}

data "aws_iam_policy_document" "server_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "server" {
  name               = "concert-server"
  assume_role_policy = data.aws_iam_policy_document.server_assume.json
}

# Systems Manager: the deploy's commands and Koushik's shell, with no open port.
resource "aws_iam_role_policy_attachment" "server_ssm" {
  role       = aws_iam_role.server.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

data "aws_iam_policy_document" "server" {
  # The app's Posters, with the server's role and no stored key (low-level 6).
  statement {
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${aws_s3_bucket.site.arn}/posters/*"]
  }
  statement {
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.site.arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["posters/*"]
    }
  }
  # The files of a deploy.
  statement {
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.site.arn}/deploy/*"]
  }
  # The settings and secrets (D20, 3.24).
  statement {
    actions   = ["ssm:GetParametersByPath"]
    resources = ["arn:aws:ssm:ap-southeast-2:${data.aws_caller_identity.me.account_id}:parameter/concert/production*"]
  }
  # The origin certificate's DNS check (H7): only the one TXT name, only in our zone.
  statement {
    actions   = ["route53:ListHostedZones", "route53:GetChange"]
    resources = ["*"]
  }
  statement {
    actions   = ["route53:ChangeResourceRecordSets"]
    resources = [aws_route53_zone.main.arn]
    condition {
      test     = "ForAllValues:StringEquals"
      variable = "route53:ChangeResourceRecordSetsNormalizedRecordNames"
      values   = ["_acme-challenge.origin.${var.domain}"]
    }
    condition {
      test     = "ForAllValues:StringEquals"
      variable = "route53:ChangeResourceRecordSetsRecordTypes"
      values   = ["TXT"]
    }
  }
  # A failed certificate renewal emails (H7).
  statement {
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.alerts.arn]
  }
  # The database's power (the sleeping database): read, start and stop this one database only.
  statement {
    actions   = ["rds:DescribeDBInstances", "rds:StartDBInstance", "rds:StopDBInstance"]
    resources = [aws_db_instance.main.arn]
  }
}

resource "aws_iam_role_policy" "server" {
  name   = "concert-server"
  role   = aws_iam_role.server.id
  policy = data.aws_iam_policy_document.server.json
}

resource "aws_iam_instance_profile" "server" {
  name = "concert-server"
  role = aws_iam_role.server.name
}

resource "aws_instance" "server" {
  ami                    = data.aws_ssm_parameter.ubuntu.insecure_value
  instance_type          = "t4g.small"
  subnet_id              = data.aws_subnets.default.ids[0]
  vpc_security_group_ids = [aws_security_group.server.id]
  iam_instance_profile   = aws_iam_instance_profile.server.name
  user_data              = file("${path.module}/user-data.sh")
  # A stray terminate cannot remove the server (the EC2 launch skill, production). Shut down: README.
  disable_api_termination = true

  # t4g's default is "unlimited", which bills for CPU past its share. "standard" slows down instead.
  credit_specification {
    cpu_credits = "standard"
  }

  # IMDSv2 only. Two hops, so a container can take the server's role (boto3, certbot).
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = 20
    encrypted   = true
  }

  tags = { Name = "concert-server" }

  lifecycle {
    # A newer Ubuntu image must not replace the running server by surprise.
    ignore_changes = [ami, user_data]
  }
}

# A stable address for origin.<domain>.
resource "aws_eip" "server" {
  domain   = "vpc"
  instance = aws_instance.server.id
}
