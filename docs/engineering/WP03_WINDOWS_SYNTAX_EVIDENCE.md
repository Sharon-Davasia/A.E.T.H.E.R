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
| Can run a campaign | No | Authorized, not yet run |
| What its `.ps1` results prove | Text and form only | Parsing, and (if run) execution |

The sandbox runs **CPython 3.11.2 on Linux**. The campaign requires **CPython
3.12.10**. Sandbox results are supplemental and are never Windows acceptance
evidence.

---

## 2. Owner-observed result — candidate `4e9cc78`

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

---

## 3. This result does not cover the current candidate

Checkpoint 15 changed three of the nine scripts:

| Script | Changed by CP15 | Re-parsed |
| --- | --- | --- |
| `Start-IsolatedSession.ps1` | yes | **not yet** |
| `Stop-IsolatedSession.ps1` | yes | **not yet** |
| `Wp03AcceptanceCommon.ps1` | yes | **not yet** |

Checkpoint 16 changed them again, and adds `Test-Sustained` and
`Test-ChannelEndpoint` to the common file.

A parse result is evidence about the bytes that were parsed. The result for
`4e9cc78` says nothing about `b3dd790` or later: three of the nine files have
been edited since, and two new functions have been added to one of them. The
owner must re-run `Test-ScriptSyntax.ps1` against the new candidate before any
statement about the current scripts' syntax is made.

**Current status of the nine scripts at the current candidate: NOT PARSED ON
WINDOWS.**

---

## 4. Re-running the syntax stage

```powershell
cd D:\AETHER-WP03-<candidate-prefix>\tools\windows
powershell -NoProfile -ExecutionPolicy Bypass -File .\Test-ScriptSyntax.ps1
```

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
