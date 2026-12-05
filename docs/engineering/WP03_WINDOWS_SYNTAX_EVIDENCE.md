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

---

## 3. Which candidates are covered

Five results exist, and each belongs to the bytes that were parsed:

| Candidate | PowerShell | Scripts | Failed | Campaign | Status |
| --- | --- | --- | ---: | --- | --- |
| `4e9cc78` (CP14) | 5.1.26100.9818 | 9 | 0 | false | **parsed** |
| `b3dd790` (CP15) | 5.1.26100.9818 | 9 | 0 | false | **parsed** |
| `a0916da` (CP16) | 5.1.26100.9818 | 9 | 0 | false | **parsed** |
| `b992c83` (CP17) | 5.1.26100.9818 | **10** | 0 | false | **parsed** |
| `2127842` (correction) | - | 10 | - | - | **NOT PARSED ON WINDOWS** |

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
