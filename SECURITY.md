# Security policy

This is a single-owner reference implementation. It is not a hosted service, a sandbox or a security boundary between independent users. There is no supported production release or promised response time.

## 🔒 Reporting a concern

Use the repository's **Report a vulnerability** option if private reporting is enabled. Otherwise, request a private contact channel from the maintainer without disclosing sensitive details in public. Never put real credentials, network names, private paths, session data, browser archives or unredacted logs in an issue.

A useful private report identifies the version, affected component, expected and observed behavior, impact and a minimal synthetic example. Do not reproduce a problem against a live system.

## 📖 Before running the tools

Read the [security model](docs/security.md) and [known limitations](docs/code-review.md). Treat write access to a job mailbox and access to the shared task bus as powerful privileges. Keep runtime files outside the checkout. Start with the isolated example; do not use the host installer as a first-run demo.
