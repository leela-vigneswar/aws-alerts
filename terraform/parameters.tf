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
  value = "wati_8aae3220-d441-433d-84d4-5d8e5aab2408.wWZaPrWE-ozKhhBqU8uwEEJQCMM88zsNPECh4FWwBETcEZvfaOYlv-z7k0Wg0v6H0P6R76n1StqU6HjlK2NyG0PTVH50w6B-HOHUrtZlUHApjmGGeFsIposDfCrg0d_l"

  lifecycle {
    ignore_changes = [value]
  }
}
