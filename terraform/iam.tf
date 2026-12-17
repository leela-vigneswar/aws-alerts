resource "aws_iam_role" "alert_handler" {
  name = "${local.common_name}-cost-alert-handler" # joindevops-prod-cost-alert-handler

  # This is the trust policy, means Lambda can use this role
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Action = "sts:AssumeRole"
        Effect = "Allow"
        Principal = {
          Service = "lambda.amazonaws.com"
        }
      },
    ]
  })

  tags = merge(
    {
        Name = "${local.common_name}-cost-alert-handler"
    },
    local.common_tags
  )
}

resource "aws_iam_role_policy" "alert_handler" {
  name = "${local.common_name}-cost-alert-handler"
  role = aws_iam_role.alert_handler.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "Logs"
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.alert_handler.arn}:*"
      },
      {
        Sid      = "ReadConfig"
        Effect   = "Allow"
        Action   = "ssm:GetParameter"
        Resource = [aws_ssm_parameter.config.arn, aws_ssm_parameter.wati_api_key.arn]
      },
      {
        Sid      = "DecryptWatiKey"
        Effect   = "Allow"
        Action   = "kms:Decrypt"
        Resource = "*"
        Condition = {
          StringEquals = { "kms:ViaService" = "ssm.ap-south-1.amazonaws.com" }
        }
      },
      {
        Sid      = "RateLimitTable"
        Effect   = "Allow"
        Action   = ["dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:GetItem"]
        Resource = aws_dynamodb_table.main.arn
      }
    ]
  })
}
