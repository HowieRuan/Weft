# Rules for a replicated mailbox

A synchronized directory is not a transactional queue. The following rules are an **operator contract**, not a list of guarantees enforced by the scripts.

## 📬 Twelve rules

| Rule | Action | Reason |
| --- | --- | --- |
| R1 | Leave the other side's files where they are. | Changes and deletions replicate. |
| R2 | Treat a local receipt as a marker, then inspect its contents. | A receipt can record a failure or rejection. It does not prove a complete delivery. |
| R3 | Use one unique ID per attempt and match the filename stem. | Some receivers fall back to the filename. Never rely on automatic correction. |
| R4 | Stage locally, then publish. Distribute dependencies first. | A local rename does not guarantee delivery order across replicas. A stability delay is a heuristic. |
| R5 | One writer per path; one execution host per mailbox. | A local mutex is not distributed coordination. |
| R6 | Check for side effects before retrying. | A missing receipt does not tell you whether work started. Never submit the same attempt on the other transport. |
| R7 | Use a positive finite deadline. | The runner supports zero, meaning unlimited. Windows timeout handling targets the direct child only. |
| R8 | Keep reviewed scripts under `scripts/`, with a private output directory per attempt. | Path checks are not a sandbox. Use a non-admin account. |
| R9 | Keep live databases, lock files, PID state and machine config local. | Replicated, open mutable state is not a snapshot. |
| R10 | Keep credentials outside the share. | A secret in a shared folder is available to its recipients and their backups. |
| R11 | Distinguish signed operations from ordinary jobs. | HMAC is required for mutating ops, not implemented for ordinary job requests. |
| R12 | Archive by copying. Keep the original result marker. | Moving a marker can make an old request runnable again. |

## 🔍 What to check before retrying

1. Match the selected mailbox and ID. Is the original request still present? Is its receipt readable, and does it contain the expected ID?
2. Read the latest runner observation and note when it was sampled. No new heartbeat may simply mean synchronization is delayed.
3. Check the expected artifact and the workload's own completion criteria. If they contradict the receipt, preserve both and ask for review.
4. If a new attempt is authorized, give it a separate ID and directory. Link it to the previous attempt in your own records; the file protocol does not supply that link automatically.

## 🧩 Channel differences

Jobs and ops use separate `in/` and `out/` paths. Fetch requests are routed by a node directory and may specify a target. The HTTP task bus is a separate system with server-side records. The [protocol guide](protocols.md) gives their wire formats. Be especially careful with retained ops inputs: the current scan truncates its input list before skipping completed entries, so late requests can be starved. Do not use deletion as a workaround.

Syncthing propagates changes and deletions; keep separate backups. See the [Syncthing FAQ](https://docs.syncthing.net/users/faq.html#is-syncthing-my-ideal-backup-application).
