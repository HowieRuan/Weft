# Changelog

This project follows a lightweight preview versioning scheme: versions are named in the changelog and release notes; there is no promise of compatibility between previews.

## 0.2 preview — initial public candidate

**Weft** is the name: the crossing thread in weaving, for work that crosses between your own machines. This is a sanitized snapshot prepared for public review. The release is a fresh source export; it does not carry an earlier deployment's Git history, machine-specific configuration, queue data or screenshots.

### Included

- A serial Windows PowerShell file-mailbox runner and submitter for trusted machines.
- An optional Python HTTP/SQLite task broker and worker with claims, lease renewal, retries and active-key deduplication.
- An optional PIN gateway for compatible existing web UIs, with a default-deny data path and server-side upstream credential handling.
- Optional read-only file and fetch tools, allowlisted host operations with HMAC for state-changing actions, node/peer observation and installer/deployment helpers.
- An agent skill, bilingual READMEs, protocol/security/troubleshooting/design docs, examples, tests and CI checks (hygiene, Windows Python, Node syntax, Windows PowerShell self-test).
- The queue self-test waits for runner heartbeat readiness, polls transient heartbeat reads with a bounded retry window and runs in hosted CI with Python 3.11 installed in the PowerShell job.
- Transport guidance for Tailscale, LAN and public HTTPS entries; Tailscale is optional.

### Honest limits

- No job signing, sandbox, per-attempt fencing, exact process-tree containment, automatic retention or cross-node atomic claim.
- Receipts suppress ordinary repeats; a crash before the receipt can cause a repeat. Waiting timeouts are not execution cancellations.
- The PIN gateway is not a public identity system; gateways are version-sensitive and need end-to-end browser checks. No standalone dashboard is included.
- The connection window for entering your own public Weft workspace URL is a **next-version design prototype**, not part of this preview.
- This snapshot has not been promoted to a production release. See [`docs/code-review.md`](docs/code-review.md) for local test observations and remaining limitations.

### Not included

- Old internal Git history, real node names, private paths, tokens, queue payloads, databases or screenshots.
- A hosted service or telemetry.
