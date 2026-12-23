# JoinDevOps AWS cost alerts on WhatsApp

Community members connect their own AWS account with one click. When their spend crosses a limit, or paid resources keep running, they get a WhatsApp message through your WATI templates. You control limits centrally. You never log in to member accounts.

Open to everyone: no invite or activation code.

---

## 1. What triggers a WhatsApp

| Alert | Source (in member account) | Sent when | WATI template |
|---|---|---|---|
| Daily spend | AWS Budget `joindevops-daily` (checkpoints $0.50, $1, $1.50, $2, $3) | Spend is above the member's **batch limit** (set by you) | `aws_cost_alerts` |
| Monthly spend | AWS Budget `joindevops-monthly` (member picks the amount) | 50%, 80%, 100% actual, or forecast above 100% | `aws_cost_alerts` |
| Paid resources running | Scanner Lambda, every 6 h, all regions | EKS, NAT Gateway, Load Balancer, RDS, EC2 (non free tier, or more than one free-tier micro), unattached EBS, unused Elastic IP, EBS over 30 GB, running ≥ `min_running_hours` | `aws_resource_alert` |
| Free tier nearly used | Scanner Lambda (AWS Free Tier API) | Usage ≥ `free_tier_alert_percent` or forecast ≥ 100% | `aws_resource_alert` |
| Setup done | SNS subscription confirmation | Once, when the member creates the stack | `aws_monitor_welcome` |
| Copy to you | Any of the above | Each message actually sent to a member, if `admin_phone` is set | `aws_admin_copy` |

Example message a member receives:

```
⚠️ AWS resources still running

Account: 111122223333
Items found: 3
Details: EKS cluster x1 (us-east-1, 26h) | NAT Gateway x1 (us-east-1, 26h) | Free tier 750 hours of t2.micro: 700/750 Hrs used (93%)
Estimated cost: about $3.48 per day
Checked: 17 Dec 2026, 09:40 PM IST

If you are not using them, delete them in the AWS console to avoid charges.

- JoinDevOps
```

---

## 2. How it works

```
MEMBER AWS ACCOUNT (us-east-1, one CloudFormation stack)
  AWS Budget daily  ─┐
  AWS Budget monthly ─┼─► SNS topic  joindevops-<BATCH>-<PHONE>
  Scanner Lambda ────┘        │ (every 6 h, read-only, JSON report)
                              │ HTTPS push
                              ▼
YOUR AWS ACCOUNT (us-east-1)
  API Gateway  POST /sns  ─►  Lambda  joindevops-prod-cost-alert-handler
      1. Topic name must be joindevops-<BATCH>-<PHONE>
      2. Verify SNS signature (fakes rejected)
      3. SubscriptionConfirmation → confirm + welcome message
      4. Budget alert → compare with batch limit (SSM config)
         Scan report  → apply rules (SSM config), skip if same list sent < 12 h ago
      5. Phone must belong to the same AWS account as before (DynamoDB)
      6. Daily rate limit per phone (DynamoDB)
      7. WATI sendTemplateMessage → member's WhatsApp (+ copy to you)
```

The phone number and batch come from the SNS topic name, the account ID from the topic ARN. Nothing to register.

---

## 3. Folder layout

```
joindevops-aws-cost-alerts/
├── README.md                       this file
├── cloudformation/member-stack.yaml  member stack (Terraform fills in the __PLACEHOLDERS__ and uploads it)
├── lambda/
│   ├── alert_handler/              runs in YOUR account
│   │   ├── handler.py              parsing, rules, rate limits, WATI call
│   │   └── sns_verify.py           SNS signature check (no extra packages)
│   └── resource_scanner/scanner.py runs in MEMBER accounts (read-only)
├── terraform/                      everything on your side
├── docs/
│   ├── member-guide.md             send this to community members
│   └── wati-templates.md           the 4 templates to create in WATI
└── tests/                          local tests (no AWS needed)
```

---

## 4. Your setup (one time, about 30 minutes)

### Prerequisites

- AWS account for the alert service, AWS CLI logged in with admin rights
- Terraform 1.10 or newer
- An S3 bucket for Terraform state
- WATI account with API access: **WATI → API Docs** shows your **API endpoint** (like `https://live-mt-server.wati.io/123456`) and **access token**

### Step 1: Create the WATI templates

Create the four templates in [`docs/wati-templates.md`](docs/wati-templates.md) and wait for Meta approval. You can do steps 2–4 while waiting.

### Step 2: Fill in the placeholders

| File | Placeholder | Value |
|---|---|---|
| `terraform/provider.tf` | `<TF_STATE_BUCKET>` | your state bucket |
| `terraform/variables.tf` | `<WATI_API_ENDPOINT>` | from WATI → API Docs, no trailing `/` |
| `terraform/variables.tf` | `admin_phone` | your number, e.g. `919876543210`, or leave `""` |

Optionally change `alert_config` (starting batch limits) and `scan_schedule`.

### Step 3: Deploy

```bash
cd terraform
```

```bash
terraform init
```

```bash
terraform apply
```

Note the outputs: `launch_stack_url` (share with members), `webhook_url`, `member_template_url`.

The Lambda starts in **DRY_RUN**: it logs the WhatsApp it would send and calls nothing.

### Step 4: Store the WATI token

The token never goes into code or Terraform state. Read it without echoing it, then save it:

```bash
read -rs WATI_TOKEN
```

```bash
aws ssm put-parameter --region us-east-1 --name /joindevops/prod/cost-alerts/wati-api-key --type SecureString --overwrite --value "$WATI_TOKEN"
```

With or without the `Bearer ` prefix both work.

### Step 5: Test with your own AWS account (still DRY_RUN)

1. Open `launch_stack_url`, enter your number and batch `TEST`, create the stack.
2. Watch the logs:
   ```bash
   aws logs tail /aws/lambda/joindevops-prod-cost-alert-handler --follow --region us-east-1
   ```
   You should see `confirmed subscription` and `DRY_RUN would send ... aws_monitor_welcome`.
3. **Fake a budget alert** (real SNS signature, so it tests the full path): in the test account, **SNS → Topics → `joindevops-TEST-<number>` → Publish message**, body:
   ```
   Budget Name: joindevops-daily
   Budgeted Amount: $0.50
   Alert Type: ACTUAL
   Alert Threshold: > $2.00
   ACTUAL Amount: $2.14
   ```
   Log shows `DRY_RUN would send ... aws_cost_alerts` (the default limit is $1.00).
4. **Run the scanner**: **Lambda → `joindevops-resource-scanner` → Test** with `{"always_publish": true}`. With nothing running you see `result=nothing-to-report`; start an EC2 `t3.small` and set `min_running_hours` to `0` in the config to see a resource alert.

### Step 6: Go live

```bash
terraform apply -var dry_run=false
```

Repeat step 5.3 with a new message: you get the real WhatsApp. Delete your `TEST` stack if you like.

### Step 7: Share with members

Send members [`docs/member-guide.md`](docs/member-guide.md) after replacing `<LAUNCH_STACK_URL>` and `<MEMBER_TEMPLATE_URL>` with the Terraform outputs. A short message for your WhatsApp group:

> 🛡️ Get a WhatsApp alert when your AWS account starts costing money.
> 1. Open: <LAUNCH_STACK_URL>
> 2. Log in to AWS, enter your WhatsApp number (e.g. 919876543210) and batch
> 3. Tick the box, click Create stack
> You'll get a "monitoring is on" message in a few minutes. Delete the stack any time to stop.

---

## 5. Day-to-day operations

### Change limits and rules (no redeploy)

**Systems Manager → Parameter Store → `/joindevops/prod/cost-alerts/config` → Edit.** Changes apply within a minute. Terraform will not overwrite your edits.

```json
{
  "batch_limits": { "default": 1.0, "PUBLIC": 1.0, "B12": 2.0, "B13": 0.5 },
  "urgent_daily_spend": 3.0,
  "monthly_alerts": true,
  "resource_alerts": true,
  "min_running_hours": 3,
  "free_tier_instance_types": ["t2.micro", "t3.micro", "t4g.micro"],
  "max_free_tier_instances": 1,
  "free_tier_alert_percent": 85,
  "resource_repeat_hours": 12,
  "max_messages_per_day": { "budget": 3, "resource": 2, "welcome": 1 },
  "timezone_name": "IST",
  "timezone_offset_minutes": 330
}
```

| Key | Meaning |
|---|---|
| `batch_limits` | Daily USD limit per batch; unknown batches use `default`. Typical: start `0.5`, Terraform/Ansible `1.0`, EKS/Jenkins `1.5–2.0`. |
| `urgent_daily_spend` | Daily spend at which the alert says `URGENT:` |
| `monthly_alerts` / `resource_alerts` | Switch these alert types on or off for everyone |
| `min_running_hours` | Only report paid resources running at least this long |
| `free_tier_instance_types`, `max_free_tier_instances` | One free-tier micro instance is fine; more than this many running is reported (they share 750 h) |
| `free_tier_alert_percent` | Free tier usage % that triggers an alert |
| `resource_repeat_hours` | Same list of resources is not re-sent within this time |
| `max_messages_per_day` | Per phone, per type. Caps WATI cost and abuse. |
| `timezone_*` | Time shown in `Checked:` (Dubai: `GST`, `240`) |

Daily budget checkpoints are $0.50, $1, $1.50, $2, $3, so a limit of $1.80 alerts at the $2.00 checkpoint.

### Look at what happened

```bash
aws logs tail /aws/lambda/joindevops-prod-cost-alert-handler --since 1d --region us-east-1
```

Every message ends with a line `member=<phone> batch=<b> account=<id> result=<...>`. Results: `sent`, `below-limit`, `rate-limited`, `already-reported`, `nothing-to-report`, `phone-bound-to-other-account`, `send-failed`, `duplicate`.

### A member changed AWS account but keeps the same number

A number is linked to the first AWS account that used it, so nobody can send alerts to someone else's number from another account. To reset:

```bash
aws dynamodb delete-item --region us-east-1 --table-name joindevops-prod-cost-alerts --key '{"pk":{"S":"bind#919876543210"}}'
```

### Update the scanner or member template

Edit `lambda/resource_scanner/scanner.py` or `cloudformation/member-stack.yaml`, then `terraform apply`. New members get it automatically. Existing members must update their stack with the template URL (see the member guide). The old scanner zip stays in S3, so old stacks keep working.

### Change the WATI token

Repeat step 4. The Lambda picks up the new token within 5 minutes.

---

## 6. Run the tests locally

No AWS account needed (AWS is mocked with moto, signatures are real RSA):

```bash
pip install boto3 moto cryptography pytest
```

```bash
pytest -q tests
```

Covers: signature check (v1 and v2), tampered message, untrusted certificate URL, wrong topic name, subscription confirm + welcome, daily limit above/below, monthly forecast, duplicates, rate limit, phone-to-account lock, resource rules and dedupe, WATI failure retry, DRY_RUN, and the scanner against mocked EC2/EBS/EIP/SNS.

---

## 7. Cost

| Item | Cost |
|---|---|
| Member: AWS Budgets (no actions) | Free |
| Member: SNS, Lambda (4 runs/day), EventBridge, 7-day logs | Free tier |
| You: API Gateway HTTP API | $1 per million requests (cents) |
| You: Lambda, DynamoDB on-demand, SSM, logs | ~$0 even for thousands of members |
| You: public S3 bucket (template + small zip) | Cents |
| You: WATI / WhatsApp | Only when a message is actually sent; capped by the daily limits |

---

## 8. Security, and what being public means

- **SNS signature check** on every request; the certificate must come from `sns.<region>.amazonaws.com`. Messages older than 24 h are rejected.
- **Topic name check**: only `joindevops-<BATCH>-<PHONE>` topics are accepted.
- **Phone locked to first AWS account**, so someone else can't spam a member's number from their own account.
- **Rate limits** per phone per day, plus API Gateway throttling (20 req/s, burst 50).
- **WATI token** only in SSM SecureString.
- **No access to member accounts.** The scanner role in their account is read-only and only publishes to their own topic.

Because there is no invite code, anyone can create the stack with **any** number. The worst case is a few unwanted alert messages to a number nobody has linked yet (max 1 welcome + 3 budget + 2 resource per day), which costs you a few WATI messages. If that ever happens, lower `max_messages_per_day`, set `template_welcome = ""`, or add an allow list later.

WhatsApp policy: entering their own number in the stack is the member's opt-in. The member guide says so.

---

## 9. Limits to know

- **Not real-time.** Budgets check spend a few times a day and AWS cost data lags usage by hours. The scanner runs every 6 h (`scan_schedule`).
- **Day boundary is UTC** (5:30 AM IST / 4:00 AM Dubai).
- **Alerts only**, nothing is stopped or deleted.
- **Cost estimates** in resource alerts use approximate us-east-1 on-demand prices; unknown instance types are left out of the estimate.
- **Free Tier API**: accounts on the new AWS Free plan (credit based, accounts created after 15 July 2025) may return no free tier usage. The budgets and resource checks still work for them.
- **Budgets count cost before credits** (`IncludeCredit: false`), so members with credits are still warned.
- Budget names `joindevops-daily` / `joindevops-monthly` are fixed, so one stack per AWS account.
- The scanner covers the services labs usually leave running (EC2, EBS, EIP, NAT, ELB, EKS, RDS). Others (OpenSearch, ElastiCache, MSK...) are still caught by the budgets.

---

## 10. Troubleshooting (your side)

**Start with the diagnostic script.** It checks the Lambda settings, the WATI token, the endpoint, recent results and the stored records for one number, and prints what is wrong. It never prints the token.

```bash
bash scripts/diagnose.sh 919876543210
```

To also send one welcome template straight to WATI, trying both API versions:

```bash
SEND_TEST=yes bash scripts/diagnose.sh 919876543210
```

**Send the welcome again.** It goes out only once, when the subscription is confirmed. If that happened while DRY_RUN was on or the token was missing, it is not repeated. To test any time, in the member account go to **SNS → Topics → `joindevops-<BATCH>-<number>` → Publish message**, set **Subject** to `JOINDEVOPS_TEST`, put any text in the body and publish. The member gets the welcome template (up to 3 a day).

**WATI API version.** WATI has an older v1 API (`/<tenant-id>/api/v1/sendTemplateMessage`) and a newer v3 API (`/api/ext/v3/messageTemplates/send`). Newer API tokens (starting `wati_`) may only work with v3. If the logs show `WATI HTTP 401` or `403`, switch: `terraform apply -var wati_api_version=v3`. Every WATI answer is logged as `WATI response for ...`.

| Symptom | Check |
|---|---|
| Member's stack OK but no welcome | Logs: `rejected topic` (wrong topic name?), `signature check failed`, or `DRY_RUN`. SNS subscription in member account stuck at *Pending confirmation* = our endpoint did not confirm; check logs and API Gateway URL. |
| `WATI HTTP 401` / `403` | Token wrong or expired (redo step 4), or a new-style token used with v1: try `wati_api_version=v3`. |
| `WATI token not set` | The SSM value is still `CHANGE_ME`, redo step 4. |
| `not a valid WhatsApp number` | The number has no WhatsApp account, or has the wrong country code. |
| `result=welcome-...` | What happened to the welcome when the stack was created. |
| `WATI refused message` / template errors | Template name or variable names differ from `docs/wati-templates.md`, or template not approved yet. |
| `send-failed` | WATI is down or refused; SNS retries the message. |
| `below-limit` but member says they were charged | Their spend was under the batch limit at that checkpoint; lower the batch limit. |
| Scanner errors in member account | Lambda → `joindevops-resource-scanner` → Monitor → logs. Region errors (e.g. blocked by an SCP) are skipped, other regions still report. |

---

## 11. Changes from the original design doc

- **Everything runs in us-east-1** (the design doc had our side in ap-south-1). Same region as the member stacks, so one provider and one region to look in.
- **API Gateway HTTP API instead of a Lambda Function URL**: same cost (cents), and avoids the newer Function URL permission rules.
- **Scanner Lambda in the member account** (read-only) to catch resources running continuously and free tier usage. Budgets alone can't see which resources are running.
- **Monthly budget** added, with the amount chosen by the member.
- **Welcome message**, **admin copy**, and **phone-to-account lock** added.
- **Batch is optional** (`PUBLIC` default) since setup is open to everyone.
- One config parameter `/joindevops/prod/cost-alerts/config` holds the batch limits and all rules.
- **Part 2 (CUR 2.0 cost history export) is not included.** Add it as a separate step after this is running; it needs its own bucket-policy test at scale.
