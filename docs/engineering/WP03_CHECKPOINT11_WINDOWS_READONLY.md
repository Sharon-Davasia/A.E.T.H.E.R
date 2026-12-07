# WP03 Checkpoint 11 — guarded Windows read-only Electron / VS Code procedure

**Status: prepared, not authorized, not run.** This is a read-only pairing/metadata-observation procedure for the Checkpoint 11 candidate; it is not a mutation, model, AppContainer, project-runner, or bug-corpus campaign. Executing it is optional and requires the owner to authorize this exact procedure separately. Do not use it to infer broader Windows acceptance.

## Candidate and host binding

- Work branch: `arena/fe75dbf4-a-e-t-h-e-r`.
- Checkpoint 11 implementation source commit: `db32dd9fa37b25ac1ce83ab07f94ce10eb11d27b`, parent `fc69827725f03af812dd749ff38397f8532506e6`. This is a supplemental implementation candidate, not an accepted/release candidate. The implementation commit was pushed and verified remotely as `db32dd9fa37b25ac1ce83ab07f94ce10eb11d27b`. A status-only follow-up records current verification; it does not change the implementation source in that commit. The follow-up branch-tip SHA is reported after push.
- Before any run, the owner/operator must obtain the full implementation candidate SHA, its parent, the verified remote branch SHA, and SHA-256 values for the exact Windows Electron package and VS Code VSIX from the updated `docs/engineering/WP03_STATUS.md`/release evidence. If any are missing, differ, or the build is not from the exact implementation source commit, **stop**. Do not discover or substitute another branch/build.
- Target facts supplied by the owner: Windows 11 Home Single Language x64, build 26300; Acer Nitro AN5P16-73G2; Core i7-14650HX; RTX 4050 6 GB; 15.73 GB RAM; PowerShell 5.1.26100.9818; Python 3.12.10 AMD64; non-elevated, not in Administrators; 34/34 initial native exports and no DLL load errors. These are owner-reported, not independently verified. Hypervisor presence was reported; negative processor VM flags are inconclusive.
- This procedure assumes no VM, Windows Sandbox, Pro edition, admin rights, Hyper-V management, or permission to change BIOS/boot/VBS/Memory Integrity/security controls. Do not request or perform such changes.

## Hard limits and stop conditions

- Use a standard-user account only. Do not elevate. Do not disable security controls, install drivers/runtimes, change execution policy, or enable any native runner. Do not use real credentials, personal files, a normal user workspace, or the ordinary AETHER database.
- Keep fixture mode, grant issuance, edit execution, Undo execution, project-code execution, AppContainer launch and Phase 3 effects disabled. Do not click a control that authorizes source-bearing context, a proposal, approval, grant, edit, Undo, or runner. No model call is part of this procedure.
- The only permitted workspace is a new synthetic canary folder under a dedicated candidate scratch directory. It must contain only operator-created dummy text. The only permitted state is an isolated candidate test DB/config explicitly supplied by the verified candidate package. If that package cannot be directed away from the normal DB without changing global configuration, **stop**; do not launch it.
- Stop immediately on any write outside the dedicated scratch folder, prompt for elevation, unexpected listener/network activity, source disclosure, mutation/approval UI, unexplained backend/model start, or cleanup uncertainty. Capture only redacted metadata; do not collect personal content.

## Before launch (read-only identity gates)

1. Confirm the owner has explicitly authorized only this read-only procedure and the final candidate/package/VSIX hashes are present in the Checkpoint 11 status record. Record UTC time, operator, candidate SHA, parent, verified remote SHA, Electron package SHA-256, VSIX SHA-256 and installer provenance in the evidence note.
2. Confirm the machine is the supplied Windows 11 Home Single Language x64 build 26300 and the session is non-elevated. If the operator already knows either fact changed, stop. Do not run a broad system discovery or attempt to “fix” a mismatch.
3. Use the exact staged files identified in the status evidence. In PowerShell 5.1, run only hash checks against those paths and compare manually with the recorded values:

   ```powershell
   Get-FileHash -Algorithm SHA256 -LiteralPath $ElectronPackagePath
   Get-FileHash -Algorithm SHA256 -LiteralPath $VsixPath
   ```

   `$ElectronPackagePath` and `$VsixPath` must be the exact evidence paths recorded for the final candidate; if those paths/values are unavailable, stop. Do not download an alternate artifact.
4. Create one new, empty synthetic scratch root chosen for this run, outside any ordinary workspace. Record the exact path. Do not point `AETHER_APP_DB`, extension storage, or backend settings at existing user state. Use only an isolated DB explicitly supported by the candidate launch contract; if not supported, stop before launch.
5. Create a synthetic canary such as `readonly-canary.txt` containing only `checkpoint 11 metadata-only check`. Do not open any other folder in the application. The test is read-only: after launch, compare its SHA-256 before and after.

## Restricted read-only sequence

1. Start the exact verified Electron candidate as the standard user using the documented package launch method. Do not invoke a developer server or arbitrary shell command from the application. Confirm the UI reports the backend as authenticated/ready; if it starts a model, asks to enable mutation/runner functionality, or accesses the normal database, stop and terminate the candidate normally.
2. Start the exact verified VS Code candidate/extension package as the standard user with only the synthetic canary workspace open. If the supplied VS Code installation cannot load the exact verified VSIX without modifying the normal profile or broader extension set, stop; do not install into the ordinary profile. Use an isolated VS Code profile only if the candidate's verified launch package already supports it.
3. Pair only the two exact candidate processes through the existing explicit pairing UI. Confirm the user-visible code/identity and approve pairing. Decline all source-bearing permissions. Do not authorize source, diagnostics, repository inclusion, goal proposal, or any editor-buffer content.
4. Exercise metadata-only context observation for the synthetic workspace. Verify the UI shows metadata-only scope and no source/diagnostic content. Change the active editor/document version once using the synthetic canary only; verify the old observation is invalidated and not silently reused. Do not save/edit through AETHER.
5. Disconnect pairing using the explicit UI. Verify the Electron channel returns to disconnected/unavailable, the extension stops serving the paired session, and the AETHER UI exposes no stale observation. Do not test cancellation by abandoning a promise; no proposal should have been started.
6. Close both applications normally. Verify the canary SHA-256 still matches the pre-run value. Record only bounded, redacted outcomes, process exit status, any listener ownership shown by the application, and whether isolated candidate state was removed. If cleanup is uncertain, retain the isolated scratch evidence for owner review; do not delete unrelated paths.

## Required evidence and interpretation

Record PASS/FAIL/BLOCKED for each step; the exact final candidate/parent/verified remote SHA; artifact and VSIX hashes; Windows build and standard-user status as owner-reported; UTC timestamps; and redacted screenshots/log excerpts with no workspace source. A PASS means only that this exact metadata-only pairing/disconnect sequence worked on the recorded candidate/host. It does not validate source consent, a model/provider, proposal cancellation, approval UI, mutation, Undo, Git inclusion, AppContainer isolation, project execution, native ACLs, denial behavior, or crash cleanup.

This procedure does not authorize a campaign. Do not proceed until the candidate is committed/pushed and the hashes and isolated launch contract are recorded. The current dirty worktree is a hard stop.
