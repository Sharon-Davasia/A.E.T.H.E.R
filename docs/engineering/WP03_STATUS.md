# WP03 Phase 4 coding workflow — implementation status

**Decision:** incomplete; no Phase 4 acceptance. No Windows campaign is authorized or run. Ordinary production coding mutation and project-code test execution remain disabled. The synthetic fixture pathway is narrowly enabled only for the canonical acceptance storage/root and fixed one-case gateway; it is not a production mutation mode. The coding test runner remains `UNAVAILABLE`. No cloud/RSI fallback or Phase 3 native effect is enabled.

## Capability matrix

| Capability | Current implementation | Evidence / hard limit |
|---|---|---|
| VS Code pairing and authenticated channel | Explicit Electron pairing, fixed loopback transport, authenticated MAC/sequence/session checks | Linux automated coverage only; target Windows listener, native modal, loopback and shutdown acceptance not run. |
| Workspace/context authority | Metadata refresh and invalidation on editor/document/workspace events; source-bearing collection remains separately granted; evidence expires/evicts | Closed-file readback only for the constrained fixture execution; no atomic VS Code buffer/disk CAS. Real VS Code host and source-consent UI are not exercised by the new integration. |
| Local coding proposal | Lazy local gateway; deterministic fixed-answer fixture gateway behind canonical fixture mode plus exact selector | Synthetic only; no Qwen3.5-4B model execution, no local model acceptance. Single active resource only. |
| Exact preview and approval | Persisted exact plan/preview; trusted Electron approval provider binds display to backend gesture and grant | Existing provider and unit coverage; new integration injects its confirmation callback and does not exercise native approval window or the `main.ts` consent/proposal IPC route. |
| Fixture edit / receipt / Undo | Backend-only writer; immediate closed-file metadata/hash check before edit; executor independently rechecks disk and post-image; coding-specific Undo plan now carries original session/workspace/resource identity and uses the verified post-image hash | Synthetic application-boundary test passed on Linux using a fake VS Code API response. No native Windows execution; no atomic filesystem CAS; no ordinary production mutation. Uncertain outcome/restart reconciliation is not demonstrated in the coding integration. |
| Multi-file coding | Schemas and planner can represent bounded dependencies, but assistant refuses more than one file and live execution is one step/one writer | Not complete: no multi-file context consent, ordered application, per-resource UX/grants, or partial-failure/Undo acceptance. |
| Git inspection | Fixed-argument, bounded, executable-identity-checked collector exists in `coding/workspace.py`; Git evidence is not wired into the current coding consent/proposal path | No explicit consent UX or end-to-end Git evidence test for WP03; arbitrary Git/shell RPC remains absent. |
| Isolation provider / runner | Exact manifest with Windows alias/case/NFC checks; typed profiles; provider-activation evidence verified by a trusted-composition interface; bounded run/cancel/cleanup; append-only lifecycle/result/cleanup test store; restart marks nonterminal runs cleanup-uncertain | No trusted production issuer/verifier, app-store migration, AppContainer/Hyper-V provider, native harness or composition wiring. The standalone runner receipt store refuses Windows until explicit Windows ACL/path verification and integration with the protected application persistence schema are complete. Provider self-reported `verified_native` is ignored/removed as authority. Runner remains `UNAVAILABLE`; project code is not run. |
| AppContainer candidate | Proposed design and threat model in `ADR-WP03-APPContainer-Isolation.md`; read-only API-export/host probe at `tools/windows/appcontainer-capability-probe.ps1` | Neither compiled nor run on Windows. Export availability does not prove AppContainer ACL, network, broker, child containment or cleanup security. LPAC remains an investigation item. |
| Cancellation / uncertain outcome | Model runtime retries startup with bounded backoff; proposal timeout cancels its backend future; existing generic edit journal/reconciler exists | No end-to-end Electron-to-backend-to-model cancellation UI/protocol; coding uncertain-outcome reconciliation is not accepted. Do not blind-replay. |
| Native acceptance campaigns | Procedures split into read-only pairing/context/preview, disposable fixture mutation, AppContainer, real Qwen model, and pinned bug corpus | None authorized or run. Owner-reported Windows Home preflight is recorded in `WP03_WINDOWS_ACCEPTANCE.md`; no Pro/VM/admin/security-control changes are assumed. |

## Windows Home and release gate

Owner-reported target is Windows 11 Home Single Language x64 build 26300. Hypervisor presence makes negative virtualization processor flags inconclusive; Hyper-V management and Windows Sandbox are not assumed. Do not request BIOS/boot changes, disabling VBS/Memory Integrity, or admin rights. AppContainer is only a candidate. Its profile SID, ACLs, network/loopback, brokers, child containment, quotas, trusted runtime and cleanup require target-build native security review. A successful read-only probe cannot activate the runner.

The owner supplied no authorization to run any of the five campaigns. See the five-campaign procedures in `WP03_WINDOWS_ACCEPTANCE.md` and architecture/gates in `WP03_RUNNER_ISOLATION.md` and `ADR-WP03-APPContainer-Isolation.md`.

## Linux verification snapshot (2026-12-03)

- Backend full suite: exit 0; 1,367 collected, 1,359 passed, 8 skipped. Skips: optional model integration (1), Windows reparse/junction tests (3), native Windows ACL tests (2), Windows access-denial semantics (1), and optional wheel packaging (1). Starlette/httpx deprecation warning only.
- Focused runner/planner/undo suite: exit 0; 29 passed. Ruff check passed; changed-file format check passed (4 files); targeted mypy passed (3 changed modules).
- Desktop `npm run check`: exit 0. Renderer/Electron lint, typecheck, renderer build and Electron build passed; Node suite 178 tests (177 passed, 1 skipped); Python child suite 8 tests (6 passed, 2 skipped because its AETHER-importable interpreter was unavailable).
- VS Code extension `npm test`: exit 0; 5 passed, 0 skipped.
- Repo-wide backend mypy: exit 1 with seven existing errors in `core/resources/registry.py:269,401`, `core/fs/executor.py:167,385`, `core/edits/executor.py:402`, `core/composition.py:147`, and `core/apps/composition.py:1212`. These are not represented as changed-file type-check successes.
- The CRLF/no-final-newline fixture remained unchanged: SHA-256 `8a9294a311aa6391a4469a89d024b5656eff378c0d8eab285504f5008950fbf3` matches HEAD.

## Current verification (Linux/container only)

- Backend full `pytest -q -ra`: exit 0; 1,367 collected, 8 skipped, 0 failures (1,359 passed). Skips: one optional real-model integration (not enabled); three Windows junction cases; two native Windows ACL cases; one Windows access-denial semantics case; and one wheel packaging check (Hatchling absent). These are not passes. One Starlette/httpx deprecation warning.
- Backend Ruff: `ruff check aether tests` exit 0. Changed-file Ruff format check exit 0. Broad formatter check is intentionally not asserted because the CRLF no-final-newline fixture is test evidence and must not be normalized.
- Targeted mypy for changed runner, planner and live-bridge sources: exit 0. Repo-wide `mypy aether`: exit 1 with seven errors in unchanged code: `core/resources/registry.py:269,401`, `core/fs/executor.py:167,385`, `core/edits/executor.py:402`, `core/composition.py:147` (`no-any-return`) and `core/apps/composition.py:1212` (`unused-ignore`). These are existing debt outside this change; no claim of repo-wide mypy success.
- Desktop `npm run check`: exit 0; 177 passed, 1 skipped in Node suite; desktop Python child suite 8 ran, 6 passed, 2 skipped; lint, both TypeScript checks, renderer build and Electron build passed. The coding fixture integration test is included in the Node suite.
- VS Code extension `npm test`: exit 0; 5 passed, 0 skipped.
- Targeted coding undo/runner tests and desktop fixture integration passed after the latest safety changes. They remain synthetic Linux evidence only.
- `backend/tests/fixtures/coding/line_endings/crlf_no_final_newline.py` retains the same SHA-256 as the published parent.

## Blocking P0–P3 items

- **P0 — no verified native isolation:** AppContainer is not implemented or verified; no provider is selected; no project code may run. This is a release blocker, not cosmetic debt.
- **P0 — native acceptance not authorized/performed:** no Windows pairing/approval UI, fixture-mutation, AppContainer, real-model or pinned corpus campaign has passed. Windows preflight is owner-reported only.
- **P1 — real app/UI and recovery gaps:** the latest app-boundary test uses synthetic editor RPC and injected confirmation; it does not exercise native Electron consent/approval IPC. Coding uncertain-outcome recovery and end-to-end cancellation are incomplete.
- **P1 — multi-file and Git consent:** multi-file source selection, exact review, per-resource grant/order, partial-failure recovery, and scoped Git evidence consent are not complete.
- **P1 — provider persistence/authority:** runner activation evidence verifier and durable lifecycle contract exist, but trusted production issuer, protected app-store integration, OS-resource reconciliation and cleanup sign-off are absent.
- **P2 — repo-wide mypy debt:** the seven untouched-file errors above remain.
- **P3 — model and usability:** no real Qwen3.5-4B run or full user-facing progress/cancel/recovery UX has been accepted.

No ordinary production mutation, generic command RPC, unrestricted filesystem effect, cloud fallback, or Phase 3 native effect is enabled. Phase 4 remains incomplete pending the canonical Master Specification gate and all applicable native acceptance evidence.
