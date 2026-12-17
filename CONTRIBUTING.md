# Contributing

Thanks for taking a look. This project is a small, single-owner reference implementation; the most useful contributions are clear reports and narrowly scoped fixes, not large platform rewrites.

## 🧭 Before you start

- For a bug, use the issue template and include the component, version/commit, expected and observed behavior, and a **synthetic** reproduction.
- For a security concern, do not open a public issue with exploit details. Follow [SECURITY.md](SECURITY.md) and request a private channel if needed.
- For a feature, describe the user problem first. This repository deliberately keeps optional components separate; adding a broker, auth provider or UI is a design discussion, not just a new endpoint.
- Do not submit real credentials, tailnet names, hostnames, private paths, queue payloads, session databases, browser traces or unredacted screenshots. Use examples under `config/` or a disposable fixture.

## 🛠️ Local checks

Use a disposable Windows test environment and a normal user; do not point tests at an existing queue.

```powershell
python -B -m unittest discover -s tests -v
node --check tools/gateway/pin_gateway.mjs
powershell.exe -NoProfile -File .\tests\job_runner_selftest.ps1
```

The test inventory explains which checks use loopback listeners, which require Node.js and which may be skipped. Report skips separately; do not elevate the runner to make a test pass. The file-runner selftest has shown a transient missing-heartbeat read on one run; preserve the observation rather than calling it fixed.

For documentation changes, check internal links, code fences and sample commands. Keep the README as a short entry point; put detail in `docs/` and link it.

## 📐 Change expectations

- Keep the trust model and failure modes honest. Prefer “observed / not observed / unknown” over stronger claims.
- You may edit files under a new local snapshot or branch; do not rewrite this project's published history or force-push.
- Changes to security defaults, installers, service registration, gateway auth or process execution need a clear threat-model note and tests that do not weaken defaults.
- Do not add a hosted service, telemetry or a public proxy as an incidental dependency.
- Update docs and the changelog when behavior changes. If a claim is no longer true, remove it or qualify it.
- By contributing, you agree your contribution is licensed under the repository's [MIT license](LICENSE).

## 🧪 Reporting results

Include what you ran, environment (OS/Python/Node versions), the result, and any skipped/failed checks. A pull request that only says “works” is hard to review.
