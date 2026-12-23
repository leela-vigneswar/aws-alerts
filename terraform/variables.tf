variable "project" {
    default = "joindevops"
}

variable "environment" {
    default = "prod"
}

variable "wati_api_endpoint" {
    default = "https://live-mt-server.wati.io/101461" # e.g. https://live-mt-server.wati.io/123456, from WATI > API Docs
}

variable "wati_api_version" {
    default = "v1" # v1 = /<tenant>/api/v1/sendTemplateMessage, v3 = /api/ext/v3/messageTemplates/send
}

variable "dry_run" {
    default = "true" # "true" only logs the WhatsApp it would send, set "false" after testing
}

variable "admin_phone" {
    default = "918074457860" # e.g. 919876543210, gets a copy of every alert sent. Empty = no copy
}

variable "template_budget" {
    default = "aws_cost_alerts"
}

variable "template_resource" {
    default = "aws_resource_alert"
}

variable "template_welcome" {
    default = "aws_monitor_welcome" # empty = no welcome message
}

variable "template_admin" {
    default = "aws_admin_copy"
}

variable "scan_schedule" {
    default = "rate(6 hours)" # how often the scanner runs in member accounts
}

# Starting config, after the first apply edit it in the SSM console (Terraform will not overwrite it)
variable "alert_config" {
    default = {
        batch_limits = {
            default = 1.0
            PUBLIC  = 1.0
        }
        urgent_daily_spend       = 3.0
        monthly_alerts           = true
        resource_alerts          = true
        min_running_hours        = 3
        free_tier_instance_types = ["t2.micro", "t3.micro", "t4g.micro"]
        max_free_tier_instances  = 1
        free_tier_alert_percent  = 85
        resource_repeat_hours    = 12
        max_messages_per_day = {
            budget   = 3
            resource = 2
            welcome  = 1
        }
        timezone_name           = "IST"
        timezone_offset_minutes = 330
    }
}
