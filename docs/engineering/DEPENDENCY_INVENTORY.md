# Dependency and Licence Inventory (Phase 1)

**Status:** Development inventory; verify exact released versions and binaries before distribution.
**Public-distribution project licence:** **PENDING user decision** (no `LICENSE` file).

## Current Python runtime dependencies

| Component | Role | Licence / attention |
|---|---|---|
| Python 3.12 (target) | Runtime | PSF; supported-version policy `>=3.11` |
| FastAPI | Authenticated local backend API | MIT; verify exact lockfile version |
| Uvicorn | ASGI server | BSD; developer launcher binds 127.0.0.1 |
| Pydantic v2 | Typed requests, decisions and manifest validation | MIT |
| Structlog | Structured diagnostics | Apache-2.0; prompts/responses are not logged |
| HTTPX | Async local llama.cpp transport | BSD; `trust_env=False`, numeric loopback-only URL |
| cryptography | AES-256-GCM for the Phase 2 Undo Vault (`core/vault/undo_vault.py`) | Apache-2.0 OR BSD-3-Clause; OpenSSL-backed. Used **only** for snapshot encryption at rest. It never authorizes an action, and no key material is logged or stored in the task database. |

## Development and benchmark extras

| Component | Role | Licence / attention |
|---|---|---|
| pytest | Unit and API tests | MIT |
| pytest-asyncio | Deterministic async unit tests | Apache-2.0 |
| Ruff | Lint/format | MIT |
| mypy | Strict type checks | MIT |
| psutil (benchmark extra) | Optional model-process RSS samples | BSD; not used to authorize actions |
| uv | Dependency manager | Apache-2.0/MIT |

Exact Python package versions are pinned in `backend/uv.lock`. CI remains manual-only.

## Model/runtime candidates — not yet verified or installed

| Component | Role | Status / required evidence |
|---|---|---|
| `ggml-org/Qwen3.5-4B-GGUF`, `Qwen3.5-4B-Q4_K_M.gguf` | Preferred user-identified local text model candidate | **Pending independent verification:** immutable repo revision, exact artifact/hash/size, architecture/quantisation, chat template, text capability, projector requirements and exact licence. No download. |
| llama.cpp Windows CUDA build | Local inference process | Upstream server protocol inspected; exact immutable release/build and CUDA compatibility with candidate GGUF **pending**. No binary downloaded. |
| NVIDIA CUDA driver/runtime | Target GPU inference | Laptop version and compatibility unverified until Windows acceptance. |

The master spec states the upstream Qwen checkpoint is Apache-2.0. That is not treated as verification of the specific candidate repository, conversion or redistribution rights. Do not distribute the GGUF until its exact license/terms are checked.

## Later-phase components (not in Phase 1)

| Component | Role | Licence / attention |
|---|---|---|
| Electron/React/Vite | Desktop trusted review surface | In use (Phase 2B Stage 3+). The Electron main process is the trusted UI boundary; the renderer is untrusted and has no Node integration. Audit release notices before distribution. |
| Gemma 4 E4B | Possible model challenger | Deferred; exact checkpoint terms and benchmark review |
| pywin32 312 | Windows Win32/Shell COM (Phase 3) | **Added** (foundation-closeout batch): `pywin32>=312,<313; sys_platform == 'win32'`, PSF licence, no transitives, locked in `backend/uv.lock`. Used only by the disabled-by-default native AppsFolder discovery route. Not installed/exercised on Linux; no native evidence claimed. |
| pywinauto 0.6.9 | Windows UIA (Phase 3 CP4) | **Added at CP4**: verified BSD 3-clause; transitives pywin32+comtypes+six (win32 markers); locked in `backend/uv.lock`. Windows-only; not installed/exercised on Linux; no native evidence claimed. See `PHASE3_DEPENDENCY_REPORT.md`. |
| RapidFuzz >=3.14,<4.0 (3.14.6 checked) | Phase 3 alias fuzzy ranking | **In use (CP2)**, platform-independent, MIT; no default transitives. Real ranking exercised in tests. |
| Playwright, Office/PDF tools | App integrations | Deferred |
| SQLite (stdlib `sqlite3`) | Phase 2 task/plan/grant/receipt persistence | Schema **v2 active** since PR #36 (`ACTIVE_SCHEMA_VERSION=2`). No schema v3 exists or is approved (Phase 3 CP2 uses in-memory registry + in-memory FTS5). |
| Groq/RSI providers | Remote inference | Prohibited in Phase 1; no integration or fallback |

## Supply-chain controls

- Locked Python packages; no model/runtime auto-download code.
- Model files are outside Git, declared in a manifest and checked by exact file inventory, size and streaming SHA-256 before process launch.
- Runtime receives a generated API key through its child environment, not command-line arguments; no proxy or HF credentials are inherited.
- No real model, CUDA binary, cloud provider SDK or personal data is included in the sandbox tests.
- Automated secret scanner remains pending; manual review only.

## Known advisories (WP03 CP13)

`npm audit` in `apps/desktop` reports **one critical** advisory:

| Package | Severity | Reachable from | Shipped? |
|---|---|---|---|
| `cross-spawn` 7.0.6 | critical (GHSA-ghv9-86vm-4v8m, GHSA-m6qr-m48x-3xhh) | `eslint` 10.15.0 | **No** — development-only |

Both advisories are Windows command/argument injection when spawning batch
files. The package enters the tree only through the linter, so it is absent
from the built Electron application: `npm run check` produces
`dist-electron/` from `tsc` and Vite output, and `cross-spawn` is not a
runtime dependency of either. It also cannot be reached from AETHER's own
code path, which never spawns a shell for project content.

This is recorded rather than fixed because `npm audit fix` would rewrite the
lockfile and change a reviewed dev dependency during an acceptance-blocked
checkpoint. The correct time to take it is a dependency-review change with its
own verification run. It is **not** a release blocker, and it is also not
nothing: a Windows developer running the linter is on an affected version of a
package whose advisory is specifically about Windows.
