# Tests and their limits

Use an isolated, non-administrator Windows test environment with a clean environment and disposable scratch space. These tests **do** create temporary files and child processes. The Python suite uses ephemeral loopback listeners. Do not point the tests at an existing share, worker or application.

## 🧪 Run locally

```powershell
python -B -m unittest discover -s tests -v
node --check tools/gateway/pin_gateway.mjs
powershell.exe -NoProfile -File .\tests\job_runner_selftest.ps1
```

The task-bus fixture runs a local echo example. The gateway uses a synthetic HTTP upstream and requires Node.js; a missing runtime can produce a skip, not a pass. Link creation can require additional Windows permissions. Report skips separately; do not elevate the runner to get a green test.

| Suite | Scope | Not established |
| --- | --- | --- |
| [Fetch](test_fetch_security.py) | 6 cases: request IDs, routing, action, a filtered copy and rejection marker | An exhaustive classification of secrets, concurrent writes or transfer ordering |
| [File policy](test_file_agent_policy.py) | 5 cases: roots, sensitive names, extensions and optional symbolic link | Full HTTP behavior, race-free file opens or every Windows link type |
| [Task bus](test_taskbus.py) | 5 cases: lifecycle and query routes, ownership, exact and shared targets, worker path rule and local echo | Concurrent lease expiry, cancellation of already running effects or complete attempt history |
| [Gateway](test_gateway_auth.py) | 8 cases: login, resource paths including a plugin query, bind guard and HTTP routing | Real browser startup, WebSocket traffic, application history, recovery or upstream compatibility |
| [File runner](job_runner_selftest.ps1) | 8 checks covering output, idle liveness, a longer job, rejection, deadline and a restart with an existing receipt; waits for heartbeat readiness and polls heartbeat reads | An in-flight heartbeat sequence: the existing long-job assertion checks recent mtime after the run. It does not sample the actual work interval. |

## 📌 Interpretation

During local preview verification one run read the heartbeat while its pathname was unavailable. A clean repeat passed. A separate queue check confirmed multiple in-flight heartbeat timestamps and an unchanged receipt after a duplicate ID was refused, while also seeing one transient unreadable heartbeat sample. Record both observations; a repeat is not a fix.

The queue self-test now waits for a runner heartbeat before submitting and polls heartbeat reads with a bounded retry window, rather than relying on a fixed startup sleep or a single read. That makes the test tolerate brief replacement windows; it does not prove the producer path is always present. Hosted GitHub Actions runs on the current commit pass the workspace hygiene, Windows Python, Node syntax and Windows PowerShell jobs (including this self-test). The PowerShell job installs Python 3.11 explicitly. The tests use local directories and do not exercise actual file replication, live hosts or real browser authentication.
