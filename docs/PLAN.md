# CloudScale implementation plan

The release boundary is a reviewed Terraform plan for one AWS account and environment. Local work never requires an AWS account. Applying resources, sending notifications, inducing load and terminating an instance each require operator action.

| Phase | Build | Validation gate |
| --- | --- | --- |
| 1. Foundation | Git hygiene, state bootstrap, separate dev and prod roots, release package tooling | Check toolchain, initialize providers without state access, inspect package |
| 2. Application | Responsive operations dashboard, Python API, PostgreSQL schema, restricted database user, local SQLite mode | Test health, data aggregation, database failure, UI and PostgreSQL where available |
| 3. Platform | Two-zone VPC, private RDS, public ALB, private EC2 fleet, encrypted S3 releases and scoped identity | Format and validate both roots, test resource plans with mock providers |
| 4. Operations | CloudWatch dashboard, alarms, email, budget, load and recovery tools, teardown workflow | Offline alarm and scaling checks, exercise smoke and load locally, verify safety guards |
| 5. Handoff | CI, design diagram, runbook, evidence and cost model, interview guide | Repeat local suite and record actual results. Defer chargeable AWS checks until approval |

Development prioritizes a short-lived, single-node lab with a two-zone network. Production prioritizes independent egress paths, redundant compute, Multi-AZ database and TLS. See [validation record](TESTING.md) for the status of each gate.
