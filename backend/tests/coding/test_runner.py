from __future__ import annotations

from uuid import uuid4

import pytest
from pydantic import ValidationError

from aether.coding.contracts import TestRunArguments
from aether.coding.test_runner import TestRunner


def test_untrusted_test_execution_is_truthfully_unavailable() -> None:
    args = TestRunArguments(
        resource_id=f"directory:{uuid4()}",
        executable_path="/does/not/execute/python",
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


def test_test_arguments_do_not_offer_a_shell_command_field() -> None:
    with pytest.raises(ValidationError):
        TestRunArguments(
            resource_id=f"directory:{uuid4()}",
            executable_path="/usr/bin/python",
            executable_sha256="b" * 64,
            command="python -m pytest",
        )
