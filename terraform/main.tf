# ---------------------------------------------------------------- DynamoDB
# rate limits, phone -> account links, duplicate checks. Old items expire with TTL.
resource "aws_dynamodb_table" "main" {
  name         = "${local.common_name}-cost-alerts" # joindevops-prod-cost-alerts
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"

  attribute {
    name = "pk"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  tags = merge(
    {
        Name = "${local.common_name}-cost-alerts"
    },
    local.common_tags
  )
}

# ---------------------------------------------------------------- Lambda
resource "aws_cloudwatch_log_group" "alert_handler" {
  name              = "/aws/lambda/${local.common_name}-cost-alert-handler"
  retention_in_days = 30
}

resource "aws_lambda_function" "alert_handler" {
  function_name    = "${local.common_name}-cost-alert-handler"
  role             = aws_iam_role.alert_handler.arn
  runtime          = "python3.13"
  handler          = "handler.lambda_handler"
  filename         = data.archive_file.alert_handler.output_path
  source_code_hash = data.archive_file.alert_handler.output_base64sha256
  timeout          = 30
  memory_size      = 256

  environment {
    variables = {
      TABLE_NAME        = aws_dynamodb_table.main.name
      CONFIG_PARAM      = aws_ssm_parameter.config.name
      WATI_KEY_PARAM    = aws_ssm_parameter.wati_api_key.name
      WATI_API_ENDPOINT = var.wati_api_endpoint
      DRY_RUN           = var.dry_run
      ADMIN_PHONE       = var.admin_phone
      TEMPLATE_BUDGET   = var.template_budget
      TEMPLATE_RESOURCE = var.template_resource
      TEMPLATE_WELCOME  = var.template_welcome
      TEMPLATE_ADMIN    = var.template_admin
      TOPIC_PREFIX      = "${var.project}-" # member topics: joindevops-<BATCH>-<PHONE>
    }
  }

  depends_on = [aws_cloudwatch_log_group.alert_handler]

  tags = merge(
    {
        Name = "${local.common_name}-cost-alert-handler"
    },
    local.common_tags
  )
}

# ---------------------------------------------------------------- API Gateway (public HTTPS endpoint for SNS)
resource "aws_apigatewayv2_api" "main" {
  name          = "${local.common_name}-cost-alerts"
  protocol_type = "HTTP"

  tags = merge(
    {
        Name = "${local.common_name}-cost-alerts"
    },
    local.common_tags
  )
}

resource "aws_apigatewayv2_integration" "alert_handler" {
  api_id                 = aws_apigatewayv2_api.main.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.alert_handler.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "sns" {
  api_id    = aws_apigatewayv2_api.main.id
  route_key = "POST /sns"
  target    = "integrations/${aws_apigatewayv2_integration.alert_handler.id}"
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.main.id
  name        = "$default"
  auto_deploy = true

  # caps abuse of the public URL
  default_route_settings {
    throttling_burst_limit = 50
    throttling_rate_limit  = 20
  }
}

resource "aws_lambda_permission" "apigw" {
  statement_id  = "AllowApiGateway"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.alert_handler.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.main.execution_arn}/*/*"
}

# ---------------------------------------------------------------- public bucket (us-east-1): member template + scanner code
resource "aws_s3_bucket" "public" {
  provider = aws.us_east_1
  bucket   = local.public_bucket

  tags = merge(
    {
        Name = local.public_bucket
    },
    local.common_tags
  )
}

resource "aws_s3_bucket_ownership_controls" "public" {
  provider = aws.us_east_1
  bucket   = aws_s3_bucket.public.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

# allow a public-read bucket policy (only this bucket)
resource "aws_s3_bucket_public_access_block" "public" {
  provider                = aws.us_east_1
  bucket                  = aws_s3_bucket.public.id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = false
  restrict_public_buckets = false
}

# anyone can read the template and scanner zip, nobody else can write
resource "aws_s3_bucket_policy" "public" {
  provider = aws.us_east_1
  bucket   = aws_s3_bucket.public.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "PublicRead"
        Effect    = "Allow"
        Principal = "*"
        Action    = "s3:GetObject"
        Resource  = [
          "${aws_s3_bucket.public.arn}/member-stack.yaml",
          "${aws_s3_bucket.public.arn}/scanner/*"
        ]
      }
    ]
  })

  depends_on = [aws_s3_bucket_public_access_block.public]
}

resource "aws_s3_object" "scanner" {
  provider    = aws.us_east_1
  bucket      = aws_s3_bucket.public.id
  key         = local.scanner_key
  source      = data.archive_file.resource_scanner.output_path
  source_hash = data.archive_file.resource_scanner.output_md5
}

resource "aws_s3_object" "member_template" {
  provider     = aws.us_east_1
  bucket       = aws_s3_bucket.public.id
  key          = "member-stack.yaml"
  content      = local.member_template
  content_type = "text/yaml"

  depends_on = [aws_s3_object.scanner]
}
