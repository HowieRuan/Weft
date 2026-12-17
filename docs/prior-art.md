# Prior art and scope

The basic mechanisms are familiar. This project combines them as a small operator-run toolbox. The comparison is about behavior, not a claim of equivalent guarantees, endorsement or protocol compatibility.

## 📚 Where the patterns come from

| Reference | Useful idea | Boundary in this repository |
| --- | --- | --- |
| [Syncthing goals](https://raw.githubusercontent.com/syncthing/syncthing/main/README.md) and [FAQ](https://docs.syncthing.net/users/faq.html#what-is-syncthing) | Keep user files under the operator's control. | Synced state is not a transaction log, a backup or an always-online queue. |
| [Temporal Web UI](https://docs.temporal.io/web-ui) | Make the run, worker, pending work and history distinguishable. | A mutable receipt or current SQLite row cannot reconstruct an event history. No Temporal integration is provided. |
| [GitHub Actions run logs](https://docs.github.com/en/actions/how-tos/monitor-workflows/use-workflow-run-logs) | Separate the outcome of a run from its logs and artifacts. | Paths are references; a local path is not proof of replication. |
| [Healthchecks](https://healthchecks.io/docs/configuring_checks/) | Distinguish the expected period from allowed lateness. | The included probes are heuristics; there is no guaranteed detection time. |
| [Prefect](https://github.com/PrefectHQ/prefect) | A small runnable example can explain an orchestration model. | Here the basic unit is an existing process, not a Python flow graph. |
| [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) | Keep a web backend local and publish an intended private entry. | Access policy and the choice of which backend to publish are operator responsibilities. |

## 🔎 What is original here?

The contribution is the working convention: a request and receipt that can be inspected without a broker, an explicit choice between that mailbox and a leased task, and an agent-readable runbook that distinguishes waiting from execution. The repository does not claim a new network protocol, automatic compute discovery, an immutable audit ledger or exactly-once scheduling.

The sources above are references. Their names, interfaces and licenses remain those of their respective projects. This list is not a dependency inventory or a legal provenance review.
