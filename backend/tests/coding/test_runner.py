from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from aether.coding.contracts import TestRunArguments
from aether.coding.test_runner import TestRunner


def test_untrusted_test_execution_is_truthfully_unavailable(tmp_path: Path) -> None:
    # The path must be absolute on *both* platforms. A root-relative POSIX
    # literal such as "/does/not/execute/python" has no drive on Windows, so
    # ``require_absolute_executable`` rejects it before the runner is reached
    # and the test would fail on validation instead of on the property it is
    # named for. Deriving it from ``tmp_path`` keeps it platform-native while
    # still guaranteeing that nothing exists there and nothing can be launched.
    executable = tmp_path / "does-not-exist" / "python"
    assert executable.is_absolute()
    assert not executable.exists()
    args = TestRunArguments(
        resource_id=f"directory:{uuid4()}",
        executable_path=str(executable),
        executable_sha256="a" * 64,
        argv=("-m", "pytest", "tests"),
    )
    outcome = TestRunner().run(args)
    assert outcome.status == "UNAVAILABLE"
    assert outcome.executed is False
    assert outcome.reason_code == "strong_isolation_unavailable"
    assert outcome.return_code is None


def test_test_runner_cannot_be_enabled_without_isolation() -> None:
    with pytest.raises(ValueError, match="verified OS isolation"):
        TestRunner(enabled=True)


def test_test_arguments_do_not_offer_a_shell_command_field(tmp_path: Path) -> None:
    # Every other field is valid and platform-native, so the *only* reason this
    # can be rejected is the forbidden ``command`` field. With a POSIX literal
    # path the construction could fail on path validation instead, and the test
    # would pass for the wrong reason on Windows while asserting nothing about
    # shell-command rejection.
    executable = tmp_path / "does-not-exist" / "python"
    assert executable.is_absolute()
    with pytest.raises(ValidationError) as rejected:
        TestRunArguments(
            resource_id=f"directory:{uuid4()}",
            executable_path=str(executable),
            executable_sha256="b" * 64,
            command="python -m pytest",
        )
    # Assert the specific error, not merely that validation failed.
    assert rejected.value.error_count() == 1
    error = rejected.value.errors()[0]
    assert error["type"] == "extra_forbidden"
    assert error["loc"] == ("command",)
