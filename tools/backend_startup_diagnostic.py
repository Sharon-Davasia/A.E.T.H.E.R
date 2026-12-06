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
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from aether.channel import protocol

#: Every pre-hello refusal the backend source can emit, taken by reading the
#: `_error_payload(...)` call sites that precede the hello write in
#: `aether.channel.service.main`. A code not in this tuple is not reported.
REFUSAL_CODES = (
    "campaign_storage_already_used",
    "campaign_storage_unavailable",
    "inherited_campaign_history",
    "inherited_mutation_state",
    "recovery_state_unverified",
    "recovery_state_inconsistent",
    "campaign_composition_unavailable",
    "metadata_only_launch_refused",
)

#: The metadata-only campaign marker. The backend refuses a database that does
#: not live under a root named with this prefix, so the diagnostic must use the
#: same spelling rather than its own.
METADATA_ONLY_MARKER = "AETHER-Phase2-MetadataOnly-"

#: The fixed request id of the first message from the child.
HELLO_REQUEST_ID = protocol.HELLO_REQUEST_ID

#: The exact argument vector the launch resolver uses.
BACKEND_ARGUMENTS = ("-P", "-I", "-B", "-u", "-m", "aether.channel.service")

#: How much of the child's stderr is read and discarded. Bounded so a child that
#: writes without end cannot consume the host or the deadline.
MAX_STDERR_BYTES = 256 * 1024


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
        for name in ("AETHER_ACCEPTANCE_MODE", "AETHER_FIXTURE_DB", "AETHER_CONTROLLED_ENTRY")
        if os.environ.get(name)
    )
    if conflicting:
        raise DiagnosticError(
            "authority-bearing configuration is present: " + ", ".join(conflicting)
        )
    if not database.is_absolute():
        raise DiagnosticError("the application database must be an absolute path")
    return {**base, "AETHER_METADATA_ONLY_LAUNCH": "1", "AETHER_APP_DB": str(database)}


def classify_frame(body: bytes, key: bytes | bytearray, session: str, challenge: str,
                   expected_python: str) -> tuple[str, dict[str, object]]:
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
        if "not canonical" in detail or "must be an object" in detail or (
            "unexpected envelope fields" in detail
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
        try:
            while True:
                chunk = self._stream.read(8192)  # type: ignore[attr-defined]
                if not chunk:
                    break
                with self._lock:
                    self._count += len(chunk)
                if self._count >= MAX_STDERR_BYTES:
                    break
        except (OSError, ValueError):
            # A closed pipe at teardown is expected; it is not a finding. Only
            # the two exception types a read on a closed stream can raise are
            # caught, so a genuine defect in this loop is not hidden here.
            return

    def start(self) -> None:
        self._thread.start()

    @property
    def bytes_discarded(self) -> int:
        with self._lock:
            return self._count

    def join(self, timeout: float) -> None:
        self._thread.join(timeout=timeout)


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
    bootstrap = bytes(protocol.MAGIC + session_bytes + key + challenge_bytes + gesture_key)

    measurements: dict[str, object] = {}
    started = time.monotonic()
    process = subprocess.Popen(
        [executable, *BACKEND_ARGUMENTS],
        cwd=str(backend_root),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    )
    stderr_sink = _StderrSink(process.stderr)
    stderr_sink.start()

    classification = "unexpected"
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
            try:
                body = protocol.read_frame(process.stdout)
            except EOFError:
                classification = "truncated"
            except ValueError:
                classification = "malformed"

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

        terminated = _terminate(process, terminate_timeout)
        measurements["terminated"] = terminated
        stderr_sink.join(timeout=terminate_timeout)
        measurements["stderrBytesDiscarded"] = stderr_sink.bytes_discarded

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

    A child that ignores termination is a failure of this diagnostic and is
    reported as one; it is never swallowed into a success.
    """

    if process.poll() is not None:
        return True
    process.terminate()
    try:
        process.wait(timeout=timeout)
        return True
    except subprocess.TimeoutExpired:
        process.kill()
        try:
            process.wait(timeout=timeout)
            return True
        except subprocess.TimeoutExpired:
            return False
    finally:
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is None:
                continue
            try:
                stream.close()
            except (OSError, ValueError):
                # Closing an already-broken pipe is not a finding about the
                # backend; the termination result above is what is reported.
                continue


_EXIT_CODES = {
    "verified": 0,
    "refused": 4,
    "authentication": 5,
    "challenge": 6,
    "runtime-mismatch": 7,
    "malformed": 8,
    "truncated": 9,
    "unexpected": 10,
}

_DESCRIPTIONS = {
    "verified": "a correctly authenticated channel.hello was received",
    "refused": "a bounded pre-hello refusal was received, not a channel.hello",
    "authentication": "the first frame did not authenticate under this session key",
    "challenge": "the hello did not echo this session challenge",
    "runtime-mismatch": "the backend Python runtime is not the expected one",
    "malformed": "the first frame was not a conforming protocol frame",
    "truncated": "the first frame was incomplete",
    "unexpected": "the first frame was neither an authenticated hello nor a bounded refusal",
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
    if result.measurements.get("terminated") is False:
        print("  the child could not be terminated within the bound", file=sys.stderr)
        return 11
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
