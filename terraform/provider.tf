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
    bucket         = "alerts-terraform-state"
    key            = "joindevops-cost-alerts.tfstate"
    region         = "us-east-1"
    encrypt        = true
    use_lockfile   = true # Enables native S3 state locking (Terraform 1.10+)
  }
}

# Configure the AWS Provider. Everything runs in us-east-1, the same region as the member stacks.
provider "aws" {
  region = "us-east-1"
}
