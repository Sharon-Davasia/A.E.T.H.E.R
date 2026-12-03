# Phase 3 — Stage A Metadata-Observation Acceptance (executable)

Status: **prepared for independent review. Not an activation
request.** Stage A is a technically restricted, independently safe
campaign profile. It must not be represented as Stage B acceptance.

## Stage A authorization profile (technically enforced)

Stage A runs only under an owner authorization artifact generated
with `--profile observation-only` at the exact reviewed commit,
validated in the trusted startup boundary:

- Capability grant is read-only inspection only
  (`uia.inspect_snapshot`, `uia.inspect_element`). Launching,
  window activation, and effectful UI interaction are not granted;
  an artifact that smuggles any of them into an observation-only
  profile is rejected at validation.
- Metadata observation requires explicit opt-in (default off).
- Low-level mouse/keyboard activity monitoring cannot start under
  this profile - the composition's monitoring gate refuses it
  regardless of caller, and the executor denies effectful requests
  even when they bypass every renderer control.
- The existing lifetime (<= 4 hours), synthetic schema-v3 storage,
  separate synthetic workspace, exact-application, and single-use
  restrictions remain authoritative. Stage B requires a separate
  exact-commit owner decision and authorization; this artifact can
  never be escalated into it.

## Diagnostics (trusted channel only)

There is no diagnostics file. The Phase 3 panel's state (served by
the existing authenticated, read-only lifecycle interface) shows:
authorization profile, input-monitoring installation, monitoring
cleanup status, and - at backend level - candidate/campaign/
session binding, monitoring generation, hook/consumer thread
state, and the actual live observation state. Missing or
malformed diagnostics display **unknown**, never a safe value.
Monitoring cleanup is never shown as confirmed while a hook or
consumer thread is alive or cleanup remains unresolved. The
capability map and every preparation control follow the
authorization allowlist itself: after metadata opt-in under
Stage A, exactly `uia.inspect_snapshot` and `uia.inspect_element`
are ready; `app.launch`, `window.activate`, and
`uia.invoke_fixture` remain off, and prohibited preparations are
refused at the backend (`capability_not_authorized`) before any
task is created or approval requested.
Evidence must be read AFTER opt-in from the live state; a startup
record is not evidence of the opted-in runtime.

## External recovery (armed before the runtime starts)

Use the executable supervisor in
`tools/windows_input_safety_watchdog.py`, in `supervise` mode. The
supervisor is genuinely armed before the controlled runtime starts
because **the supervisor itself launches the runtime**: no
already-running process identities are needed, and no manifest of
live PIDs is prepared in advance.

```text
python tools/windows_input_safety_watchdog.py supervise ^
  --deadline-seconds 600 --disarm-file <run>.disarm ^
  --ready-file <run>.armed -- <controlled runtime command>
```

Semantics, regression-tested against deterministic fakes:

1. The CLI uses proper subcommands and an explicit `--` split.
   Supervisor options cannot be swallowed into the runtime command;
   runtime options after `--` cannot be parsed as supervisor options.
   Invalid commands, option-token executables, pre-existing disarm
   markers, and reused arming-marker destinations are rejected
   before launch.
2. The deadline starts BEFORE launch. The supervisor writes
   `<run>.armed`, creates the runtime root SUSPENDED, assigns it to
   a private Job Object, validates `ResumeThread`, and only then
   permits execution. Assignment/resumption failure requests
   termination of the new process or its job, uses bounded
   confirmation, and closes local handles. Unconfirmed cleanup is
   reported unresolved/nonzero; launch fails closed. Electron
   sandbox and Windows security settings are not changed.
3. The private Job Object is the supervise-mode containment and
   termination boundary. `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` is
   set; neither breakaway flag is set; the job handle is created
   non-inheritable and `CreateProcessW` has handle inheritance
   disabled. The kernel assigns descendants to the job, including
   late children. Normal `completed` and successful `disarmed`
   outcomes require both a retained-root exit confirmation and
   authoritative Job Object accounting of exactly zero active
   processes. A root exiting while a child lives cannot complete
   supervision; missing, failed, or unknown accounting is never
   treated as zero.
4. At the finite deadline (positive, at most 14400 s), or after a
   premature disarm request, `TerminateJobObject` is called at the
   job boundary immediately. One bounded confirmation budget covers
   Job Object active-count polling and a supplemental
   `WaitForSingleObject` on the retained root handle. Supervise
   mode does not individually terminate processes or infer job
   membership from parent PIDs; Toolhelp is not a containment
   substitute. A premature disarm while members remain active is
   rejected and returns nonzero even if the resulting recovery is
   confirmed.
5. Closing the kill-on-close Job Object is the final recovery
   backstop if the supervisor exits unexpectedly. It is not proof
   of completed cleanup: reports remain unresolved/nonzero unless
   explicit Job Object accounting and the retained root handle
   confirm termination. Normal Stage A shutdown is required before
   creating `<run>.disarm`.

## Benign recovery preflight (inspect before any owner execution)

`tools/windows_recovery_preflight.py` is a standalone Windows
preflight using only bounded Python sleeper processes (with
`tools/windows_recovery_preflight_target.py`) and the actual
`supervise ... -- <runtime command>` CLI. It never launches AETHER,
installs input hooks, creates authorization artifacts, or opens an
AETHER database. After the supervisor's arming marker appears, the
preflight waits boundedly for atomic, complete JSON PID records; each
record includes the process creation token, executable, role, and
direct parent PID. On Windows, a virtual environment is launched
with `sys._base_executable`, not its `Scripts/python.exe` redirector;
if the base interpreter is unavailable or still resolves inside the
venv, the preflight fails closed. It retains the `Popen` PID handle
and verifies that its image is the selected interpreter before
proceeding, then verifies each root/child handle against the full
published identity before acknowledging readiness. The root and
child are started with that same direct interpreter. In the
root-exits case, the target cannot exit until both root and child
handles are acquired and a separate exit permit is sent. The
kill-on-close case terminates only the preflight's own supervisor,
and only after both exact target instances are confirmed alive
through retained handles. Missing, partial, inaccessible, exited,
or mismatched evidence fails closed. Failures retain the actual
supervisor exit code, parsed JSON report, stdout tail, and relevant
stderr tail. Live checks cover arming before root creation, deadline
recovery of a late-created child, root exit while a child remains
live, rejection of premature disarm, kill-on-close after forcibly
exiting the supervisor, and preservation of an unrelated control
sleeper. The cross-platform regression tests and fake selftest check
bounded readiness and truthful nonzero cleanup outcomes. Run
`python tools/windows_recovery_preflight.py` on Windows; use
`--selftest` for CLI and fake-provider checks anywhere. Exit 0
requires every applicable check to pass.

## Stage A procedure (bounded, stop-at-first-anomaly)

1. **Baseline:** no AETHER running. 60 seconds of normal physical
   mouse/keyboard use (click, type, drag, switch windows).
2. **Controlled startup:** start the supervisor command above from
   a shell owned by no AETHER process; WAIT for `<run>.armed` to
   appear (the supervisor then launches the candidate itself under
   the observation-only authorization). Confirm from the panel:
   profile reads `observation_only`, observation off, effectful
   capabilities all off, and the native label states effectful
   execution is off under Stage A.
3. **Default-off confirmation:** repeat the 60-second input check;
   the diagnostic summary must show input monitoring not installed.
4. **Explicit opt-in:** opt in to metadata observation. Input check
   for 120 seconds across at least two applications. Diagnostic
   summary must still show input monitoring NOT installed (no
   low-level hooks exist in Stage A at all).
5. **Permitted observation:** confirm discovered applications and
   window metadata appear (Notepad, Calculator, File Explorer,
   Windows Settings, VS Code as available). Launch, activation,
   and fixture-interaction preparation controls are disabled in
   the UI, and direct preparation requests return
   `capability_not_authorized` from the backend.
6. **Opt-out:** pause/disable observation; confirm the panel shows
   sensors off and input stays normal for 60 seconds.
7. **Shutdown and cleanup:** close AETHER normally and wait for
   the controlled runtime tree to exit before creating
   `<run>.disarm`. The supervisor independently requires both the
   retained root handle to confirm exit and Job Object accounting
   to report zero active members before returning 0. A disarm
   marker while any member remains active is rejected, the job is
   terminated, and the supervisor returns nonzero even if recovery
   is confirmed. Kill-on-close is only the unexpected-exit
   backstop, never cleanup evidence. AETHER monitoring cleanup is
   shown as confirmed only when no hook or consumer thread is alive
   and cleanup is not unresolved - otherwise it reads
   unresolved/unknown, never confirmed.

Any input anomaly at any step: stop immediately (watchdog deadline
is the backstop), preserve the evidence directory, report, and do
not retry in the same run.

## Stage B — explicit unresolved acceptance blockers

Stage A success closes none of these. They remain blockers for any
future Stage B decision. The cross-platform fake seam now denies
health for queued/in-flight consumer work, compares callback,
enqueue, and acknowledgement watermarks, and conservatively records
takeover for a stamped signal received before startup generation
binding. Those regressions do not establish native Windows coverage.

- Production `NativeActivitySource.start()` is fail-closed while
  native hook coverage cannot be independently verified; controlled
  Stage B operations therefore remain unavailable.
- Actual native callback-to-consumer acknowledgement has not been
  verified with physical input on Windows.
- Native signals and startup-generation binding have not been
  validated in a Windows runtime, even though the unbound interval
  now fails closed in deterministic tests.
- Silent low-level hook removal remains undetectable by the existing
  Win32 hook API/health surface.
- Repeated health checks cannot establish coverage that the
  underlying mechanism cannot observe.

Stage B additionally retains the previously defined fixture-
operation procedure (operation-scoped monitoring, manual takeover
verification, final post-verification recheck, and cleanup
confirmation through the same trusted diagnostic summary).

## Scope honesty

Arena Linux/fake tests exercise the profile enforcement, watchdog
CLI and recovery contracts, and diagnostic parsing; they do not
verify native Win32 Job Object behavior or native input
transparency. The benign Windows preflight is required native
verification before any owner-side execution. The precise mechanism
of the b89ce6d mouse freeze remains unconfirmed. No owner's archived
campaign database is opened by any part of this procedure.

