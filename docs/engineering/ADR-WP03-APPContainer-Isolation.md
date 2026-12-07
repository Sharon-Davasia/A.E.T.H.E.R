# ADR-WP03-AC: AppContainer isolation candidate for Windows Home

- **Status:** Proposed; not implemented, not tested on Windows, not accepted for release.
- **Date:** 2026-12-03.
- **Decision owners:** AETHER security and Windows acceptance reviewers.
- **Context:** WP03 needs a disposable environment for arbitrary test code. The owner-reported target is Acer Nitro AN5P16-73G2, Windows 11 Home Single Language x64 version 10.0.26300/build 26300; Intel Core i7-14650HX; RTX 4050 with 6 GB VRAM; 15.73 GB RAM with 6.55 GB available at inspection; C: 319.76 GB and D: 250.72 GB free. An active hypervisor is present, so false firmware-virtualization/SLAT/VM-monitor flags are inconclusive. VirtualMachinePlatform and HypervisorPlatform were reported InstallState 2; `Get-VM` was unavailable; HvHost was running and vmms/vmcompute were not returned. The owner has not authorized admin elevation, firmware/boot changes, disabling VBS/Memory Integrity, or other security-control changes. Home does not provide the full Hyper-V management feature or Windows Sandbox. Hyper-V remains an optional future provider; it is not a requirement for this candidate.

## Decision

Investigate a per-run AppContainer worker, created by documented Win32 process-creation APIs and additionally constrained by an explicit filesystem ACL, a fixed toolchain, a Job Object and strict I/O/deadline limits. AppContainer is an identity and access-control boundary, **not a proof by itself** that arbitrary code cannot reach host data or brokers. LPAC (Low Privilege AppContainer) is a further investigation item; this ADR does not assume that a particular LPAC creation API is supported or deployable until its documented contract and target-build availability are independently verified.

No provider is wired into `RunnerCoordinator`. Missing a trusted provider activation record must continue to return `UNAVAILABLE`, before any worker or project-controlled code is started. The probe at `tools/windows/appcontainer-capability-probe.ps1` checks read-only API export availability and host facts; it does not create a profile, ACL, process, network connection, or prove policy effectiveness.

## Threat model and security boundary

Treat every byte in the input snapshot, project configuration, test source, filenames, stdout/stderr, and any result file as hostile. The adversary may execute arbitrary instructions inside the worker, spawn children, exploit parsers or interpreters, exhaust CPU/memory/disk/processes, attempt filesystem aliases/reparse traversal, probe network/loopback, invoke COM/IPC brokers, inspect environment/handles, or keep running after cancellation. The parent backend, Electron, user profile, repository, credentials, clipboard, desktop, VS Code, and host services are out of trust for worker code.

The candidate boundary is layered:

1. An AppContainer SID with **no optional network, device, UI, or other capabilities** unless a reviewed profile proves each one is necessary. No broad `ALL APPLICATION PACKAGES` access is granted to project data.
2. A unique per-run private input directory (read-only ACL to the AppContainer) and output directory (write-only or narrowly scoped read/write ACL). The parent validates all paths, file types, file identities, sizes, hashes, reparse points and case-collision rules before copying input and after reading output. No real workspace is mounted or passed by path.
3. A trusted, pinned runtime/toolchain from an AETHER-controlled installation location. The host verifies absolute executable path, file identity, Authenticode signer where available, package/version manifest, and SHA-256 before launch. Never resolve executable names through PATH. Project-controlled package installers and auto-updaters are prohibited.
4. `STARTUPINFOEX` process-attribute setup with `SECURITY_CAPABILITIES` and an explicit handle list. Minimal environment, fixed working directory under the input snapshot, no inherited standard handles other than bounded pipes, and no shell. Fixed profile-to-argv templates only.
5. A Job Object assigned before any untrusted instruction executes, with kill-on-job-close and CPU, memory/process-count and wall-clock limits. If assignment-before-resume, nested job compatibility, process-tree termination, output draining, or containment cannot be proved, refuse.
6. No clipboard/UIA/window access, interactive desktop, shell association, generic COM activation, named-pipe broker, project-originated IPC, or child outside the Job Object. A worker that can reach the backend loopback listener is a release blocker. AppContainer network capability omission must be verified with adversarial IPv4/IPv6, DNS, loopback and proxy probes; if policy controls require admin rights unavailable to the standard user, do not enable this provider.
7. No host paths for home, repository, installed Python/Node environments, source checkout, package caches, credentials, browser data, SSH material, or application databases. No broad recursive ACLs. All resource grants must target exact synthetic directories and the run-specific AppContainer SID.

AppContainer restrictions can coexist with explicit ACL grants that create new access. Therefore the security argument must include an access graph for the exact SID and ACLs and negative tests against representative protected host locations. LPAC or another documented restriction may be required if ordinary AppContainer access to broadly ACLed resources cannot be excluded. A passing API probe is not a security test.

## Required runtime API surface (candidate only)

The proposed implementation will verify contracts and availability for:

- `CreateAppContainerProfile` / `DeriveAppContainerSidFromAppContainerName` and `DeleteAppContainerProfile` (profile lifecycle; per-user profile identity).
- `InitializeProcThreadAttributeList`, `UpdateProcThreadAttribute` with `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES`, and `CreateProcessW`/documented supported creation path using `STARTUPINFOEX` and `EXTENDED_STARTUPINFO_PRESENT`.
- `CreateJobObjectW`, `SetInformationJobObject`, `AssignProcessToJobObject`, `ResumeThread`, `TerminateJobObject`, and process/job completion observation.
- `SetEntriesInAclW` / `SetNamedSecurityInfoW` or equivalent supported ACL APIs, plus path-safe directory creation, handle-based identity checks and cleanup.

The API names in this list are candidates, not a claim about target build availability, correct P/Invoke signatures, privileges, job nesting behavior, or sufficient security. The non-mutating probe only checks DLL export names; the native review must check Microsoft documentation, SDK definitions, target build behavior and error cases. Unsupported, undocumented, preview/experimental, or privilege-dependent paths are not acceptable substitutes.

## Privilege and compatibility requirements

The implementation must work as a standard, non-elevated user on the actual supported Windows Home build with existing VBS/Memory Integrity settings unchanged. No BIOS, boot, registry, Windows feature, Defender, firewall, or security-policy change may be requested as a prerequisite. Profile and scratch-directory creation/cleanup must be per-user and least-privileged. If AppContainer process creation or exact ACL application requires elevation on the target configuration, the provider is unavailable for that target.

The target is the owner-reported Windows 11 Home Single Language build 26300. Hypervisor-present makes the reported false virtualization extension flags inconclusive; do not infer firmware state from them. Run the probe as a standard user and record its JSON output; then have an independent reviewer verify exact API contracts and test on the same build. No such probe result or native run is present in this repository.

## Profile, ACL and resource lifecycle

- Use an unpredictable per-run profile identifier with a restrictive DACL; do not reuse a dirty profile. Define how a profile SID is derived and how SID/profile remnants are removed after process termination.
- Create fresh input/output directories under an AETHER-owned application-data scratch root, never under project directories. Validate the scratch root and each path with handle-based identity and reparse-point checks. Do not trust lexical path checks alone.
- Input is assembled from a canonical manifest and re-hashed after copy. Make worker access read-only through explicit ACLs, not just a read-only attribute. Output is empty at start and size/file-count bounded. Validate output with no-follow/reparse checks and reject alternate data streams, hardlinks, device files, reserved names, Windows aliases and case-insensitive collisions.
- ACLs name only the current user/service and the exact AppContainer SID. Review inherited ACEs and effective access; never grant recursively to the user's home, repository, system runtime or broad application package groups.
- Cleanup terminates and observes the full job tree, closes handles, verifies process exit and that no child escaped, deletes input/output, removes temporary ACL grants and deletes the profile. A failed deletion or unknown process state yields `CLEANUP_UNCERTAIN`; never mark the run complete or report success.
- Persist lifecycle state before launch and after each irreversible boundary, plus append-only result and cleanup evidence through the application's protected persistence path. On restart, reconcile every nonterminal run. Unknown/abandoned runs stay unavailable until a native provider confirms termination and cleanup.

## Toolchain, commands, and resource limits

Use immutable, signed/version-pinned tool packages managed by AETHER, not the user's development Python, Node, package manager, or repository. Each typed profile maps to a fixed absolute executable and fixed argv; no command string, shell, user selector, arbitrary arguments, package install, task/terminal API, or project-defined runner is admitted. Resolve project dependencies only from a curated immutable offline cache/image after independent review; otherwise report the profile unavailable.

The exact worker environment contains only fixed system variables, fixed locale, a temporary directory and the minimal runtime variables required by the verified executable. No credentials, user environment, PATH search, proxy, Git configuration, or inherited handle is copied. Set explicit CPU quota, memory/job limits, active-process count, output-byte count, wall-clock deadline and scratch-disk quota. Cancellation has an independent deadline and must terminate the entire job; a timeout alone is not cleanup evidence.

## Network, UI, clipboard, COM and IPC

No network capability is requested. The acceptance harness must attempt DNS, IPv4/IPv6 external, proxy, localhost/loopback, UNC/WebDAV and named-pipe access from the confined process and confirm denial. Also test access to the actual AETHER backend listener. If a safe no-network property cannot be enforced for a standard user without changing owner security controls, do not enable execution.

Do not attach a window station or interactive desktop. The worker receives no clipboard, UI Automation, accessibility, shell, COM, DCOM, browser, terminal or extension RPC capability. Review default broker surfaces and AppContainer COM activation behavior. Any broker reachable from the worker must be explicitly denied or independently shown harmless; an absent declared capability is not proof that a broker is unreachable.

## Acceptance and go/no-go

A separately reviewed native synthetic harness must run only a fixed, harmless AETHER-authored probe payload (not repository code) against empty synthetic input/output. It must not read user files, credentials, environment secrets or workspace content. Required cases: profile creation/derivation and deletion; exact ACL effective-access checks; read-only input and bounded output; unauthorized file and broker denial; network/loopback denial; child-process creation and Job Object containment; flood/deadline/cancel; malformed and reparse output; parent crash and abandoned-run restart reconciliation; profile/ACL/temp cleanup verification. Capture command lines, executable hashes/signers, worker token/package SID, ACL dumps for synthetic paths only, Job limits, process tree, API errors, network-test outcomes and independent reviewer sign-off. Never log protected host path contents or credentials.

The capability probe and synthetic harness must be run only after separate owner authorization. **No Windows campaign is authorized yet.** Native AppContainer provider activation requires all native gates and threat-model review. Until then, `RunnerCoordinator` must return `UNAVAILABLE`; neither Hyper-V absence nor AppContainer API availability permits a fallback to ordinary subprocess execution.

## References supplied for review

- [AppContainer isolation](https://learn.microsoft.com/en-us/windows/win32/secauthz/appcontainer-isolation)
- [Implementing an AppContainer](https://learn.microsoft.com/en-us/windows/win32/secauthz/implementing-an-appcontainer)
- [CreateProcess in a sandbox](https://learn.microsoft.com/en-us/windows/win32/secauthz/createprocessinsandbox)
