"""JoinDevOps AWS cost alerts -> WhatsApp (WATI).

Receives SNS HTTPS pushes from community members' AWS accounts through
API Gateway, checks them, and sends a WATI WhatsApp template message.

Message kinds:
  * SubscriptionConfirmation  -> confirm, link phone to account, welcome message
  * Budget notification       -> daily (checked against batch limit) or monthly
  * Resource scan (JSON)      -> paid resources running / free tier nearly used
"""
import base64
import datetime as dt
import hashlib
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

import boto3
from botocore.exceptions import ClientError

import sns_verify

log = logging.getLogger()
log.setLevel(logging.INFO)

TOPIC_RE = re.compile(r"^" + re.escape(os.environ.get("TOPIC_PREFIX", "joindevops-"))
                      + r"([A-Za-z0-9]{1,20})-([1-9][0-9]{9,14})$")
SCAN_SUBJECT = "JOINDEVOPS_RESOURCE_SCAN"
TEST_SUBJECT = "JOINDEVOPS_TEST"  # publish with this subject to get the welcome message again
MAX_MESSAGE_AGE_SECONDS = 24 * 3600

DEFAULT_CONFIG = {
    "batch_limits": {"default": 1.0},        # daily USD limit per batch
    "urgent_daily_spend": 3.0,               # daily spend marked URGENT
    "monthly_alerts": True,                  # forward member's own monthly budget alerts
    "resource_alerts": True,
    "min_running_hours": 3,                  # report paid resources running at least this long
    "free_tier_instance_types": ["t2.micro", "t3.micro", "t4g.micro"],
    "max_free_tier_instances": 1,            # more running micro instances than this share the 750 h
    "free_tier_alert_percent": 85,           # free tier usage % that triggers an alert
    "resource_repeat_hours": 12,             # same resource list is not re-sent within this time
    "max_messages_per_day": {"budget": 3, "resource": 2, "welcome": 1, "test": 3},
    "timezone_name": "IST",
    "timezone_offset_minutes": 330,
}

_ssm = boto3.client("ssm")
_table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
_config_cache = {"at": 0, "value": None}
_wati_key_cache = {"at": 0, "value": None}


# ---------------------------------------------------------------- helpers

def env(name, default=""):
    return os.environ.get(name, default)


def dry_run():
    return env("DRY_RUN", "true").lower() == "true"


def response(status, text):
    return {"statusCode": status, "headers": {"Content-Type": "text/plain"}, "body": text}


def load_config():
    if _config_cache["value"] and time.time() - _config_cache["at"] < 60:
        return _config_cache["value"]
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        raw = _ssm.get_parameter(Name=env("CONFIG_PARAM"))["Parameter"]["Value"]
        user = json.loads(raw)
        for key, value in user.items():
            if isinstance(value, dict) and isinstance(cfg.get(key), dict):
                cfg[key].update(value)
            else:
                cfg[key] = value
    except Exception:  # bad JSON or missing parameter: keep defaults
        log.exception("could not load config %s, using defaults", env("CONFIG_PARAM"))
    _config_cache.update(at=time.time(), value=cfg)
    return cfg


def wati_key():
    """WATI token from SSM, re-read every 5 minutes so a new token is picked up."""
    if not _wati_key_cache["value"] or time.time() - _wati_key_cache["at"] > 300:
        _wati_key_cache["value"] = _ssm.get_parameter(
            Name=env("WATI_KEY_PARAM"), WithDecryption=True)["Parameter"]["Value"].strip()
        _wati_key_cache["at"] = time.time()
    return _wati_key_cache["value"]


def money(value):
    return f"${value:,.2f}"


def local_time(iso_ts, cfg):
    try:
        ts = dt.datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        ts = dt.datetime.now(dt.timezone.utc)
    ts = ts + dt.timedelta(minutes=int(cfg["timezone_offset_minutes"]))
    return ts.strftime("%d %b %Y, %I:%M %p ") + cfg["timezone_name"]


def batch_limit(cfg, batch):
    limits = cfg["batch_limits"]
    return float(limits.get(batch, limits.get(batch.upper(), limits.get("default", 1.0))))


def one_line(text, limit=900):
    """WhatsApp template values cannot hold new lines or long runs of spaces."""
    text = re.sub(r"\s+", " ", str(text)).strip()
    return text if len(text) <= limit else text[: limit - 3] + "..."


# ---------------------------------------------------------------- DynamoDB

def claim(key, ttl_seconds):
    """Write key unless it exists and has not expired. True if we got it."""
    now = int(time.time())
    try:
        _table.put_item(
            Item={"pk": key, "expires_at": now + ttl_seconds},
            ConditionExpression="attribute_not_exists(pk) OR expires_at < :now",
            ExpressionAttributeValues={":now": now},
        )
        return True
    except ClientError as err:
        if err.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def release(key):
    _table.delete_item(Key={"pk": key})


def take_rate(phone, kind, cfg):
    """Count one message for phone/kind today. False when the daily max is used."""
    maximum = int(cfg["max_messages_per_day"].get(kind, 3))
    day = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    try:
        _table.update_item(
            Key={"pk": f"rate#{phone}#{kind}#{day}"},
            UpdateExpression="ADD msg_count :one SET expires_at = :ttl",
            ConditionExpression="attribute_not_exists(msg_count) OR msg_count < :max",
            ExpressionAttributeValues={":one": 1, ":max": maximum,
                                       ":ttl": int(time.time()) + 2 * 86400},
        )
        return True
    except ClientError as err:
        if err.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def bind_phone(phone, account_id):
    """A phone number belongs to the first AWS account that uses it."""
    try:
        _table.put_item(
            Item={"pk": f"bind#{phone}", "account_id": account_id,
                  "created_at": dt.datetime.now(dt.timezone.utc).isoformat()},
            ConditionExpression="attribute_not_exists(pk) OR account_id = :acc",
            ExpressionAttributeValues={":acc": account_id},
        )
        return True
    except ClientError as err:
        if err.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


# ---------------------------------------------------------------- WATI

def wati_request(phone, body):
    """Build the WATI request for the API version in WATI_API_VERSION (v1 or v3)."""
    endpoint = env("WATI_API_ENDPOINT").rstrip("/")  # https://live-mt-server.wati.io/<tenant>
    if env("WATI_API_VERSION", "v1").lower() == "v3":
        # v3 has no tenant id in the path, the recipient goes in the body
        parts = urllib.parse.urlparse(endpoint)
        url = f"{parts.scheme}://{parts.netloc}/api/ext/v3/messageTemplates/send"
        body = dict(body, target=phone)
    else:
        url = (endpoint + "/api/v1/sendTemplateMessage?"
               + urllib.parse.urlencode({"whatsappNumber": phone}))
    return url, body


def send_template(phone, template, params):
    """Send a WATI template message. params: dict of template variable -> value."""
    body = {
        "template_name": template,
        "broadcast_name": f"{template}_{dt.datetime.now(dt.timezone.utc):%Y%m%d}",
        "parameters": [{"name": k, "value": one_line(v)} for k, v in params.items()],
    }
    url, body = wati_request(phone, body)
    if dry_run():
        log.info("DRY_RUN would send to %s: POST %s %s", phone, url, json.dumps(body))
        return True
    token = wati_key()
    if token in ("", "CHANGE_ME"):
        log.error("WATI token not set: put it in SSM %s (README step 4)", env("WATI_KEY_PARAM"))
        return False
    if not token.lower().startswith("bearer "):
        token = "Bearer " + token
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={
        "Authorization": token,
        "Content-Type": "application/json",
        "Accept": "application/json",
        # the default Python-urllib user agent is blocked by some API firewalls
        "User-Agent": "joindevops-cost-alerts/1.1",
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            status, raw = resp.status, resp.read().decode(errors="replace")
    except urllib.error.HTTPError as err:
        log.error("WATI HTTP %s for %s template=%s url=%s body=%s", err.code, phone, template,
                  url, err.read()[:1000])
        return False
    except (urllib.error.URLError, TimeoutError) as err:
        log.error("WATI call failed for %s url=%s: %s", phone, url, err)
        return False
    log.info("WATI response for %s template=%s: HTTP %s %s", phone, template, status, raw[:1000])
    try:
        result = json.loads(raw or "{}")
    except ValueError:
        log.error("WATI returned non-JSON for %s (wrong endpoint?)", phone)
        return False
    if not isinstance(result, dict):
        return True
    if result.get("result") is False or result.get("ok") is False or result.get("error"):
        log.error("WATI refused message to %s: %s", phone, result)
        return False
    if result.get("validWhatsAppNumber") is False:
        log.error("WATI says %s is not a valid WhatsApp number", phone)
        return False
    log.info("WATI accepted %s for %s", template, phone)
    return True


def notify(member, kind, template, params, summary, cfg):
    """Rate-limit, send to member, then copy the admin if configured."""
    phone = member["phone"]
    if not template:
        log.info("no template set for %s, skipping", kind)
        return "skipped"
    if not bind_phone(phone, member["account_id"]):
        log.warning("phone %s is linked to another AWS account, ignoring %s", phone,
                    member["account_id"])
        return "phone-bound-to-other-account"
    if not take_rate(phone, kind, cfg):
        log.info("daily %s limit reached for %s", kind, phone)
        return "rate-limited"
    if not send_template(phone, template, params):
        return "send-failed"
    admin_phone, admin_template = env("ADMIN_PHONE"), env("TEMPLATE_ADMIN")
    if admin_phone and admin_template and admin_phone != phone:
        send_template(admin_phone, admin_template, {
            "phone": phone,
            "batch": member["batch"],
            "account_id": member["account_id"],
            "alert_type": kind,
            "summary": summary,
        })
    return "sent"


# ---------------------------------------------------------------- budget alerts

AMOUNT_RE = re.compile(r"(ACTUAL|FORECASTED) Amount:\s*\$?\s*([\d,]+(?:\.\d+)?)", re.I)
COST_IS_RE = re.compile(r"(ACTUAL|FORECASTED) Cost associated with this budget is\s*\$?\s*([\d,]+(?:\.\d+)?)", re.I)
BUDGETED_RE = re.compile(r"Budgeted Amount:\s*\$?\s*([\d,]+(?:\.\d+)?)", re.I)
THRESHOLD_RE = re.compile(r"Alert Threshold:\s*>?\s*\$?\s*([\d,]+(?:\.\d+)?)", re.I)
NAME_RE = re.compile(r"Budget Name:\s*(\S+)", re.I)
ACCOUNT_RE = re.compile(r"AWS Account\s*:?\s*(\d{12})", re.I)


def _num(text):
    return float(text.replace(",", ""))


def parse_budget(text):
    """Pull the useful numbers out of an AWS Budgets SNS message."""
    info = {"name": "", "alert_type": "ACTUAL", "amount": None, "budgeted": None,
            "threshold": None, "account_id": None}
    m = NAME_RE.search(text)
    if m:
        info["name"] = m.group(1)
    m = AMOUNT_RE.search(text) or COST_IS_RE.search(text)
    if m:
        info["alert_type"], info["amount"] = m.group(1).upper(), _num(m.group(2))
    m = BUDGETED_RE.search(text)
    if m:
        info["budgeted"] = _num(m.group(1))
    m = THRESHOLD_RE.search(text)
    if m:
        info["threshold"] = _num(m.group(1))
    m = ACCOUNT_RE.search(text)
    if m:
        info["account_id"] = m.group(1)
    return info


def handle_budget(member, msg, cfg):
    info = parse_budget(msg.get("Message", ""))
    if info["amount"] is None:
        log.warning("could not read amount from budget message: %s", msg.get("Message", "")[:500])
        return "unparsed"
    checked = local_time(msg.get("Timestamp"), cfg)
    name = info["name"].lower()
    spend = info["amount"]

    if "monthly" in name:
        if not cfg.get("monthly_alerts", True):
            return "monthly-off"
        budget = info["budgeted"] or 0
        if info["alert_type"] == "FORECASTED":
            alert = "Forecast: this month will cross your monthly budget"
            spend_text = f"{money(spend)} forecast for this month"
        else:
            pct = round(spend * 100 / budget) if budget else 0
            alert = f"Monthly spend reached {pct}% of your budget"
            spend_text = f"{money(spend)} this month"
        params = {"account_id": member["account_id"], "alert": alert, "spend": spend_text,
                  "limit": f"{money(budget)} per month", "checked_at": checked}
    else:
        limit = batch_limit(cfg, member["batch"])
        if spend <= limit:
            log.info("daily spend %.2f within batch %s limit %.2f, ignored",
                     spend, member["batch"], limit)
            return "below-limit"
        urgent = spend >= float(cfg.get("urgent_daily_spend", 3.0))
        alert = ("URGENT: " if urgent else "") + "Daily spend crossed your limit"
        params = {"account_id": member["account_id"], "alert": alert,
                  "spend": f"{money(spend)} today", "limit": f"{money(limit)} per day",
                  "checked_at": checked}
    summary = f"{params['alert']} - {params['spend']} (limit {params['limit']})"
    return notify(member, "budget", env("TEMPLATE_BUDGET"), params, summary, cfg)


# ---------------------------------------------------------------- resource scans

KIND_LABELS = {
    "ec2": "EC2", "eks": "EKS cluster", "nat": "NAT Gateway", "elb": "Load Balancer",
    "rds": "RDS", "eip": "Unused Elastic IP", "ebs": "Unattached EBS volume",
    "ebs_total": "EBS storage",
}


def pick_findings(scan, cfg):
    """Apply central rules to a scan: return (resources, free_tier_items)."""
    min_hours = float(cfg["min_running_hours"])
    free_types = set(cfg["free_tier_instance_types"])
    resources = scan.get("resources", [])

    free_ec2 = [r for r in resources if r.get("kind") == "ec2" and r.get("detail") in free_types]
    picked = []
    for r in resources:
        if r.get("kind") == "ec2" and r.get("detail") in free_types:
            continue  # handled below
        if r.get("kind") == "ebs_total":
            picked.append(r)  # scanner sends it only when above 30 GB
            continue
        if float(r.get("hours") or 0) >= min_hours or r.get("kind") == "eip":
            picked.append(r)
    long_free = [r for r in free_ec2 if float(r.get("hours") or 0) >= min_hours]
    if len(long_free) > int(cfg["max_free_tier_instances"]):
        picked.extend(long_free)

    pct_limit = float(cfg["free_tier_alert_percent"])
    free_tier = [f for f in scan.get("free_tier", [])
                 if float(f.get("pct") or 0) >= pct_limit or float(f.get("forecast_pct") or 0) >= 100]
    return picked, free_tier


def describe_findings(resources, free_tier):
    groups = {}
    for r in resources:
        label = KIND_LABELS.get(r.get("kind"), r.get("kind", "resource"))
        if r.get("detail"):
            label += f" {r['detail']}"
        key = (label, r.get("region", ""))
        g = groups.setdefault(key, {"count": 0, "hours": 0.0})
        g["count"] += 1
        g["hours"] = max(g["hours"], float(r.get("hours") or 0))
    parts = []
    for (label, region), g in sorted(groups.items(), key=lambda x: -x[1]["hours"]):
        age = f", {round(g['hours'])}h" if g["hours"] else ""
        parts.append(f"{label} x{g['count']} ({region}{age})")
    for f in free_tier:
        parts.append(f"Free tier {f.get('description') or f.get('service')}: "
                     f"{f.get('used')}/{f.get('limit')} {f.get('unit', '')} used ({round(float(f.get('pct') or 0))}%)")
    return " | ".join(parts)


def handle_scan(member, msg, cfg):
    if not cfg.get("resource_alerts", True):
        return "resource-alerts-off"
    try:
        scan = json.loads(msg.get("Message", ""))
    except ValueError:
        return "bad-scan-json"
    resources, free_tier = pick_findings(scan, cfg)
    if not resources and not free_tier:
        return "nothing-to-report"

    fingerprint = hashlib.sha256(json.dumps(
        sorted([f"{r.get('kind')}:{r.get('id')}" for r in resources])
        + sorted([str(f.get("usage_type") or f.get("description")) for f in free_tier])
    ).encode()).hexdigest()[:16]
    repeat_seconds = int(float(cfg["resource_repeat_hours"]) * 3600)
    dedupe_key = f"scan#{member['phone']}#{fingerprint}"
    if not claim(dedupe_key, repeat_seconds):
        return "already-reported"

    daily = sum(float(r.get("est_hourly") or 0) for r in resources) * 24
    params = {
        "account_id": member["account_id"],
        "count": str(len(resources) + len(free_tier)),
        "details": describe_findings(resources, free_tier),
        "daily_cost": f"about {money(daily)} per day" if daily else "not known",
        "checked_at": local_time(scan.get("scanned_at") or msg.get("Timestamp"), cfg),
    }
    result = notify(member, "resource", env("TEMPLATE_RESOURCE"), params,
                    f"{params['count']} item(s): {params['details']}", cfg)
    if result != "sent":
        release(dedupe_key)  # let the next scan try again
    return result


# ---------------------------------------------------------------- entry point

def parse_member(topic_arn):
    parts = (topic_arn or "").split(":")
    if len(parts) != 6:
        return None
    m = TOPIC_RE.match(parts[5])
    if not m:
        return None
    return {"batch": m.group(1).upper(), "phone": m.group(2), "account_id": parts[4],
            "region": parts[3]}


def is_fresh(timestamp):
    try:
        ts = dt.datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return False
    age = (dt.datetime.now(dt.timezone.utc) - ts).total_seconds()
    return -300 < age < MAX_MESSAGE_AGE_SECONDS


def confirm_subscription(msg, member, cfg):
    url = msg.get("SubscribeURL", "")
    if not sns_verify.is_valid_sns_url(url):
        return response(400, "bad SubscribeURL")
    with urllib.request.urlopen(url, timeout=10) as resp:
        resp.read()
    log.info("confirmed subscription for %s", msg.get("TopicArn"))
    try:
        result = send_welcome(member, cfg, "welcome")
    except Exception:  # subscription is confirmed already, just record why the welcome failed
        log.exception("welcome failed for %s", member["phone"])
        result = "error"
    log.info("member=%s batch=%s account=%s result=welcome-%s", member["phone"],
             member["batch"], member["account_id"], result)
    return response(200, "confirmed")


def send_welcome(member, cfg, kind):
    limit = batch_limit(cfg, member["batch"])
    return notify(member, kind, env("TEMPLATE_WELCOME"), {
        "account_id": member["account_id"],
        "batch": member["batch"],
        "daily_limit": f"{money(limit)} per day",
    }, "Monitoring switched on" if kind == "welcome" else "Test message", cfg)


def lambda_handler(event, context):
    body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode()
    try:
        msg = json.loads(body)
    except ValueError:
        return response(400, "not json")

    member = parse_member(msg.get("TopicArn"))
    if not member:
        log.warning("rejected topic %s", msg.get("TopicArn"))
        return response(403, "topic not allowed")
    try:
        sns_verify.verify(msg)
    except Exception as err:  # any parsing problem is a bad message
        log.warning("signature check failed for %s: %s", msg.get("TopicArn"), err)
        return response(403, "bad signature")
    if not is_fresh(msg.get("Timestamp")):
        return response(403, "message too old")

    cfg = load_config()
    msg_type = msg.get("Type")
    if msg_type == "SubscriptionConfirmation":
        return confirm_subscription(msg, member, cfg)
    if msg_type == "UnsubscribeConfirmation":
        log.info("unsubscribed: %s", msg.get("TopicArn"))
        return response(200, "ok")
    if msg_type != "Notification":
        return response(400, "unknown type")

    msg_key = f"msg#{msg.get('MessageId')}"
    if not claim(msg_key, 86400):
        return response(200, "duplicate")
    try:
        if msg.get("Subject") == TEST_SUBJECT:
            result = send_welcome(member, cfg, "test")
        elif msg.get("Subject") == SCAN_SUBJECT or '"joindevops.resource_scan"' in msg.get("Message", ""):
            result = handle_scan(member, msg, cfg)
        else:
            result = handle_budget(member, msg, cfg)
    except Exception:
        release(msg_key)
        raise
    log.info("member=%s batch=%s account=%s result=%s", member["phone"], member["batch"],
             member["account_id"], result)
    if result == "send-failed":
        release(msg_key)
        return response(502, result)  # SNS retries
    return response(200, result)
