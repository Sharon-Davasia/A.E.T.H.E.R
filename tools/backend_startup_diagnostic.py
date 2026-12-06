"""Diagnostic-only verifier for the authenticated backend startup handshake.

This module exists so that the WP03 native startup diagnostic does **not**
carry its own protocol implementation. PowerShell is good at the things only a
native Windows host can do -- checking prerequisites, creating a disposable
campaign root, controlling the launch environment -- and bad at being a second,
untested implementation of a security-critical wire format. The frame parser,
the canonical JSON encoder, the envelope schema, the HMAC verification and the
hello checks all already exist in ``aether.channel.protocol`` and
``aether.channel.service``; this helper *imports* them rather than restating
them.

What it adds on top is only the classification the diagnostic needs:

    verified           the frame is an authenticated hello for this session
    authentication     the frame does not authenticate (MAC, session, freshness)
    challenge          the frame authenticated but did not echo the challenge
    runtime-mismatch   the frame authenticated but named another Python
    malformed          not a conforming frame or envelope
    truncated          the stream ended inside a frame
    refused            a bounded pre-hello refusal with a source-defined code
    unexpected         anything else, including an unknown reason string

The distinction between ``refused`` and ``malformed`` is the whole point. A
pre-hello refusal is a bare ``{"reason": ...}`` object that is deliberately
*not* an envelope; reporting it as a malformed protocol frame is the
classification defect this diagnostic was written to observe. A refusal is
therefore recognised before any envelope handling, in its exact shape, and only
when its code appears in a finite allowlist taken from the backend source. An
unknown reason is not echoed: it becomes ``unexpected``.

Run directly for an operator-readable report, or import ``run_diagnostic``:

    python tools/backend_startup_diagnostic.py --python <exe> --expect-python 3.12.10

Output is deliberately bounded. Nothing here prints a frame body, a key, a
challenge, a bootstrap byte or the child's stderr; classifications carry a
fixed token and measurements carry sizes and durations only.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from aether.channel import protocol

#: Every refusal the backend can emit BEFORE the hello, derived from the
#: `_emit_bounded(_error_payload(...))` call sites that precede the hello write
#: in `aether.channel.service.main`, including the two computed values of the
#: `refusal_reason` expression.
#:
#: Derived, not recalled: a test in backend/tests/test_backend_startup_diagnostic.py
#: re-reads service.py, extracts these same call sites, and fails if this tuple
#: and the source disagree in either direction. That is what caught a misspelling
#: of the recovery refusal (the source says ..._unverifiable, and an earlier
#: revision of this file used a shorter word the backend never emits). A code
#: that is not emitted is dead weight; a code that is emitted but missing here
#: turns a real refusal into "unexpected".
#:
#: `metadata_only_launch_refused` is deliberately absent: it is emitted per
#: request after the hello (service.py, the request dispatch), not during
#: startup, so it cannot appear as the first frame.
REFUSAL_CODES = (
    "campaign_storage_already_used",
    "campaign_storage_unavailable",
    "inherited_campaign_history",
    "inherited_mutation_state",
    "recovery_state_unverifiable",
    "recovery_state_inconsistent",
    "campaign_composition_unavailable",
)

#: The metadata-only campaign marker. The backend refuses a database that does
#: not live under a root named with this prefix, so the diagnostic must use the
#: same spelling rather than its own.
METADATA_ONLY_MARKER = "AETHER-Phase2-MetadataOnly-"

#: The fixed request id of the first message from the child.
HELLO_REQUEST_ID = protocol.HELLO_REQUEST_ID

#: The exact argument vector the launch resolver uses.
BACKEND_ARGUMENTS = ("-P", "-I", "-B", "-u", "-m", "aether.channel.service")

#: The largest stderr byte count that will be REPORTED. This is a reporting cap,
#: not a reading cap: the drain continues to EOF regardless, because stopping at
#: the cap lets a child that keeps writing refill the pipe and block again --
#: which is the deadlock the drain exists to prevent. Only the number is capped.
STDERR_REPORT_CAP = 256 * 1024

#: Upper bound on any single timeout a caller may request. Ten minutes is far
#: beyond any honest startup exchange and keeps a mistyped value from parking the
#: diagnostic for hours.
MAX_TIMEOUT_SECONDS = 600.0

#: How long the child is given to finish on its own once its stdin has been
#: closed, before termination is considered.
#:
#: This is a GRACE period, not the primary wait: the child has already had the
#: whole ``hello_timeout`` to do its work. A backend that has read the bootstrap
#: exits promptly at EOF -- it is sitting in a blocking read that returns None --
#: so a couple of seconds is generous for that path. A child still running after
#: it is one that is not going to exit on its own, and waiting the full
#: termination timeout first would add that delay to every stuck run for no
#: information.
NATURAL_EXIT_GRACE_SECONDS = 2.0


class DiagnosticError(RuntimeError):
    """A prerequisite of the diagnostic itself is not satisfied."""


@dataclass(frozen=True)
class Result:
    """A classification plus safe measurements. No protocol content."""

    classification: str
    measurements: dict[str, object] = field(default_factory=dict)
    exit_code: int = 10

    @property
    def verified(self) -> bool:
        return self.classification == "verified"


class _BoundedFrameReader:
    """Read one protocol frame under a hard deadline, on Windows pipes.

    Why this exists
    ---------------
    ``protocol.read_frame`` is a *blocking* call. On a silent child it blocks
    forever; on a child that sends a header and then stalls mid-body it blocks
    after the header. The diagnostic accepted a ``hello_timeout`` and never
    applied it, so the one failure mode it most needs to bound -- a backend that
    starts and then says nothing -- would hang the run instead of being
    classified.

    Why not select()
    ---------------
    POSIX ``select`` cannot wait on a Windows anonymous pipe: ``select()`` there
    accepts only sockets, and the handle is not one. The portable mechanism is a
    reader thread with a deadline, which is what this uses. The thread does a
    plain blocking ``read`` and publishes bytes as they arrive; the caller waits
    on a condition with a timeout, so the deadline is enforced by the waiting
    side rather than by anything platform-specific.

    Why the production reader is retained
    -------------------------------------
    The bytes are handed to ``protocol.read_frame`` unchanged. This class decides
    only *when to stop waiting* and *what kind of nothing happened*; it does not
    parse a length prefix, frame an envelope, or judge bounds. Reimplementing the
    parser here is the mistake this module was created to undo.
    """

    #: How long the reader thread may take to finish once EOF has been reached.
    JOIN_GRACE_SECONDS = 1.0

    #: The largest buffer worth keeping: the length prefix plus the largest frame
    #: the production decoder will accept. Anything past this cannot be part of a
    #: valid first frame, so it is counted and dropped rather than stored.
    #:
    #: The prefix width is 4 because protocol.read_frame reads one byte and then
    #: read_exact(stream, 3). That is stated here rather than imported, because
    #: the protocol module does not name the constant -- and it is verified
    #: against the real decoder by a test rather than assumed.
    MAX_BUFFER = 4 + protocol.MAX_FRAME

    def __init__(self, stream: object) -> None:
        import threading

        self._stream = stream
        self._condition = threading.Condition()
        self._buffer = bytearray()
        #: Bytes read that did not fit in a possible frame. Counted, never stored.
        self._discarded = 0
        self._eof = False
        self._error: str | None = None
        #: Set once a frame has been handed to the caller. The thread then keeps
        #: draining the pipe -- so the child never blocks on a full stdout -- but
        #: stops storing anything. This is what stops a child that keeps writing
        #: after its first frame from growing the buffer without bound.
        self._frame_delivered = False
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        try:
            while True:
                chunk = self._stream.read(4096)  # type: ignore[attr-defined]
                if not chunk:
                    break
                with self._condition:
                    if self._frame_delivered:
                        # Nothing further can affect the classification, but the
                        # pipe must still be emptied or the child blocks.
                        self._discarded += len(chunk)
                    else:
                        room = self.MAX_BUFFER - len(self._buffer)
                        if room > 0:
                            self._buffer.extend(chunk[:room])
                            chunk = chunk[room:]
                        self._discarded += len(chunk)
                    self._condition.notify_all()
        except (OSError, ValueError) as exc:
            # The stream failed rather than ended. That is a reader failure and
            # is reported as one; it is not silently treated as end of stream.
            with self._condition:
                self._error = type(exc).__name__
        finally:
            with self._condition:
                self._eof = True
                self._condition.notify_all()

    def read_frame(self, timeout: float) -> FrameOutcome:
        """Wait up to ``timeout`` for one frame.

        Returns an outcome rather than raising, because every way of failing here
        is a classification the diagnostic must report -- and an exception thrown
        out of this function would skip the cleanup and the verdict.
        """

        deadline = time.monotonic() + timeout
        with self._condition:
            while True:
                if self._error is not None:
                    return FrameOutcome(
                        kind="reader-error",
                        received=len(self._buffer),
                        detail=self._error,
                    )

                # Try to frame what has arrived so far. A short buffer is not an
                # error: it means more is still coming, or the child stopped.
                outcome = _try_frame(bytes(self._buffer))
                if outcome is not None:
                    if outcome.kind == "frame":
                        # A complete frame has been handed over. Nothing later can
                        # change the classification, so the thread switches to
                        # drain-and-discard and the buffer stops growing.
                        self._frame_delivered = True
                    return outcome

                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return self._timeout_outcome()
                if self._eof:
                    # Nothing more is coming, so decide now rather than waiting
                    # out a deadline that can no longer be met.
                    return self._eof_outcome()

                self._condition.wait(timeout=min(remaining, 0.05))

    def _timeout_outcome(self) -> FrameOutcome:
        received = len(self._buffer)
        if received == 0:
            return FrameOutcome(kind="timeout-no-frame", received=0)
        if received < 4:
            return FrameOutcome(kind="timeout-partial-header", received=received)
        return FrameOutcome(kind="timeout-partial-body", received=received)

    def _eof_outcome(self) -> FrameOutcome:
        received = len(self._buffer)
        if received == 0:
            return FrameOutcome(kind="eof-before-frame", received=0)
        if received < 4:
            return FrameOutcome(kind="eof-partial-header", received=received)
        return FrameOutcome(kind="eof-partial-body", received=received)

    @property
    def bytes_discarded(self) -> int:
        """Bytes read but not stored, because they could not be part of the frame."""

        with self._condition:
            return self._discarded

    @property
    def buffered(self) -> int:
        with self._condition:
            return len(self._buffer)

    def join(self, timeout: float) -> None:
        self._thread.join(timeout=timeout)

    def release(self, timeout: float) -> bool:
        """End the reader's lifecycle and report whether the thread stopped.

        The thread is a daemon, so a stuck one cannot keep the process alive, but
        a live thread still holding the pipe is a resource leak and is reported
        rather than assumed harmless. Closing the stream first is what unblocks a
        read parked on a pipe the child no longer writes to.
        """

        try:
            self._stream.close()  # type: ignore[attr-defined]
        except (OSError, ValueError):
            # Already closed by _terminate, or the child's handle is gone. Either
            # way the read below cannot still be waiting on it.
            pass
        self._thread.join(timeout=timeout)
        return not self._thread.is_alive()


@dataclass(frozen=True)
class FrameOutcome:
    """What came back from one bounded frame read.

    ``kind`` is a fixed token. ``body`` is only populated when a complete frame
    was parsed by the production reader.
    """

    kind: str
    received: int = 0
    body: bytes | None = None
    detail: str | None = None


#: Map a bounded-read token to the diagnostic classification it belongs to.
#: Kept explicit so no caller can invent a token that the report cannot explain.
FRAME_OUTCOME_CLASSES = {
    "frame": "complete",
    "timeout-no-frame": "no-frame-within-deadline",
    "timeout-partial-header": "header-incomplete-within-deadline",
    "timeout-partial-body": "body-incomplete-within-deadline",
    "eof-before-frame": "eof-before-any-frame",
    "eof-partial-header": "header-truncated-at-eof",
    "eof-partial-body": "body-truncated-at-eof",
    "reader-error": "reader-failed",
    "malformed": "malformed-framing",
}


def _try_frame(buffer: bytes) -> FrameOutcome | None:
    """Return a completed outcome if ``buffer`` holds one, else None.

    The decision that a frame is *complete* is delegated to the production
    reader: it is called on a BytesIO of the bytes received so far, and its
    raising EOFError is the definition of "not yet complete". Nothing about the
    length prefix is interpreted here.
    """

    try:
        body = protocol.read_frame(io.BytesIO(buffer))
    except EOFError:
        # read_frame raises EOFError for a short buffer -- that is "not yet".
        return None
    except ValueError:
        # A length outside 2..65536. The production decoder refuses it, and so
        # does this: it is malformed framing, not something to wait for.
        return FrameOutcome(kind="malformed", received=len(buffer))
    if body is None:
        # read_frame returns None only when the FIRST read is empty, which for a
        # non-empty buffer cannot happen; treat it as still-incomplete.
        return None
    return FrameOutcome(kind="frame", received=len(buffer), body=body)


def _validated_timeout(value: object, name: str) -> float:
    """A timeout that is finite, positive and bounded.

    A NaN comparison is always False, so an unvalidated NaN would silently make
    every deadline check pass; an infinity would park the run. Both are refused
    here rather than producing a diagnostic that never returns.
    """

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DiagnosticError(f"{name} must be a number of seconds")
    number = float(value)
    if math.isnan(number) or math.isinf(number):
        raise DiagnosticError(f"{name} must be finite")
    if number <= 0:
        raise DiagnosticError(f"{name} must be positive")
    if number > MAX_TIMEOUT_SECONDS:
        raise DiagnosticError(f"{name} must not exceed {MAX_TIMEOUT_SECONDS:g} seconds")
    return number


def system_environment(python_executable: str) -> dict[str, str]:
    """The launch resolver's sanitized environment, and nothing else.

    Mirrors `baseEnvironment` in apps/desktop/electron/launch-spec.ts: the
    interpreter's directory first on PATH, then the platform's minimum, and no
    inheritance of the ambient environment at all. ``PYTHONPATH`` is never set;
    the interpreter runs with ``-P`` and ``-I`` anyway, so neither the working
    directory nor ``PYTHONPATH`` could influence imports.
    """

    # abspath, NOT resolve: on POSIX a virtualenv's `bin/python` is a symlink to
    # the base interpreter, so resolving it selects the base interpreter and
    # loses the environment's site-packages -- the child then dies on an import
    # and the diagnostic reports a startup failure that is its own mistake. The
    # resolver this mirrors uses resolve() and is safe because a Windows virtual
    # environment copies the executable rather than linking it.
    runtime_dir = str(Path(os.path.abspath(python_executable)).parent)
    if os.name == "nt":
        system_root = os.environ.get("SystemRoot") or os.environ.get("WINDIR")
        if not system_root or not Path(system_root).is_dir():
            raise DiagnosticError("SYSTEMROOT is not set to an existing directory")
        return {
            "SYSTEMROOT": system_root,
            "WINDIR": system_root,
            "PATH": f"{runtime_dir};{Path(system_root) / 'System32'}",
        }
    return {
        "PATH": f"{runtime_dir}:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }


def metadata_only_environment(base: dict[str, str], database: Path) -> dict[str, str]:
    """The two variables a metadata-only launch adds, and nothing more.

    Mirrors `metadataOnlyEnvironment`: presence of the marker requests the safe
    mode, and the database must be absolute. An authority-bearing variable is
    refused here exactly as the resolver refuses it, rather than forwarded and
    rejected later by the backend for a different reason.
    """

    conflicting = sorted(
        name
        for name in (
            "AETHER_ACCEPTANCE_MODE",
            "AETHER_FIXTURE_DB",
            "AETHER_CONTROLLED_ENTRY",
        )
        if os.environ.get(name)
    )
    if conflicting:
        raise DiagnosticError(
            "authority-bearing configuration is present: " + ", ".join(conflicting)
        )
    if not database.is_absolute():
        raise DiagnosticError("the application database must be an absolute path")
    return {**base, "AETHER_METADATA_ONLY_LAUNCH": "1", "AETHER_APP_DB": str(database)}


def classify_frame(
    body: bytes,
    key: bytes | bytearray,
    session: str,
    challenge: str,
    expected_python: str,
) -> tuple[str, dict[str, object]]:
    """Classify one frame body using the production verifiers.

    The envelope is validated by ``protocol.validate`` -- the same function the
    backend applies to parent frames -- rather than by a parallel implementation.
    Sequence is fixed at 0 because the hello is the child's first message, and
    the seen-nonce set is fresh because this diagnostic sees exactly one frame.
    """

    measurements: dict[str, object] = {"bodyBytes": len(body)}

    # A refusal first, and only in its exact shape. It is not an envelope and is
    # never treated as one; an unknown code must not be relayed.
    refusal = _refusal_code(body)
    if refusal is not None:
        if refusal in REFUSAL_CODES:
            measurements["refusalCode"] = refusal
            return "refused", measurements
        return "unexpected", measurements

    seen: set[str] = set()
    try:
        envelope = protocol.validate(
            body,
            # validate() is typed for bytes; a bytearray is the same buffer and
            # the conversion is explicit rather than a cast.
            key=bytes(key),
            session=session,
            seq=0,
            direction="child-to-parent",
            seen_nonces=seen,
        )
    except ValueError as exc:
        # validate() raises for canonicalisation, schema, session, direction,
        # sequence, nonce, freshness and MAC failures alike. The message names
        # which one, and the message is source-defined rather than peer-supplied,
        # so it is safe to branch on.
        detail = str(exc)
        if (
            "not canonical" in detail
            or "must be an object" in detail
            or ("unexpected envelope fields" in detail)
        ):
            return "malformed", measurements
        if "bad message authentication code" in detail:
            return "authentication", measurements
        if "stale timestamp" in detail:
            measurements["stale"] = True
            return "authentication", measurements
        if "sequence" in detail or "session or direction" in detail:
            return "authentication", measurements
        return "malformed", measurements
    except json.JSONDecodeError:
        return "malformed", measurements

    if envelope["kind"] != "channel.hello":
        return "unexpected", measurements
    if envelope["requestId"] != HELLO_REQUEST_ID:
        return "unexpected", measurements

    payload = envelope["payload"]
    if not isinstance(payload, dict):
        return "malformed", measurements
    if payload.get("challenge") != challenge:
        # Authenticated, so the child proved it holds the key, but it echoed a
        # different challenge: a binding failure rather than a forgery.
        return "challenge", measurements
    if payload.get("protocol") != protocol.PROTOCOL:
        return "malformed", measurements
    observed = payload.get("pythonVersion")
    measurements["pythonVersionMatches"] = observed == expected_python
    if observed != expected_python:
        return "runtime-mismatch", measurements
    return "verified", measurements


def _refusal_code(body: bytes) -> str | None:
    """The refusal code if the body is EXACTLY ``{"reason": <str>}``, else None.

    Deliberately strict: one key, one string value, and the body must be the
    canonical encoding of that object. Anything else -- extra keys, a nested
    object, an array, a truncated body -- is not a refusal this diagnostic will
    attribute to the backend.
    """

    try:
        parsed = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(parsed, dict) or set(parsed) != {"reason"}:
        return None
    code = parsed["reason"]
    if not isinstance(code, str):
        return None
    # It must also be canonical, so a differently-spaced object is not accepted
    # as this refusal shape.
    if protocol.canonical(parsed) != body:
        return None
    return code


class _StderrSink:
    """Drain the child's stderr concurrently and keep nothing but a byte count.

    The previous PowerShell implementation pumped stderr only between reads, so
    a child that wrote while a header or body was being accumulated could fill
    the pipe and block. A thread reading until EOF cannot deadlock that way, and
    because it discards as it reads, no child text can reach the report.
    """

    def __init__(self, stream: object) -> None:
        import threading

        self._stream = stream
        self._count = 0
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        """Read to EOF, discarding every chunk.

        There is deliberately no byte limit on the loop. An earlier version
        stopped once it had counted MAX_STDERR_BYTES, which reintroduced exactly
        the deadlock it was written to avoid: the child kept writing into a pipe
        nobody was reading, filled it, and blocked -- while this diagnostic sat
        in the frame read waiting for stdout that could never come. The cap now
        applies only to the number reported.
        """

        try:
            while True:
                chunk = self._stream.read(8192)  # type: ignore[attr-defined]
                if not chunk:
                    break
                with self._lock:
                    self._count += len(chunk)
        except (OSError, ValueError):
            # A closed pipe at teardown is expected; it is not a finding. Only
            # the two exception types a read on a closed stream can raise are
            # caught, so a genuine defect in this loop is not hidden here.
            return

    def start(self) -> None:
        self._thread.start()

    @property
    def bytes_discarded(self) -> int:
        """The exact count drained, or the reporting cap -- whichever is smaller."""

        with self._lock:
            return min(self._count, STDERR_REPORT_CAP)

    @property
    def bytes_drained(self) -> int:
        """The true total, for tests that need to see the whole stream."""

        with self._lock:
            return self._count

    def join(self, timeout: float) -> None:
        self._thread.join(timeout=timeout)

    def is_alive(self) -> bool:
        return self._thread.is_alive()


def run_diagnostic(
    python_executable: str,
    expected_python: str,
    campaign_root: Path,
    *,
    hello_timeout: float = 20.0,
    terminate_timeout: float = 10.0,
) -> Result:
    """Launch the real backend under ``campaign_root`` and classify its first frame.

    ``campaign_root`` must already exist, be named with the metadata-only marker,
    and have a ``storage`` child: this function validates what it is given rather
    than creating directories, and it refuses a root that is not fresh. Creating
    the campaign is the caller's job -- in the native procedure that is the
    PowerShell layer, using the same validated factory the campaign uses.
    """

    # Validated before anything is created or launched: a bad bound must fail
    # as a prerequisite, not as a hang.
    hello_timeout = _validated_timeout(hello_timeout, "hello_timeout")
    terminate_timeout = _validated_timeout(terminate_timeout, "terminate_timeout")

    root = Path(campaign_root)
    if not root.is_dir():
        raise DiagnosticError(f"the campaign root does not exist: {root}")
    if not root.name.startswith(METADATA_ONLY_MARKER):
        raise DiagnosticError(
            f"the campaign root is not named with {METADATA_ONLY_MARKER}*: {root}"
        )
    storage = root / "storage"
    if not storage.is_dir():
        raise DiagnosticError(f"the campaign root has no storage directory: {storage}")
    database = storage / "tasks.sqlite3"
    if database.exists():
        # A fresh root is required: an existing database means this root has
        # already run, and the backend would refuse it for that reason instead.
        raise DiagnosticError(f"the campaign database already exists: {database}")

    executable = os.path.abspath(python_executable)
    if not Path(executable).is_file():
        raise DiagnosticError(f"the interpreter does not exist: {executable}")

    backend_root = Path(__file__).resolve().parents[1] / "backend"
    if not (backend_root / "aether").is_dir():
        raise DiagnosticError(f"the backend package is not at {backend_root}")

    env = metadata_only_environment(system_environment(executable), database)

    # bytearray, not bytes: the secrets are overwritten after use, and an
    # immutable bytes object cannot be.
    session_bytes = bytearray(os.urandom(16))
    key = bytearray(os.urandom(32))
    challenge_bytes = bytearray(os.urandom(32))
    # The gesture key is an independent per-launch secret (Decision A). The
    # backend reads five fields; omitting this one makes `read_exact` fail before
    # any startup gate, which is a defect in the diagnostic rather than a finding
    # about the backend.
    gesture_key = bytearray(os.urandom(32))
    bootstrap = bytes(
        protocol.MAGIC + session_bytes + key + challenge_bytes + gesture_key
    )

    measurements: dict[str, object] = {}
    started = time.monotonic()
    try:
        process = subprocess.Popen(
            [executable, *BACKEND_ARGUMENTS],
            cwd=str(backend_root),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
    except OSError as exc:
        # A launch that cannot even start is a controlled outcome, not a crash.
        # The exception type is reported; its message is not, because it can
        # contain a path outside the campaign.
        #
        # The secrets are cleared here too. This return leaves before the finally
        # block below, so without it a failed launch would keep a session key and
        # a challenge alive in the caller's frame -- the one path where the
        # bootstrap is never even written, and therefore easy to overlook.
        for secret in (session_bytes, key, challenge_bytes, gesture_key):
            secret[:] = b"\x00" * len(secret)
        return Result(
            classification="launch-failed",
            measurements={
                "elapsedMs": int((time.monotonic() - started) * 1000),
                "failureType": type(exc).__name__,
                # No child was created, so there is no process and no pipe reader
                # to have left behind. Cleanup is genuinely complete here -- it
                # had nothing to do -- and saying so explicitly is what keeps this
                # path distinguishable from one where a child was launched and not
                # stopped.
                "terminated": True,
                "cleanupOk": True,
                "readerStopped": True,
                "stderrStopped": True,
            },
            exit_code=_EXIT_CODES["launch-failed"],
        )
    stderr_sink = _StderrSink(process.stderr)
    stderr_sink.start()

    classification = "unexpected"
    # Declared here so the finally block can release it on every exit path,
    # including one where the bootstrap write or the read itself raised.
    reader: _BoundedFrameReader | None = None
    try:
        assert process.stdin is not None and process.stdout is not None
        body = None
        try:
            process.stdin.write(bootstrap)
            process.stdin.flush()
            process.stdin.close()
        except (BrokenPipeError, OSError):
            # The child closed its stdin before reading the bootstrap: it died
            # during import or argument handling. That is a truncated exchange,
            # not an uncaught exception -- a diagnostic that crashes says nothing.
            classification = "truncated"

        if classification != "truncated":
            # The whole startup exchange is bounded by hello_timeout, measured
            # from before the bootstrap is written: a child that never emits a
            # header, emits a partial header, or stalls mid-body all reach a
            # classification instead of blocking this process.
            reader = _BoundedFrameReader(process.stdout)
            reader.start()
            outcome = reader.read_frame(hello_timeout)
            measurements["frameOutcome"] = FRAME_OUTCOME_CLASSES.get(
                outcome.kind, outcome.kind
            )
            measurements["bytesReceived"] = outcome.received
            if outcome.body is not None:
                body = outcome.body
                # bytesReceived is what was buffered when the frame was
                # recognised, which includes any trailing bytes that arrived in
                # the same read. frameBytes is the frame itself.
                measurements["frameBytes"] = len(outcome.body) + 4
            elif outcome.kind == "malformed":
                classification = "malformed"
            elif outcome.kind == "reader-error":
                classification = "reader-failed"
            elif outcome.kind.startswith("timeout"):
                classification = "timeout-" + outcome.kind.split("-", 1)[1]
            else:
                classification = "truncated"

        if body is not None:
            classification, extra = classify_frame(
                body,
                key,
                session_bytes.hex(),
                challenge_bytes.hex(),
                expected_python,
            )
            measurements.update(extra)
    finally:
        measurements["elapsedMs"] = int((time.monotonic() - started) * 1000)

        # Prefer a bounded NATURAL exit before terminating anything.
        #
        # The bootstrap write above already closed the child's stdin, and
        # service.py exits its request loop when stdin reaches EOF (the
        # `raw is None: break` in its main loop). So a backend that has read the
        # bootstrap and answered the hello will finish on its own and release its
        # own resources -- storage, sockets, log handles -- in the order it chose.
        #
        # Terminating first is not merely impolite: on a Windows virtual
        # environment the direct child may be an interpreter LAUNCHER, and killing
        # it can leave the real backend running with no parent watching it. A
        # natural exit is the only path where "the process ended" and "the work
        # finished" are the same event.
        #
        # Bounded, because a child that does not exit on EOF is exactly the case
        # the termination fallback exists for.
        natural = _await_natural_exit(
            process, min(NATURAL_EXIT_GRACE_SECONDS, terminate_timeout)
        )
        measurements["exitedNaturally"] = natural

        if natural:
            # It ended on its own, so its pipes are already at EOF and the reader
            # threads can finish without anything being signalled.
            terminated = True
            _close_streams(process)
        else:
            # The child is terminated FIRST here. Its reader thread is parked in a
            # blocking read on the child's stdout, and that read only returns when
            # the child's end of the pipe closes -- which is what terminating the
            # child does. Releasing the reader before terminating leaves it
            # blocked for the full grace period and reports a leak that is not
            # one.
            #
            # _terminate closes the pipes on every path, including its own failure
            # paths, so the release below is unblocked even when termination
            # failed.
            terminated = _terminate(process, terminate_timeout)
        measurements["terminated"] = terminated

        if reader is not None:
            reader_stopped = reader.release(_BoundedFrameReader.JOIN_GRACE_SECONDS)
            measurements["readerStopped"] = reader_stopped
            measurements["bytesDiscardedBeyondFrame"] = reader.bytes_discarded
            # A reader thread still alive after its stream was closed is a
            # resource leak, and is reported rather than assumed harmless.
            reader_problem = not reader_stopped
        else:
            measurements["readerStopped"] = True
            reader_problem = False
        stderr_sink.join(timeout=terminate_timeout)
        # The sink thread ends at EOF, which closing the child's handle guarantees.
        # A thread still alive here has not observed EOF, so we cannot claim the
        # child's stderr was fully drained -- and that thread is itself a live
        # resource held by this process.
        stderr_stopped = not stderr_sink.is_alive()
        measurements["stderrStopped"] = stderr_stopped
        measurements["stderrBytesDiscarded"] = stderr_sink.bytes_discarded
        measurements["stderrBytesDrained"] = stderr_sink.bytes_drained

        # Cleanup is successful only if THREE things are true, and each is a
        # separate fact with its own failure mode:
        #
        #   terminated     -- the child actually stopped
        #   reader_stopped -- the stdout reader thread ended (it holds the pipe)
        #   stderr_stopped -- the stderr drain thread ended (it holds the pipe)
        #
        # The stderr thread was previously measured and then left out of this
        # decision, so a surviving stderr thread -- which means the pipe was
        # never drained to EOF, and this process still holds a thread and a
        # handle for a child it believes it cleaned up -- still produced a
        # successful result. Recording a fact is not testing it.
        cleanup_ok = terminated and not reader_problem and stderr_stopped
        measurements["cleanupOk"] = cleanup_ok

        # A child left running makes EVERY other conclusion unsafe: whatever was
        # classified, a live orphan may still be holding the campaign's storage.
        # So a cleanup failure replaces the classification rather than being
        # reported beside a success.
        if not cleanup_ok:
            # The frame verdict is preserved SEPARATELY, not discarded. It is real
            # evidence -- an authenticated hello did or did not arrive -- and the
            # next reader needs it to interpret the run. What it cannot do is
            # stand as the run's verdict.
            measurements["frameClassification"] = classification
            classification = "cleanup-failed"

        # The ephemeral secrets are overwritten once verification is over. This
        # is defence in depth rather than a guarantee -- Python may have copied
        # the bytes -- but a diagnostic that holds a session key should not leave
        # it lying in a long-lived object, and bytearray is the only mutable
        # holder here.
        for secret in (session_bytes, key, challenge_bytes, gesture_key):
            secret[:] = b"\x00" * len(secret)

    return Result(
        classification=classification,
        measurements=measurements,
        exit_code=_EXIT_CODES.get(classification, 10),
    )


def _terminate(process: subprocess.Popen[bytes], timeout: float) -> bool:
    """Stop the child and report whether it actually stopped.

    Every failure mode here is a result, never an exception. ``terminate`` and
    ``kill`` both raise when the OS refuses them -- on Windows a
    ``PermissionError`` from an already-exiting process, a ``ProcessLookupError``
    from one that has gone -- and an exception raised here would propagate out of
    the ``finally`` block that calls it. That would skip the secret clearing and
    the caller's stream cleanup, and replace a reportable classification with a
    traceback.

    So each attempt is wrapped, and a refusal means "this did not stop it".
    ``False`` is the answer in every such case: the diagnostic then reports
    ``cleanup-failed``, which is the honest verdict when termination was not
    achieved.
    """

    if process.poll() is not None:
        _close_streams(process)
        return True

    try:
        try:
            process.terminate()
        except OSError:
            # The polite request could not even be made. Fall through to the
            # forced attempt rather than giving up: the kill may still work.
            pass

        try:
            process.wait(timeout=timeout)
            return True
        except subprocess.TimeoutExpired:
            pass

        # Forced termination. This is the fallback, and it can fail too -- that
        # is exactly the case the caller must hear about.
        try:
            process.kill()
        except OSError:
            return False

        try:
            process.wait(timeout=timeout)
            return True
        except subprocess.TimeoutExpired:
            return False
    finally:
        # One finally over every path above, so the pipes are closed even when
        # terminate or kill raised. Closing the child's stdout is also what
        # unblocks the reader thread: this is deliberately ordered before the
        # reader is joined.
        _close_streams(process)


def _await_natural_exit(process: subprocess.Popen[bytes], timeout: float) -> bool:
    """Wait up to ``timeout`` for the child to exit on its own.

    Returns whether it did. Never signals, never raises: a child that does not
    exit is a normal answer here, and the caller falls back to termination. This
    is deliberately separate from ``_terminate`` so that "it finished" and "we
    stopped it" are distinguishable after the fact -- they are different claims,
    and only the first one means the child released its own resources.
    """

    try:
        process.wait(timeout=timeout)
        return True
    except subprocess.TimeoutExpired:
        return False
    except OSError:
        # The OS refused the wait (an already-reaped handle, for instance). That
        # is not evidence the child exited, so the answer is "not observed to
        # have exited" and the caller falls through to the guarded termination.
        return False


def _close_streams(process: subprocess.Popen[bytes]) -> None:
    """Close every pipe the child holds, ignoring handles that are already gone.

    Split out of ``_terminate`` so it is reachable on its own: the earlier version
    only closed the streams on the path that entered its ``finally``, which an
    exception from ``terminate`` bypassed entirely.
    """

    for stream in (process.stdin, process.stdout, process.stderr):
        if stream is None:
            continue
        try:
            stream.close()
        except (OSError, ValueError):
            # Closing an already-broken pipe is not a finding about the backend;
            # the termination result is what is reported.
            continue


#: Every classification and its exit code. Nothing outside this table can be
#: reported, and 0 appears exactly once, on "verified" -- so no failure path can
#: accidentally share the success code.
_EXIT_CODES = {
    "verified": 0,
    "refused": 4,
    "authentication": 5,
    "challenge": 6,
    "runtime-mismatch": 7,
    "malformed": 8,
    "truncated": 9,
    "unexpected": 10,
    # The bounded-exchange outcomes. Distinct from "truncated" (which means the
    # stream ended) and from each other, so "the child said nothing at all" is
    # never confused with "the child sent a broken frame".
    "timeout-no-frame": 12,
    "timeout-partial-header": 13,
    "timeout-partial-body": 14,
    "reader-failed": 15,
    "launch-failed": 16,
    "cleanup-failed": 17,
}

_DESCRIPTIONS = {
    "verified": "a correctly authenticated channel.hello was received",
    "refused": "a bounded pre-hello refusal was received, not a channel.hello",
    "authentication": "the first frame did not authenticate under this session key",
    "challenge": "the hello did not echo this session challenge",
    "runtime-mismatch": "the backend Python runtime is not the expected one",
    "malformed": "the first frame was not a conforming protocol frame",
    "truncated": "the stream ended before a complete frame arrived",
    "unexpected": "the first frame was neither an authenticated hello nor a bounded refusal",
    "timeout-no-frame": "the child emitted no frame within the deadline",
    "timeout-partial-header": "the child sent part of a frame header and then stalled",
    "timeout-partial-body": "the child sent a header and part of a body and then stalled",
    "reader-failed": "reading the child's stdout failed",
    "launch-failed": "the backend child could not be started",
    "cleanup-failed": "the child could not be terminated within the bound",
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Classify the backend's first frame without a second protocol implementation."
    )
    parser.add_argument("--python", required=True, dest="python_executable")
    parser.add_argument("--expect-python", required=True, dest="expected_python")
    parser.add_argument("--campaign-root", required=True, type=Path)
    parser.add_argument("--hello-timeout", type=float, default=20.0)
    parser.add_argument("--terminate-timeout", type=float, default=10.0)
    args = parser.parse_args(argv)

    try:
        result = run_diagnostic(
            args.python_executable,
            args.expected_python,
            args.campaign_root,
            hello_timeout=args.hello_timeout,
            terminate_timeout=args.terminate_timeout,
        )
    except DiagnosticError as exc:
        print(f"  prerequisite: {exc}", file=sys.stderr)
        return 3

    print(f"  classification  {result.classification}")
    for name, value in result.measurements.items():
        print(f"  {name:<18}  {value}")
    print(f"  {_DESCRIPTIONS.get(result.classification, '')}")
    if result.classification == "refused":
        # Stated every time, because this result is the one most easily
        # mistaken for a finding about the native failure.
        print(
            "  A refusal confirms the client misclassifies a non-envelope refusal as a\n"
            "  malformed frame. It does not establish the cause of the native startup\n"
            "  failure, which remains unknown."
        )
    # Independent guarantees that no failure can be reported as success: the
    # classification, the combined cleanup verdict, the termination measurement,
    # and the exit code. Any one disagreeing with "verified" wins.
    #
    # cleanupOk is the combined fact (child stopped AND both reader threads
    # stopped). It is checked before "terminated" alone so a run whose pipes were
    # left open reports that, rather than a termination-only message that implies
    # everything else was fine.
    if result.measurements.get("cleanupOk") is not True:
        print(
            "  cleanup did not complete: the child or a pipe reader survived",
            file=sys.stderr,
        )
        return _EXIT_CODES["cleanup-failed"]
    if result.measurements.get("terminated") is not True:
        print("  the child could not be terminated within the bound", file=sys.stderr)
        return _EXIT_CODES["cleanup-failed"]
    if result.classification != "verified" and result.exit_code == 0:
        # Unreachable by construction, and asserted anyway: a non-success
        # classification returning 0 would be the worst possible bug here.
        print(
            "  internal: a non-success classification produced exit code 0",
            file=sys.stderr,
        )
        return _EXIT_CODES["unexpected"]
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
