# Central config: batch limits and alert rules. Edit in the SSM console, no redeploy needed.
resource "aws_ssm_parameter" "config" {
  name  = "/${var.project}/${var.environment}/cost-alerts/config"
  type  = "String"
  value = jsonencode(var.alert_config)

  lifecycle {
    ignore_changes = [value]
  }
}

# Placeholder only. Put the real WATI token with the CLI after apply (see README).
resource "aws_ssm_parameter" "wati_api_key" {
  name  = "/${var.project}/${var.environment}/cost-alerts/wati-api-key"
  type  = "SecureString"
  value = "CHANGE_ME" # never put the real token here, set it with the CLI (README step 4)

  lifecycle {
    ignore_changes = [value]
  }
}
