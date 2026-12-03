# WP03 Phase 4 coding workflow — current implementation status

**Decision:** partial implementation only. This is not Phase 4 completion, Windows acceptance, production readiness, or v1.0 sign-off. Ordinary production coding mutation and project test execution remain disabled. The implementation does not invoke cloud providers or RSI. Fake-gateway test evidence is not real-model acceptance.

## Capability activation matrix

| Capability | Current state | Authority / limits |
|---|---|---|
| VS Code pairing | Available by explicit trusted Electron action when ordinary trusted composition is active; listener starts only on request | One-time 5-minute code, native confirmation, clipboard copy only by choice; memory-only session key. Not an OS sandbox. |
| Workspace context evidence | Extension/backend bridge supports metadata observation and backend-originated collection | Source and diagnostics have distinct explicit scope flags. Backend grant binds current observation identity (session/workspace, registered resource, exact editor URI, version, buffer/disk hashes and revision), expires, and is consumed once. This is partial race hardening, not proof of VS Code atomicity. |
| Local model proposal | Desktop coding-goal path invokes a lazy local gateway and persists a review-only exact plan | No cloud/RSI fallback. No verified real Qwen3.5-4B acceptance. Synthetic tests identify the fake gateway explicitly. |
| Exact proposal / preview | The operational slice supports one clean active resource and transfers its exact post-image to an existing persisted plan | The model contract is bounded to 16 change records but the current service refuses any proposal with more than one. This is not multi-file support. Hash/revalidation and preview checks remain subject to adversarial acceptance. |
| Electron coding-goal consent and preview | Coding goal, scoped native consent, and exact persisted diff display are wired into the desktop workflow | Proposal is explicitly preview-only; execution approval is blocked at both renderer and main-process provider boundary. Reuses existing workflow state but does not authorize mutation. Full UX/race/cancellation acceptance is incomplete. Authenticated transport is not approval. |
| Apply edits | Production coding mutation remains disabled | One synthetic-only composition test uses a temporary fixture and test-scoped composition to exercise the existing trusted apply/receipt/undo path. VS Code public APIs do not provide an atomic buffer-and-disk compare-and-swap; no such guarantee is claimed. Dirty editor content is refused. |
| Test execution | Unavailable; `TestRunner` never starts a child | No project code runs through the application. `UNAVAILABLE`, skipped, timeout or cancellation is not a pass. See `WP03_RUNNER_ISOLATION.md`. |
| Git evidence | Contract fields exist; no Git collection is wired to this path | No Git command, executable, or project-controlled invocation runs. |
| Undo / recovery | Existing trusted receipt and undo machinery is exercised in the same synthetic-only composition test | No production coding edit is enabled. Undo is a separate plan and trusted gesture. Failure/uncertain-outcome recovery remains incomplete. |
| Windows acceptance | Not run | Follow `WP03_WINDOWS_ACCEPTANCE.md` on a candidate-pinned disposable Windows VM. |
| Native Phase 3 effects | Disabled | No native launch, UIA effects, global hooks or window activation. ADR-014/015 remain proposals. |

## Current evidence and checks

Linux/container results for this working tree (not Windows acceptance):

- Backend: `source /tmp/aether-wp03-venv/bin/activate && ruff check aether tests && mypy aether/channel/service.py aether/channel/coding_runtime.py aether/coding && pytest -ra` — exit 0; Ruff clean; mypy **11 source files, no issues**; **1345 passed, 8 skipped** in the full suite. Skips: optional real-model integration (1), Windows junction/reparse cases (3), native Windows ACL checks (2), Windows access-denial semantics (1), and wheel packaging because hatchling is absent (1). These skips are not passes. One Starlette/httpx deprecation warning.
- Backend formatter: changed Python implementation/test files were formatted. A broad `ruff format --check aether tests` also reports the existing CRLF preservation fixture as needing formatting; do not normalize that fixture because its byte format is test evidence. No claim that this broad format-check passed.
- Synthetic coding composition: `pytest -q tests/test_coding_vertical_slice.py` — exit 0; **1 passed**. It drives a named fake gateway through context grant, persisted exact preview, existing trusted gesture/apply, durable receipt, and a separately planned/approved undo, on a temporary synthetic root with test-scoped storage. It does not establish production enablement, arbitrary project execution, Windows semantics, or model efficacy.
- Desktop: `AETHER_DEV_PYTHON=/tmp/aether-wp03-venv/bin/python npm run check` — exit 0; ESLint, both TypeScript projects, renderer build, **175 passed, 0 skipped**, Python child suite **8 passed, 0 skipped**, and Electron build. This includes interop and live service integration; it is Linux only.
- VS Code extension: `npm test` — exit 0; TypeScript compile and **5 passed, 0 skipped** after observation revision/digest validation changes. No native VS Code host was run.
- `git diff --check` passed. No full branch-specific WP03 acceptance suite for all 14 user-listed cases has been implemented or run. Linux checks do not establish Windows behavior, a verified isolation boundary, or operational efficacy.

## Blocking P0/P1/P2/P3 items

- **P0 — end-to-end acceptance gap:** the coding-goal path is partial. All 14 requested application-composition cases, adversarial consent races, review/rejection semantics, failure/reconciliation receipts, recovery, and restrictions remain to be completed and verified.
- **P0 — execution isolation:** no enforceable Windows project-code isolation profile exists. Keep the runner unavailable; no arbitrary project-controlled code is run.
- **P0 — production mutation:** keep ordinary production mutation disabled. Synthetic test-only use of the existing trusted mutation stack is not production authorization. Native resource/editor/buffer/disk/effect revalidation and fail-closed asynchronous race coverage remain incomplete.
- **P1 — multi-file proposals:** schema is bounded but runtime supports only one resource. Per-resource authorization/dependencies, exact multi-file review, encoding/line-ending/BOM/EOF preservation and partial-failure recovery need work.
- **P1 — Windows evidence:** pairing, clipboard, listener ownership, native VS Code/Electron behavior, workspace races, packaging and recovery have not been accepted on Windows.
- **P1 — test runner candidate:** architecture and native prerequisites are documented in `WP03_RUNNER_ISOLATION.md`, but no implementation or native proof exists.
- **P1 — Git/source/diagnostics:** Git evidence selection and full diagnostics/source UX remain incomplete; consent UI and backend scope changes need broader adversarial tests.
- **P2 — packaging/licence:** the extension is private and `UNLICENSED`; resolve distribution rights before transfer.
- **P2 — lifecycle:** desktop/backend/extension shutdown, invalidation and recovery need adversarial Windows tests.
- **P3 — usability:** complete proposal progress, cancellation, rejection, stale-state, failure and receipt UX is not accepted.

## Acceptance classification

The composition test writes only to a fresh synthetic temporary fixture using test-scoped storage and deliberately exercises the trusted writer; it is not an ordinary production run. No real user workspace, user source/diagnostics, real local model, production edit, arbitrary project test, Windows run, sandbox escape test, or external distribution was used. Phase 4 remains incomplete pending the Master Specification and all required native acceptance gates.
