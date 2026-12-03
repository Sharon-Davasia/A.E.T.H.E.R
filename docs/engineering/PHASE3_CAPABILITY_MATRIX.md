# Phase 3 — Capability delivery matrix (WP02-D)

Status: assessment only. It changes no behavior. Stage A stays
observation-only. No capability below is enabled by this document.

Basis: `docs/architecture/MASTER_SPEC.md` (application control: prefer a
supported application API, then a native interface, then UI Automation, and
never a blind coordinate click). The current code: `core/apps/launcher.py`,
`activation.py`, `ui_executor.py`, `composition.py` (`_effectful_gate`),
`channel/phase3_bridge.py` (`_effectful_allowed`), `adapters/windows/native_activity.py`
(`supports_effectful_operations`), and the N3 input-safety verification.

Ordering rule applied: dedicated API or adapter first, read-only UIA second,
UIA invoke only where it needs no synthetic input, coordinate or input
synthesis never.

## Matrix

| Capability | Class | Spec path | Global low-level hook needed? | Stage A | Prerequisites | Residual risks | Native acceptance before any enablement |
|---|---|---|---|---|---|---|---|
| `app.discover`, `app.resolve`, `app.inspect` | Read-only catalogue | Start Menu, AppsFolder, uninstall, known paths | No | Not changed by WP02; discovery never confers launch authority | Strict AUMID grammar (WP02-B); registration uniqueness | Stale entries; display-name ambiguity; strict AUMID grammar drops padded or malformed values by design | Confirm Notepad and Calculator registrations resolve exactly; no padded values in the real AppsFolder |
| `window.inspect` (identity attribution) | Read-only observation | WinEvent metadata plus verified process identity | No (WinEvent, not input hooks) | Available under explicit opt-in | Exact method-scoped identity; generation, privacy, process and window recheck (WP02-B) | PID reuse window; UWP and elevated windows; UNKNOWN for anything unverifiable | V1 in `PHASE3_STAGE_A_VERIFICATION.md`; stale-attribution regressions |
| `uia.inspect_snapshot`, `uia.inspect_element` | Read-only UIA | UI Automation tree, metadata only | No | Available (allowlisted) | Metadata-only privacy; per-window snapshot; transient references | Incomplete accessibility trees; custom-rendered canvases; no universal coverage claim | V2 |
| `app.launch` | Effectful | Shell activation or approved executable; verify identity and postcondition | No | **Disabled** | Effectful support (verifiable input coverage), profile grant, durable confirmation, postcondition check | Process starts but intended window is not identified; single-instance and UWP multi-window apps; elevated apps | Launch Notepad (exe) and Calculator (AUMID) under an owner-approved Stage B decision; verify process and window identity; stop on ambiguity |
| `window.activate` | Effectful | Foreground activation with focus verification | No, but current gate requires input coverage | **Disabled** | Effectful support; focus lock; post-activation identity check | Foreground-lock refusal; focus stolen; wrong window raised | Activation test on Notepad and Calculator with foreground verification; no focus theft |
| `uia.invoke_fixture` | Effectful | UIA Invoke pattern on a fixture-only control | Current gate requires input coverage, which depends on hooks | **Disabled** | Effectful support; fixture-only element resolution; re-resolution before invoke | Stale element references; hook-dependent coverage | Only a non-hook design could enable this. See the open item below |
| Global low-level keyboard and mouse hooks (`WH_KEYBOARD_LL`, `WH_MOUSE_LL`) | Input monitoring | Used for takeover and input coverage | Yes | **Never installed in Stage A**; Stage B disabled | Independently verifiable coverage (not available) | Cannot prove coverage; the b89ce6d mouse freeze is unexplained; input latency | Not rewritten in WP02. Remains blocked |
| Synthetic input (`SendInput`, coordinate clicks, keystrokes) | Effectful | Not spec-compliant as a default path | No | **Disabled, no plan** | Not applicable | Violates "no blind coordinate click"; no transparency guarantee | Not in scope |
| Screen capture and vision-based GUI automation | Content capture | Spec fallback only, with local multimodal support and approval | No | **Disabled** | Vision result cannot bypass approval; content-capture privacy | Captures sensitive content; not default | Not in scope |
| Clipboard reads | Content capture | Not in scope | No | **Disabled** | Sensitivity classification | Sensitive data | Not in scope |
| Dedicated app adapters (VS Code CLI, Office COM, Explorer Shell folder view) | Effectful or read-only | Spec-preferred for their apps | No | Not part of Phase 3 native | Per-app ADR, adapter contract, capability tests | Per-app behavior differs | Future per-app work; not enabled by WP02 |

## Open item (not implemented here)

`uia.invoke_fixture` could meet the spec without a global hook if
takeover detection were redesigned around UIA events and foreground
verification, with no synthetic input. That would be a new design, decided
through an ADR. WP02 does not perform it and does not rewrite the hook
mechanism.

## Priority of delivery

1. Keep read-only identity and UIA metadata observation under opt-in (done in WP02).
2. Keep all effectful capabilities refused at the backend boundary (done in WP02; see `_effectful_allowed` and the composition gate).
3. Future native acceptance for `app.launch`, then `window.activate`, each with its own owner decision. No effectful capability is enabled by WP02.
