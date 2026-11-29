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

Semantics, all executable and regression-tested against fakes:

1. The supervisor writes `<run>.armed` FIRST. The procedure does
   not proceed until that file exists - it is the arming proof.
2. It then launches the runtime root and retains its process
   handle for the whole run. Identity (PID + process creation
   FILETIME + full image path) is read through that handle.
3. It polls the process tree and attaches children created after
   launch, opening and retaining a verified handle per child.
4. Disarm by creating `<run>.disarm` (any shell) while input is
   healthy: the supervisor exits 0 without terminating anything.
5. If the deadline (finite, positive, at most 14400 s) passes
   undisposed, it fires: identity is re-read through the SAME
   retained handle immediately before `TerminateProcess` on that
   handle, children before parents. PID reuse between verification
   and termination cannot redirect termination - a handle pins its
   process object, and a re-verification mismatch refuses
   termination for that process.
6. Unknown or inaccessible identity/state is never a confirmed
   exit. Failed termination, a refused identity, an unknown tree
   member, or any process not confirmed gone makes the outcome
   `fired_unconfirmed` and the exit code nonzero. Exit 0 is
   reserved for `disarmed`, `completed` (all handles confirm
   exit), and `fired_confirmed`.

A Windows Job Object supervisor was evaluated and NOT chosen:
assigning an Electron/Chromium tree (which creates its own job
objects and breakaway children) to an external job cannot be
verified compatible from non-native evidence, and a failed or
escaped assignment would silently defeat containment. The
retained-handle design needs no job assignment, no administrator
privileges, and no security changes; its residual limit is
polling-based child discovery, mitigated by a final discovery
sweep at fire time and by reporting any unknown remainder as
unconfirmed failure. Nothing is ever terminated by process name
or path alone. The manifest `verify` mode remains available as a
non-effectful targeting check; it is not the arming path.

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
7. **Shutdown and cleanup:** close AETHER normally, then disarm
   the supervisor by creating `<run>.disarm`; its exit code must
   be 0. Cleanup is shown as confirmed only when no hook or
   consumer thread is alive and cleanup is not unresolved -
   otherwise it reads unresolved/unknown, never confirmed.

Any input anomaly at any step: stop immediately (watchdog deadline
is the backstop), preserve the evidence directory, report, and do
not retry in the same run.

## Stage B — explicit unresolved acceptance blockers

Stage A success closes none of these. They remain blockers for any
future Stage B decision:

- Consumer-in-flight activity can remain unresolved while
  `healthy()` returns true.
- Input counters may contain activity not yet enqueued or
  acknowledged by the consumer.
- Native signals may be rejected during the monitor
  startup-generation binding interval.
- Silent low-level hook removal remains undetectable by the
  existing health predicate.
- Repeated health checks cannot establish coverage that the
  underlying mechanism cannot observe.

Stage B additionally retains the previously defined fixture-
operation procedure (operation-scoped monitoring, manual takeover
verification, final post-verification recheck, and cleanup
confirmation through the same trusted diagnostic summary).

## Scope honesty

Arena Linux/fake tests prove the profile's enforcement logic, the
watchdog's targeting logic, and the diagnostic parsing - not
native input transparency. The precise mechanism of the b89ce6d
mouse freeze remains unconfirmed. No owner's archived campaign
database is opened by any part of this procedure.

