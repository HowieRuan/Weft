# Protocols (wire formats)

Queue messages are UTF-8 JSON; logs, fetch READMEs and the task database are not
JSON. Write atomically (`.tmp` → rename) and read only after a stability window
(≥2 s) because a syncing peer can expose a partially written file. Windows
PowerShell 5.1 may emit a UTF-8 BOM; Python readers should use `utf-8-sig` where
compatible.

## 1. Heartbeat — `dropbox/heartbeat/<host>.json`

Producer: node `heartbeat_and_guard.ps1`, every minute, atomic.

```json
{
  "schema": 1,
  "host": "gpu-box",
  "at": "2026-01-01T12:00:00+08:00",
  "boot": "2026-01-01T07:00:00+08:00",
  "uptime_h": 5.0,
  "dsh_port": 3081,
  "dsh_up": true,
  "tailscale": "Running",
  "ssid": "HomeWiFi",
  "battery": 100,
  "ac": true
}
```

`ssid` may be empty; `battery=-1` means no battery. Use file mtime for freshness;
`at` is informational.

## 2. Ops queue — `dropbox/ops/{in,out}/<id>.json`

Request (requester writes; executor never deletes):

```json
{
  "schema": 1,
  "id": "20260101-120000-a1b2c3",
  "action": "status",
  "args": {},
  "at": "2026-01-01T12:00:00+08:00",
  "sig": "<hex hmac-sha256, required for state-changing actions>"
}
```

Response:

```json
{
  "id": "20260101-120000-a1b2c3",
  "action": "status",
  "ok": true,
  "text": "host=gpu-box\nuptime_h=5.0\ndsh=True\ntailscale=Running",
  "at": "2026-01-01T12:00:01+08:00",
  "host": "gpu-box"
}
```

Allowed actions: `status`, `forensics`, `restart-dsh`, `restart-tailscale`,
`wifi-connect` (`args.ssid` must be an existing saved profile). Reboot/shutdown/
sleep are deliberately absent.

**Signature.** Canonical string:

```text
<id>|<action>|<canonical-json(args)>
```

`canonical-json` sorts object keys recursively and preserves arrays; numbers use
invariant culture. `sig = hex(HMAC-SHA256(secret, canonical))`. `status` and
`forensics` may run unsigned on a trusted folder. `restart-*` and `wifi-connect`
are refused when no secret is configured or the signature is invalid.

**Idempotency.** `out/<id>.json` exists ⇒ do not execute again. The executor
retains the input and copies it to `done/` for humans; deletion is never the
idempotency mechanism. Malformed/denied requests are retained and copied to
`bad/`.

## 3. Job queue — `dropbox/jobs/{in,out}/<id>.json`

Request:

```json
{
  "schema": 1,
  "id": "job-20260101-abcdef",
  "script": "scripts/train.py",
  "args": ["--steps", "500"],
  "cwd": "work",
  "timeout_s": 3600
}
```

* `id` must be `[A-Za-z0-9._-]{1,120}` and match the filename stem; `.`/`..` are
  rejected.
* `script` must resolve inside `jobs/scripts/`; reparse points/symlinks are
  rejected.
* `cwd` must resolve inside the jobs root. Default is `work/<id>/`.
* `timeout_s` is `0..604800`; `0` means unlimited (explicitly discouraged).

Result:

```json
{
  "schema": 1,
  "id": "job-20260101-abcdef",
  "ok": true,
  "exit": 0,
  "timed_out": false,
  "seconds": 1831.4,
  "host": "gpu-box",
  "at": "2026-01-01T12:30:31+08:00",
  "log": "logs/job-20260101-abcdef.log"
}
```

`out/<id>.json` is the **only** execution marker. Never move/delete it.

## 4. Fetch mailbox — `dropbox/fetch/requests-v2/<node>/<id>.json`

Request (`schema: 2`):

```json
{
  "schema": 2,
  "id": "fetch-20260101-abcdef",
  "created_at": "2026-01-01T12:00:00+08:00",
  "client": "hub",
  "target": "peer-a",
  "action": "search",
  "top": 5,
  "ttl_hours": 48,
  "query": {
    "text": "keyword another",
    "extensions": ["md", "py"],
    "content": false,
    "date_from": "",
    "date_to": ""
  }
}
```

`id` must match the filename and `target` must match the node. `search` returns
candidates; `fetch` copies up to `top` matches (also bounded by
`FETCH_MAX_FILE_MB`, `FETCH_MAX_TOTAL_MB`, `FETCH_MAX_FILES`). Matching is on
relative path/basename. `content`, `date_from`, `date_to`, `ttl_hours` are
reserved and currently ignored.

Result directory `results-v2/<node>/<id>/` (published atomically):

| File | Content |
|---|---|
| `status.json` | state, counts, bytes, seconds, message |
| `manifest.json` | query + copied `files[]` with SHA256 + candidates |
| `README.md` | human summary |
| `files/<root>/<rel>` | copied bytes (fetch only) |

Symlinks are skipped; copied paths are rechecked against the root. Credential
stores, `.env*`, databases, archives and executables are denied. The broker
requires at least one configured root (fail closed).

## 5. Task bus HTTP API — `http://127.0.0.1:8090`

Auth: `X-Task-Token: <token>` (or `Authorization: Bearer <token>`) on every
`/api` call. One shared role/token: no submit/worker/admin separation.

| Method | Path | Body / notes |
|---|---|---|
| GET | `/health` | no auth: `{ok,queued,ts}` |
| GET | `/api/stats` | counts by status and active target |
| GET | `/api/tasks?status=&target=&limit=` | target also returns `any`; limit ≤200 |
| GET | `/api/tasks/<id>` | `{task}` or 404 |
| POST | `/api/tasks` | `{kind,target,payload,priority?,timeout_s?,max_attempts?,dedupe_key?,context_id?,reference_task_ids?}` |
| POST | `/api/tasks/<id>/claim` | `{worker,target?,lease_s?}` → `{task,lease_s}` or 409 |
| POST | `/api/tasks/<id>/heartbeat` | `{worker,lease_s?}`; only while lease is valid |
| POST | `/api/tasks/<id>/complete` | `{worker,status:"done"\|"failed",result?,artifacts?,error?,retry?}` |
| POST | `/api/tasks/<id>/cancel` | `{reason?}`; terminal states cannot be overwritten |

States: `queued → claimed → done | failed | cancelled`. `last_worker` preserves
attribution for normal completion and retry exhaustion. Reaper requeues expired
leases with a conditional update.

Worker contract: `handlers/<kind>.py` with a strict kind and a path confined to
the handler directory. Env: `TASK_ID`, `TASK_KIND`, `TASK_PAYLOAD_FILE`,
`TASK_ARTIFACTS`, `TASKD_URL`; small payloads also get `TASK_PAYLOAD` for
compatibility. The handler gets a minimal environment, not the parent's secrets.
Exit 0 = success; artifacts are reported as `[{path,size}]`.

## 6. PIN gateway auth

Per-instance modes: `tab` (default; token in `sessionStorage`), `pin` (60-minute
cookie), `basic` (discouraged).

* Unauthenticated `/` returns a gateway-owned PIN page; unauthenticated data
  paths return 401. Explicit auth/health endpoints and a small static-asset
  allowlist (`/assets/`, `/static/`, `/icons/`, `/plugins/` for compatible
  module bundles, favicon/manifest/icon files) are public. `/api/*` is denied
  without a session by default. `/plugins/` must contain only public static
  application assets; do not put user data there.
* Paths are normalized and decoded before routing; encoded traversal is rejected.
* `POST /__login` with `pin` and instance returns `{ok,token}` (tab) or sets a
  cookie (pin). Data requests use `X-DSG-Token`; WebSocket/EventSource use
  `?gw=` because browsers cannot set custom headers there.
* The gateway holds the upstream cookie; browser never sees the long-lived token.
  Upstream tokens are rediscovered on 401/303 and the buffered body is replayed.
* Login rate limit: 5 failed attempts per socket address / 60 s. `trustForwardedFor`
  is opt-in; use only behind a trusted proxy.
* Tab tokens are bearer tokens with a 24 h absolute cap and idle expiry; closing a
  tab does not revoke the server-side token. Logout deletes the server token for
  tab mode; pin-mode cookies are stateless and not individually revocable.

## 7. Read-only file agent HTTP API

Auth: `X-Node-Token: <token>` on all endpoints except `/api/health`.

| Endpoint | Description |
|---|---|
| `GET /api/health` | `{ok,version}`; node/roots only when authenticated |
| `GET /api/list?path=<abs>` | `{path,parent,entries}` |
| `GET /api/raw?path=<abs>` | file bytes; `Range` supported (206) |

Must configure `--roots`; `--allow-whole-disk` is a separate explicit dangerous
flag. Unspecified binds (`0.0.0.0`, `::`, empty) are refused; bind loopback or a
tailnet IP. Symlinks/reparse points are rejected; sensitive substrings/names/
extensions are denied; token must be ≥16 characters.
