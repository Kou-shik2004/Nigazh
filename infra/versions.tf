# The AWS side of production (design 3.25, ADR 0015). `README.md` says how to run it.
terraform {
  # 1.11 added write-only attributes: the database password never reaches the state.
  required_version = ">= 1.11.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.74.0"
    }
  }
  # The bucket is named at `tofu init` (README), so no account ID is written here. The lock is a file in the bucket.
  backend "s3" {
    key          = "concert/production.tfstate"
    region       = "ap-southeast-2"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = "ap-southeast-2"
  default_tags {
    tags = { app = "concert" }
  }
}

# CloudFront reads its certificate only from us-east-1.
provider "aws" {
  alias  = "us_east_1"
  region = "us-east-1"
  default_tags {
    tags = { app = "concert" }
  }
}

data "aws_caller_identity" "me" {}
