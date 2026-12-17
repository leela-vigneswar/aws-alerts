locals {
    common_name = "${var.project}-${var.environment}" # joindevops-prod
    account_id = data.aws_caller_identity.current.account_id
    public_bucket = "${local.common_name}-cost-alerts-public-${local.account_id}"

    # new key on every code change, so members get it when they update the stack
    scanner_key = "scanner/resource-scanner-${data.archive_file.resource_scanner.output_md5}.zip"
    webhook_url = "${trimsuffix(aws_apigatewayv2_stage.default.invoke_url, "/")}/sns"

    member_template = replace(replace(replace(replace(
        file("${path.module}/../cloudformation/member-stack.yaml"),
        "__WEBHOOK_URL__", local.webhook_url),
        "__SCANNER_BUCKET__", aws_s3_bucket.public.id),
        "__SCANNER_KEY__", local.scanner_key),
        "__SCAN_SCHEDULE__", var.scan_schedule)

    template_url = "https://${aws_s3_bucket.public.id}.s3.us-east-1.amazonaws.com/member-stack.yaml"

    common_tags = {
        Project = "${var.project}"
        Environment = "${var.environment}"
        Terraform = "true"
    }
}
