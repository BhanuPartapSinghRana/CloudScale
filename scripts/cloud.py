"""Operator-side commands. Requires AWS CLI v2 and an initialized Terraform root."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def aws(config, *args):
    result = subprocess.check_output(["aws", *args, "--region", config["region"],
                                      "--output", "json", "--no-cli-pager"], text=True)
    return json.loads(result) if result.strip() else {}


def deployment(environment):
    work = ROOT / "infra" / environment
    config = json.loads(subprocess.check_output(
        ["terraform", "output", "-json", "deployment"], cwd=work, text=True))
    if config["environment"] != environment or config["asg"] != f"cloudscale-{environment}":
        raise SystemExit("Unexpected state or group. Stop and check the backend.")
    caller = aws(config, "sts", "get-caller-identity")["Account"]
    if config["account"] != caller:
        raise SystemExit("The AWS CLI identity and deployed account differ.")
    return config


def fleet(config):
    result = aws(config, "autoscaling", "describe-auto-scaling-groups",
                 "--auto-scaling-group-names", config["asg"])
    group, = result["AutoScalingGroups"]
    if config["target_arn"] not in group["TargetGroupARNs"]:
        raise SystemExit("Target group mismatch")
    hosts = {i["InstanceId"] for i in group["Instances"]
             if i["LifecycleState"] == "InService" and i["HealthStatus"] == "Healthy"}
    tg = aws(config, "elbv2", "describe-target-health", "--target-group-arn", config["target_arn"])
    healthy = {t["Target"]["Id"] for t in tg["TargetHealthDescriptions"]
               if t["TargetHealth"]["State"] == "healthy"}
    return group, hosts & healthy
