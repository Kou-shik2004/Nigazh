# What GitHub's sign-in may do: Nigazh's main branch only (D31, low-level 10 H6). No AWS key is stored in GitHub.
resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

data "aws_iam_policy_document" "deploy_assume" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    # StringEquals, no wildcard: another branch, a pull request or a fork has another subject.
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      # The old name too, only while the rename to Nigazh (2 Dec) is under way; removed right after.
      values = [
        "${var.github_subject}:ref:refs/heads/main",
        "repo:Kou-shik2004@109598073/BMS@1465137225:ref:refs/heads/main",
      ]
    }
  }
}

resource "aws_iam_role" "deploy" {
  name               = "concert-deploy"
  assume_role_policy = data.aws_iam_policy_document.deploy_assume.json
}

data "aws_iam_policy_document" "deploy" {
  statement {
    actions = ["ssm:SendCommand"]
    resources = [
      aws_instance.server.arn,
      "arn:aws:ssm:ap-southeast-2::document/AWS-RunShellScript",
    ]
  }
  # Reading a command's result has no resource to name.
  statement {
    actions   = ["ssm:GetCommandInvocation"]
    resources = ["*"]
  }
  # The frontend build and the deploy's server files; never the Posters.
  statement {
    actions = ["s3:PutObject", "s3:GetObject"]
    resources = [for path in ["index.html", "assets/*", "builds/*", "deploy/*", "*.*"] :
    "${aws_s3_bucket.site.arn}/${path}"]
  }
  # Pruning old builds' files (frontend design 10).
  statement {
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.site.arn]
  }
  statement {
    actions   = ["s3:DeleteObject"]
    resources = ["${aws_s3_bucket.site.arn}/assets/*"]
  }
  statement {
    effect    = "Deny"
    actions   = ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"]
    resources = ["${aws_s3_bucket.site.arn}/posters/*"]
  }
  statement {
    actions   = ["cloudfront:CreateInvalidation", "cloudfront:GetInvalidation"]
    resources = [aws_cloudfront_distribution.site.arn]
  }
}

resource "aws_iam_role_policy" "deploy" {
  name   = "concert-deploy"
  role   = aws_iam_role.deploy.id
  policy = data.aws_iam_policy_document.deploy.json
}
