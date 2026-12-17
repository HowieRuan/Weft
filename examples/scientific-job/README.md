# Adapting a batch workload

Start with the [local example](../gpu-job/README.md). Replace the toy workload with a reviewed program only inside a trust domain you control. The runner starts a process; it does not choose a backend, perform calculations itself or make an untrusted script safe.

## 📁 Split inputs from outputs

Use a fresh `work/<id>/` for each attempt. The submitter otherwise defaults to shared `work`. Pass explicit input locations and a new output directory if an older program relies on a shared working directory. Check in advance that the script and its inputs have already arrived.

A useful **application-defined convention** is:

```text
work/<id>/
  run.json        # input versions, program version, parameters, seed and backend
  checkpoint/     # optional, owned by the application
  outputs/        # actual deliverables
  checks.json     # expected files, sizes and validation results
```

These files are not created by the runner. Your program must write and validate them. Use an immutable input version for a meaningful comparison. Never silently change numerical precision or fall back to another backend when that changes the question being answered.

## ✅ Acceptance

1. The receipt ID matches the submission. `ok` is true, `exit` is zero and the runner did not report a timeout.
2. Every expected file has arrived at the observer. Compare sizes and hashes if the workload provides them. This is distinct from the process exit.
3. The application-specific checks pass. Valid syntax or a successful exit alone does not prove the output is useful.

Choose an explicit finite timeout and checkpoint interval. Windows timeout handling attempts to stop the direct child only. Do not assume all descendants exited or that timeout logs contain complete output. Investigate uncertain effects before retrying. A retry uses a separate ID and output directory; never remove the original receipt.
