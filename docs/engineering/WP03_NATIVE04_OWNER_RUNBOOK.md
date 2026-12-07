# WP03 — Native-04 owner runbook

**Native-04: NOT AUTHORIZED / NOT RUN.** This is the proposed owner procedure
for the metadata-only Windows campaign. Stop at each authorization checkpoint
and record the owner's decision, UTC time, candidate, root and reviewed prior
receipt hashes. Native-02 and permanently retired Native-03 do not satisfy
these checkpoints. The [ledger](WP03_STATUS.md#3g-phase-4-ledger--c2c4-checkpoint-2026-12-07)
and [claims index](WP03_CLAIMS_INDEX.md#c2c4-windows-build-and-contract-verification--2026-12-07)
give the scope of the Windows preparation and synthetic results.

## 0. Select the exact source, inputs and disposable Windows user

Use a fresh, clean checkout of `315d84239c330b9e3134c16cf728e188600ff4fa`
(parent `56fb203ee0c0aefd2fb93d6a7d7c3db6e925f08b`, tree
`26e500214e4e838abaf8f595e94ba1eae0629a4f`). The publication commit carries
this runbook; artifact and campaign pins refer to the source commit. Prepare
the checkout and transfer inputs before disconnecting the test environment.

For the handoff, use a reviewed Git client and a new destination. These
commands reproduce the build checkout's Windows line endings; the lockfile
hashes below are over the actual checkout bytes.

```powershell
$repo = 'D:\aether-n04-src'
$candidate = '315d84239c330b9e3134c16cf728e188600ff4fa'
git clone --single-branch --branch opencode/phase4-completion --no-checkout `
    --config core.autocrlf=true https://github.com/Sharon-Davasia/A.E.T.H.E.R.git $repo
if ($LASTEXITCODE -ne 0) { throw 'Source handoff failed.' }
git -C $repo switch --detach $candidate
if ($LASTEXITCODE -ne 0) { throw 'Pinned source checkout failed.' }
```

Use an independently reviewed disposable, non-elevated Windows user on a
disconnected host or guest. All non-loopback network interfaces must be down
through cleanup: the pinned VS Code CLI can attempt a Marketplace lookup during
VSIX installation. VS Code retains its Windows AppUserModelID even with isolated
directories and `--skip-add-to-recently-opened`; Windows shell/Jump List state
must belong to the disposable user. Disable clipboard sync and history in that
disposable environment before the attempt. No existing VS Code, VS Code installer
or AETHER session may be running; port 47652 must be free. Use a short, canonical,
non-reparse campaign parent outside the profile and checkout. Keep the transcript
and any failed attempts under that scratch parent.

Use Windows PowerShell 5.1 (verified build `5.1.26100.9818`), started with
`-NoProfile`. The paths below are examples for the offline handoff; substitute
your reviewed absolute paths. The two evidence paths refer to the retained
build and can be transferred together. The VS Code distribution must be the
full reviewed Windows x64 stable tree, with no portable `data` directory.

```powershell
$ErrorActionPreference = 'Stop'
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned -Force
if ($PSVersionTable.PSVersion.Major -ne 5 -or $PSVersionTable.PSVersion.Minor -ne 1 -or
    (Get-ExecutionPolicy) -ne 'RemoteSigned') { throw 'Wrong PowerShell or execution policy.' }

$repo = 'D:\aether-n04-src'
$parent = 'D:\wp03-native04'                       # existing, fresh scratch parent
$nodeDir = 'D:\wp03-inputs\node-v22.22.3-win-x64'
$python = 'D:\wp03-inputs\pythoncore-3.12-64\python.exe'
$uv = 'D:\wp03-inputs\uv.exe'                      # reviewed uv executable
$uvCache = 'D:\wp03-inputs\uv-cache'               # scratch copy of reviewed cache
$electronZip = 'D:\wp03-inputs\electron-v44.11.5-win32-x64.zip'
$codeExe = 'D:\wp03-inputs\VSCode-win32-x64-1.146.0\Code.exe'
$buildRecord = 'D:\wp03-b-e4df91fda4ad\verification.json'
$artifactArchive = 'D:\wp03-b-e4df91fda4ad\verified-artifacts'
$candidate = '315d84239c330b9e3134c16cf728e188600ff4fa'
$disposableSid = Read-Host 'Enter the independently reviewed disposable Windows user SID'

Set-Location -LiteralPath $repo
$actualHead = git rev-parse HEAD
if ($LASTEXITCODE -ne 0 -or $actualHead -cne $candidate) { throw 'Wrong source candidate.' }
$dirty = git --no-optional-locks -c core.fsmonitor=false status --porcelain --untracked-files=all
if ($LASTEXITCODE -ne 0 -or $dirty) { throw 'Source checkout is not clean.' }
. .\tools\windows\Wp03AcceptanceCommon.ps1
. .\tools\windows\Wp03Native04.ps1
Assert-Wp03OutsideUserProfile $parent
Assert-Native04GuiUser $disposableSid
Assert-Native04Offline
Assert-Native04CodeIdle
Assert-Native04NoListener
$stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
Start-Transcript -LiteralPath (Join-Path $parent "native04-$stamp.txt") -NoClobber

$pythonSha = '4d6f5f81a4bca11191c4c7c6b43632694d0a4ce74e068619d8fdc161d469859a'
$launcherSha = '0b471133e110cfb53a061cad528ce8e517d7b9ac41a0a396c39ad795a487fc14'
$electronSha = '376ad076899379c865fbcd28f45087f03b46a823ce1f66376df776e1f0244dd6'
$desktopOutputsSha = '794804b8adef93a388f215907c48779013f5429a6462f16a7752adeb0708a3b5'
$codePins = @{
    ExpectedVSCodeSha256     = '4474ce7baf2c78d38e4646f28497a7d4c0980bbe31de6b43eee1b52c3d73eadb'
    ExpectedCodeCmdSha256    = '8a8e105f9445e682d8f8790402c60a3d3ad1d5fbab6b237779da5c45295ad0a4'
    ExpectedCliJsSha256      = '4e20fe7f8e9342e5fa0a2379e037f6782bb419e2bff594e36141abe37da08a28'
    ExpectedCliProcessSha256 = '57078aacc24a9e1183cfe75688eb1f51c84b0ba2aa6939f809f0c443333a5a55'
    ExpectedGuiSourcesSha256 = '2fb2e9c47c88439e3080e0cb9ada3b1cce260c33c3fc2cb01b4f83457c9e4f2d'
}
Assert-Native04Digest (Join-Path $nodeDir 'node.exe') '780f44f2c53c108bae261ada21a525b4bfe733c020ac85e41bfe94479090ac9b'
Assert-Native04Digest (Join-Path $nodeDir 'npm.ps1') 'e8aedc8c76d6cb9423b70ede071228f7cb1644094c114b8721ae6d121100d4fe'
Assert-Native04Digest (Join-Path $nodeDir 'npm.cmd') '21b46c69ad6e2f231f02a9e120f4ba6c8e75fef5a45637103002eab99f888ab8'
Assert-Native04Digest $python $pythonSha
$env:PATH = "$nodeDir;$(Split-Path -Parent $python);$env:PATH"
$env:NPM_CONFIG_OFFLINE = 'true'
$env:NPM_CONFIG_IGNORE_SCRIPTS = 'true'
$env:NPM_CONFIG_CACHE = Join-Path $parent 'npm-cache'
$env:NPM_CONFIG_PREFIX = $nodeDir
if ((Get-Command node).Source -ne (Join-Path $nodeDir 'node.exe') -or
    (Get-Command npm).Source -ne (Join-Path $nodeDir 'npm.ps1') -or
    (Get-Command npm.cmd).Source -ne (Join-Path $nodeDir 'npm.cmd') -or
    (Get-Command python).Source -ne $python) { throw 'Unexpected tool resolution.' }
if ((node --version) -cne 'v22.22.3' -or (npm --version) -cne '10.9.8' -or
    (npm.cmd --version) -cne '10.9.8' -or (python --version) -cne 'Python 3.12.10' -or
    (python -I -S -B -c 'import platform; print(platform.machine())') -cne 'AMD64') {
    throw 'Unexpected tool version or architecture.'
}

$cli = Resolve-VSCodeCliEntryPoint $codeExe
Assert-Native04Digest $cli.VSCodeExe $codePins.ExpectedVSCodeSha256
Assert-Native04Digest $cli.CodeCmd $codePins.ExpectedCodeCmdSha256
Assert-Native04Digest $cli.CliJs $codePins.ExpectedCliJsSha256
$null = Get-Native04CodeIdentity $cli $codePins.ExpectedCliProcessSha256 $codePins.ExpectedGuiSourcesSha256
```

The VS Code pins are for stable `1.146.0`, commit
`69047191fc427f2f92828279aae1d90d8eeda7ab`. The source manifest binds
`main.js`, `mainImpl.js`, `package.json`, `product.json`, shared-process,
Electron workbench and desktop workbench bundles. Use the reviewed
distribution variant: installed `product.json` differs in `target` from the
Microsoft ZIP. Reference review `D:\wp03-vsw-f2b262b56eae\review.json` has SHA-256
`f9e0d6b80275b23f5990c42f98a6f24b4d0927109f3c2ecb3163b03bff172bb1`.

### Restore the verified build and materialize the pinned runtime

Use the archive from the existing `Prepare-Candidate.ps1` build: 37 distinct
artifact/lockfile files and two evidence copies. The pinned verification record
binds seven outputs, all 30 desktop output files and three lockfiles. The
tracked lockfiles are checked in place. If a source correction is required,
stop for a new offline build/checkpoint. A rebuild or recomputed pin from
different source does not authorize this run.

```powershell
Assert-Native04Digest $buildRecord '06686638207743b788bd2841c6391c3a33bdb8db3a67f86bb805bcd9e0fa584d'
$build = Get-Content -LiteralPath $buildRecord -Raw | ConvertFrom-Json
if ($build.candidate -cne $candidate -or $build.desktopOutputsSha256 -cne $desktopOutputsSha) {
    throw 'Wrong build archive manifest.'
}
Assert-Native04Digest (Join-Path $artifactArchive 'evidence\artifacts.json') $build.artifactRecordSha256
Assert-Native04Digest (Join-Path $artifactArchive 'evidence\desktop-outputs.json') $desktopOutputsSha
$files = @{}
foreach ($entry in $build.desktop.files.PSObject.Properties) { $files[$entry.Name] = $entry.Value }
foreach ($entry in $build.artifacts.PSObject.Properties) { $files[$entry.Value.path] = $entry.Value.sha256 }
foreach ($lock in $build.lockfiles.PSObject.Properties) {
    Assert-Native04Digest (Join-Path $artifactArchive $lock.Name) $lock.Value
    Assert-Native04Digest (Join-Path $repo $lock.Name) $lock.Value
}
foreach ($relative in $files.Keys) { Assert-Native04Digest (Join-Path $artifactArchive $relative) $files[$relative] }
foreach ($relative in $files.Keys) {
    $destination = Join-Path $repo $relative
    if ((Get-Wp03PathKind $destination) -eq 'absent') {
        [void][IO.Directory]::CreateDirectory((Split-Path -Parent $destination))
        [IO.File]::Copy((Join-Path $artifactArchive $relative), $destination, $false)
    }
    Assert-Native04Digest $destination $files[$relative]
}

$launcher = Join-Path $repo 'backend\.venv\Scripts\python.exe'
if ((Get-Wp03PathKind (Join-Path $repo 'backend\.venv')) -eq 'absent') {
    $env:UV_CACHE_DIR = $uvCache
    Push-Location (Join-Path $repo 'backend')
    try {
        & $uv sync --locked --offline --no-managed-python --no-python-downloads --link-mode copy --python $python --extra dev
        if ($LASTEXITCODE -ne 0) { throw 'Locked offline Python provisioning failed.' }
    } finally { Pop-Location }
}
Assert-Native04Digest $launcher $launcherSha
```

Use only a fresh or already reviewed checkout-local venv. The launcher digest
is distinct from base CPython 3.12.10 AMD64. The desktop stage checks that the
launcher uses that runtime and loads checkout `aether` and venv `websockets`.
Windows process and listener checks distinguish both PIDs. This is the backend
interpreter, and the AppContainer runtime trust pin remains unset.

Materialize Electron separately (files only) from the 73-entry reviewed
`electron-v44.11.5-win32-x64.zip`. Use a fresh checkout if the destination
already exists without a reviewed runtime tree. Keep a partially extracted
tree as failure evidence.

```powershell
Assert-Native04Digest $electronZip '2938040ee81382bb8a99954425a316fee17f23d55f5be0ef413275f7e793c8af'
$electronDist = Join-Path $repo 'apps\desktop\node_modules\electron\dist'
if ((Get-Wp03PathKind $electronDist) -ne 'absent') { throw 'Electron destination is already occupied.' }
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::ExtractToDirectory($electronZip, $electronDist)
Assert-Native04Digest (Join-Path $electronDist 'electron.exe') $electronSha
```

## 1. Prepare and run read-only preflight — no applications start

Run from the pinned source checkout. This verifies existing build artifacts;
the locked offline build has already run. Leave `project\synthetic-workspace`
absent. The desktop stage alone creates its two synthetic files.

```powershell
$roots = @(& .\tools\windows\New-CampaignRoot.ps1 -Parent $parent -Label native04 |
    Where-Object { $_ -clike 'WP03-CAMPAIGN-ROOT=*' })
if ($LASTEXITCODE -ne 0 -or $roots.Count -ne 1) { throw 'Campaign root was not created.' }
$root = $roots[0].Substring('WP03-CAMPAIGN-ROOT='.Length)
$evidence = Join-Path $root 'evidence'
$preparation = Join-Path $root 'preparation.json'
$vsix = Join-Path $repo 'apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix'

& .\tools\windows\Prepare-Candidate.ps1 -CandidateCommit $candidate -CampaignRoot $root -VerifyExistingArtifacts
if ($LASTEXITCODE -ne 0) { throw 'Candidate verification failed.' }
Assert-Native04DesktopOutputs $repo $candidate (Join-Path $evidence 'desktop-outputs.json') $desktopOutputsSha
& .\tools\windows\Prepare-VSCodeCampaign.ps1 -CampaignRoot $root -VSCodeExe $codeExe `
    -RecordedVSCodeSha256 $codePins.ExpectedVSCodeSha256 -VsixPath $vsix
if ($LASTEXITCODE -ne 0) { throw 'VS Code staging failed.' }
```

Review `evidence\artifacts.json`: candidate, seven outputs and three lockfiles
must match the build record. The build-only record has SHA-256
`97f852741d09833b882796ec5d92876bb23635309726d91ddbe25363cd8c79e3`; the fresh
record has its own timestamp, branch and SHA-256. The stable pins are:

| Input | Expected SHA-256 |
| --- | --- |
| Canonical VSIX, 218,888 bytes | `0edd3d7dc9f6ef0d2bf33b2f23e20225bcf0a6e1ef07b95ecd4f6a2223d0ff1d` |
| 30-entry VSIX content inventory | `6c291e1ab084c119a4bab30aab2efca20f51694354346009beefde8c673863d6` |
| Generated inventory JSON file | `4cdcd08e32fd9871b8a7d046f43d50ec5f8e560f74f38ae807020c8500577f22` |
| `apps/desktop/package-lock.json` | `a895d28c64c8c699ee8f89dfd3bf565c5c26c31e86b60f1baf540489b3668ce6` |
| `apps/vscode-extension/package-lock.json` | `aa8f8fc07284098a14a809e3e0cb974c7e33539bc194e9a361b5a18d3a9d844b` |
| `backend/uv.lock` | `f576e440d6fb72c52204d6afad023d16c0ec759a1b6fba60fd8c1444828313ae` |

Review `preparation.json` (`wp03-vscode-prep/2`): the test marker must be
boolean `false`, the workspace must be absent, and the staged VSIX/settings,
ordinary VS Code baseline and three isolated directories must agree with the
reviewed inputs. Record the two new file hashes from this root after review:

```powershell
$artifactsSha = Get-Sha256 (Join-Path $evidence 'artifacts.json')
$preparationSha = Get-Sha256 $preparation
$vscode = @{
    PreparationRecordPath = $preparation
    ExpectedPreparationRecordSha256 = $preparationSha
    ExpectedCandidateCommit = $candidate
}
& .\tools\windows\Start-VSCodeCampaign.ps1 @vscode @codePins -PreflightOnly
```

Require `C1 preflight passed (preparation evidence only)` before requesting
desktop authorization. Keep the fresh `artifacts.json` and `preparation.json`
hashes with the owner decision.

## 2. Owner checkpoint: isolated Electron and authenticated backend startup

Authorize desktop startup separately after reviewing §1 and the runtime pins.
Use a clean process environment without fixture, controlled Git, Phase 3,
review-seed, model or runner authority. The script creates the exact synthetic
workspace and original `launch-contract.json`, then proves profile/storage
containment, authenticates hello and a synthetic ping, and binds the process
identities. Port 47652 must still be free.

```powershell
& .\tools\windows\Start-IsolatedSession.ps1 -CampaignRoot $root -CandidateCommit $candidate `
    -ExpectedPreparationRecordSha256 $preparationSha -ExpectedArtifactsSha256 $artifactsSha `
    -ExpectedDesktopOutputsSha256 $desktopOutputsSha -ExpectedElectronSha256 $electronSha `
    -ExpectedPythonSha256 $pythonSha -ExpectedPythonLauncherSha256 $launcherSha -AcknowledgeNotAuthorized
if ($LASTEXITCODE -ne 0) { throw 'Desktop startup failed; see failure handling.' }
```

Review `desktop-attempt.json`, `artifact-identity.json`, `session.json`,
`desktop-startup.json`, `desktop-outputs.json` and `desktop-verified.json` under
`evidence\`. Confirm the pinned Electron, launcher and runtime identities and
the workspace inventory of `metadata.txt` and `notes.md` in the original
launch contract. Match file hashes to `WP03-LAUNCH-CONTRACT-SHA256` and
`WP03-DESKTOP-VERIFICATION-SHA256` in the launch output. Keep the desktop open.

```powershell
$launchSha = Get-Sha256 (Join-Path $evidence 'launch-contract.json')
$desktopSha = Get-Sha256 (Join-Path $evidence 'desktop-verified.json')
$vscode.ExpectedLaunchContractSha256 = $launchSha
$vscode.ExpectedDesktopVerificationSha256 = $desktopSha
$stop = @{
    CampaignRoot = $root
    ExpectedCandidateCommit = $candidate
    ExpectedPreparationRecordSha256 = $preparationSha
    ExpectedLaunchContractSha256 = $launchSha
    ExpectedDesktopVerificationSha256 = $desktopSha
    GracefulTimeoutSeconds = 60
}
& .\tools\windows\Start-VSCodeCampaign.ps1 @vscode @codePins -PreflightOnly
```

Require the same preflight pass with the original launch contract bound.

## 3. Owner checkpoint: bounded isolated CLI installation

Authorize CLI install after reviewing desktop startup and preflight. This
invokes only pinned `Code.exe` in Node mode, with all three directory flags
(`--user-data-dir`, `--extensions-dir`, `--shared-data-dir`). The install and
list invocations each have a 90-second deadline and both must exit 0. A timeout
is a failed attempt and leaves the CLI exit unverified.

```powershell
& .\tools\windows\Start-VSCodeCampaign.ps1 @vscode @codePins `
    -InstallExtension -AuthorizeInstall -InstallTimeoutSeconds 90
```

Require `WP03-INSTALL-RECEIPT-SHA256` and review `vscode-install-attempt.json`
and `vscode-install.json`. Look for exactly
`aether-private.aether-private-companion@0.1.0`, the 28 payload files and the
reviewed VS Code `__metadata`/`extensions.json` transformation, with hashes and
unchanged ordinary state. Confirm this receipt binds the already reviewed
preparation, original launch contract, processes, paths and staged settings.

```powershell
$installSha = Get-Sha256 (Join-Path $evidence 'vscode-install.json')
$vscode.ExpectedInstallReceiptSha256 = $installSha
```

## 4. Owner checkpoint: isolated VS Code GUI

After the install review, record a distinct GUI authorization for the
disposable SID. The stage revalidates the install and starts only the
three-directory window for `<root>\project\synthetic-workspace`. Its pinned
argv/settings disable updates, sync, telemetry, crash reporting and the listed
Git/GitHub/Copilot extensions, and omit adding the folder to recent entries.

```powershell
& .\tools\windows\Start-VSCodeCampaign.ps1 @vscode @codePins `
    -LaunchGui -AuthorizeGuiLaunch -ExpectedDisposableWindowsUserSid $disposableSid
```

Require `WP03-GUI-RECEIPT-SHA256` and review `vscode-gui-attempt.json`,
`vscode-gui-process.json` and `vscode-gui.json` against the install digest,
exact argv, SID, workspace and verified process identity. If VS Code requests
workspace trust, scope it only to this exact synthetic folder. Open the
existing `metadata.txt` inside that folder without editing it. Keep both
verified windows open. A listener or foreign process at this point is a failure.

```powershell
$guiSha = Get-Sha256 (Join-Path $evidence 'vscode-gui.json')
$vscode.ExpectedGuiReceiptSha256 = $guiSha
```

## 5. Owner checkpoint: registration, one credential and metadata proof

Give separate pairing authorization only after reviewing the GUI receipt. The
authorization is single-use and expires after ten minutes or when shutdown
begins. `Test-IsolatedPairing.ps1` is a legacy transport probe and refuses
Native-04 roots.

```powershell
& .\tools\windows\Start-VSCodeCampaign.ps1 @vscode @codePins -AuthorizePairing
```

Require `WP03-PAIRING-AUTHORIZATION-SHA256`. Review
`evidence\vscode-pairing-authorized.json` against the GUI/session/workspace
pins, then record its hash and compare it to the reported marker.

```powershell
$authorizationSha = Get-Sha256 (Join-Path $evidence 'vscode-pairing-authorized.json')
```

Take the following UI steps promptly; the credential's five-minute expiry
must fit inside the ten-minute authorization.

1. In AETHER's **Metadata-only VS Code campaign**, choose **Register synthetic
   workspace…**. Check the path is exactly `<root>\project\synthetic-workspace`
   and choose **Register metadata-only workspace**. Require successful
   observation-only registration before creating a credential.
2. Choose **Create one-time VS Code pairing code…**, then **Copy pairing
   code**. In the isolated VS Code window run **AETHER: Connect Companion**,
   paste into its password field and confirm **Pair**. Use this credential once
   in that window. Keep it out of scripts, transcripts, screenshots, chat,
   and evidence. **Cancel** in the desktop dialog or **Cancel unused pairing
   code** revokes the unused code; decline, expiry or failure ends this attempt.
3. The companion publishes a metadata observation on connect. With the exact
   synthetic editor active, choose **Acknowledge authenticated metadata…** in
   AETHER, review its editor URI, version and SHA-256, and choose **Acknowledge
   metadata only**. The Native-04 path does not use the generic extension
   inspection picker. Source text, diagnostics, changes, Git inspection,
   models and project execution are out of scope; their refusals were exercised
   in the synthetic tests.
4. While the connection and observation remain current, verify the
   authenticated acknowledgment. Leave the companion connected; the cleanup
   stage needs to observe the listener before removal.

```powershell
& .\tools\windows\Start-VSCodeCampaign.ps1 @vscode @codePins -VerifyMetadata `
    -ExpectedPairingAuthorizationSha256 $authorizationSha
```

Require `WP03-METADATA-RECEIPT-SHA256`. Review `metadata-ack.json` and
`vscode-metadata.json`: exact editor URI and disk hash, current observation,
launch and receipt digests, and both disclosure flags (`includeSource` and
`includeDiagnostics` in the acknowledgment; `source` and `diagnostics` in the
receipt) `false`. The local TCP tuple must bind the verified VS Code extension
host to port 47652 of the authenticated CPython runtime PID, distinct from the
venv launcher PID.

## 6. Owner checkpoint: graceful-only cleanup and preservation

Review the metadata receipt, authorize cleanup, and leave both windows open
for the script's own close requests. Do not disconnect or close either window
first. Use the same clean source checkout and independently reviewed receipt
hashes from this attempt.

```powershell
$metadataSha = Get-Sha256 (Join-Path $evidence 'vscode-metadata.json')
& .\tools\windows\Stop-IsolatedSession.ps1 @stop -GracefulOnly `
    -ExpectedInstallReceiptSha256 $installSha -ExpectedGuiReceiptSha256 $guiSha `
    -ExpectedMetadataReceiptSha256 $metadataSha
```

Require exit `0`, `WP03-STOP-RECEIPT-SHA256`, `status: clean`,
`termination: normal-exit` and `graceful: true`. Review
`native04-stop-attempt.json`, `backend-exit.json` and
`native04-stop.json` together: same launch and backend instance, authenticated
shutdown acknowledgment, accepted close requests followed by observed exit
times and codes, no survivors, listener removed, immutable evidence and
workspace, installed extension, staged files and ordinary state preserved.
Record the shutdown receipt hash, end the console transcript with
`Stop-Transcript`, and retain the entire root, transcript, decisions and hashes.

### Incomplete or failed attempt

End the operational sequence on any refusal, error, cancellation, unexpected
exit, changed file, wrong process, unexpected prompt or expired authorization.
Keep the environment disconnected. Preserve both the root and the first
failure, including any still-running process evidence. No repeated launch,
install, authorization or shutdown in the same root.

After independent cleanup authorization, an incomplete attempt can use
`-IncompleteAttempt` only with verified desktop preparation/launch/startup
pins (`$stop`). Include a reviewed install receipt whenever it exists. If any
GUI attempt, process or GUI receipt exists, supply a reviewed full GUI receipt
or, if full GUI verification did not complete, an independently pinned
`vscode-gui-process.json` that binds the install, SID and exact launch attempt.
An attempt file alone or an unpinnable process identity is insufficient.
If required evidence is absent or invalid, preserve and report it; this script
cannot verify that cleanup. Never substitute a PID or kill by name.

```powershell
$partial = @{}
# Use the originally reviewed pins for evidence that exists; choose at most one GUI pin.
# $partial.ExpectedInstallReceiptSha256 = $installSha
# $partial.ExpectedGuiReceiptSha256 = $guiSha
# $partial.ExpectedGuiProcessSha256 = Get-Sha256 (Join-Path $evidence 'vscode-gui-process.json')
# $partial.ExpectedMetadataReceiptSha256 = $metadataSha  # only with full GUI receipt
& .\tools\windows\Stop-IsolatedSession.ps1 @stop @partial -GracefulOnly -IncompleteAttempt
```

Record `unexpected-exit`, `internal-fallback`, `already-absent`,
`graceful-timeout`, `stale-session` or `unknown-termination` as a non-pass.
An incomplete attempt remains a non-pass even if cleanup observes a normal
exit. `scriptUsedForcedTermination: false` describes only the script's actions.
External force is a distinct outcome when independently established;
disappearance and exit codes alone do not attribute it. Do not force a process
to exit or relabel a timeout as success. Review surviving processes and
unverified identities separately and retain the original evidence.

A complete run can establish Native-04 metadata-only acceptance for this one
candidate after owner review. The Master Spec's selected source, diagnostics,
Git, approved patch application, runner, model and pinned-corpus gates remain
separate.
