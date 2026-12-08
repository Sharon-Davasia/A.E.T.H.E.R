# Dependency and Licence Inventory (Phase 1)

**Status:** Development inventory; verify exact released versions and binaries before distribution.
**Public-distribution project licence:** **PENDING user decision** (no `LICENSE` file).

## Phase 5 voice/ambient additions (see PHASE5_VOICE_AMBIENT_ACCEPTANCE.md §7 for the full review)

| Component | Role | Licence / attention |
|---|---|---|
| openWakeWord (code) | Wake-word adapter | Apache-2.0; usable |
| openWakeWord (trained weights) | Wake-word models | Non-commercial/share-alike upstream terms: **not distributed, not committed**; final runtime choice deferred to owner |
| whisper.cpp (runtime) | Local STT subprocess | MIT; bounded subprocess, verified assets only |
| Whisper model weights | STT model | MIT per model card; provisioned locally, never committed |
| Kokoro-82M (runtime + model + voices) | Primary TTS | Apache-2.0 per upstream; verify exact files at provisioning |
| Piper TTS | Fallback TTS | AGPL-3.0/GPL-3.0 copyleft: local, unshipped fallback only; no fork vendored |
| Silero VAD | Voice activity detection | MIT per upstream; not committed |
| sounddevice (optional extra) | Real microphone capture | MIT; synthetic capture used in tests |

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

## Dependency security (WP03 CP14)

`npm audit` in `apps/desktop` reports **0 vulnerabilities** as of CP14.

### What was fixed, and how

`cross-spawn` 7.0.6 was the single critical finding (GHSA-ghv9-86vm-4v8m /
CVE-2026-137199, GHSA-m6qr-m48x-3xhh / CVE-2026-137198: Windows command and
argument injection when spawning batch files). The patched 7.x release is
7.1.0.

The update is a **package.json `overrides` entry**, not a dependency and not
`npm audit fix --force`:

```json
"overrides": { "cross-spawn": "7.1.0" }
```

Why an override rather than something else:

| Option | Rejected because |
| --- | --- |
| Add `cross-spawn` to `dependencies` | It is a build tool. Putting it in runtime dependencies would ship a linter transient in the packaged app to satisfy a lockfile. |
| `npm audit fix --force` | Rewrites unrelated transitive ranges and can move major versions; explicitly out of scope for a reviewed supply-chain change. |
| Bump `eslint` | `eslint@10.15.0` already declares `^7.0.6`, so 7.1.0 is compatible; a major lint upgrade would need its own review and is not needed to fix this. |
| Leave it (dev-only) | The next campaign runs the development toolchain **on Windows**, which is precisely the platform the advisories target. "Dev-only" is not "unreachable" for this project. |

### Verified identity

| Item | Value |
| --- | --- |
| Installed version | `cross-spawn@7.1.0` |
| Resolved | `https://registry.npmjs.org/cross-spawn/-/cross-spawn-7.1.0.tgz` |
| Integrity | `sha512-/PHUIV1x/hZLpJN8KmyV2aYkT8pll4RjQ59TmhwkL/9B4HdOtlBQ2pos6iB2cfVRzpGHk3HXlRa8sdVYrPjIYw==` |
| Lockfile `dev` flag | `true` (unchanged: still only reachable through `eslint`) |
| `npm audit` | **0 vulnerabilities** |
| Dependency tree | `eslint@10.15.0 -> cross-spawn@7.1.0 overridden` |
| Clean-install reproducibility | `npm ci` reproduces 7.1.0 from the lockfile |
| Diff scope | one package (7.0.6 -> 7.1.0) in `package-lock.json`, one `overrides` key in `package.json` |

### Shipped inventory

`cross-spawn` does **not** appear in `dist-electron/` or `dist/`. The generated
`dist-electron/package.json` declares no `dependencies`, so the packaged
application carries no Node dependency tree at all. The override changes what
developers install, not what users run.

### Verification run

`npm run check` after the change: lint, both TypeScript projects, 185 Node
tests (184 pass, 1 skip - the pinned-3.12.10 prerequisite), 8 Python child
tests, and the electron build all pass.
