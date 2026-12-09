# Local process supervision

The backend's `ProcessSupervisor` owns local inference child processes. It is
provider-agnostic; the llama.cpp adapter will supply server specifications.

## Lifecycle contract

- Launch an argument array with `shell=False`; never build a shell command.
- Require an HTTP health URL on loopback only.
- Treat a child process as starting until its health endpoint returns HTTP 200
  and JSON `{"status":"ok"}`.
- Detect an early process exit and include recent stderr output in the error.
- Enforce a per-process startup timeout. If any process fails, stop every
  process already started in that group.
- Stop processes in reverse launch order, first with terminate and then kill
  after a bounded wait.
- Keep only a bounded recent stderr buffer; stdout is not used for diagnostics.

The supervisor does not select arbitrary executables or models. Those paths
will be resolved by the application runtime layout and verified model manifest
in the llama.cpp integration step.
