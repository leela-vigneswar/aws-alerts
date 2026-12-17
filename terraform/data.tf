data "aws_caller_identity" "current" {}

data "archive_file" "alert_handler" {
  type        = "zip"
  source_dir  = "${path.module}/../lambda/alert_handler"
  output_path = "${path.module}/build/alert-handler.zip"
  excludes    = ["__pycache__"]
}

data "archive_file" "resource_scanner" {
  type        = "zip"
  source_file = "${path.module}/../lambda/resource_scanner/scanner.py"
  output_path = "${path.module}/build/resource-scanner.zip"
}
