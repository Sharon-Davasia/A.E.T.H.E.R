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
import unittest

import desktop_child_support
from desktop_child_support import (
    MAX_DIAGNOSTIC_BYTES,
    ChildDiagnostics,
    child_environment,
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
        self.assertIn("WinError 10106", described)
        self.assertIn("exit code 1", described)

    def test_key_material_never_reaches_the_diagnostic(self) -> None:
        secret = "a1b2" * 16
        process = self._child(f"import sys; sys.stderr.write('key={secret}'); sys.exit(3)")
        rendered = self._run_to_exit(process, ChildDiagnostics(process))
        self.assertNotIn(secret, rendered)
        self.assertIn("[redacted-key-material]", rendered)

    def test_capture_is_bounded_and_does_not_deadlock(self) -> None:
        """A flood must neither stall the child nor exhaust memory."""

        process = self._child(
            "import sys\nfor _ in range(256): sys.stderr.write('y' * 8192)\n"
        )
        diagnostics = ChildDiagnostics(process)
        self._run_to_exit(process, diagnostics)
        self.assertLessEqual(len(diagnostics._buffer), MAX_DIAGNOSTIC_BYTES)
        self.assertTrue(diagnostics._truncated)
        self.assertIn("truncated at", diagnostics.text())

    def test_absent_stderr_is_stated_honestly(self) -> None:
        process = self._child("import sys; sys.exit(4)")
        described = self._run_to_exit(process, ChildDiagnostics(process))
        self.assertIn("wrote no stderr", described)
        self.assertIn("exit code 4", described)


if __name__ == "__main__":
    unittest.main()
