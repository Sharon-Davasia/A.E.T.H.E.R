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
4. A **second, independent input path** is available and tested
   before launch (e.g., a second physical mouse/keyboard or a
   remote session from another device), so control never depends on
   the input path under test.
5. Windows Task Manager is open on a reachable display, sorted to
   show AETHER/Electron/Python processes, as the external recovery
   mechanism. The operator has rehearsed ending the AETHER process
   tree with the secondary input path.
6. A hard time bound for the whole procedure (suggested: 20
   minutes), with a named operator and a named reviewer contact.
7. New bounded evidence directory for this run only; the frozen
   campaign directory is preserved untouched.

## Procedure (bounded, stop-at-first-anomaly)

1. **Baseline input check (no AETHER running).** Confirm normal
   mouse/keyboard behavior for 60 seconds, including clicking,
   typing in a neutral application, and window switching.
2. **Launch, no opt-in.** Start the candidate under the standing
   restrictions. Confirm: observation off, capabilities off, no
   fixture interaction prepared. Repeat the 60-second input check.
   Any input anomaly: stop the procedure, use Task Manager via the
   secondary input path, preserve logs, do not retry.
3. **Metadata opt-in only.** Opt in to metadata observation. This
   step must not install low-level input hooks. Repeat the input
   check for 120 seconds across at least two applications,
   including typing, clicking, dragging, and foreground switching.
   Any cursor freeze, lost input, or injected input: abort via
   Task Manager; the run is a failure and ends the procedure.
4. **Opt-out.** Pause/opt out of observation; confirm collection
   state reports off and input remains normal for 60 seconds.
5. **Operation-scoped monitoring (only if a future approval
   explicitly authorizes a fixture operation).** Prepare exactly one
   approved fixture interaction against the preserved fixture.
   Monitoring may exist only inside that operation's execution.
   During it, deliberately move the mouse and type in the fixture
   window: automation must stop (manual takeover) while the
   physical input itself remains fully effective. After the
   operation ends (any outcome), monitoring must be gone: confirm
   via the backend diagnostics that no activity hooks remain
   installed and no activity thread is alive, then repeat the
   60-second input check.
6. **Shutdown.** Close AETHER normally. Confirm no `electron`,
   `python`, `pythonw`, or fixture processes remain (Task Manager /
   process listing). Confirm input normality once more.

## Cleanup confirmation (required before reporting)

- Process inspection shows no remaining AETHER processes.
- Activity diagnostics (bounded, content-free) report stage `idle`,
  no live hook thread, and zero cleanup failures; if any cleanup
  failure or a retained hook thread is reported, record it as a
  failure — do not clear it by launching again.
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
