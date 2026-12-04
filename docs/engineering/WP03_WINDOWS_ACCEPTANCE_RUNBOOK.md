# WP03 — Metadata-Only Windows Acceptance Runbook (executable)

**Status: PREPARED / NOT AUTHORIZED / NOT RUN.**

The scripts in `tools/windows/` implement the metadata-only acceptance campaign.
They are executable procedure, not a checklist. No stage has been executed on
Windows by the project; the repository does not authorize a run. A green local
run is the owner's own evidence and authorizes nothing on its own.

This runbook supersedes the *descriptive* gates in
`WP03_WINDOWS_ACCEPTANCE.md` for the metadata-only campaign. That document is
retained as the historical specification of the five campaigns.

---

## 0a. Build-only re-run (no campaign, no launch)

Use this when you need to know whether the candidate **builds and packages on
Windows** and nothing more. It answers one question - do the dependency,
typecheck, test and packaging steps succeed on the owner host - and it
deliberately produces **no** acceptance evidence.

The distinction matters because a build-only run is cheap enough to repeat per
candidate, whereas a campaign is not, and the two are easy to conflate. A green
build-only run is **not** a campaign result, **not** a syntax result and **not**
authorization. It does create a campaign root (the scripts require a real
layout) and it does package the VSIX, but it does not install it, launch the
app, or touch the metadata-only workspace.

```powershell
Set-Location <repo>\tools\windows

# The build-only root must be a *real* metadata-only campaign layout: the
# scripts refuse a bare directory, because Get-CampaignLayout requires the
# marker name and an existing project/ + storage/ pair. So create one, then
# never launch from it.
.\New-CampaignRoot.ps1 -Parent D:\aether-buildonly -Label buildonly
# -> prints the root but does NOT return it as an object; copy the path by
#    hand into $root. Do not capture the script's output: it is decorated
#    console text, and assigning it silently gives you a string array.
$root = 'D:\aether-buildonly\AETHER-Phase2-MetadataOnly-buildonly-<timestamp>'  # <- paste

# Stage 1 identity + toolchain, Stage 2 build, Stages 3-4 packaging.
.\Prepare-Candidate.ps1 -CandidateCommit <40-hex sha> -CampaignRoot $root

# Then read, and compare against what you reviewed:
Get-Content (Join-Path $root 'evidence\artifacts.json')
```

Then **stop**. Do not run `Start-IsolatedSession.ps1`, `Stop-IsolatedSession.ps1`
or `Invoke-MetadataOnlyCampaign.ps1`; those are campaign stages and their output
would be misread as acceptance evidence. Delete the build-only root afterwards
so it can never be adopted as a campaign:

```powershell
Remove-Item -LiteralPath $root -Recurse -Force
```

(The scripts refuse to reuse a root, so leaving it behind cannot silently
contaminate a later campaign - but a stale root is still confusing evidence.)

What a build-only run does and does not establish:

| | |
| --- | --- |
| Establishes | The candidate's dependency install, typecheck, unit tests and packaging succeed on the owner's Windows host and toolchain |
| Does **not** establish | Syntax validity of the PowerShell scripts - that is `Test-ScriptSyntax.ps1`, separate and mandatory per candidate |
| Does **not** establish | Anything about isolation, launch, storage separation, the sustained-session check or the channel endpoint |
| Does **not** establish | Any acceptance claim; `WP03_STATUS.md` stays "not accepted" either way |

If the build fails, stop and report the failing stage identity from
`artifacts.json`. A build-only failure is still useful evidence; a build-only
success is not acceptance.

---

## 0. Scope and hard limits

In scope: launching the **reviewed candidate** with an **isolated profile**,
an **isolated backend database**, **models/mutations/runner disabled**, against
a **synthetic metadata-only workspace**, then shutting it down and verifying
cleanup.

Out of scope, permanently, for this campaign:

| Not allowed | Why |
| --- | --- |
| Administrator rights / UAC elevation | No stage needs them; elevation would invalidate the evidence |
| PowerShell 7 | The scripts are Windows PowerShell 5.1 only |
| Windows edition upgrade, security-setting changes, firewall or Defender changes | Outside the campaign's authority |
| Model downloads, model startup, remote inference | Metadata-only means *no model at all* |
| Executing project code, Git effects, Phase 3 activation | Each requires separate authorization |
| Creating, approving or mutating a real task | The campaign observes, it does not act |
| Reusing an existing campaign root | Stale state would be indistinguishable from live state |

The scripts enforce these by refusal, not by documentation alone:
`Start-IsolatedSession.ps1` stops if *any* of
`AETHER_PHASE3_AUTHORIZATION`, `AETHER_GIT_EXECUTABLE`,
`AETHER_CODING_ACCEPTANCE_MODEL`, `AETHER_PHASE3_SIMULATED`,
`AETHER_MODEL_ROOT`, `AETHER_MODEL_MANIFEST`, `AETHER_LLAMA_SERVER`,
`AETHER_REVIEW_DB`, `AETHER_REVIEW_NARRATIVE` or `AETHER_REVIEW_DEV_SEED`
is already set in the shell.

---

## 1. Prerequisites the owner must supply

These are **not** downloaded or installed by the campaign.

1. **Windows PowerShell 5.1** (`$PSVersionTable.PSVersion.Major -eq 5`).
2. **Node.js 22.22.3** and **npm 10.9.8** on `PATH`
   (`apps/desktop/package.json` `engines.node` / `packageManager`).
3. **CPython 3.12.10** on `PATH` as `python`.
   This is a hard contract, not a preference: `apps/desktop/electron/backend-client.ts`
   refuses any backend whose `channel.hello` reports a different
   `pythonVersion`. `Prepare-Candidate.ps1` fails with exit 11 rather than
   build a launch that cannot handshake.
   - This is the *dev* interpreter. It is **not** the embeddable AppContainer
     runtime (`python-3.12.10-embed-amd64.zip`), which remains unprovisioned,
     unexecuted and unpinned.
4. **Git** on `PATH` (used only for `rev-parse` / `status --porcelain`).
5. The exact reviewed checkout at the exact candidate commit, with a clean tree.
6. A scratch drive location created by the owner, e.g. `D:\aether-campaign`.

> The repository's backend `pyproject.toml` requires Python `>=3.11`, which is
> why CI can run on 3.11. The *desktop handshake* is stricter and pins 3.12.10.
> Do not conflate the two.

---

## 1b. What the launch actually is

The campaign runs the **ordinary** backend entry point, not the
fixture/controlled one. It sets exactly:

| Variable | Value |
| --- | --- |
| `AETHER_METADATA_ONLY_LAUNCH` | `1` (presence requests the mode; `0` also does) |
| `AETHER_APP_DB` | `<campaign root>\storage\tasks.sqlite3` |
| `AETHER_DEV_PYTHON` | absolute path to the pinned 3.12.10 interpreter |
| `AETHER_DEV_PYTHON_VERSION` | `3.12.10` |

It must **not** set `AETHER_ACCEPTANCE_MODE`, `AETHER_FIXTURE_DB`,
`AETHER_PHASE3_AUTHORIZATION`, `AETHER_GIT_EXECUTABLE`, `AETHER_REVIEW_DB`,
`AETHER_REVIEW_NARRATIVE` or `AETHER_REVIEW_DEV_SEED`. The backend refuses
startup (exit 4, no hello, never ready) if any is present, and the Electron main
process refuses to build the launch spec at all.

The campaign root name is `AETHER-Phase2-MetadataOnly-*`. It is deliberately
**not** `AETHER-Phase2-Fixture-*`: fixture storage carries mutation authority
through `ActivationScope`, and the backend rejects a metadata-only launch
configured with it. Earlier revisions of this runbook created fixture roots,
which the backend would have refused — the campaign could not have run.

## 2. Stage map

| Stage | Script | Produces |
| --- | --- | --- |
| 0 | `New-CampaignRoot.ps1` | fresh `AETHER-Phase2-MetadataOnly-*` root |
| 1 | `Prepare-Candidate.ps1` | checkout + toolchain + dependency proof |
| 2 | `Prepare-Candidate.ps1` | reproducible build outputs |
| 3 | `Prepare-Candidate.ps1` | private VSIX + canonical archive + inventory |
| 4 | `Prepare-Candidate.ps1` | `evidence\artifacts.json` identity record |
| 5 | `Start-IsolatedSession.ps1` | isolation refusal checks, layout, launch-time storage baseline, profile/database separation |
| 6 | `Start-IsolatedSession.ps1` | isolated launch + `evidence\session.json` |
| 6a | `Start-IsolatedSession.ps1` | **sustained-session check** - process survives every sample in the window, and a real WebSocket upgrade reaches the channel endpoint |
| 7 | `Stop-IsolatedSession.ps1` | graceful shutdown |
| 8 | `Stop-IsolatedSession.ps1` | listener + process cleanup verdict |

`Invoke-MetadataOnlyCampaign.ps1` runs 0→8 with a mandatory human checkpoint
between preparation and launch.

Stage 6a is worth reading carefully, because it is the stage most likely to be
oversold. The sustained check samples the process repeatedly and fails on the
**first** sample that does not survive; the endpoint check performs a real
WebSocket 101 handshake against the channel listener. It does **not** prove an
authenticated request succeeds: the extension channel requires a pairing key
the launcher does not hold, by design. Treat 6a as "the process stayed up and
the endpoint answered an upgrade", not as "the session is ready".

For a build-only run with none of stages 5-8, see §0a.

---

## 3. Manual procedure

```powershell
Set-Location <repo>\tools\windows

# Stage 0 - create a fresh, isolated campaign root.
.\New-CampaignRoot.ps1 -Parent D:\aether-campaign -Label cp13
# -> prints the root; copy it.

# Stage 1-4 - prepare artifacts and record their identities.
.\Prepare-Candidate.ps1 -CandidateCommit <40-hex sha> -CampaignRoot <root>

# READ <root>\evidence\artifacts.json and compare with what you reviewed.
# The canonical VSIX digest is the value to write down and quote.

# Stage 6-11 - isolated launch.
.\Start-IsolatedSession.ps1 -CandidateCommit <same sha> -CampaignRoot <root> `
    -AcknowledgeNotAuthorized

# Stage 12-13 - shutdown and verified cleanup.
.\Stop-IsolatedSession.ps1 -CampaignRoot <root>
```

Or, end to end:

```powershell
.\Invoke-MetadataOnlyCampaign.ps1 -CandidateCommit <sha> -Parent D:\aether-campaign `
    -Label cp13 -AcknowledgeNotAuthorized
```

---

## 4. What "verified" means here

The campaign never claims success because a window appeared. Each property has
exactly one supporting observation:

| Property | Observable |
| --- | --- |
| Exact artifacts | SHA-256 of each launch artifact equals `artifacts.json`, re-verified **before** `Start-Process` |
| Exact source | `git rev-parse HEAD` equals the candidate; `git status --porcelain` is empty |
| Isolated Electron data | Process started with `--user-data-dir=<root>\electron-user-data` |
| Isolated backend DB | `<root>\storage\tasks.sqlite3` exists inside the root; the real `%APPDATA%\aether\tasks.sqlite3` hash is unchanged before/after |
| Models disabled | No `AETHER_MODEL_*` in the launch environment; the shell must not have them either |
| Mutations/runner disabled | `AETHER_PHASE3_AUTHORIZATION` and `AETHER_PHASE3_SIMULATED` absent |
| Synthetic workspace | Only non-executable files under `<root>\project\workspace` |
| Listener lifecycle | `127.0.0.1:47652` free before launch, owned by the campaign tree while running, free after |
| Normal shutdown | `CloseMainWindow()` and the tree exits within the deadline; a forced kill is recorded as failure |
| Cleanup | No recorded pid survives; port has no owner |

Note that the application deliberately logs nothing secret-bearing, so the
campaign never parses application logs for verdicts.

### 4.1 VSIX identity and reproducibility

`vsce package` stamps `extension.vsixmanifest` and `[Content_Types].xml` with
the packaging clock, so **two builds of identical content produce different
raw digests**. `scripts/canonicalize-vsix.mjs` re-emits the archive with fixed
timestamps and emits a per-entry content inventory.

- `artifact:canonicalize` → `*.canonical.vsix`, `*.inventory.json`, `*.canonical.sha256`
- `artifact:verify` → re-derives the inventory and compares to the recorded one
- Three consecutive builds produce the same canonical digest
  (`46a5c54e…` for the current content) and the same inventory digest.

Record the **canonical** digest. The raw digest is recorded too, but it is
expected to differ between builds and is not an identity.

---

## 5. Exit codes

| Code | Meaning |
| ---: | --- |
| 0 | stage verified |
| 10 | source checkout is not the reviewed candidate / tree not clean |
| 11 | tool missing or version not locked |
| 12 | dependency integrity check failed |
| 13 | build failed |
| 14 | VSIX packaging / inventory / reproducibility check failed |
| 15 | source no longer matches the reviewed contract |
| 20 | environment refused (forbidden variable, bad layout, port in use) |
| 21 | artifact identity does not match the prepared record |
| 22 | Electron did not start |
| 23 | no process identity, or an unhashable one (ownership cannot be established) |
| 24 | backend readiness not sustained, or listener ownership/isolation unproven |
| 25 | synthetic workspace drifted during the campaign |
| 26 | checkout not clean, or HEAD moved during the campaign |
| 30 | graceful shutdown did not complete; tree was terminated |
| 34 | cleanup uncertain: a process could not be proven campaign-owned and was left running |
| 35 | ownership unverified: the root identity could not be re-established before shutdown |
| 31 | a listener survived cleanup |
| 32 | data containment breach |
| 33 | no session record to stop |
| 40 | invalid parent/label, or campaign root already exists |

---

## 6. Failure handling

| Symptom | Cause | Action |
| --- | --- | --- |
| exit 22, Electron exits immediately | missing/invalid metadata-only database | the backend refuses to start rather than fall back — check the root name carries `AETHER-Phase2-MetadataOnly-` and that `storage\` exists |
| exit 4 from the backend, never ready | the launch contract was refused | a fixture/authority variable is present, or the database is not a metadata-only campaign path. The launch must not be "fixed" by loosening the backend |
| exit 34 | a process survived that could not be proven campaign-owned | this is the *safe* outcome. Record it; do not add a broader kill |
| exit 35 | identity could not be re-established | a stale or recycled pid. Nothing was signalled |
| exit 21 | rebuild since preparation | re-run `Prepare-Candidate.ps1` |
| exit 15 | checkout drifted from the contract | review the drift; do not edit the script constants to match |
| exit 20, port in use | another AETHER instance | stop it; the campaign will not share a port |
| exit 30 | application hung on quit | record it; this is a finding, not a flake |

Never "fix" a failing stage by loosening a check in the scripts. The constants
are asserted against repository authority by
`backend/tests/test_wp03_windows_acceptance_scripts.py`.

---

## 7. Evidence to return

1. `evidence\artifacts.json` (full file)
2. `evidence\launch-contract.json` (full file)
3. `evidence\session.json`
4. `evidence\campaign.jsonl`
5. The canonical VSIX digest and the inventory digest
6. `$PSVersionTable`, `node --version`, `npm --version`, `python --version`

A run is only reportable with all seven. A partial run is reported as partial.

---

## 8. Known limitations (do not overclaim)

- **Not executed.** No Windows host was available during Checkpoint 13. The
  scripts are guarded by static/structural tests only; the first real run will
  be the owner's.
- **PowerShell 5.1 parsing is not verified by CI.** The development host has no
  PowerShell, so the `.ps1` files are not syntax-checked by any automated gate.
  Treat a first run as a shakedown and report any parse error verbatim.
- **`CloseMainWindow()` can fail if the window is hidden.** The stop stage
  records this and continues to the deadline rather than guessing a signal.
- **The desktop `--user-data-dir` switch is the isolation mechanism.** It is a
  Chromium switch honoured by Electron; the application does not call
  `app.setPath()`.
- **VS Code isolation is recorded, not exercised.** The campaign prepares
  `vscode-user-data` / `vscode-extensions` directories and the VSIX inventory,
  but extension host behavior is not part of the metadata-only launch.
- **No Windows-native race resistance is claimed.** POSIX concurrency tests do
  not transfer to NTFS or to AppContainer token semantics.
