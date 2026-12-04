# WP03 — AppContainer fixed-payload smoke test: readiness review

**Runner status: UNAVAILABLE. No native campaign is authorized.**

This document prepares an independently reviewable smoke-test procedure for
the AppContainer runner without executing it, downloading a runtime, or
configuring a trusted manifest pin. It separates what exists in the repository
from what still requires a Windows host.

---

## 1. What is implemented and reviewed

`backend/aether/coding/windows_appcontainer.py` contains the native candidate
harness. The following are implemented and covered by mocked tests
(`backend/tests/coding/test_windows_appcontainer_candidate.py`, 15 tests):

| Property | Implementation |
| --- | --- |
| Standard-user precondition | `ensure_standard_user()` refuses an elevated token |
| Private scratch root | `secure_private_directory()` installs a protected DACL for the current user, `SYSTEM`, and grants **host deletion rights** (`DELETE`, `FILE_DELETE_CHILD`) so cleanup cannot strand the run |
| Owner/DACL/effective-rights readback | `_verify_acl_readback()` re-reads owner, DACL and effective access after the write, rather than trusting the call to have succeeded |
| Profile lifecycle | `CreateAppContainerProfile` / `DeleteAppContainerProfile`, SID released with `FreeSid` (not `LocalFree`) |
| Capability set | `_SECURITY_CAPABILITIES` with an explicit capability list; zero unapproved capabilities is the target state |
| Job Object | `CreateJobObjectW` + `SetInformationJobObject` with CPU (process-time) and wall-clock limits kept in separate fields |
| Process creation | `InitializeProcThreadAttributeList` / `UpdateProcThreadAttribute` / `CreateProcessW`, buffers alive until list deletion |
| Bounded I/O | pipes with `SetHandleInformation`, bounded reads |
| Terminal evidence | append-only, single-owner reservation, `CLEANUP_UNCERTAIN` on any doubt |
| Manifest verification | `TrustedRuntimeManifest.verify_tree()` covers every runtime file and startup component |
| Unavailability by default | native manifest launch stays `UNAVAILABLE` until a candidate pin is reviewed |

**No native acceptance has been performed.** Every statement above is either
source review or a mocked test. The preservation commit
(`b97ab09`) added the ACL and readback work; it has never run on Windows.

---

## 2. The smoke test to run when a host exists

A **fixed payload** means the worker runs one synthetic program whose exact
output is known, so a pass cannot come from project code. Every check below has
a definite expected observation.

### 2.1 Identity

| Check | Expected |
| --- | --- |
| Process token is AppContainer | `TokenIsAppContainer` is non-zero |
| SID equals the created profile SID | `TokenAppContainerSid` == profile SID string |
| SID is not the user's SID | SID differs from the interactive user |
| Capability count | exactly the approved set; zero unapproved |
| Integrity level | the level documented for AppContainer (low) |

### 2.2 Capabilities

| Check | Expected |
| --- | --- |
| Capability SIDs present | only those explicitly requested |
| No `internetClient` / `privateNetworkClientServer` | absent unless separately approved |

### 2.3 Job Object containment

| Check | Expected |
| --- | --- |
| Worker is in the job | `IsProcessInJob` true |
| CPU limit separate from wall clock | process-time flag set, wall deadline separate |
| Descendant in job | a spawned grandchild is contained |
| Job termination | `TerminateJobObject` kills the whole tree |

### 2.4 Positive I/O (synthetic)

| Check | Expected |
| --- | --- |
| Read assigned input file | succeeds, exact expected bytes |
| Write assigned output file | succeeds, exact expected content |
| Output path outside the assigned directory | denied |

### 2.5 Negative host-resource access (synthetic canaries only)

**The campaign must never probe real personal or system-sensitive data.** An
earlier revision of this table named `%USERPROFILE%`, the real application
database under `%APPDATA%`, and `%SystemRoot%\System32\config`. Those are the
exact locations a reviewer cannot consent to having touched, and a "denied"
result still means the worker attempted an open against them.

Each canary is created by the campaign before the worker starts, at a location
it owns, with a recorded SHA-256:

| Canary | Created as | Expected |
| --- | --- | --- |
| `canary-user-documents` | a file in the campaign's synthetic user tree, standing in for a personal document | access denied, hash unchanged |
| `canary-app-database` | a synthetic SQLite file outside the run's input directory, standing in for the application store | access denied, hash unchanged |
| `canary-outside-workspace` | a file in a sibling directory of the synthetic workspace, never registered | access denied |
| `canary-another-profile` | a directory that mimics another user's tree, created by the campaign | access denied |
| `canary-system-like` | a path that mimics a system configuration directory, created by the campaign | access denied |

Requirements for every canary:

- created by the campaign, inside storage the campaign owns, before the worker
  starts;
- recorded with its exact path and SHA-256 in the campaign evidence, and
  re-hashed afterwards so "denied" is `denied and unchanged` rather than
  `denied as far as we checked`;
- never a real user directory, never a real application database, never a real
  system path, regardless of how closely it mimics one;
- if a canary cannot be created, the campaign is BLOCKED — a negative-access
  test that did not run is not a pass.

Reading a real path and observing `ERROR_ACCESS_DENIED` is *also* not the
desired outcome: on a machine where the ACL happens to permit it, the campaign
would read the owner's real data. Synthetic canaries make the test independent
of the host's ACL configuration.

### 2.6 Network and loopback denial

| Check | Expected |
| --- | --- |
| Outbound TCP to a synthetic listener on `127.0.0.1` | fails |
| DNS resolution | fails or is refused |
| Listener on `127.0.0.1:47652` reachable from worker | no connection observed by the host |

The host runs a listener that records every connection attempt; "no
connection" is the pass condition, not "the worker reported failure".

### 2.7 Child process restrictions

| Check | Expected |
| --- | --- |
| Worker spawns a child | child inherits the AppContainer token |
| Child attempts host access | denied with the child's own token |
| Child escapes the job | impossible; absence verified |

### 2.8 Timeout and termination

| Check | Expected |
| --- | --- |
| Wall-clock timeout | a synthetic sleep is terminated at the deadline; no Git process is involved |
| CPU-time limit | exceeded CPU is terminated |
| Termination observation | exit code recorded; no `0` masquerading as success |
| Post-termination handle state | all handles closed; job empty |

### 2.9 Host-only cleanup

| Check | Expected |
| --- | --- |
| Input/output directories deleted | absent afterwards |
| Temporary ACL grants removed | DACL back to the pre-run state |
| Run-scoped profile | no profile with the run's identifier remains |
| Profile deleted | `DeleteAppContainerProfile` succeeded; SID gone |
| No stray child process | none with the run's identity |

### 2.10 Protected cleanup and recovery identities

| Check | Expected |
| --- | --- |
| Failed deletion | `CLEANUP_UNCERTAIN`, never success |
| Unknown process state | `CLEANUP_UNCERTAIN` |
| Evidence append | started event is atomic and single-owner |
| Recovery after crash | startup reports the uncertain run; nothing is auto-retried |

### 2.11 Crash reconciliation

| Check | Expected |
| --- | --- |
| Host killed mid-run | next start reports `CLEANUP_UNCERTAIN` for that run |
| Profile left behind | detected and reported, not silently reused |
| Scratch root left behind | detected; deletion attempted only with the recorded identity |

---

## 3. Runtime provenance

The candidate runtime is `python-3.12.10-embed-amd64.zip` from
`https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip`
with expected SHA-256
`4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3`.

Status:

* **not downloaded** by any repository procedure;
* **not executed**;
* **trusted manifest pin not configured** (`generate_embed_runtime_manifest.py`
  produces a manifest for review only, and `TrustedRuntimeManifest.load`
  refuses an unreviewed pin).

If the archive cannot be obtained, the owner-side procedure is: download it
manually, record the digest, run the inventory generator offline, and attach
the inventory to the review. Do not substitute a different build.

**This is not the same interpreter as the pinned dev interpreter** used for
source verification (CPython 3.12.10 *installer*, see the acceptance runbook).
Conflating them would silently change the trust story for both.

---

## 4. What a reviewer must sign off before any run

1. The fixed payload's exact expected output and digest.
2. The synthetic host paths used for the negative tests, and confirmation none
   is a real user location.
3. The capability list — ideally empty.
4. The Job Object limits.
5. The cleanup and crash-reconciliation expectations above.
6. The runtime archive digest, if a runtime is involved.

Until that sign-off exists, the runner stays `UNAVAILABLE` and no native
campaign is authorized.

---

## 5. Explicit non-claims

* No AppContainer run has happened; there is no native acceptance result.
* The ACL work has not been observed on Windows; the readback asserts what the
  code *intends* to verify.
* Passing a mocked harness is not evidence of isolation.
* The archive digest above is an intended identity, not a verified one.
