"""Linux-safe tests of the synthetic AppContainer candidate with a fake API.

These tests exercise staging, fixed-payload gating and lifecycle decisions only.
They do not exercise any Windows security API or establish isolation.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from aether.coding.windows_appcontainer import (
    AppContainerSyntheticHarness,
    NativeCandidateError,
    SyntheticHarnessAuthorization,
)


class FakeEvidence:
    def __init__(self, unresolved: bool = False) -> None:
        self.is_unresolved = unresolved
        self.events: list[tuple[str, dict[str, object]]] = []

    def unresolved(self) -> bool:
        return self.is_unresolved

    def begin(self, **event: object) -> None:
        if self.unresolved():
            raise NativeCandidateError("prior_native_cleanup_unresolved")
        self.events.append(("started", event))
        self.is_unresolved = True

    def finish(self, **event: object) -> None:
        self.events.append(("terminal", event))
        self.is_unresolved = not bool(event["cleanup_verified"])


class FakeNativeApi:
    def __init__(self, result: tuple[int | None, bytes, bytes, bool, bool]) -> None:
        self.result = result
        self.calls: list[dict[str, object]] = []

    def secure_private_directory(self, path: Path) -> None:
        self.calls.append({"secure_private_directory": path})

    def run_fixed_payload(self, **kwargs: object):
        assert "project" not in str(kwargs["scratch"])
        assert Path(str(kwargs["executable"])).is_file()
        self.calls.append(kwargs)
        return self.result


def _candidate(
    tmp_path: Path, api: FakeNativeApi, evidence: FakeEvidence, *, authorized: bool = True
) -> AppContainerSyntheticHarness:
    runtime = tmp_path / "pinned-runtime"
    runtime.mkdir()
    python = runtime / "python.exe"
    python.write_bytes(b"synthetic pinned executable placeholder")
    return AppContainerSyntheticHarness(
        python=python,
        python_sha256=hashlib.sha256(python.read_bytes()).hexdigest(),
        runtime_root=runtime,
        scratch_root=tmp_path / "scratch",
        evidence=evidence,  # type: ignore[arg-type]
        authorization=SyntheticHarnessAuthorization(authorized),
        api=api,  # type: ignore[arg-type]
    )


def test_mocked_fixed_harness_stages_pinned_runtime_and_records_terminal(tmp_path: Path) -> None:
    evidence = FakeEvidence()
    api = FakeNativeApi(
        (
            0,
            b"AETHER_APPContainer_SYNTHETIC_OK\n",
            b"AETHER_APPContainer_SYNTHETIC_DIAGNOSTIC\n",
            False,
            False,
        )
    )
    candidate = _candidate(tmp_path, api, evidence)
    result = candidate.run()

    assert result.exit_code == 0 and result.cleanup_verified
    assert result.reason is None
    assert len(api.calls) == 2
    assert "secure_private_directory" in api.calls[0]
    assert api.calls[1]["executable"] != candidate.python
    assert not Path(api.calls[1]["scratch"]).exists()
    assert [name for name, _ in evidence.events] == ["started", "terminal"]
    assert evidence.events[-1][1]["outcome"] == "SUCCEEDED"


def test_harness_requires_explicit_synthetic_authorization(tmp_path: Path) -> None:
    runtime = tmp_path / "rt"
    runtime.mkdir()
    python = runtime / "python.exe"
    python.write_bytes(b"pinned")
    with pytest.raises(NativeCandidateError, match="authorization_required"):
        AppContainerSyntheticHarness(
            python=python,
            python_sha256=hashlib.sha256(python.read_bytes()).hexdigest(),
            runtime_root=runtime,
            scratch_root=tmp_path / "scratch",
            evidence=FakeEvidence(),  # type: ignore[arg-type]
            authorization=SyntheticHarnessAuthorization(False),
            api=FakeNativeApi((0, b"", b"", False, False)),  # type: ignore[arg-type]
        )


def test_hash_mismatch_and_stale_run_block_before_native_calls(tmp_path: Path) -> None:
    runtime = tmp_path / "rt"
    runtime.mkdir()
    python = runtime / "python.exe"
    python.write_bytes(b"pinned")
    with pytest.raises(NativeCandidateError, match="digest_mismatch"):
        AppContainerSyntheticHarness(
            python=python,
            python_sha256="0" * 64,
            runtime_root=runtime,
            scratch_root=tmp_path / "scratch",
            evidence=FakeEvidence(),  # type: ignore[arg-type]
            authorization=SyntheticHarnessAuthorization(True),
            api=FakeNativeApi((0, b"", b"", False, False)),  # type: ignore[arg-type]
        )

    evidence = FakeEvidence(unresolved=True)
    api = FakeNativeApi((0, b"", b"", False, False))
    candidate = _candidate(tmp_path, api, evidence)
    with pytest.raises(NativeCandidateError, match="prior_native_cleanup_unresolved"):
        candidate.run()
    assert not api.calls


def test_timeout_or_output_overflow_is_not_a_pass(tmp_path: Path) -> None:
    for result_tuple, expected in [
        ((None, b"", b"", True, False), "TIMED_OUT"),
        ((None, b"partial", b"", False, True), "FAILED"),
    ]:
        case = tmp_path / expected
        case.mkdir()
        evidence = FakeEvidence()
        candidate = _candidate(case, FakeNativeApi(result_tuple), evidence)
        result = candidate.run()
        assert result.cleanup_verified
        assert evidence.events[-1][1]["outcome"] == expected
        assert result.reason in {"deadline_exceeded", "output_limit_exceeded"}
