# Phase 3 N3 — Windows Input-Safety Verification Procedure

Status: **prepared for independent review. Not an activation
request.** No owner-side execution of this procedure is authorized
until it has been independently reviewed and a future exact-commit
campaign approval names the candidate it applies to. The aborted
b89ce6d campaign, its evidence directory
(`phase3-campaign-ce0028dfdc344a53943587ee13b5d977`), and its
authorization artifact must not be reused, reset, or replayed.

## Purpose and limits

Verify, on native Windows, that AETHER's operation-scoped activity
monitoring can never suppress, consume, delay, or modify ordinary
user input, and that its lifecycle is contained. Arena Linux/fake
tests cannot establish native input transparency; this procedure is
the native evidence step. The precise mechanism of the b89ce6d
mouse freeze remains **unconfirmed** — this procedure tests the
corrected conditions, it does not claim a reproduced root cause.

## Preconditions (all mandatory)

1. Exact reviewed candidate commit, clean owner checkout, PR still
   draft/unmerged. No other AETHER/Electron/Python processes.
2. Non-administrator Windows session. No Windows security, hook
   timeout, or registry changes before, during, or after.
3. Fresh isolated synthetic storage and synthetic workspace per the
   standing campaign restrictions; no real-user database is opened,
   copied, or inspected.
4. An **external recovery mechanism independent of AETHER's
   renderer, backend, and the affected input path** is available
   and tested before launch: control of the machine from a
   separate device/session (for example, a remote-desktop session
   from another computer that does not traverse the input path
   under test). A second mouse on the same Windows desktop is NOT
   sufficient by itself.
5. From that independent session, Windows Task Manager (or an
   equivalent process tool) is open and rehearsed. Before launch,
   the exact synthetic test process tree is recorded (process IDs
   plus full executable paths of the AETHER backend/Electron/
   fixture processes once started). Recovery may terminate ONLY
   those verified processes - never processes matched by generic
   name alone, and never unrelated applications.
6. A hard time bound for the whole procedure (suggested: 20
   minutes), with a named operator and a named reviewer contact.
7. New bounded evidence directory for this run only; the frozen
   campaign directory is preserved untouched.

## Procedure (bounded, stop-at-first-anomaly)

Diagnostics evidence throughout comes from the read-only tool,
run from any shell (it never opens a database):

    python tools/windows_input_safety_diagnostic.py <synthetic-workspace-dir>

### Stage A - metadata observation only (no fixture operation)

Proves the low-level monitoring subsystem is NOT installed while
ordinary opted-in observation runs.

1. **Baseline input check (no AETHER running).** Confirm normal
   mouse/keyboard behavior for 60 seconds, including clicking,
   typing in a neutral application, and window switching.
2. **Launch, no opt-in.** Start the candidate under the standing
   restrictions. Confirm: observation off, capabilities off, no
   fixture interaction prepared. Repeat the 60-second input check.
   Any input anomaly: stop the procedure, recover externally,
   preserve logs, do not retry.
3. **Metadata opt-in only.** Opt in to metadata observation. Run
   the diagnostic: it must report low-level hooks NOT installed,
   no hook thread alive, stage other than a running monitoring
   stage. Repeat the input check for 120 seconds across at least
   two applications, including typing, clicking, dragging, and
   foreground switching. Any cursor freeze, lost input, or
   injected input: abort via the external recovery mechanism; the
   run is a failure and ends the procedure.
4. **Opt-out.** Pause/opt out of observation; confirm collection
   state reports off, the diagnostic still shows no low-level
   monitoring, and input remains normal for 60 seconds.

Stage B may only begin if every Stage A step passes.

### Stage B - bounded fixture-operation monitoring (future approval only)

Proves operation-scoped monitoring, takeover behavior, and
cleanup. Only under a future exact-commit campaign approval that
explicitly authorizes a fixture operation.

5. **One fixture operation.** Prepare exactly one approved fixture
   interaction against the preserved fixture. Monitoring may exist
   only inside that operation's execution: during execution the
   diagnostic must show the full hook set installed, both threads
   alive, and a fresh pump heartbeat. Deliberately move the mouse
   and type in the fixture window: automation must stop (manual
   takeover) while the physical input itself remains fully
   effective.
6. **Post-operation cleanup.** After the operation ends (any
   outcome), run the diagnostic again: it must report no hooks,
   no live threads, ``cleanup_unresolved`` false - the cleanup
   confirmation. Then repeat the 60-second input check.
7. **Shutdown.** Close AETHER normally. Confirm the recorded
   synthetic process tree (and nothing else) has exited, via the
   independent session's process listing. Confirm input normality
   once more.


## Mechanism evaluation (N3-R2 C3): why low-level hooks are retained

Alternatives evaluated against the Master Specification's manual
takeover requirements (stop on relevant keyboard/mouse focus change
or manual activity during a desktop-controlled sequence) and the
privacy restrictions (no key codes, typed text, pointer coordinates
or input history may be collected or retained):

- **Raw Input (`RegisterRawInputDevices` / `WM_INPUT`)**: rejected.
  It delivers `RAWINPUT` payloads - which contain key codes and
  pointer deltas - into the process for every device event; even
  "receiving in order to ignore" puts the exact content this design
  forbids into process memory, at higher volume than the LL counter
  path, and sink mode (`RIDEV_INPUTSINK`) collects input while
  other applications are foreground. It also offers no way to prove
  continued registration from userspace, so it does not remove the
  silent-loss problem; it only enlarges the content surface.
- **WinEvent hooks only**: retained as part of the current design
  (foreground/focus) but insufficient alone: they cannot observe
  manual input inside an already-focused, already-active window,
  which is a required takeover case; dropping the LL signal would
  weaken same-window takeover detection, which is not permitted.
- **Polling (`GetAsyncKeyState`, cursor polling)**: rejected.
  It reads key-state content, is polling (prohibited by the
  established architecture for this subsystem), and gives coarser,
  racier evidence than event signals.
- **Low-level hooks with an O(1) counter (current design)**: the
  callback reads no event fields, forwards first, and cannot delay
  input beyond the chain call itself; resolution and emission occur
  on a separate bounded consumer thread.

**Residual risk, stated plainly:** Windows can remove a low-level
hook silently after a callback timeout, and no userspace predicate
- cached handles, thread liveness, pump heartbeat, repeated
re-evaluation - can positively prove the hook is still installed.
The design therefore never treats the health predicate as proof of
continuous coverage. Automation fails closed around the gap:
monitoring must be healthy (full contract, including a drained
consumer) before dispatch and again before a verified success is
recorded; any loss, pending evidence, overflow or uncertainty
after dispatch is recorded as uncertainty - never success, never
replay. Native verification must treat any observed coverage gap
against that contract as candidate failure.

## External recovery without a second computer (C6)

Two independently reviewable options; either must be in place
before any Stage B execution, and Stage A requires only the
baseline Task Manager route because no hooks are installed there:

1. **Independent session/device** (preferred when available):
   control from a separate device or session that does not traverse
   the input path under test.
2. **Dead-man watchdog** (no second computer required): before
   AETHER is launched, the operator starts a standalone, bounded
   watchdog from a separate shell, owned by no AETHER process. It
   is given (a) a hard deadline (for example 10 minutes) and (b) a
   pre-registered manifest of the exact synthetic test processes -
   full executable paths recorded from the verified test tree, with
   process IDs captured immediately after launch. If the operator
   does not explicitly disarm it before the deadline (which they
   can only do while input is healthy), it terminates ONLY the
   manifest processes whose current image path still exactly
   matches the registered path, then exits. It never matches by
   process name alone, never touches processes outside the
   manifest, never opens any storage, and is a plain, reviewable
   script the reviewer can inspect line by line beforehand. If
   input remains healthy, the operator disarms it and confirms
   normal shutdown instead. This mechanism is independent of
   AETHER's renderer, backend and input path, and requires no
   Windows security changes.

Neither option is executed as part of this candidate; both are
procedures for a future, separately approved campaign.

## Cleanup confirmation (required before reporting)

- Process inspection shows no remaining AETHER processes.
- The read-only diagnostic tool reports no hooks, no live hook or
  consumer threads, and ``cleanup_unresolved`` false; if any cleanup
  failure or retained thread is reported, record it as a failure -
  do not clear it by launching again.
- Coverage honesty: the health contract requires installed hooks,
  live hook/consumer threads, a fresh pump heartbeat, no overflow
  and no unresolved cleanup. A low-level hook removed silently by
  Windows after a callback timeout cannot be positively detected
  from userspace; the design therefore also revalidates health and
  takeover immediately before dispatch and again before declaring
  verified success, and treats post-dispatch loss as uncertainty
  (never success, never replay). Native verification should treat
  any observed gap against that contract as a failure.
- No authorization artifact from any prior campaign was used.
- Evidence kept: candidate SHA, gate outputs, bounded diagnostics
  output, and timestamps. No input content, key codes, coordinates,
  screenshots, or databases are collected.

## Failure handling

Any input interference at any step: stop immediately using the
external recovery mechanism, preserve the evidence directory
untouched, and report. No step is retried in the same run, and no
second run occurs without independent review of the failure.

## Reporting

Report per-step pass/fail with the exact candidate SHA, the gate
outputs, and the cleanup confirmation. A failure of any step is a
failure of the candidate, not a prompt to adjust Windows settings.
