"""Child-process support for the desktop Python channel suites.

Three concerns live here, each of which previously failed silently.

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
reimplementing it, so the two suites cannot drift apart.

**Confidential diagnostics.**  Both tests discarded stderr to ``DEVNULL``, so
when the child died at import there was nothing to read.  Retaining the raw
stream is not the answer: a channel child's stderr is not a controlled channel,
and bytes on it can include fragments of a bootstrap payload, which carries the
session key, the authentication key and the synthetic gesture key.  Redacting
one representation of a key (hex) does not sanitise arbitrary payload material.
So nothing raw is ever reported.  ``ChildDiagnostics`` extracts a small,
allowlisted set of *facts* -- exit status, exception class names, and Windows
error codes -- and reports only those.  A diagnostic that names the failure
without quoting the stream.

**Bounded teardown.**  A reader thread blocked in ``read`` on a live pipe holds
that buffer's lock, and closing the buffer underneath it can block.  Teardown
therefore waits for the child to exit *first*, terminating only the exact
process this test started if it does not, and only then drains and closes the
pipe.  ``shutdown_child`` is the only supported way to do this, and it reports
cleanup problems without replacing the test's own failure.
"""

from __future__ import annotations

import contextlib
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

#: The shared policy.  Imported, never duplicated.
_BACKEND_TESTS = Path(__file__).resolve().parents[3] / "backend" / "tests"
if str(_BACKEND_TESTS) not in sys.path:
    sys.path.insert(0, str(_BACKEND_TESTS))

from child_env_support import ChildEnvironmentError, restricted_child_env  # noqa: E402

#: How much child stderr is retained before extraction.  Nothing in it is
#: reported verbatim; the bound keeps a chatty child from exhausting memory or
#: stalling on a full pipe.
MAX_DIAGNOSTIC_BYTES = 16_384

#: Seconds to wait for a child to exit after its stdin is closed.
SHUTDOWN_GRACE_SECONDS = 5.0

#: Seconds to wait after terminate() before escalating to kill().
TERMINATE_GRACE_SECONDS = 5.0

#: Allowlisted exception class names.  This is an allowlist, not a filter: an
#: arbitrary line of child output cannot match it, and nothing else is reported.
#: ``WinError`` is excluded deliberately -- it is a Windows API name that appears
#: inside ``OSError``'s message, not an exception class, and the numeric code is
#: reported separately.
_EXCEPTION_NAME = re.compile(
    rb"\b(?:[A-Za-z_][A-Za-z0-9_]*\.)*(?:"
    rb"(?!WinError\b)[A-Za-z_][A-Za-z0-9_]*(?:Error|Exception)"
    rb"|SystemExit|KeyboardInterrupt|GeneratorExit"
    rb")\b"
)

#: ``[WinError 10106]`` and ``[Errno 2]`` are the two forms a startup failure
#: actually takes on this codebase's platforms.
_WIN_ERROR = re.compile(rb"WinError\s+(\d+)")
_ERRNO = re.compile(rb"Errno\s+(\d+)")


class ChildDiagnostics:
    """Bounded stderr capture reduced to allowlisted startup facts."""

    def __init__(
        self, process: subprocess.Popen[bytes], limit: int = MAX_DIAGNOSTIC_BYTES
    ) -> None:
        stream = process.stderr
        if stream is None:
            raise RuntimeError("child stderr was not piped; no diagnostics to capture")
        self._stream = stream
        self._limit = limit
        self._buffer = bytearray()
        self._received_any = False
        self._truncated = False
        self._lock = threading.Lock()
        self._reader = threading.Thread(target=self._drain, daemon=True)
        # Draining on a thread is what keeps a full pipe from deadlocking the
        # child.  Reading only after exit would work for a short traceback and
        # fail for anything longer.
        self._reader.start()

    def _drain(self) -> None:
        while True:
            try:
                chunk = self._stream.read(4096)
            except (OSError, ValueError):
                # The pipe was closed underneath us during teardown.
                return
            if not chunk:
                return
            with self._lock:
                self._received_any = True
                if len(self._buffer) < self._limit:
                    room = self._limit - len(self._buffer)
                    self._buffer.extend(chunk[:room])
                    if len(chunk) > room:
                        self._truncated = True
                else:
                    self._truncated = True

    # -- extraction ----------------------------------------------------

    def facts(self) -> dict[str, object]:
        """Only the allowlisted facts, never the captured bytes.

        Deliberately lossy.  A debugging reader needs to know *what kind* of
        failure occurred at startup; reproducing the child's output verbatim
        would risk carrying key material into test logs and CI transcripts.
        """

        with self._lock:
            body = bytes(self._buffer)
            truncated = self._truncated
            received = self._received_any
        return {
            "exceptions": sorted(
                {match.decode("ascii") for match in _EXCEPTION_NAME.findall(body)}
            ),
            "win_errors": sorted({match.decode("ascii") for match in _WIN_ERROR.findall(body)}),
            "errnos": sorted({match.decode("ascii") for match in _ERRNO.findall(body)}),
            "truncated": truncated,
            "received_stderr": received,
        }

    def describe(self, process: subprocess.Popen[bytes]) -> str:
        """A one-line, sanitised explanation of how the child failed to start.

        ``process.poll()`` is deliberate: this is called *because* no frame
        arrived, so waiting could hang.  ``None`` is reported honestly as a
        still-running child rather than invented as an exit code.
        """

        code = process.poll()
        exit_state = "still running" if code is None else f"exit code {code}"
        facts = self.facts()
        parts = [f"child produced no complete frame ({exit_state})"]
        if facts["exceptions"]:
            parts.append("exceptions: " + ", ".join(facts["exceptions"]))
        if facts["win_errors"]:
            parts.append("WinError: " + ", ".join(facts["win_errors"]))
        if facts["errnos"]:
            parts.append("errno: " + ", ".join(facts["errnos"]))
        if facts["truncated"]:
            parts.append(f"stderr truncated at {self._limit} bytes")
        if len(parts) == 1:
            # Distinguish "the child said nothing" from "it said something we do
            # not attribute to an exception". The two have different causes, and
            # reporting one as the other would send a reader looking in the wrong
            # place.
            if facts["received_stderr"]:
                parts.append(
                    "stderr received but no allowlisted exception or OS error matched"
                )
            else:
                parts.append("wrote no stderr")
        return "; ".join(parts)

    # -- teardown ------------------------------------------------------

    def close(self) -> None:
        """Drain and release the pipe.  Only valid once the child has exited.

        ``shutdown_child`` establishes that precondition.  Joining is bounded:
        a thread that is somehow still blocked must not hang the run, and a
        daemon thread cannot keep the interpreter alive.
        """

        self._reader.join(timeout=SHUTDOWN_GRACE_SECONDS)
        # Already closed if the child's exit tore the pipe down first.
        with contextlib.suppress(OSError, ValueError):
            self._stream.close()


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


def shutdown_child(
    process: subprocess.Popen[bytes],
    diagnostics: ChildDiagnostics | None = None,
    *,
    grace: float = SHUTDOWN_GRACE_SECONDS,
) -> list[str]:
    """Stop the exact child this test started, in an order that cannot block.

    The ordering is the point:

    1. close stdin -- the child's own shutdown path runs while it still has a
       live stderr and a reader draining it;
    2. wait ``grace`` seconds for it to exit;
    3. if it is still alive, ``terminate()`` that one process and wait again,
       escalating to ``kill()`` only if it ignores the first signal;
    4. only after the exit is confirmed, drain and close stderr.

    Step 4 last is what makes the buffer close safe.  Closing a buffered stream
    while another thread is blocked reading it can block on the buffer lock, and
    the previous ordering did exactly that.

    Only ``process`` -- a handle this test created -- is ever signalled.  No
    process is located by name, port or pattern, so nothing unrelated can be
    touched.  Returns human-readable cleanup problems so the caller can decide
    whether they should surface; it never raises for a child that merely had to
    be terminated.
    """

    problems: list[str] = []

    if process.stdin is not None:
        try:
            process.stdin.close()
        except (OSError, ValueError) as error:  # pragma: no cover - closed by child
            problems.append(f"stdin close failed: {error}")

    try:
        process.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        # Still alive with a live stderr: kill it, or teardown will block.
        try:
            process.terminate()
        except OSError as error:  # pragma: no cover - already gone
            problems.append(f"terminate failed: {error}")
        try:
            process.wait(timeout=TERMINATE_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
            except OSError as error:  # pragma: no cover - already gone
                problems.append(f"kill failed: {error}")
            try:
                process.wait(timeout=TERMINATE_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                # Do not touch its stderr: it may still be writing, and the
                # reader would block. Reporting this is the honest outcome.
                problems.append("child did not exit after terminate and kill")
                return problems

    if diagnostics is not None:
        diagnostics.close()

    if process.stdout is not None:
        # Already closed if the child's exit tore the pipe down first.
        with contextlib.suppress(OSError, ValueError):
            process.stdout.close()

    return problems


def shutdown_child_preserving_failure(
    process: subprocess.Popen[bytes],
    diagnostics: ChildDiagnostics | None = None,
    *,
    grace: float = SHUTDOWN_GRACE_SECONDS,
) -> None:
    """``shutdown_child`` for use in a ``finally`` without masking a failure.

    If the test body already raised, cleanup problems are attached to that
    exception as notes rather than replacing it -- a teardown bug must not
    disguise the assertion the test was actually making.  With no active
    exception, cleanup problems are raised, because then they are the failure.
    """

    active = sys.exc_info()[1]
    problems = shutdown_child(process, diagnostics, grace=grace)
    if not problems:
        return
    detail = "child teardown problem: " + "; ".join(problems)
    if active is not None:
        add_note = getattr(active, "add_note", None)
        if add_note is not None:
            add_note(detail)
        return
    raise AssertionError(detail)


def isolated_child_storage(prefix: str) -> Path:
    """A private scratch directory for a child's synthetic storage."""

    return Path(tempfile.mkdtemp(prefix=prefix))


def wait_bounded(process: subprocess.Popen[bytes], seconds: float) -> bool:
    """Wait for exit without raising; ``True`` if the child is gone."""

    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return True
        time.sleep(0.01)
    return process.poll() is not None


__all__ = [
    "MAX_DIAGNOSTIC_BYTES",
    "SHUTDOWN_GRACE_SECONDS",
    "ChildDiagnostics",
    "ChildEnvironmentError",
    "child_environment",
    "isolated_child_storage",
    "shutdown_child",
    "shutdown_child_preserving_failure",
    "wait_bounded",
]
