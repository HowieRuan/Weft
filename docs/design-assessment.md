# Design assessment

## 🎯 The small problem worth solving

A person can prepare work on one machine, leave the execution machine alone, and inspect an ordinary result file later. The operator can answer “what was requested?” and “what did the runner report?” without keeping a web page open. That is a useful composition of existing mechanisms, not a new distributed protocol.

## ⚖️ Trade-offs

| Choice | Why keep it | What it costs |
| --- | --- | --- |
| A synchronized mailbox | Durable local inputs, no additional job API required | Transfer requires connected replicas at some point. A file may not reach the receiver before another file does. |
| A receipt for each ID | Simple replay suppression on normal scans | A receipt can be edited, lost or written after an irreversible effect. This is not exactly-once delivery. |
| A single runner per mailbox | Serial execution is easy to understand | A slow job blocks following work. A local mutex does not coordinate different computers. |
| A separate online task bus | Claims, priorities, leases and automatic retries when connected | A second state machine to maintain. A repeated attempt may repeat external effects. |
| An optional UI gateway | An existing application can be reached without giving browsers the upstream credential directly | Application compatibility must be tested across upgrades. A shared PIN is not a user identity. |
| A skill alongside scripts | An agent can choose a path and report the evidence | Natural-language rules are not access control. A skill cannot enforce a permission boundary. |

## 📍 When not to use this

Choose another system when independent tenants, strict isolation, transactional effects, guaranteed scheduling, an immutable audit history, or portable process-tree containment are requirements. Do not deploy both execution paths merely because both exist. Start with the file path if it meets the need. Add a broker only for a workload that benefits from online coordination and tolerates retries.

A common failure is to mistake delivery for execution, execution for result return, or a gateway response for application availability. A receipt, a log and an artifact each answer different questions. See the [test limits](code-review.md) and [examples](../examples/scientific-job/README.md).

## 🚧 Out of scope for this preview

This snapshot does not provide script signing, per-attempt fencing, complete process-tree containment, quotas or traceability. It is a small trusted-machine template, not a general scheduler or multi-tenant control plane. [Prior art](prior-art.md) explains how these patterns relate to tools with different goals.
