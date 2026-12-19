# WATI templates

Create these four templates in WATI before going live: **Broadcast → Template Messages → New Template Message**.

- **Category:** Utility
- **Language:** English
- **Name:** exactly as shown (or change the matching `template_*` variable in `terraform/variables.tf`)
- Add every `{{variable}}` with **Add Variable** and use the same name. The Lambda sends the values by these names.
- Give sample values when WATI asks (examples below). Meta usually approves Utility templates within minutes to a few hours.
- Keep the wording factual. If it sounds promotional, Meta may move it to the Marketing category, which costs more per message.

The Lambda puts every value on one line, because WhatsApp does not allow new lines inside a variable.

---

## 1. `aws_cost_alerts` (budget alerts)

```
⚠️ AWS cost alert

Account: {{account_id}}
Alert: {{alert}}
Spend: {{spend}}
Limit: {{limit}}
Checked: {{checked_at}}

Please stop or delete the AWS resources you are not using (EKS node groups, EC2, NAT Gateway, Load Balancers, RDS).

- JoinDevOps
```

| Variable | Sample |
|---|---|
| account_id | 111122223333 |
| alert | Daily spend crossed your limit |
| spend | $2.14 today |
| limit | $2.00 per day |
| checked_at | 17 Dec 2026, 09:40 PM IST |

Values `alert` can take:
- `Daily spend crossed your limit` / `URGENT: Daily spend crossed your limit` (at or above `urgent_daily_spend`)
- `Monthly spend reached 80% of your budget`
- `Forecast: this month will cross your monthly budget`

---

## 2. `aws_resource_alert` (paid resources running / free tier nearly used)

```
⚠️ AWS resources still running

Account: {{account_id}}
Items found: {{count}}
Details: {{details}}
Estimated cost: {{daily_cost}}
Checked: {{checked_at}}

If you are not using them, delete them in the AWS console to avoid charges.

- JoinDevOps
```

| Variable | Sample |
|---|---|
| account_id | 111122223333 |
| count | 3 |
| details | EKS cluster x1 (us-east-1, 26h) \| NAT Gateway x1 (us-east-1, 26h) \| Free tier 750 hours of t2.micro: 700/750 Hrs used (93%) |
| daily_cost | about $3.48 per day |
| checked_at | 17 Dec 2026, 09:40 PM IST |

---

## 3. `aws_monitor_welcome` (sent once when a member finishes setup)

```
✅ AWS cost monitoring is on

Account: {{account_id}}
Batch: {{batch}}
Daily limit: {{daily_limit}}

You will get a WhatsApp message here when your AWS spend crosses the limit or paid resources keep running. To stop, delete the joindevops-cost-alerts stack in CloudFormation (N. Virginia region).

- JoinDevOps
```

| Variable | Sample |
|---|---|
| account_id | 111122223333 |
| batch | B12 |
| daily_limit | $1.00 per day |

Optional. Set `template_welcome = ""` to switch it off.

---

## 4. `aws_admin_copy` (copy to you, optional)

Only used when `admin_phone` is set in Terraform.

```
JoinDevOps member alert

Member: {{phone}} (batch {{batch}})
Account: {{account_id}}
Type: {{alert_type}}
Summary: {{summary}}
```

| Variable | Sample |
|---|---|
| phone | 919876543210 |
| batch | B12 |
| account_id | 111122223333 |
| alert_type | budget |
| summary | Daily spend crossed your limit - $2.14 today (limit $2.00 per day) |

`alert_type` is `budget`, `resource` or `welcome`.
