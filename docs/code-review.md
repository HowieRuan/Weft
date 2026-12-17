# Review notes for the 0.2 preview

This is an inventory of observable behavior and remaining limitations. It is **not** a security certification. The runnable examples and tests are for isolated fixtures, not production machines.

## 🔎 What the implementation actually checks

| Component | Present in this source tree | Do not infer |
| --- | --- | --- |
| File runner | Polling, filename-derived ID, local named mutex, script/cwd checks, heartbeat while waiting and idle, result file | No globally atomic claim. A child can finish before the receipt exists. A mismatched embedded ID may be replaced with the filename stem. Malformed inputs can be processed repeatedly. |
| File submitter | Existing local IDs checked; a wait deadline distinct from the job deadline | Not a global reservation. Default `cwd=work` can cause two jobs to write the same artifact. |
| Timeout | Positive default, timed wait, direct-child termination attempt on Windows | Not process-tree isolation; inherited pipes, output buffering, an explicit zero deadline and descendants can break runtime assumptions. |
| Online task bus | Transactional creation/claim; active-key deduplication; expiry-aware heartbeat; state/worker checks at completion | No per-attempt fence, complete history or guarantee that cancellation stops an external effect. Worker heartbeat failure is logged, not proof of termination. |
| Operations | Action allowlist and HMAC on state changes; requests retained | No general job signing. The scan applies its batch limit before excluding completed requests; retained older entries can delay new work indefinitely. The configured operation timeout is not enforced. |
| Export tools | Explicit export roots by default, path and sensitive-name filters, hashes for copied bytes | Filters cannot classify arbitrary private material. A result directory can arrive before its files. The fetch tool can replace its own staging data: use a dedicated empty export area. |
| Gateway | Separate login page, static resource rules including plugin bundles, application query handling and same-host HTTP/WebSocket scheme matching | No guarantee of compatibility with every upstream build, automatic discovery of new assets, or browser-level history retrieval. A successful upgrade is not an application response. |
| Installer and watchdog | Some user/account checks and limited-token scheduling for job watch; separate privileged maintenance tasks | Not a complete verification of account memberships, effective privileges, ACLs or queue-specific process identity. Uninstallation is not a full policy rollback. |

## 🧪 What has been exercised

The [test inventory](../tests/README.md) describes fixtures and omissions. A local preview run on Windows discovered 24 Python tests: 23 passed and one filesystem-link case was skipped because the environment could not create a link. The PowerShell self-test encountered a missing heartbeat file on one run; a fresh repeat completed all eight checks. A separate queue check sampled three in-flight heartbeat timestamps and also saw one transient unreadable sample. **The intermittent read observation is unresolved.**

After that observation, the queue self-test was hardened to wait for a runner heartbeat before submitting and to poll heartbeat reads within a bounded window instead of using a fixed startup sleep or a single read. This tolerates brief replacement windows; it does not eliminate them or prove the path is always present.

Hosted GitHub Actions passes its four jobs: workspace hygiene, Windows Python tests, Node syntax and Windows PowerShell syntax plus the queue self-test. The PowerShell job installs Python 3.11 explicitly; an earlier run had failed that job before Python was declared there, and a later one succeeded. Hosted runs still do not exercise real file replication, live hosts or real browser authentication.

## 🚧 Conditions for a stronger release

- Observe multiple in-flight heartbeat timestamps tied to the same job; allow bounded read retries without treating missing observations as success.
- Check both delivery orders (receipt first, artifact first) and recovery after a crash with no receipt. Do not use a relaunch as the test for whether a job already ran.
- Test a fresh browser with synthetic history, including connection loss and a restored selection. Do not import real session data into a fixture.
- Validate each optional component independently in an isolated environment. Verify which host policies change and ensure the restore procedure covers them.
- Distinguish errors in the task record from effects outside it. Match any retry policy to the workload's ability to tolerate duplicates.
