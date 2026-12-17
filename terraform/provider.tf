terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.48.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "2.7.1"
    }
  }

  # remote state storage location
  backend "s3" {
    bucket         = "<TF_STATE_BUCKET>"
    key            = "joindevops-cost-alerts.tfstate"
    region         = "ap-south-1"
    encrypt        = true
    use_lockfile   = true # Enables native S3 state locking (Terraform 1.10+)
  }
}

# Configure the AWS Provider, our alert endpoint lives in Mumbai
provider "aws" {
  region = "ap-south-1"
}

# Member stacks run in us-east-1, so the template and scanner code bucket must be there too
provider "aws" {
  alias  = "us_east_1"
  region = "us-east-1"
}
