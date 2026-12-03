# Phase 3 — Stage A native verification procedure (WP02-C)

Status: **prepared, not executed.** This is an owner-side Windows checklist.
It does not authorize Stage B, native activation, or any effectful operation.
Run it only with the exact reviewed commit and an observation-only
authorization artifact, following the controlled startup, watchdog, and
cleanup procedure in `PHASE3_N3_INPUT_SAFETY_VERIFICATION.md` (Stage A
procedure, steps 2–7). Those steps are not repeated here.

## Ground rules

- Use only the trusted, authenticated channel the desktop already uses.
  Do not enable debug endpoints, do not bypass IPC security, and do not read
  or reuse credentials outside that channel.
- Use only the synthetic schema-v3 database and the separate synthetic
  workspace. Do not open any archived campaign database.
- Stop at the first anomaly (unexpected input, identity mismatch, unresolved
  cleanup). Preserve the evidence directory and report. Do not retry in the
  same run.
- Notepad and Calculator are started by the owner, not by AETHER. Stage A
  grants no launch capability.

## Checks

| ID | Check | Procedure | Pass criteria | Stop if |
|----|-------|-----------|---------------|---------|
| V1 | Notepad and Calculator identity attribution | Start Notepad (`notepad.exe`) and Calculator (AUMID `Microsoft.WindowsCalculator_8wekyb3d8bbwe!App`) before opting in. Opt in to metadata observation. Bring each window to the foreground in turn. | Notepad attributes by exact approved executable path. Calculator attributes by exact AppsFolder AUMID with live package evidence. Each attribution method matches its own registration. | Any basename-only match, a path/AUMID mismatch, or an attributed identity for an app not in the artifact's authorized set. Record "not applicable" if an app is absent from the artifact. Do not widen the set. |
| V2 | Metadata-only UIA inspection | With Notepad and Calculator in the foreground, request `uia.inspect_snapshot` and `uia.inspect_element` through the trusted channel. | Response contains role, name, automation id, and bounds only. Element references are transient. No control value or typed text appears. | Any text value or document content in the response, or any action dispatched. |
| V3 | Direct authenticated backend rejection of effectful preparations | Through the trusted channel, send `prepare_launch`, `prepare_activation`, `prepare_fixture_interaction`, `preview_operation` (`app.launch`, `window.activate`), and `approve_fixture_interaction` (unsigned payload). | Each returns `status: unavailable` with reason `capability_not_authorized` or `effectful_prerequisites_unavailable`. No task, nonce, or gesture is created. The Notepad and Calculator windows are not touched. | Any `ready` status, any nonce, any change to a window, or any adapter activity. |
| V4 | Input transparency and opt-out | Repeat the 60-second input check at default-off, then during opt-in across Notepad and Calculator (120 seconds). Then pause or disable observation and check for 60 seconds. | Diagnostics show input monitoring NOT installed at every step. Keyboard and mouse behave normally. After opt-out, the panel shows sensors off. | Any input lag, dropped or duplicated input, or any input monitoring reported as installed. |
| V5 | Confirmed runtime shutdown | Close AETHER normally, wait for the runtime tree to exit, then create `<run>.disarm` (Stage A procedure, step 7). | Supervisor reports root exit confirmed, zero Job Object members, and monitoring cleanup confirmed (no hook or consumer thread alive). | Cleanup reads unresolved or unknown, a member remains active, or the supervisor returns nonzero. |

## Evidence to record

For each check: exact commit, artifact identifier, timestamps, the
diagnostic summary, and the pass or stop result. Keep screenshots out of the
repository. Store evidence in the run directory only.

## Not covered by this procedure

- Stage B. The low-level input hook path stays disabled and unrun.
- Any launch, window activation, or fixture interaction. These are refused
  by V3 and remain disabled.
- Arena Linux or fake-platform tests. They do not verify native Win32 behavior,
  input transparency, or Job Object accounting.
