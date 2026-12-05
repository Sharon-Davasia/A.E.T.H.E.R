"""Shared construction of the *replacement* environment for child processes.

Many suites start a real backend child (``python -m aether.channel.service``)
with a **deliberately restricted** environment rather than an inherited one.
That isolation is the point: a test must not pick up ambient ``AETHER_*``
variables, credentials, an application database path, real-model opt-ins or a
provider's settings, because such a launch would no longer describe the
configuration the test claims to exercise.

The one thing that cannot be omitted on Windows is the system root. ``asyncio``
imports ``asyncio.windows_events``, which loads ``_overlapped``; that import
needs a working Winsock/registry provider and fails with
``OSError: [WinError 10106] The requested service provider could not be loaded
or initialized`` when ``SYSTEMROOT`` is absent from a replacement environment
(see python/cpython#118234). The failure happens at *import*, before any
application logic, so the child dies with exit 1 and the test sees a
nonsensical result: a storage refusal test would report "exit 1" rather than
the real assertion, and could be misread as the application having refused.

This helper therefore adds exactly the variables Windows requires -- a
validated ``SYSTEMROOT``/``WINDIR`` pair and ``System32`` on ``PATH`` -- and
nothing else. It does **not** inherit ``os.environ``. The allowlist stays
closed, and each caller keeps supplying its own explicit variables.

Provenance matters, so a missing or implausible ``SYSTEMROOT`` is *detected*
rather than papered over with a hardcoded ``C:\\Windows``: a fabricated root
would make the child start against a system directory that does not exist,
turning a configuration error into a confusing downstream failure.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

#: Variables the helper adds on Windows, and only on Windows.
WINDOWS_SYSTEM_VARIABLES = ("SYSTEMROOT", "WINDIR")

#: How many entries from the ambient PATH may be carried over, at most.
MAX_INHERITED_PATH_ENTRIES = 3


class ChildEnvironmentError(RuntimeError):
    """The platform's required system variables cannot be supplied honestly."""


def _validated_system_root(ambient: dict[str, str]) -> Path:
    """Return a real Windows directory, or raise rather than inventing one.

    ``SYSTEMROOT`` and ``WINDIR`` are normally set by the operating system and
    are the same value. Both spellings are checked because a replacement
    environment is often built from scratch and it is easy to supply only one.
    """

    for name in WINDOWS_SYSTEM_VARIABLES:
        raw = ambient.get(name)
        if not raw:
            continue
        candidate = Path(raw)
        if not candidate.is_dir():
            raise ChildEnvironmentError(
                f"{name}={raw!r} is not a directory; refusing to fabricate a system root"
            )
        return candidate
    raise ChildEnvironmentError(
        "neither SYSTEMROOT nor WINDIR is set in the ambient environment; a "
        "replacement environment cannot start a Windows Python child without "
        "one (python/cpython#118234)"
    )


def windows_system_environment_for(
    ambient: dict[str, str] | None = None,
) -> dict[str, str]:
    """The Windows variable set, derived from a validated system root.

    This is the platform-independent half, so the validation logic can be
    exercised on any host. ``windows_system_environment`` is the gate that
    decides whether it applies.
    """

    system_root = _validated_system_root(dict(os.environ if ambient is None else ambient))
    root = str(system_root)
    return {
        "SYSTEMROOT": root,
        "WINDIR": root,
        "PATH": ";".join([os.path.dirname(sys.executable), str(system_root / "System32")]),
    }


def windows_system_environment(ambient: dict[str, str] | None = None) -> dict[str, str]:
    """The variables Windows requires, derived from the real system root.

    On POSIX this returns an empty mapping: no such variables are needed, and
    adding them would be noise that hides the platform difference.
    """

    if os.name != "nt":
        return {}
    return windows_system_environment_for(ambient)


def restricted_child_env(
    extra: dict[str, str] | None = None,
    *,
    ambient: dict[str, str] | None = None,
    path: str | None = None,
) -> dict[str, str]:
    """Build a restricted child environment, platform-correct but never ambient.

    ``extra`` is the caller's own explicit configuration and is applied last, so
    a caller can still override ``PATH`` deliberately. ``path`` overrides the
    default ``PATH`` (the interpreter's directory) on POSIX, where several
    suites pin it to the interpreter so that no tool is reachable by accident.

    Nothing from ``os.environ`` is inherited. The returned mapping contains only
    what this function adds and what the caller passes.
    """

    environment: dict[str, str] = {}
    if os.name == "nt":
        system = windows_system_environment(ambient)
        if path is None:
            environment["PATH"] = system["PATH"]
        environment["SYSTEMROOT"] = system["SYSTEMROOT"]
        environment["WINDIR"] = system["WINDIR"]
    else:
        environment["PATH"] = os.path.dirname(sys.executable) if path is None else path
    if path is not None:
        environment["PATH"] = path
    if extra:
        environment.update(extra)
    return environment


__all__ = [
    "MAX_INHERITED_PATH_ENTRIES",
    "WINDOWS_SYSTEM_VARIABLES",
    "ChildEnvironmentError",
    "restricted_child_env",
    "windows_system_environment",
    "windows_system_environment_for",
]
