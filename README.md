# Weft

[![CI](https://github.com/HowieRuan/Weft/actions/workflows/ci.yml/badge.svg)](https://github.com/HowieRuan/Weft/actions/workflows/ci.yml)

Send a Python job to a machine you own. Read the result when you reconnect.

**Why “Weft”?** In weaving, the *weft* is the thread that crosses the warp. Here it is the work that crosses between your own machines.

**Windows-first reference implementation · 0.2 preview · MIT**  
[简体中文](README.zh-CN.md) · [First job](examples/gpu-job/README.md) · [Agent skill](skills/weft/SKILL.md) · [Wire formats](docs/protocols.md) · [Test limits](docs/code-review.md)

A file runner watches a private, synchronized folder. It executes one job at a time and writes a small JSON receipt beside the request. For shorter work that needs a claim and retries, there is a separate HTTP/SQLite task bus. **Start with one, not both.**

**Tailscale is a recommended private transport, not a dependency.** The mailbox syncs over LAN or the internet; the broker and gateway can sit behind your own HTTPS route. Public access needs your own TLS, login and access policy — this preview does not bundle a public identity system. See [Transport](docs/transport.md).

> [!WARNING]
> A writer to the job mailbox can run code as the runner account. Use an isolated, non-administrator account and a dedicated mailbox shared only with trusted devices. The optional task bus has one shared role. This is not a tenant boundary or a sandbox.

## 📬 One job, three things to inspect

| On disk | What you can conclude | What you cannot conclude |
| --- | --- | --- |
| `jobs/in/sample-001.json` | This copy contains the request. | The other machine has received or started it. |
| `jobs/heartbeat.json` with `current_job` | The runner reported this job at the recorded time. | The workload is making progress right now. |
| `jobs/out/sample-001.json` | The runner recorded an outcome. Check `ok`, `exit` and `timed_out`. | Every artifact arrived, or the job ran exactly once. |

An already delivered job can continue after its submitter disconnects. A new request still needs a route between replicas that are online together, directly or through another device holding a copy. Syncthing is synchronization, not a backup service.[^1]

## 🧪 Try the file runner locally

Start in an isolated Windows test environment with Windows PowerShell 5.1 and `python.exe` on PATH. From the repository root, **without administrator privileges**:

```powershell
powershell.exe -NoProfile -File .\tests\job_runner_selftest.ps1
```

The test creates a temporary queue, runs synthetic Python work and cleans up that fixture. It does not require a GPU, a broker, a gateway, a system installer or an existing mailbox. A successful run ends with `all job-runner self-tests passed`. A missing heartbeat is a failed check, not proof the batch failed. See [test notes](tests/README.md) before interpreting a result.

Next, follow the [local two-terminal walkthrough](examples/gpu-job/README.md). It submits a harmless example and shows the difference between the job receipt and its output file. For a second machine, use a dedicated Syncthing share, keep each machine's configuration local, and assign **one execution host per mailbox**.

## 🧭 Choose an execution path

| Need | File mailbox | HTTP task bus |
| --- | --- | --- |
| Who executes? | [PowerShell runner](tools/queue/job_runner.ps1) | [Python worker](tools/taskbus/worker.py) talking to [taskd-lite](tools/taskbus/taskd_lite.py) |
| State | Input and result files, local mutex | SQLite, claims, renewal, retries, active-key deduplication |
| Connectivity | Delivery and return require synchronization; local execution does not. | Claim, renewal and completion require a reachable broker. |
| Failure rule | Keep the receipt. Investigate before submitting a new ID. | Retries can repeat side effects. There is no per-attempt fencing. |
| Good first use | A serial batch that writes an artifact | A short, repeatable handler with an explicit retry policy |

`worker.py` does **not** watch the file mailbox. The gateway is for a person using an existing web UI. Neither the worker nor the gateway is required for the file job. The skill is a runbook, not an autonomous agent protocol or an MCP server.

## 🧰 Optional components

| Area | Files | Deployment notes |
| --- | --- | --- |
| Jobs | [Submit](tools/queue/job_submit.ps1) · [Runner](tools/queue/job_runner.ps1) · [Watchdog](tools/queue/job_watchdog.ps1) | The submitter defaults to shared `work`. Give each new job its own directory. The watchdog checks for a process, not progress. |
| Operations | [Queue](tools/node/ops_queue.ps1) · [Signer](tools/node/ops_sign.ps1) | Mutating operations require an HMAC. This does **not** sign batch scripts. Read [known limits](docs/code-review.md) before use. |
| Observation | [Node guard](tools/node/heartbeat_and_guard.ps1) · [Peer watch](tools/hub/peer_watch.ps1) · [Doctor](scripts/doctor.ps1) | These report different signals. The guard can change services and networking. Port checks are not browser acceptance tests. |
| File access | [Fetch](tools/fetch/fetch_node.py) · [Read-only agent](tools/node/readonly_file_agent.py) | A search result can disclose filenames; copies are visible to the share. Use a small, dedicated export root. |
| Web access | [PIN proxy](tools/gateway/pin_gateway.mjs) | Optional Node.js integration for compatible UIs. A login page and an open socket do not establish that history renders. No standalone fleet dashboard is included. |
| Automation | [Agent skill](skills/weft/SKILL.md) · [Task CLI](tools/taskbus/taskctl.py) | Review all enabled handlers. General command handlers are not restricted tools. |

## ⚠️ Before using another machine

- Treat scripts and requests as executable input. The receiver does not authenticate job contents. Never use a writable code share across trust domains.
- A receipt suppresses ordinary repeats already seen on that replica. A crash after a side effect but before the receipt can lead to a repeat. **No receipt means unknown**, not safe to retry.
- `timeout_s = 0` disables the runner deadline. A positive deadline targets the direct child on Windows; descendants can remain. Output is buffered and may be lost on timeout.
- The [installer](scripts/install_agent.ps1) is **not** a prerequisite. It registers privileged maintenance tasks, changes host policies and starts tasks. The [deployment helper](scripts/deploy_file_runner.ps1) can stop an existing runner and replace its entry point. Read the [operational cautions](docs/security.md) first.
- Separate code, configuration, private state and replicated content. Keep data, logs, backups and local settings out of Git. Restrict network access to the intended devices; do not assume the software enforces your perimeter.

## 📚 Read further

[Architecture](docs/architecture.md) · [Transport](docs/transport.md) · [Queue rules](docs/queue-rules.md) · [Troubleshooting](docs/pitfalls.md) · [Security model](docs/security.md) · [Report a concern](SECURITY.md) · [Design trade-offs](docs/design-assessment.md) · [Prior art](docs/prior-art.md) · [Proposals only](docs/roadmap.md) · [All docs](docs/README.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [MIT license](LICENSE)

[^1]: Syncthing, [FAQ: synchronization and backup behavior](https://docs.syncthing.net/users/faq.html#what-is-syncthing).
