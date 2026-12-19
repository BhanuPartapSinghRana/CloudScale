# Interview guide

## A one-minute walkthrough

“I built CloudScale to answer two questions. Can I replace an application server without losing request history? Can I distinguish an unhealthy server from a shared database outage? An Application Load Balancer sends traffic to replaceable private EC2 workers. PostgreSQL holds the shared events. Terraform creates the network, database, fleet, alerts and budgets. I separated process health from database readiness so a database outage does not cause a wave of unnecessary server replacements. I tested the application, PostgreSQL privileges and Terraform plans locally. My next evidence would come from approved AWS scale-out and recovery tests.”

## Be ready to explain the trade-offs

**Why two zones and three subnet types?** The internet-facing ALB needs public routes. Compute needs outbound package and API access. RDS only needs private connectivity. The production design puts a NAT gateway in each zone and keeps at least two workers. Dev accepts a shared gateway and a single worker to control cost.

**Why avoid using the master password on EC2?** A compromised worker should have only its application privileges. The initialization Lambda can access the managed master secret. A worker reads only its runtime secret, inserts event rows and queries them. The local test demonstrates that the app cannot delete or drop those rows.

**Why use two scaling policies?** Request count can reveal pressure on an I/O-bound application while CPU stays low. CPU catches more expensive requests. Target tracking can add capacity when either metric is high. Revisit targets after measuring response latency and DB connections. At six regular prod nodes and eight worker threads per node, the app can hold roughly 48 runtime database connections before any rollout surge.

**What happens when one EC2 instance fails?** The ALB stops normal routing to an unhealthy target. ELB health feeds the ASG and replacement is automatic. The dev recovery script deliberately terminates a member while preserving desired capacity. It checks replacement identity and healthy membership. Real recovery time still needs a timed cloud exercise.

**What if the database fails?** PostgreSQL Multi-AZ maintains a standby in a second zone. Clients use the writer endpoint, drop broken connections and reconnect. Requests can fail during failover. A standby also replicates mistakes, so recovery from bad writes relies on backups and a tested point-in-time restore.

**How do you avoid concurrent Terraform edits?** Each environment has an independent state key and a native S3 lock file. Versioning provides recovery options. Separate roles and preferably accounts keep environment access scoped.

**What did the load test prove?** The local Granian and SQLite demo completed two 120-second holds at 836 requests/s with all 200,640 probes successful. At 837 requests/s, 23 requests missed their start deadlines before reaching the application. That is why the driver counts skipped starts separately from HTTP errors. See the [measured results](TESTING.md#zero-skip-capacity-above-500-requests-per-second). Cloud capacity and availability still require a deployment and separate measurements.

**What would you improve before a business launch?** Establish SLOs from real traffic, add identity-based access, automate app secret rotation, measure restore times, bound cross-zone and log costs, and consider asynchronous aggregation when event-table queries become expensive.

## Suggested demonstration

Start the sample dashboard, switch time windows, run a probe and show recent events. Open the architecture diagram, trace a request to PostgreSQL, then show the security groups and the rejected-access Terraform test. Finish with the cost table, test record and the planned recovery criteria. Identify screenshots as local or AWS evidence throughout.
