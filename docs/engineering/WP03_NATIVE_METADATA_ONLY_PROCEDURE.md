# WP03 — Native metadata-only acceptance: owner procedure

**Status:** procedure only. Not executed by the agent, not authorized by this
document, and not evidence of acceptance. The owner runs every step.

Written against candidate `ed952eef334ac9214148619f32e73e82ef45569a`. Re-derive
the candidate at run time; every command below takes the full 40-hex SHA, and the
stages refuse an abbreviation.

| Placeholder | Meaning |
| --- | --- |
| `<SHA>` | the full 40-hex candidate commit |
| `<ROOT>` | the campaign root the driver prints, e.g. `D:\campaigns\AETHER-Phase2-Fixture-metadata-only-01` |
| `<VSCODE>` | the pinned `Code.exe`, e.g. `C:\Program Files\Microsoft VS Code\Code.exe` |
| `<REPO>` | the checkout you built, e.g. `D:\src\AETHER` |

---

## Measured Windows preparation evidence at candidate `d527ed0`

Preparation was run on Windows PowerShell 5.1.26100.9818 at
`2026-12-06T12:40:53.9007085Z`:

- Campaign root created; source checkout guard passed; Node 22.22.3, npm 10.9.8,
  Python 3.12.10 verified; all three lockfiles verified.
- VSIX packaging, canonicalization and internal verification passed. The approved
  canonical archive hash matched exactly, and all 30 archive entry sizes and
  content hashes passed.
- The inventory digest did not reproduce: recomputed `2d8ec5f0…`, accepted
  `6c291e1a…`. **PreparationExitCode 14.**
- Candidate clean, original checkout preserved, parent policy unchanged, no
  launch records.

The cause was the sort, not the serialisation. Measured on the host at culture
`en-IN`:

| Order | Digest |
| --- | --- |
| Original | `6c291e1ab084c119a4bab30aab2efca20f51694354346009beefde8c673863d6` (accepted) |
| PowerShell-sorted | `2d8ec5f0129d52485dcc13ccd8a4a778b21c40d67f4f2ea146946da8d30dffb1` |

`OriginalOrderMatchesExpected: true` and `SortedOrderReproducesFailure: true`, and
both the generated and the committed reference inventories passed canonicalizer
verification. Sorting alone reproduces the failure.

`Sort-Object -Property path` compares with the current culture and is
case-insensitive; the canonicalizer compares ordinal by byte. In this inventory
that reverses `ws/LICENSE`, `ws/README.md` and `ws/package.json` relative to the
other `ws/` entries, because `.` (0x2E) and `/` (0x2F) sort below `L` (0x4C) and
`R` (0x52) ordinally but above them case-insensitively.

Serialisation was **not** a contributing defect for this inventory: the
original-order PowerShell digest equals the accepted value, so `ConvertTo-Json`
and `JSON.stringify` agreed byte-for-byte here. `ConvertTo-Json` remains a
fragile choice in general, and the correction removes it from the digest path,
but it is not what failed on this run.

Preparation now calls one shared helper, `Test-ArtifactIdentity`, which delegates
the digest and the archive comparison to the reviewed canonicalizer with the
expected identity passed in explicitly, and which is verified against **both**
the generated inventory and the committed reference inventory. It keeps the
duplicate, schema, count and completeness checks that the canonicalizer's
Map-based comparison would otherwise absorb, and it is exercised by the
non-launch contract stage.

The helper reports success through an explicit boolean. It previously derived
`Ok` from a null comparison against a string-typed parameter; `param([string])`
coerces `$null` to `''`, and `$null -eq ''` is `$false`, so every successful
verification was reported as a failure.

Two integration defects were also corrected:

- `New-CampaignRoot.ps1` emitted the root with `Write-Host`, which is the host
  stream, so the driver captured nothing. It now emits a single
  `WP03-CAMPAIGN-ROOT=<path>` line on the success stream, and the driver treats
  an absent, ambiguous, empty, relative or non-existent root as fatal (exit 41).
- `Prepare-VSCodeCampaign.ps1` called `New-CampaignRoot` again instead of
  adopting the prepared root, wrote an `app.py` fixture into the synthetic
  workspace that `Start-IsolatedSession.ps1` refuses (exit 20), expected an
  `identity.json` that preparation never writes, and checked for launch records
  (`launch.json`, `*launch*.jsonl`) that the launch stage never creates.

  It now consumes `evidence\artifacts.json` (schema `wp03-artifacts/1`) and
  checks its schema, candidate, artifact keys and digests against the accepted
  identity rather than merely parsing it. It refuses a root carrying
  `evidence\session.json` or `evidence\launch-contract.json`, the two records
  `Start-IsolatedSession.ps1` actually writes. It validates reparse boundaries
  before creating directories or copying anything. It stages only the approved
  VSIX, writes no workspace content at all, and records the workspace as
  `absent` or `present` without modifying it or establishing a replacement
  baseline.

A `-VerifyExistingArtifacts` path verifies previously approved artifacts without
building, packaging, canonicalising or installing anything, and records what was
reused rather than claiming a build.

## The producer-consumer boundary, and what verifies it

Staging consumes `evidence\artifacts.json` (`wp03-artifacts/1`). Two identities in
that flow look alike and are not:

| Field | Value |
| --- | --- |
| `artifacts['extension/vsix/inventory']` | SHA-256 of the inventory JSON **file** |
| `ApprovedInventorySha256` | SHA-256 of `JSON.stringify(entries)`, the archive's content list |

For the committed reference inventory those are
`fb2f20e6e8918a3d57bf46ab8d66f93fef3caee8bf8e488e048cc08081235d60` and
`6c291e1ab084c119a4bab30aab2efca20f51694354346009beefde8c673863d6`. Comparing one
against the other fails every genuine preparation, so the file hash is verified
against the record and the content digest is verified separately by
`Test-ArtifactIdentity` against both the generated and the committed reference
inventory. The recorded file hash is never rewritten to the content digest.

Staging also requires the recorded `candidateCommit` to equal the live checkout's
`HEAD`, and recomputes all seven artifact file hashes and the recorded lockfile
identities before it will stage anything.

The lockfiles are exactly three, taken from a fixed mapping in the script and
never from a path supplied in the record:

| Lockfile | |
| --- | --- |
| `apps\desktop\package-lock.json` | desktop dependency tree |
| `apps\vscode-extension\package-lock.json` | extension dependency tree |
| `backend\uv.lock` | Python dependency tree |

An absent map, a partial map, a key that is not one of the three, a path that is
a directory, a missing file and a malformed digest are each refused. The paths
are resolved from the repository root the script computes, so a record cannot
redirect the check to a file it controls.

`<ROOT>\preparation.json` (`wp03-vscode-prep/2`, `status`
`PREPARED-NOT-AUTHORIZED-NOT-RUN`) is reserved exclusively as the first staging
write and filled at the end of a successful run. Its presence makes the root
single-use. Preflight refuses `/1` records; use a fresh root for `/2`. The
artifact identities are recorded in its `preparedRecord` member:

| Field | Meaning |
| --- | --- |
| `schema` | `wp03-vscode-prep/2` |
| `status` | `PREPARED-NOT-AUTHORIZED-NOT-RUN` |
| `nonOperationalTestFixture` | required boolean; `true` for a test-target override, `false` for genuine preparation |
| `preparedRecord.path` | the `evidence\artifacts.json` this run consumed |
| `preparedRecord.candidateCommit` | the 40-hex candidate, rechecked live |
| `preparedRecord.canonicalSha256` | the approved canonical VSIX digest |
| `preparedRecord.inventoryFileSha256` | SHA-256 of the inventory **file** |
| `preparedRecord.inventoryContentSha256` | SHA-256 of `JSON.stringify(entries)` |
| `preparedRecord.entryCount` | archive entry count, 30 |

The last two are different quantities and are never interchanged. The file hash
is verified against `artifacts.json`; the content digest is verified by the
reviewed canonicalizer against both the generated and the committed reference
inventory. Writing the content digest into the file-hash field would make every
comparison pass for the wrong reason, and is prohibited.

Staging is single-use: a root that already carries `preparation.json`, either
launch record (`session.json`, `launch-contract.json`), an
`evidence\artifacts.json` that is not a file, or staging targets that disagree
with the expected layout is refused before the first directory is created.

Every write precondition is checked in that same pre-write region, including the
path *types*: a directory or any other object occupying the staged archive
destination is refused, and a file occupying a path this stage must use as a
directory is refused. What remains is created without `-Force` and copied
without `-Force`, so nothing that appeared after the checks is overwritten — a
failure at that point is reported as an execution failure, not as a refusal.
Refused fixtures are preserved; nothing is repaired or overwritten. A
refused fixture is left in place for review; nothing is overwritten and no
scratch content is removed from the campaign root.

Staging and preflight cap the campaign at 4,096 files and directories, including
reserved paths for generated descendants, and 24 directory levels below the
root. The synthetic workspace has its own limits: 256 entries, eight directory
levels, and 16 MiB of file content in total. Both scans check a 15-second budget
between filesystem operations. Exceeding a limit blocks staging before the
first write and prevents a preflight pass.

### Verifying it

`Test-PreparationIntegration.ps1` exercises the real boundary:

1. requires the already-built artifacts **and** independently reviewed
   SHA-256 values for `Code.exe`, `bin\code.cmd`, and the `cli.js` resolved by
   that wrapper;
2. runs `New-CampaignRoot.ps1`;
3. runs `Prepare-Candidate.ps1 -VerifyExistingArtifacts`;
4. requires exit 0 and the real `evidence\artifacts.json`;
5. seeds the campaign workspace with content the campaign is permitted to find
   already present, so the "permitted pre-existing content" path is a real run
   rather than an untested branch;
6. runs `Prepare-VSCodeCampaign.ps1` against that exact record;
7. requires exit 0, the exact staged VSIX bytes, a `preparation.json` whose
   fields match the record, the same root retained, the workspace unchanged and
   no `session.json` or `launch-contract.json`;
8. runs the combined driver on a second fresh root and requires exactly one
   `WP03-CAMPAIGN-ROOT=` line naming that root, a clean stop, and the driver's
   own `evidence\artifacts.json` and `evidence\owner-decision.json` to validate
   — schema, exact candidate, accepted canonical identity, and action
   `preparation-only`;
9. runs the negative cases from **genuine** baselines: each case copies the real
   prepared record to a fresh isolated root and modifies only the field or path
   under test.

The negative cases are `negcandidate`, `negidentity`, `neglock`, both launch
records (`session.json` and `launch-contract.json`, exercised separately), a
prior `preparation.json`, `negexec`, an object occupying the staged archive
destination, a file occupying a required directory, and `negreparse` (skipped
only if the host cannot create a junction). Every case must be refused with the
specific message **and** must prove it wrote nothing: no staged archive, no
`preparation.json`, and the refused fixture still present with its bytes intact.

The workspace is exercised in both states: **absent**, and **permitted-present**
with three `.md`/`.txt` files. For the present case the fixture is created
first and its exact fingerprint captured immediately before staging. An earlier
revision captured the baseline before creating the fixture, so a correct run was
compared against "absent" and always reported a change — the positive path could
not pass. The fixture is never overwritten: if a file already exists at a
fixture path, the harness refuses rather than replacing it.

`preparation.json` is validated field by field — schema `wp03-vscode-prep/2`,
the boolean fixture marker, status, exact root, both inventory identities against
their own sources and against each other, entry count, candidate, canonical digest,
the observed and reviewed executable digests, and the workspace state with a
per-file hash. File existence is not treated as evidence anywhere.

Every source artifact is hashed before the run and again at the end, and must be
unchanged: the harness stages a copy and must not modify what it read.

It builds nothing, packages nothing, installs no dependencies and launches
nothing. The harness stops at the first failed prerequisite or stage
(`Stop-IfFailed`) and checks record *contents*, not the existence of files.

Exit codes: **0** every check passed; **1** a precondition or step failed, with
the created roots preserved for review; **3** NOT RUN. It reports NOT RUN if
artifacts or `AETHER_TEST_VSCODE_EXE` are absent, or if a digest input is absent
or malformed. The digest inputs are `AETHER_TEST_VSCODE_SHA256`,
`AETHER_TEST_CODE_CMD_SHA256`, and `AETHER_TEST_CLI_JS_SHA256`. The contract stage
does not run this path and holds no fabricated staging record of its own.

## Measured Windows evidence at candidate `54c5265`

Windows PowerShell 5.1, non-admin, owner-run:

| Stage | Result |
| --- | --- |
| Preparation integration at `b84fe71` | **110 passed, 0 failed** |
| Native parser | 13/13 passed |
| Contract verification | **99 passed, 0 failed**, exit 0 |
| Fresh campaign preparation | exit 0 |
| VSIX staging | exit 0 |
| Electron 44.11.5 (offline, verified cache) | restored |
| Python 3.12.10 candidate-local interpreter | provenance and all ten dependency checks passed |
| Seven approved source artifacts, three lockfiles | preserved |
| Electron window | opened |
| Isolated SQLite database | created, 135168 bytes |
| Startup harness | exit 0, five sustained samples |
| Ordinary storage fingerprint, synthetic workspace containment | passed |
| **Authenticated desktop/backend readiness** | **FAILED** — malformed backend protocol frame; screenshot shows `backend_unavailable` |
| Pairing | **NOT RUN** |
| VS Code launch | **NOT RUN** |
| **Automated shutdown** | **FAILED** — see below; the window was then closed manually |

### Owner-side native regression, candidate `ffde986`

A separate owner-side run, on a different candidate, in native Windows PowerShell
5.1 (non-admin, process-scoped RemoteSigned). It is recorded separately because it
tests different things and **does not revise the campaign above**: the readiness
and automated-shutdown verdicts in the table remain **FAILED**, and manual
recovery remains the only successful path. Arena did not acquire these files; the
hashes are owner-reported.

| Check | Result |
|---|---|
| Exact candidate and tree | `ffde986` / `4b0f173a…` verified |
| Cumulative ancestry | 5 ahead, 0 behind |
| Changed paths vs the reviewed allowlist | 16 of 16 matched |
| Seven approved artifacts, three lockfiles, Electron executable identity, historical evidence hashes | unchanged |
| Parser (native) | 16/16, zero errors |
| `Test-ShutdownVerdict.ps1` | 16 passed, 0 failed, exit 0 |
| `Test-ProcessIdentityContract.ps1` | 31 passed, 0 failed, exit 0 |
| Channel listeners | 0 |
| Final checkout | clean |
| Backend diagnostic | **NOT RUN** |
| Electron / VS Code | **NOT LAUNCHED** |
| Historical failed campaign | **NOT REUSED** |

Measured identity delta, from the owner's machine:

| Interface | Start ticks |
|---|---|
| CIM (`Win32_Process.CreationDate`) | 639321803749111320 |
| .NET (`Process.StartTime`) | 639321803749111324 |
| Difference | **+4 ticks = 0.4 µs** |

The corrected predicate accepted the valid identity despite that cross-interface
discrepancy, preserved the exact tick count through JSON serialisation, and
refused a deliberately corrupted one-tick difference. That establishes the
**native identity regression**. It does not establish kernel-enforced process
containment, and it does not establish successful full application shutdown.

Native evidence digests, as reported by the owner:

| Artifact | SHA-256 |
|---|---|
| `native-parser.json` | `0C00AAC1357AFE51417D52FFA03511837C585DC6D20048FDF67F37A9CD336716` |
| `shutdown-verdict.log` | `5024B1B3D9E227B5513C351A5C9AB7004BD4B17D3E876DDDB81C67587C079226` |
| `process-identity-contract.log` | `0B54C2A56CC2C37B74D278AE15BBA5B499A7728422652F98F41C59445335878A` |

Log digests recorded by the owner: contract
`61D9D2E91CE316CBBD22F279A0AD7ED8C0FB21DC141BF83B76F468DDA80D96F6`,
runtime provisioning
`BF5E629CDD893B05577B598177EFE864C4335BF94BA209164B0F7FDB888B2CFA`,
startup `08EAF6A64E51BD348EC7EB6AAA2B6E6E9D45A5AE486338C4433A414B1917B7B8`,
shutdown `130B2BD7C11EEFCAC3512B34ACBDDDF9677E6C5CA8A4FA3585B140851ED4E018`,
process identity diagnostic
`87AD8611FEC76E9BD28521B53800AA7CA3AEDA9B5F49EEA8A043D29F2E8D8021`.

These are owner-reported observations. Arena has not independently acquired the
files behind those digests, and nothing below restates them differently.

### The shutdown failure, as measured

- Initial recorded/live CIM identity checks succeeded: all four recorded
  timestamps, executable paths and executable hashes matched exactly.
- Object-bound identity checks then refused **all four** processes.
- No process was signalled or terminated.
- The final verdict threw `VariableIsUndefined` for `realDbAfter`.
- Port and containment checks passed.

The measured CIM-versus-.NET differences. These were reported as
(recorded, live, difference) triples; the differences are what matter and are
restated here as reported:

| difference (ticks) | difference |
| --- | --- |
| +8 | 0.8 us |
| +8 | 0.8 us |
| +1 | 0.1 us |
| +3 | 0.3 us |

An earlier revision of this section recorded +8272 and +8270 and described the
differences as milliseconds. That was a misparse of the reported rows and the
arithmetic did not check out; it is corrected here.

The deltas are *sub-microsecond*, which is the whole point. Two of the four are
a single tick. "Add a tolerance" was rejected because no tolerance can separate
a genuine mismatch from a recycled pid while still admitting a 1-tick agreement
-- and the 1-tick row shows such agreements happen. The correct fix is to stop
comparing across interfaces, not to widen the comparison.

### What was corrected, and what was not

The identity contract now records `startTimeTicks` from the .NET process
interface -- the same interface the live value comes from -- and compares it
exactly. CIM `creationTicks` is retained as independent corroboration and is
never compared. The session schema moved to `wp03-session/3`; a record without
the new field is refused rather than defaulted, so a `/2` record cannot acquire
termination authority. Historical evidence was read, not rewritten.

`realDbAfter` is now derived from the post-shutdown fingerprint actually taken,
with `no-baseline`, `database-absent`, `digest-unavailable`, `fingerprint-failed`
and `measured` as distinct states, and the verdict is reachable from both paths.

`graceful` now requires a request **and** a completed exit. The native run's
four refusals, with no close ever requested, previously produced
`graceful = true`; they now produce `graceful = false` and
`ownership-unverified`.

**This correction does not claim kernel-enforced containment.** Identity
verification remains a check-then-act sequence over Windows process APIs. There
is no Job Object and none is described.

### The backend startup failure: reproduced, not assumed

The desktop's message was `malformed backend protocol frame`. Driving the real
backend on this host through the real launch-spec resolver, against a fresh
disposable metadata-only root, produces:

```
first u32 = 41   in bounds: true
frame body: {"reason":"campaign_storage_unavailable"}
```

A length-prefixed frame whose body is 41 bytes and inside `[2, 65536]`. Feeding
that same body to the production decoder and client:

| layer | verdict |
| --- | --- |
| `FrameDecoder.push` | throws `unexpected envelope fields` |
| `parseEnvelope` | throws `unexpected envelope fields` |
| `BackendClient.start()` | rejects with `malformed backend protocol frame` |

So the frame is **not** a framing fault. It is a well-formed frame carrying a
non-envelope refusal, and the client's single `catch` around `decoder.push`
relabels every envelope-validation failure -- authentication, challenge,
version, and schema -- as "malformed". That defect is reproduced and is a
diagnostic defect. It is **not** established as the cause of the owner's
particular native failure: the Windows run may have failed for an entirely
different reason that the same generic message conceals. The exact native
refusal reason remains **UNKNOWN**.

The reproduction needed a `PYTHONPATH` the production spec does not set, because
the spec runs `python -I`; on a packaged build the module resolves through the
bundled layout instead. The reproduction therefore demonstrates the client-side
classification, not the owner's environment.

No production behaviour was changed. The required fix is pinned as a `todo` test
and described in it; it needs owner authorization because it touches both the
backend's pre-hello emission and the client's frame path.

## Measured Windows evidence at candidate `b84fe71`

Windows PowerShell 5.1.26100.9818, standard non-admin user, candidate
`b84fe71917674fb9178a373a134ef97815e4e416` (tree `b811cbdc…`):

| Stage | Result |
| --- | --- |
| Native parser | 13/13 passed |
| Preparation integration | **110 passed, 0 failed**, exit 0 |
| Contract verification | **90 passed, 3 failed**, exit 1 |

The preparation integration passed in full: present and absent workspace
staging, every exercised negative staging case including the junction refusal,
all seven source artifact hashes preserved, candidate and tree verified, working
tree clean, and no Electron or VS Code launch.

Log digests recorded by the owner: preparation integration
`7CEC23FD85FA1C25BC83D693551391CFC3F6E6A6B2CE7B4FD2D68B96E47A7BA0`,
contract `33FE047E19B37A1A5EC1CB9ECBBEFCF83DDBE321CEAE45198CAC20E642537B74`.

The three contract failures were **test defects, not product defects**, and both
were consequences of asserting a contract the code does not have:

- **A modified entry was asserted to be refused by name.** The canonicalizer
  retains the first failure it finds, and its inventory-digest comparison
  precedes its per-entry loop. The fixture's recorded digest is a replay of its
  own mutated rows, so the digest comparison fires first and the per-entry
  message is unreachable through that fixture. The assertion now states the
  exact expected refusal — `inventory digest mismatch: recorded <mutated
  replay>, got <archive digest>` — with both values pinned, and entry-specific
  coverage moved to a second fixture whose recorded digest is the *archive's*,
  which is the only arrangement in which the digest agrees and the entry loop is
  reached.
- **The driver AST check required `GetCommandName()` to resolve.** On the real
  5.1 parser it returns `$null` for `& "$PSScriptRoot\Stage.ps1"`, so three
  legitimate invocations were reported as unresolvable. A narrow structural rule
  now recognises exactly `$PSScriptRoot` plus a separator plus an approved
  suffix under the call or dot operator, reading the tree and never evaluating
  it. Everything else stays unresolved and therefore fails closed.

  The rule was written against the parser's own source rather than against an
  assumption, which corrected two mistakes before they could ship. A
  double-quoted string that expands is an `ExpandableStringExpressionAst` whose
  nested expressions are `VariableExpressionAst` or `SubExpressionAst`
  nodes — not a `StringConstantExpressionAst`, and not a pair of nested
  *tokens*. The first draft required two nested tokens and would have refused
  every correct invocation on the real parser; the second named a token type
  that the AST does not carry. The operator likewise comes from the command's
  recorded `InvocationOperator`, not from re-reading the first element's text.
  A twenty-two-case self-test runs inside the stage itself, so the next native
  run reports the rule's behaviour rather than a reviewer having to infer it.

A second independent review of `492ac68` found three further defects in the
same two corrections. All three were in the test, and each would have kept the
stage from passing for a reason unrelated to the product:

- **The expected refusal strings omitted the `VERIFY FAILED: ` prefix.** The
  canonicalizer writes the whole prefixed line to stderr; `Invoke-Checked` folds
  redirected stderr into its output and *throws* with that text; the catch in
  `Test-ArtifactIdentity` assigns the exception message to `$nodeText`; the
  extraction there selects the line matching `VERIFY FAILED` and trims it. So
  `Failure` is the canonicalizer's entire line. Expecting the bare reason could
  never have matched. Both expectations are now built from one
  `$verifyFailedPrefix` constant, so the prefix cannot drift back out of one of
  them.
- **The minimum command-element count was two.** `CommandElements` does not
  contain the operator — it is recorded separately in `InvocationOperator` — so
  an argument-free invocation has exactly one element. The driver's own
  dot-source and the argument-free forward-slash positive case were both
  refused before reaching any later check. The floor is now one, and a floor of
  one is still required, because zero elements means no name to recognise.
- **Either operator was accepted for every target.** The two are not
  interchangeable spellings: dot-sourcing runs a script in the caller's scope,
  which is what makes the helper's functions available to the driver, while the
  call operator runs a stage in its own scope. Each target is now bound to
  exactly one operator — `Wp03AcceptanceCommon.ps1` to Dot, `New-CampaignRoot.ps1`
  and `Prepare-Candidate.ps1` to Ampersand — and a swap is refused. Three
  negative parsed-AST cases cover the swaps in both directions.

The recognition self-test now runs twenty-five cases, four accepted and
twenty-one refused, and every positive case was traced by hand through each
early return in source order: all four reach the operator-binding check, which
is the last condition, rather than being stopped by an earlier one.

All of this is static reasoning plus simulation of the parser's documented
shapes. **No PowerShell was available to run any of it**, so nothing here is a
statement that the corrected stage passes.

Both are re-verified by the owner at the next contract checkpoint. The table
above is the state **before** that correction, and is not a claim that the
corrected stage has run.

## Measured Windows evidence at candidate `20c5334`

The contract stage was run on Windows PowerShell 5.1.26100.9818 at
`2026-12-06T12:11:56.9133989Z`:

- 12/12 scripts parsed; all 12 verified against Git.
- Contract assertions **35 passed, 9 failed**, exit 1. Supplemental probes exit 0.
- Parent execution policy unchanged; checkout clean; original checkout preserved.
- Canonical VSIX and all three lockfiles verified. No launch, no extension
  install, no native campaign.

The nine failures were representation defects, measured rather than inferred:

| Representation | Observed |
| --- | --- |
| Live record | `System.Collections.Specialized.OrderedDictionary` |
| Live nested member | `System.Collections.Specialized.OrderedDictionary` |
| Deserialized record | `System.Management.Automation.PSCustomObject` |
| Live `PSObject.Properties` | `Count, IsReadOnly, Keys, Values, IsFixedSize, SyncRoot, IsSynchronized` |
| JSON `PSObject.Properties` | `path, files` |

So `live/live` and `JSON/live` comparisons returned **false** while `JSON/JSON`
returned **true**, and the live shape check reported *"the fingerprint has no
'path' property"*. The workspace comparator failed the same way: an
`OrderedDictionary` baseline reported the dictionary's infrastructure names as
removed files.

The correction keeps the `path`/`files` schema and the serialized format
unchanged, emits `[pscustomobject]` for the outer record and every nested member,
refuses an unsupported representation explicitly, normalises both workspace
baseline types before comparing, and verifies the five members are the expected
database and sidecars rather than five arbitrary paths. Differences now carry a
kind and a path so a mutation test cannot be satisfied by an invalid baseline.

None of this is a claim of Windows success: the owner reruns the contract stage
and the supplemental probes.

## What this campaign proves, and what it does not

**Proves:** the packaged extension stages into an isolated layout; Electron starts
against isolated storage with no ambient authority; the channel listener appears
only when the owner pairs; transport becomes ready; the session shuts down leaving
nothing behind.

**Does not prove:** native Phase 3 acceptance, AppContainer isolation, real-model
execution, or extension-host integration by itself. The metadata-only driver
**launches Electron, not VS Code**. No shipped script starts a VS Code extension
host — step 7 is a manual owner action, and it is **required** for the
extension-integration gate.

| Gate | State | Why |
| --- | --- | --- |
| Native runner | **UNAVAILABLE** | Native Phase 3 acceptance cannot run at all |
| Trusted runtime pin | **UNSET** | `RecordedVSCodeSha256` pins the *VS Code executable*, not the runtime the extension executes under |
| Real-model execution | **not authorized** | `AETHER_RUN_MODEL_INTEGRATION` must stay unset |
| Extension-integration gate | **requires step 7** | An Electron-only run omits it; a gate run cannot |

---

## Stages, and which of them launch

| Stage | Script | Starts a process |
| --- | --- | --- |
| Contract verification | `Test-CampaignContract.ps1` | **no** |
| Prepare | `Invoke-MetadataOnlyCampaign.ps1` | **no** |
| Stage the VSIX | `Prepare-VSCodeCampaign.ps1` | **no** |
| Launch (checkpoint 1) | `Start-IsolatedSession.ps1` | **yes, once** |
| Pairing verification (checkpoint 3) | `Test-IsolatedPairing.ps1` | **no** |
| Shutdown (checkpoint 5) | `Stop-IsolatedSession.ps1` | no |

**A campaign root is single-use.** `Start-IsolatedSession.ps1` refuses a root that
already has `session.json` or `launch-contract.json` and exits 27 *before*
capturing baselines, writing launch evidence or starting anything. A failed attempt
is not repaired by relaunching — start a new attempt in a fresh root.

---

## Step 1 — Contract verification (no launch)

Run this first. It parses every campaign script with the real 5.1 parser and
exercises the storage and workspace contracts against synthetic files in a
temporary directory. It starts no Electron or VS Code process.

```powershell
cd <REPO>\tools\windows
powershell -NoProfile -ExecutionPolicy Bypass -File .\Test-CampaignContract.ps1 -CandidateCommit <SHA>
```

Expect `failed 0`. A failure here blocks everything after it. This stage is
required precisely because the repository's own tests run on Linux without
PowerShell and can only read the scripts as text.

## Step 2 — Preparation (cannot launch)

Choose an explicit campaign parent first. It must **already exist**, must be an
absolute path, and must be **outside `%USERPROFILE%`**. The default temporary
directory is usually inside `%USERPROFILE%` (`%LOCALAPPDATA%\Temp`), so it is
not a safe default for this stage: preparation refuses a root under the user
profile and exits 36. Create the parent deliberately:

```powershell
$parent = 'D:\aether-campaigns'          # NOT under C:\Users\<you>
New-Item -ItemType Directory -Path $parent -ErrorAction Stop
```

Confirm it is outside the profile before continuing:

```powershell
if ([System.IO.Path]::GetFullPath($parent).StartsWith(
        [System.IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\') + '\',
        [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "the campaign parent must be outside USERPROFILE: $parent"
}
```

The approved artifacts must already exist in the checkout. **Do not rebuild to
obtain them.** If any is missing, stop and report which paths are absent — a
rebuild produces different bytes and the whole point of this step is that the
bytes were reviewed:

```powershell
cd <REPO>
$aetherRequired = @(
    'apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix',
    'apps\vscode-extension\aether-private-companion-0.1.0.inventory.json',
    'apps\vscode-extension\aether-private-companion-0.1.0.vsix',
    'apps\desktop\dist\index.html',
    'apps\desktop\dist-electron\electron\main.js',
    'apps\desktop\dist-electron\electron\backend-client.js',
    'apps\vscode-extension\dist\src\extension.js'
)
$aetherMissing = @($aetherRequired | Where-Object { -not (Test-Path -LiteralPath $_ -PathType Leaf) })
if ($aetherMissing.Count -gt 0) {
    "STOP. These approved artifacts are absent; do not rebuild, report them:" | Write-Host -ForegroundColor Red
    $aetherMissing | ForEach-Object { "  $_" }
    return
}
```

Then run the preparation, which stages a copy and **stops**. This is the exact
non-launch invocation, with the reviewed candidate and the executable digest
**you independently reviewed** (not one read from the tree):

```powershell
cd <REPO>\tools\windows
.\Invoke-MetadataOnlyCampaign.ps1 `
    -CandidateCommit 8e51843ca8db78b38244462ebeb3560371aa2533 `
    -Parent $parent `
    -Label metadata-only-01 `
    -AcknowledgeNotAuthorized
```

Before that step, record the executable digest you reviewed. Computing it here
only tells you what is on disk; the review is the act of comparing it to a value
you obtained separately:

```powershell
Get-FileHash -Algorithm SHA256 'C:\Program Files\Microsoft VS Code\Code.exe'
```

Supply it back to any stage that verifies it, with `-RecordedVSCodeSha256`.

Prepares, verifies and **stops**. The driver has no launch path: no countdown, no
`Start-Process`, no automatic shutdown. It writes `evidence\owner-decision.json`
with `"action": "preparation-only"`, alongside the candidate it prepared and the
canonical identity it accepted.

**Output contract.** On success the driver writes exactly one line on the
success stream:

```
WP03-CAMPAIGN-ROOT=<absolute path to the campaign root>
```

It is emitted once, after every stage has succeeded, so a consumer that finds no
such line knows the invocation did not complete. Prose — including the human
report — stays on the host stream, so it is not mistaken for the machine line.
If you need to capture both, redirect the information stream as well: `2>&1` does
not capture `Write-Host`; use `*>&1`.

Preparation enforces the accepted artifact identity: the canonical VSIX digest
must equal the accepted value; every inventory entry is opened from the archive
and its size and SHA-256 recomputed; the archive must contain nothing the
inventory does not describe; and the inventory digest is recomputed from its own
entries. Expect the canonical digest:

```
0edd3d7dc9f6ef0d2bf33b2f23e20225bcf0a6e1ef07b95ecd4f6a2223d0ff1d
```

**If preparation stops on an identity mismatch: stop.** Do not edit the record, the
inventory or the pin to make it pass. Capture both digests and report them.

## Step 3 — Stage the exact VSIX into the isolated extension directory

This is the step that puts the extension where the isolated VS Code can install it,
and it verifies the copy byte-for-byte. It does not launch anything.

```powershell
.\Prepare-VSCodeCampaign.ps1 -CampaignRoot <ROOT> -VSCodeExe <VSCODE> -VsixPath <REPO>\apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix
```

The staged file lands at:

```
<ROOT>\vscode-extensions\aether-private-companion-0.1.0.canonical.vsix
```

**The VSIX is not copied anywhere else.** Earlier revisions of this procedure told
the owner to install from `<ROOT>\artifacts\...`, a directory no script creates.
The canonical VSIX lives in the repository at
`apps\vscode-extension\aether-private-companion-0.1.0.canonical.vsix` and is staged
by the command above. Use the staged copy for installation, so what installs is
what was hash-verified.

If `-RecordedVSCodeSha256` is supplied, the staged executable is verified against
it. Supplying it pins *which* `Code.exe` the campaign may use; it is a file
identity, not a runtime trust pin.

## Step 4 — Review, then launch (checkpoint 1)

Read `evidence\artifacts.json`: confirm `extension/vsix/canonical` is the digest
above and `candidateCommit` is the commit you intended. Then start a **fresh**
root; do not reuse a root from an earlier attempt.

```powershell
.\Start-IsolatedSession.ps1 -CampaignRoot <ROOT> -CandidateCommit <SHA> -AcknowledgeNotAuthorized
```

This launches Electron **once**, records process ownership immediately, and
verifies, in this order, before reporting anything:

1. the candidate is a full 40-hex SHA, and the campaign layout resolves;
2. the campaign root has not been launched before;
3. artifact identity and the approved digest, at the launch boundary;
4. the source tree is still the candidate;
5. the isolated database was created inside the campaign root;
6. Electron runs with the campaign profile, and profile and database are
   canonically contained by the campaign root;
7. ordinary application storage is unchanged — all five fingerprint members:
   presence, exact paths, byte counts and digests;
8. the synthetic workspace inventory is unchanged — recorded files unchanged in
   length and content, **and no file added**;
9. no foreign process owns port 47652.

Then it stops with status `awaiting-pairing` and **exit 0**, leaving the session
running. It does not require a listener: nothing is listening yet. That is correct
— production creates the listener only when you pair.

## Step 5 — Pair (checkpoint 2, your action)

In the isolated desktop window:

1. Confirm the window is the isolated instance, not your daily driver.
2. Click **Pair private VS Code companion**.
3. Read the one-time code in the dialog.

**Do not record the code.** Not in a terminal, a chat, a log, a screenshot of this
document, or `evidence\`. It is a session credential and must stay transient. You
type it into VS Code in step 7; that is its only destination.

## Step 6 — Verify transport readiness (checkpoint 3)

```powershell
.\Test-IsolatedPairing.ps1 -CampaignRoot <ROOT> -CandidateCommit <SHA> -AcknowledgeNotAuthorized
```

Starts nothing. It reads the existing `session.json` and `launch-contract.json` and
refuses to continue if either is missing, has the wrong schema, names another
candidate, or describes another campaign root.

It revalidates the recorded Electron process by creation time and executable
digest — a pid alone is not an identity. It then verifies, for a sustained window
(`-ObservationSeconds`, default 15):

- the recorded process is alive and still matches its recorded identity;
- campaign storage is present, canonically contained, separate from ordinary
  storage;
- the ordinary storage baseline and the workspace baseline still reproduce
  exactly, including additions;
- port 47652 is owned by the campaign's process tree and completes a WebSocket
  upgrade.

A foreign listener is reported distinctly (exit 48) from "nothing answered"
(exit 47). A missing or stale session is refused (exit 40–46), never repaired.

**What this does not prove:** that the client authenticated. The stage holds no
pairing key and requests none.

## Step 7 — Isolated VS Code exchange (checkpoint 4, required for the gate)

No script performs this. Do it only after step 6 passes.

**Install into the isolated profile — never your default profile:**

```powershell
& <VSCODE> --user-data-dir <ROOT>\vscode-user-data --extensions-dir <ROOT>\vscode-extensions --install-extension <ROOT>\vscode-extensions\aether-private-companion-0.1.0.canonical.vsix
```

**Start the isolated instance and open the synthetic workspace:**

```powershell
& <VSCODE> --user-data-dir <ROOT>\vscode-user-data --extensions-dir <ROOT>\vscode-extensions <ROOT>\project\synthetic-workspace
```

Both flags are required. Omitting `--extensions-dir` writes into your real
extensions directory, which breaks the isolation this campaign is measuring. The
workspace path must be exactly `<ROOT>\project\synthetic-workspace`; the backend
accepts no other, and `Start-IsolatedSession.ps1` builds and hashes that one.

**Connect:** the extension prompts for the pairing code. Type the code from step 5.

**Observe and record in your own notes, not in the repository:**

- whether the extension reports a connected state;
- the extension's output-channel lines for the handshake;
- any error text verbatim, with the timestamp;
- whether the synthetic workspace shows the expected read-only metadata;
- that no edit, command execution or approval prompt appeared.

**If this step is skipped, state in the report: "native extension integration was
not exercised."** A narrower Electron-only campaign may omit step 7 — the
extension-integration gate may not.

**Disconnect:** close the isolated VS Code window. Do not sign in, do not sync
settings, do not install anything else into the isolated extensions directory.

## Step 8 — Shutdown and verified cleanup (checkpoint 5)

```powershell
.\Stop-IsolatedSession.ps1 -CampaignRoot <ROOT>
```

The session record is the only thing trusted for cleanup: process handles are
re-enumerated and identity-revalidated, never matched by name or a stale pid list.
A forced termination is treated as **failure**, not success.

Confirm it reports: normal shutdown, no listener on 47652, ordinary storage
unchanged against the pre-launch five-member fingerprint, workspace inventory
unchanged with nothing added, and no surviving processes.

Then discard the campaign root. It is single-use and must not be relaunched.

---

## Stop conditions

Stop and report — do not proceed — if any of these occur:

- a contract-verification failure in step 1;
- artifact identity mismatch at any stage;
- exit 27: the campaign root was already launched;
- a listener on 47652 owned by a process outside the campaign tree;
- a listener present **before** you paired;
- the Electron process exits during any sustained window;
- the database or a sidecar appears outside the campaign root, or the ordinary
  storage fingerprint changes at any point;
- a workspace file is added, removed or changed;
- any prompt for elevation, Developer Mode, or a security-setting change;
- the pairing code appears in any log, transcript, screenshot or evidence file.

## What must appear in the acceptance report

- candidate SHA, parent, tree, and verified remote SHA;
- the `Test-CampaignContract.ps1` result, with the PowerShell version it ran under;
- the canonical VSIX digest and inventory digest actually observed;
- the staged VSIX path and its hash after staging;
- per-checkpoint outcome with evidence file names;
- whether step 7 was performed, and explicitly if it was not;
- the extension's own handshake evidence, if step 7 was performed;
- every skipped or refused step with its reason;
- an explicit statement that native Phase 3 acceptance, AppContainer isolation,
  real-model execution and the pinned bug corpus were **not** exercised.

A green metadata-only campaign is one gate. It is not Phase 4 acceptance.

## Readiness evidence: what exists, what is required, and the missing producer

The launch procedure reports two distinct facts, and they are not
interchangeable.

**Process/storage readiness** is established by `Start-IsolatedSession.ps1` and
is what checkpoint 1 certifies: a live isolated Electron process, a created
database under the campaign root, an unchanged ordinary-storage fingerprint and
a synthetic workspace whose hashes did not move. A live process, a database file
and a bound port are real observations, and none of them is authenticated
communication.

**Authenticated readiness** is a different claim: that the desktop and backend
completed the framed, MAC-verified, challenge-bound handshake. The launch script
cannot establish it. The bootstrap — magic, session id, HMAC key, challenge —
is generated inside Electron's main process, written once to the child's stdin,
and zeroed after use; it is never written to the campaign root. There is nothing
in the campaign for the launch script to verify against, and re-deriving it
would require the production interface change this stage must not make.

### What an earlier revision got wrong

An earlier revision required `evidence/backend-readiness.json` to exist and
report `state: ready`, and stopped the campaign with exit 25 otherwise. The
requirement was not satisfiable: **no producer for that file exists in this
repository.** A healthy application that had verified its hello would still have
been stopped at the same place, for a missing file rather than for a missing
handshake. A gate that a correct system cannot pass is a defect, not strictness.

That revision also treated absence and contradiction as the same failure. They
are not: absence of an observation is a gap in the harness, while a record that
exists and disagrees with its own session is evidence of a fault.

### What the corrected procedure does

| Fact | Value | Effect |
| --- | --- | --- |
| Process/storage readiness | live process and database present | required; checkpoint 1 |
| Authenticated readiness | `unproven` — no observation recorded | reported; does not block |
| Authenticated readiness | `ready` — record present, `state: ready`, pid bound to this launch | reported; satisfies the observation |
| Authenticated readiness | `invalid` — record present and unacceptable or unreadable | **stops**, exit 25 |

`unproven` is reported as an absence and never remedied by writing a record. The
pairing checkpoint is where authenticated evidence is required, and it is
obtained by the owner observing the running application's own status surface —
the surface driven by the `BackendClient` that owns the session, in which
`ready` is reachable only after `hello` verified. No step of this procedure asks
the operator to create or hand-edit a readiness record.

### Producer/consumer contract, if automated observation is later wanted

Any future producer must satisfy all of the following before it may be paired
with this gate. Until it does, the gate stays `unproven` and no production code
changes.

1. **Session binding.** The record names the session id and the Electron pid it
   describes, and the consumer rejects a record whose session id is not the one
   this launch created. A record keyed only by pid is not bound: pids are reused.
2. **Provenance.** Only the `BackendClient` instance that owns the session may
   write it, at the moment `hello` resolves. Nothing else — not a script, not a
   test helper, not an operator — may produce a record that the gate accepts. A
   producer that can be invoked independently of a real handshake is a way to
   fabricate readiness, which is precisely what this gate exists to prevent.
3. **Content.** The record carries the outcome of the checks that actually
   constitute authentication — MAC verification, challenge echo, protocol
   version, expected Python version — rather than a single summary boolean that
   a reader has to trust.
4. **Freshness.** The record carries a creation timestamp and is rejected once
   stale; a `ready` from a previous launch must not satisfy this one.
5. **Path containment.** It is written only under the campaign's isolated
   user-data profile, with no reparse point on the path, and the consumer
   resolves and checks containment before reading rather than trusting the
   string.
6. **No secret material.** It contains no key, challenge, bootstrap bytes or MAC
   of anything. A verification *result* is not a credential.

Until such a producer exists, the honest report is `unproven`, and the absence
is recorded as an absence.

## Corrections to the native diagnostics

Neither native procedure had been executed when both were first published, and
review found that neither tested what it claimed. Both are corrected below. As
before, **the native runtime was not available on the correcting host**, so
these corrections are **NOT RUN**; nothing here reports a native result.

### The identity procedure tested a copy, not the implementation

`Test-ProcessIdentityContract.ps1` reimplemented `Get-ProcessIdentity` inline as
`Get-MeasuredIdentity` and never called `Test-ProcessIdentity` at all. Its
mismatch cases compared two arbitrarily unequal values, so any predicate that
returned `$false` for unequal input would have passed, including one with no
field checks whatsoever.

The corrected procedure dot-sources `Wp03AcceptanceCommon.ps1`, requires
`Get-ProcessIdentity`, `Test-ProcessIdentity` and `Get-Sha256` to be present, and
runs the production predicate against an explicitly owned `Start-Sleep` child.
The recorded identity is round-tripped through JSON so it has the same shape a
persisted record has after `ConvertFrom-Json`, which is the shape
`Test-ProcessIdentity` actually receives at shutdown. Cases covered: the valid
identity, including the exact `Process` object; a missing `startTimeTicks`; a
null `startTimeTicks`; an incorrect pid; `+1` tick and `+600000000` ticks; an
incorrect executable path; an incorrect digest; a null digest; an exited
process; and invalid identity fields.

Two defects in the corrected helper were found and fixed while doing this:

- `Get-ProcessIdentity` emitted `[ordered]@{}`, i.e. an `OrderedDictionary`.
  `Test-ProcessIdentity` probes `PSObject.Properties['startTimeTicks']` to
  distinguish an absent field from a null one, and an `OrderedDictionary`
  exposes its dictionary infrastructure (`Count`, `Keys`, `Values`) through
  `PSObject.Properties` rather than its keys — the same trap documented at
  `Get-StorageFingerprint`. A live record would therefore have looked like a
  record with no field at all. It now emits `[pscustomobject]`, so the live and
  persisted shapes are the same shape.
- Field copies are made through the JSON round trip before mutation, and a
  missing field now raises a named refusal rather than throwing inside the
  pipeline under `StrictMode 2.0`.

The delta between CIM `CreationDate` and .NET `StartTime` is recorded as an
**observation**, not as a pass condition: requiring a naturally occurring
nonzero delta would make the result depend on the host's timer resolution. The
owner's four sample instants differ by **+8, +8, +1 and +3 ticks — 0.8 µs,
0.8 µs, 0.1 µs and 0.3 µs**. An earlier revision of this document recorded
those as +8272/+8270 ticks and as milliseconds; that was a transcription error
and is corrected here. Two samples differ by a single tick, which is the reason
no tolerance is defensible: a tolerance that admits +1 tick also admits a
recycled pid whose start time happens to be one tick away.

Cleanup is bound to the `Process` object that was created. The child is expected
to exit on its own; if it has not, its identity is revalidated through
`Test-ProcessIdentity` and only then is that same object signalled. The earlier
`finally` block that reacquired a child by pid and called `Kill` is gone. A
cleanup failure is reported and exits 3. **No kernel-enforced containment is
claimed.**

### A launcher process is not the backend (turn AP)

On Windows a virtual environment's `python.exe` is frequently a *launcher*: it
starts the real interpreter as a child and waits. That matters for the
diagnostic, because the process the helper holds a `Process` object for is the
one `Popen` created -- and on such an install that process is the launcher, not
the backend. Terminating it does not, by itself, establish that the backend is
gone.

What this means, stated plainly so no later step overstates it:

* **Absence is established by bounded, identity-aware observation, never by one
  exit.** The helper waits for its own child within `terminate_timeout`, and the
  campaign separately re-observes for surviving processes by *identity* --
  executable, start time and pid together -- over a bounded window. A pid is
  never signalled on its own, and nothing is ever terminated by image name.
* **One launcher exiting does not prove the backend exited.** Where the
  interpreter is a launcher, a clean helper result says the launcher stopped. It
  is not evidence about a descendant, and the procedure does not present it as
  such. `absence-unobserved` (36) exists precisely because "the process I
  watched ended" and "nothing from this campaign survives" are different claims.
* **No kernel containment is claimed.** There is no job object, no cgroup and no
  AppContainer boundary around the backend in this procedure. The
  `Test-CanonicalContainment` checks are *data* containment (the database lives
  under the campaign root), not process containment, and must not be read as the
  latter.
* **Uncertainty is reported, not resolved by assumption.** If the identity
  cannot be re-established, the verdict is `cleanup-uncertain` (34) or
  `ownership-unverified` (35) rather than a success, and the process is left
  running rather than killed on a guess.

The wrapper now performs that observation rather than only describing it. Before
anything starts it records a process baseline, so a `python.exe` that was already
running is never attributed to this run -- and a genuine leak cannot hide behind
one. The baseline is keyed by pid but **valued with the process creation time**,
because a pid-only baseline would exclude a new process that merely reused a
baseline pid, and pid reuse is ordinary on a long-lived Windows host.

It captures the helper's identity once, at launch, while the process is known to
be the one just started, and preserves that record as evidence. After the helper
returns it re-observes.

### Why the campaign root is not how a descendant is recognised

An earlier revision identified descendants by the campaign root appearing in
their command line. That filter could never match the process it existed for:
the backend is launched as `python.exe -P -I -B -u -m aether.channel.service`
and receives its database through the sanitized **environment**, not argv. Only
the Python helper carries the root, and the helper is verified separately. Adding
the database path to the production arguments to make the filter match would
change the launch contract to serve a diagnostic, which is the wrong direction,
so it was not done.

Descendants are identified by **lineage**: a process whose ancestor chain reaches
the helper pid, walked from a snapshot taken during the same observation and
bounded at 32 hops. That establishes *this run produced it*, which no command-line
inspection can. Two weaker signals corroborate — the interpreter's path matching
the verified runtime, and `-m aether.channel.service` in the arguments — but a
process matching only those could belong to another campaign, so together they
yield **uncertainty** rather than an assertion. Nothing observed is ever
signalled: a match is evidence, not authority.

**Lineage has to be observed while the run is still happening.** A single
blocking `WaitForExit` returns only once the helper has gone, and on a Windows
virtual environment `python.exe` is frequently a *launcher* that starts the real
interpreter as its child. By the time such a wait returns, the launcher may have
exited and been reaped, and the process table no longer connects the backend to
the helper — so the descendant is unattributable precisely when it matters most.
The wrapper therefore polls the table on a short interval *during* execution and
merges what it sees into a retained record of pid → creation ticks. The overall
bound is unchanged — the loop ends at the same deadline the single wait used, and
an expired deadline is still a failure to return, not a slow success.

**The retained record is per process, not per relationship.** An earlier version
compared the *current child's* creation ticks against the *recorded parent's*
creation ticks. Those are different processes, so their creation times differ and
the comparison could essentially never hold: the retained path was dead code that
read like an identity check, and nothing caught it because no test had ever seen a
parent and child whose timestamps were known to differ. There are two separate
comparisons now, and they answer two separate questions:

- *Is this row a process that was already observed?* Its own live pid and creation
  ticks are compared against **its own** record. This is what keeps a child
  attributable after its parent has exited — the record is about the child.
- *Is this row a new child of a process that was already observed?* The **parent**
  must be present in the same snapshot *and* carry the creation ticks it was
  recorded under. A parent that has exited cannot be validated, so no lineage is
  invented for its orphans; a parent pid that has been recycled fails the same
  test. Reusing the child's ticks for this, which is what the previous form did,
  proves nothing about the parent at all.

Every attribution carries a `reason` (`live-ancestry`, `retained-self`,
`retained-parent`). The weaker runtime/module fallback yields presence *without* a
lineage reason, so a test that only looked for a candidate pid could be satisfied
by the fallback instead of by lineage. The fixtures assert the reason.

### Two PowerShell collection semantics that look like style and are not

`Get-ProcessAncestry` returns `$chain.ToArray()`, and PowerShell **unrolls a
returned array**. Zero ancestors therefore arrive as `$null`, and exactly one
arrives as a bare `int`. As a bare `int` the value has no `.Contains()`, and on
`$null` the method call throws outright. Both shapes are ordinary — a helper whose
parent has exited has no observable ancestor, and a directly-spawned backend has
exactly one — so `$ancestry.Contains($helperPid)` failed on the common cases and
succeeded only on the multi-ancestor case nobody had tested.

Call sites now write `@(Get-ProcessAncestry ...)` and test with `-contains`, which
is a membership *operator* and works on an empty, single-element or multi-element
array alike. The regression exercises all three shapes directly, because this is
a property of the language rather than of any particular process tree.

The second is initialization. Every piece of observation state is assigned before
the first sample, including the `Unavailable` default for `$script:lastObservation`.
Previously the first assignment happened *inside* the predicate, so a first call
that threw left the variable unset and StrictMode 2.0 then threw again on the
reporting path — replacing a controlled "observation failed" with an unhandled
exception and burying the original cause. A throwing predicate is now caught,
counted, recorded as `Unavailable` and treated as not-held.

### Observation has five outcomes, and only one of them is absence

The observation reports exactly one of:

| State | Meaning | Cleanup |
| --- | --- | --- |
| `ConfirmedAbsent` | observation worked; nothing attributable is present | verified |
| `ContinuedPresence` | something attributable, or matching, is present | unverified |
| `IdentityMismatch` | the pid exists but is a different process (reuse) | unverified |
| `Unavailable` | the process table could not be enumerated | unverified |
| `Incomplete` | metadata for a new process was missing or unreadable | unverified |

Only `ConfirmedAbsent` counts as absence. `Unavailable` and `Incomplete` are
first-class answers that must never be folded into it: a failed `Get-CimInstance`
returns no rows, and reading that as "no processes found" turns an observation
failure into proof of a clean cleanup. The same rule applies to the helper, where
a failed `Test-ProcessIdentity` comparison previously produced
`$stillMatches = $false` and therefore "the helper is gone".

**The execution-side coverage is part of the verdict, not a statistic.** The
wrapper counted samples it could not take and then decided the outcome from the
post-run window alone, so a run whose live observation never once enumerated the
process table — or never recorded a descendant while the helper was demonstrably
running — still reported a verified cleanup, because the post-run window happened
to be empty. The verdict now requires three further conditions:

| Condition | Meaning |
| --- | --- |
| `executionEstablished` | at least one live sample actually enumerated the table |
| `executionComplete` | no live sample failed to enumerate it |
| `lineageResolved` | no descendant was observed that could not be re-identified |

`executionEstablished` is the one that matters most: a helper that exits between
two polls leaves *no* live observation at all, and that is missing coverage rather
than a clean result. `lineageResolved` covers the subtler case of a descendant
whose creation time could not be read — it may be a process this run started, and
it cannot be re-identified later, so it is recorded as unresolved lineage and
blocks a clean verdict rather than being skipped. All three appear in the evidence
whichever way the verdict goes.

Absence is claimed only when `ConfirmedAbsent` holds across a sustained window,
because one empty sample is equally consistent with a process that is still
exiting. When the verdict is not clean the wrapper records the candidates, its
sample counts and the first failing sample, says they were **not** terminated, and
exits `18` -- the frame classification is reported, but it cannot carry the
verdict, since a successful hello says nothing about a surviving process still
holding the campaign's storage.

### The sustained result is an object, not a Boolean

`Test-Sustained` returns `[pscustomobject]` with `Held`, `Samples`, `Failures`,
`FirstFailure` and `ElapsedSeconds`. In PowerShell any non-null object is truthy,
so the former `$descendantAbsent = Test-Sustained ...` followed by
`if ($descendantAbsent)` was **always true**: every run reported a clean
descendant cleanup, including runs that left a process behind. The verdict now
reads the `Held` property, and the sample counts and first failure are carried
into the evidence so a non-clean result explains itself.

The wrapper also bounds **itself**. `Start-Process -Wait` waits until the launched
process exits, which a helper stuck in pipe teardown, or a descendant holding a
pipe handle, can prevent indefinitely; the helper's own `hello_timeout` and
`terminate_timeout` bound the helper's work, not this script. The wait is now
`WaitForExit(milliseconds)` with a bound derived from the configured timeouts, and
an expired bound is reported as a failure to return with the launcher left
running. Killing the outer launcher and declaring success would be the exact
error the readiness gate already corrected: absence of the watcher is not absence
of the watched.

### The shutdown verdict could claim force that was never used

`Stop-IsolatedSession.ps1` had three defects in the graceful-close path.

1. `$gracefulRequested` was set to `$true` **before** `CloseMainWindow()` was
   called, so a request the API refused still counted as requested.
2. `$gracefulSucceeded` was set from the wait alone, so a process that vanished
   for an unrelated reason — a crash, or the operator closing the window — was
   recorded as an established graceful shutdown even when `CloseMainWindow()`
   had returned `false`.
3. "requested but not succeeded" produced the status `forced-termination` even
   when no `Kill` had been issued, asserting a termination method that never ran.

The close chain is now four separate facts — `closeAttempted`, `closeAccepted`
(assigned from the API result, after the call), `exitObserved`, and a graceful
shutdown established only when the request was accepted **and** the exit was
observed. A request that did not complete and used no force is
`graceful-incomplete` (exit 30), not `forced-termination`.

The schema gate was also bypassed. `identityKnown` was cleared for an
unsupported schema, but descendant processing and the termination path never
consulted `schemaSupported`, so a signalling path added later could have
regained authority from an old record. A single predicate,
`Test-MaySignalProcesses`, is now consulted at every site that can send a
signal — the `WM_CLOSE` and the `Kill` — rather than once at the top.

Malformed records are refused rather than thrown. Under `StrictMode 2.0` a bare
`$session.electronPid` on a record lacking it raises `PropertyNotFoundException`,
which exits with a stack trace and no verdict. Every field is now read through a
presence check, and a record with no pid is refused explicitly.

The verdict logic moved into `Get-ShutdownVerdict` so it can be called directly,
and `Test-ShutdownVerdict.ps1` exercises the real function and the real
authority predicate with constructed facts. The Python model in the test suite
is **supplementary**: it restates the rules and cannot prove the PowerShell. A
consistency test now requires the model and the script to agree on every status
token, so the two cannot drift apart while both keep passing.

`Test-DescendantObservation.ps1` follows the same pattern for the diagnostic's
observation. It extracts `Get-ObservationSnapshot`, `Get-ProcessAncestry`,
`Get-ObservedLineage` and `Get-DescendantObservation` from the wrapper and calls
them for real. It has two halves, kept apart on purpose:

**Deterministic fixtures.** Synthetic process tables passed to the real predicate.
These are the only checks that can pin the identity arithmetic exactly, because a
fixture can give a parent and a child deliberately different creation ticks — no
live pair of processes reliably will, which is why the retained-lineage defect
survived a live test. The fixtures cover: zero, one and multiple ancestors; a
retained child outliving its parent; that child's pid reused; a new child of a
live retained parent; a reused parent pid; an absent parent; missing creation
metadata; a fully-baselined unrelated table (absence); the same table with one
reused pid (not absence); unavailable enumeration; and a runtime/module match that
must yield presence *without* a lineage reason.

**A live integration case.** A real two-generation chain, used only to confirm the
predicate behaves on a real table. It is held open by a **handshake**, not by a
sleep. An earlier revision told the intermediate to start its grandchild, publish
the pids and exit at once, and then required the intermediate to be *alive* while
the test enumerated the table, captured identities and recorded lineage. Those
requirements contradict each other: whether the intermediate was still running was
a race, and "it survived its launcher" was intermittently evaluating a topology
that had already dissolved. Longer sleeps do not fix a race.

Both sides now wait on a marker file in the unique evidence directory, with a
finite deadline on each:

1. the intermediate starts the grandchild and publishes both pids;
2. it waits for a *release* marker, up to its own deadline;
3. the test verifies both instances, captures their original identities and
   records the lineage — while the intermediate is provably alive;
4. the test publishes the release marker;
5. the intermediate exits on its own;
6. the test confirms the original grandchild *instance* still matches its captured
   identity and is attributed specifically through `retained-self`;
7. the grandchild exits on its own within its own bound.

A matching pid is not proof of the surviving grandchild: the pid could have been
recycled, so `Test-ProcessIdentity` against the captured record decides.

**Exit is observed from a verified handle, not inferred from a failed identity
test.** `Test-ProcessIdentity` is fail-closed: it is false for an exited process,
for a recycled pid, for a malformed record, and for an observation it cannot make.
Negating it therefore says "this is not provably our process", which is not the
same statement as "the process is gone" — and a `catch` that mapped an exception to
"gone" turned a failed observation into a successful cleanup. While the topology is
held, the regression now obtains a `Process` object for the grandchild, verifies it
against the original captured identity with `Test-ProcessIdentity -Process`, and
keeps that handle. Exit is `WaitForExit` on that handle, and a timeout is reported
as an exit that was not observed rather than as a pass. If the handle or the
identity cannot be established, the outcome is an incomplete observation, reported
as a failed check.

**Evidence is preserved unconditionally.** The evidence directory holds the pid
files, release marker and both original identity records. It was previously deleted
on success, which is backwards for a regression whose purpose is to prove an
observation happened: the run would erase the only record of it. It is now never
removed, on any path, and its location is printed in the final report. The
intermediate's reported pid is also checked against the process object returned at
launch. Every wait is finite, so a failure at any step ends in a reported check
rather than a hang, and the release marker is published even when capture fails so
the intermediate always gets its chance to exit naturally.

**The baseline is taken once, before anything starts.** The earlier version rebuilt
a baseline from the post-execution snapshot it was evaluating, which is
rebaselining: it can only show that nothing changed since the last look. One
genuine pre-launch baseline is taken before the intermediate is launched and reused
for every later observation in the live case. The absence check is explicitly
scoped — the owned topology is gone *from the pre-launch baseline view*, which is
not a statement about whether every unrelated process on the host is observable,
and is not a containment claim.

**Identity is evaluated before optional classification.** The predicate used to
skip rows with an unreadable `CommandLine` before checking retained identity, so a
process matching a recorded pid and creation time was discarded on the strength of
metadata that has nothing to do with its identity. Retained and live identity are
now decided first; the runtime/module fallback, which genuinely needs the command
line, is gated after them, and a row that reaches it without one is reported
`Incomplete` rather than dropped.

**Successful sampling is not descendant coverage.** A helper that never produced a
launcher yields success on every sample while capturing no lineage at all. When no
lineage was captured the wrapper says so — `LIMITATION: no backend lineage was
captured during execution` — and records it in evidence. A clean verdict then means
"nothing was attributable to this helper from a snapshot", which is a narrower
claim than "no descendant existed", and the difference is stated rather than
silently upgraded.

**No process is killed, anywhere.** There is no `Kill`, no `Stop-Process` and no
`CloseMainWindow` in the file. A regression that force-terminates its own fixtures
reintroduces the very signalling question the diagnostic exists to answer, and a
cleanup that kills its evidence cannot be reviewed: the reviewer has no surviving
process to look at. Every process here is bounded by a timeout and allowed to
exit; a process that does not exit is a **failed check**, reported with its pid and
left running, and the evidence directory is retained rather than deleted so the
investigation has something to work from.

Earlier revisions did the opposite on both counts: they called `Kill` on the
intermediate and the grandchild, discarded the `WaitForExit` results, reacquired
the grandchild by pid, captured a fresh identity immediately before terminating,
and carried an `ownedIdentities` map that was initialized and never populated. None
of that is repaired by adding more kill paths; the fixtures simply no longer need
one.

Native execution of both is reported separately and is **not** implied by the
managed test suite. On a host where PowerShell is unavailable the native results
are `NOT RUN`, and the structural checks in `backend/tests` are the only evidence
that exists. Those checks are deliberately narrow — they assert properties the
text can prove (that `@()` wraps the call, that the blocking wait is gone, that a
catch yields `Unavailable`), and they cannot establish behaviour. Only
`Test-DescendantObservation.ps1` and `Test-ScriptSyntax.ps1` run on Windows do.

### The startup diagnostic did not authenticate anything

The previous `Test-BackendStartupDiagnostic.ps1` generated the session key and
challenge and then stated that it "does not hold the key, so it cannot verify
the MAC". Both halves were wrong: it does hold the key — that is what makes
verification possible — and it accepted a frame on its `kind` field alone, which
is a string the peer chooses. `channel.hello` is a label, not authentication.

The corrected diagnostic verifies the frame the way both production verifiers
do: a 4-byte big-endian length accumulated to exactly the required bytes under a
shared deadline, `2 <= length <= 65536`, exactly `length` body bytes, canonical
JSON re-encoded and compared, the complete envelope schema, protocol version,
direction, session, sequence `0`, the fixed hello `requestId`, nonce and
timestamp freshness, the HMAC over the canonical unsigned envelope with a
constant-time compare, the echoed challenge, and the expected Python version.
Categories are distinct: `verified`, `authentication`, `challenge`,
`runtime-mismatch`, `malformed`, `truncated`, `refused`, `unexpected`.

These checks live in `tools/backend_startup_diagnostic.py`, which imports
`aether.channel.protocol` rather than restating it; the PowerShell layer invokes
it. See "Deterministic defects resolved in the native diagnostics" below for why
the duplicated implementation was removed.

A reason-only object is recognised **only** in its exact form — one key,
`reason`, with a value drawn from a finite allowlist of codes the backend source
can emit before the hello (`campaign_storage_already_used`,
`campaign_storage_unavailable`, `inherited_campaign_history`,
`inherited_mutation_state`, `recovery_state_unverifiable`,
`recovery_state_inconsistent`, `campaign_composition_unavailable`). It is never
accepted as authenticated, and an unknown reason is classified `unexpected`
rather than echoed. The list is derived from the source and cross-checked by a
test; an earlier revision listed `recovery_state_unverified` (never emitted) and
`metadata_only_launch_refused` (emitted only after the hello).

The child environment is the launch resolver's sanitized environment and nothing
else: `SYSTEMROOT`, `WINDIR`, a `PATH` of the runtime directory plus `System32`,
then `AETHER_METADATA_ONLY_LAUNCH` and `AETHER_APP_DB`. The environment is
cleared before it is populated, so nothing ambient is inherited, and no
`PYTHONPATH` is set or read — the interpreter runs with `-P` and `-I` anyway.
The invocation is `-P -I -B -u -m aether.channel.service` with the backend
directory as the working directory, matching the resolver. The campaign root
comes from the validated metadata-only factory, is genuinely fresh, and a
reparse point anywhere on the storage path refuses the run.

The wrapper must only call helpers that exist. It called `Write-Note` at four
places and nothing defined it -- not the wrapper, not the common file -- so under
PS 5.1 it would have failed at its first informational line, after the campaign
root had already been created. Those calls are now `Write-Observed`, and a guard
resolves every custom command in every script under `tools/windows` against the
common helpers and the built-in cmdlets. The guard is scoped to the whole
directory rather than the campaign sequence, because the wrapper was outside that
sequence: that is how the defect survived.

The wrapper validates before it creates. `New-CampaignRoot` throws for a missing
or relative parent, which used to surface as an unhandled exception before any
evidence existed; the parent's existence, absoluteness and reparse-free path are
now checked first, so the operator gets a stated refusal. The helper itself runs
under the candidate-local interpreter with `-I -B -u`, so it imports the protocol
from this repository and not from whatever an operator happens to have installed.
Arguments are passed as an array with each path quoted separately, so a campaign
root containing a space arrives as one argument. And the absence of a process or
of a report is never success: `$exitCode` no longer defaults to 0 behind a null
check, and a zero exit with no classification is refused rather than read as a
verified hello.

The readiness gate no longer accepts a file as authenticated evidence. A
`state: ready` record bound to this pid used to pass, but nothing in the
application writes that file — so the only way it can exist is that a human or a
script created it, and a hand-written record saying "ready" is an assertion, not
an observation. Readiness is now reported as `unproven` (no record) or `invalid`
(an unauthenticated record, reported as a finding), and there is deliberately no
`ready`: authenticated readiness stays unproven pending the separately reviewed
owner observation.

Reads are bounded, and the bound is now actually applied. `hello_timeout` was
accepted, defaulted to 20 s, and never used: `protocol.read_frame` is a blocking
call, so a child that started and then said nothing hung the diagnostic instead
of being classified. The frame read now runs against a deadline that covers the
whole exchange, from before the bootstrap is written:

* `_BoundedFrameReader` runs a thread that does a plain blocking `read` and
  publishes bytes as they arrive; the caller waits on a condition with the
  remaining time. That is the portable mechanism — POSIX `select` cannot wait on
  a Windows anonymous pipe, and a `select`-based fix would not transfer.
* The bytes are still handed to `protocol.read_frame`, unchanged. The class
  decides *when to stop waiting* and *what kind of nothing happened*; it does not
  parse a length prefix or re-frame an envelope. There is one protocol
  implementation, and it is the production one.
* Four nothing-shapes are distinguished, because they point at different causes:
  `timeout-no-frame` (nothing at all), `timeout-partial-header` (fewer than four
  bytes), `timeout-partial-body` (a header and a short body), and the EOF
  variants `eof-before-any-frame` / `header-truncated-at-eof` /
  `body-truncated-at-eof`. End-of-stream is not the same event as a deadline, and
  neither is malformed framing — a length the production decoder refuses fails
  immediately rather than consuming the deadline.
* Timeouts are validated before anything is created: finite, positive, and no
  more than 600 s. A `NaN` compares false against everything, so an unvalidated
  one would silently disable every deadline check.

stderr is drained to EOF on its own thread. The earlier version stopped reading
once it had counted 256 KiB, which reintroduced the deadlock it was written to
avoid: the child kept writing into a pipe nobody was reading, filled it, and
blocked while the diagnostic waited on stdout. The cap now applies only to the
number *reported* (`stderrBytesDiscarded`); the true total is `stderrBytesDrained`.
Contents are counted and discarded, never reported.

Launch failure, a broken pipe before the bootstrap, a reader failure and a
termination failure are each a controlled outcome with its own code
(`launch-failed` 16, `reader-failed` 15, `cleanup-failed` 17). A cleanup failure
*replaces* the classification rather than sitting beside it: a child left running
holds the campaign's storage, so no other conclusion is safe, and no exit code of
0 can be produced. A regression covers a child writing 600 KB to stderr before
its stdout frame: the frame still arrives, intact, in milliseconds.

The reader's memory is bounded too. It accumulates at most one length prefix
plus one maximum frame (`4 + protocol.MAX_FRAME`), which is the largest buffer
that could still become a valid first frame; anything past that is counted and
dropped. Once a complete frame has been handed to the classifier the thread stops
storing entirely and only drains, so a child that keeps writing after its frame
cannot grow the buffer — the earlier version appended every byte it read and
would have grown without bound against a chatty child. Reported separately:
`frameBytes` (the frame), `bytesReceived` (what was buffered when it was
recognised, which can include trailing bytes from the same read),
`bytesDiscardedBeyondFrame`, and `readerStopped` / `stderrStopped` so a thread
that failed to finish is visible rather than assumed clean.

Cleanup succeeds only when three separate facts hold: the child stopped, the
stdout reader thread ended, and the stderr drain thread ended. The stderr thread
was previously measured and then left out of the decision, so a run whose stderr
pipe never reached EOF -- meaning this process still held a thread and a handle
for a child it believed it had cleaned up -- could still report success.
Recording a fact is not testing it. A cleanup failure still replaces the
classification, but the frame verdict is preserved in `frameClassification`:
it is real evidence, and the next reader needs it, but it cannot stand as the
run's verdict.

Termination is raise-safe. `terminate()` and `kill()` raise when the OS refuses
them — a `PermissionError` against an exiting process on Windows, a
`ProcessLookupError` against one that has gone — and an exception from the
cleanup path would escape the `finally` that clears the session secrets and
closes the pipes, replacing a reportable verdict with a traceback. Each attempt
is now wrapped, a refusal means "this did not stop it", and pipes are closed on
every path through a single `finally`. The forced `kill()` fallback is covered on
its own: a process that refuses both primitives yields `cleanup-failed` and exit
17, never 0.

**A natural exit is preferred, and bounded.** The helper closes the child's stdin
after writing the bootstrap, and `service.py`'s request loop exits when
`read_frame` returns `None` at EOF. A backend that has read the bootstrap and
answered the hello therefore finishes on its own, releasing storage, sockets and
log handles in the order it chose. Terminating first is not merely impolite: on a
Windows virtual environment the direct child may be an interpreter **launcher**,
and killing it can leave the real backend alive with nothing watching it. Only a
natural exit makes "the process ended" and "the work finished" the same event.

The wait is therefore `process.wait` for `NATURAL_EXIT_GRACE_SECONDS` (2 s, capped
by `terminate_timeout`) before the termination path is considered. A child that
ignores EOF is exactly what the fallback exists for, so the grace is a grace and
not the primary wait — the child already had the whole `hello_timeout` to do its
work, and charging the full termination timeout to every stuck run would buy no
information. `measurements["exitedNaturally"]` records which path was taken, and
the three-condition cleanup gate is unchanged: success still requires
`terminated`, `readerStopped` and `stderrStopped` together.

**What a `refused` result establishes, and what it does not.** It reproduces the
framed non-envelope refusal `{"reason":"campaign_storage_unavailable"}` and
confirms that the client reports it as a malformed protocol frame. That is an
error-classification defect. It does **not** establish the cause of the native
Windows startup failure, which remains unknown. Production frame handling was
not altered, and the metadata-only refusal gates were not weakened.

## Deterministic defects resolved in the native diagnostics

Review of the corrected procedures found four defects that did not depend on any
policy decision — each was deterministically wrong, and each is fixed here with a
regression that fails against the old code. The native runtime remains
unavailable, so **native PowerShell execution is NOT RUN**. The delegated
protocol helper, however, executes against the real backend on any platform, and
that is what the regressions exercise.

### The bootstrap was four bytes short

`Test-BackendStartupDiagnostic.ps1` built an 88-byte bootstrap:

```
MAGIC(8) | session(16) | channel key(32) | challenge(32)
```

The backend reads five fields:

```
MAGIC(8) | session(16) | channel key(32) | challenge(32) | gesture key(32) = 120
```

The gesture key is an independent per-launch secret (`Decision A`), separate
from the channel key. Whatever the diagnostic proved, it was not a finding about
backend startup: it killed the child inside `read_exact`, before the metadata-only
gate, before storage was opened and before any hello could be emitted.

This was reproduced against the real reader rather than argued from the source:

```
production requires: 120 bytes (8 magic + 16 + 32 + 32 + 32 gesture)
diagnostic writes:    88 bytes, then closes stdin
read_exact raised EOFError: incomplete channel bootstrap
```

Production Electron already sent all five fields; the defect was in the
diagnostic only. The corrected helper generates the gesture key independently and
overwrites every ephemeral secret once verification is complete.

### The diagnostic was a second protocol implementation

The PowerShell layer carried its own frame reader, canonical JSON encoder,
envelope schema and HMAC comparison — a security-critical wire format
reimplemented in a language with no execution coverage on the host that runs the
tests. That is how an 88-byte bootstrap shipped twice without being noticed.

The protocol now comes from `aether.channel.protocol` — the module the backend
itself uses — through `tools/backend_startup_diagnostic.py`, which *imports*
rather than restates: `protocol.validate()` for the envelope, `protocol.read_frame()`
for exact-length reception, `protocol.canonical()` for the MAC pre-image, and the
production `signed`/`verify` for authentication. PowerShell keeps only what
requires a native Windows host: verifying prerequisites, creating a genuinely
fresh disposable root through the validated factory, refusing a reparse point,
and controlling the launch environment.

Two further corrections came with it:

- **stderr is drained on its own thread.** The previous pump advanced only
  between reads, so a child that wrote while a header or body was being
  accumulated could fill the pipe and block forever. The thread reads to EOF and
  keeps only a byte count.
- **a virtualenv interpreter is not resolved through its symlink.** `resolve()`
  on POSIX selects the *base* interpreter, dropping the environment's packages;
  the child then dies on an import and the diagnostic reports its own mistake as
  a backend finding. `abspath` is used instead. The resolver this mirrors uses
  `resolve()` and is safe because a Windows virtual environment copies the
  executable rather than linking it.

All eight classifications are retained — `verified`, `authentication`,
`challenge`, `runtime-mismatch`, `malformed`, `truncated`, `refused`,
`unexpected` — with the same finite refusal allowlist and the same rule that a
reason-only object is never authenticated and an unknown reason is never echoed.

### The refusal list was used before it was initialized

`Stop-IsolatedSession.ps1` called `$identityRefusals.Add(...)` in the schema gate
and then created the list further down the file. Under `StrictMode 2.0` that is
not an append to an empty list, it is a missing-method failure: **every malformed
record** — precisely the input the refusal path exists for — aborted with an
exception instead of producing a refusal and a verdict. The initialization now
precedes every use, and a guard test reads the script and fails if it ever moves
back.

### A clean verdict did not require observing anything

`Get-ShutdownVerdict` accepted `ObservedAbsent` and never used it, so `clean`
meant "no failure was detected" rather than "nothing survived". With

```
GracefulRequested false, GracefulSucceeded false, ForcedTermination false,
ObservedAbsent false, OwnerCount 0, ContainmentOk true,
UnverifiedCount 0, IdentityRefusalCount 0
```

the verdict was `clean` and exit 0 — a clean shutdown that had observed nothing.
A clean verdict now requires observed absence, containment, no surviving
listener and no unresolved ownership failure; the absence check is evaluated last
so it can only downgrade a verdict, never mask a more serious finding. The new
`absence-unobserved` status exits 36. An empty candidate set is treated as *not
observed* rather than vacuously clean.

The close chain remains four separate facts — attempted, accepted, observed exit,
forced termination — so a request the API refused is never counted as requested,
an unrelated exit is never counted as a graceful shutdown, and no force is
claimed when no `Kill` was issued.

### The identity predicate threw on malformed records

`Test-ProcessIdentity` read `processId`, `executablePath`, `executableSha256` and
`startTimeTicks` directly. A record missing one raised
`PropertyNotFoundException`; a `startTimeTicks` holding text raised on the cast
to `[long]`. This is the gate that decides whether a process may be signalled, so
an exception there unwinds the caller and can skip the verdict entirely.

Every required field is now checked for presence and type before it is read or
converted, and a malformed record is refused. A numeric field holding a numeric
*string* is refused too: `[long]` would accept it, and a string that happens to
parse is not a recorded measurement.

The exited-process test previously counted a failed identity capture as a pass —
`if ($null -eq $probeRecorded) { Write-Check ... $true }`. It proved nothing of
the kind: it reported success for never having had an identity to test with. It
now requires a valid identity captured **while the probe is alive**, asserts that
identity verifies against the live process, then asserts the probe has exited,
and only then asserts the recorded identity is refused. Cleanup uses the original
owned `Process` object and the original captured identity, never a baseline
re-established immediately before signalling.

### A false readiness record contradicted the honest one

`Start-IsolatedSession.ps1` emitted an unconditional
`backend-readiness` record with `state = 'ready'` on every run — including when
the separately recorded authenticated state was `unproven`. A record that says
ready while the only other record says unproven is a false success.

The record is removed. Only the conditional `authenticated-readiness` record
remains, carrying `unproven`, `ready` or `invalid`. Because no application-side
producer for a readiness file exists, the procedure now takes the owner-observation
route end to end, and the executable output matches it:

1. The process/storage checkpoint completes and is reported as such.
2. Authenticated desktop/backend readiness is reported as **NOT YET ESTABLISHED**
   (`unproven`), which is an absence rather than a failure.
3. The owner is told to observe the application's own backend status and report
   it — and explicitly **not to pair** and **not to create or edit a readiness
   file**, because a hand-written record is not evidence.
4. Pairing is a separate, authorized step after that evidence has been reviewed.

The script no longer prints a runnable pairing invocation, because the
instruction an operator actually follows is the one printed.


---

## Native-04 Corrected Procedure (3-Directory Isolation & Graceful-Only Shutdown)

Native-04 supersedes the retired Native-03 two-flag VS Code commands and
pairing-first sequencing:

1. **Non-launching preparation:** Run `tools/windows/Prepare-VSCodeCampaign.ps1`
   to verify `Code.exe`, `bin\code.cmd`, `resources\app\out\cli.js`,
   `--user-data-dir` / `--extensions-dir` / `--shared-data-dir` support,
   capture `ordinaryStateBaseline`, and write `settings.json` (`update.mode: none`,
   `settingsSync.enable: false`, `telemetry.telemetryLevel: off`).
2. **Separately authorized VSIX installation:** Run
   `tools/windows/Start-VSCodeCampaign.ps1 -PreparationRecordPath <path> -InstallExtension`.
3. **Separately authorized isolated GUI launch:** Run
   `tools/windows/Start-VSCodeCampaign.ps1 -PreparationRecordPath <path> -LaunchGui -AuthorizeGuiLaunch`.
4. **Exact synthetic workspace registration & pairing:** Authorize registration
   of only the synthetic workspace in AETHER, then generate one fresh pairing
   credential and authenticate immediately through the trusted UI.
5. **Graceful-only shutdown:** Run `tools/windows/Stop-IsolatedSession.ps1 -GracefulOnly`.
