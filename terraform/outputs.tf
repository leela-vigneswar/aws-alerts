output "webhook_url" {
  value = local.webhook_url
}

output "member_template_url" {
  value = local.template_url
}

# share this link with community members
output "launch_stack_url" {
  value = "https://us-east-1.console.aws.amazon.com/cloudformation/home?region=us-east-1#/stacks/quickcreate?templateURL=${urlencode(local.template_url)}&stackName=joindevops-cost-alerts"
}

output "config_parameter" {
  value = aws_ssm_parameter.config.name
}

output "wati_key_parameter" {
  value = aws_ssm_parameter.wati_api_key.name
}

output "alert_handler_log_group" {
  value = aws_cloudwatch_log_group.alert_handler.name
}

output "dynamodb_table" {
  value = aws_dynamodb_table.main.name
}
