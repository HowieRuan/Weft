# Roadmap: proposals, not release guarantees

The preview has a serial file runner and an optional leased task bus. This list describes work that is **not** part of their current contract. No dates or deployment commitments are implied.

## 🧭 Decisions before more features

| Proposal | Reason to consider it | Cost or limit | Evidence needed |
| --- | --- | --- | --- |
| Signed requests and pinned inputs | Detect a change between review and execution | Key lifecycle and versioning; a signature is not isolation | A changed input is rejected; an authorized revision has a distinct identity |
| Per-attempt fencing and history | Keep a late result from replacing a newer attempt | Broker and worker changes; external effects need their own protection | Test competing attempts, loss of contact and cancellation |
| Bounded output, storage reports and retention | Avoid exhausting memory and storage on every replica | An incorrect cleanup policy can cause data loss or replay | Begin with a read-only inventory. Never remove a receipt to save space |
| Process containment | Make a timeout account for descendants | OS-specific behavior and workload compatibility | Check every process in a synthetic job, not just the parent |
| Explicit job routing | Avoid ambiguous ownership as the fleet grows | A local rename cannot claim a task on another replica | Separate per-node mailboxes remain the default. Fetch already has a target field |
| Identity-aware access | Reduce the scope of a shared credential | Adds dependencies and recovery responsibilities | A revocation affects only the intended identity |
| Shared execution policy | Keep logging, deadlines and validation consistent | Offline delivery and online leases have different failure modes | Either transport still works independently |
| Trace references and output manifests | Relate an attempt to the inputs and artifacts it actually used | Metadata can reveal private information; checksums are not authorship | A clean reader can check completeness without seeing private paths |
| Device admission and rotation | Make removal of a lost device predictable | Rotation may interrupt running work | Rehearse recovery without losing accepted work |

## 📍 Limits of scope

No public command service, cluster scheduler, distributed consensus protocol or unsupervised agent negotiation is planned for this preview. Use a dedicated system when those are requirements. Preserve existing receipts and test migrations on new synthetic mailboxes. The [review notes](code-review.md) describe the current limits, not a future design.
