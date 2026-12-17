"""JoinDevOps resource scanner (runs inside the member's own AWS account).

Every few hours it lists paid resources that are running in every enabled
region, reads AWS Free Tier usage, and publishes one JSON report to the
member's own SNS topic. Our alert Lambda decides whether a WhatsApp goes out.
Read-only: it never changes or deletes anything.
"""
import datetime as dt
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor

import boto3
from botocore.config import Config

log = logging.getLogger()
log.setLevel(logging.INFO)

BOTO_CFG = Config(retries={"max_attempts": 3, "mode": "standard"}, connect_timeout=5, read_timeout=20)
SUBJECT = "JOINDEVOPS_RESOURCE_SCAN"
MAX_ITEMS = 150
EBS_FREE_GB = 30
GB_MONTH_HOURS = 730

# Approximate on-demand USD per hour (us-east-1). Used only for the "about $X/day" hint.
EC2_HOURLY = {
    "t2.nano": 0.0058, "t2.micro": 0.0116, "t2.small": 0.023, "t2.medium": 0.0464,
    "t2.large": 0.0928, "t2.xlarge": 0.1856, "t3.nano": 0.0052, "t3.micro": 0.0104,
    "t3.small": 0.0208, "t3.medium": 0.0416, "t3.large": 0.0832, "t3.xlarge": 0.1664,
    "t3.2xlarge": 0.3328, "t3a.micro": 0.0094, "t3a.small": 0.0188, "t3a.medium": 0.0376,
    "t3a.large": 0.0752, "t3a.xlarge": 0.1504, "t4g.micro": 0.0084, "t4g.small": 0.0168,
    "t4g.medium": 0.0336, "t4g.large": 0.0672, "m5.large": 0.096, "m5.xlarge": 0.192,
    "m6i.large": 0.096, "m7i-flex.large": 0.0958, "c5.large": 0.085, "c5.xlarge": 0.17,
    "c6i.large": 0.085, "c7i-flex.large": 0.0848, "r5.large": 0.126,
}
RDS_HOURLY = {"db.t3.micro": 0.017, "db.t4g.micro": 0.016, "db.t3.small": 0.034,
              "db.t4g.small": 0.032, "db.t3.medium": 0.068, "db.t4g.medium": 0.065}
FLAT_HOURLY = {"eks": 0.10, "nat": 0.045, "alb": 0.0225, "nlb": 0.0225, "clb": 0.025,
               "eip": 0.005}
EBS_GB_MONTH = 0.08


def hours_since(when):
    if not when:
        return 0.0
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    return round((dt.datetime.now(dt.timezone.utc) - when).total_seconds() / 3600, 1)


def item(kind, rid, region, detail="", hours=0.0, hourly=None):
    return {"kind": kind, "id": rid, "region": region, "detail": detail,
            "hours": hours, "est_hourly": hourly}


def scan_region(session, region):
    found, attached_gb = [], 0
    ec2 = session.client("ec2", region_name=region, config=BOTO_CFG)

    for page in ec2.get_paginator("describe_instances").paginate(
            Filters=[{"Name": "instance-state-name", "Values": ["running"]}]):
        for res in page["Reservations"]:
            for inst in res["Instances"]:
                itype = inst["InstanceType"]
                found.append(item("ec2", inst["InstanceId"], region, itype,
                                  hours_since(inst.get("LaunchTime")), EC2_HOURLY.get(itype)))

    for page in ec2.get_paginator("describe_nat_gateways").paginate(
            Filters=[{"Name": "state", "Values": ["available", "pending"]}]):
        for nat in page["NatGateways"]:
            found.append(item("nat", nat["NatGatewayId"], region, "",
                              hours_since(nat.get("CreateTime")), FLAT_HOURLY["nat"]))

    for eip in ec2.describe_addresses().get("Addresses", []):
        if not eip.get("AssociationId"):
            found.append(item("eip", eip.get("AllocationId") or eip.get("PublicIp"), region,
                              eip.get("PublicIp", ""), 0.0, FLAT_HOURLY["eip"]))

    for page in ec2.get_paginator("describe_volumes").paginate():
        for vol in page["Volumes"]:
            if vol["State"] == "available":
                found.append(item("ebs", vol["VolumeId"], region, f"{vol['Size']} GB",
                                  hours_since(vol.get("CreateTime")),
                                  round(vol["Size"] * EBS_GB_MONTH / GB_MONTH_HOURS, 5)))
            else:
                attached_gb += vol["Size"]

    elbv2 = session.client("elbv2", region_name=region, config=BOTO_CFG)
    for page in elbv2.get_paginator("describe_load_balancers").paginate():
        for lb in page["LoadBalancers"]:
            kind = {"application": "alb", "network": "nlb"}.get(lb.get("Type"), "alb")
            found.append(item("elb", lb["LoadBalancerName"], region, kind.upper(),
                              hours_since(lb.get("CreatedTime")), FLAT_HOURLY.get(kind)))
    elb = session.client("elb", region_name=region, config=BOTO_CFG)
    for page in elb.get_paginator("describe_load_balancers").paginate():
        for lb in page["LoadBalancerDescriptions"]:
            found.append(item("elb", lb["LoadBalancerName"], region, "CLB",
                              hours_since(lb.get("CreatedTime")), FLAT_HOURLY["clb"]))

    eks = session.client("eks", region_name=region, config=BOTO_CFG)
    for page in eks.get_paginator("list_clusters").paginate():
        for name in page["clusters"]:
            cluster = eks.describe_cluster(name=name)["cluster"]
            found.append(item("eks", name, region, "",
                              hours_since(cluster.get("createdAt")), FLAT_HOURLY["eks"]))

    rds = session.client("rds", region_name=region, config=BOTO_CFG)
    for page in rds.get_paginator("describe_db_instances").paginate():
        for db in page["DBInstances"]:
            if db.get("DBInstanceStatus") in ("stopped", "stopping", "deleting"):
                continue
            cls = db["DBInstanceClass"]
            found.append(item("rds", db["DBInstanceIdentifier"], region, cls,
                              hours_since(db.get("InstanceCreateTime")), RDS_HOURLY.get(cls)))
    return found, attached_gb


def free_tier_usage(session):
    """AWS Free Tier usage this month (legacy free tier accounts). Empty if not available."""
    out = []
    client = session.client("freetier", region_name="us-east-1", config=BOTO_CFG)
    token = None
    while True:
        kwargs = {"maxResults": 100}
        if token:
            kwargs["nextToken"] = token
        page = client.get_free_tier_usage(**kwargs)
        for u in page.get("freeTierUsages", []):
            limit = float(u.get("limit") or 0)
            if not limit:
                continue
            used = float(u.get("actualUsageAmount") or 0)
            forecast = float(u.get("forecastedUsageAmount") or 0)
            pct = used * 100 / limit
            if pct >= 50 or forecast >= limit:
                out.append({
                    "service": u.get("service"), "usage_type": u.get("usageType"),
                    "description": (u.get("description") or "")[:120],
                    "used": round(used, 1), "limit": round(limit, 1), "unit": u.get("unit", ""),
                    "pct": round(pct, 1), "forecast_pct": round(forecast * 100 / limit, 1),
                })
        token = page.get("nextToken")
        if not token:
            return out


def lambda_handler(event, context):
    session = boto3.session.Session()
    account_id = session.client("sts", config=BOTO_CFG).get_caller_identity()["Account"]
    regions = [r["RegionName"] for r in
               session.client("ec2", region_name="us-east-1", config=BOTO_CFG).describe_regions()["Regions"]]

    resources, errors, attached_gb = [], [], 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {r: pool.submit(scan_region, session, r) for r in regions}
        for region, fut in futures.items():
            try:
                found, gb = fut.result()
                resources.extend(found)
                attached_gb += gb
            except Exception as err:  # one region failing must not stop the report
                log.warning("scan failed in %s: %s", region, err)
                errors.append(f"{region}: {type(err).__name__}")

    if attached_gb > EBS_FREE_GB:
        resources.append(item("ebs_total", "ebs-total", "all regions", f"{attached_gb} GB in use",
                              0.0, round((attached_gb - EBS_FREE_GB) * EBS_GB_MONTH / GB_MONTH_HOURS, 5)))

    try:
        free_tier = free_tier_usage(session)
    except Exception as err:
        log.info("free tier usage not available: %s", err)
        free_tier = []

    report = {
        "type": "joindevops.resource_scan",
        "version": 1,
        "account_id": account_id,
        "scanned_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "regions_scanned": len(regions),
        "resources": sorted(resources, key=lambda r: -(r["hours"] or 0))[:MAX_ITEMS],
        "free_tier": free_tier[:30],
        "errors": errors[:20],
    }
    log.info("found %d resources, %d free tier items, %d region errors",
             len(resources), len(free_tier), len(errors))
    if report["resources"] or report["free_tier"] or event.get("always_publish"):
        session.client("sns", region_name=os.environ["TOPIC_ARN"].split(":")[3], config=BOTO_CFG).publish(
            TopicArn=os.environ["TOPIC_ARN"], Subject=SUBJECT, Message=json.dumps(report))
    return {"resources": len(resources), "free_tier": len(free_tier), "errors": errors}
