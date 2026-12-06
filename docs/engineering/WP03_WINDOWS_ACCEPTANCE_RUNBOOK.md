# WP03 — Metadata-Only Windows Acceptance Runbook (executable)

**Status: PREPARED / NOT AUTHORIZED / NOT RUN.**

The scripts in `tools/windows/` implement the metadata-only acceptance campaign.

## 0.1 What each campaign does and does not establish

Three different things are easy to conflate. They are not interchangeable.

| Campaign | Driver | Establishes | Does **not** establish |
| --- | --- | --- | --- |
| Metadata-only Electron launch | `Invoke-MetadataOnlyCampaign.ps1` | Isolation, startup, storage redirection, ownership, cleanup | Any VS Code extension-host integration. It launches Electron only. |
| Authenticated extension exchange | Owner, manually, in a running isolated session | That a paired VS Code companion can exchange evidence over the authenticated channel | Native Phase 3 acceptance, or any mutation authority |
| Native Phase 3 acceptance | `WP03_RUNNER_ISOLATION.md` runner | Native observation and control | Requires the native runner, which is **UNAVAILABLE** |

**Native runner state: UNAVAILABLE.** No native Phase 3 acceptance can be run
from this checkout, and nothing in the metadata-only campaign substitutes for it.
**Trusted runtime pin: UNSET.** Stage capability, but do not claim provenance.

**The metadata-only driver launches Electron, not VS Code.** It stages the VSIX and
records its identity, and it never installs or starts an extension host. Reading a
green metadata-only campaign as "native extension integration passed" would be
wrong: no extension-host session has been exercised.

**`RecordedVSCodeSha256` is a VS Code executable identity parameter, not an
AppContainer runtime trust pin.** Supplying it pins which `Code.exe` the campaign
may copy into the isolated layout. It says nothing about which runtime the
extension executes under, and it is not the trusted-runtime provenance gate. That
gate remains **unset**; `appcontainer-capability-probe.ps1` can probe capability,
but probing is not a pin.

### 0.1.1 Checkpoints in a metadata-only campaign

The launch stage no longer requires a channel listener up front, because the
listener does not exist until the owner pairs. Production starts `CodingTransport`
lazily inside `create_pairing_code()`
(`backend/aether/channel/service.py`), reached from the desktop's
`desktop:vscode-pairing` IPC handler and the renderer's **Pair private VS Code
companion** button. A campaign that demanded port 47652 before that click was
asking to observe the consequence of a step it had not yet reached.

| # | Checkpoint | Who | Command | Evidence | Exit |
| --- | --- | --- | --- | --- | --- |
| 1 | Isolated Electron and backend startup, plus profile containment, storage separation and workspace integrity | script | `Start-IsolatedSession.ps1` | process alive, database inside campaign root, ordinary storage and workspace baselines unchanged, no foreign listener | 22/23/24/25/32 |
| 2 | Owner-authorized evidence-only pairing | **owner, in the UI** | *none* | `launch` evidence `awaiting-pairing` | 0 |
| 3 | Listener ownership and sustained WebSocket readiness | script | `Test-IsolatedPairing.ps1` | `channel-sustained` with sample counts | 40–49 |
| 4 | Authenticated isolated VS Code metadata exchange | **owner, manually** | *none* | extension-side records | - |
| 5 | Disconnect, invalidation, shutdown, verified cleanup | script | `Stop-IsolatedSession.ps1` | cleanup verification | 30–35 |

**Verify the contracts before anything is prepared.** `Test-CampaignContract.ps1`
parses every campaign script with the real Windows PowerShell 5.1 parser and
exercises `Get-StorageFingerprint`, `Compare-StorageFingerprint` and
`Compare-WorkspaceInventory` against synthetic files. It starts no Electron or
VS Code process. It exists because the repository's own tests run on Linux without
PowerShell and can only read the scripts as text — they cannot establish that a
script parses or that a runtime data contract holds.

**Each checkpoint is a separate invocation, and only one of them launches.**
`Start-IsolatedSession.ps1` has no resume mode: it reaches its port precheck, its
`Start-Process` call and its `session.json` write before anything else could
branch, so a second invocation used to either refuse at the port check or start a
second isolated instance and overwrite the first session's records. The resume
parameter is gone. Checkpoint 3 is `Test-IsolatedPairing.ps1`, which reads the
existing `session.json` and `launch-contract.json`, revalidates the recorded
process by creation time and executable digest, and starts nothing.

Preparation is likewise a separate act: `Invoke-MetadataOnlyCampaign.ps1` prepares
and stops unconditionally, with no countdown into a launch and no automatic
shutdown. The owner invokes the launch stage after reviewing the digests.

**A campaign root is single-use.** `Start-IsolatedSession.ps1` refuses a root that
already holds `session.json` or `launch-contract.json` and exits 27 before
capturing baselines, writing launch evidence or starting a process. A failed
attempt is diagnosed in the evidence it left and then re-attempted in a **fresh**
root; relaunching into the old one would overwrite exactly the records that
explain the failure.

**Database creation is not authenticated readiness.** The isolated database is
written by the first migration, which happens whether or not any channel exists.
Checkpoint 3 therefore requires the listener to be owned by the campaign process
tree *and* to answer a WebSocket upgrade, sustained across samples. Even that is
transport readiness, not authentication: that needs a pairing key the script does
not hold, and is proven by the application's own handshake.
They are executable procedure, not a checklist. No stage has been executed on
Windows by the project; the repository does not authorize a run. A green local
run is the owner's own evidence and authorizes nothing on its own.

This runbook supersedes the *descriptive* gates in
`WP03_WINDOWS_ACCEPTANCE.md` for the metadata-only campaign. That document is
retained as the historical specification of the five campaigns.

---

## 0a. Preparation is not verification

Four separate things are easy to say in one sentence and must not be. Each is
its own command, produces its own evidence record, and establishes its own
result. Nothing in the list implies the next item.

| # | Stage | Command | Establishes | Does **not** establish |
| --- | --- | --- | --- | --- |
| 1 | Source and artifact preparation | `Prepare-Candidate.ps1` | `npm ci`, desktop/extension builds, VSIX packaging on this host | That any test ran, or that the backend's dependencies install |
| 2 | Candidate-local locked dependencies | `Test-CandidateVerification.ps1` §1-5 | The candidate's own `uv.lock` installs under CPython 3.12.10 into a candidate-local environment, with recorded provenance | That any test passed |
| 3 | Pinned test verification | `Test-CandidateVerification.ps1` §6 | The backend suite passes on that interpreter with those exact distributions | Anything native, or anything about the Windows application |
| 4 | Native application acceptance | the campaign stages (`Start-IsolatedSession.ps1` and later) | Isolation, launch, storage separation, sustained session, cleanup | - and it is **not authorized**; see §0 |

`Prepare-Candidate.ps1` performs **stage 1 only**. It does *not* install the
backend's dependencies, does not run `pytest`, does not run desktop tests and
does not run extension unit tests. An earlier revision of this section said it
established that "unit tests succeed on the owner's host". That was false and
is corrected here.

### Stage 1 - source and artifact preparation

```powershell
Set-Location <repo>\tools\windows

# The preparation root must be a real metadata-only campaign layout: the
# scripts refuse a bare directory, because Get-CampaignLayout requires the
# marker name and an existing project/ + storage/ pair. Create one, then never
# launch from it.
.\New-CampaignRoot.ps1 -Parent D:\aether-buildonly -Label buildonly
# -> prints the root but does NOT return it as an object; copy the path by
#    hand into $root. Do not capture the script's output: it is decorated
#    console text, and assigning it silently gives you a string array.
$root = 'D:\aether-buildonly\AETHER-Phase2-MetadataOnly-buildonly-<timestamp>'  # <- paste

.\Prepare-Candidate.ps1 -CandidateCommit <40-hex sha> -CampaignRoot $root
Get-Content (Join-Path $root 'evidence\artifacts.json')
```

No application launch occurs during preparation. **Keep the preparation root.**
Do not delete it recursively after the run: `artifacts.json`, the canonical VSIX
and the inventory are the evidence, and a deleted root cannot be reviewed. If
the root must eventually be removed, archive `evidence/` and the canonical
artifact first.

**Some tests spawn synthetic backend children.** Specifically, the backend
suites that exercise the channel start a real `python -m aether.channel...`
child process against a throwaway database to prove transport behaviour
(`test_phase2_metadata_only_launch.py` and the live-workflow suites). Those
children are the candidate's own code, run with `-P -I`, bound to loopback, and
are not the Windows application. They are covered by stage 3, not stage 1.
Stage 1 spawns no such child; it only builds.

### Stage 2 and 3 - locked dependencies and pinned tests

This runs in an **isolated detached worktree** at the candidate commit, so the
owner's working tree, index and editable backend installation are untouched.

```powershell
Set-Location <repo>\tools\windows

.\Test-CandidateVerification.ps1 `
    -CandidateCommit <40-hex sha> `
    -WorktreeRoot D:\aether-verify\wt-<candidate-prefix>
```

If the isolated worktree has **already been prepared** - the normal case when
the owner has made one by hand, as for CP16 - pass `-AdoptExisting`:

```powershell
.\Test-CandidateVerification.ps1 `
    -CandidateCommit <40-hex sha> `
    -WorktreeRoot D:\AETHER-WP03-Build-<hash>\source `
    -AdoptExisting
```

Adoption is verified, not trusted. The path must share a git common dir with
this repository (so it is a worktree of *this* checkout and not a copy), be
detached, be clean, and be at the candidate. Without the switch, an existing
path is still refused - the script never silently reuses a tree.

It requires, and stops rather than substituting:

- **CPython 3.12.10 exactly, AMD64, 64-bit.** If it cannot be found, the script
  stops. It does not fall back to 3.12, to the newest interpreter, or to the
  host's existing one - a substituted interpreter would make every later
  claim wrong in a way no output would reveal. The version and architecture are
  read *from the interpreter*, not from its path.
- **No interpreter downloads.** `UV_PYTHON_DOWNLOADS=never` and
  `--no-python-downloads` are set, so a missing pinned build is a stop. Without
  them `uv` would fetch one over the network, and the evidence would describe a
  runtime nobody installed deliberately.
- **Restored environment.** Every variable the script sets is captured and put
  back, so the caller's session is not left modified.
- **The candidate's own `uv.lock`.** Installation is `uv sync --locked`, which
  refuses to resolve or update anything. A dependency that no longer satisfies
  the lock is an error, not an upgrade.
- **Unchanged lock.** The lock digest is taken before and after installation
  and compared. `uv.lock` is part of the candidate and may legitimately differ
  from the parent baseline - but it must not change *because of this run*.
- **Provenance without pip.** `uv sync` does not install `pip`, so
  `python -m pip freeze` fails in exactly the environment this creates. The
  distributions come from `uv pip freeze --python`, with an
  `importlib.metadata` fallback, and their digest, the interpreter path and the
  resolved `aether` package location are recorded.
  `aether` must resolve *inside the worktree*: an editable install of another
  checkout would test code the result does not name.

The evidence file is `candidate-verification-<sha12>.json` beside the worktree.
The worktree is deliberately kept for inspection; remove it only after the
evidence has been archived.

### Stage 4 - native application acceptance

Not authorized. See §0 and `WP03_STATUS.md`. Nothing above substitutes for it,
and no stage above may be reported as a Windows acceptance result.

### What the stages do not establish

| | |
| --- | --- |
| Stage 1 | Proves the build packages; nothing about tests |
| Stage 2 | Proves dependencies install; nothing about behaviour |
| Stage 3 | Proves the backend suite passes on 3.11/3.12.10 as run; nothing native, nothing about the Electron app |
| Any stage | Says nothing about the PowerShell scripts' syntax - that is `Test-ScriptSyntax.ps1`, separate and mandatory per candidate |

If a stage fails, stop and report the failing stage identity. A failure is
useful evidence; a green stage 1-3 is not acceptance.

---

## 0. Scope and hard limits

In scope: launching the **reviewed candidate** with an **isolated profile**,
an **isolated backend database**, **no model, no mutation authority and no
runner**, against the **designated synthetic metadata-only workspace**
(`<root>\project\synthetic-workspace`), then shutting it down and verifying
cleanup.

"Disabled" is the wrong word and used to appear here. Nothing in this campaign
is a setting that could be re-enabled: mutation authority is *absent* - the
registered root holds only the metadata capability set, the fixture activation
scope is not present, and the launch contract refuses any environment that
could grant authority. A switch implies a switch that can be flipped; an
absence does not.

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

The scripts enforce these by refusal, not by documentation alone.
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
| Mutation authority absent | No `AETHER_PHASE3_AUTHORIZATION`, no `AETHER_PHASE3_SIMULATED`, no `AETHER_CODING_ACCEPTANCE_MODEL`, and the registered root holds only the metadata capability set - authority is absent, not switched off |
| Synthetic workspace | The designated `<root>\project\synthetic-workspace`, resolved and not a reparse point, holding only non-executable files |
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
- Three consecutive builds produce the same canonical digest and the same
  inventory digest.

Recorded identities for the current extension content - full values, because an
abbreviated digest cannot be checked and tends to drift silently:

| Accepted identity | Value |
| --- | --- |
| Canonical VSIX SHA-256 | `0edd3d7dc9f6ef0d2bf33b2f23e20225bcf0a6e1ef07b95ecd4f6a2223d0ff1d` |
| Inventory SHA-256 (`inventorySha256`) | `6c291e1ab084c119a4bab30aab2efca20f51694354346009beefde8c673863d6` |
| File count | 30 |
| Record | `docs/engineering/WP03_VSIX_ARTIFACT_IDENTITY.json` |

Reproduced independently on Windows and Linux; both platforms produced byte-identical
canonical archives and inventories. `Prepare-VSCodeCampaign.ps1` stops on any
mismatch, and `Start-IsolatedSession.ps1` re-checks the identity at the launch
boundary, so a non-approved artifact cannot reach a campaign.

| Superseded identity | Value |
| --- | --- |
| Canonical VSIX SHA-256 | `a652a5c16fe2029e46f05d2e7b2a247a7bbe13ff8af4bac2ba45169571f215ad` |
| Inventory SHA-256 (`inventorySha256`) | `509e5292a8ceb594accfb824fb8ac2869337365edef4396b8d00dc46d867cebc` |

The superseded digest predates the LF-pinning correction and the content-addressed
canonical form, and is not reproducible with the current toolchain. It is retained
rather than replaced, because an identity edited to match a new observation stops
being evidence. It pins nothing: neither stage accepts it.

These are pinned by `apps/vscode-extension/test/artifact-identity.test.ts` and
must be re-derived, not copied, if the extension content changes. A mismatch is
a difference in content or in the canonicalizer - investigate rather than
overwrite the value.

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
| 36 | absence unobserved: every identity checked out cleanly, but nothing established that the processes had actually gone |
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
