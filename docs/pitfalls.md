# Troubleshooting by observation

Start with the last fact you can establish, not the action you want to take. Do not clear a mailbox, reinstall a service or submit a duplicate as a connectivity test.

## 📬 A job is missing, stuck or repeated

| Symptom | Check first | Avoid |
| --- | --- | --- |
| Submitted here, absent there | Is the correct folder shared? Were replicas connected long enough to transfer the request and all required inputs? | Treating local submit time as a remote acknowledgement |
| Waiting client timed out | Check the original ID, heartbeat and result. Waiting and execution use independent deadlines. | Concluding that work stopped |
| Heartbeat fresh, work not advancing | Check `current_job`, the workload's own progress and the effective timeout. A heartbeat is not a progress counter. | Starting a second runner |
| One missing heartbeat sample | Re-read with a short, bounded delay and check the timestamp and producer. Report persistent absence as unknown. | Treating a transient read failure as host death |
| Receipt exists, missing file | Confirm `ok`, the expected output directory, file sync state and content. Logs may be local only. | Assuming all files travel together |
| Work repeated | Check whether a receipt was moved, the original process ended without one, or a second host watches the same share. | Moving or deleting more receipts |
| Unexpected overwritten output | The submitter sends shared `work` unless told otherwise. Assign a unique working directory to each job. | Reusing the same bare output name across attempts |
| Bad input reappears | Preserve the malformed source and result. Parsing can happen again before a marker is checked. | Editing a prior attempt in place |
| Process timed out, resources still busy | Windows termination targets the immediate child; verify whether descendants remain. | Treating the timeout flag as proof of cleanup |

## 🖥️ A web page opens but is unusable

Treat the following as independent observations. A service process, a status code and a functioning application are different things.

| Visible symptom | Confirm with a synthetic application fixture |
| --- | --- |
| Login appears but the UI will not start | Verify the application document, each referenced script bundle and the expected JavaScript content, not merely a `200` status. Preserve the application's raw query format. |
| A shell appears and keeps reconnecting | Confirm that the actual browser establishes the expected stream on the intended instance. Different schemes can represent corresponding HTTP and WebSocket transports. |
| Stream opens but history appears empty | Read a known synthetic history item. A successful handshake alone is not a successful application read. A failed read is not an empty list. |
| An old tab behaves differently | Compare a clean browser context with a previously open tab. A gateway restart can invalidate tab credentials. Do not share raw browser traces. |
| Only one instance works | Check each instance against its own upstream build. Asset revisions need not match. |

Keep role-specific addresses in local configuration. A private service endpoint and its loopback backend may intentionally use different protocols or ports. Do not open new listeners to fix a wrong client address.

## 🛠️ Optional services

- **Ops results stop appearing:** the per-scan limit applies before old completed inputs are filtered. Inspect the retained backlog. This implementation is not a reliable unattended maintenance queue.
- **Online task stays queued:** a running broker does not imply that any worker can handle this target. Check target eligibility and handler availability. A file runner does not consume broker tasks.
- **Cancellation is recorded but work continues:** cancellation changes broker state; it does not guarantee termination on a worker. Reconcile side effects before another attempt.
- **Reboot or login changes behavior:** an interactive watcher depends on the account being logged in. A process check can also match an unrelated queue. Verify the intended queue identity and fresh observations.
- **File export is empty:** check the explicitly allowed roots, filters, copied byte limits and manifest. A completed search is not a completed copy. Never expand access to an entire drive as a diagnostic shortcut.
- **Text is unreadable:** use UTF-8 for JSON, account for Windows PowerShell's BOM behavior, and inspect one synthetic non-ASCII sample. Logs and inputs can contain private data; redact before reporting.
