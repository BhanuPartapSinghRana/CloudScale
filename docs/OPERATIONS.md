# Operator runbook

## Monitor a release

Run from the repository root with an authorized AWS CLI profile and the correct region. Inspect the account before changing anything.

```powershell
aws sts get-caller-identity
$d = terraform -chdir=infra/dev output -json deployment | ConvertFrom-Json
aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names $d.asg --region $d.region
aws elbv2 describe-target-health --target-group-arn $d.target_arn --region $d.region
aws autoscaling describe-instance-refreshes --auto-scaling-group-name $d.asg --region $d.region
aws cloudwatch describe-alarms --alarm-name-prefix "$($d.asg)-" --region $d.region
```

The dashboard shows request count, 5xx percentage, target health, readiness, EC2/RDS CPU and fleet size. Check the SNS subscription has been confirmed and that alarms have data. The independent scaling policies create additional AWS-managed alarms. Leave those under policy control.

| Alarm | Trigger in two of three periods | First checks |
| --- | --- | --- |
| cpu | Average fleet CPU above 80%, 5-minute samples | CPU credits, load, scaling history, maximum size |
| targets | Maximum healthy target count below the minimum, 1 minute | ALB health reason, ASG activity, new release, AZ status |
| ready | Lowest reported readiness below 1, 2 minutes | Probe endpoint, secret access, RDS events, egress and DNS |
| storage | RDS free space below 5 GiB, 5 minutes | Storage growth, index size, max storage and retention |
| 5xx | Combined error rate above 2%, 1 minute | Separate ALB errors from target errors, inspect failed endpoints |

The rate is 100 × (target 5xx + ALB 5xx) / (forwarded requests + ALB 5xx), with a zero guard. It estimates failed service attempts. See [ALB metric definitions](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-cloudwatch-metrics.html). The targets and readiness alarms treat missing data as breaching. A missing individual heartbeat can be masked by another reporting node. ALB target health provides a separate signal. Low traffic and startup can cause brief alarm transitions.

## Diagnose deployment failures

1. **Backend fails.** Check the SSO session, region, bucket and exact state key. Resolve lock contention with the owner of the running operation. Never overwrite a state object or unlock a live writer.
2. **Schema fails.** Read the CloudWatch log group `/aws/lambda/cloudscale-dev-schema` or its production equivalent. Confirm the RDS endpoint and secret ARNs, private routes, group-to-group TCP 5432 and HTTPS for Secrets Manager. Keep secret values out of logs. After fixing the cause, review a fresh Terraform plan. If necessary use `terraform -chdir=infra/dev plan -replace=module.database.aws_lambda_invocation.schema` and review before applying the replacement.
3. **Hosts do not register.** Check the instance launch reason, EC2 system log, boot package availability, S3 permissions, artifact digest and ALB checks. The system log may contain cloud-init output. Gunicorn and systemd logs remain local to the instance. This design grants no SSH or SSM sessions. Use your approved diagnostic procedure for deeper host access. Avoid opening port 22.
4. **Health works but readiness fails.** Check RDS availability, certificate bundle, DNS and Secrets Manager reachability. Broken PostgreSQL connections are discarded. Recheck readiness on subsequent requests. Investigate persistent failures before replacing compute.
5. **Unexpected cost.** Check account-wide usage, active NAT gateways, unattached addresses, load balancers, snapshots, volumes and experiments in other regions. The budget is an alert only.

## Update and restore

Run `scripts/validate.py`, review the new digest and any AMI change, then repeat the deployment plan and approval steps. Confirm the ASG instance refresh finishes and targets are healthy. An apply can finish before the refresh. If faulty, rebuild the previous known-good release with its AMI and apply the reviewed change. Do not assume replacing an instance reverses SQL.

RDS manages [master secret rotation](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/rds-secrets-manager.html). The runtime password is generated once. It has no automatic rotation schedule. To rotate it, schedule a maintenance window, generate a new random value directly in Secrets Manager for the runtime secret, and explicitly replace the schema invocation using a reviewed plan. It applies the current secret to the database role. New connections can fail during the gap. Confirm readiness from a fresh worker. If necessary restore the previous secret version and repeat initialization.

For data recovery, identify a safe UTC timestamp and [restore RDS to a new instance](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_PIT.html) in the private DB subnet group with encryption and the intended security group. Obtain spend approval first. Validate rows and permissions privately. Plan a controlled change to adopt the restored instance in Terraform, reconcile secret references, rerun initialization and rotate workers to the new endpoint. Preserve the original database until cutover is verified. Record actual recovery time and possible lost writes. Multi-AZ covers infrastructure failure and will also replicate accidental data changes.

## Cleanup

**Development destruction removes the database without a final snapshot.** Export any data you intend to retain. Stop load tests and check the account, region, workspace and state key. The dedicated release bucket is disposable. Store no unrelated files there.

```powershell
$python = (Resolve-Path .venv/Scripts/python.exe).Path
& $python scripts/cleanup.py dev
```

This only previews a destroy plan. To review a fresh plan and execute it, run the following command and type the exact account-bound phrase when prompted.

```powershell
& $python scripts/cleanup.py dev --destroy
```

For an incomplete apply with missing outputs, or to use Terraform directly, initialize the same backend, rebuild the release if absent and run the native commands below. Use one cleanup method. Confirm a destroy only after reviewing its scope.

```powershell
terraform -chdir=infra/dev plan -destroy
terraform -chdir=infra/dev destroy
terraform -chdir=infra/dev state list
```

For **production**, obtain explicit deletion approval and verify a restorable backup. Set `allow_teardown = true` in the ignored prod tfvars. Plan and apply that change separately to turn off ALB and RDS deletion protection. Confirm protections are off before running the cleanup script with `prod`. This also permits emptying the dedicated release bucket. The final RDS snapshot remains billable. Reset the local switch to false afterward. Remove external DNS records that Terraform did not create.

If deletion is interrupted, wait for service-managed network interfaces to detach, inspect remaining resources and retry the reviewed destroy from the same state. Verify the environment state is empty and check EC2, ASG, NAT, EIPs, ALB, RDS, snapshots, Secrets Manager, Lambda and S3 in the console. Check Cost Explorer after billing refresh.

The protected versioned **state bucket** is shared infrastructure and remains after application cleanup. Keep its bootstrap state. To retire it permanently, first confirm all consumers are gone, preserve required records and obtain separate approval. Only then remove all object versions and delete markers under the approved retention policy, remove the bootstrap `prevent_destroy` guard in a reviewed change and review a bootstrap destroy plan. Never automate emptying a live state bucket.
