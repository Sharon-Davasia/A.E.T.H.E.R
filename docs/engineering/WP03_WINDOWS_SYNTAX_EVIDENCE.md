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

**Backend pytest results, kept separate from syntax parsing.** These are
different things and are not interchangeable:

| Candidate | Modules | Result | Suite |
| --- | --- | --- | --- |
| `b992c83` | focused | 60 passed | not full |
| `14c97bd` | `coding/test_bridge`, `coding/test_fixtures` | **18 passed, 0 failed, 0 skipped** | not full |

The 60-test pass belongs to `b992c83` only. The 18-test pass belongs to
`14c97bd` only. Neither is a full-backend-suite result, and neither carries to
any successor commit.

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
