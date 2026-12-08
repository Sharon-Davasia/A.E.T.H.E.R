"""Explicitly injected synthetic TEST boundary for Git platform policy.

The ordinary production capability restriction is that coding Git
inspection requires Windows (``git_platform_unsupported`` elsewhere).  Linux
integration testing needs a platform-independent inspector, so the transport
host accepts an optional *injected* boundary object that permits non-Windows
inspection.

This type is a synthetic test fixture with NO operational meaning:

* ordinary production startup never imports or constructs it; the only
  injection point is the acceptance-fixture composition path (explicit
  fixture-model activation), which is not ordinary production
  configuration;
* there is NO environment switch that turns this boundary on, and no
  general environment-variable bypass of the platform restriction exists;
* injecting it never widens production platform support - the production
  refusal stays in force for every ordinary composition.

Instances are opaque permits: presence of the object is the whole test
signal, so nothing about production behaviour can be configured through it.
"""

from __future__ import annotations

__all__ = ["SyntheticGitPlatformBoundary"]


class SyntheticGitPlatformBoundary:
    """Opaque synthetic permit; see the module docstring."""

    __slots__ = ()

    @property
    def provenance(self) -> str:
        """Honest label: this is a synthetic test fixture, never approval."""
        return "synthetic-test-fixture"
