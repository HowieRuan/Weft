# Documentation

Start with the [English README](../README.md) or the [中文 README](../README.zh-CN.md). Those pages are the product entry; this directory holds the details.

| Page | Read it when |
| --- | --- |
| [Architecture](architecture.md) | You want the roles, directory contract and how the file path differs from the online path. |
| [Transport](transport.md) | You are deciding between Tailscale, LAN and a public HTTPS entry, or need the public-access boundary. |
| [Queue rules](queue-rules.md) | You are designing a new channel or reviewing retry, deletion and ownership behavior. |
| [Protocols](protocols.md) | You need the wire formats, auth headers, routes or environment variables. |
| [Security model](security.md) | You are about to install, expose, share a mailbox or handle real data. |
| [Troubleshooting](pitfalls.md) | A job, page or optional service is not behaving as expected. |
| [Review notes](code-review.md) | You want the current limits, test scope and what is explicitly not guaranteed. |
| [Design trade-offs](design-assessment.md) | You are comparing this template with a scheduler, queue or managed service. |
| [Prior art](prior-art.md) | You want to know which patterns were borrowed and what is not claimed. |
| [Tests](../tests/README.md) | You are running or interpreting the fixtures. |
| [Security policy](../SECURITY.md) | You found a concern. Do not post exploit details publicly. |
| [Contributing](../CONTRIBUTING.md) | You want to propose a change or report a bug. |
| [Changelog](../CHANGELOG.md) | You want to know what changed in this preview. |

## Status

This is a **0.2 preview** reference implementation for trusted, personally controlled machines. It is not a hardened multi-tenant service. These pages document the current preview and its limits only; they do not describe planned or future features. Read [review notes](code-review.md) and [security](security.md) before treating any result as production evidence.
