## What changed

<!-- A short summary and the user-visible reason. Link an issue when relevant. -->

## How it was verified

<!--
Commands or checks you ran, with OS/Python/Node versions. Include skips, failures and anything you did not exercise.
Use synthetic data only. Do not paste tokens, tailnet/device names, private paths, queue payloads, database dumps or unredacted logs.
-->

```text
python -B -m unittest discover -s tests -v
node --check tools/gateway/pin_gateway.mjs
powershell.exe -NoProfile -File .\tests\job_runner_selftest.ps1
```

## Trust boundary and failure modes

<!--
- Does this add a listener, public entry, credential, arbitrary URL fetch, automatic retry or code-execution surface?
- What happens on disconnect, timeout, cancellation, partial sync, repeat attempt or absent receipt?
- Does anything claim to be observed, inferred or guaranteed when it is not?
-->

## Checklist

- [ ] I read `docs/security.md` and `docs/code-review.md`, and the change does not rely on a default being weakened.
- [ ] I did not include credentials, device/tailnet names, private paths, runtime data, screenshots of real sessions or unredacted logs.
- [ ] I updated docs and `CHANGELOG.md` where behavior or a known limitation changed.
- [ ] Tests cover the change, or the PR explains why they do not and what remains unverified.
- [ ] I did not rewrite published history or force-push.
