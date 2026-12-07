# WP03 — Electron/Python startup compatibility investigation

Candidate scope: `12ab43924af0d4bd675bb935a29bcbd6549a4ab6`, tree
`a16e1507d18d0e900795f472df23c9ab2fcfc10f`.

This document records what source inspection and an executable cross-language
regression establish about the original Electron-managed startup failure. It does
not claim a root cause for that native failure. What it does is identify defects
that are demonstrated on Linux, and separate them from hypotheses the evidence
does not support.

**Evidence tiers used throughout:**

- **Linux execution** — measured here, in this sandbox, by running the code.
- **Windows execution** — owner-executed, owner-reported, recorded at exact
  candidate scope.
- **Source inspection** — read, not run.

---

## 1. The demonstrated defect: a runtime mismatch reported as a framing fault

### What the client does

`BackendClient.bindChildEvents` (`apps/desktop/electron/backend-client.ts`,
851–856) installs exactly one `try/catch` around the decoder push:

```ts
child.stdout.on('data', (chunk: Buffer) => {
  if (!this.isCurrent(session, child)) return;
  try { session.decoder?.push(Buffer.from(chunk)); }
  catch { this.failSession(session, backendError('malformed backend protocol frame')); }
});
```

`FrameDecoder.push` calls `onFrame(frame)`, and that callback is
`handleFrame` — which performs envelope parsing, MAC verification, the challenge
check, the protocol check and the **runtime version check**, and signals every
failure by throwing. So one `catch` covers both "these bytes are not a frame" and
"this hello is authentic but names the wrong runtime". Every protocol-level
rejection is reported as malformed framing.

### What makes the runtime check fire

`resolveBackendLaunchSpec` (`apps/desktop/electron/launch-spec.ts`) returns early
for a metadata-only launch and deliberately does **not** set
`expectedPythonVersion`:

```ts
if (metadataOnly) {
  spec.env = metadataOnlyEnvironment(base, env);
  // No expectedPythonVersion forwarding in this mode: ...
  return spec;
}
```

`BackendClient` then falls back to its hardcoded default:

```ts
this.expectedPythonVersion = options.expectedPythonVersion ?? '3.12.10';
```

and `handleFrame` compares that constant against the runtime's own
`platform.python_version()`:

```ts
if (payload.pythonVersion !== session.expectedPythonVersion) {
  throw backendError(`unsupported backend Python runtime; expected ${session.expectedPythonVersion}`);
}
```

### Measured, not inferred (Linux execution)

`tests/startup-refusal.interop.test.ts` drives the **real** `BackendClient`
against the **real** `aether.channel.service`, over a disposable metadata-only
campaign root with ephemeral credentials. Backend runtime on this host: `3.11.2`.

| launch spec | result |
| --- | --- |
| no `expectedPythonVersion` (what production metadata-only builds) | `FAILED: malformed backend protocol frame` |
| `expectedPythonVersion` = the actual runtime | `STARTED ready` |

Same backend. Same client. Same bytes on the wire. The only difference is the
expected-version string, and the failing case reports a **framing** fault.

This reproduces the exact message the owner's native campaign reported. It is
the strongest supported explanation available from source plus execution.

### What this does not establish

The owner host runs CPython **3.12.10**, which is precisely the client's default.
On that host the version comparison should therefore pass, and a mismatch cannot
by itself explain the original failure. Three possibilities remain open, and the
evidence here distinguishes none of them:

1. the runtime Electron actually spawned was not the 3.12.10 that
   `AETHER_DEV_PYTHON` pointed at;
2. the original failure was a different protocol-level rejection (bad MAC,
   challenge mismatch, non-canonical JSON) that was *also* mislabelled as
   framing by the same single `catch`;
3. a genuine framing fault.

**The single `catch` is what makes these indistinguishable**, and that is the
defect this investigation can support without further native evidence. It must
not be read as proof of (1), (2) or (3).

---

## 2. Pre-hello refusals are not envelopes

`service.py` emits seven pre-hello refusals before the hello at line 1860:

```python
_emit_bounded(_error_payload("campaign_storage_already_used"))   # 1670
_emit_bounded(_error_payload("campaign_storage_unavailable"))    # 1691
_emit_bounded(_error_payload(refusal_reason))                    # 1764
_emit_bounded(_error_payload("inherited_campaign_history"))      # 1779
_emit_bounded(_error_payload("recovery_state_inconsistent"))     # 1807
_emit_bounded(_error_payload("inherited_mutation_state"))        # 1811
_emit_bounded(_error_payload("campaign_composition_unavailable"))# 1842
```

`_error_payload` returns `{"reason": ...}` — no `v`, `session`, `direction`,
`seq`, `nonce`, `timestamp`, `requestId`, `kind` or `mac`. It is a correctly
length-prefixed frame whose body cannot parse as an envelope.

**Measured (Linux execution).** A campaign root that already holds a file makes
the freshness gate refuse. The client-side decoder receives a 45-byte
length-prefixed frame with body `{"reason":"campaign_storage_already_used"}`. The
frame satisfies the 2–65536 byte bound, so it is **not** a framing fault, but
`parseEnvelope` rejects it and the client reports malformed framing anyway.

This is the defect already pinned — unfixed, and deliberately not fixed here —
by the `todo` test `a reason-only refusal is not reported as a malformed frame` in
`tests/backend-client.lifecycle.test.ts`.

---

## 3. Canonical JSON and HMAC: agreement and its limits

The MAC is computed over `json.dumps(..., ensure_ascii=False,
separators=(',',':'), sort_keys=True)` on the Python side and over a hand-written
recursive canonicalizer in `apps/desktop/shared/channel.ts`. They are separate
implementations of the same rule, which is exactly the kind of pairing that
drifts silently.

**Measured (Linux execution).** For the real hello envelope shape with ASCII
content, both produce the identical MAC:
`21d7f4a25f28d616bb1d4bd17d1a97cb184f36678ebc219f5af7411aea87c78d`.

A differential sweep over edge-case values found **four divergences**, none of
which is reachable from a conforming hello:

| value | Python | TypeScript | reachable? |
| --- | --- | --- | --- |
| `1.0` | `1.0` | `1` | no — schema requires `type(v) is int` |
| `1e21` | `1e+21` | `1e+21` | agree |
| `-0.0` | `-0.0` | `0` | no — schema requires int |
| lone surrogate `"\ud800"` | `UnicodeEncodeError` | `"\ud800"` | no — all wire fields are `[a-f0-9]` tokens |

The hello payload carries only hex tokens, an integer protocol version and
`platform.python_version()` (`d.d.d`). No divergence is triggerable by a
conforming frame. Two consequences worth stating:

- **Integrity is intact.** A MAC mismatch is *rejected*, not accepted — the
  hand-built TS canonicalizer is not a way past verification. The exposure would
  be availability (a valid envelope rejected), not forgery.
- **The asymmetry is worth removing eventually**, but it is not a startup-failure
  cause and is out of scope for this commit.

---

## 4. Bootstrap field ordering and lengths

**Agreement, verified against both sides.** Python `main()` reads
`len(MAGIC) + 16 + 32 + 32 + 32 = 120` bytes; the TypeScript client writes
`MAGIC | 16B session | 32B key | 32B challenge | 32B gesture key`. Offsets agree:
session `[8,24)`, key `[24,56)`, challenge `[56,88)`, gesture key `[88,120)`.
`MAGIC` is `AETHR1\x00\x01` on both sides. `channel_child.py` (the Stage 1
mirror) is byte-identical in this respect.

An 88-byte four-field bootstrap is the previously-corrected defect and is
separately pinned by `test_a_four_field_bootstrap_is_rejected_before_any_gate`.

---

## 5. Session, sequence, direction, nonce, timestamp, challenge

Source inspection found the two validators to be equivalent in effect:

| check | Python | TypeScript |
| --- | --- | --- |
| session | `!= session` | `!== session` |
| direction | `!= direction` | `!== inboundDirection` |
| sequence | `!= seq` | `!== nextSequence` |
| nonce shape | 32 lowercase hex | `/^[a-f0-9]{32}$/` |
| nonce replay | `seen_nonces` set | `nonces` set |
| timestamp | `abs(now - ts) > 30_000` | `Math.abs(now - ts) > allowedSkew` |
| MAC | `hmac.compare_digest` | `timingSafeEqual` |

Hello-specific: both require `seq === 0`, `kind === 'channel.hello'`,
`requestId === '00000000-0000-4000-8000-000000000000'`, and
`payload.challenge === challenge.hex()`.

One asymmetry, **not a defect**: Python enforces nonce capacity after
`seen_nonces.add()` (so the 4097th nonce is added and then raises); TypeScript
adds then checks `nonces.size > 4096` — equivalent in effect.

---

## 6. FrameDecoder across partial and combined chunks

**Source inspection.** `FrameDecoder.push` buffers, loops while at least 4 bytes
are available, requires `2 <= length <= 65536`, waits for the full body, then
emits and advances. A header split across chunks and two frames in one chunk are
both handled; `tests/channel.test.ts` pins exactly that and passes.

**Python side.** `read_frame` reads exactly 4 header bytes then exactly `length`
body bytes, so it is insensitive to chunk boundaries by construction. It returns
`None` on a clean EOF.

The decoder is not a plausible cause of the startup failure, and no divergence
was found.

---

## 7. stdin EOF lifecycle

This is a genuine behavioural difference between the two execution paths, and it
is not a protocol defect:

- the **standalone diagnostic** writes the bootstrap, reads one frame, and then
  closes the child's stdin. `read_frame` returns `None`, `main()` breaks and
  returns 0 — a natural exit;
- the **Electron-managed** session keeps stdin open for the lifetime of the
  session, so the child blocks in `read_frame` awaiting a request.

Both are correct for their caller. The consequence for evidence is what matters:
a standalone run that passes proves the backend authenticates **when read
directly**, and says nothing about the Electron-managed lifetime. That is why the
owner's successful diagnostic does not supersede the failed Electron verdict, and
`WP03_STATUS.md` §3a records them as separate results.

---

## 8. Environment and working directory

`baseEnvironment` forwards only `PATH`, `SYSTEMROOT`/`WINDIR` on Windows, and
`LANG`/`LC_ALL` elsewhere, plus `AETHER_APP_DB` and the marker in metadata-only
mode. `AETHER_DEV_PYTHON_VERSION` is **not** forwarded, and the early return for
metadata-only skips the block that would have set `expectedPythonVersion` from it.
This is the mechanism behind §1.

`args` are `['-P','-I','-B','-u','-m','aether.channel.service']` with
`cwd = backendRoot`. Under `-P` and `-I`, the working directory contributes
nothing to `sys.path`, so the interpreter must already resolve `aether` (shipped:
`resources/backend`; development: whatever `AETHER_DEV_PYTHON` names). The
cross-language test reproduces this exactly and had to select the repository
venv for that reason — a mismatch here produces a *silent* child, not a protocol
error.

---

## 9. P1 implemented: precise startup rejection reporting

**P1 is now implemented** in `apps/desktop/electron/backend-client.ts`. P2 is
**not**, and remains out of scope: it needs a new wire message type.

### What changed

`bindChildEvents` no longer wraps `FrameDecoder.push` and the frame callback it
invokes in the same `catch`. A protocol rejection thrown from inside
`handleFrame` is now re-thrown out of `push` as a `StartupRejectionError`, which
carries one category and nothing else, and is caught separately. Only errors
that escape without that category are classified as decoder failures, and only
two of those are genuine framing faults.

The closed category set, with the message each produces:

| category | operator-visible message |
| --- | --- |
| `malformed-frame` | malformed backend protocol frame |
| `truncated-frame` | truncated backend protocol frame |
| `invalid-envelope` | backend sent an invalid or non-canonical envelope |
| `startup-authentication-failed` | backend startup authentication failed |
| `challenge-mismatch` | backend startup challenge mismatch |
| `protocol-version-mismatch` | backend protocol version mismatch |
| `unsupported-python-runtime` | unsupported backend Python runtime |
| `invalid-response` | unsolicited or invalid backend response |

**Nothing from the wire is relayed.** No frame bytes, key, MAC, challenge,
bootstrap material, arbitrary exception message or backend stderr reaches any of
these strings. The runtime rejection names the *expected* version only; the value
the backend sent is never echoed. `tests/backend-client.lifecycle.test.ts` pins
that directly with a `9.9.9` marker.

**No validation was weakened.** The authentication, session-binding, direction,
sequence, nonce, freshness, challenge, protocol-version and runtime checks are
byte-for-byte the same conditions; they are only *reported* differently. The one
structural change is that the challenge and protocol checks, previously a single
`||` expression, are now separate statements so they can report separate
categories. Fail-closed behaviour, pending-request rejection and lifecycle
cleanup are unchanged, and every category test asserts `state === 'offline'`.

### The reason-only refusal is described accurately but is still not resolved

A valid length-prefixed `{"reason": ...}` refusal is now classified
`invalid-envelope`, not `malformed-frame`. That is the accurate description: the
frame is well-formed, its content is not an envelope. Its contents are **not**
treated as authenticated, and the reason token it carries is still not relayed
to the operator -- deliberately, because an unauthenticated body must not become
a trusted classification. P2 is what would make that reason available.

### Measured after the change (Linux execution)

- `bad-mac`, `bad-session`, and a well-formed-but-wrong startup `requestId`
  (which is signed into the MAC and part of the hello binding condition) all
  report `startup authentication failed`;
- `wrong-challenge` reports `challenge mismatch`;
- `wrong-protocol` reports `protocol version mismatch`;
- `wrong-runtime` reports `unsupported backend Python runtime`;
- non-canonical JSON and a reason-only refusal report
  `invalid or non-canonical envelope`;
- a header outside the 2..65536 bound still reports `malformed backend protocol
  frame`, so the correction does not swallow genuine framing faults;
- an unmatched post-handshake `requestId` reports `unsolicited or invalid
  backend response`.

Reverting the single `catch` makes **9** of those tests fail, so the correction
is pinned rather than merely present.

### What this does and does not settle

It converts "malformed backend protocol frame" into an accurate statement of
which fault occurred. Had it been in place, the owner's native campaign would
have said *which* check failed rather than that framing was corrupt.

It does **not** identify the owner's original failure. That would require the
native campaign to run again with this correction in the build, and the runtime
mismatch alone cannot explain a host running 3.12.10 against a 3.12.10 default.

---

## 9a. P2 — still open, still not authorized

`service.py` should emit pre-hello refusals as a schema-valid, MAC-signed
`channel.refused` envelope carrying only an allowlisted reason token, and the
client should map that kind to a classified startup failure. Every existing check
must be kept: no refusal may be accepted before authentication. This needs a new
wire message type, which is out of scope for this checkpoint.

**Not requested.** Removing the `'3.12.10'` default, or forwarding
`expectedPythonVersion` in metadata-only mode. Whichever way that is resolved, it
is a decision about *strength of the runtime claim*, not about defect mechanics,
and it should be made deliberately rather than as a side effect.

---

## 10. Evidence tiers for the claims above

| claim | tier |
| --- | --- |
| real backend authenticates via real client verification path | Linux execution |
| real client reaches `ready` against real backend with correct version | Linux execution |
| runtime mismatch surfaces as `malformed backend protocol frame` | Linux execution |
| pre-hello refusal is a well-formed frame, not a framing fault | Linux execution |
| Python/TS canonical + HMAC agree on hello shape | Linux execution |
| four canonicalizer edge divergences exist, all unreachable | Linux execution |
| single `catch` conflates framing and protocol faults | source inspection (P1 corrected this) |
| metadata-only spec omits `expectedPythonVersion` | source inspection + executed |
| bootstrap layout 120 bytes, identical offsets | source inspection |
| backend emits authenticated hello on owner Windows host | Windows execution (owner-reported) |
| per-category startup rejections are distinct after P1 | Linux execution |
| original Electron startup failure root cause | **unknown — not claimed** |
