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

---

## 3. Which candidates are covered

Two results exist, and each belongs to the bytes that were parsed:

| Candidate | PowerShell | Scripts | Failed | Campaign | Status |
| --- | --- | --- | ---: | --- | --- |
| `4e9cc78` (CP14) | 5.1.26100.9818 | 9 | 0 | false | **parsed** |
| `b3dd790` (CP15) | 5.1.26100.9818 | 9 | 0 | false | **parsed** |
| current (CP16+) | - | - | - | - | **NOT PARSED ON WINDOWS** |

Checkpoint 16 changed three of the nine scripts again and added
`Test-Sustained` and `Test-ChannelEndpoint`. Checkpoint 17 changes them again.
Each of those edits invalidates the CP15 result for the files it touches, so:

**Current status of the nine scripts at the current candidate: NOT PARSED ON
WINDOWS.**

This is the single largest open risk in the Windows preparation work. Both
recorded passes are real owner results; neither one covers the current bytes.
The owner must run `Test-ScriptSyntax.ps1` against the checkpoint 16/17
candidate and return the report before any syntax statement about it is made.

The earlier revision of this document said CP15 had not been parsed. That was
true when written and is now obsolete: the CP15 result arrived afterwards and
is recorded in §2.2. Do not cite the old sentence.

A parse result is evidence about the bytes that were parsed. The pass for
`4e9cc78` says nothing about `b3dd790`, and neither says anything about the
current bytes, because three of the nine files have been edited since each run.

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
