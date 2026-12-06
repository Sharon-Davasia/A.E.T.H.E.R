"""Child-process support for the desktop Python channel suites.

Two concerns live here, both of which previously failed silently.

**The replacement environment.**  The channel tests start a real backend child
(``python -m aether.channel.service``) with a deliberately restricted
environment: a test must not inherit ambient ``AETHER_*`` variables,
credentials, provider settings or model activation, because such a launch would
no longer describe the configuration the test claims to exercise.  The catch is
Windows.  ``aether.channel.service`` imports ``asyncio``, which loads
``_overlapped``; that import needs the system root and fails with
``OSError: [WinError 10106]`` when ``SYSTEMROOT`` is missing from a replacement
environment (python/cpython#118234).  The child then dies at *import*, before
any application logic runs, and the test reports the misleading
"child did not emit a complete frame".

The fix is not to inherit the ambient environment -- that would defeat the
isolation the tests exist to provide.  It is to carry the minimum the platform
requires.  ``restricted_child_env`` in ``backend/tests/child_env_support.py``
already does this, with a structurally validated system root, and it is the
single definition of that policy.  This module *imports* it rather than
reimplementing it, so the two suites cannot drift apart and a future change to
the rule lands in one place.

**The startup diagnostic.**  Both tests discarded stderr to ``DEVNULL``, so when
the child died at import there was nothing to read: the assertion said a frame
was missing, and the actual exception had been thrown away.  ``ChildDiagnostics``
retains a bounded amount of stderr instead.  Bounded matters -- an unbounded
pipe fills and deadlocks the child -- and redacted matters, because the bytes a
failing channel child can emit include its bootstrap payload, which carries the
session key, the authentication key and the synthetic gesture key.  Those are
never written to diagnostic output.
"""

from __future__ import annotations

import contextlib
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

#: The shared policy.  Imported, never duplicated.
_BACKEND_TESTS = Path(__file__).resolve().parents[3] / "backend" / "tests"
if str(_BACKEND_TESTS) not in sys.path:
    sys.path.insert(0, str(_BACKEND_TESTS))

from child_env_support import ChildEnvironmentError, restricted_child_env  # noqa: E402

#: How much child stderr is retained.  Enough for a traceback's tail, small
#: enough that a chatty child cannot exhaust memory or stall on a full pipe.
MAX_DIAGNOSTIC_BYTES = 16_384

#: Bootstrap payload is the magic plus four 32-byte fields; scrub any long run
#: of hex that could be a serialized key or session identifier.
_LONG_HEX = re.compile(rb"\b[0-9a-fA-F]{32,}\b")

_REDACTED = b"[redacted-key-material]"


def _redact(payload: bytes) -> bytes:
    """Remove material that could authenticate a channel.

    Deliberately blunt.  Diagnostic output is read by a person debugging a
    startup failure; it never needs to contain key material, and a false
    positive that redacts a hash is a smaller cost than a leaked session key.
    """

    return _LONG_HEX.sub(_REDACTED, payload)


class ChildDiagnostics:
    """Bounded, redacted stderr capture for a child that may die at startup."""

    def __init__(self, process: subprocess.Popen[bytes], limit: int = MAX_DIAGNOSTIC_BYTES) -> None:
        stream = process.stderr
        if stream is None:
            raise RuntimeError("child stderr was not piped; no diagnostics to capture")
        self._stream = stream
        self._limit = limit
        self._buffer = bytearray()
        self._truncated = False
        self._lock = threading.Lock()
        self._reader = threading.Thread(target=self._drain, daemon=True)
        # Draining on a thread is what keeps a full pipe from deadlocking the
        # child.  Reading only after exit would work for a short traceback and
        # fail for anything longer.
        self._reader.start()

    def _drain(self) -> None:
        while True:
            chunk = self._stream.read(4096)
            if not chunk:
                return
            with self._lock:
                if len(self._buffer) < self._limit:
                    room = self._limit - len(self._buffer)
                    self._buffer.extend(chunk[:room])
                    if len(chunk) > room:
                        self._truncated = True
                else:
                    self._truncated = True

    def close(self) -> None:
        """Let the reader finish and release the pipe.

        Called after the child has exited, so the reader sees EOF immediately.
        The join is bounded: a wedged child must not hang teardown, and a
        daemon thread is harmless if it outlives this call.
        """

        self._reader.join(timeout=5)
        # Already closed if the child's exit tore the pipe down first.
        with contextlib.suppress(OSError):
            self._stream.close()

    # -- reading -------------------------------------------------------

    def text(self) -> str:
        """The retained stderr, redacted and safe to put in an assertion."""

        with self._lock:
            body = _redact(bytes(self._buffer))
            truncated = self._truncated
        rendered = body.decode("utf-8", errors="replace").strip()
        if truncated:
            rendered += f"\n[stderr truncated at {self._limit} bytes]"
        return rendered

    def describe(self, process: subprocess.Popen[bytes]) -> str:
        """A one-block explanation of how the child failed to start.

        ``process.poll()`` is deliberate: this is called *because* no frame
        arrived, so waiting could hang.  ``None`` is reported honestly as a
        still-running child rather than invented as an exit code.
        """

        code = process.poll()
        exit_state = "still running" if code is None else f"exit code {code}"
        body = self.text()
        if not body:
            return f"child produced no complete frame and wrote no stderr ({exit_state})"
        return f"child produced no complete frame ({exit_state}); stderr:\n{body}"


def child_environment(
    extra: dict[str, str] | None = None,
    *,
    interpreter: str,
) -> dict[str, str]:
    """A replacement child environment: isolated, platform-correct, validated.

    ``interpreter`` is the *selected* interpreter, not ``sys.executable`` -- the
    caller has already resolved and probed it, and on Windows its directory must
    lead ``PATH`` so the child resolves its own runtime.

    Nothing from ``os.environ`` is inherited beyond what the shared helper
    derives from the validated system root.  The caller's ``extra`` mapping is
    applied last and supplies the test's explicit variables, which this function
    deliberately does not know about.
    """

    runtime_dir = os.path.dirname(interpreter)
    if not runtime_dir:
        raise ChildEnvironmentError(
            f"selected interpreter {interpreter!r} has no directory component"
        )
    return restricted_child_env(extra, runtime_dir=runtime_dir)


def isolated_child_storage(prefix: str) -> Path:
    """A private scratch directory for a child's synthetic storage."""

    return Path(tempfile.mkdtemp(prefix=prefix))


__all__ = [
    "MAX_DIAGNOSTIC_BYTES",
    "ChildDiagnostics",
    "ChildEnvironmentError",
    "child_environment",
    "isolated_child_storage",
]
