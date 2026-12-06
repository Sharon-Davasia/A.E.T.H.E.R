"""Guards for the desktop child-process environment and diagnostics.

These are structural and behavioural checks that run on any host.  They exist
because the defect they cover was invisible on the machine the suite was
developed on: a POSIX host starts the channel child without ``SYSTEMROOT`` and
reports all eight tests passing, while a Windows host loses the child at import
and reports "child did not emit a complete frame" for two of them.

Nothing here is evidence of native execution.  The Windows branch is asserted
through the shared helper's pure functions and through a simulated ambient
mapping, which is what can be checked from POSIX; the real proof is a Windows
run.
"""

from __future__ import annotations

import subprocess
import sys
import time
import unittest

import desktop_child_support
from desktop_child_support import (
    MAX_DIAGNOSTIC_BYTES,
    ChildDiagnostics,
    child_environment,
    shutdown_child,
    shutdown_child_preserving_failure,
)


class ChildEnvironmentTests(unittest.TestCase):
    def test_isolation_allows_no_ambient_state(self) -> None:
        """The replacement must be an allowlist, not a filtered inheritance."""

        import os

        planted = {
            "AETHER_SECRET_CANARY": "must-not-appear",
            "AETHER_APP_DB": "/ambient/should/not/win",
            "OPENAI_API_KEY": "must-not-appear",
            "PYTHONPATH": "/must/not/appear",
        }
        saved = {name: os.environ.get(name) for name in planted}
        os.environ.update(planted)
        try:
            env = child_environment(
                {"AETHER_APP_DB": "/explicit/from/the/test.sqlite3"},
                interpreter=sys.executable,
            )
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value

        self.assertEqual(env["AETHER_APP_DB"], "/explicit/from/the/test.sqlite3")
        self.assertNotIn("AETHER_SECRET_CANARY", env)
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("PYTHONPATH", env)

    def test_runtime_dir_leads_path_and_is_the_selected_interpreter(self) -> None:
        """The caller's resolved interpreter, not this process's, must win."""

        import os

        env = child_environment({}, interpreter="/opt/selected/python")
        self.assertTrue(env["PATH"].startswith("/opt/selected"))
        if os.name == "nt":
            self.assertIn("System32", env["PATH"])
            self.assertIn("SYSTEMROOT", env)
            self.assertEqual(env["WINDIR"], env["SYSTEMROOT"])

    def test_interpreter_without_a_directory_is_refused(self) -> None:
        """An unresolvable interpreter is a caller error, not a silent default."""

        with self.assertRaises(desktop_child_support.ChildEnvironmentError):
            child_environment({}, interpreter="python")

    def test_windows_shape_carries_the_system_root(self) -> None:
        """The Windows composition keeps System32 and both root spellings.

        Simulated through the shared helper's pure functions rather than by
        faking ``os.name``: ``windows_system_environment_for`` derives the set
        from a root it validates, so a root lacking ``System32`` is refused
        rather than papered over with a hardcoded ``C:\\Windows``.
        """

        import tempfile
        from pathlib import Path

        from child_env_support import (
            ChildEnvironmentError,
            windows_runtime_path,
            windows_system_environment_for,
        )

        with tempfile.TemporaryDirectory() as root:
            (Path(root) / "System32").mkdir()
            environment = windows_system_environment_for(
                {"SYSTEMROOT": root, "WINDIR": root}
            )
            # Both spellings, the same validated value.
            self.assertEqual(environment["SYSTEMROOT"], root)
            self.assertEqual(environment["WINDIR"], root)
            # System32 is present, and the separator is Windows' even on POSIX.
            composed = windows_runtime_path("C:\\Runtime\\Python", root)
            self.assertIn("System32", composed)
            self.assertIn(";", composed)

        # No System32: this is not a Windows root, and inventing one would make
        # the child start against a directory that does not exist.
        with tempfile.TemporaryDirectory() as empty, self.assertRaises(
            ChildEnvironmentError
        ):
            windows_system_environment_for({"SYSTEMROOT": empty})


class ChildDiagnosticsTests(unittest.TestCase):
    def _child(self, script: str) -> subprocess.Popen[bytes]:
        return subprocess.Popen(
            [sys.executable, "-c", script],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    def _run_to_exit(self, process: subprocess.Popen[bytes], diagnostics: ChildDiagnostics) -> str:
        process.wait(timeout=60)
        diagnostics.close()
        for stream in (process.stdin, process.stdout):
            if stream is not None:
                stream.close()
        return diagnostics.describe(process)

    def test_a_startup_failure_is_reported_not_swallowed(self) -> None:
        """The previous code sent this to DEVNULL and lost the cause."""

        process = self._child(
            "import sys; sys.stderr.write('OSError: WinError 10106 boom'); sys.exit(1)"
        )
        described = self._run_to_exit(process, ChildDiagnostics(process))
        self.assertIn("WinError: 10106", described)
        self.assertIn("exit code 1", described)

    def test_key_material_never_reaches_the_diagnostic(self) -> None:
        """Not just hex: arbitrary payload material must not be echoed either."""

        secret_hex = "a1b2" * 16
        opaque = "SESSION-KEY-MATERIAL-DO-NOT-LOG"
        process = self._child(
            f"import sys; sys.stderr.write('key={secret_hex} blob={opaque}'); sys.exit(3)"
        )
        rendered = self._run_to_exit(process, ChildDiagnostics(process))
        self.assertNotIn(secret_hex, rendered)
        self.assertNotIn(opaque, rendered)
        # What *is* reported is the allowlisted class of failure.
        self.assertIn("exit code 3", rendered)

    def test_only_allowlisted_facts_are_reported(self) -> None:
        """The reported text is composed from extracted facts, not the stream."""

        process = self._child(
            "import sys\n"
            "sys.stderr.write('Traceback (most recent call last):\\n')\n"
            "sys.stderr.write('OSError: [WinError 10106] provider\\n')\n"
            "sys.stderr.write('SECRET-PAYLOAD-b3f9a1c7\\n')\n"
            "sys.exit(1)\n"
        )
        rendered = self._run_to_exit(process, ChildDiagnostics(process))
        self.assertIn("WinError: 10106", rendered)
        self.assertIn("OSError", rendered)
        self.assertNotIn("SECRET-PAYLOAD", rendered)
        self.assertNotIn("Traceback", rendered)

    def test_unrecognised_failure_is_stated_not_invented(self) -> None:
        """No allowlisted class matched: say so, do not fabricate a cause."""

        process = self._child("import sys; sys.stderr.write('nothing useful'); sys.exit(9)")
        rendered = self._run_to_exit(process, ChildDiagnostics(process))
        self.assertIn("no allowlisted exception or OS error matched", rendered)
        self.assertNotIn("nothing useful", rendered)
        self.assertIn("exit code 9", rendered)

    def test_capture_is_bounded_and_does_not_deadlock(self) -> None:
        """A flood must neither stall the child nor exhaust memory."""

        process = self._child(
            "import sys\nfor _ in range(256): sys.stderr.write('y' * 8192)\n"
        )
        diagnostics = ChildDiagnostics(process)
        self._run_to_exit(process, diagnostics)
        self.assertLessEqual(len(diagnostics._buffer), MAX_DIAGNOSTIC_BYTES)
        self.assertTrue(diagnostics._truncated)
        self.assertIn("truncated at", diagnostics.describe(process))

    def test_absent_stderr_is_stated_honestly(self) -> None:
        process = self._child("import sys; sys.exit(4)")
        described = self._run_to_exit(process, ChildDiagnostics(process))
        self.assertIn("wrote no stderr", described)
        self.assertIn("exit code 4", described)


class TeardownTests(unittest.TestCase):
    """The ordering `shutdown_child` exists to enforce.

    The defect this covers is subtle: `ChildDiagnostics.close` joins its reader
    and then closes the pipe, which is only safe once the child has exited.
    Closing a buffered stream while another thread is blocked in `read` can
    block on the buffer lock, and the previous teardown did exactly that for a
    child that was still alive.
    """

    def _live_child(self) -> subprocess.Popen[bytes]:
        # Alive, stderr open, and ignoring stdin close: it must be terminated.
        return subprocess.Popen(
            [sys.executable, "-c", "import time\ntime.sleep(120)\n"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    def test_teardown_of_a_live_child_is_bounded_and_reaps_it(self) -> None:
        """Deterministic: the child is alive with stderr open when teardown runs."""

        process = self._live_child()
        diagnostics = ChildDiagnostics(process)
        self.assertIsNone(process.poll(), "precondition: the child must be alive")

        started = time.monotonic()
        problems = shutdown_child(process, diagnostics, grace=0.5)
        elapsed = time.monotonic() - started

        self.assertIsNotNone(process.poll(), "the owned child must be reaped")
        self.assertLess(elapsed, 30, "teardown must be bounded, not a hang")
        self.assertEqual(problems, [], f"teardown reported problems: {problems}")
        self.assertFalse(diagnostics._reader.is_alive(), "the reader must not outlive teardown")

    def test_teardown_never_signals_an_unrelated_process(self) -> None:
        """Only the handle passed in is signalled -- nothing found by name."""

        innocent = subprocess.Popen(
            [sys.executable, "-c", "import time\ntime.sleep(120)\n"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        owned = self._live_child()
        try:
            shutdown_child(owned, ChildDiagnostics(owned), grace=0.5)
            self.assertIsNotNone(owned.poll())
            self.assertIsNone(
                innocent.poll(), "an unrelated process must not be touched"
            )
        finally:
            innocent.kill()
            innocent.wait(timeout=10)
            for stream in (innocent.stdin, innocent.stdout, innocent.stderr):
                if stream is not None:
                    stream.close()

    def test_a_cleanup_problem_does_not_replace_the_test_failure(self) -> None:
        """The body's exception must survive, with the problem attached."""

        process = self._live_child()
        diagnostics = ChildDiagnostics(process)
        try:
            with self.assertRaises(RuntimeError) as caught:
                try:
                    raise RuntimeError("the assertion the test was making")
                finally:
                    # simulate a teardown that could not confirm exit
                    shutdown_child_preserving_failure(
                        process, diagnostics, grace=0.01
                    )
            self.assertIn("the assertion the test was making", str(caught.exception))
        finally:
            if process.poll() is None:  # pragma: no cover - grace already reaped it
                process.kill()
                process.wait(timeout=10)

    def test_a_cleanup_problem_is_raised_when_nothing_else_failed(self) -> None:
        """With no active exception, a teardown problem must surface.

        ``shutdown_child`` returns problems so a caller inside a ``finally`` can
        attach them to the body's exception; called outside that context the
        problems are the failure and must not be returned unread.
        """

        class NeverExits:
            stdin = None
            stdout = None
            stderr = None

            def wait(self, timeout: float | None = None) -> int:
                raise subprocess.TimeoutExpired("child", timeout or 0)

            def terminate(self) -> None:
                raise OSError("cannot terminate")

            def kill(self) -> None:  # pragma: no cover - terminate already failed
                raise OSError("cannot kill")

            def poll(self) -> None:
                return None

        with self.assertRaises(AssertionError) as caught:
            shutdown_child_preserving_failure(NeverExits(), None, grace=0.01)  # type: ignore[arg-type]
        self.assertIn("child did not exit", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
