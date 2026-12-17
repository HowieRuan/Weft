# Security model and operator responsibilities

This preview assumes mutually trusted computers controlled by one operator. It deliberately executes supplied Python code and optionally handler programs. Network membership is not a substitute for application authorization. If you cannot trust every writer to a job mailbox, do not use that mailbox for execution.

## 🔐 Treat each capability separately

| Area | What the operator grants | Practical boundary |
| --- | --- | --- |
| File jobs | Code execution as the runner account | Dedicated non-admin account, one execution host per mailbox. Keep code dependencies and configuration under local control. No job signatures or sandbox. |
| Online tasks | A shared token for all roles | Restrict to one trust domain. General command handlers are powerful; do not enable on a shared host. Keep the database, payloads and artifacts local. |
| Ops | A small set of host actions, potentially privileged | State changes require HMAC. Read-only requests may be unsigned and their output can disclose machine information. Signatures do not provide freshness or a complete audit history. |
| File agent | Reading allowed content, including metadata | Use dedicated export roots and minimum OS read permissions. Do not use whole-disk mode. Treat deny rules only as a secondary precaution. |
| Fetch | Name search and optional copies into replicated storage | Every recipient of the share may see the copies and their names. Use non-sensitive input, separate from the destination, and check the selected roots. |
| UI gateway | Access to a compatible upstream application | Only publish the entry you intend to protect. A second entry pointing directly at the upstream is not protected by this gateway. |

## 🧰 What installation can change

The [system installer](../scripts/install_agent.ps1) is **not** the local trial. It can register and start privileged node guard and ops tasks, set service recovery behavior and change sleep, hibernation and lid policy. The job watcher is registered separately with an interactive, limited token. Account checks are partial; verify effective identity and access yourself. The installer can create a key and attempt to set permissions. Do not assume that the ACL was applied. The uninstall path is not a complete restore of machine state and its runner process matching is broad. Do not run it on a shared machine without review.

The [runner deployment helper](../scripts/deploy_file_runner.ps1) can stop processes and replace a launcher. Supply an explicit repository root and local configuration; its inferred root can be the script directory. The backup and manifest can contain machine paths. An advancing heartbeat is not proof that the replacement completed a workload. Do not rely on automatic rollback for all error paths. Do not put a machine-specific launcher in a share with other writers. Prefer the isolated foreground walkthrough for evaluation.

## 🌐 Network and data handling

- Keep services local by default. Tailscale is optional; a LAN, private VPN or your own HTTPS reverse proxy can carry the same protocols. For any public entry, terminate TLS at a reviewed proxy, require strong login/access policy and do not expose raw broker, file-agent, ops or gateway surfaces. The PIN and bind checks are component guards, not a public perimeter. See [Transport](transport.md) and [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) as one private option.
- No real credentials belong in an example. Keep secrets, runtime settings, local logs and backups out of Git and synchronized directories. A filter is not an access policy; review each trusted recipient separately. Runtime output can include hostnames, paths, network names, task content and error details.
- Job logs are written under the mailbox. The example ignore list excludes log files; other fields in inputs, results and heartbeats still replicate. Keep local diagnostic archives private. Quotas and automatic retention are not implemented.
- Optional notification topics and heartbeat URLs trigger external requests when configured. The host guard also performs a fixed external reachability check. Omitting the notification settings does not disable that check. The guard can attempt service and Wi-Fi recovery. The peer watcher may log or notify on a transition even with its read-only switch. Do not run either component for a purely offline trial.

## 🖥️ Gateway compatibility

The proxy uses a shared PIN file across its configured instances. Tab sessions are bearer credentials with idle and absolute expiry, not per-user identity. Do not share address bars, browser traces, logs or screenshots that might contain a credential. Closing a tab is not reliable revocation. A proxy restart loses its in-memory tab sessions. Cookie mode has different revocation properties. Basic mode is not recommended.

A browser may request static scripts and icons without application headers. The gateway includes explicit static rules for a compatible shell, including its plugin bundles. This assumes those paths contain only public static content. The proxy also adapts browser requests; compatibility depends on the application version and browser policy. A fresh login, module initialization, a stream, a meaningful application read and recovery after a disconnect must be tested separately. Never relax access to data endpoints to make a test pass.

## 📦 Before sharing

Publish only a reviewed source export with no old Git history, live configs, local databases, real queue inputs or receipts, machine-specific labels, private paths or screenshots. Review file names **and** content, including generated artifacts and commit metadata. Permission to use a service or sync a file is not permission to publish its contents. Follow the [reporting policy](../SECURITY.md) for concerns.
