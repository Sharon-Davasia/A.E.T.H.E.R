"""Default-off test execution contract.

The existing subprocess supervisor provides lifecycle/deadline management, not
an OS sandbox. Pytest, Python imports, npm scripts and build tools execute
workspace-controlled code. Until a target-Windows AppContainer/Windows Sandbox
isolation profile is verified, this runner deliberately never starts a child.
Its typed response is UNAVAILABLE (not a passing or skipped run).
"""

from __future__ import annotations

from aether.coding.contracts import TestRunArguments, TestRunOutcome


class TestRunner:
    """Truthful unavailable test-runner surface; never executes project code."""

    __test__ = False

    def __init__(self, *, enabled: bool = False) -> None:
        if enabled:
            raise ValueError(
                "project-code execution cannot be enabled without verified OS isolation"
            )

    def run(self, arguments: TestRunArguments) -> TestRunOutcome:
        """Return a structured refusal without touching the executable or workspace."""

        del arguments
        return TestRunOutcome(
            status="UNAVAILABLE",
            return_code=None,
            stdout_excerpt="",
            stderr_excerpt="",
            duration_ms=0,
            executed=False,
            reason_code="strong_isolation_unavailable",
        )


__all__ = ["TestRunner"]
