# WP03 — Owner-side Windows syntax evidence

This document records Windows results the **owner** observed on a Windows host.
It exists so that a real result is not confused with the Arena development
sandbox, which has no PowerShell and therefore cannot produce one.

Evidence from those two sources is not interchangeable, and neither is evidence
from two different candidates.

---

## 1. What the Arena sandbox can and cannot produce

| | Arena sandbox | Owner Windows host |
| --- | --- | --- |
| PowerShell parser available | **No** | Yes — Windows PowerShell 5.1 |
| Can run `Test-ScriptSyntax.ps1` | No | Yes |
| Can run a campaign | No | Possible, **not authorized** |
| What its `.ps1` results prove | Text and form only | Parsing, and (if run) execution |

The sandbox runs **CPython 3.11.2 on Linux**. The campaign requires **CPython
3.12.10**. Sandbox results are supplemental and are never Windows acceptance
evidence.

---

## 2. Owner-observed syntax results

### 2.1 Candidate `4e9cc78` (Checkpoint 14)

| Field | Value |
| --- | --- |
| Candidate tested | `4e9cc78a1f709eda3558e6bc0753ce563555c001` |
| PowerShell | `5.1.26100.9818` |
| Timestamp (UTC) | `2026-12-04T14:35:16.7994343Z` |
| Scripts parsed | 9 |
| Failed | 0 |
| Campaign executed | **false** |
| Archive SHA-256 | `5ED6038A203DA58C4BCC9D28EF8DBDCE29F90C85AE9D3BF3488394550C88226D` |
| Evidence file | `D:\AETHER-WP03-Syntax-9ff46fb2a82443ce8d37b22a2b8143fe\syntax-report.json` |

**What this establishes:** on Windows PowerShell 5.1, the nine campaign scripts
as they existed at `4e9cc78` parse without error.

**What it does not establish, and must not be read as establishing:**

- that any campaign ran, or that any stage works — `CampaignExecuted: false`;
- that the scripts behave correctly, only that they load;
- anything about the current candidate (see §3);
- any launch, pairing, observation or cleanup result.

This is a syntax result and nothing more.

### 2.2 Candidate `b3dd790` (Checkpoint 15)

| Field | Value |
| --- | --- |
| Candidate tested | `b3dd790c50a73ae052b545aeec9049131cf41779` |
| PowerShell | `5.1.26100.9818` |
| Timestamp (UTC) | `2026-12-04T15:08:55.1443334Z` |
| Scripts parsed | 9 |
| Failed | 0 |
| Campaign executed | **false** |
| Archive SHA-256 | `E9D61D96B0035E6A658C4A6C3D1452F6F5F735DAA1B928A1AFFBC8778BAEB7FF` |
| Evidence file | `D:\AETHER-WP03-Syntax-92bf815d311c4f80865ce09a8867d67e\syntax-report.json` |

**What this establishes:** on Windows PowerShell 5.1, the nine scripts as
Checkpoint 15 left them parse without error. This closes the CP15 syntax gap
that §3 previously recorded.

**What it does not establish:** the same limits as §2.1 - no campaign ran, no
stage was exercised, and it says nothing about any later candidate.

### 2.3 Candidate `a0916da` (Checkpoint 16)

| Field | Value |
| --- | --- |
| Candidate tested | `a0916da88a75acd5e1f2d9221fe2b55fc2d7cb64` |
| PowerShell | `5.1.26100.9818` |
| Timestamp (UTC) | `2026-12-04T16:47:45.0429327Z` |
| Scripts parsed | 9 |
| Failed | 0 |
| Campaign executed | **false** |
| Archive SHA-256 | `EF8636676A1A1E0A75C57592B474C2DDFFB2F63D210B762D53DB7F09730A146A` |
| Evidence file | `D:\AETHER-WP03-Syntax-77e226621b1145739d59a57b7b564fb2\syntax-report.json` |

**What this establishes:** on Windows PowerShell 5.1, the nine scripts as
Checkpoint 16 left them parse without error.

**What it does not establish:** no campaign ran, no stage was exercised, and it
says nothing about the ten scripts of Checkpoint 17 (see §3).

The same owner session also prepared an isolated detached worktree for
Checkpoint 16 at
`D:\AETHER-WP03-Build-3156b81daaa2487692881589339788bf\source`. Source
preparation passed: the original checkout was preserved, the candidate tree was
clean, all three lockfiles were hashed, and **no dependencies were installed and
no application was launched** at that stage. That is a preparation result only -
it is not a dependency-installation result and not a test result.

### 2.4 Candidate `b992c83` (Checkpoint 17)

| Field | Value |
| --- | --- |
| Candidate tested | `b992c83cbf13afb7320085f8caaad34e704093c4` |
| PowerShell | `5.1.26100.9818` |
| Timestamp (UTC) | `2026-12-05T02:00:42.7658374Z` |
| Scripts parsed | **10** |
| Failed | 0 |
| Campaign executed | **false** |

**What this establishes:** on Windows PowerShell 5.1, all ten scripts as
Checkpoint 17 leaves them parse without error. This is the first result covering
the tenth script, `Test-CandidateVerification.ps1`.

It still establishes nothing about behaviour: no stage ran, and no campaign ran.

### 2.5 Candidate-local locked dependency preparation for `b992c83`

| Field | Value |
| --- | --- |
| Timestamp (UTC) | `2026-12-05T02:00:59.6852572Z` |
| Candidate | `b992c83cbf13afb7320085f8caaad34e704093c4` |
| CPython | `3.12.10`, **64-bit** |
| `uv` | `0.13.8` |
| Installed packages | **45** |
| Locks unchanged | true |
| Candidate clean | true |
| Original checkout preserved | true |
| Tests executed | **false** |
| Application launched | **false** |
| Candidate source | `D:\\AETHER-WP03-Build-3156b81daaa2487692881589339788bf\\source` |
| Backend environment | `D:\\AETHER-WP03-Build-3156b81daaa2487692881589339788bf\\source\\backend.venv` |
| Evidence | `D:\\AETHER-WP03-Build-3156b81daaa2487692881589339788bf\\verification-cp17-1277f60b09fa40e1afff703c6caf35bf` |

**What this establishes:** the required pinned runtime and a locked environment
now exist on the owner host, built from the candidate's own `backend/uv.lock`,
without changing any lockfile and without touching the original checkout. The
45 distributions match what the verification script's provenance step expects
to enumerate.

**What it does not establish:** that any test passed, that the backend behaves
correctly on that interpreter, or anything about the application. `Tests
executed: false` and `Application launched: false` are part of the result, not
caveats added afterwards.

### 2.6 Focused backend verification on `b992c83` under CPython 3.12.10

| Field | Value |
| --- | --- |
| Tested candidate | `b992c83cbf13afb7320085f8caaad34e704093c4` |
| Timestamp (UTC) | `2026-12-05T02:50:05.4563803Z` |
| Runtime | CPython `3.12.10` AMD64, 64-bit |
| Environment | the candidate-local locked environment |
| Ruff | passed, exit 0 |
| Mypy | zero issues across **163** source files, exit 0 |
| Focused regressions | **49 passed**, exit 0 |
| Metadata contract | **11 passed, 30 deselected**, exit 0 |
| Total selected | **60 passed, zero failures** |
| Candidate clean | true |
| Locks unchanged | true |
| Original checkout preserved | true |
| Full backend suite executed | **false** |
| Application launched | **false** |
| Native campaign executed | **false** |
| Evidence | `D:\\AETHER-WP03-Build-3156b81daaa2487692881589339788bf\\tests-cp17-7d21ff6e0c284d6184f4f212e4d4643b` |

The evidence directory contains `test-report.json`, the stage logs and two JUnit
XML files.

**What this establishes:** the backend runs correctly under the pinned
interpreter with the locked distributions on Windows, for the 60 selected
regressions, and both static checks pass on that host.

**What it does not establish — and must not be read as establishing:**

- that the *whole* backend suite passed. `FullBackendSuiteExecuted: false`.
  This is a focused selection, not a full run.
- anything about the application. `ApplicationLaunched: false`.
- anything about a native campaign. `NativeCampaignExecuted: false`.

**Attribution.** This result belongs to candidate `b992c83` — the **published**
candidate. It must **not** be attributed to `2127842` or `08c839b`: those are the
unpublished corrections, they contain changes the owner has not run, and an
earlier candidate's result says nothing about later bytes for the same reason a
parse result does not.

### 2.7 First full-suite Windows verification of `0f33432`

| Field | Value |
| --- | --- |
| Candidate | `0f3343239a732758b2ebd164bd94cfcf5bf79b87` |
| Timestamp (UTC) | `2026-12-05T04:09:08.1785887Z` |
| Runtime | CPython `3.12.10` AMD64 64-bit, existing locked environment |
| PowerShell 5.1 syntax | 10 parsed, 0 failures |
| Dependency compatibility | 45 packages compatible, inventory unchanged |
| Ruff / Mypy | exit 0 / exit 0 (163 source files) |
| Backend collection | **1706** tests |
| Backend execution | **4 passed, 1 failed**, stopped at first failure |
| Not reached | 1701 |
| FullBackendPassed | **false** |
| ArtifactPreparationPassed | **false** |
| LocksUnchanged | true |
| CandidateHeadPreserved | true |
| TrackedSourceClean | true |
| OriginalCheckoutPreserved | true |
| ApplicationLaunched | false |
| NativeCampaignExecuted | false |
| AppContainerActivated | false |
| RealModelExecuted | false |
| Evidence | `D:\\AETHER-WP03-Build-3156b81daaa2487692881589339788bf\\final-verification-04a9efe2e91e44c2867e39ee037b50a1` |

**The failing node**, which is the only backend failure observed:

`tests/coding/test_bridge.py::test_bridge_accepts_sensitive_context_only_as_correlated_server_response`

`TransportError: buffer_hash_mismatch: workspace evidence was refused`

**Diagnosis.** Not a production defect. The fixture wrote the file with
`write_text("value = 1\n")`, which translates to CRLF on Windows, while the test
supplied an LF `source_text`; the evidence helper then derived `buffer_sha256`
from `read_bytes()`, so the buffer hash silently became the disk hash:

| Bytes | Length | SHA-256 |
| --- | ---: | --- |
| LF `value = 1\n` | 10 | `585c93666fcb046b7b264d3fa73202aa2a38254ae82a4b3ba19e873c2d5a9886` |
| CRLF `value = 1\r\n` | 11 | `f05a65413338d4d74cc2e7115db156601cfcb7838936e091cb74c7ecf0609277` |

The second digest is the one in the owner's failure output. Workspace validation
was correct to refuse inconsistent evidence; the fixture was wrong. See §2.8 for
the correction.

**What this does not establish:** the full suite passed (`FullBackendPassed:
false`), artifacts were prepared (`ArtifactPreparationPassed: false`), or anything
about the application. 1701 tests were never reached, so this run says nothing
about them either way.

### 2.8 Cross-platform newline correction

The defect was fixed in the fixtures and the test helper, not in production
hashing. Reproducing Windows text-mode translation on Linux (`write_text` with
`newline="\r\n"`) produced exactly the CRLF digest above, which is what made the
defect diagnosable without a Windows host.

Two fixes:

- **Fixtures** for the failing test and one other now write explicit bytes
  (`write_bytes(b"value = 1\n")`), so the disk content is identical on every
  platform.
- **The evidence helper** now derives `buffer_sha256` from the supplied
  `source_text` and `disk_sha256` from `read_bytes()`. They are different
  identities and must stay different; deriving both from disk made the platform
  decide which digest the buffer had.

**A second latent failure was found and pre-empted.** Running the whole suite
under the same simulation showed the same defect in a second node the owner had
not reached (`test_expired_sensitive_evidence_is_evicted_on_session_listing_and_all_context_reads`).
Both are fixed; the audit covers the whole suite rather than the reported node.

**A third, separate Windows blocker was found by audit.**
`backend/tests/fixtures/coding/manifest.json` pins exact byte counts and SHA-256
values for nine fixtures, verified by reading raw bytes. Only
`line_endings/` was `-text` protected, so under `core.autocrlf=true` the seven
LF fixtures would be rewritten on checkout and the manifest test would fail for
a reason unrelated to the code. `.gitattributes` now marks the whole
`backend/tests/fixtures/coding/` tree `-text -diff`.

**Verification.** The full backend suite passes identically on Linux and under
Windows newline simulation: **1712 collected = 1703 passed + 9 skipped, 0
failed**. That is not a Windows result and is not reported as one.

### 2.9 Owner fixture-integrity incident and its resolution

The owner advanced the isolated Windows checkout to
`14c97bd02ea01c3fb034311f655a33fa615f8368` successfully, then the focused
verification stopped **before pytest**: seven of the nine byte-exact fixtures
still held CRLF-converted bytes from an earlier checkout.

**The `.gitattributes` rule was correct and is not at fault.** `-text` is
applied when Git writes a file, so adding it cannot rewrite a working tree that
predates it. Re-checking out an existing tree does not restore those files.

**The reported differences were exclusively newline translation.** Each
observed count was the LF count of the manifest-pinned content plus one byte per
LF, which is what `\n` -> `\r\n` produces and all it produces:

| Fixture | Manifest bytes | Observed | LFs | +1 per LF |
| --- | ---: | ---: | ---: | ---: |
| `dependency_change/pyproject.toml` | 93 | 97 | 4 | 97 |
| `multi_file/src/rate.py` | 54 | 56 | 2 | 56 |
| `multi_file/tests/test_rate.py.fixture` | 80 | 84 | 4 | 84 |
| `single_file/before.py` | 28 | 30 | 2 | 30 |
| `single_file/test_answer.py.fixture` | 72 | 76 | 4 | 76 |
| `stale_editor/disk_after_observation.py` | 10 | 11 | 1 | 11 |
| `stale_editor/observed.py` | 10 | 11 | 1 | 11 |
| `line_endings/crlf_final_newline.py` | 28 | 28 | 0 | 28 |
| `line_endings/crlf_no_final_newline.py` | 26 | 26 | 0 | 26 |

The two protected CRLF fixtures were unaffected because CRLF is already their
canonical form, so translating them is a no-op. That is why they were the pair
that passed, and it is not evidence that the tree was clean. `manifest.json`
(1468 bytes) and `README.md` (1361 bytes) are the two tracked files in that
directory that the manifest does not pin; they were initially missed and were
later restored as well.

**A second, distinct condition followed the byte restoration.** After all
eleven tracked fixture-tree files matched their committed bytes, Git still
reported nine paths as unstaged modified while `git diff --raw` was empty. This
was an **index-state inconsistency**, resolved by verified entry
reconstruction: a fresh diagnostic index reported the worktree clean, the
existing index was backed up, and the nine affected entries were rebuilt using
their unchanged committed object identities. Both normal and independently
refreshed `git status` were clean afterwards.

The file-mode, fsmonitor and `assume-unchanged` explanations were all tested and
**none was established as the cause**; no further index investigation was
requested. What is known is the shape of the state and the fact that
reconstructing entries from unchanged object identities resolved it without
touching a single file.

**Nothing was changed to accommodate any of this.** Fixture bytes, the manifest,
the integrity assertions and `.gitattributes` are untouched, because weakening
any of them would remove the check that detected the condition.

### 2.10 Focused Windows coding regression on `14c97bd` — PASSED

| Field | Value |
| --- | --- |
| Candidate | `14c97bd02ea01c3fb034311f655a33fa615f8368` |
| Timestamp (UTC) | `2026-12-05T05:58:34.975585+00:00` |
| Interpreter | CPython 3.12.10, AMD64 64-bit |
| Modules | `tests/coding/test_bridge.py`, `tests/coding/test_fixtures.py` |
| Result | **18 passed, 0 failed, 0 skipped**, 0.37 s |

Owner-reported assertions:

```
FourWayObjectIdentitiesVerified : 11
FreshDiagnosticIndexClean       : true
IndexEntriesReconstructed       : 9
IndexRefreshExitCode            : 0
StagedContentChanges            : false
FixtureBytesUnchanged           : true
CandidateClean                  : true
LocksUnchanged                  : true
OriginalCheckoutPreserved       : true
TestsExecuted                   : true
CodingRegressionExitCode        : 0
CodingRegressionsPassed         : true
FullBackendSuiteExecuted        : false
ApplicationLaunched             : false
NativeCampaignExecuted          : false
```

Evidence directory:
`D:\AETHER-WP03-Build-3156b81daaa2487692881589339788bf\index-diagnostic-0a3082f656494b0cb0ff137fd993d04d`
(original index backup, object-identity comparisons, JUnit XML, logs and
`verification-report.json`).

The previously failing `test_bridge_accepts_sensitive_context_only_as_correlated_server_response`
passed, as did both LF and CRLF positive cases, mismatch refusal, separate
buffer/disk identity, sensitive evidence eviction and fixture manifest
verification.

**Scope, stated plainly.** This is a **two-module focused coding regression** on
`14c97bd`. It is not a full backend suite, and `FullBackendSuiteExecuted` is
false. It is the only Windows pytest result for `14c97bd`, and it says nothing
about any later commit. The 60-test Windows pass remains attributed exclusively
to `b992c83`, and no Windows result is claimed for the successor corrections.
No application was launched and no native campaign ran.

### 2.11 Windows focused verification of `2a4246f` — one failure, diagnosed

| Field | Value |
| --- | --- |
| Candidate | `2a4246fc0636038902d7dd257297de482b508d43` |
| Timestamp (UTC) | `2026-12-05T11:51:44.498685+00:00` |
| Interpreter | CPython 3.12.10, AMD64 64-bit |
| PowerShell syntax | **10/10 passed** |
| Fixture-tree byte integrity | **11/11 passed** |
| Dependency compatibility | 45 packages compatible; inventory unchanged |
| `HatchlingAvailable` | false |
| Ruff | passed |
| mypy | 163 source files, no issues |
| Focused pytest | **21 collected, 20 passed, 1 failed, 0 skipped**, 2.86 s |
| `FullBackendSuiteExecuted` | false |
| `CandidateClean` / `LocksUnchanged` / `OriginalCheckoutPreserved` | true / true / true |
| `ApplicationLaunched` / `NativeCampaignExecuted` | false / false |

Evidence:
`D:\AETHER-WP03-Build-3156b81daaa2487692881589339788bf\backend-final-e80fbc8d26d94a9f9dd36af14ded8941`

The 18 coding/fixture regressions passed, and **both portable missing-store
regressions passed**. The single failure was
`test_a_missing_store_is_refused_when_the_directory_denies_writes`.

**The failure was in the test harness, not the application.** The denial test
reached its final exit-code assertion, so its denial canary, unused-storage
check, genuine `None` return, ACL removal and restoration write canary all
completed without raising. The child then returned **exit 1 instead of exit 4**,
with this traceback:

```
service.py:49 imports asyncio
asyncio.windows_events imports _overlapped
OSError: [WinError 10106] The requested service provider could not be loaded or initialized
```

The child never reached the application's startup refusal logic. `_campaign_env`
replaced the subprocess environment with `PATH`, `LANG`, `LC_ALL` and the two
campaign variables, and **omitted `SYSTEMROOT`**. Per python/cpython#118234 a
replacement environment on Windows must supply it; the real desktop launcher
already does, at `apps/desktop/electron/launch-spec.ts:147-156`, together with
`WINDIR` and a `System32` PATH entry.

**This is important to read correctly:** the test did not "fail to refuse". The
application was never asked. Treating exit 1 as a storage refusal would have
been the actual defect, which is why the assertion now distinguishes the two.

### 2.12 Native confirmation of the missing `SYSTEMROOT`

The owner ran a Python child-bootstrap probe on the actual Windows host, against
`2a4246f`, under CPython 3.12.10 AMD64. Each case changed exactly one thing:

| Case | Environment | Exit | Result |
| --- | --- | ---: | --- |
| A | `PATH`, `LANG`, `LC_ALL` | 1 | `asyncio` → `_overlapped` → `WinError 10106` |
| B | A **+ `SYSTEMROOT`** | 0 | `IMPORT_OK`, empty stderr |
| C | B **+ `WINDIR` and System32 PATH** | 0 | `IMPORT_OK`, empty stderr |

Evidence:
`D:\AETHER-WP03-Build-3156b81daaa2487692881589339788bf\child-env-probe-04526a31bf6c431b98099c61d2c2c175`

**Case B is the discriminating case.** It changed only `SYSTEMROOT` and
eliminated the failure, so the missing variable is the confirmed root cause on
the actual target host. Case C adds `WINDIR` and a `System32` PATH entry and is
indistinguishable from B here: it produced no further change, so the PATH
composition below is a *consistency* requirement, **not** a second demonstrated
failure. Nothing in this repository claims otherwise.

**What this does not establish.** It is a child-bootstrap diagnostic. It is not
application acceptance, not a passing directory-denial regression, and not a
full-suite result. The `2a4246f` candidate keeps its actual 20-of-21 focused
result; the native directory-denial test is **not** retroactively marked as
passed.

### 2.13 PATH consistency and stricter root validation

Two defects were found by review in the first correction, and neither is a
native failure:

**PATH replacement.** The helper composed a Windows `PATH` containing the
runtime directory and `System32`, but the migrated callers passed their
interpreter directory as `path=`, which replaced the entire value and removed
`System32`. The argument is now `runtime_dir=` — a *component* — and `PATH` is
assembled per platform. `windows_runtime_path` joins with `\` and `;`
explicitly, because this branch describes Windows even when a POSIX host
exercises it and `Path` would emit a forward slash. A genuinely exact `PATH` is
still expressible through `path_override=`, which is named so that using it is a
visible choice rather than an accidental deletion of `System32`.

**Weak root validation.** A system root must now be absolute, exist, and contain
`System32`. These are **structural** checks: they reject a root that could not
be a Windows directory and keep a replacement environment from silently pointing
at nothing. They do **not** authenticate an operating-system installation — any
directory of that shape satisfies them.

The allowlist stays closed; the full ambient environment is still never
inherited.

### 2.14 Native storage-denial regression **PASSED** on `9da906a`

The blocker recorded in §2.11 is **closed**, on candidate-scoped evidence.

| Field | Value |
| --- | --- |
| Candidate | `9da906af951d94808e1d39edcdc64d82ab081f29` |
| Interpreter | CPython 3.12.10, AMD64 64-bit |
| Fixture integrity | **11/11 passed** |
| Dependency compatibility | 45 packages compatible; inventory unchanged |
| Ruff | passed |
| mypy | 163 source files, no issues |
| Native storage-denial regression | **1 passed**, 1.06 s |

Passed node:
`tests/test_phase2_metadata_only_launch.py::test_a_missing_store_is_refused_when_the_directory_denies_writes`

Evidence:
`D:\AETHER-WP03-Build-3156b81daaa2487692881589339788bf\backend-diagnostic-81c3cb2a3b04438baedf5105f7340a63`

This is the test that failed on `2a4246f` with exit 1 instead of 4. It now
passes, which means the real Windows permission denial, the child
initialization, the storage refusal, the exit-code assertion, the absence of
`channel.hello` and the ACL restoration assertion all held on the target host.
The `icacls` branch is therefore **executed and verified on Windows** — the one
piece of this work that Linux could never establish.

**Scope.** One node. It is not a full-suite result. The full backend run was
started and **interrupted by the owner**, so no completion or success is claimed
for it (see §2.15).

### 2.15 The interrupted full backend run — what is and is not known

The owner interrupted the full backend diagnostic with Ctrl+C because the
terminal showed no progress.

**Absence of terminal output does not establish a hang.** The wrapper redirected
output into `full-backend.log` rather than streaming it live, so a silent
terminal is consistent with a healthy run whose stdout went to a file. No
conclusion about the cause is drawn here, and none should be drawn from this
document: the owner is inspecting the existing log and checking for remaining
candidate-associated processes.

Consequently:

- **No full Windows suite has completed.**
- There is no full-suite count, pass rate or duration for `9da906a`.
- The Linux figures in this repository (1730 collected) describe Linux and are
  not a substitute.

Whatever the log shows is the next fact, and it belongs in this section when it
arrives rather than being inferred in advance.

### 2.16 Partial Windows suite on `9da906a` — 12 failures, not a complete run

The owner recovered the log from the interrupted run. What it recorded:

| Field | Value |
| --- | --- |
| Candidate | `9da906af951d94808e1d39edcdc64d82ab081f29` |
| Outcomes recorded | **1402** (1361 passed, 12 failed, 29 skipped) |
| Warnings | 3 |
| Duration before interruption | 245.51 s |
| Termination | `KeyboardInterrupt` |
| Suite complete | **No** |
| Candidate HEAD / worktree | correct / clean |
| Residual candidate processes | none found |

The collection is confirmed at **1730**, so the gap is now exact:

| Quantity | Value |
| --- | ---: |
| Collection | 1730 |
| Completed outcomes (1361 + 12 + 29) | **1402** |
| JUnit testcase records | **1403** |
| Without a completed outcome | **328** |
| Without a JUnit record | **327** |

The one-record difference is the **interrupted** record, which is not a completed
outcome and is never counted as a pass. Nothing here establishes that the
remaining 328 would pass, fail or skip, and nothing here is a full-suite result.
The native storage-denial regression remains separately verified at 1 passed
(§2.14).

The 12 failures fall into four groups, each with a *source-level* explanation.
Only the two child-environment failures are confirmed by traceback; the rest are
**source findings still requiring traceback confirmation**, and are recorded as
such rather than as diagnosed defects.

| Group | Nodes | Traceback | Correction |
| --- | ---: | --- | --- |
| Child environment | 2 | confirmed | **implemented** (§2.20) |
| Mocked AppContainer harness | 6 | confirmed — all six report `scratch_root_outside_private_app_data` | **implemented** (§2.20) |
| Runner receipt store | 1 | confirmed — `runner_receipt_store_windows_acl_unverified` | **implemented** (§2.20) |
| Unavailable runner | 1 | confirmed — argument validation rejects a non-absolute path | **implemented** (§2.20) |
| Git inspection | 2 | confirmed — `repository_configuration_unsupported` | **implemented** (§2.19): narrow, value-validated allowlist |

**Why these passed on Linux and failed on Windows.** Every mechanism above is
behind an `os.name == "nt"` branch, so a POSIX run never executes it:

- The AppContainer scratch-root comparison only runs on Windows. On Linux
  `tmp_path / "scratch"` is accepted, so all six tests pass there. Two of the
  six construct the harness directly and four go through the shared `_candidate`
  helper, so **one** line explains all six rather than six independent defects.
- The receipt store raises **unconditionally** on Windows. The adjacent test
  `test_runner_receipt_store_is_append_only_and_durable` already skips for
  exactly this reason; the reconciliation test does not.
- `TestRunArguments.require_absolute_executable` accepts a path if it is
  absolute in POSIX *or* Windows form. On Windows the literal
  `/does/not/execute/python` is neither — root-relative without a drive — so
  construction raises before the `UNAVAILABLE` assertion is reached.

All twelve are now corrected. Eleven are test-side; the twelfth is the only
production behaviour change in this candidate — a narrow, value-validated
widening of the local-config allowlist for two filesystem-probed keys (§2.19).

### 2.16a The twelve Linux skips at `8d10487`, node by node

Recorded before the Windows run so the two hosts can be reconciled by node
rather than by count. Each is a capability gate, not a failure.

| # | Node | Gate |
| ---: | --- | --- |
| 1 | `coding.test_interop::test_actual_typescript_extension_payload_is_consumed_by_backend` | VS Code extension not compiled here |
| 2 | `coding.test_runner_contract::test_standalone_receipt_store_refuses_to_open_on_windows` | **Windows-only** — runs on Windows |
| 3 | `coding.test_windows_appcontainer_candidate::test_scratch_root_outside_private_app_data_is_refused` | **Windows-only** — runs on Windows |
| 4 | `test_model_integration::test_local_model_runtime_smoke` | requires `AETHER_RUN_MODEL_INTEGRATION=1` |
| 5 | `test_phase2_activation_b::test_project_junction_redirect_is_refused_without_elevation` | junction is a Windows reparse mechanism |
| 6 | `test_phase2_bounded_read::test_junction_escape_refused_without_elevation` | junction is a Windows reparse mechanism |
| 7 | `test_phase2_vault_key_protection::test_windows_key_acl_is_protected_and_owner_only` | native Windows ACL only |
| 8 | `test_phase2_vault_key_protection::test_windows_vault_directory_acl_is_owner_only` | native Windows ACL only |
| 9 | `test_phase2b_stage3_corrections::test_narrative_unreadable_by_windows_acl_fails_closed` | Windows access-denial semantics |
| 10 | `test_phase2b_stage4_migration::test_built_wheel_contains_the_verified_migration` | `hatchling` not installed on this host |
| 11 | `test_phase3_workspace_layout::test_workspace_junction_substitution_refused` | junction is a Windows reparse mechanism |
| 12 | `test_wp03_status_single_source::test_recorded_artifact_digests_match_the_actual_files` | packaged VSIX artifacts absent |

Ten reasons explain twelve skips because two reason strings are shared by two
nodes each (native Windows ACL, and the junction gate used by three).

**Rows 2 and 3 are expected to run — not skip — on Windows**, so they cannot be
carried across as skips. Rows 4, 10 and 12 are environmental and are expected to
skip on Windows too; row 1 depends on whether the extension is compiled there.
The junction and ACL rows should convert to real passes, which is precisely why
the previous total of 29 must be re-measured rather than adjusted.

### 2.16b The six focused Windows skips at `8d10487`

Candidate-scoped, from the 89-test focused run. **Not** a prediction of the full
Windows skip count, which must be measured on a complete run.

| # | Skip | Why it cannot run there |
| ---: | --- | --- |
| 1 | POSIX process-group cleanup assertion | POSIX process-group semantics |
| 2 | Symbolic-link creation | the host cannot create symlinks without elevation |
| 3 | Standalone receipt-store POSIX permission assertion | `0o700`-style modes are POSIX |
| 4 | Durable SQLite reconciliation | deliberately disabled on Windows (ACL unverified) |
| 5 | Standalone receipt-store append-only durability | same deliberate refusal |
| 6 | POSIX environment-shape test | POSIX environment layout |

Skips 4 and 5 are the deliberate security refusal working as designed, not gaps.
None of these was cleared by enabling Developer Mode, elevating privileges, or
relaxing a security mechanism, and none will be.

### 2.16c Secret-filter policy divergence — the sole focused failure at `8d10487`

The first focused Windows run at `8d10487` produced **89 collected, 82 passed, 1
failed, 6 skipped**. All twelve previously failing nodes passed. The one failure
exposed a real production defect:

```
tests/coding/test_git_inspection.py::test_secret_filtering_hides_differently_capitalized_protected_names
AssertionError: credentials.json leaked into status
```

**Root cause.** `is_protected_relative` in `workspace.py` keyed on a singular
token regex — `(env|key|secret|token|credential|password)` — which matches
`credential` but **not** `credentials`. The repository already had an
authoritative predicate, `is_protected_path` in
`core/resources/path_safety.py`, which names `credentials.json` and
`secrets.json` explicitly. The Git-specific predicate never consulted it. Two
policies, silently divergent.

This is **not** a capitalization defect. Both spellings were unprotected. The
failure only surfaced on the mixed-case fixture because that was the only one
asserting it.

**Why it matters beyond a filename.** Both `status()` and `diff()` filter through
this one predicate, and `diff()` requests patch content only for paths that
survive filtering. A gap in it therefore withholds a path in status *and*
discloses content in diff. The observed disclosure was a synthetic filename; no
real credential was involved, and none was used in testing.

**Correction.** The authoritative policy is now *composed* into the Git
predicate rather than duplicated, testing the whole relative path and each
trailing sub-path so a protected parent directory protects its children. This
matters: `credentials/token.txt` is protected only by its parent, and a
basename-only composition would miss it. `parts` is already split on both
separators, so Windows-style paths normalize identically.

Composition can only **widen** the predicate. It is not a superset swap — the
Git-specific rules catch `MiXeD.Env` and `API_Token.txt`, which the authoritative
policy does not — so both are retained, and a mutant that drops the token rule is
caught.

**The regression was also made deterministic.** The old fixture committed four
protected files but modified only one, so an *unchanged* `Credentials.json` never
appeared in raw Git output — the assertion passed vacuously even with the defect
present. Verified explicitly. The replacement modifies every protected file,
asserts each change exists in raw Git output *before* inspecting, uses distinct
per-file canaries, covers nested and protected-parent cases, and confirms a
legitimate file stays visible with its diff content intact.

| Mutant | Caught by |
| --- | --- |
| Remove the composed policy | both new tests (**on Linux**) |
| Compose basename only | whole-path predicate test |
| Drop the existing token rule | both new tests |

All mutation runs were performed on Linux, so the protection is proven to fail
here as well as on Windows.

### 2.16d Fixture portability and non-vacuity in the secret-filter regression

The published fixture had two defects that would have made it weaker on Windows
than on Linux, in the very test meant to catch a Windows disclosure.

**Case aliasing.** `Credentials.json` and `credentials.json` were created in one
directory, as were `Secrets.json` and `secrets.json`. On a case-insensitive
filesystem — the Windows default, which the test must not require anyone to
change — each pair is one physical file, so the second write overwrote the first
canary. Nine intended paths collapsed to seven. The variants now live in distinct
directories, and the test asserts that every intended path stays distinct after
casefolding, so a future edit that reintroduces a collision fails everywhere
rather than silently on one platform.

**Vacuous non-vacuity.** The raw-output checks used casefolded *substring*
membership, so a single Git entry could satisfy several intended-path assertions
at once — precisely how an aliased fixture still appears complete. Git output is
now parsed into exact relative path sets in no-rename mode, and the unfiltered
diff is checked for every original **and** rotated canary before the filtered
output is asserted to exclude them, so the exclusions cannot be satisfied by
content that was never there.

The Git-availability skip guard is restored on the integration regression; the
direct predicate regression carries none, so predicate coverage survives on a
host without Git.

**A note on discovered fragility.** While rewriting, the direct predicate test
was lost to an over-wide text slice and its imports were then auto-removed as
unused. That would have deleted the only predicate coverage independent of Git
availability — the guard this section is about. It was restored with fuller
coverage, and the suite count is unchanged at 1751, which is what exposed the
loss: a deletion would have shown as a drop.

### 2.16e Complete Windows backend run at `d86ebb3` — 1 failure, not acceptance

The full Windows backend suite ran to completion for the first time.

| Field | Value |
| --- | --- |
| Candidate | `d86ebb38a3aabcabc7d636a5f9765c1688398a93` |
| Collection | 1751 |
| Passed | **1715** |
| Failed | **1** |
| Skipped | **35** |
| Errors | 3 warnings, 0 errors |
| Duration | 209.70 s |
| Complete execution | **yes**, no interruption |
| Lockfiles / fixture tree | verified before and after |
| `FullBackendPassed` | **false** |
| `AcceptanceGranted` | **false** |

The focused suite was clean: **90 collected, 84 passed, 6 skipped, 0 failed**,
8.06 s, with every mandatory regression passing — including the secret-filtering
production correction and its deterministic fixture on Windows.

**This is not full Windows success.** 1715 + 1 + 35 = 1751, so the accounting is
complete, but one node failed and acceptance was not granted.

The 35 skips are higher than the 29 seen on the interrupted run at `9da906a`, for
the reasons already recorded: the earlier total came from an **incomplete** suite
and so was never a baseline. The delta is accounted for by tests that now run to
their platform gates rather than being cut short, plus the two Windows-only
refusal regressions added since. The 35 are to be reviewed individually; none was
cleared by changing Windows configuration, elevating privileges or relaxing a
mechanism.

### 2.16f The failing node: a real-clock assumption, not a retention defect

`tests/test_phase2_vault_key_protection.py::test_retention_does_not_expire_a_snapshot_a_receipt_references`
asserted at line 618, with `expired == ()`.

**The production semantics are correct and unchanged.** `put` records
`created_at_ms = int(clock() * 1000)`; `cleanup_expired` computes
`cutoff_ms = int((clock() - retention_seconds) * 1000)` and expires a record only
when `created_at_ms < cutoff_ms` **and** `receipt_id is None`. With
`retention_seconds=0` and the real clock, both writes and the sweep can land in
the same millisecond, and a strict `<` then correctly expires nothing.

The original test therefore depended on how long its own two `put` calls took. It
passed on a slower host and failed on a faster one. That is a test defect, not a
vault defect — and it is **not** a claim that the original cutoff was measured.

**Confirmed deterministically**, with the existing injectable clock and no
sleeps. A fixed clock at 1000.0 s gives both records `created_at_ms == 1000000`
and cutoff `1000000`, reproducing `()` exactly; advancing to 1001.0 s expires
only the unreferenced record, leaves the receipt-linked bytes readable and its
record present, and removes the unreferenced record from the index.

The test now asserts the same-millisecond boundary and the post-boundary
behaviour separately, so it states the strict inequality instead of hoping to
cross it. The expiration inequality, the receipt protection and all vault
production code are unchanged.

**Mutations, both caught:**
- removing `receipt_id is None` (the recovery-evidence protection) fails;
- relaxing `<` to `<=` fails.

**Audit of neighbouring retention tests.** Only two tests set
`retention_seconds`, and both used the real clock. The second —
`test_cleanup_cannot_discard_a_snapshot_created_concurrently` — passed, but its
"already-expired" premise was unproven: in the same millisecond the record never
expires, so its absence would have reflected age rather than a correct sweep. It
now advances the injected clock past the boundary too, and was verified to fail
when cleanup stops removing expired records. `test_maintenance_errors_stay_fail_closed`
reads `cleanup_expired` but asserts a corruption error, not expiry, and has no
timing dependency. `test_phase3_world_state` passes an explicit `now=`.

### 2.16g Windows backend verification PASSED at `28ea5bf`

The owner-host Windows run of the full backend suite passed.

| Field | Value |
| --- | --- |
| Candidate | `28ea5bfbe3bfefdf369a02e23c2bd9eaac779817` |
| Tree | `e8a59f6a174974f2acc9cd10cffe121b9f399b3a` |
| Carries to `72c27a5`? | **No** — candidate-scoped; no fresh backend run at `72c27a5` |
| Timestamp | 2026-12-06T04:39:13.126113+00:00 |
| Collection | **1751** |
| Passed | **1716** |
| Skipped | **35** |
| Failed | **0** |
| Errors | **0** |
| Warnings | 3 |
| Pytest duration | 274.11 s |
| Wrapper duration | 275.89 s |
| Interrupted | false |

`1716 + 35 = 1751`, so the accounting is complete. Against the previous run at
`d86ebb3` (1715 passed, **1 failed**, 35 skipped) exactly one outcome changed: the
vault retention failure moved into the passed column. The skip count is
unchanged at 35, which is consistent with the vault correction touching no gate.

Supporting checks, all on the same bytes: Ruff passed; mypy passed with 163
source files; **45** installed dependencies compatible and unchanged; all three
lockfiles and all eleven fixture-tree files verified before and after;
`FullBackendPassed: true`; `CandidateClean: true`; `OriginalCheckoutPreserved:
true`; `Failure: null`; `IntegrityError: null`.

Both corrected vault regressions passed **independently and inside the full
suite**, and all 84 previously successful focused regressions passed again.

**Every previously identified Windows backend failure is now closed.** That
statement is bounded by what was measured: it covers the backend suite at these
bytes. It is not a statement about the desktop host, the VS Code extension, or
any native capability.

#### What this does not establish

- **Not Phase 4 acceptance.** `AcceptanceGranted` was not claimed by the owner and
  is not claimed here. Backend verification is one of the gates.
- **Not native evidence.** The native runner remains UNAVAILABLE and the trusted
  runtime pin remains unset. Nothing here exercises AppContainer, a native
  application campaign, or real-model inference.
- **Not a resolved skip set.** The 35 skips were measured and individually
  reviewed, and two are artifact-dependent: they will be rerun after extension
  compilation and VSIX packaging. Until those reruns land, the skip list is
  closed for the backend suite *as executed*, not for every configuration.

#### Open items carried forward

- Desktop and VSIX verification have not run at these bytes. This record is
  documentation only and is deliberately **unpublished** pending those results,
  so one commit can describe the whole verification rather than half of it.

### 2.16h Desktop verification at `28ea5bf`: environment, not product

The Windows desktop run reached npm ci, lint, typecheck and the renderer build,
then reported **180 outcomes: 165 passed, 15 failed, 0 skipped**, with **three
modules failing during loading**. Extension build and VSIX preparation were not
reached.

Independent review attributed these to the **verification environment**, not to
the desktop product:

| Cause | Symptom |
| --- | --- |
| Desktop tests import extension `rpcClient` before extension dependencies are installed | 3 modules fail to load: `Cannot find module 'ws'` |
| `pipe.integration.test.ts` selects `AETHER_DEV_PYTHON` or a bare `python` | 4 failures: `spawnSync python ENOENT` |
| `coding-observation-interop.test.ts` creates synthetic roots via `os.tmpdir()` | roots land under `AppData`, which the protected-path predicate correctly refuses |

**The third item is the correct behaviour of a security control.** Windows places
`os.tmpdir()` under `AppData`; `is_protected_path` names `appdata` as protected, so
the predicate refuses those roots. A fixture that builds workspace roots in a
protected location is testing the restriction, not the feature. The remedy is a
fresh disposable `TEMP`/`TMP`/`TMPDIR` outside protected AppData — **not** relaxing
the predicate.

**Two live-workflow failures and five Stage 3 review-channel failures are
unattributed.** Their causes cannot be established until the environment is
corrected, and no cause is proposed for them here. Guessing at a fix would risk
changing production behaviour to satisfy a harness defect.

The rerun will use: extension locked installation before desktop tests, an
explicit candidate Python interpreter, and a disposable temp directory outside
AppData. Production restrictions remain unchanged.

### 2.16i Two dependency advisories, recorded not fixed

`npm ci` reported one **high** and one **low** dependency vulnerability in the
desktop lockfile: `cross-spawn` (GHSA-w3gc-668g-rf8f) and `minimatch`
(GHSA-3924-r96c-gp9w). Both are transitive and **dev-only**, reached only through
ESLint; the package declares exactly two production dependencies, `react` and
`react-dom`, and no shipped source imports either package.

Assessment, dependency chains and runtime applicability are recorded in
`docs/security/DESKTOP_DEPENDENCY_ADVISORY.md`. **No lockfile was modified, no
`npm audit fix` was run, and no dependency was upgraded.** Rebuilding the lockfile
would change the bytes under verification and invalidate the lockfile-identity
checks the Windows run relies on.

### 2.16j Desktop rerun at `28ea5bf`: 191/194, three failures left

The corrected environment worked. Extension `npm ci` reported **zero**
vulnerabilities and the extension suite passed **8/8**; desktop `npm ci`, lint,
typecheck and renderer build all passed; desktop tests reported **194 total, 191
passed, 3 failed, 0 skipped**. All six coding crash/restart tests passed, as did
the pinned CPython 3.12.10 prerequisite. VSIX packaging was not reached.

**Not all fifteen original failures were conclusively attributed to the
environment.** Three mechanisms were identified and each accounted for a measured
group (module-loading: 3 modules, interpreter selection: 4 tests, protected
temporary roots: a fixture class). The remainder — two live-workflow failures and
five Stage 3 review-channel failures — were corrected by the same environment
change and did not reproduce, but their individual causes were never separately
established. They stopped failing; they were not each diagnosed.

Three failures remain, of which **one is diagnosed** and two are not:

| Node | Test | Status |
| ---: | --- | --- |
| 49 | `launch-spec.metadata-only.test.ts:179` | **diagnosed**: hardcoded POSIX path vs Windows-native `join` |
| 51 | `launch-spec.metadata-only.test.ts:256` | unattributed: pairing `unavailable`; refusal reason discarded by the assertion |
| 33 | `coding-execution.integration.test.ts:250` | unattributed: `coding_transport_bind_failed` |

**Node 49 is a test defect.** Production derives the database path as
`join(userDataPath, 'aether', 'tasks.sqlite3')`; the test compared that against a
`/home/someone/...` literal, which cannot equal a Windows-native join. The
correction supplies an absolute platform-native `userDataPath` and derives the
expectation with the same `join` call the production resolver uses, so the
assertion tests the property it names — that an ordinary launch gains no
metadata-only marker — rather than the separator style. The marker-absence
assertion is unchanged, and no production launch-spec resolution was modified.

**Node 51's diagnostic was the actual problem.** The assertion read only
`.status`, so a pairing refusal and a transport that never bound both reported as
"expected ready, got unavailable". Those need different fixes. It now surfaces the
whole bounded payload, including `reason`, so the next run distinguishes them.

**Three nodes failed in the corrected run**, not four. Two of them — node 51 and
node 33 — are pairing-dependent and have since **passed individually and
sequentially** on Windows (§2.16k). Node 49 remains the confirmed portability
correction awaiting Windows execution.

#### Transport contention: strongly supported, bind exception still unmeasured

`CodingTransport` defaults to `127.0.0.1:47652`. Several desktop integration
modules launch independent backend processes and request pairing, so concurrent
file-level execution contending for one fixed port explains the pattern.

Two pieces of evidence support it. Both pairing-dependent nodes passed when run
individually and sequentially (5490.543 ms and 501.7502 ms, exit 0), all four
exclusive loopback bind probes passed, and no listening process was reported on
port 47652 before or after. **The original bind exception itself remains
unmeasured** — the diagnosis rests on the failures disappearing under
serialization, not on a captured error.

No fallback port, address reuse, weaker authentication or process termination is
proposed. Those would change production behaviour to fit a harness.

### 2.16k Serial pairing diagnostics passed; harness serialized

Two pairing-dependent nodes were re-run **individually and sequentially** on
Windows and both passed:

| Node | Result |
| --- | --- |
| `supplemental development-interpreter coding flow: authenticated proposal, approval, receipts and Undo` | passed, 5490.543 ms, exit 0 |
| `a metadata-only launch permits observation and refuses mutation` | passed, 501.7502 ms, exit 0 |

All four exclusive loopback bind probes passed, and no existing or final listening
process was reported on port 47652. Candidate and all three lockfiles were
verified before and after; diagnostic exit code 0.

**What this establishes.** The failures are order- and concurrency-dependent, not
product defects. **What it does not establish:** the underlying bind exception was
never captured. The conclusion rests on the failures disappearing under
serialization, which is strong evidence for contention but is not a measurement of
the contention itself.

**The correction is harness-only:** `--test-concurrency=1` on the desktop test
script. The complete test inventory is preserved; nothing is skipped, renamed or
removed. Concurrency *inside* individual integration tests is untouched, because
that concurrency is part of what those tests exercise. Production
`CodingTransport`, the fixed port, authentication, address reuse, backend
shutdown and pairing authority are all unmodified.

**The flag was verified to work, not merely accepted.** Timing alone was
inconclusive, because the available-parallelism default on the verification host
already yields serial file execution — so "no flag" and "flag" looked identical.
Driving the value explicitly settles it:

| `--test-concurrency` | Max test files running simultaneously |
| ---: | ---: |
| 1 | **1** |
| 4 | **4** |

Measured by timestamped spans written from inside the tests. This is also why the
defect was latent: on a host whose parallelism default is 1, the suite looks
serial whether or not the flag is set.

### 2.17 What will not be done to reduce the Windows skip count

The run recorded **29 skips**, against 9 on Linux. The difference is expected:
six junction/ACL tests run instead of skipping, and Windows adds skips the POSIX
host never sees. The 29 will be reviewed individually against the log.

None of the following is authorized to reduce that count, and each would change
the meaning of the result rather than improve it:

- enabling Developer Mode or elevating privileges;
- installing `hatchling` on the Windows host purely to un-skip one test;
- enabling `AETHER_RUN_MODEL_INTEGRATION` or any real-model inference;
- altering Windows security settings, ACLs or policy;
- relaxing the scratch-root restriction, the receipt-store refusal, or the
  executable-provenance checks.

A skip that records a genuinely unavailable capability is a correct result. The
`requirement` per the standing rules is honesty about what was not exercised,
not a smaller number.

### 2.20 The ten confirmed corrections

Each correction removes a **POSIX assumption from a test**, and none changes
production behaviour. The policies being tested stay exactly as strict as they
were; what changes is that the tests can now reach them on Windows.

| Correction | Principle applied |
| --- | --- |
| Child environment (2) | Paths derived from `tmp_path` must be absolute on the host, not spelled with a leading slash |
| Unavailable runner (1) | `executable_path` is derived from `tmp_path`; `UNAVAILABLE`, `executed=False` and `strong_isolation_unavailable` are unchanged, and nothing is launched |
| Receipt reconciliation (1) | The contract is exercised through the synthetic `Receipts` store that the module already defines |
| AppContainer (6) | A disposable synthetic `LOCALAPPDATA` with the canonical `AETHER/coding-runner-candidate` child |

**Three points where the fix could quietly have become a weakening, and did not:**

1. *The receipt store.* It would have been simplest to delete the Windows refusal
   in `runner.py:317`, and that is exactly what must not happen: the standalone
   store's ACL posture is unverified on Windows, so it refuses to exist. Instead
   the reconciliation contract is tested through the `ReceiptStore` protocol,
   the durable SQLite reconciliation is **retained** on platforms that permit it,
   and a new test asserts the Windows refusal — the boundary is now covered
   rather than merely encountered.

2. *The AppContainer scratch root.* Pointing the fixtures at the canonical layout
   makes six tests pass, but by itself would also stop the suite from noticing if
   the restriction vanished. Two safeguards were added: a negative test that
   asserts a non-canonical root is refused (Windows-only), and a structural test
   that runs on every host and fails if the comparison or its refusal code is
   removed or short-circuited. Both were verified against mutants — forcing
   `if False and ...` and deleting the block each fail the structural test.

3. *The unavailable runner.* The path stays a path that does not exist, so the
   assertion still proves that execution is refused rather than attempted.

**Counts.** Twenty tests are added across four modules — three in
`test_runner_contract.py`, two in `test_windows_appcontainer_candidate.py`, and
fifteen in `test_git_inspection.py` for the Windows configuration work. With the
two child-environment corrections (which changed no test count), the suite moves
from 1730 to **1750 collected**, and the secret-filter correction adds one more
for **1751**. On Linux that measures **1739 passed + 12 skipped**.

**No Windows skip count is predicted here.** The two new Windows-only regressions
are *intended to run* on Windows, not to skip, and the earlier figure of 29 came
from an **incomplete** suite, so it is not a baseline to add to. The next
completed Windows run must be measured and its skip reasons reviewed
individually.

The miscount is worth recording rather than quietly fixing: this section first
said "four tests ... 1736 collected" and the measured collection said 1735.
Arithmetic was asserted before it was measured. Every count above is now stated
as measured.

### 2.18 Phase 3 foreground node: what the source shows, and what it does not

The interrupted record was
`tests/test_phase3_project_context_handoff.py::test_real_foreground_event_path_via_fake_platform`.
**No conclusion is drawn about why that run stopped there.** A `KeyboardInterrupt`
records where the interrupt landed, not what the test was doing, and a thread
stack is required to say more. What can be said without speculation:

- The test is **not** platform-gated. It runs on Linux, where it takes **0.31 s**.
- It uses the fake seams, and `build_native_platform` honours `seams` when
  supplied, so Windows does not silently substitute real providers here.
- The fake message pump polls every 10 ms, so `stop()` is not expected to block.
- Its capture loop is bounded at 10 s, and `finally: assert comp.shutdown() is True`
  means a failure to confirm shutdown surfaces as an **assertion**, not a hang.

One structural observation, offered as a hypothesis rather than a finding:
`shutdown()` reports `confirmed = False` when `observer_service.running` is still
true, and the assertion lives in `finally`. A shutdown whose confirmation failed
would therefore be reported at teardown as an assertion failure — a shape that
can look like a stall if the surrounding output is buffered. Whether that is what
happened here is unknown, and stays unknown until the watchdog diagnostic runs.

**No change is proposed for this node.** The test is not disabled, no timeout is
extended, and no observer or shutdown guarantee is weakened.

### 2.19 Git inspection: a real compatibility limitation, now fixed narrowly

Both failures raise `repository_configuration_unsupported` from the local-config
preflight, and the second never reaches its `.gitattributes` assertion. The owner
recovered the keys from both preserved synthetic repositories:

```
core.repositoryformatversion
core.filemode    = false
core.bare
core.logallrefupdates
core.symlinks    = false
core.ignorecase  = true
```

`core.symlinks` and `core.ignorecase` were absent from the allowlist. These are
**filesystem-probed settings**: Git detects them during `git init` and records
them, and its documentation describes them as automatic detection results rather
than user intent. So this was not a malformed fixture — AETHER genuinely refused
to inspect **ordinary repositories initialised on Windows**. Recording that as a
fixture bug would have made the suite green while the capability stayed broken.

**The correction** accepts exactly these two keys, each only with the value Git
writes for a filesystem that has those semantics:

| key | accepted value | refused |
| --- | --- | --- |
| `core.symlinks` | `false` | `true`, `1`, `yes`, `maybe`, ... |
| `core.ignorecase` | `true` | `false`, `0`, `no`, `TRUE-ish`, ... |

Adding the names to the allowlist with any value would have been an unrestricted
allowlist; these keys describe filesystem semantics, so a mismatched value means
Git acting on semantics that do not hold. Everything else — other keys, other
sections, includes, executable helpers, attributes, alternates, submodules,
symlinks, reparse points — stays fail-closed.

**Case-insensitive comparison.** Three Git metadata names were compared
case-sensitively (`.git`, `.gitmodules`, `.gitattributes`). On the
case-insensitive filesystem that `core.ignorecase = true` describes, those are
the same files as their lowercase spellings, so a refusal could be evaded by
capitalization. The comparison is now folded; every branch still refuses, so this
widens *detection*, never acceptance. Protected-file secret filtering already
folded and is unchanged.

**Scope of the claim.** This makes supported *plain* repositories inspectable
regardless of which filesystem initialised them. It is not a claim of arbitrary
Git repository support.

### 2.22 Foreground node: passes on Windows

The node the interrupt landed on was re-run on Windows with a diagnostic:

| Field | Value |
| --- | --- |
| Node | `tests/test_phase3_project_context_handoff.py::test_real_foreground_event_path_via_fake_platform` |
| Result | **1 collected, 1 passed**, 0.98 s, exit code 0 |
| Candidate HEAD | preserved; worktree clean |
| Standalone blocking condition | none reproduced |

This is **fake-platform test evidence**, not native Phase 3 acceptance. No
production observer, synchronization, privacy-gate or shutdown logic was changed
on the strength of the earlier interruption. A suite-order interaction is not
excluded, so the next full Windows run streams live output and retains thread
stacks.

### 2.23 Desktop TypeScript suite: 194/194 on Windows

The serialized desktop suite passed complete on Windows at candidate `72c27a5`.

| Field | Value |
| --- | --- |
| Candidate | `72c27a5ec38df5a287b80670f5c9531813466e43` |
| Tree | `748629ef91e8db9c3af801cdefd69ca31569d90c` |
| Evidence directory | `desktop-vsix-serial-final-a9b7cb9048364a3288742ffa12de0427` |
| Timestamp (UTC) | `2026-12-06T07:41:22.001938+00:00` |
| TypeScript suite | **194 passed, 0 failed, 0 skipped, 0 cancelled, 0 todo** |
| Suite duration | 39.0064953 s (wrapper stage 41.41 s) |
| Extension | **8 passed**, 0 failed, 0 skipped |
| Desktop lint / typecheck / renderer build | passed |
| `CandidateClean` / `OriginalCheckoutPreserved` | `true` / `true` |
| `IntegrityError` / `Interrupted` / `DependenciesReinstalled` | `null` / `false` / `false` |

All three failures from the corrected run at `28ea5bf` are resolved: the two
pairing-dependent nodes by serializing test files, and node 49 by the
platform-native path assertion. Exclusive port probes passed, so no stray
listener on 47652 is implicated in this run.

**This is TypeScript test evidence, not native Phase 3 acceptance**, and
`DesktopPassed` remained false in the wrapper because the separate desktop Python
unittest stage failed (recorded in §2.24). The final desktop build, VSIX packaging
and the artifact-dependent backend regressions were not reached.

### 2.24 Desktop Python channel suite: 6/8, and why

The desktop Python unittest stage ran 8, passed 6, failed 2:

| Node | Line | Failure |
| --- | --- | --- |
| `test_phase3_channel.py::test_phase3_state_disabled_in_ordinary_mode` | 64 | `child did not emit a complete frame` |
| `test_phase3_simulated_channel.py::test_full_simulated_fixture_workflow` | 83 | `child did not emit a complete frame` |

**Diagnosis (source-level, independently reviewed).** Both tests constructed a
replacement child environment containing `PATH` (taken from the ambient
environment) and their explicit `AETHER_*` variables, and neither included
`SYSTEMROOT` or `WINDIR`. Both launch `aether.channel.service`, which imports
`asyncio`; on Windows that loads `_overlapped`, whose import fails with
`OSError: [WinError 10106]` when the system root is absent from a replacement
environment (python/cpython#118234). The child then dies at import, before any
protocol byte is written, and the test reports a missing frame. Both also sent
stderr to `DEVNULL`, so the exception was discarded.

**The precise exception in these two executions was not captured.** The
diagnosis is source-level and consistent with the mechanism previously measured in
the backend harness; it is not a reading of these runs' stderr.

**What the harness now reports, and what it deliberately does not.** Raw child
stderr is not retained or printed. A channel child's stderr is not a controlled
channel — fragments of a bootstrap payload can appear on it, and that payload
carries the session key, the authentication key and the synthetic gesture key.
Redacting one encoding of a key (hex) sanitises that encoding, not arbitrary
payload bytes, so the corrected harness extracts an allowlist instead: exit
status, exception class names, and `WinError`/`errno` codes. On the Windows
failure that shape would have read `exit code 1; exceptions: OSError; WinError:
10106` — which names the cause without reproducing the stream. Unrecognised
output is reported as unrecognised rather than guessed at.

**Guard scope.** The static guard that requires replacement environments to be
built in one place previously scanned only `backend/tests`; it now scans
`apps/desktop/tests` as well, because the defect lived in the directory the
original check exempted. Its first widening used a module-wide "does this file
mention SYSTEMROOT" exemption, which defeats the guard's per-site purpose: a
module with one valid and one invalid construction would pass. That is replaced
by two mechanisms. A site is compliant if a root supply appears within a bounded
window at that site, and the one pre-existing hand-built construction in
`test_phase3_controlled_channel.py` carries an explicit, justified entry keyed to
its exact source line. The exemption is re-validated on every run: delete the
`SYSTEMROOT` supply from that module and the entry lapses and the site is
reported. A mutation test drives a synthetic module containing one valid and one
invalid construction and asserts the invalid one is named.

**Teardown ordering.** Both tests previously closed stdin, closed the diagnostics
reader, and only then waited for the child. `ChildDiagnostics.close` joins the
reader thread and closes the pipe, which is safe only once the child has exited;
closing a buffered stream while another thread is blocked reading it can block on
the buffer lock. Neither caller established that precondition. Reproduced against a
child that stays alive with stderr open, the old ordering did not complete within
twelve seconds, left the reader thread alive after `close()`, and never reaped the
child. The corrected ordering — close stdin, wait, terminate only the exact
test-owned process if it does not exit, confirm exit, then drain and close — tears
the same child down in 0.50 s with no surviving thread. A cleanup problem is
attached to the test's own exception rather than replacing it.

The six `test_channel_child.py` nodes passed because `channel_child.py` imports
no `asyncio` and needs no system root: the defect was specific to the two nodes
that launch the async service module. That is consistent with the diagnosis
rather than an exception to it.

### 2.25 Cross-platform VSIX identity: four differences, one of them content

A Windows build at `72c27a5` and a Linux build at `47f789c` of the same extension
content produced different canonical and inventory digests. Comparing all 30
entries entry by entry isolated the difference completely.

| Difference | Kind | Detail |
| --- | --- | --- |
| Line endings in 3 entries | content | `.gitignore` 8 CRLF, `package.json` 60, `readme.md` 62 — 130 bytes |
| Entry order | structural | Windows emits `package.json` before `readme.md`; Linux the reverse |
| External attributes | structural | Windows `0100666`, Linux `0100644` on 26 of 30 entries |
| Packaging clock | expected | removed by canonicalization from the start |

The compiled JavaScript and the `ws` dependency were byte-identical on both
platforms: all six `dist/src/*.js` entries and all 19 `ws` entries matched
exactly. The content discrepancy was three checked-out text files, not the
build.

Normalizing the three entries to LF reproduces the Linux inventory digest
`6c291e1a…` from the Windows build exactly, which confirms the content
diagnosis. It does **not** reproduce the historical pinned digest, and LF
normalization is therefore not an explanation for it.

**Why the old canonicalizer missed this.** It normalized timestamps and
preserved everything else. Order, compression and external attributes all
differed across platforms, and each one alone changes the archive digest while
the content is identical. A canonical form that leaves three of four platform
differences in place produces exactly the confusion it was written to prevent:
a content-equal rebuild that fails verification, with no indication that the
content was equal.

**Correction.** Line endings are pinned at the source rather than normalized in
the canonicalizer — `.gitattributes` `text eol=lf` per packaging input, and
`tsconfig.json` `newLine: "lf"` — so the packaged bytes agree and the
canonicalizer reports a difference only when one is real. The canonical form is
now content-addressed: path-sorted entries, fixed 1980 timestamps, stored
entries, fixed `0100644` attributes and a fixed version tuple. Ambiguous
structures are refused rather than flattened.

Measured on Linux: two independent builds produce byte-identical canonical
archives and inventories while their raw archives differ by the clock. A
synthetic archive carrying the exact Windows ordering, attributes, compression
and timestamps produces the same canonical digest as its Linux counterpart,
while the two raw archives differ. A CRLF payload is still rejected as different
content, so the canonicalizer conceals nothing it did not fix.

**Cross-platform reproduction, and acceptance.** Those Linux measurements were
first taken at the unpublished predecessor `47f789c`. The correction was then
published as `44dac93`, rebuilt twice on Linux with byte-identical results, and
independently rebuilt twice on Windows:

| Measurement | Result |
| --- | --- |
| Windows extension tests | 15 passed, 0 failed |
| LF-pinned inputs verified | 17 |
| Independent Windows builds | 2 |
| Canonical archives | byte-identical |
| Inventories | byte-identical |
| Reproduction of the Linux reference | exact, both digests |
| Artifact-dependent backend regressions | 2 passed, 0.50 s |
| `CandidateClean` / `OriginalCheckoutPreserved` | `true` / `true` |

The accepted identity is canonical
`0edd3d7dc9f6ef0d2bf33b2f23e20225bcf0a6e1ef07b95ecd4f6a2223d0ff1d`
with `inventorySha256`
`6c291e1ab084c119a4bab30aab2efca20f51694354346009beefde8c673863d6`, recorded in
`docs/engineering/WP03_VSIX_ARTIFACT_IDENTITY.json` with its 30-entry inventory
in `docs/engineering/WP03_VSIX_REFERENCE_INVENTORY.json`.

**Note on what changed and what did not.** The corrected inventory digest is
unchanged from the pre-correction *Linux* content inventory — the content never
differed on Linux. It is **not** unchanged from the historical pin, which was
`509e5292a8ceb594accfb824fb8ac2869337365edef4396b8d00dc46d867cebc`; those are
different claims and only the first is true. The
historical digest is retained as superseded evidence and pins nothing.

**Enforcement.** `Prepare-VSCodeCampaign.ps1` stops when the VSIX or its
inventory is not the accepted identity, rather than recording the mismatch and
continuing as it previously did. `Start-IsolatedSession.ps1` re-checks both at the
launch boundary, because a prepared record proves the artifacts have not changed
since preparation, not that they were ever approved. A mismatched artifact
therefore cannot become eligible for native acceptance.

---

## 3. Which candidates are covered

Each result belongs to the bytes that were parsed, and to nothing else.

| Candidate | PowerShell | Scripts | Failed | Campaign | Status |
| --- | --- | --- | ---: | --- | --- |
| `4e9cc78` (CP14) | 5.1.26100.9818 | 9 | 0 | false | **parsed** |
| `b3dd790` (CP15) | 5.1.26100.9818 | 9 | 0 | false | **parsed** |
| `a0916da` (CP16) | 5.1.26100.9818 | 9 | 0 | false | **parsed** |
| `b992c83` (CP17) | 5.1.26100.9818 | **10** | 0 | false | **parsed** |
| `2127842` (correction) | - | 10 | - | - | **NOT PARSED ON WINDOWS** |
| `14c97bd` | 5.1 (pytest only) | - | 0 | false | **focused coding regression passed** (§2.10) |
| `2a4246f` | - | - | 1 | false | **focused: 20/21**, one harness failure diagnosed (§2.11) |
| `9da906a` | - | - | 0 | false | **native storage-denial regression passed** (§2.14) |
| `9da906a` | - | - | 0 | false | **foreground node passed, fake platform** (§2.22) |

**Backend pytest results, kept separate from syntax parsing.** These are
different things and are not interchangeable:

| Candidate | Modules | Result | Suite |
| --- | --- | --- | --- |
| `b992c83` | focused | 60 passed | not full |
| `14c97bd` | `coding/test_bridge`, `coding/test_fixtures` | **18 passed, 0 failed, 0 skipped** | not full |
| `2a4246f` | focused | **20 passed, 1 failed** | not full |
| `9da906a` | `test_phase2_metadata_only_launch` denial node | **1 passed** | not full |

Each belongs to exactly one candidate. The 60-test pass belongs to `b992c83`,
the 18-test pass to `14c97bd`, the 20-of-21 to `2a4246f`, and the single denial
node to `9da906a`. **None is a full-backend-suite result and none carries to a
successor commit.** The failure at `2a4246f` is **not** retroactively marked as
passed; it is superseded by a later candidate's separate result, which is a
different statement.

**No full Windows suite has completed.** One was started on `9da906a` and
interrupted; see §2.15.

The unpublished correction `2127842` adds `Test-CandidateVerification.ps1`
changes and one new refusal path. Its scripts have **not** been parsed on
Windows. It must not inherit the CP17 parse result: a parse covers the bytes it
was given, and the correction changed bytes.

**Current status:** the published candidate `b992c83` is parsed on Windows; the
unpublished correction `2127842` is not. Do not infer one from the other.

**A syntax pass is not a campaign authorization.** No application campaign has
been authorized, and these results must not be read as authorizing one. They
establish that files parse.

An earlier revision of this document said CP15 had not been parsed, and a later
one still said the CP15 gap was open. Both are obsolete: the CP15 result arrived
and is recorded in §2.2. Do not cite either sentence.

---

## 4. Re-running the syntax stage

```powershell
cd D:\AETHER-WP03-<candidate-prefix>\tools\windows
powershell -NoProfile -File .\Test-ScriptSyntax.ps1
```

Do not change the machine's execution policy and do not use
`-ExecutionPolicy Bypass`. If the current policy blocks the script, that is a
host configuration fact to record and report - not something this procedure
should work around. The script needs no elevation and no policy change.

Must be **Windows PowerShell 5.1**, not PowerShell 7: the scripts target 5.1,
and a 7-only parse proves 7 syntax. The stage parses every `*.ps1` beside
itself, executes none of them, and exits:

| Exit | Meaning |
| --- | --- |
| 0 | every file parsed |
| 10 | at least one parse error (reported with line and column) |
| 11 | the parser is unavailable (wrong host) |

A successful re-run proves the new files parse. It does not authorize a
campaign and does not prove any stage works.

---

## 5. Rules for recording a Windows result

1. Record the **exact candidate SHA**. A result belongs to the bytes tested.
2. Record the **PowerShell version**. 5.1 and 7 are different languages in the
   corners that matter here.
3. State whether a campaign executed. Syntax validation that ran nothing must
   not appear in a summary beside a campaign result.
4. Keep the archive digest and the evidence file path, so the result can be
   re-checked rather than trusted.
5. If any parsed script changes, the result is stale for that script. Re-run.
