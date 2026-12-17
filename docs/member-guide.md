# AWS cost alerts on WhatsApp: setup for community members

Get a WhatsApp message from JoinDevOps when your AWS account starts costing money:

- your **daily spend** crosses the limit for your batch
- your **monthly spend** reaches 50%, 80% or 100% of the budget you choose (or AWS forecasts you will cross it)
- **paid resources keep running**: EKS clusters, NAT Gateways, Load Balancers, EC2 bigger than free tier, RDS, unused Elastic IPs, unattached EBS volumes
- you are close to using up an **AWS Free Tier** allowance (for example the 750 free EC2 hours)

Setup takes about 2 minutes and costs nothing.

---

## Before you start

- You need your own AWS account and a login that can create CloudFormation stacks (the root user or an admin user).
- Have your WhatsApp number ready **with country code, digits only**: `919876543210` (not `+91 98765 43210`).
- By entering your number you agree to receive AWS cost alerts from JoinDevOps on WhatsApp.

## Setup

1. Open this link: **<LAUNCH_STACK_URL>**
2. Log in to your AWS account. The page opens **Quick create stack** in the **N. Virginia (us-east-1)** region. Keep that region.
3. Fill in:
   | Field | What to enter |
   |---|---|
   | WhatsApp number | `919876543210` (your number, country code first, digits only) |
   | Batch | Your batch code, for example `B12`. If you are not in a batch, leave `PUBLIC`. |
   | Monthly budget in USD | The most you want to spend in a month. `10` is a good start. |
4. Scroll down, tick **I acknowledge that AWS CloudFormation might create IAM resources**.
5. Click **Create stack**. Wait 1–2 minutes until the status is **CREATE_COMPLETE**.
6. You get a WhatsApp message **"AWS cost monitoring is on"** within a few minutes. That means it works.

No welcome message after 15 minutes? See *Troubleshooting* below.

## Run a check now (optional)

The resource check runs every 6 hours on its own. To run it right away:

1. AWS console → **Lambda** (region N. Virginia) → open **joindevops-resource-scanner**.
2. **Test** tab → event JSON `{}` → **Test**.
3. If paid resources have been running for a few hours, you get a WhatsApp message.

## What you will receive

```
⚠️ AWS cost alert

Account: 111122223333
Alert: Daily spend crossed your limit
Spend: $2.14 today
Limit: $2.00 per day
Checked: 17 Dec 2026, 09:40 PM IST
...
```

```
⚠️ AWS resources still running

Account: 111122223333
Items found: 2
Details: EKS cluster x1 (us-east-1, 26h) | NAT Gateway x1 (us-east-1, 26h)
Estimated cost: about $3.48 per day
...
```

When you get one: open the AWS console in the region shown and delete what you no longer need.

## Good to know

- **Alerts are not instant.** AWS updates cost data a few times a day, so a budget alert can come a few hours after the spend happened. The resource check runs every 6 hours.
- **The AWS day starts at 00:00 UTC** (5:30 AM India, 4:00 AM Dubai).
- **Credits do not hide costs.** Alerts count usage before AWS credits, so you are warned even if credits pay the bill for now.
- **Nothing is deleted for you.** This only warns. You must stop or delete resources yourself.
- At most 3 budget messages and 2 resource messages per day, and the same list of resources is not repeated within 12 hours.

## What this stack can and cannot do

The stack creates these in **your** account:

| Resource | Purpose |
|---|---|
| SNS topic `joindevops-<BATCH>-<NUMBER>` | Sends alerts to JoinDevOps |
| AWS Budgets `joindevops-daily`, `joindevops-monthly` | Watch your spend (free) |
| Lambda `joindevops-resource-scanner` + schedule | Lists running paid resources every 6 hours (free tier) |
| IAM role for the Lambda | **Read-only**: describe EC2, NAT, EIP, EBS, Load Balancers, EKS, RDS, Free Tier usage, and publish to your own topic |

JoinDevOps **cannot** log in to your account, change or delete anything, or see your data. We only receive what your account sends: account ID, spend amounts, and the type, region and age of running paid resources.

## Change your number, batch or budget

CloudFormation → **Stacks** → `joindevops-cost-alerts` → **Update** → **Use existing template** → change the values → **Update stack**. You get a new welcome message.

If you change to a number that was already used with another AWS account, ask the JoinDevOps team to reset it.

## Get the latest version

When we announce an update: CloudFormation → `joindevops-cost-alerts` → **Update** → **Replace current template** → Amazon S3 URL **<MEMBER_TEMPLATE_URL>** → keep your values → **Update stack**.

## Stop the alerts

CloudFormation → `joindevops-cost-alerts` → **Delete**. Everything the stack created is removed.

## Troubleshooting

| Problem | Fix |
|---|---|
| "Template format error" or region error | Use the link above, it opens N. Virginia (us-east-1). The stack only works there. |
| `joindevops-daily already exists` | You already have this stack (maybe in another region or with another name). Delete the old one first. |
| Stack failed on the Lambda | Your account may block Lambda. Check the **Events** tab and share the message with the team. |
| No welcome message | Check the number has country code and no `+`. Check CloudFormation → Resources → `WebhookSubscription` and SNS → Subscriptions: status should be **Confirmed**. If it says *Pending confirmation*, contact the team. |
| Alert says an account ID that isn't yours | Someone used your number. Tell the team. |
