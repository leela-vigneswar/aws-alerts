"""Local tests for the alert handler: real RSA signatures, mocked AWS (moto) and WATI.

Run:  pip install boto3 moto cryptography pytest && pytest -q tests
"""
import base64
import datetime as dt
import importlib
import json
import os
import sys
import urllib.parse

import boto3
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID
from moto import mock_aws

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "lambda", "alert_handler"))

CERT_URL = "https://sns.us-east-1.amazonaws.com/SimpleNotificationService-test.pem"
TOPIC = "arn:aws:sns:us-east-1:111122223333:joindevops-B12-919876543210"

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "sns.amazonaws.com")])
CERT_PEM = (x509.CertificateBuilder().subject_name(_name).issuer_name(_name)
            .public_key(KEY.public_key()).serial_number(1)
            .not_valid_before(dt.datetime(2020, 1, 1)).not_valid_after(dt.datetime(2040, 1, 1))
            .sign(KEY, hashes.SHA256()).public_bytes(serialization.Encoding.PEM).decode())

BUDGET_TEXT = """AWS Budget Notification December 17, 2026
AWS Account 111122223333

Dear AWS Customer,

You requested that we alert you when the ACTUAL Cost associated with your joindevops-daily budget is greater than $2.00 for the current day. The ACTUAL Cost associated with this budget is $2.14. You can find additional details below and by accessing the AWS Budgets dashboard [1].

Budget Name: joindevops-daily
Budget Type: Cost
Budgeted Amount: $0.50
Alert Type: ACTUAL
Alert Threshold: > $2.00
ACTUAL Amount: $2.14
"""


def now_iso():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def signed(msg, version="2"):
    import sns_verify
    msg = dict(msg, SignatureVersion=version, SigningCertURL=CERT_URL)
    algo = hashes.SHA256() if version == "2" else hashes.SHA1()
    sig = KEY.sign(sns_verify.string_to_sign(msg), padding.PKCS1v15(), algo)
    msg["Signature"] = base64.b64encode(sig).decode()
    return msg


def notification(message, subject=None, msg_id="m-1", topic=TOPIC):
    msg = {"Type": "Notification", "MessageId": msg_id, "TopicArn": topic,
           "Message": message, "Timestamp": now_iso()}
    if subject:
        msg["Subject"] = subject
    return signed(msg)


def event(msg):
    return {"body": json.dumps(msg), "isBase64Encoded": False}


class FakeResp:
    status = 200

    def __init__(self, body):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture()
def h(monkeypatch):
    with mock_aws():
        monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
        monkeypatch.setenv("TABLE_NAME", "t")
        monkeypatch.setenv("CONFIG_PARAM", "/joindevops/prod/cost-alerts/config")
        monkeypatch.setenv("WATI_KEY_PARAM", "/joindevops/prod/cost-alerts/wati-api-key")
        monkeypatch.setenv("WATI_API_ENDPOINT", "https://live-mt-server.wati.io/1234")
        monkeypatch.setenv("DRY_RUN", "false")
        monkeypatch.setenv("TEMPLATE_BUDGET", "aws_cost_alerts")
        monkeypatch.setenv("TEMPLATE_RESOURCE", "aws_resource_alert")
        monkeypatch.setenv("TEMPLATE_WELCOME", "aws_monitor_welcome")
        monkeypatch.setenv("TEMPLATE_ADMIN", "aws_admin_copy")
        monkeypatch.setenv("ADMIN_PHONE", "971500000000")
        ddb = boto3.client("dynamodb")
        ddb.create_table(TableName="t", BillingMode="PAY_PER_REQUEST",
                         KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
                         AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}])
        ssm = boto3.client("ssm")
        ssm.put_parameter(Name="/joindevops/prod/cost-alerts/config", Type="String",
                          Value=json.dumps({"batch_limits": {"default": 1.0, "B12": 2.0}}))
        ssm.put_parameter(Name="/joindevops/prod/cost-alerts/wati-api-key", Type="SecureString",
                          Value="secret-token")
        import sns_verify
        import handler
        importlib.reload(sns_verify)
        handler = importlib.reload(handler)
        sns_verify._cert_cache[CERT_URL] = CERT_PEM

        sent = []

        def fake_urlopen(req, timeout=None):
            if isinstance(req, str):  # subscription confirm
                sent.append(("confirm", req, None))
                return FakeResp(b"<ok/>")
            q = urllib.parse.parse_qs(urllib.parse.urlparse(req.full_url).query)
            body = json.loads(req.data)
            assert req.get_header("Authorization") == "Bearer secret-token"
            assert req.get_header("User-agent").startswith("joindevops-cost-alerts")
            number = q["whatsappNumber"][0] if q else body["target"]
            sent.append(("wati", number, body, req.full_url))
            return FakeResp(handler.WATI_REPLY[0])

        monkeypatch.setattr(handler.urllib.request, "urlopen", fake_urlopen)
        handler.SENT = sent
        handler.WATI_REPLY = [b'{"result": true, "validWhatsAppNumber": true}']
        yield handler


def wati(h):
    return [s for s in h.SENT if s[0] == "wati"]


def test_signature_v1_and_v2_ok():
    import sns_verify
    sns_verify._cert_cache[CERT_URL] = CERT_PEM
    for v in ("1", "2"):
        sns_verify.verify(signed({"Type": "Notification", "MessageId": "x", "TopicArn": TOPIC,
                                  "Message": "hi", "Timestamp": now_iso()}, v))


def test_tampered_message_rejected(h):
    msg = notification(BUDGET_TEXT)
    msg["Message"] = msg["Message"].replace("2.14", "9.99")
    assert h.lambda_handler(event(msg), None)["statusCode"] == 403
    assert not wati(h)


def test_untrusted_cert_url_rejected(h):
    msg = notification(BUDGET_TEXT)
    msg["SigningCertURL"] = "https://evil.example.com/cert.pem"
    assert h.lambda_handler(event(msg), None)["statusCode"] == 403


def test_wrong_topic_name_rejected(h):
    msg = notification(BUDGET_TEXT, topic="arn:aws:sns:us-east-1:111122223333:other-topic")
    assert h.lambda_handler(event(msg), None)["statusCode"] == 403


def test_subscription_confirm_and_welcome(h):
    msg = signed({"Type": "SubscriptionConfirmation", "MessageId": "c-1", "TopicArn": TOPIC,
                  "Message": "confirm", "Token": "tok", "Timestamp": now_iso(),
                  "SubscribeURL": "https://sns.us-east-1.amazonaws.com/?Action=ConfirmSubscription&Token=tok"})
    assert h.lambda_handler(event(msg), None)["statusCode"] == 200
    assert h.SENT[0][0] == "confirm"
    welcome = [s for s in wati(h) if s[2]["template_name"] == "aws_monitor_welcome"][0]
    assert welcome[1] == "919876543210"
    params = {p["name"]: p["value"] for p in welcome[2]["parameters"]}
    assert params == {"account_id": "111122223333", "batch": "B12", "daily_limit": "$2.00 per day"}


def test_daily_budget_above_batch_limit_sends(h):
    r = h.lambda_handler(event(notification(BUDGET_TEXT)), None)
    assert r["body"] == "sent"
    member = [s for s in wati(h) if s[1] == "919876543210"][0]
    params = {p["name"]: p["value"] for p in member[2]["parameters"]}
    assert params["spend"] == "$2.14 today"
    assert params["limit"] == "$2.00 per day"
    assert params["alert"] == "Daily spend crossed your limit"
    assert "IST" in params["checked_at"]
    admin = [s for s in wati(h) if s[1] == "971500000000"][0]
    assert admin[2]["template_name"] == "aws_admin_copy"


def test_daily_budget_below_limit_ignored(h):
    text = BUDGET_TEXT.replace("$2.14", "$1.10")
    r = h.lambda_handler(event(notification(text)), None)
    assert r["body"] == "below-limit" and not wati(h)


def test_duplicate_message_id_ignored(h):
    msg = notification(BUDGET_TEXT)
    h.lambda_handler(event(msg), None)
    assert h.lambda_handler(event(msg), None)["body"] == "duplicate"


def test_rate_limit_three_per_day(h):
    results = [h.lambda_handler(event(notification(BUDGET_TEXT, msg_id=f"m{i}")), None)["body"]
               for i in range(5)]
    assert results == ["sent", "sent", "sent", "rate-limited", "rate-limited"]


def test_phone_bound_to_first_account(h):
    h.lambda_handler(event(notification(BUDGET_TEXT)), None)
    other = "arn:aws:sns:us-east-1:999988887777:joindevops-B12-919876543210"
    r = h.lambda_handler(event(notification(BUDGET_TEXT, msg_id="m2", topic=other)), None)
    assert r["body"] == "phone-bound-to-other-account"


def test_monthly_forecast(h):
    text = ("Budget Name: joindevops-monthly\nBudgeted Amount: $10.00\nAlert Type: FORECASTED\n"
            "Alert Threshold: > $10.00\nFORECASTED Amount: $14.20\n")
    assert h.lambda_handler(event(notification(text)), None)["body"] == "sent"
    params = {p["name"]: p["value"] for p in wati(h)[0][2]["parameters"]}
    assert params["spend"] == "$14.20 forecast for this month"
    assert params["limit"] == "$10.00 per month"


def test_resource_scan_sends_then_dedupes(h):
    scan = {"type": "joindevops.resource_scan", "account_id": "111122223333",
            "scanned_at": now_iso(),
            "resources": [
                {"kind": "eks", "id": "lab", "region": "us-east-1", "detail": "", "hours": 26, "est_hourly": 0.10},
                {"kind": "nat", "id": "nat-1", "region": "us-east-1", "detail": "", "hours": 26, "est_hourly": 0.045},
                {"kind": "ec2", "id": "i-1", "region": "ap-south-1", "detail": "t3.micro", "hours": 40, "est_hourly": 0.0104},
                {"kind": "ec2", "id": "i-2", "region": "ap-south-1", "detail": "t3.large", "hours": 1, "est_hourly": 0.0832},
            ],
            "free_tier": [{"service": "AmazonEC2", "usage_type": "BoxUsage:freetier.micro",
                           "description": "750 hours of t2.micro", "used": 700, "limit": 750,
                           "unit": "Hrs", "pct": 93.3, "forecast_pct": 120}]}
    r = h.lambda_handler(event(notification(json.dumps(scan), subject="JOINDEVOPS_RESOURCE_SCAN")), None)
    assert r["body"] == "sent"
    params = {p["name"]: p["value"] for p in wati(h)[0][2]["parameters"]}
    # single free micro instance and the 1-hour t3.large are not reported
    assert "t3.micro" not in params["details"] and "t3.large" not in params["details"]
    assert "EKS cluster x1 (us-east-1, 26h)" in params["details"]
    assert "NAT Gateway x1" in params["details"]
    assert "Free tier 750 hours of t2.micro: 700/750 Hrs used (93%)" in params["details"]
    assert params["count"] == "3"
    assert params["daily_cost"] == "about $3.48 per day"
    assert "\n" not in params["details"]
    r2 = h.lambda_handler(event(notification(json.dumps(scan), subject="JOINDEVOPS_RESOURCE_SCAN",
                                             msg_id="m-2")), None)
    assert r2["body"] == "already-reported"


def test_wati_failure_returns_502_and_allows_retry(h, monkeypatch):
    monkeypatch.setattr(h, "send_template", lambda *a: False)
    msg = notification(BUDGET_TEXT)
    assert h.lambda_handler(event(msg), None)["statusCode"] == 502
    monkeypatch.setattr(h, "send_template", lambda *a: True)
    assert h.lambda_handler(event(msg), None)["body"] == "sent"


def test_dry_run_does_not_call_wati(h, monkeypatch):
    monkeypatch.setenv("DRY_RUN", "true")
    assert h.lambda_handler(event(notification(BUDGET_TEXT)), None)["body"] == "sent"
    assert not wati(h)


def test_v3_api_url_and_target(h, monkeypatch):
    monkeypatch.setenv("WATI_API_VERSION", "v3")
    assert h.lambda_handler(event(notification(BUDGET_TEXT)), None)["body"] == "sent"
    call = wati(h)[0]
    assert call[3] == "https://live-mt-server.wati.io/api/ext/v3/messageTemplates/send"
    assert call[2]["target"] == "919876543210"


def test_invalid_whatsapp_number_is_a_failure(h):
    h.WATI_REPLY[0] = b'{"result": true, "validWhatsAppNumber": false}'
    assert h.lambda_handler(event(notification(BUDGET_TEXT)), None)["statusCode"] == 502


def test_placeholder_token_is_reported(h, monkeypatch):
    boto3.client("ssm").put_parameter(Name="/joindevops/prod/cost-alerts/wati-api-key",
                                      Type="SecureString", Value="CHANGE_ME", Overwrite=True)
    h._wati_key_cache["value"] = None
    assert h.lambda_handler(event(notification(BUDGET_TEXT)), None)["statusCode"] == 502
    assert not wati(h)


def test_test_subject_resends_welcome(h):
    r = h.lambda_handler(event(notification("hello", subject="JOINDEVOPS_TEST")), None)
    assert r["body"] == "sent"
    assert wati(h)[0][2]["template_name"] == "aws_monitor_welcome"


def test_welcome_error_still_confirms(h, monkeypatch):
    def boom(*a):
        raise RuntimeError("ssm down")
    monkeypatch.setattr(h, "send_welcome", boom)
    msg = signed({"Type": "SubscriptionConfirmation", "MessageId": "c-2", "TopicArn": TOPIC,
                  "Message": "confirm", "Token": "tok", "Timestamp": now_iso(),
                  "SubscribeURL": "https://sns.us-east-1.amazonaws.com/?Action=ConfirmSubscription&Token=tok"})
    assert h.lambda_handler(event(msg), None)["statusCode"] == 200
