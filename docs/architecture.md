# Architecture

A **submitter** writes requests. A **runner** executes local Python work. An **observer** reads the resulting evidence. These are roles, not hostnames; one computer can play all three in a test.

## 📫 File path: deliver, execute, return

A job does not need a continuously online broker. It does need a way for the request, scripts and inputs to reach the executor, and for results to return. With two Syncthing peers, delivery requires overlap in connectivity. An additional replica can carry a copy between different online windows.[^1]

| Step | Producer | Reader | Signal |
| --- | --- | --- | --- |
| Submit | Human or agent | Local sync client | `jobs/in/<id>.json` |
| Transfer | Sync clients | Runner | Request and required files present on the execution host |
| Execute | One local runner | Observer | `jobs/heartbeat.json` can show `current_job` and `job_started_at` while the runner waits |
| Finish | Runner | Observer | `jobs/out/<id>.json` contains the reported exit and timeout status |
| Collect | Workload / sync clients | Submitter | Expected output files present and validated separately |

The file runner serializes execution on one host using a named mutex derived from the queue path. Use a consistent canonical spelling of that path. There is no shared, cross-host claim. A local publish by rename does not make a group of files appear together at another replica. If a script or input arrives late, the request may already have failed. Distribute code and required inputs before submitting work.

## 🗂️ Directory contract

```text
<shared-root>/
  jobs/    in/   out/   scripts/   work/   logs/   heartbeat.json
  ops/     in/   out/   done/      bad/    log/
  fetch/   requests-v2/<node>/     results-v2/<node>/
  heartbeat/<host>.json
<local-state>/
  job-runner/   node-guard/   peer-watch/
```

`dropbox` is the configuration key for the shared root, not a requirement to use a particular cloud product. `-JobsRoot` can point directly at a mailbox. `job_submit.ps1` defaults `cwd` to shared `work`, while a missing value at the receiver falls back to `jobDefaultCwd` or `work/<id>`. Set the working directory explicitly for reproducible examples. A log path is relative to the queue; the [ignore template](../config/stignore.example) excludes logs, so check them on the execution machine.

Keep the Git checkout, machine configuration, signing material, interpreter and databases out of replicated directories. A deployment wrapper can contain absolute local paths; never include it in a public archive. Use the [queue rules](queue-rules.md) and [protocols](protocols.md) to review a producer before connecting it.

## 🔁 Online path: claim, renew, report

The optional Python broker keeps tasks in a local SQLite database. The worker selects a target, claims a task, launches a handler, renews its lease and reports the result. A matching target is preferred to `any`. Deduplication applies to active keys. Retries can return a task to `queued`.

| Record | Meaning | Limitation |
| --- | --- | --- |
| `queued` | Available for a matching worker | A broker can be up with no eligible worker. |
| `claimed` | The broker assigned a lease | A process may already have lost contact. |
| `done` / `failed` | Terminal result in the broker | Artifacts may still be local to a worker. |
| `cancelled` | Broker has stopped accepting a normal completion for that row | Does not prove a running process stopped. |

Claim uses a transaction. Heartbeat checks expiry. Completion checks the claimed state and worker name; it does not use a unique per-claim fence. The worker logs a rejected heartbeat. Choose repeatable work and design for duplicate effects. Do not switch between file and online dispatch for a single attempt.

## 🩺 Independent observations

The **node heartbeat** is not the **runner heartbeat**. The former comes from an optional host guard and may contain local machine and network facts; the latter is updated by the queue loop. The peer observer combines node heartbeat age with connectivity probes. Its labels are heuristics, not direct observations of a job or UI. Mtime can reflect producer clock skew or delayed replication.

The optional web gateway fronts an existing application. The browser, its required static modules, a streaming connection and a successful application read are different acceptance checks. A failing display is not a reason to replay work. There is no standalone management dashboard in this snapshot.

[^1]: Syncthing, [FAQ: what is synchronized and when](https://docs.syncthing.net/users/faq.html#what-is-syncthing).
