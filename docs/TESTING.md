# Validation record and test procedures

## Local results

Observed on 19 December 2026 on Windows using Python 3.12, Terraform 1.14.8, AWS provider 6.75.0 and Node 24.16.0. No AWS credentials were needed for these results.

| Check | Result | Evidence and limits |
| --- | --- | --- |
| Python unit and drill simulations | 54 passed | Aggregation, concurrent SQLite startup, bounded journal lock handling, SQLite backfill and updates, status codes, database faults, group commit and rollback, isolated reporting, overflow reads, queue warnings, retention, production fallback prevention, drill authorization, replacement logic, loopback redirects, connection reuse, missed deadlines, worker saturation, per-slot accounting, pooled socket deadlines and cleanup, live p95 and CPU sampling, commit windows, retained burst connections, 200 and 500 RPS controls and repeats, and searches above 100, 200 and 500 requests/s, including continuation after a time limit |
| PostgreSQL 17.12 temporary server | Passed | Non-superuser database owner with CREATEROLE ran the migration twice. App reads and writes succeeded. DELETE, CREATE TABLE and DROP TABLE each returned SQLSTATE 42501. A fresh connection worked afterward |
| Browser | Passed | Headless Chrome with Playwright at 1440×1000 and 390×844. Checked overflow, live control, window changes, probe, expansion and filter. [Desktop](dashboard.png) and [mobile](mobile.png) are full-page captures |
| SQLite HTTP smoke | Passed | Real loopback Flask server, ephemeral database, health, readiness, probe and aggregate consistency |
| Local probe load | Passed | 4 requests/s for 15 seconds. 60 sent, 0 failed, 0 skipped, 14.84 s elapsed, 141.0 ms client p95 in one run |
| Packaging | Passed | Linux x86_64 ZIP built with Python 3.12 wheels and RDS trust store. Archive integrity checked. JavaScript and EC2 Bash template syntax passed |
| Terraform | Passed | Recursive format check, backend-disabled init and validate for bootstrap, dev and prod. Mock plans passed 3/3 dev and 3/3 prod for topology, CIDR rejection and minimum capacity rejection |
| GitHub Actions on Linux | [Live run history](https://github.com/BhanuPartapSinghRana/CloudScale/actions/workflows/validate.yml) | The Ubuntu runner checks the application, packaging, Terraform mocks, disposable PostgreSQL, Gunicorn and responsive views. Booting Amazon Linux 2023 with systemd requires a separate instance test |
| AWS | Pending approval | No live plan, apply, S3 locking, network reachability, TLS, RDS failover, alarms, email delivery, billing, scaling, recovery or destroy was tested |

The local latency is client wall time including connection setup and local host overhead. It cannot predict ALB latency or production throughput. The browser images contain generated history. The load test used an empty real SQLite database. The PostgreSQL test ran on localhost without RDS TLS or IAM. Terraform mocks check configuration and selected invariants, and cannot prove AWS service acceptance.

## Live demo load exercise

The running demo on loopback port 8081 used temporary SQLite storage with generated history. The first run exposed a scheduler issue. When the eight workers filled, the generator skipped future slots too early. The corrected generator waits for each slot and checks all outstanding requests. The repeat run on 19 December 2026 produced the following results.

| 30-second stage | Sent | Failed | Skipped | Client p95 | Latest 30 s on dashboard |
| --- | ---: | ---: | ---: | ---: | ---: |
| Before | — | — | — | — | 4 |
| 3 requests/s target | 89 | 0 | 1 | 1,516 ms | 90 |
| 9 requests/s target | 138 | 0 | 132 | 2,079 ms | 140 |
| 32 seconds after load | — | — | — | — | 3 |

Both stages missed their offered rates. All 227 dispatched probes succeeded. Browser refreshes and measurement queries also count on the dashboard. The 15-minute average handler time includes seeded requests and excludes the telemetry write. Client p95 includes end-to-end time. The run does not isolate a server throughput limit.

### Client bottleneck and repeat test

The original generator could skip a slot when all eight workers were occupied or the scheduler was more than a slot behind. It recorded only the sum, so the historical split of the 133 skips is unknown. Creating a urllib opener for every local request built unnecessary proxy and TLS machinery. In paired 12-second checks at 9 probes/s, setup alone took a median 95.9 ms on the original client. Switching plain HTTP loopback calls to direct HTTP connections reduced overall client p95 from 437 ms to 171 ms. Both short checks sent 108 probes without skips, so machine load may also have affected the earlier run.

Run `python tests/live.py --port 8081` from the project venv with the sample dashboard running on that port. The default demo port is 8080. Select **15 min** and **Live**. The helper checks that the server is the local SQLite demo, runs two 30-second stages and samples a 32-second cooldown. It writes `.build/live-probes.csv` and `.build/live-metrics.csv`. It exits unsuccessfully on dropped slots or unsuccessful responses.

| 19 Dec 2026 UTC | Sent / scheduled | Failed | Busy skips | Late skips | Peak in flight | Client p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 08:19:22, 3/s | 90 / 90 | 0 | 0 | 0 | 1 | 63 ms |
| 08:19:52, 9/s | 270 / 270 | 0 | 0 | 0 | 2 | 109 ms |

The server log independently recorded 360 successful HTTP 200 probes. The same eight-worker ceiling and running Flask/SQLite service were used. The latest rolling bucket contained 3 requests before testing, 90 and 266 at stage ends, 132 halfway through cooldown and 3 at the end. The windows use whole-second timestamps and include dashboard queries, so they do not align precisely with client batches. The result is local to this run.

## Local capacity test

Start `scripts/demo.py`, then run `python tests/capacity.py --port 8081` from the project venv, substituting the port of that demo. The default demo port is 8080. Open `/static/capacity.html` on the same local server and refresh the page for each new run. This view is for the local development server only. The release ZIP excludes it and its generated measurements. The test checks the SQLite demo identity on loopback and has no AWS target option.

The runner sends a scheduled stream of GET requests to `/api/probe`, including database reads and writes. It starts at 5 requests per second, increases the rate in 15-second stages, then narrows the first pass/miss interval in whole requests per second. A passing 60-second hold verifies a candidate. If it misses, the runner tries lower rates and refines the result with additional holds. A 32-second cooldown follows. The safety limits are 16 outstanding requests and a maximum target of 130 requests per second. Repeated failures or prolonged stalls stop the test.

The acceptance rule is at least 99% of the target delivered over the full measured interval, zero failed HTTP probes and p95 client time at most 250 ms. Throughput counts successful completions and includes any final drain time. The latency percentile covers dispatched requests from client start to response. Worker saturation and scheduling delays are recorded separately as skipped requests. A late slot is discarded when it is more than one request interval or 50 ms behind, whichever is longer.

The blue curve shows successful completions in short intervals, while the cards show the running stage totals and averages. On completion the cards show the best sustained stage. The dashboard volume beneath the graph comes from the latest server sample and includes other application requests in a rolling 30-second window. The original dashboard's 15-minute success rate cannot detect a request that the client never sent.

Each run writes `.build/capacity-stages.csv` and `.build/capacity-dashboard.csv`. Save a copy before repeating. The load generator, browser, Flask development server and SQLite all share one computer. Treat the result as the highest observed local rate meeting these thresholds. A short ramp may overestimate capacity and isolated spikes can lower it. Repeat on an idle machine with a separate client and longer holds for production sizing.

### Original local capacity on 19 December 2026

On this computer the highest passing one-minute target was **36 requests/s**. The 15-second ramp reached a passing target of 62, which missed the throughput criterion over a minute. Across 19 stages, 24,053 probes reached the server and all returned HTTP 200. Of 24,840 scheduled, 741 were skipped with all client workers occupied and 46 were late. Backend logs agreed with the client count. The system experienced short pauses during several holds, so a single rate cannot characterize every run.

| One-minute target | Successful probes | Skipped | Delivered/s | Client p95 | Result |
| ---: | ---: | ---: | ---: | ---: | --- |
| 62 | 3,651 | 69 | 60.83 | 234 ms | Miss |
| 49 | 2,559 | 381 | 42.65 | 94 ms | Miss |
| 39 | 2,247 | 93 | 37.45 | 47 ms | Miss |
| 31 | 1,855 | 5 | 30.92 | 47 ms | Pass |
| 35 | 2,100 | 0 | 35.00 | 32 ms | Pass |
| 37 | 2,159 | 61 | 35.98 | 46 ms | Miss |
| 36 | 2,160 | 0 | 36.00 | 63 ms | Pass |

### After local tuning on 19 December 2026

The initial 36 requests/s was a result for the entire local setup. In short instrumented comparisons, repeatedly opening SQLite and closing its last connection made the first read and request teardown expensive. The original Flask development server also created threads per connection. This first optimization used eight Waitress threads, one persistent read connection, one locked write connection and a retention check at most once per minute. Writes remain synchronous from the caller's perspective. No probe response is cached.

These eight-second diagnostic runs used 30,000 initial rows and 60 scheduled probes/s. The first read includes any connection setup. Times are p95 in milliseconds. Runs occurred sequentially under variable host load and are useful for identifying overhead, not isolating an exact percentage of the gain.

| Server | SQLite lifetime | First read | Insert | Client | Completed |
| --- | --- | ---: | ---: | ---: | ---: |
| Werkzeug | Per request | 293.33 | 42.91 | 324.71 | 470/480 |
| Waitress | Per request | 25.51 | 4.01 | 42.91 | 480/480 |
| Werkzeug | Reused | 0.26 | 1.53 | 28.73 | 480/480 |
| Waitress | Reused | 0.23 | 1.60 | 27.93 | 480/480 |

An initial rerun with the original scheduler missed seven deadlines even at 20 requests/s with only two outstanding requests. That run was stopped after the 15/s hold missed 63 slots. Independent file-write timings did not reproduce the pause. The revised runner moves dashboard file writes off the request scheduler and records both maximum dispatch lag and publication time. The HTTP client, 16-probe limit, endpoint, rate sequence, durations, backoff and acceptance rule stayed the same. The exact cause of each prior stall is unknown.

The completed comparison ran from 09:02:39 to 09:13:42 UTC. Across 21 stages, 46,379 of 46,560 scheduled probes were sent. All returned success. The SQLite probe count increased by exactly 46,379 rows and its quick check passed. The client skipped 169 slots at its in-flight limit and 12 late slots. The last dashboard bucket fell from 2,569 requests to 3 during cooldown.

| One-minute target | Delivered/s | Client p95 | Failed | Skipped | Result |
| ---: | ---: | ---: | ---: | ---: | --- |
| 71 | 70.40 | 32 ms | 0 | 36 | Pass |
| 80 | 80.00 | 32 ms | 0 | 0 | Pass |
| 84 | 83.72 | 32 ms | 0 | 17 | Pass |
| 86 | 85.99 | 31 ms | 0 | 0 | Pass |
| 87 | 86.83 | 47 ms | 0 | 10 | Pass |
| 88 | 87.57 | 32 ms | 0 | 26 | Pass |
| 89 | 88.09 | 32 ms | 0 | 53 | Miss |

The best passing target was 88 requests/s and the highest target with zero skips was 86. The 89 target needed 88.11 successful completions/s including final drain. Host scheduling and concurrency limits still affect the result. The comparison measures a local setup over one minute, without any AWS capacity claim.

### Strict 100 requests/s check on 19 December 2026

This section records the earlier 16-worker results. The current `--zero-skips` command uses the same rate sequence with the independent workers described in [repeated verification](#repeated-100-rps-verification).

With the SQLite sample running, use the following command from the project venv. Change the port to match the demo.

```powershell
.\.venv\Scripts\python.exe tests/capacity.py --port 8081 --zero-skips
```

Open [the live comparison](http://127.0.0.1:8081/static/capacity.html?baseline=87.57) once the runner starts. Refresh the tab on each new run. The strict check holds 88 requests/s for 60 seconds, then 100 for 120 seconds with HTTP/1.1 keep-alive. Each stage starts a new pool. The client never retries failed probes and does not queue a missed slot. The same 16-probe ceiling, late threshold, 99% throughput floor and 250 ms p95 ceiling apply. **Any skip or failed response fails the stage.** A miss in either stage makes the command exit unsuccessfully. The dashboard shows each stage and leaves the last hold on the cards after cooldown. Use `--compare-tcp` instead of `--zero-skips` for one minute each of fresh connections at 88 and 100, then two one-minute keep-alive holds at 100.

The earlier 88/s hold had 26 busy skips and no late slots. The client had 16 outstanding probes on all 26 occasions. The original trace lacked per-request timings. A fresh-connection control reproduced this pattern with 28 busy skips, 22.31 ms maximum dispatch lag and a 719.82 ms maximum client time. A separate keep-alive profile also hit the cap during slow synchronous writes. The longest individual insert took about 51 ms and the longest insert including lock wait took 178 ms. These observations identify sources of contention but cannot assign an exact cause to each historical skip.

On this Windows host, one 2,400-probe trace spent a median 12.78 ms connecting, with median round-trip time of 15.73 ms. Separate 30-second checks with six dashboard refreshes during the load and an isolated reporting connection measured client p95 of 28.14 ms for fresh connections and 3.55 ms for reused connections. These are sequential measurements. Client latency now uses the high-resolution performance counter. SQLite still commits every successful event. The new writer groups only queued writes. Dashboard calculations and disk publication run on the reporting thread.

**Control readings before group commit**

| Transport | Target/s | Sent | Busy | Late | Failed | Client p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Fresh TCP | 88 | 5,252 | 28 | 0 | 0 | 28.8 ms |
| Fresh TCP | 100 | 6,000 | 0 | 0 | 0 | 27.9 ms |
| Keep-alive 1 | 100 | 5,998 | 0 | 2 | 0 | 4.7 ms |
| Keep-alive 2 | 100 | 5,703 | 77 | 220 | 0 | 89.5 ms |

**Strict verification with group commit**

| Run | Target/s | Duration | Successful | Busy | Late | HTTP failures | Delivered/s | Client p95 | Peak in flight |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| First | 88 | 60 s | 5,279 | 0 | 1 | 0 | 87.98 | 8.1 ms | 6 |
| First | 100 | 120 s | 12,000 | 0 | 0 | 0 | 100.00 | 5.1 ms | 7 |
| Repeat | 88 | 60 s | 5,277 | 3 | 0 | 0 | 87.95 | 11.1 ms | 16 |
| Repeat | 100 | 120 s | 11,969 | 3 | 28 | 0 | 99.74 | 36.1 ms | 16 |

The first 100/s hold succeeded over 120 seconds. The repeat missed 31 slots. Its maximum wake-up lag was 131.39 ms, compared with 131.49 ms at dispatch. The late threshold remains 50 ms. A larger pool alone would not address these 28 late starts. Both full commands returned a nonzero exit code because each included a missed 88/s stage. The 88/s and 100/s holds occurred at different times on the same Windows host, so the lower rate could encounter a longer stall. The results confirm a clean 100/s window and show how variable that throughput is. They cannot establish a guaranteed zero-skip rate.

The SQLite probe count increased by 17,279 and 17,246 respectively, exactly matching successful HTTP probes across both stages in each run. SQLite's quick check passed after both runs. No infrastructure was deployed for these measurements.

### Repeated 100 RPS verification

Use an active sample demo from this repository and open [the live dashboard](http://127.0.0.1:8081/static/capacity.html?baseline=99.74&watch=1) before starting. Adjust the URL and port together. Save the results before another run.

```powershell
.\.venv\Scripts\python.exe tests/capacity.py --port 8081 --repeat-100 3
```

The optional Windows launcher temporarily runs the benchmark and the verified project demo at AboveNormal scheduling priority. It checks the loopback listener, venv, command line and demo identity. It restores the server priority on normal completion or error. The driver process exits after the series. If the shell is forcibly killed while the test runs, restart the demo to return it to its usual priority. No other applications need to be closed and no persistent system settings are changed.

```powershell
.\scripts\verify-capacity.ps1 -Port 8081 -Runs 3
```

Each run schedules 12,000 requests to `/api/probe` at 10 ms intervals. A series accepts two to five holds. A hold must deliver 99% of target or better, with p95 ≤ 250 ms, no failed HTTP requests and **zero missed slots**. The series fails if any hold misses. The 32 workers open loopback connections before the timed interval. Each worker claims at most one future slot, waits independently and reads the entire response before claiming another slot. A slot with no worker available by its due time counts as busy. A worker that starts more than 50 ms late drops the slot. The driver never resends a failed request or defers a missed slot. The adaptive ramp and TCP control still use the original 16-worker driver.

At 100 requests/s, 16 outstanding probes cover roughly 160 ms of simultaneous delay. The previous repeat reached 203.61 ms maximum latency. The updated ceiling of 32 provides headroom for about 320 ms of delay. The prior repeat had 28 late starts and three busy skips. Its maximum wake-up and dispatch delays were 131.39 and 131.49 ms. These aggregates identify why the driver skipped slots, but cannot reconstruct the cause of each historical operating system pause.

The stages CSV records the actual peak in flight. `.build/capacity-slots.csv` adds one row per scheduled slot with the request number, worker, target start relative to the hold, reservation lead, start lag, latency and outcome. For a busy skip, lag is how far past the deadline the reservation attempt occurred. Skips have no HTTP latency and do not enter the percentile. A late reservation and a failed HTTP response have different outcomes.

#### Local measurements on 19 December 2026

All six holds used 100 requests/s for 120 seconds against the same SQLite sample instance. No HTTP request failed. The first series used normal priority. The second series used the Windows launcher.

| Series | Run | Successful | Busy | Late | Delivered/s | p95 ms | Peak in flight | Maximum start lag on sent probes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Normal | 1 | 11,885 | 110 | 5 | 99.03 | 20.3 | 32 | 46.58 ms |
| Normal | 2 | 11,833 | 157 | 10 | 98.61 | 116.0 | 32 | 47.93 ms |
| Normal | 3 | 12,000 | 0 | 0 | 100.00 | 19.2 | 14 | 18.31 ms |
| AboveNormal | 1 | 12,000 | 0 | 0 | 100.00 | 5.3 | 10 | 9.09 ms |
| AboveNormal | 2 | 12,000 | 0 | 0 | 100.00 | 3.4 | 8 | 6.47 ms |
| AboveNormal | 3 | 12,000 | 0 | 0 | 100.00 | 4.0 | 9 | 7.37 ms |

Normal priority produced 35,718 successful probes. One probe took 1.22 seconds during the first hold. In the second hold 147 of 167 skips fell in a four-second window during which Windows recorded 100% CPU utilization. The later three holds each passed. Their combined probe count matched 36,000 new successful events in SQLite. The database quick check passed after each series. The server priority returned to Normal.

The CPU samples covered portions of the series. Average utilization was 61.9% across 277 samples in the first series and 18.8% across 322 samples in the second. Utilization reached 95% or more in 62 samples from the first series and none from the second. This is a repeatable result across the three measured holds under the latter conditions. The tests do not separate scheduling effects from variations in background work, demonstrate zero skips on a saturated host, or predict production AWS throughput.

### Zero-skip capacity above 100 requests per second

From the project root, start the SQLite sample and open [the capacity dashboard](http://127.0.0.1:8081/static/capacity.html?baseline=100&watch=1) with the demo's port. With the local demo on 8081, choose one command.

```powershell
# Windows, same temporary process priority as the passing 100/s series
.\scripts\verify-capacity.ps1 -Port 8081 -FindLimit

# Regular priority, also available on other platforms with the venv activated
python tests/capacity.py --port 8081 --find-limit
```

The loopback-only runner starts at 110 requests/s and increases the target in 15-second steps. After the first miss it tests intermediate rates in whole requests/s. A screen pass qualifies a candidate for a longer check. **A rate is confirmed only after two consecutive 120-second holds** with zero skips, zero HTTP failures, delivery of at least 99% of the target including final drain and client p95 at or below 250 ms. Every probe reads and commits to SQLite. The worker cap stays at 32 and the start deadline stays at 50 ms.

On a disqualifying slot during a long hold, workers stop reserving new slots and finish outstanding reservations. The table shows the actual duration of a shortened hold. In `capacity-stages.csv`, `untested` counts the unreserved tail. Every reserved slot is recorded in `capacity-slots.csv` as successful, failed, busy or late. The runner reduces the target by about 15% until a rate is confirmed, then halves the interval between a confirmed rate and a miss. The baseline of 100 must also pass both holds if the search drops that low. A new pair starts only if four minutes remain in a 30-minute search budget. The ceiling of 1,200 requests/s and the time budget bound the test. A 32-second cooldown follows it. Retain the CSVs before starting another run.

On completion the cards show the second hold at the highest confirmed rate. The chart and table retain the faster short tests and all failed attempts. The boundary is specific to the host, client configuration, live dashboard activity and workload during the run. Transient delays can cause a lower rate to miss after a higher rate passed briefly. It is not a guarantee of continuous capacity or an estimate of AWS performance.

#### Local result on 19 December 2026

The Windows search ran from 10:06:41 to 10:24:45 UTC including cooldown. The highest rate that passed both holds was **172 requests/s**. The highest clean 15-second step was 461 requests/s. At that same rate, two skips ended the longer attempt after 53.8 seconds. The 187 requests/s target passed once and had two skipped slots on the repeat. All successful probes were committed to the same local SQLite database.

| Target/s | Hold | Elapsed | Successful | Busy skips | Late skips | Client p95 | Result |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 172 | 1 | 120 s | 20,640 | 0 | 0 | 7.8 ms | Pass |
| 172 | 2 | 120 s | 20,640 | 0 | 0 | 7.9 ms | Pass |
| 173 | 1 | 120 s | 20,760 | 0 | 0 | 4.6 ms | Pass |
| 173 | 2 | 36.09 s | 6,230 | 3 | 0 | 8.3 ms | Miss |

The 173/s repeat occupied all 32 workers and the longest request took 236.59 ms. The remaining 14,527 slots were never reserved. Across 29 stages, the driver reserved 247,257 slots. It recorded 315 busy skips, 3 late skips and no HTTP failures. SQLite recorded exactly 246,939 new successful probes and passed its quick check. The launcher restored the server's Normal priority.

### Repeated 200 RPS verification

Start the local sample, open [the comparison view](http://127.0.0.1:8081/static/capacity.html?baseline=172&watch=1) and run one command with the demo's port.

```powershell
# Windows with temporary AboveNormal scheduling for the demo and client
.\scripts\verify-capacity.ps1 -Port 8081 -Rate 200 -Runs 3

# Regular priority from an activated virtual environment
python tests/capacity.py --port 8081 --repeat-200 3
```

The first two-minute hold is a 32-worker control on the updated server. It is reported separately. The next three independent holds use 64 persistent connections each. The target stays at 200 starts/s, one every 5 ms. Every hold runs for 120 seconds and accounts for 24,000 slots. The verification passes only if **all three** verification holds complete every slot, have zero HTTP failures, meet the 99% throughput floor including final drain, and have p95 at or below 250 ms. A late start beyond 50 ms is still skipped. A missed slot is never retried. The exit code reflects the verification holds. Check the control row for its own result.

#### Why the earlier 173/s repeat skipped three slots

In stage 29, slots 6226–6228 fell due at 35.9884, 35.9942 and 36.0000 seconds. At each instant all 32 earlier probes were still in flight. Of those, 28 had total latency above 100 ms. The next completion was 14.16 ms after the first missed slot. All three misses were caused by exhausted client capacity. The longest response was 236.59 ms. The trace captures the end-to-end delay but cannot attribute that stall to an individual disk, CPU or database operation.

At 200/s, a 250 ms response delay could occupy 50 connections. The 64-worker profile leaves additional room for variation. It does not increase the scheduled rate. The local server now has 16 Waitress threads. SQLite aggregates event counts by second and node in the same transaction as the event write. The load generator updates live counters using only newly completed probes and recomputes the final statistics from the full trace.

A comparison using four overview calls per time window against copies of the same database gave identical dashboard payloads for 15 minutes, one hour and six hours. With 207,035 events in the 15-minute window the median query time fell from 118.46 ms to 0.59 ms. These measurements include database and reporting code only. They do not prove an overview query caused the earlier skipped probes.

#### Local measurements on 19 December 2026

The measured series ran from 10:30:08 to 10:38:42 UTC including cooldown. Every hold scheduled and completed 24,000 probes at 200.00 requests/s. No slots were skipped, retried or left untested. No HTTP request failed.

| Hold | Client workers | Peak in flight | P95 | Slowest response | Longest start delay |
| --- | ---: | ---: | ---: | ---: | ---: |
| Control | 32 | 10 | 5.6 ms | 49.33 ms | 10.12 ms |
| Verification 1 | 64 | 6 | 4.4 ms | 28.85 ms | 5.62 ms |
| Verification 2 | 64 | 26 | 9.3 ms | 127.35 ms | 31.61 ms |
| Verification 3 | 64 | 32 | 5.7 ms | 161.00 ms | 6.44 ms |

The trace contained 96,000 unique stage and slot pairs. The count of successful probe rows went from 455,821 to 551,821. Database integrity and the comparison of full-table totals with the per-second aggregates both passed. The demo returned to Normal scheduling priority. Across 439 aggregate CPU samples during the test, utilization averaged 44.6% and reached 95% or higher in 13 samples.

The 32-worker control also passed. The 64-worker configuration provided headroom, though peak concurrency never exceeded 32 in this series. These runs establish a repeatable local result at the selected target. They do not show that the higher worker limit was essential or determine a new maximum throughput.

### Zero-skip capacity above 200 requests per second

Open [the local baseline comparison](http://127.0.0.1:8081/static/capacity.html?baseline=200&watch=1) before starting a search. Substitute the active SQLite demo port in both the address and command. Select one of the commands below.

```powershell
# Windows using the same temporary priority as the successful 200/s repeat tests
.\scripts\verify-capacity.ps1 -Port 8081 -FindLimit -Rate 200

# Regular process priority in the active virtual environment
python tests/capacity.py --port 8081 --find-limit 200
```

The 200/s profile uses 64 independent HTTP connections throughout the search. It starts at 220 requests/s. The 15-second steps grow until a miss or the 1,200 requests/s ceiling. Intermediate rates then narrow the short-test boundary. Two consecutive 120-second holds at the same target must each complete every slot with zero failures and skips, at least 99% throughput including drain, and p95 at or below 250 ms. The client drops a slot if no worker is free to reserve it before the start time or a reserved worker is more than 50 ms late.

A missed slot ends reservation of new work during a long hold. The remaining reservations drain. The unreserved part is recorded in the `untested` column and excluded from measured skips. A failed long hold lowers the search ceiling. The runner drops back by approximately 15% until it confirms a pair, then tests the midpoint between confirmed and missed rates. It allows 30 minutes to start and finish pairs. The test is bounded to the loopback sample and uses the same per-probe SQLite reads and committed writes as the 200/s verification. The Windows launcher restores the prior demo priority when it exits.

The headline is the highest tested target that completed both holds. The dashboard's cards show the second hold at that rate. The stage log retains all attempts, including partial failures. This is an empirical boundary under changing host load. Other rates may pass at another time, and the measurement does not predict AWS capacity.

#### Local measurements on 19 December 2026 above 200 requests/s

During the 33-stage search from 10:41:02 to 10:56:24 UTC, **475 requests/s** was the highest target confirmed twice. This is 137.5% above the previous 200/s test target. The demo and client used AboveNormal priority during the test. The demo returned to Normal when the test ended.

| Selected stage | Target requests/s | Elapsed | Successful | Skipped | Delivered requests/s | p95 | Peak in flight |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Highest clean 15-second step | 912 | 15.000 s | 13,680 | 0 | 911.98 | 12.8 ms | 43 |
| Longer attempt | 912 | 7.076 s | 6,378 | 2 | 901.38 | 15.0 ms | 64 |
| Confirmed hold 1 | 475 | 120.006 s | 57,000 | 0 | 474.98 | 12.8 ms | 52 |
| Confirmed hold 2 | 475 | 120.000 s | 57,000 | 0 | 475.00 | 12.9 ms | 50 |
| Higher hold 1 | 496 | 120.000 s | 59,520 | 0 | 496.00 | 8.4 ms | 45 |
| Higher hold 2 | 496 | 66.192 s | 32,737 | 2 | 494.57 | 9.0 ms | 64 |
| Closest missed target | 476 | 1.188 s | 504 | 1 | 424.09 | 148.5 ms | 64 |

The 496/s repeat and the following 485, 480, 477 and 476/s attempts all missed slots during a short slowdown. The trace shows all 64 workers occupied when a slot was missed. It cannot isolate the cause of the longer responses. Because these misses clustered together, the evidence supports 475/s as a repeatable result during this search, with uncertainty about the precise cutoff.

The audit checked 488,833 slots across the search. All 482,301 requests sent succeeded, and 6,532 slots were skipped because no worker was available. No reserved worker missed the 50 ms deadline. The successful probe count in SQLite increased from 551,821 to 1,034,122, exactly matching the trace. The database integrity check passed and the rollup total matched the raw event count.

### Repeated 500 RPS verification

#### Why three slots were missed

The previous capacity search stopped reserving new work at the first miss in each long hold. For each missed slot, the CSV gives the time due, how far ahead the worker reserved it, and the measured request start and finish times. In the following table a request was in flight when its actual start was at or before the missed deadline and its completion was later.

| Target | Stage and slot (zero-based slot) | Due in stage | Workers in flight | Responses over 100 ms | Next completion after due |
| --- | --- | ---: | ---: | ---: | ---: |
| 496/s | 29 Hold 2/2 · 32733 | 65.993952 s | 64/64 | 54 | 2.100 ms |
| 496/s | 29 Hold 2/2 · 32734 | 65.995968 s | 64/64 | 54 | 0.084 ms |
| 476/s | 33 Hold 1/2 · 502 | 1.054622 s | 64/64 | 59 | 1.496 ms |

All three slots were skipped before transmission. Every earlier worker was still busy. The largest start delay among those earlier requests was 1.51 ms or less. The two 496/s deadlines were only 2.016 ms apart, so the same stall covered both. The median duration of the 64 in-flight requests was 181.83 ms at 496/s and 143.27 ms at 476/s. A 64-worker pool covers only 128 ms of arrivals at 500/s if no responses finish during that interval.

The SQLite events also show a slowdown in the server handler. Mean handler time was 0.115 ms at 10:55:42 UTC and rose to 24.09 ms at 10:55:46. That timer includes the probe read and ends before the event write. The prior logs cannot separate database lock wait, disk delay, queueing and operating system scheduling. The trace proves worker exhaustion. It does not identify a unique source of the response spike.

#### Changes and comparison

- The 500/s verification has 160 workers and 32 warm connections. A 250 ms response window spans 125 arrivals at this rate. The extra workers allow slow responses to finish while new probes start on schedule. The control keeps the previous 64-worker limit on the updated server.
- The local Waitress connection cap increased from 100 to 192. The server still has 16 request threads. Waitress emits queue depth warnings under the dispatcher lock, so the demo now samples repeated warnings and counts the suppressed messages.
- A second read-only SQLite connection handles probes when the primary reader is occupied. In an isolated test with the primary lock held for 100 ms, none of 16 reads finished before release on the old path. All 16 finished before release on the final implementation. Two runs had maximum times of 12.0 and 10.1 ms. A four-reader version reduced throughput in a separate unpaced storage benchmark and was discarded. The two-reader design also traded some peak throughput in that synthetic workload for the ability to bypass a stalled reader. Each probe still reads SQLite and waits for its own event transaction to commit.

#### Run the same experiment

Restart the local sample after changing server code. Open [the 475/s comparison dashboard](http://127.0.0.1:8081/static/capacity.html?baseline=475&watch=1) before launching the test. Match the URL and command to the sample port. Choose one of these commands from the repository root.

```powershell
# Windows with temporary AboveNormal priority for the sample and driver
.\scripts\verify-capacity.ps1 -Port 8081 -Rate 500 -Runs 3

# Normal priority from an activated virtual environment
python tests/capacity.py --port 8081 --repeat-500 3
```

The profile runs a 120-second control, then three independent 120-second holds. Each schedules 60,000 probes at 2 ms intervals. All three verification holds must pass individually. A missed reservation, a start over 50 ms late or a failed request disqualifies that hold. The throughput floor is 495 successful requests/s including drain, with p95 at or below 250 ms. The control result is reported separately. There are no retries or early stops on a single skip. The live cards summarize the current hold and the chart shows delivery per sampling interval. The last dashboard sample updates at stage boundaries and during cooldown.

#### Comparing client and server configurations at 500 requests/s

The first 500/s test gave each worker its own connection. Waitress inspects every open connection in its Windows polling loop. With all 160 connections kept open, the three verification holds skipped 653, 57 and 241 slots. Of the 951 skips, 896 were busy and 55 were late. There were zero HTTP errors. Response time reached 715 ms and queue depth reached 144. The 64-worker control passed.

The revised client preconnects 32 sockets. Workers take a socket exclusively without waiting for another worker to finish. When the pool is empty a worker can connect on demand. Each worker uses at most one connection. Start lag includes connection setup and the worker checks its deadline again after connecting. Failed connects count as failures. At the time of this test, the client kept at most 32 unused sockets and closed surplus connections as work drained. The later Granian series retains burst sockets.

The driver now updates the live p95 display using counts at 0.1 ms precision. This avoids sorting up to 60,000 measurements every two seconds in the same Python process as the workers. Pass or fail still uses raw latencies. A result just over 250 ms fails even when it rounds to 250.0 on screen.

With the revised client and 16 Waitress threads, the control and two verification holds passed. In the third hold all 160 workers became busy and the runner skipped 5,173 slots. This time no reserved worker started late. Client p95 reached 432.5 ms. During the slowdown, aggregate host CPU averaged 95% or more over several ten-sample windows. Waitress repeatedly reported over 130 requests waiting. A subsequent experiment reduced Waitress to four threads to test whether fewer threads competing for CPU and the SQLite writer would help. The client still has up to 160 workers. The original database and durability settings were preserved.

The measurements below come from separate runs on a shared Windows host. The host load changed between runs. The complete pooled series ran without additional local build or test commands during the holds. Each Windows run used temporary AboveNormal priority for the driver and demo. The launcher restored the previous server priority at the end.

#### Results on 19 December 2026

The complete pooled series ran from 11:15:06 to 11:23:43 UTC, including cooldown. **Two of three verification holds passed.** The control is separate. All 234,827 requests sent across these four stages succeeded. SQLite's count of successful probes rose from 1,273,171 to 1,507,998, exactly matching the trace. The integrity check passed and the event totals matched the dashboard rollup.

| Stage | Delivered requests/s | Successful | Skipped | p95 | Peak in flight | Extra sockets opened |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Control, 64 connections | 500.00 | 60,000 | 0 | 12.7 ms | 50 | 0 |
| Pooled 1 | 499.99 | 60,000 | 0 | 9.4 ms | 27 | 0 |
| Pooled 2 | 499.97 | 60,000 | 0 | 12.0 ms | 36 | 4 |
| Pooled 3 | 456.19 | 54,827 | 5,173 | 432.5 ms | 160 | 1,213 |

The two small differences from 500.00 in the passing rows reflect the final drain of 1 and 8 ms. The third hold peaked at 160 in flight. The extra socket count is cumulative. The large number of new connections opened throughout the third hold also indicates connection churn under sustained pressure. No requests were retried. The overview's 100% HTTP success figure covers only requests received. Check the capacity page for missed starts.

In the four-thread comparison, the 64-worker control delivered 348.29/s and skipped 18,133 slots. The first pooled hold already had 15,508 busy skips at the 66-second sample. The comparison was stopped early under sustained host pressure, with two holds unstarted. The available physical memory sample reached a low of 245 MB. This partial run is excluded from the complete series. The 16-thread server was restored. These local results do not qualify 500 requests/s as a consistent zero-skip target or establish a new maximum.

### Three 500 RPS runs with Granian

#### Diagnosis of the 5,173 skips

Every skip in the earlier third hold was a missed reservation. None was an HTTP error or an already reserved worker waking after its 50 ms deadline. The first missed slot was 10419 at 20.838 seconds and the last was 57202 at 114.404 seconds. For each missed time, subtract the number of responses already completed from the number of requests already started. The trace shows all 160 requests still in flight for 5,021 misses. The other 152 had 154–159 measured requests in flight. A worker can also be connecting, releasing its socket or waiting to reserve its next slot.

At 500/s, 160 workers cover 320 ms of arrivals without a completion. During seconds 90–100, median response time reached 389.19 ms, host CPU averaged approximately 97.4%, and 1,120 of 5,000 starts were skipped. Across seconds 80–100, 2,181 were skipped. The host and each request shared the same machine. The CPU data is aligned approximately from wall-clock samples. It cannot attribute all CPU use to CloudScale. The server queue repeatedly exceeded 130 requests and the client opened 1,213 extra sockets during the failed hold.

#### Implementation and reproduction

The native demo runs the same Flask routes in one Granian WSGI worker with 16 request threads. It moves HTTP processing out of the Python socket polling loop. A four-millisecond window lets nearby probes share the SQLite write transaction. Every probe still reads SQLite and waits for its write to commit. The client retains extra connections until the hold drains, up to the existing 160-worker limit. No response or missed slot is retried.

After installing `requirements-local.txt`, start the native sample from the repository root in one PowerShell window. Leave `CS_SQLITE` unset for a temporary seeded database. Set it to the path of an existing local demo database to reuse its history. The measurements reused the same file on disk.

```powershell
$env:PORT = '8081'
.\.venv\Scripts\python.exe scripts/native_demo.py
```

Open [the live capacity view](http://127.0.0.1:8081/static/capacity.html?baseline=475&watch=1) and run the following command in a second PowerShell window.

```powershell
.\scripts\verify-capacity.ps1 -Port 8081 -Rate 500 -Runs 3 -NoControl
```

The Windows launcher verifies the loopback sample and selects the Granian worker. It temporarily gives the worker and driver AboveNormal scheduling priority. The worker returned to Normal afterward. For normal priority in an activated virtual environment use `python tests/capacity.py --port 8081 --repeat-500 3 --no-control`. The switch removes only the separate control. All three two-minute holds must independently complete every slot with zero errors and skips, p95 ≤ 250 ms and at least 495 successful requests/s including drain. The 50 ms start deadline is unchanged.

#### Observed results on 19 December 2026

Two 15-second checks at 500/s sent 7,500 probes each. Waitress used 13.53 seconds of server process CPU and the native worker used 9.64 seconds, a 28.8% reduction in this comparison. Client CPU was 4.95 and 5.48 seconds respectively. Median response time went from 2.42 to 5.81 ms and p95 from 19.75 to 8.99 ms. The checks changed both HTTP serving and commit batching, and host conditions varied.

The three measured holds ran from 11:47:59 through 11:54:01 UTC. Cooldown ended at 11:54:33 UTC. Each fresh pool opened 32 sockets and needed no extra connections.

| Run | Successful | Errors / skips | Delivered per second | p95 | Peak in flight | Max start delay | Peak sampled host CPU |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 60,000 | 0 / 0 | 499.99 | 7.3 ms | 30 | 4.28 ms | 79.2% |
| 2 | 60,000 | 0 / 0 | 499.99 | 7.6 ms | 24 | 5.94 ms | 48.3% |
| 3 | 60,000 | 0 / 0 | 500.00 | 7.1 ms | 21 | 14.44 ms | 49.7% |

The first two measurements include 2 and 3 ms of final drain. All 180,000 slots had distinct run and slot pairs and produced successful responses. SQLite's successful probe count increased from 1,582,760 to 1,762,760. The database integrity check passed and raw event totals matched the rollup. All 10,000 starts in seconds 80–100 of the third run succeeded. Median latency in this interval was 3.90 ms.

The dashboard samples Windows host CPU roughly every two seconds and writes `.build/capacity-cpu.csv`. The overview captures cumulative server process CPU, commits and rows in `.build/capacity-dashboard.csv`. The latter includes dashboard events. The CPU peaks in this series were below the pressure in the failed test. The three passes qualify this specific local series. Performance under sustained near-100% host CPU and AWS production capacity remain unverified.

### Zero-skip capacity above 500 requests per second

The [aggregate results for all 34 stages](results/local-capacity.csv) show planned, examined and successful probe counts. Times in the latency and start-delay columns are milliseconds. The CPU columns measure the whole host. The file contains only stage labels, measurements and pass flags.

1. Follow the Granian setup above. Leave the sample running on 127.0.0.1 with port 8081. Keep the server, probe driver and browser on the same machine.
2. Open [the live comparison](http://127.0.0.1:8081/static/capacity.html?baseline=500&watch=1). The dashed reference shows the previous 500 RPS result. The solid line shows completed requests per second over each sampling interval. The cards show cumulative stage metrics and switch to the highest confirmed second hold after the search.
3. From a second PowerShell window run `.\scripts\verify-capacity.ps1 -Port 8081 -Rate 500 -FindLimit`. For normal priority in an activated venv use `python tests/capacity.py --port 8081 --find-limit 500`. Change the port in both the command and URL if needed.
4. The first search reserves up to 30 minutes for the ramp and holds. When there is too little time to start a pair and the gap is 2–4 RPS, reload the live comparison and run `.\scripts\verify-capacity.ps1 -Port 8081 -Rate 500 -FinishBracket` within 30 minutes. The normal-priority equivalent is `python tests/capacity.py --port 8081 --finish-bracket`. Keep the same demo and settings. This appends at most two more pairs, including the idle interval in the chart.
5. Save `.build/capacity-*.csv` and `app/static/capacity-data.json` before a fresh search overwrites them. The CSV files contain stage summaries, individual slot times, dashboard samples and Windows host CPU readings.

The 160 workers share 32 warm connections. The 15-second steps begin at 550/s and can reach 2,400/s. The first miss triggers a binary search for the highest clean short step. Full holds start there and back off on a miss. After a pair passes, the driver tests between the highest passing pair and the nearest miss. Each 120-second hold starts a new pool. Every scheduled probe must succeed with zero skips, at least 99% delivered throughput including drain and p95 at most 250 ms. A busy skip means the worker pool missed the reservation. A late skip means a reserved request missed its 50 ms start deadline. The driver stops reserving new slots on the first missed or failed probe during a hold and drains existing reservations. Unreserved slots are listed separately as untested. There are no retries.

#### Local measurements on 19 December 2026

**836 RPS passed twice** with 200,640 successful probes, zero skips and zero HTTP errors. This was 67.2% above the previous 500 RPS target. The first 30 stages established 833/s and missed at 837/s. After cooldown and a trace audit, the follow-up tested 835/s and 836/s to resolve the remaining gap. At 837/s the closest failed hold recorded 0 busy and 23 late skips. The fastest passing 15-second step, 1,275/s, missed a reservation 12.8 seconds into a new hold.

| Stage | Target/s | Elapsed s | Successful | Delivered/s | p95 ms | Busy / late | Untested | Result |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| 13 Refine | 1,275 | 15.00 | 19,125 | 1274.89 | 16.3 | 0 / 0 | 0 | Pass |
| 17 Refine | 1,276 | 15.01 | 19,118 | 1274.12 | 109.0 | 22 / 0 | 0 | Miss |
| 18 Hold 1/2 | 1,275 | 12.79 | 16,154 | 1262.75 | 50.3 | 1 / 0 | 136,845 | Miss |
| 26 Hold 1/2 | 833 | 120.00 | 99,960 | 832.98 | 6.5 | 0 / 0 | 0 | Pass |
| 27 Hold 2/2 | 833 | 120.00 | 99,960 | 832.98 | 6.6 | 0 / 0 | 0 | Pass |
| 28 Hold 1/2 | 842 | 120.00 | 101,040 | 841.98 | 7.4 | 0 / 0 | 0 | Pass |
| 29 Hold 2/2 | 842 | 118.29 | 99,597 | 841.96 | 8.1 | 0 / 2 | 1,441 | Miss |
| 30 Hold 1/2 | 837 | 100.77 | 84,322 | 836.74 | 6.6 | 0 / 23 | 16,095 | Miss |
| 31 Hold 1/2 | 835 | 120.00 | 100,200 | 834.97 | 6.7 | 0 / 0 | 0 | Pass |
| 32 Hold 2/2 | 835 | 120.00 | 100,200 | 834.99 | 6.7 | 0 / 0 | 0 | Pass |
| 33 Hold 1/2 | 836 | 120.00 | 100,320 | 835.97 | 6.5 | 0 / 0 | 0 | Pass |
| 34 Hold 2/2 | 836 | 120.00 | 100,320 | 835.99 | 6.5 | 0 / 0 | 0 | Pass |

Across all 34 stages, including intentional overload, the trace recorded 1,812,065 successes, 0 failed responses and 935 skipped starts. The increase in successful SQLite probe events matched the trace. HTTP success counts only transmitted probes. The 837/s hold had 23 late starts even though p95 was 6.6 ms. The driver, Granian worker and SQLite shared the Windows host, and the launcher temporarily raised the worker and driver to AboveNormal priority. Timing varies with background load. This result applies to the local `/api/probe` workload over two-minute holds. Longer runs, other endpoints, AWS and PostgreSQL require separate measurements.

## Repeat the local checks

Follow [setup](DEPLOY.md#1-prepare-a-local-release) once. From the repository root run the commands below.

```powershell
$python = (Resolve-Path .venv/Scripts/python.exe).Path
& $python scripts/validate.py
& $python -m pip check
$env:PYTHON = $python
npm.cmd install --prefix .build/tools --ignore-scripts playwright-core@1.66.1
node tests/browser.cjs
```

Chrome must be installed for the optional browser test. It starts a temporary sample service on loopback port 18080 and writes full-page images to `.build`. No AWS identity is used. The Linux [CI workflow](../.github/workflows/validate.yml) also runs a disposable PostgreSQL 17 container and a packaged Gunicorn smoke check.

To repeat the PostgreSQL check separately, use a brand-new local PostgreSQL 17 cluster with password authentication, an empty catalog and a generated password for `postgres`. Provide its password through `PGPASSWORD` in the test process environment and its port through `PGPORT`. Run `python tests/postgres.py` from the project venv. The test creates the database and roles. Dispose of the cluster afterward. It connects only to 127.0.0.1. Never use a tunnel to a shared database for this test.

## Cloud acceptance tests

Perform each drill independently with authorization. Extra traffic, replacement instances and scale-out cost money. Use the same approved account, AWS CLI profile, network and backend as deployment. Keep the URL and target group unchanged during the test. The helper reads the Terraform deployment output, checks STS identity and refuses to follow redirects.

1. **Smoke.** Run `& $python tests/exercise.py smoke --env dev`. It checks liveness, readiness, PostgreSQL integration and telemetry counts. An HTTPS domain needs working DNS. Only this mode supports prod.
2. **Bounded load.** With approval run `& $python tests/exercise.py load --env dev --seconds 30 --rps 3 --approve load-dev`. Limits are 1–600 seconds, 1–10 requests/s and eight workers. Any skipped or failed probe fails the test. For a local server omit `--env` and `--approve`.
3. **Scaling.** Start from a stable group below its maximum. With approval run `& $python tests/exercise.py scale --env dev --approve scale-dev`. It sends 6 probes/s for 420 seconds, above the dev target of 120 per target per minute at one or two nodes. It checks for both an increase in desired capacity and an additional healthy target. Watch target-tracking alarms, GroupDesiredCapacity and GroupInServiceInstances. Observe return to the minimum after traffic ends. The script verifies scale-out only.
4. **Recovery.** Set `min_instances = 2` in the dev variables, review and apply that change, then wait until exactly two targets are healthy and no refresh is running. With explicit approval run `& $python tests/exercise.py recover --env dev --approve recover-dev`. It terminates one healthy ASG member without decreasing desired capacity. Success requires a new healthy ID, removal of the victim, restored capacity and passing sampled probes. It does not simulate total AZ loss or prove uninterrupted service between samples.
5. **Monitoring.** Keep CloudWatch open during steps 3 and 4. Check six panels, appropriate alarm state changes and actual email delivery. With separate permission use an SNS console test message for the confirmed topic. Record delivery time. Budget notices require real billing thresholds and are separate from SNS.
6. **Finish.** Capture [redacted evidence](../evidence/README.md), reset the development minimum if retaining the stack or [destroy it](OPERATIONS.md#cleanup). If a drill times out, inspect scaling history and billing immediately. Exiting a script does not undo changes.

The drills need read access to STS identity, Auto Scaling groups and refreshes, and ELB target health. Grant `autoscaling:TerminateInstanceInAutoScalingGroup` only for the named development group and only to the approved drill operator. The web instance profile does not receive these permissions.
