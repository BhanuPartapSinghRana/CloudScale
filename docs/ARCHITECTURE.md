# Architecture and decisions

## Production topology

```mermaid
flowchart TB
  User[Approved IPv4 source] -->|HTTPS 443| Edge[ACM certificate on ALB]
  DNS[Optional Route 53 alias] -. resolves .-> Edge
  subgraph VPC[CloudScale VPC]
    IGW[Internet gateway]
    subgraph A[Availability Zone A]
      subgraph PA[Public A]
        LA[ALB node A]
        NA[NAT gateway A]
      end
      subgraph AA[Private application A]
        EA[EC2 and Gunicorn]
      end
      subgraph DA[Isolated database A]
        RA[(PostgreSQL writer)]
      end
    end
    subgraph B[Availability Zone B]
      subgraph PB[Public B]
        LB[ALB node B]
        NB[NAT gateway B]
      end
      subgraph AB[Private application B]
        EB[EC2 and Gunicorn]
      end
      subgraph DB[Isolated database B]
        RB[(Synchronous standby)]
      end
    end
    Edge --> LA & LB
    LA & LB -->|HTTP 8080| EA & EB
    ASG[Regional Auto Scaling group] -. manages .-> EA & EB
    EA --> NA
    EB --> NB
    NA & NB --> IGW
    EA & EB -->|TLS 5432| Endpoint[RDS writer endpoint]
    Endpoint --> RA
    RA -. replication .-> RB
    Init[Schema Lambda in app subnets] --> Endpoint
    EA & EB --> GW[S3 gateway endpoint]
  end
  GW --> Code[Release bucket]
  IGW --> APIs[Regional AWS APIs and OS packages]
  Init -. reads master and writes runtime secret .-> Secrets[Secrets Manager]
  EA & EB -. read runtime secret .-> Secrets
  CW[CloudWatch] --> SNS[SNS] --> Mail[Confirmed email]
  EA & EB -. readiness .-> CW
  Edge & ASG & RA -. metrics .-> CW
  Budget[AWS Budgets] --> Mail
```

AWS places and manages the ALB nodes. The diagram illustrates a possible primary location. The ASG balances capacity across the two selected zones. During a disruption or rollout the distribution can change.

## Three tiers

1. **Presentation.** The ALB accepts requests only from the configured IPv4 range. Production terminates TLS with an existing regional ACM certificate and redirects port 80 to the configured hostname. Flask serves the static dashboard through the same origin as the API. No public S3 website or third-party JavaScript is required.
2. **Application.** Amazon Linux 2023 x86_64 hosts run two Gunicorn workers with four threads each under a restricted systemd user. Requests use a thread-local database connection. No session is stored on EC2. Each instance reads the artifact over the gateway endpoint and verifies SHA-256 before extracting it. IMDSv2 supplies the zone and an instance identifier that is hashed into a short alias.
3. **Data.** Private RDS PostgreSQL 17 stores timestamp, endpoint, response status, duration, node alias and zone. RDS encrypts storage and manages the master password. Clients verify the RDS certificate and hostname. A deployment-only Lambda initializes the schema over private networking, generates a password in memory and stores it in a separate secret. The app role receives CONNECT, schema USAGE, SELECT and INSERT. An owner-controlled trigger occasionally prunes events older than a day on insert. Quiet databases can retain older events until traffic resumes.

## Routing and trust boundaries

Each /16 uses six /24 subnets. The third octets are 0 and 1 for public, 10 and 11 for application, and 20 and 21 for database. Terraform selects the first two sorted available regional zones. Check zone offerings before deployment.

| Source | Allowed destination | Reason |
| --- | --- | --- |
| Approved client CIDR | ALB 80 and, with a certificate, 443 | HTTP lab access or redirect and HTTPS |
| ALB group | App group 8080 | Requests and liveness checks |
| App and setup groups | Database group 5432 | Runtime SQL and initialization |
| App and setup groups | TCP 443 outbound | Packages and AWS service endpoints via NAT or S3 gateway |
| Database subnets | VPC-local routing only | No inbound internet path or public database address |

Every subnet explicitly selects its route table. Public subnets use the internet gateway. App route tables use zonal NAT in production and share one gateway in development. Gateway endpoints keep regional S3 traffic off NAT. HTTPS egress allows arbitrary HTTPS destinations for package access. Tighter environments should use a vetted image and a controlled egress proxy or interface endpoints. There are no SSH rules or key pairs.

The EC2 role reads only this deployment's release prefix and runtime secret. It publishes only to the environment's custom CloudWatch namespace. The Lambda execution role has narrowly scoped log and secret access. The network-interface actions needed by the [Lambda VPC service](https://docs.aws.amazon.com/lambda/latest/dg/configuration-vpc.html) use wildcard resources with a deny for EC2 API calls originating in function code. Terraform manages secret identifiers. Secret values stay out of state, Git and user data.

## Failure and rollout behavior

- systemd restarts failed workers. The ALB checks `/healthz` every 15 seconds. Three failed checks remove a target from normal service. The ASG uses ELB health after a 300-second grace period. A completely unhealthy target group can [fail open](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html).
- A minute timer checks `/readyz` locally and reports a custom metric. A database outage degrades readiness while liveness remains available. Requests may fail until existing connections are discarded and the RDS endpoint resolves to the new writer. A Multi-AZ standby provides failover capacity and does not increase read throughput.
- [Target tracking](https://docs.aws.amazon.com/autoscaling/ec2/userguide/as-scaling-target-tracking.html) uses 55% mean CPU and 120 dev or 600 prod requests per target per minute. Either policy can scale out. Scale-in requires agreement. The configured floor and ceiling bound normal capacity. Terraform ignores desired-capacity drift. A rolling refresh can temporarily add capacity to maintain healthy targets.
- Updating code changes the ZIP digest, S3 key and launch-template version. Schema changes must support old and new workers concurrently. Wait for the refresh to finish after apply. To roll back code, rebuild the previously tested commit and reviewed AMI, plan and apply. A destructive schema change needs a separate recovery plan.
- S3 state uses [native Terraform lock files](https://developer.hashicorp.com/terraform/language/backend/s3), bucket versioning, TLS and server-side encryption. State recovery and database restore are independent operations. Separate accounts are preferable for production isolation.

## Local execution

Waitress binds to loopback with 16 reusable server threads. Its 192-connection limit leaves room for the dashboard alongside 160 persistent load-test connections. The local dispatcher samples repetitive queue depth warnings once per second and counts the additional warnings. All other warnings pass through. This limits synchronous logging while Waitress holds the task queue lock.

The local process uses four SQLite connections. Probes and readiness checks try the primary reader without waiting and use a second read-only connection when the first is occupied. Dashboard aggregation has an independent reader. Event writes use one serialized writer. Each connection has its own lock. SQLite write-ahead logging allows the report to scan history while probes continue. Each probe reads the database and waits for its event to commit before returning success.

Only the local database uses the `event_seconds` table. The initialization transaction backfills existing records, then installs triggers to update request counts, failures and duration totals by second and node. The chart reads the compact totals while the recent events table still reads individual requests. Both changes commit or roll back together. PostgreSQL continues to aggregate raw events.

The standard Waitress demo starts a single insert immediately when the writer is idle. The optional `scripts/native_demo.py` launcher uses Granian's native HTTP/1.1 runtime and one WSGI worker with 16 request threads. In this profile a probe that starts a new group waits four milliseconds outside the locks to allow other callers to join. Both profiles serialize writes. Group size is bounded by the request threads. Every caller waits for the transaction and a rollback fails the affected probes with 503. SQLite synchronization settings are unchanged. The first write and at most one write per minute thereafter check for events older than a day.

The adaptive ramp and TCP comparison limit concurrency to 16 outstanding probes. The verification at 100 requests/s and the search above that baseline use 32 independent workers. The 200 requests/s experiment compares a 32-worker control against repeated 64-worker holds. The search above 200 requests/s uses 64 workers throughout. At 500 requests/s the control uses 64 workers and the verification holds use 160. At that rate 125 requests can arrive during a 250 ms stall. The search above 500 requests/s retains the same 160 workers at every step and for both confirmation holds. Each rate must pass twice for 120 seconds.

Each worker in a strict hold reserves one start time in advance. The 500 requests/s verification and higher-rate search share 32 preconnected loopback HTTP/1.1 connections among 160 workers. If no socket is free the worker can open one, with setup time counting toward the start deadline. Each socket has one exclusive borrower until the response is read. Burst sockets stay in the pool until the hold drains, bounded by the worker count. The control and lower-rate profiles use one persistent connection per worker. A missed reservation or a start delayed beyond 50 ms counts as a skip. Workers never retry a failed slot. The reporting thread writes dashboard samples separately. Stage throughput includes the final drain. AWS continues to use Gunicorn and thread-local PostgreSQL connections.

## Measurement limits

The browser shows completed application events. The current overview call appears on the next refresh. It excludes static files, liveness and unknown paths. Success means a recorded status below 400. Latency measures handler execution before the final telemetry insert. Serving nodes counts distinct aliases seen in the window. Neither node count nor recorded success rate proves service availability. A database outage can also prevent recording the failed request. Use ALB errors, healthy targets and the independent readiness alarm together.

This is a single-region design. Before using sensitive data, add organizational authentication, audit and retention controls, an external synthetic check and a measured restore procedure. Evaluate backend TLS if policy requires encryption between ALB and EC2. There is no cross-region failover or measured SLA.
