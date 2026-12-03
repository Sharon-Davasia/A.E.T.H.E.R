# WP03 restricted runner: candidate architecture and gate (NOT IMPLEMENTED)

**Decision:** keep `coding.run_tests` unavailable in ordinary and acceptance compositions. The Arena Linux sandbox cannot inspect or prove native Windows isolation controls, so there is no executable runner candidate and no project-controlled code is run by the application. Unit tests may create/write only their explicitly isolated temporary synthetic fixtures; those tests do not constitute a project test-runner feature.

## Why the current process sandbox is not enough

A Windows Job Object, restricted token, executable allowlist, working-directory check, or a low-integrity process is not a complete security boundary against arbitrary project code. A child can attempt credential discovery, broker/COM/UI automation, clipboard access, named-pipe or loopback access, child-process escape, filesystem traversal/reparse attacks, output flooding, resource exhaustion, and network access. The current `TestRunner` returns typed `UNAVAILABLE` and never starts a child. Do not enable it by weakening that contract to get a green test.

## Stronger candidate for a separately reviewed future implementation

Use a fresh, disposable Hyper-V VM per run (or an independently reviewed equivalent VM boundary), not a host subprocess:

- Start from a signed, measured, immutable Windows guest image with a standard non-admin account and a fixed, version-pinned test toolchain. No user profile, secrets, cloud credentials, SSH material, browser state, host mounts, shared folders, enhanced-session integration, clipboard, drag/drop, device passthrough, or UI automation channel.
- Disable guest networking at the virtual switch and verify this from both host configuration and an adversarial guest probe. Do not rely only on a Windows Firewall rule. Do not permit host loopback, DNS, proxy, package download, or outbound connectivity.
- Prepare an immutable, read-only synthetic project input image. Give the guest only this input plus a separately bounded scratch output volume. Never mount a real workspace. Validate output on the host as untrusted data (file count, path normalization, reparse/symlink rejection, sizes, file types, total bytes, and content bounds); do not execute returned artifacts on the host.
- Expose only a versioned typed command enum (for example, `PYTEST`, `NODE_TEST`, `DOTNET_TEST`) mapped inside the measured guest image to fixed absolute executable identities and fixed invocation templates. Project configuration may affect the test program but cannot supply an executable path, shell, arbitrary arguments, environment, working directory, network policy, host path or capability. A narrowly reviewed profile may permit a bounded project-relative selector only after safe parsing; no shell interpolation.
- Construct an exact guest environment from a fixed allowlist, fixed locale and temporary directories. Set exact working directory beneath the synthetic input snapshot. Deny writes to input and guest system locations. No inherited host environment or process handles.
- Apply VM-level memory, CPU, disk, wall-clock and output bounds. On timeout/cancellation, terminate the VM and confirm its process/VM resources are gone before reporting. Do not report success from a process exit code alone: verify command identity, input snapshot digest, cancellation state, output bounds, result schema, and cleanup receipt. Distinguish `SUCCEEDED`, `FAILED`, `TIMED_OUT`, `CANCELLED`, and `UNAVAILABLE`; skipped/unavailable is never a pass.
- Persist a durable, non-authorizing run receipt bound to task, exact input snapshot digest, typed command, guest image digest, limits, start/end, outcome and cleanup evidence. Do not add grants or permit edits. A test run cannot authorize a later mutation.

This is a design candidate, not a claim that Hyper-V itself or the above controls have been configured, implemented, adversarially verified, or accepted. A separate native security review must address VM escape exposure, host service/management-plane access, disk attachment ACLs, image provenance, guest-to-host output parsing, resource exhaustion and cleanup under host failure.

## Native go/no-go prerequisites

Before implementing or activating any runner, a dedicated Windows acceptance host must prove and archive: supported Windows edition/build and Hyper-V availability; host VBS/Hyper-V health and policy; signed image provenance and measured image digest; exact VM network/switch isolation including IPv4/IPv6/DNS/loopback tests; no integration services/shared folders/clipboard/devices; read-only input and bounded output disk behavior; standard-user identity and absence of secrets; executable/cwd/environment validation; nested child/process-tree and VM teardown after normal exit, timeout, cancellation, crash and host-side disconnect; CPU/memory/disk/output flood limits; adversarial traversal/reparse/symlink and malformed-output tests; and non-replayable durable cleanup/result receipts. Capture Windows build, VM/image digests, commands, logs and independent reviewer sign-off. If any prerequisite is unavailable or unverifiable, the feature stays `UNAVAILABLE`.

Arena has no native Windows host in this run. No prerequisite above has been verified here. The runner remains disabled; no isolation downgrade, test bypass, or claim of safe arbitrary project execution is permitted.
