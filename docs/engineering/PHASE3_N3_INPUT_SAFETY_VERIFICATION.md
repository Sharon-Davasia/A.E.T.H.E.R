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
Evidence must be read AFTER opt-in from the live state; a startup
record is not evidence of the opted-in runtime.

## External recovery (armed before the runtime starts)

Use the executable watchdog in `tools/windows_input_safety_watchdog.py`:

1. Before launching anything synthetic, review the watchdog source
   and prepare its manifest from the verified synthetic tree.
2. Start the backend/fixture processes exactly as the campaign
   prescribes; immediately record each process's PID, full image
   path, and creation token (the identity the watchdog matches on).
3. Non-effectful check:
   `python tools/windows_input_safety_watchdog.py verify --manifest <manifest>`
   must list exactly the synthetic processes.
4. Arm it from a separate shell, owned by no AETHER process:
   `python tools/windows_input_safety_watchdog.py run --manifest <manifest> --deadline-seconds 600 --disarm-file <disarm-file>`
5. When the run ends healthily, disarm by creating the disarm
   file. If the deadline passes undisposed, the watchdog fires on
   the verified instances only (PID + creation token + full path;
   PID reuse and unrelated processes can never match).

## Stage A procedure (bounded, stop-at-first-anomaly)

1. **Baseline:** no AETHER running. 60 seconds of normal physical
   mouse/keyboard use (click, type, drag, switch windows).
2. **Controlled startup:** arm the watchdog first, then start the
   candidate under the observation-only authorization. Confirm
   from the panel: profile reads `observation_only`, observation
   off, execution unavailable for effectful work.
3. **Default-off confirmation:** repeat the 60-second input check;
   the diagnostic summary must show input monitoring not installed.
4. **Explicit opt-in:** opt in to metadata observation. Input check
   for 120 seconds across at least two applications. Diagnostic
   summary must still show input monitoring NOT installed (no
   low-level hooks exist in Stage A at all).
5. **Permitted observation:** confirm discovered applications and
   window metadata appear (Notepad, Calculator, File Explorer,
   Windows Settings, VS Code as available), while launch/activation
   attempts are unavailable in the UI and refused.
6. **Opt-out:** pause/disable observation; confirm the panel shows
   sensors off and input stays normal for 60 seconds.
7. **Shutdown and cleanup:** close AETHER, disarm the watchdog,
   and confirm via process inspection that exactly the synthetic
   process tree exited and no AETHER processes remain.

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

