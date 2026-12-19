# Evidence collection

The checked-in [desktop](../docs/dashboard.png) and [mobile](../docs/mobile.png) images are local demonstrations. AWS evidence has not been collected. Other files in this directory are ignored. Share only reviewed, redacted copies.

| Capture | What must be visible |
| --- | --- |
| 01-plan | Environment, Terraform version, resource summary, release commit and digest |
| 02-network | VPC resource map across two zones, six subnets and routes for all three tiers |
| 03-targets | Target health, port 8080, ASG minimum, desired and maximum |
| 04-database | PostgreSQL version, private status, encryption, retention and Multi-AZ flag |
| 05-app | Dashboard after a live probe, environment and PostgreSQL, with no sample label |
| 06-monitoring | CloudWatch window covering traffic, readiness, 5xx, CPU and fleet count |
| 07-scaling | Before and after ASG activity, new healthy target, request series and UTC times |
| 08-recovery | Termination event, replacement health, desired count and sampled probe failures |
| 09-alerts | SNS confirmation status, alarm states and account budget thresholds |
| 10-cleanup | Destroy summary, empty environment state and retained resources |

Use the same time zone and label every image with date, environment and test step. Retain the raw logs privately. Crop or mask account numbers, personal names, email, ARN values, public addresses, DNS names, database endpoints, session information and instance IDs. Never capture credentials, secret values, Terraform state or plan contents. Record any missing or failed checks explicitly.
