# Choose a transport: Tailscale, LAN or public HTTPS

**Tailscale is a recommended private transport, not a dependency.** The file mailbox runs over Syncthing regardless of how those devices reach each other. The HTTP task bus and the optional gateway are ordinary loopback HTTP services; you can publish them through a VPN, a LAN address, or an HTTPS reverse proxy that you control. What changes is the **trust boundary and the authentication you add**, not the queue protocol.

## 🧭 Supported combinations

| Path | Works without Tailscale? | What you must provide |
| --- | --- | --- |
| File mailbox | Yes | A Syncthing share between devices you trust, with a dedicated folder, device keys and an ignore policy. |
| HTTP task bus | Yes | A protected route to the broker, such as a private VPN, a private LAN or your own authenticated reverse proxy. Do not expose it raw. |
| PIN gateway | Yes | A compatible upstream UI, and an outer authentication layer when the route is public. The built-in PIN alone is not a public-internet identity system. |
| Read-only file agent | Yes | A private route; it is not designed to be an internet-facing service. |
| Ops queue | Yes | A private trusted share. There is no public control endpoint. |

## 🌐 Public HTTPS: deploy your own entry

A safe public entry has two layers: a TLS reverse proxy/access gateway, then a loopback-bound application. Typical choices include an HTTPS reverse proxy with OIDC (for example Caddy or nginx in front of an identity provider), or an outbound tunnel/access product you operate. The exact product is yours; the properties below are not optional.

1. **Bind applications to loopback** or the intended private interface. The gateway refuses unspecified binds and restricts non-Tailscale binds unless you explicitly opt out; do not weaken that guard for convenience. Prefer loopback + a reverse proxy.
2. **Expose only the intended entry.** Do not publish the task broker, SQLite database, read-only file agent, ops queue or raw gateway management surface to the public internet.
3. **Authenticate at the edge.** Require strong account identity and MFA/OIDC or a passkey; add an access policy for allowed accounts. Treat the PIN as an additional factor, not the public perimeter.
4. **Use HTTPS.** Keep certificates current, enable HSTS, avoid mixed content, set secure cookies and restrict CORS. Use a proper hostname; do not put tokens in URLs or query strings.
5. **Limit and observe.** Rate-limit login and API traffic, record access/audit events, back up the configuration and keep the proxy updated. Review logs for secrets before sharing.
6. **Verify end to end.** Login, static modules, WebSocket/EventSource streams, a real application read, and recovery after a disconnect are separate checks. If you publish an unrelated second route directly to the upstream, that route is outside the gateway's protection.

**Gateway note.** The public gateway in this tree supports local/private binds by default. `GW_ALLOW_NON_TAILNET_BIND=1` is an explicit opt-out for unusual deployments; it does not supply TLS or authentication. Binding a public interface directly is not the recommended deployment.

## 🪟 The "connect your own website" window is next-version work

A later Console design lets a person enter their own HTTPS Weft workspace URL in a connection window, with public, private and local-demo modes. That is **not implemented in this v0.2 preview**; this release has no standalone console. A connection window must not become a public server that fetches arbitrary URLs: doing so would create an open proxy and SSRF risk. A production design should use a same-origin site or a loopback-only connector with explicit target binding and user authentication.

## 📬 File mailbox over the internet

Syncthing can connect devices over the internet, including relays when direct paths are unavailable. It is still a replicated folder, not a broker:

- A device that can write the job mailbox can cause code to run as the runner account. Share only with devices and people you trust.
- A receipt suppresses ordinary repeats on a replica, not exactly-once execution across a crash or a second executor. Keep one execution host per mailbox.
- Synchronization is not a backup; deletions propagate. Keep separate backups and test a restore.
- Delivery latency depends on when replicas are online together. A console should show `as_of`/stale state rather than claim real-time liveness.

## 🔐 Minimum public checklist

- [ ] Tailscale membership is not assumed; access is granted by your chosen transport and identity layer.
- [ ] Only the intended HTTPS entry is public; raw broker, file agent, gateway and ops paths are not.
- [ ] Strong login and MFA at the edge; PIN is not the only factor; secrets are not in browser storage or URLs.
- [ ] TLS, secure cookies, CSRF/CSP/Origin checks and rate limits are configured.
- [ ] No arbitrary URL fetch/proxy is exposed; any server-side outbound fetch has an explicit purpose and SSRF controls.
- [ ] Logs are redacted; backups and retention are defined; a disconnect leaves history readable with a timestamp.
- [ ] The local example/selftest still passes before exposing anything; public mode is tested separately with synthetic data.

See the [security model](security.md), [architecture](architecture.md) and [known limitations](code-review.md). For a public site, also follow your hosting provider's and identity provider's security guidance.
