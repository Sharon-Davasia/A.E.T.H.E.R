# WP03 — Native metadata-only acceptance: owner procedure

**Status:** procedure only. Not executed by the agent, not authorized by this
document, and not evidence of acceptance. The owner runs every step.

Candidate this procedure is written against: `9c02f40` (tree `c2aedfe`), the
commit that corrected campaign orchestration. Re-derive the candidate at run time
rather than trusting this line.

---

## What this campaign proves, and what it does not

**Proves:** the packaged extension can be staged into an isolated layout, the
Electron application starts against isolated storage with no ambient authority,
the channel listener appears only when the owner pairs, and the session shuts
down leaving nothing behind.

**Does not prove:** native Phase 3 acceptance, AppContainer isolation, real-model
execution, or that a VS Code extension host successfully exchanged evidence. The
metadata-only driver launches **Electron, not VS Code**; no extension host is
started by any shipped script.

Three gates are outside this campaign and remain outstanding:

| Gate | State | Why |
| --- | --- | --- |
| Native runner | **UNAVAILABLE** | Native Phase 3 acceptance cannot run at all |
| Trusted runtime pin | **UNSET** | `RecordedVSCodeSha256` pins the *VS Code executable*, not the runtime the extension executes under |
| Real-model execution | **not authorized** | `AETHER_RUN_MODEL_INTEGRATION` must stay unset |

---

## Prerequisites the owner must supply

1. **Windows PowerShell 5.1**, standard user. No elevation. Do not change
   Developer Mode, AppContainer, VBS, Memory Integrity or any security setting for
   this campaign.
2. **A pinned VS Code installation.** Record its `Code.exe` SHA-256 and pass it as
   `-RecordedVSCodeSha256` so the stage can copy and verify the exact executable.
   This is a file identity, not a trust pin.
3. **A campaign root outside your profile**, whose path does not nest inside
   `%USERPROFILE%`. The stage refuses such roots, and it refuses reparse points
   above or below them.
4. **No native runner assumption.** Nothing here needs it, and nothing here
   substitutes for it.

---

## Step 1 — Syntax validation (no execution)

```powershell
cd <repo>\tools\windows
.\Test-ScriptSyntax.ps1
```

Every `*.ps1` beside it is parsed. A parse failure stops here.

## Step 2 — Preparation, stopping before any launch

```powershell
.\Invoke-MetadataOnlyCampaign.ps1 `
    -CandidateCommit <candidate> `
    -Parent <parent> `
    -Label metadata-only-01 `
    -AcknowledgeNotAuthorized `
    -PrepareOnly
```

`-PrepareOnly` makes the human checkpoint real: the stage prepares, verifies and
**stops**, writing `evidence\owner-decision.json` with `"action":
"preparation-only"`. Previously the checkpoint printed the identities and fell
straight into the launch.

Preparation now enforces the accepted artifact identity against
`docs\engineering\WP03_VSIX_ARTIFACT_IDENTITY.json`:

- the canonical VSIX digest must equal the accepted value, or preparation stops;
- every inventory entry is opened from the archive, its size and SHA-256
  recomputed and compared, so a stale `inventorySha256` field cannot pass;
- the archive must contain nothing the inventory does not describe;
- the inventory digest is recomputed from its own entries and must match both its
  recorded field and the accepted value.

Expect the canonical digest:

```
0edd3d7dc9f6ef0d2bf33b2f23e20225bcf0a6e1ef07b95ecd4f6a2223d0ff1d
```

If preparation stops on an identity mismatch, **stop the campaign**. Do not edit
the record, the inventory or the pin to make it pass. Capture the digests and
report them.

## Step 3 — Review

Before launching, confirm from `evidence\artifacts.json`:

- `extension/vsix/canonical` equals the accepted digest;
- `candidateCommit` is the commit you intended;
- the lockfile entries match your verified lockfiles.

You are the decision point. Nothing has launched yet.

## Step 4 — Checkpoint 1: isolated startup

```powershell
.\Start-IsolatedSession.ps1 `
    -CampaignRoot <same root> `
    -CandidateCommit <candidate> `
    -AcknowledgeNotAuthorized
```

Without `-AwaitPairing` this stage:

- verifies artifact identity again, at the launch boundary;
- verifies the source tree is still the recorded candidate;
- launches Electron against isolated storage;
- records process ownership **before** any later check can fail;
- verifies the database exists inside the campaign root and that no foreign
  process owns port 47652;
- verifies isolated startup holds for 5 s;
- **stops at checkpoint 2 and exits 0**, leaving the session running.

It will not require a listener here. Nothing is listening yet, and that is the
expected state — the listener is created by production code only when you pair.

## Step 5 — Checkpoint 2: owner-authorized pairing

In the isolated desktop window:

1. Confirm the window is the isolated instance, not your daily driver.
2. Click **Pair private VS Code companion**.
3. Read the one-time code in the confirmation dialog. **Do not** paste it into a
   terminal, a chat, a log or this repository. It is a session credential.
4. Choose *Copy* or *Cancel* as your review requires.

This action authorizes **evidence exchange only**. It does not approve edits, does
not run tests, and creates no mutation authority. Nothing in the campaign can do
it for you, and nothing should.

## Step 6 — Checkpoint 3: listener ownership and sustained readiness

```powershell
.\Start-IsolatedSession.ps1 `
    -CampaignRoot <same root> `
    -CandidateCommit <candidate> `
    -AcknowledgeNotAuthorized `
    -AwaitPairing
```

This re-verifies identity, then requires for 15 s that:

- the Electron process is still alive and the isolated database still present;
- port 47652 has a listener owned by the campaign process tree, with no foreign
  owner;
- the endpoint answers a WebSocket upgrade.

All three, every sample. A listener that exists but does not answer fails. A
listener owned by anything outside the campaign fails and the campaign stops.

This is **transport readiness, not authentication.** The script holds no pairing
key. Authentication is proven by the application's own handshake and by
`apps/desktop/tests/launch-spec.metadata-only.test.ts`, not by this stage.

## Step 7 — Checkpoint 4: extension exchange (optional, manual)

If you choose to exercise the extension, install the staged VSIX into the isolated
VS Code only, connect with the code from step 5, and record what the extension
reports. This is the **only** step that involves a VS Code extension host, and it
is manual because no shipped script starts one.

If you skip it, record that native extension integration was **not** exercised.
That is a true statement; claiming otherwise is not.

## Step 8 — Checkpoint 5: shutdown and verified cleanup

```powershell
.\Stop-IsolatedSession.ps1 -CampaignRoot <same root>
```

The session record is the only thing trusted for cleanup: process handles are
re-enumerated and identity-revalidated rather than matched by name. Confirm the
stage reports cleanup verified, no listener remains on 47652, and nothing was left
in your profile.

---

## Stop conditions

Stop the campaign and report, rather than proceeding, if any of these occur:

- artifact identity mismatch at any stage;
- a listener on 47652 owned by a process outside the campaign tree;
- a listener present **before** you paired (this means either a stale process or
  something started the transport outside your action);
- the Electron process exits during any sustained window;
- the database appears outside the campaign root;
- any prompt for elevation, Developer Mode, or a security-setting change;
- the pairing code appears in any log, transcript or captured output.

---

## What must appear in the acceptance report

- candidate SHA, parent, tree, and verified remote SHA;
- the canonical VSIX digest and inventory digest actually observed;
- per-checkpoint outcome with the evidence file names;
- whether checkpoint 4 was exercised, and explicitly if it was not;
- every skipped or refused step with its reason;
- an explicit statement that native Phase 3 acceptance, AppContainer isolation,
  real-model execution and the pinned bug corpus were **not** exercised.

A green metadata-only campaign is not Phase 4 acceptance. It is one gate.
