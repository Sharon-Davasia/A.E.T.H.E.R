# WP03 — open blockers against the native-launch candidate

This document records **defects found but deliberately not fixed while the
publication freeze is in force**. The frozen candidate is
`0f3343239a732758b2ebd164bd94cfcf5bf79b87`. Nothing here has been published.

Two items: one launch blocker in the metadata-only startup path, and one
evidence-hygiene correction to the exported patch artifacts.

---

## B-1 (launch blocker) — a metadata-only campaign can become ready with no store

**Status: CLOSED.** Reproduced, root-caused, and now fixed in the candidate
following `bb85cfc`. The analysis below is retained verbatim because the
reproduction is the evidence that the fix addresses the real defect rather than a
plausible one.

### The reviewer's finding, confirmed

`open_application_store()` catches its own exceptions and returns `None`:

```python
def open_application_store(env: dict[str, str]) -> SQLiteTaskStore | None:
    """Open the supported application store, or fail closed to None."""
    raw = env.get(APP_DB_ENV)
    if raw is None:
        return None
    candidate = Path(raw)
    if not candidate.is_absolute():
        return None
    try:
        return SQLiteTaskStore(candidate)
    except Exception:
        return None
```

The metadata-only branch wraps that call in `try/except Exception`, which can
therefore **never fire for an unopenable database** — the failure is swallowed
one frame down and surfaces as a normal `None` return:

```python
try:
    app_store = open_application_store(env)
except Exception:
    _emit_bounded(_error_payload("campaign_storage_unavailable"))
    return 4
```

With `app_store = None`, `composition_store` is `None`, the `if composition_store
is not None:` block is skipped entirely, and execution reaches the unconditional
hello.

### Reproduction

Storage created owner-only and **empty**, then made unwritable to its owner
(`chmod 0500`), so the emptiness gate passes but the store cannot be created:

| Observation | Value |
| --- | --- |
| `metadata_only_storage_is_unused(...)` | `True`, `campaign_storage_empty` |
| `open_application_store(...)` | `None` |
| child **first frame** | **`channel.hello`** |
| child exit code | **0** |

A second mode (`0600`, a file where the storage directory must be) exits 4
without a hello — the refusal comes from opening the storage directory, not from
the store check. That distinction is why one passing case does not clear the
defect.

### Why it matters

A metadata-only campaign exists to serve metadata reads from a trusted
composition over disposable storage. Without a store there is no composition and
no reads, so `channel.hello` is a false readiness claim — exactly the class of
defect the ordering corrections in §2f.1 were about, reached by a different
route: not "hello before freshness", but "hello without a campaign".

### The fix, when the freeze lifts

An explicit `None` check after the call, before any readiness decision:

```python
app_store = open_application_store(env)
if app_store is None:
    _emit_bounded(_error_payload("campaign_storage_unavailable"))
    return 4
```

The `try/except` should be removed rather than kept alongside it: it is dead code
for this failure mode and its presence is what made the gap look handled.

**Validated, reverted, then restored.** The fix was applied, re-observed to make
the same unwritable-storage case exit **4** with reason
`campaign_storage_unavailable` and no `channel.hello`, then reverted so the
candidate the owner verified stayed byte-identical. It is now committed, with the
regression that fails when the guard is removed (see the mutation table in the
closing commit). The `except Exception` was deleted rather than kept alongside the
`None` check: it is dead code for this failure mode, and its presence is what made
the gap look handled.

**The regression drives the real `None` return**, not an injected exception.
`test_a_missing_store_is_refused_through_the_real_none_return` asserts in three
steps: the unused-storage gate admits the directory, `open_application_store`
genuinely returns `None` there, and the child then exits 4 with no hello.
Removing the guard makes it fail with exit 0.

### The test that must accompany it

**Test the `None`-return contract, not an injected exception.** Injecting an
exception would pass against the current code and prove nothing, because the
current code already catches exceptions. The regression must drive
`open_application_store` to its real `None` return — a storage directory that is
empty (so the gate admits it) but where the store cannot be created — and assert
the child exits 4 **and emits no `channel.hello`**. This repository has been
misled once already by a test that exercised a path the production code could
not take.

---

## B-2 (evidence hygiene) — two artifacts with one scope, mislabeled

**Status:** confirmed, corrected by description. No artifact republished.

The reviewer observed that the "incremental" and "cumulative" exports carried
identical SHA-256 values and asked whether they were intentionally identical or
mislabelled.

They were **mislabelled**. Both files were produced by the same command over the
same range:

```
git format-patch b992c83..HEAD --stdout
```

Two names, one scope, byte-identical output. `cmp` confirms identity, so this is
neither a hash collision nor corruption. The label "cumulative" implied a wider
scope than "incremental", and nothing supported that implication.

The honest set of distinct scopes at `0f33432`:

| Scope | Range | Commits |
| --- | --- | --- |
| Single preserved corrections | `-1 2127842`, `-1 08c839b` | 1 each |
| Corrections on the published base | `b992c83..HEAD` | 3 |
| Full CP17 line from the CP16 checkpoint | `a0916da..HEAD` | 5 |

`b992c83..HEAD` and `a0916da..HEAD` are genuinely different artifacts. The
previous delivery named only one of them twice.

**Corrected digests** (the `b992c83..HEAD` artifact is unchanged; only its label
and its duplicate's removal were at issue):

| Artifact | Scope | SHA-256 |
| --- | --- | --- |
| `cp17-correction-1-2127842.patch` | 1 commit | `bca6c1e5e12820748cca44e92554b3de7c2623ad9e9e485c7f077573d35857b3` |
| `cp17-correction-2-08c839b.patch` | 1 commit | `1fd6efde4f071c0e42a701bf0f9d3156f01d435f1708d9a47ea833f5d552ee7b` |
| `cp17-corrections-b992c83-to-0f33432.patch` | 3 commits | `eba9024d966b91662dbd5e2f90845db8d5bed26fb5a3291a258191c3dab9c42e` |
| `cp17-full-line-a0916da-to-0f33432.patch` | 5 commits | `03b957929996a344b2539094c9d96975f9e821957338fd639a592ee1195b75f2` |

All four digests are distinct, which is the check that was missing: a set of
artifacts claiming different scopes must not share a digest. Each was verified by
reconstruction — applied to a tree exported from its own base commit and compared
against `0f33432` — not by inspection.

Note that the last two digests are recorded here even though this document is
inside those artifacts: they were computed with this file already in its final
committed form, so the constraint that forced "reported on delivery" in
`WP03_STATUS.md` §2g.1 does not apply to this file. Those earlier exports were
correctly described as unrecordable because they contained the document that
would have recorded them; these were generated after the fact.

---

## What this document does not change

The frozen candidate `0f33432` is unchanged and remains frozen. B-1 is a real
launch blocker for the **native-launch** candidate, and it must be fixed before
any campaign is authorized — but it is not being fixed now, by instruction, so
that the owner's candidate-pinned verification describes the bytes they were
given.

The native runner remains `UNAVAILABLE`. The trusted runtime pin remains unset.
No merge, application launch, AppContainer activation, native mutation campaign,
real-model execution, Phase 3 effect or security-setting change is authorized.
