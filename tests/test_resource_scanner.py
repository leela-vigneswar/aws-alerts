"""Local test for the member-side scanner with mocked AWS (moto)."""
import json
import os
import sys

import boto3
from moto import mock_aws

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lambda", "resource_scanner"))


@mock_aws
def test_scan_publishes_report(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    sns = boto3.client("sns", region_name="us-east-1")
    topic = sns.create_topic(Name="joindevops-B12-919876543210")["TopicArn"]
    sqs = boto3.client("sqs", region_name="us-east-1")
    q = sqs.create_queue(QueueName="capture")["QueueUrl"]
    q_arn = sqs.get_queue_attributes(QueueUrl=q, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    sns.subscribe(TopicArn=topic, Protocol="sqs", Endpoint=q_arn)
    monkeypatch.setenv("TOPIC_ARN", topic)

    ec2 = boto3.client("ec2", region_name="ap-south-1")
    ec2.run_instances(ImageId="ami-12c6146b", MinCount=1, MaxCount=1, InstanceType="t3.large")
    ec2.allocate_address(Domain="vpc")
    ec2.create_volume(AvailabilityZone="ap-south-1a", Size=40)

    import scanner
    result = scanner.lambda_handler({}, None)
    assert result["resources"] >= 3

    body = json.loads(sqs.receive_message(QueueUrl=q)["Messages"][0]["Body"])
    assert body["Subject"] == "JOINDEVOPS_RESOURCE_SCAN"
    report = json.loads(body["Message"])
    kinds = {(r["kind"], r["detail"]) for r in report["resources"]}
    assert ("ec2", "t3.large") in kinds
    assert ("ebs", "40 GB") in kinds
    assert any(k == "eip" for k, _ in kinds)
    assert report["type"] == "joindevops.resource_scan"
