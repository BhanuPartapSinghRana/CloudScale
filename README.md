# CloudScale

[![Validate CloudScale](https://github.com/BhanuPartapSinghRana/CloudScale/actions/workflows/validate.yml/badge.svg?branch=main)](https://github.com/BhanuPartapSinghRana/CloudScale/actions/workflows/validate.yml)

CloudScale is a three-tier AWS application built with Terraform, Python and PostgreSQL. Its dashboard records requests, tracks latency and runs a database-backed health check. The infrastructure spans two Availability Zones and supports rolling instance replacement, private networking and automated alerts.

[Architecture](#architecture) · [Run locally](#run-locally) · [Test results](#test-results) · [Deploy to AWS](docs/DEPLOY.md) · [Cost model](docs/COSTS.md) · [Operations](docs/OPERATIONS.md)

![CloudScale desktop dashboard with synthetic traffic, request volume and health checks](docs/dashboard.png)

[View the mobile dashboard](docs/mobile.png) · Both screenshots show generated local sample data.

## Architecture

```mermaid
flowchart TB
    Client["Allowed client"] -->|HTTPS| ALB
    DNS["Optional Route 53 alias"] -.-> ALB
    subgraph VPC["AWS VPC · two Availability Zones"]
      ALB["Public Application Load Balancer"]
      subgraph Fleet["EC2 Auto Scaling · private application subnets"]
        A["Zone A · Flask and Gunicorn"]
        B["Zone B · Flask and Gunicorn"]
      end
      ALB -->|HTTP 8080| A
      ALB -->|HTTP 8080| B
      subgraph Data["Isolated database subnets"]
        DB[("RDS PostgreSQL writer")]
        ST[("Multi-AZ standby")]
        DB -. synchronous replication .-> ST
      end
      A -->|TLS 5432| DB
      B -->|TLS 5432| DB
      A & B --> EP["S3 gateway endpoint"]
      A & B --> NAT["Zonal NAT gateways"]
    end
    EP --> S3["Private release bucket"]
    NAT --> SM["Secrets Manager"]
    ALB & DB -. metrics .-> CW["CloudWatch"]
    A & B -. readiness .-> CW
    CW --> SNS["SNS alerts"]
```

The diagram shows the production profile. The load balancer checks `/healthz` to decide whether a worker can serve traffic. A separate `/readyz` check exercises the database and feeds a CloudWatch alarm. This separation keeps a shared database incident from triggering fleet-wide replacements.

[Explore subnet routes, IAM boundaries, the schema initializer and failover behavior](docs/ARCHITECTURE.md).

### Environment profiles

| Setting | Development | Production |
| --- | --- | --- |
| Network | 10.42.0.0/16, 1 NAT gateway | 10.44.0.0/16, 1 NAT per zone |
| Fleet | 1–3 t3.micro, configurable minimum | 2–6 t3.small, configurable minimum |
| RDS PostgreSQL 17 | db.t4g.micro, Single-AZ, 20 GiB | db.t4g.small, Multi-AZ, 50 GiB |
| Backup retention | 1 day | 14 days, final snapshot on teardown |
| Ingress | Restricted IPv4 CIDR, HTTP or HTTPS | Restricted IPv4 CIDR, ACM and HTTPS required |
| Monthly account alert threshold | $100 | $250 |

Development deliberately has single points of failure. Use it for short experiments. The production profile protects the ALB and RDS from accidental deletion. Live capacity, recovery time and availability still need measurement.

## Run locally

Use Python 3.12 and Git. The demo creates a temporary SQLite database with sample events and listens on loopback. No AWS credentials are needed.

```powershell
git clone https://github.com/BhanuPartapSinghRana/CloudScale.git
cd CloudScale
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-local.txt
.\.venv\Scripts\python.exe scripts/demo.py
```

On macOS or Linux, clone the same repository, enter `CloudScale` and run the following commands.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-local.txt
.venv/bin/python scripts/demo.py
```

Open [the dashboard](http://127.0.0.1:8080), select a time window and click **Run health check**. The new probe appears in the recent requests table. Press Ctrl+C to stop. For an empty persistent SQLite database, use `app/server.py` in place of `scripts/demo.py`.

## Test results

| Scope | Observed result |
| --- | --- |
| Python | 54 unit and drill simulation tests passed |
| Terraform | Bootstrap, dev and prod validated. All six mock plan tests passed |
| PostgreSQL 17 | Repeated migrations and runtime access checks passed on a disposable local server |
| Browser | Desktop and mobile layout, live updates, filtering and health checks passed |
| Local capacity | **836 requests/s** across two 120-second holds, 200,640 successful probes, zero skips and zero errors |

The capacity test used Granian and SQLite on one Windows host. Client p95 latency was 6.5 ms in both holds. At 837 requests/s the driver missed 23 start deadlines. A 1,275 requests/s burst passed for 15 seconds and failed the longer test. The [34-stage results](docs/results/local-capacity.csv) include every missed and interrupted stage. See [how the benchmark works](docs/TESTING.md#zero-skip-capacity-above-500-requests-per-second) and the [full validation record](docs/TESTING.md).

To repeat the local validation suite with Python 3.12, Node.js and Terraform 1.11+ installed, run `.\.venv\Scripts\python.exe scripts/validate.py`. It builds the Linux package, downloads dependencies when needed and runs Terraform checks with the backend disabled.

## Deploy to AWS

**AWS deployment and live resilience drills remain unverified.** The measured rates apply only to the local probe workload. Review [estimated monthly costs](docs/COSTS.md) before using the [step-by-step deployment guide](docs/DEPLOY.md). The [operations runbook](docs/OPERATIONS.md) covers alerts, scaling, recovery and cleanup.

Keep real inputs, credentials, plans, state and raw evidence out of Git. Start with the example variables in each environment. The deployment uses separate S3 state keys and native locking. GitHub Actions validates the code without applying infrastructure.

## Service interface

| GET path | Purpose |
| --- | --- |
| `/` | Responsive dashboard with local assets |
| `/healthz` | Process liveness for ALB and replacement decisions |
| `/readyz` | Application and database read/write probe, 503 on failure |
| `/api/probe` | Dashboard and test probe with node alias, zone and engine |
| `/api/overview?minutes=60` | 30 time buckets, totals, mean handler latency, node count and up to 30 recent events. Accepts 15, 60 or 360 minutes |

Use only synthetic or non-sensitive workloads. A source IP allowlist is the access boundary. The application has no user login. Avoid sending credentials through the dashboard.

## Repository guide

| Path | Contents |
| --- | --- |
| [app](app/) | Flask endpoints, SQL, PostgreSQL adapter, deployment migration, HTML, CSS and JavaScript |
| [infra/bootstrap](infra/bootstrap/) | Protected versioned S3 state bucket |
| [infra/dev](infra/dev/) and [infra/prod](infra/prod/) | Independent backend keys, defaults, example variables, outputs and mock tests |
| [network](infra/modules/network/) | Subnets, routes, gateways and security groups |
| [database](infra/modules/database/) | RDS, Secrets Manager and private schema Lambda |
| [compute](infra/modules/compute/) | ALB, optional DNS, release bucket, launch template, IAM and scaling |
| [monitoring](infra/modules/monitoring/) | Dashboard, five operational alarms, SNS and AWS Budgets |
| [scripts](scripts/) and [tests](tests/) | Packaging, local checks, cloud drills and guarded cleanup |
| [GitHub Actions](.github/workflows/validate.yml) | Pull request and main-branch checks without AWS credentials |
| [docs](docs/) and [evidence](evidence/) | [Phases](docs/PLAN.md), runbooks, results and screenshot checklist |

See the [design walkthrough](docs/INTERVIEW.md) for trade-offs and a suggested demonstration.
