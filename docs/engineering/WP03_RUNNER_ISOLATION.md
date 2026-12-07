# WP03 runner isolation — Windows Home AppContainer candidate, NOT IMPLEMENTED

**Release state:** `coding.run_tests` remains `UNAVAILABLE`. There is no native provider, no trusted provider activation authority in the application composition, no provider integration with the task/persistence stack, and no arbitrary project code has been run by AETHER. The current contracts in `backend/aether/coding/runner.py` are not an activated runner. A provider-supplied `verified_native` boolean is not accepted as authority; execution now requires composition-authenticated, request-bound `ProviderActivationEvidence`. No production issuer/verifier exists, so selection fails closed.

## Target environment and assumptions

Owner-reported target: Windows 11 Home Single Language, 64-bit, build 26300; active hypervisor present; firmware virtualization/SLAT flags are inconclusive under that hypervisor; Hyper-V management cmdlets and services were not available. The owner has not authorized elevation, a VM purchase, BIOS/boot changes, disabling VBS or Memory Integrity, or weakening any security control. Hyper-V remains an optional future provider and is not a prerequisite for this AppContainer candidate.

Run the non-mutating API/host facts probe only after owner authorization:

```powershell
pwsh -NoProfile -File tools/windows/appcontainer-capability-probe.ps1
```

It requires PowerShell 7+ and reads OS/CIM facts and system DLL export names only. It does not create an AppContainer profile, modify ACLs, start a process, connect to a network, or write probe output to a file. Redirecting output is optional and is a user-directed action; redact the administrator state if it is shared. Export presence alone is not a safe API composition or release gate. No probe has been run from this Linux session, and no Windows campaign is currently authorized.

## Candidate architecture and exact stop rule

See `ADR-WP03-APPContainer-Isolation.md` for the proposed threat model, API surface, lifecycle, privilege requirements, ACL design, toolchain, network/UI restrictions, resource limits, cleanup, and native go/no-go evidence.

Candidate layers: unique per-run AppContainer SID; no optional network/device/UI capabilities; explicit ACLs only for an immutable synthetic input snapshot and bounded output scratch directory; trusted absolute/version-pinned toolchain; `STARTUPINFOEX` security-capabilities and explicit handle list; fixed environment/cwd/argv; Job Object containment and quotas; bounded output and wall-clock; full termination and profile/ACL/temp cleanup receipts. Consider LPAC only after confirming its documented creation and compatibility path on the target build. No broad home/repository/runtime ACLs and no access to real project data, credentials, clipboard, COM/UIA or backend IPC.

**No provider is activated.** An AppContainer token can still access resources granted through ACLs, and profile identity alone does not prove network, broker, filesystem or child-process denial. If the process cannot be launched with least privileges, input/output ACLs cannot be limited to exact synthetic directories, network/loopback/IPC denial is not verified, a process can escape its job, output is ambiguous, or cleanup is uncertain, the runner must stay `UNAVAILABLE`. Do not substitute an ordinary child process, restricted token, low-integrity label, allowlist, PATH discipline, or Job Object alone.

## Runner contracts and remaining authority/recovery work

Implemented, provider-independent contracts: exact bounded input manifest; canonical path checks for traversal, slash aliases and `.git`; typed fixed profiles; lifecycle enum/state transitions; separate provider-activation evidence (not provider self-report); async run deadline; bounded result validation; append-only run and cleanup records; bounded cancellation/cleanup calls; and fail-closed provider selection.

Still incomplete before production use:

- A composition-owned issuer/verifier must attest the actual loaded provider, signed/version-pinned executable, runtime, exact environment, review/candidate record, task, typed profile and snapshot digest. The signature root and review process are not implemented. Provider identity strings and provider-owned booleans are not sufficient.
- Windows path validation must reject device names, trailing-dot/space aliases, ADS, case-insensitive collisions, Unicode normalization ambiguity, reparse escapes, hardlinks and volume/path substitutions using handle-based identity checks.
- Integrate lifecycle records into the existing protected app persistence/migration/recovery design. The present test-only SQLite runner receipt store is not selected by `TrustedComposition`, has no provider resource reconciler and must not be treated as production receipt storage.
- Restart recovery must discover started/nonterminal runs, kill/verify the exact provider job, clean profiles and ACL grants, and leave `CLEANUP_UNCERTAIN` on any missing evidence. Test success and cleanup success remain distinct facts.
- Bind each invocation to a persisted approved task and plan without creating a parallel grant authority. No app IPC, task planner, cancellation UI, native toolchain, or runner provider currently calls the contract.

## Native synthetic harness plan

A separately reviewed harness may create one temporary profile and exact ACLs only after explicit owner authorization. It must execute a fixed AETHER-authored no-op probe, not the repository, test suite, user source, real credentials, or arbitrary child command. It uses empty synthetic input and output; adversarial checks attempt only controlled synthetic paths, explicit loopback test endpoints owned by the harness, broker calls with no user data, output flooding, timeout/cancel, child spawning, and cleanup. Verify profile SID, effective ACLs, handle/process identity, job assignment before resume, process tree termination, IPv4/IPv6/DNS/loopback/proxy denial, no clipboard/UI/UIA/COM broker access, bounded output, and cleanup after parent interruption. Persist redacted logs and hashes; an independent Windows reviewer signs off. A safe harness must not inspect or disclose actual owner workspace paths or secrets.

No harness has been implemented or run. Do not run repository code merely to test containment. The non-mutating probe is the only prepared native artifact and is not a security pass.

## Separate acceptance campaigns and minimum environments

These campaigns are distinct; none is authorized yet. Do not collapse them into one claim.

1. **Native read-only pairing, consent, context and preview.** Minimum: the target Windows build and standard-user account, official Electron and VS Code versions, a fresh synthetic workspace with canary-only source, no mutation route, network restrictions recorded, and no real credentials. Exercise actual native dialogs, pairing/listener teardown, editor/workspace invalidation and preview. Do not test source disclosure against a personal workspace. This may use the owner's Windows installation only after explicit campaign authorization and confirmed data isolation.
2. **Restricted disposable-fixture mutation.** Minimum: a disposable Windows profile or disposable clean OS image, a fresh canonical AETHER fixture project/storage, no personal workspace or credentials, exact `AETHER_ACCEPTANCE_MODE=fixture` gating, native approval UI, closed-document readback, independently checked disk preconditions, durable receipt, and separately approved Undo. The file must be disposable and contain no user data. This campaign is not currently authorized; no claim of editor/disk atomic CAS is allowed.
3. **Native AppContainer isolation.** Minimum: target-matching Windows Home build, standard-user run first, non-mutating probe JSON, independent API/ACL review, synthetic harness, empty test data, locally controlled deny-test endpoints, and full process/ACL/profile cleanup observation. If required APIs, quotas, network denial or ACL setup require elevation/security changes not approved by the owner, stop. No project code is run in this campaign.
4. **Real local Qwen3.5-4B coding.** Minimum: separately authorized model installation, exact model/tokenizer/runtime hashes and licenses, offline/no-cloud configuration, adequate verified memory, canary-only synthetic source, and a human-reviewed non-mutating proposal/preview run. Do not infer capability from the fixed-answer fixture. Mutation is a separate campaign and remains gated.
5. **Pinned bug-corpus acceptance.** Minimum: pinned, licensed, synthetic corpus with case hashes and expected behavior, verified native isolation provider, pinned toolchain/runtime/model, no real repository data, no network/package installs, per-case receipts and cleanup evidence, and independent review of skipped/failed cases. Until the isolation gate passes, do not execute the corpus through AETHER.

For every campaign record candidate/parent/remote SHA, OS build, operator authorization, exact commands, tool/model hashes, tests, skips and cleanup. `UNAVAILABLE`, skipped, timeout, cancellation or missing cleanup is never a pass. No Windows acceptance campaign is authorized yet.
