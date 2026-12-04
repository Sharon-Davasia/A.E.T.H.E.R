# WP03 — Windows recovery identity: design review and open questions

**Status: REVIEWED ON POSIX, NOT VALIDATED ON WINDOWS.**

This document reviews the identity and containment logic that protects
deferred recovery and bounded reads, and separates three things that are easy
to conflate:

| Claim | Evidence today |
| --- | --- |
| The *policy* (what must be checked) is implemented | Source review, below |
| The policy holds on POSIX | Regression tests in this repository |
| The policy holds on Windows | **No evidence.** No Windows run has been performed. |

Nothing in this document asserts that Windows-native race resistance exists.
The acceptance campaign in `WP03_WINDOWS_ACCEPTANCE_RUNBOOK.md` explicitly
does not exercise it.

---

## 1. What is implemented

### 1.1 Bounded recovery reads

`backend/aether/core/edits/reconcile.py::read_bounded_recovery_target`
performs one authorized read with these properties:

1. reparse components are rejected **before** the open;
2. `lstat`, then `os.open` with `O_NOFOLLOW` (where the platform defines it);
3. `fstat` on the descriptor must equal the pre-open `lstat` identity tuple
   `(st_dev, st_ino, st_size, st_mtime_ns)`;
4. the read is capped at `max_bytes + 1` so an oversized file is detected, not
   partially trusted;
5. the post-read `fstat` **and** a fresh `lstat` must still equal the original
   identity;
6. reparse components are rejected again after the read.

The size cap is 4 MiB by default.

### 1.2 Historical root identity

`backend/aether/core/composition.py::_RegistryResourceResolver.resolve_intent`
refuses unless all of the following hold:

* the intent carries `root_id`, `root_volume_id`, `root_device_id`,
  `root_file_id` and an absolute `target_path`;
* the historical root is **currently registered**;
* the registered root still authorizes `fs.read_file`;
* `volume_id`, `device_id` and `file_id` still match the protected historical
  values — a *different root at the same path* is refused;
* the asserted absolute path is inside the canonical root;
* resolution yields the same `resource_id`, `canonical_path` and `device_id`.

`device_id`/`file_id` come from `st_dev`/`st_ino` of the root at registration
time (`registry.py`). That is a genuine identity pair on POSIX.

### 1.3 Ancestor substitution

`reject_reparse_components` walks every component of the absolute path and
refuses symlinks, anything with `FILE_ATTRIBUTE_REPARSE_POINT`, and NTFS
junctions (`os.path.isjunction`, 3.12+). This is the defence against an
ancestor being swapped for a redirect to a sibling the attacker controls.

---

## 2. Why POSIX results do not transfer

The regression suite exercises the above on Linux. Four properties do **not**
survive the move to Windows unchanged, and each is load-bearing:

### 2.1 Path-based checks are racy by construction

Steps 1–2 and 6 of the bounded read, and the whole of
`reject_reparse_components`, are **path-based**. Between the check and the
open, a component can be replaced. POSIX narrows this with `O_NOFOLLOW`, but
`O_NOFOLLOW` only refuses a symlink as the **final** component — an ancestor
swapped mid-call is not caught by it, only by the identity comparison in
step 3.

On Windows, `os.O_NOFOLLOW` is not defined. The mitigation reduces to the
`lstat`/`fstat` identity comparison. Whether that is adequate depends on
NTFS semantics this project has not measured.

### 2.2 `st_ino` on Windows is not a stable file identity

`file_id` is `st_ino`. CPython's Windows `stat` reports a value derived from
the file index, but its stability across renames, hard links, and
delete-and-recreate is not something this repository has verified. A
conclusion of the form "the identity matched, so the file is the same file"
is only as strong as that property.

POSIX tests cannot detect a weakness here: `st_ino` behaves as expected on
Linux by construction.

### 2.3 `st_mtime_ns` is not a change detector on Windows

The identity tuple includes `st_mtime_ns`. On NTFS, timestamp granularity and
the `FILE_ATTRIBUTE_...`/tunneling behaviour differ from POSIX. Two distinct
writes within one timestamp tick are indistinguishable. This is a *narrowing
of the detection window*, not a correctness proof either way.

### 2.4 Handle-based target authorization is the correct shape and is absent

The robust Windows design is handle-based, not path-based:

```
CreateFileW(target, GENERIC_READ,
            FILE_SHARE_READ,                      // deny write/delete sharing
            OPEN_EXISTING,
            FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS)
  -> GetFileInformationByHandleEx(FileIdInfo)     // VolumeSerialNumber + FileId
  -> compare against the protected historical root/volume identity
  -> GetFinalPathNameByHandleW(VOLUME_NAME_NT)    // containment, on the handle
  -> read through the same handle
```

Key properties this shape gets right that the current code does not:

* **No re-check race.** Identity and containment are read from the handle that
  will supply the bytes, so there is no path left to swap after the check.
* **`FILE_FLAG_OPEN_REPARSE_POINT`** opens the reparse point itself instead of
  following it, so a junction can be *detected* rather than silently traversed.
* **`FILE_SHARE_READ` only** prevents a concurrent writer from opening the file
  between the identity check and the read, which is exactly the window the
  POSIX code narrows with `fstat` and Windows currently does not narrow at all.
* **Ancestor substitution** is answered by comparing the handle's final NT path
  against the authorized root's own handle, not by re-walking components.

This is a design recommendation, not an implemented feature. It requires a
native component, and the repository's Windows-native work is currently
limited to the AppContainer capability probe and the recovery preflight.

---

## 3. What the acceptance campaign does and does not do

`Start-IsolatedSession.ps1` uses `Test-ReparsePointOnPath` only as a
**reporting** check on the campaign's own directories. The authoritative
check remains the backend's `fixture_layout()` validation, which is also
path-based and shares the limitations above.

The campaign therefore:

* **does** prove the isolated launch, storage separation, listener lifecycle
  and cleanup;
* **does not** exercise concurrent ancestor substitution, concurrent target
  rewrite, or `st_ino` stability under rename.

Any statement that the campaign "validates Windows recovery identity" would be
false.

---

## 4. Open questions to answer before any Windows claim

1. Does `st_ino` from CPython's Windows `stat` equal
   `GetFileInformationByHandleEx(FileIdInfo).FileId` for the same file, and is
   it stable across rename within one volume?
2. What is the actual `st_mtime_ns` granularity on the target volume, and does
   a same-tick rewrite change it?
3. Can a junction be created (without admin rights) inside a user-writable
   directory such that `lstat` on a child path does not report a reparse
   point on the ancestor?
4. Does `FILE_SHARE_*` denial actually prevent a concurrent replace by another
   user process, or only by the same process?
5. Under AppContainer, are these same paths readable at all, and does the
   capability set change any of the answers above?

Each needs a Windows host and a native harness. Neither exists in this
repository today.

---

## 5. Guardrails encoded in tests

`backend/tests/test_wp03_windows_identity_review.py` enforces that this
document stays honest:

* it must state that Windows is unvalidated;
* it must list the handle-based design as *recommended*, not implemented;
* no test file may claim Windows-native race resistance;
* the code paths above must still exist (the review must not silently rot).

If a future change implements the handle-based path, those tests fail on
purpose and force this document to be updated with real evidence.
