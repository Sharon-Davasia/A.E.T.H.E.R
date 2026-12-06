# WP03 — Native metadata-only acceptance: owner procedure

**Status:** procedure only. Not executed by the agent, not authorized by this
document, and not evidence of acceptance. The owner runs every step.

Candidate this procedure is written against: `c017f4f1f7ee14aac07dd859e9bd4a13f72b8401`,
the commit that corrected campaign resume semantics. Re-derive the candidate at
run time rather than trusting this line; every command below takes the full
40-hex SHA and none accepts an abbreviation.

Substitute the real values for the three placeholders:

| Placeholder | Meaning |
| --- | --- |
| `<SHA>` | the full 40-hex candidate commit |
| `<ROOT>` | the campaign root the driver prints, e.g. `D:\campaigns\AETHER-Phase2-Fixture-metadata-only-01` |
| `<VSCODE>` | the pinned `Code.exe` path, e.g. `C:\Program Files\Microsoft VS Code\Code.exe` |

---

## What this campaign proves, and what it does not

**Proves:** the packaged extension stages into an isolated layout; the Electron
application starts against isolated storage with no ambient authority; the
channel listener appears only when the owner pairs; transport is ready; the
session shuts down leaving nothing behind.

**Does not prove:** native Phase 3 acceptance, AppContainer isolation, real-model
execution, or extension-host integration by itself. The metadata-only driver
**launches Electron, not VS Code**. No shipped script starts a VS Code extension
host — step 6 is a manual owner action, and it is **required** for the
extension-integration gate.

| Gate | State | Why |
| --- | --- | --- |
| Native runner | **UNAVAILABLE** | Native Phase 3 acceptance cannot run at all |
| Trusted runtime pin | **UNSET** | `RecordedVSCodeSha256` pins the *VS Code executable*, not the runtime the extension executes under |
| Real-model execution | **not authorized** | `AETHER_RUN_MODEL_INTEGRATION` must stay unset |
| Extension-integration gate | **requires step 6** | An Electron-only run omits it; a gate run cannot |

---

## Stages are four separate invocations

This is the correction that makes the campaign runnable. Each stage is its own
command, and no stage can perform another's job:

| Stage | Invocation | Starts a process | Can resume |
| --- | --- | --- | --- |
| Prepare | `Invoke-MetadataOnlyCampaign.ps1` | no | — |
| Launch (checkpoint 1) | `Start-IsolatedSession.ps1` | **yes, once** | **no** |
| Pairing verification (checkpoint 3) | `Test-IsolatedPairing.ps1` | **no** | yes, this one |
| Shutdown (checkpoint 5) | `Stop-IsolatedSession.ps1` | no | — |

Do not run the launch stage twice. It has no resume mode: a second invocation
would start a second isolated instance under the same root, overwrite
`session.json` and replace the launch baselines.

---

## Prerequisites

1. **Windows PowerShell 5.1**, standard user. No elevation. Do not change
   Developer Mode, AppContainer, VBS, Memory Integrity or any security setting.
2. **A pinned VS Code installation.** Record its `Code.exe` SHA-256 — it is
   passed to preparation so the staged copy can be verified. This is a file
   identity, not a trust pin.
3. **A campaign root outside your profile**, not a reparse point. The stages
   refuse a root nested in `%USERPROFILE%`.
4. **No native runner assumption.** Nothing here needs it, and nothing here
   substitutes for it.

---

## Step 1 — Syntax validation (no execution)

```powershell
cd <repo>\tools\windows
.\Test-ScriptSyntax.ps1
```

Every `*.ps1` in the directory is parsed, including `Test-IsolatedPairing.ps1`.
A parse failure stops here. This proves syntax only, never behaviour.

## Step 2 — Preparation (cannot launch)

```powershell
.\Invoke-MetadataOnlyCampaign.ps1 `
    -CandidateCommit <SHA> `
    -Parent D:\campaigns `
    -Label metadata-only-01 `
    -AcknowledgeNotAuthorized
```

This prepares, verifies and **stops**. The driver has no launch path: the
countdown that used to fall through into the launch has been removed, and it
cannot reach `Start-Process`. It writes `evidence\owner-decision.json` with
`"action": "preparation-only"`.

Preparation enforces the accepted artifact identity:

- the canonical VSIX digest must equal the accepted value, or it stops;
- every inventory entry is opened from the archive and its size and SHA-256
  recomputed, so a stale `inventorySha256` field cannot pass;
- the archive must contain nothing the inventory does not describe;
- the inventory digest is recomputed from its own entries and must match both
  its recorded field and the accepted value.

Expected canonical digest:

```
0edd3d7dc9f6ef0d2bf33b2f23e20225bcf0a6e1ef07b95ecd4f6a2223d0ff1d
```

**If preparation stops on an identity mismatch: stop the campaign.** Do not edit
the record, the inventory or the pin to make it pass. Capture both digests and
report them.

## Step 3 — Review, then launch (checkpoint 1)

Read `evidence\artifacts.json`: confirm `extension/vsix/canonical` is the digest
above and `candidateCommit` is the commit you intended. Nothing has launched.

```powershell
.\Start-IsolatedSession.ps1 `
    -CampaignRoot <ROOT> `
    -CandidateCommit <SHA> `
    -AcknowledgeNotAuthorized
```

This stage launches Electron **once**, records process ownership immediately,
and verifies, in this order, before it reports anything:

1. artifact identity and the approved digest, at the launch boundary;
2. the source tree is still the candidate;
3. the isolated database was created inside the campaign root;
4. Electron is running with the campaign profile, and profile and database are
   canonically contained by the campaign root;
5. ordinary application storage is untouched compared with the pre-launch
   baseline;
6. the synthetic workspace hashes are unchanged;
7. no foreign process owns port 47652.

Then it stops with status `awaiting-pairing` and **exit 0**, leaving the session
running. It does not require a listener: nothing is listening yet, and that is
correct — production creates the listener only when you pair.

## Step 4 — Pair (checkpoint 2, your action)

In the isolated desktop window:

1. Confirm the window is the isolated instance, not your daily driver.
2. Click **Pair private VS Code companion**.
3. Read the one-time code in the dialog.

**Do not record the code.** Not in a terminal, a chat, a log, a screenshot of
this document, or `evidence\`. It is a session credential and must stay
transient. You will type it into VS Code in step 6; that is its only destination.

## Step 5 — Verify transport readiness (checkpoint 3)

```powershell
.\Test-IsolatedPairing.ps1 `
    -CampaignRoot <ROOT> `
    -CandidateCommit <SHA> `
    -AcknowledgeNotAuthorized
```

This stage **starts nothing**. It reads the existing `session.json` and
`launch-contract.json`, and refuses to continue if either is missing, has the
wrong schema, names another candidate, or describes another campaign root.

It revalidates the recorded Electron process by creation time and executable
digest — a pid alone is not an identity. It then verifies, for a sustained
window (default 15 s, `-ObservationSeconds`):

- the recorded process is alive and still matches its recorded identity;
- campaign storage is present, canonically contained, and separate from
  ordinary storage;
- the ordinary storage baseline and the workspace baseline still reproduce the
  values recorded before launch;
- port 47652 has a listener owned by the campaign's process tree, and the
  endpoint completes a WebSocket upgrade.

A foreign listener is reported distinctly (exit 48) from "nothing answered"
(exit 47). A missing or stale session is refused (exit 40–46), never repaired.

**What this does not prove:** that the client authenticated. The stage holds no
pairing key and requests none. The handshake is the application's evidence.

## Step 6 — Isolated VS Code exchange (checkpoint 4, required for the gate)

No script performs this. Do it only after step 5 passes.

**Install into the isolated profile — never your default profile:**

```powershell
& <VSCODE> `
    --user-data-dir <ROOT>\vscode-user-data `
    --extensions-dir <ROOT>\vscode-extensions `
    --install-extension <ROOT>\artifacts\aether-private-companion-0.1.0.canonical.vsix
```

**Start the isolated instance and open the synthetic workspace:**

```powershell
& <VSCODE> `
    --user-data-dir <ROOT>\vscode-user-data `
    --extensions-dir <ROOT>\vscode-extensions `
    <ROOT>\project\synthetic-workspace
```

Both flags are required. Omitting `--extensions-dir` writes into your real
extensions directory, which breaks the isolation this campaign is measuring.

**Connect:** the extension prompts for the pairing code. Type the code from
step 4. Do not paste it from anywhere it was stored — it was never stored.

**Observe and record, in your own notes, not in the repository:**

- whether the extension reports a connected state;
- the extension's own output channel lines for the handshake;
- any error text verbatim, with the timestamp;
- whether the synthetic workspace shows the expected read-only metadata;
- that no edit, command execution or approval prompt appeared.

**If this step is skipped, you must state in the report: "native extension
integration was not exercised."** A narrower Electron-only campaign may omit
step 6 — the extension-integration gate may not.

**Disconnect:** close the isolated VS Code window. Do not sign in, do not sync
settings, do not install anything else into the isolated extensions directory.

## Step 7 — Shutdown and verified cleanup (checkpoint 5)

```powershell
.\Stop-IsolatedSession.ps1 -CampaignRoot <ROOT>
```

The session record is the only thing trusted for cleanup: process handles are
re-enumerated and identity-revalidated, never matched by name or a stale pid
list. The stage requests a graceful close and treats a forced termination as a
**failure**, not a success.

Confirm it reports: normal shutdown, no listener remains on 47652, the ordinary
storage baseline unchanged against the pre-launch capture, the synthetic
workspace baseline unchanged, and no surviving processes.

---

## Stop conditions

Stop and report — do not proceed — if any of these occur:

- artifact identity mismatch at any stage;
- a listener on 47652 owned by a process outside the campaign tree;
- a listener present **before** you paired (either a stale process, or something
  started the transport outside your action);
- the Electron process exits during any sustained window;
- the database appears outside the campaign root;
- the ordinary storage baseline changes at any point;
- any prompt for elevation, Developer Mode, or a security-setting change;
- the pairing code appears in any log, transcript, screenshot or evidence file.

## What must appear in the acceptance report

- candidate SHA, parent, tree, and verified remote SHA;
- the canonical VSIX digest and inventory digest actually observed;
- per-checkpoint outcome with evidence file names;
- whether step 6 was performed, and explicitly if it was not;
- the extension's own handshake evidence, if step 6 was performed;
- every skipped or refused step with its reason;
- an explicit statement that native Phase 3 acceptance, AppContainer isolation,
  real-model execution and the pinned bug corpus were **not** exercised.

A green metadata-only campaign is one gate. It is not Phase 4 acceptance.
