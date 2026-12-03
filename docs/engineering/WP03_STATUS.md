# WP03 Phase 4 coding workflow — current implementation status

**Decision:** Partial implementation only. This is not a Phase 4 completion report, Windows acceptance, production-readiness claim, or v1.0 sign-off. The ordinary runtime remains default-off for coding mutations and project execution.

## Capability activation matrix

| Capability | Current state | Authority / limits |
|---|---|---|
| VS Code pairing | Available by explicit trusted Electron action when the ordinary trusted composition is active; listener binds only after request | One-time 5-minute code, native confirmation, clipboard copy only by choice; memory-only session key. Not an OS sandbox. |
| Workspace context evidence | Implemented in the extension/backend bridge, explicitly user invoked and bounded | Workspace Trust, local file URI and registered-root checks; separately opted-in text; no background polling. |
| Local model proposal | Service-level implementation exists, review-only, exact persisted plan; not routed through user UI | Existing local model gateway only, no RSI/cloud fallback. Not yet an end-user coding task workflow. |
| Exact patch validation / preview | Backend contracts and patch validation implementation present | Bound to registry-issued resource, source and preview digests. Native VS Code diff is not authorization. |
| Electron approval UI for coding diffs | Not implemented | Existing approval components are not yet connected to the coding plan pathway. |
| Apply edits to editor or disk | Unavailable / default-off | No coding apply RPC or coding-specific grant; no buffer CAS or atomicity claim. Dirty buffers unsupported. Existing production mutation restrictions unchanged. |
| Test execution | Unavailable | No project child process starts. Skipped, unavailable, timed out or cancelled is not a pass. |
| Git evidence | Unavailable in companion UX | Requires explicit per-root scope and verified executable identity; no general shell or Git command RPC. |
| Undo / recovery | No coding mutation receipts exist | No replay of uncertain mutation; separate exact receipt-bound undo authorization remains a future gate. |
| Windows acceptance | Not run | Follow `WP03_WINDOWS_ACCEPTANCE.md` on a candidate-pinned disposable Windows VM. |
| Native Phase 3 effects | Disabled | No activation of native launch, UIA effects, global hooks or window activation. ADR-014/015 remain proposals. |

## Current evidence and checks

- Backend full suite: `source /tmp/aether-wp03-venv/bin/activate && pytest -o addopts= -q` — **1338 passed, 8 skipped**, exit 0, one Starlette/httpx deprecation warning. The 8 skips are not acceptance evidence.
- Backend coding static checks: Ruff clean; mypy clean for 10 source files.
- VS Code extension: four Node tests passed; private VSIX built at `apps/vscode-extension/aether-private-companion-0.1.0.vsix` (SHA-256 `fee6bd90d5f3cd70e9aff9360537e17bee1affe21cdbe333e48bdadc6aac5bca`), `npm audit` reported 0 vulnerabilities. Packaging intentionally reports no LICENSE file because the manifest is private/UNLICENSED; do not distribute until licensing is resolved. This generated artifact is ignored by Git.
- Desktop: `npm run check` passed: lint/typecheck, renderer build, 171 tests (162 passed, 9 skipped), Python child tests (8 run, 2 skipped), Electron build. Skips are not acceptance evidence.
- These checks are Linux/container checks. No Windows behavior is inferred from them.

## Blocking P0/P1/P2/P3 items

- **P0 — scope gap:** no full end-user path from coding request to trusted complete exact-diff review and approved edits. Therefore this is not the requested complete Phase 4 package.
- **P0 — execution isolation:** no enforceable Windows project-code isolation profile; test runner must remain unavailable.
- **P1 — Windows evidence:** pairing/clipboard, listener ownership, native VS Code host, workspace races and VSIX install have not been accepted on Windows.
- **P1 — edit semantics:** no independent extension buffer-and-disk compare-and-swap, safe dirty-buffer handling, exact recovery receipt, or transaction atomicity evidence.
- **P1 — repository evidence:** no explicit UI for per-root Git scope; repository evidence remains unavailable.
- **P2 — packaging/licence:** package is private and `UNLICENSED`; resolve distribution rights and inspect final manifest before external transfer.
- **P2 — lifecycle evidence:** desktop/backend/extension shutdown and invalidation require adversarial Windows process/port tests.
- **P3 — usability:** proposal goal/task, persistent exact review and cancellation/result states are not exposed in the companion/desktop surface.

## Acceptance classification

Synthetic fixture bytes and unit tests are engineering/test evidence only. No real user workspace, user source, user diagnostics, production edits, Windows run, sandbox escape test, or external distribution was used. No Phase 4 completion or operational efficacy evidence exists.
