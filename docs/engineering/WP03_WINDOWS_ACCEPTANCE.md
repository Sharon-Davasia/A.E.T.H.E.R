# WP03 Windows acceptance campaigns — NOT AUTHORIZED / NOT RUN

**Status:** No Windows acceptance campaign is authorized or claimed. The owner supplied a read-only preflight for Windows 11 Home Single Language x64, version 10.0.26300/build 26300, Acer Nitro AN5P16-73G2, Core i7-14650HX, RTX 4050 6 GB, 15.73 GB RAM (6.55 GB available at inspection), and C:/D: free space of 319.76/250.72 GB. `HypervisorPresent=True`; firmware virtualization, SLAT and VM monitor flags were false but are inconclusive while an active hypervisor is present. VirtualMachinePlatform and HypervisorPlatform were reported InstallState 2; `Get-VM` unavailable; HvHost running; vmms/vmcompute not returned. Do not assume Pro, admin, Hyper-V management, Windows Sandbox, a disposable VM, or permission to change BIOS/boot/VBS/Memory Integrity/security controls. Do not request disabling those controls.

This environment report is owner-provided, not independently measured by this checkout. Current branch state must be recorded for any future campaign: candidate SHA, parent, verified remote SHA, dirty/clean state, exact binaries/VSIX and package hashes. The current code has a synthetic fixture integration only; its deterministic confirmation callback is not the native Electron approval window. It does not establish Windows behavior, a real local model, AppContainer isolation, or Phase 4 acceptance.

## Campaign gates (run separately; none authorized)

### 1. Native read-only pairing, consent, context and preview

**Minimum:** target Windows build and standard-user account; official pinned Electron/VS Code versions; fresh synthetic workspace with canary-only source; no mutation route; no real credentials or personal workspace content. The owner may use the existing installation only after explicitly authorizing this read-only campaign and isolating synthetic data. No VM is assumed. Stop if an unexpected write, listener, source disclosure or privilege request occurs.

1. Confirm ordinary launch has no coding mutation/test-runner capability and no extension listener until explicit pairing. Record listener bind/address/owner and verify shutdown/disconnect cleanup.
2. Exercise actual Electron pairing, source/diagnostic consent and coding-goal confirmation windows. Decline/cancel each control; check that no grant is issued and no source is collected. Verify explicit evidence scopes and session/workspace/resource/editor/version/hash binding.
3. Change active editor, document version, selection, buffer, disk, workspace folders, trust, extension session and backend session at each consent/proposal stage. Require stale evidence invalidation and no source in metadata-only refresh. Verify no logs contain source/diagnostics.
4. Review the exact full diff and paths in the trusted UI; ensure renderer cannot supply approval identity, paths, grants or hashes. Preview is not mutation acceptance.
5. Exercise replay, wrong-MAC/session/sequence/nonce, malformed/oversized frames, reconnect, cancellation, restart and close races. Record actual results. Authentication is not authorization.

### 2. Restricted disposable-fixture mutation and separate Undo

**Minimum:** a disposable Windows profile or disposable clean OS image (no assumption that the owner can create a Hyper-V VM), a fresh canonical `AETHER-Phase2-Fixture-*` project/storage, synthetic source only, no personal credentials/files, exact fixture-mode activation, and explicit campaign authorization. Never point this mode at an ordinary workspace.

1. Verify the main process and backend refuse missing/malformed fixture storage and cannot fall back to the real per-user database. Verify registration is confined to the exact canonical fixture project root.
2. Run exact proposal/rejection/tampered-preview/replay tests. Use the actual trusted Electron approval window and rejection/cancel controls; the automated test's injected callback does not satisfy this step.
3. Test closed-document readback for the exact URI, workspace roots, no open `TextDocument`, fresh disk SHA-256 and proposal-bound hashes. Confirm dirty/open editor content causes refusal and is never saved, replaced or discarded.
4. Race the disk precondition from a controlled second process before and during execution. The writer must independently revalidate immediately before atomic replace; any observed change refuses. No API-level atomic editor-buffer/disk CAS claim is permitted. If the residual filesystem race cannot be bounded for the fixture use case, keep fixture mutation disabled.
5. Verify independently computed post-image hash, durable receipt/resource/task binding, restart retrieval, failure/uncertain-outcome reconciliation without replay, and Undo only after separate trusted approval and fresh coding-specific session/workspace/resource/editor/disk checks. Verify Undo conflict refusal after any intervening edit.
6. Confirm only the backend `EditExecutor` writes. Preserve hashes and inspect the synthetic project after shutdown. Clean the disposable fixture only after evidence has been collected.

### 3. Native AppContainer isolation

**Minimum:** exact target Windows Home build, standard-user account first, non-mutating probe, independent review of API contracts and effective ACLs, empty synthetic input/output, and a separately reviewed AETHER-authored fixed no-op harness. The harness must not execute project/repository code, access credentials, read real workspaces or send real content. Use only harness-owned deny-test endpoints. No elevation or security-control changes are allowed without separate owner authorization.

1. After authorization, run the read-only probe with the available pinned Python 3.12 interpreter: `py -3.12 tools/windows/appcontainer_capability_probe.py` (or the owner's verified Python 3.12 executable). Preserve its JSON. PowerShell 7 is not required. The Python script loads DLLs from the explicit system-directory path and checks exports only; it does not create a profile, ACL, process, job or network connection.
2. The current code intentionally has no reviewed runtime-manifest digest configured; its CLI must report `runtime-manifest pin unconfigured` and refuse launch. Only after independent review pins the complete interpreter/DLL/library/startup-config manifest in a candidate build may a separately authorized smoke campaign invoke `python -m aether.coding.windows_appcontainer --synthetic-harness --authorize-synthetic-only --runtime-root <pinned-root> --runtime-manifest <manifest> --scratch-root %LOCALAPPDATA%\\AETHER\\coding-runner-candidate`. It must use standard-user token checks and the dedicated disposable `evidence.sqlite3` there—not `AETHER_APP_DB` or the ordinary task store. This CLI is not a project test runner.
3. If and only if a separate native design review approves the harness, test profile SID lifecycle and `FreeSid`, exact input/output ACLs, child AppContainer token/SID/capabilities, explicit handle/environment list, complete runtime manifest, atomic Job Object association at suspended process creation, CPU/wall-clock/memory/output limits, process-tree termination, IPv4/IPv6/DNS/loopback/proxy/backend-listener denial, clipboard/UIA/COM/broker denial, malformed/reparse output and cleanup after crash/timeout/cancel.
3. A positive API-export probe is not a pass. Any missing API, admin requirement, broadly inherited ACL, network/broker access, escaped process or uncertain cleanup blocks the provider. Keep the runner `UNAVAILABLE` absent independent signed native evidence.

### 4. Real local Qwen3.5-4B coding

**Minimum:** separately authorized local model install; verified model/tokenizer/runtime hashes, provenance and license; offline/no-cloud configuration; adequate measured memory; canary-only synthetic source; and explicit no-fallback assurance. First test non-mutating exact proposals and refusal behavior. The fixed-answer fixture gateway is simulation and is not Qwen evidence. Edit/mutation acceptance remains a distinct campaign.

### 5. Full pinned bug-corpus acceptance

**Minimum:** pinned, licensed synthetic corpus and case hashes; verified native isolation provider; pinned toolchain/runtime/model; no project dependencies downloaded at run time; per-case result/cleanup receipts; no real repository data; and independent review. Do not run this corpus through AETHER before the isolation gate is actually passed. Distinguish skipped, timeout, unavailable, failed and cleanup-uncertain cases; none count as pass.

## Shared reporting and stop conditions

For every authorized campaign record PASS/FAIL/BLOCKED per step, candidate/parent/remote SHA, OS build, standard/admin state, operator authorization, exact executable/model/VSIX hashes, logs (redacted), and UTC timestamps. Stop on unexpected privilege prompts, source disclosure, real workspace access, mutation outside the disposable fixture, process/network escape, clipboard/broker access, user-data loss, security-control changes, or cleanup uncertainty. Do not merge, enable ordinary production mutation, activate Phase 3 native effects, or call WP03 complete until the canonical Phase 4 gate and all applicable native acceptance criteria pass.
