"""Linux-safe tests of the synthetic AppContainer candidate with a fake API.

These tests exercise staging, fixed-payload gating and lifecycle decisions only.
They do not exercise any Windows security API or establish isolation.
"""

from __future__ import annotations

import hashlib
import inspect
import os
from pathlib import Path

import pytest

import aether.coding.windows_appcontainer as candidate_module
from aether.coding.windows_appcontainer import (
    AppContainerSyntheticHarness,
    NativeCandidateError,
    RuntimeManifestEntry,
    SyntheticHarnessAuthorization,
    TrustedRuntimeManifest,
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

    def record_profile_identity(self, **event: object) -> None:
        self.events.append(("profile_created", event))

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
        record_profile_identity = kwargs.get("record_profile_identity")
        if callable(record_profile_identity):
            record_profile_identity("S-1-15-2-1234567890")
        return self.result


@pytest.fixture(autouse=True)
def candidate_test_pin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(candidate_module, "CANDIDATE_RUNTIME_MANIFEST_SHA256", "a" * 64)


def _runtime_manifest(runtime: Path) -> TrustedRuntimeManifest:
    files = {
        "python.exe": (b"synthetic pinned executable placeholder", "interpreter"),
        "python312.dll": (b"synthetic pinned DLL", "dll"),
        "python312.zip": (b"synthetic pinned library", "library"),
        "pyvenv.cfg": (b"include-system-site-packages = false\n", "startup_config"),
    }
    entries = []
    for name, (content, role) in files.items():
        (runtime / name).write_bytes(content)
        entries.append(
            RuntimeManifestEntry(name, hashlib.sha256(content).hexdigest(), len(content), role)
        )
    return TrustedRuntimeManifest("a" * 64, "python.exe", tuple(entries))


def _private_scratch_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Return the scratch root the production harness will accept here.

    On Windows the harness refuses any scratch root outside the canonical
    ``<LOCALAPPDATA>\\AETHER\\coding-runner-candidate`` layout, and that refusal
    is a deliberate containment boundary: candidate scratch data must never be
    created in a shared or caller-chosen location. The fixture therefore
    supplies a disposable synthetic ``LOCALAPPDATA`` inside ``tmp_path`` and the
    matching canonical child beneath it, so the restriction is *satisfied*
    rather than disabled. The real user profile is never touched and no Windows
    security API is involved.

    On POSIX there is no such restriction, so the plain private directory is
    used. Both branches stay inside the pytest temporary directory.
    """
    if os.name == "nt":
        synthetic = tmp_path / "local-app-data"
        synthetic.mkdir(exist_ok=True)
        monkeypatch.setenv("LOCALAPPDATA", str(synthetic))
        return synthetic / "AETHER" / "coding-runner-candidate"
    return tmp_path / "scratch"


def _candidate(
    tmp_path: Path,
    api: FakeNativeApi,
    evidence: FakeEvidence,
    *,
    authorized: bool = True,
    monkeypatch: pytest.MonkeyPatch,
) -> AppContainerSyntheticHarness:
    runtime = tmp_path / "pinned-runtime"
    runtime.mkdir()
    python = runtime / "python.exe"
    manifest = _runtime_manifest(runtime)
    return AppContainerSyntheticHarness(
        python=python,
        python_sha256=hashlib.sha256(python.read_bytes()).hexdigest(),
        runtime_root=runtime,
        scratch_root=_private_scratch_root(tmp_path, monkeypatch),
        runtime_manifest=manifest,
        evidence=evidence,  # type: ignore[arg-type]
        authorization=SyntheticHarnessAuthorization(authorized),
        api=api,  # type: ignore[arg-type]
    )


def test_mocked_fixed_harness_stages_pinned_runtime_and_records_terminal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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
    candidate = _candidate(tmp_path, api, evidence, monkeypatch=monkeypatch)
    result = candidate.run()

    assert result.exit_code == 0 and result.cleanup_verified
    assert result.reason is None
    assert len(api.calls) == 2
    assert "secure_private_directory" in api.calls[0]
    assert api.calls[1]["executable"] != candidate.python
    assert not Path(api.calls[1]["scratch"]).exists()
    assert [name for name, _ in evidence.events] == ["started", "profile_created", "terminal"]
    assert evidence.events[-1][1]["outcome"] == "SUCCEEDED"
    assert result.success


def test_harness_requires_explicit_synthetic_authorization(tmp_path: Path) -> None:
    runtime = tmp_path / "rt"
    runtime.mkdir()
    python = runtime / "python.exe"
    manifest = _runtime_manifest(runtime)
    with pytest.raises(NativeCandidateError, match="authorization_required"):
        AppContainerSyntheticHarness(
            python=python,
            python_sha256=hashlib.sha256(python.read_bytes()).hexdigest(),
            runtime_root=runtime,
            scratch_root=tmp_path / "scratch",
            runtime_manifest=manifest,
            evidence=FakeEvidence(),  # type: ignore[arg-type]
            authorization=SyntheticHarnessAuthorization(False),
            api=FakeNativeApi((0, b"", b"", False, False)),  # type: ignore[arg-type]
        )


def test_scratch_root_guard_is_wired_into_the_constructor() -> None:
    """Structural guard that runs on every host.

    ``test_scratch_root_outside_private_app_data_is_refused`` can only execute
    on Windows, so on a Linux host nothing would notice if the containment
    check were deleted outright. This test reads the constructor source and
    asserts the comparison and its refusal are still present, so removing or
    bypassing the restriction fails here even where it cannot run. It is a
    presence check, not a behavioural proof: the behavioural proof is the
    Windows-only test above, and neither substitutes for the other.
    """
    source = inspect.getsource(AppContainerSyntheticHarness.__init__)
    assert "coding-runner-candidate" in source, (
        "the canonical private scratch layout is no longer referenced; the "
        "containment boundary may have been removed"
    )
    assert "scratch_root_outside_private_app_data" in source, (
        "the refusal code for a non-canonical scratch root is gone"
    )
    # Guard against a condition that can never fire, e.g. `if False and ...`.
    guard = [
        line.strip()
        for line in source.splitlines()
        if "scratch_root.resolve()" in line and "expected_scratch" in line
    ]
    assert guard, "the scratch root is no longer compared against the canonical layout"
    assert not any("if False" in line for line in guard), (
        "the scratch root comparison is short-circuited and can never refuse"
    )


def test_scratch_root_outside_private_app_data_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The containment boundary must reject a caller-chosen scratch location.

    This is the negative half of ``_private_scratch_root``: the fixtures moved
    to the canonical layout, so this test exists to prove the restriction was
    *not* thereby removed. On Windows any directory other than the canonical
    ``<LOCALAPPDATA>\\AETHER\\coding-runner-candidate`` must be refused even
    when it is absolute, exists and is private. On POSIX there is no such
    restriction and nothing to assert.
    """
    if os.name != "nt":
        pytest.skip("scratch-root containment is enforced on Windows only")
    synthetic = tmp_path / "local-app-data"
    synthetic.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(synthetic))
    runtime = tmp_path / "rt"
    runtime.mkdir()
    python = runtime / "python.exe"
    manifest = _runtime_manifest(runtime)

    for rejected in (tmp_path / "scratch", synthetic / "AETHER" / "elsewhere"):
        with pytest.raises(
            NativeCandidateError, match="scratch_root_outside_private_app_data"
        ):
            AppContainerSyntheticHarness(
                python=python,
                python_sha256=hashlib.sha256(python.read_bytes()).hexdigest(),
                runtime_root=runtime,
                scratch_root=rejected,
                runtime_manifest=manifest,
                evidence=FakeEvidence(),  # type: ignore[arg-type]
                authorization=SyntheticHarnessAuthorization(True),
                api=FakeNativeApi((0, b"", b"", False, False)),  # type: ignore[arg-type]
            )


def test_hash_mismatch_and_stale_run_block_before_native_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = tmp_path / "rt"
    runtime.mkdir()
    python = runtime / "python.exe"
    manifest = _runtime_manifest(runtime)
    with pytest.raises(NativeCandidateError, match="digest_mismatch"):
        AppContainerSyntheticHarness(
            python=python,
            python_sha256="0" * 64,
            runtime_root=runtime,
            scratch_root=_private_scratch_root(tmp_path, monkeypatch),
            runtime_manifest=manifest,
            evidence=FakeEvidence(),  # type: ignore[arg-type]
            authorization=SyntheticHarnessAuthorization(True),
            api=FakeNativeApi((0, b"", b"", False, False)),  # type: ignore[arg-type]
        )

    evidence = FakeEvidence(unresolved=True)
    api = FakeNativeApi((0, b"", b"", False, False))
    candidate = _candidate(tmp_path, api, evidence, monkeypatch=monkeypatch)
    with pytest.raises(NativeCandidateError, match="prior_native_cleanup_unresolved"):
        candidate.run()
    assert not api.calls


def test_timeout_or_output_overflow_is_not_a_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for result_tuple, expected in [
        ((None, b"", b"", True, False), "TIMED_OUT"),
        ((None, b"partial", b"", False, True), "FAILED"),
    ]:
        case = tmp_path / expected
        case.mkdir()
        evidence = FakeEvidence()
        candidate = _candidate(case, FakeNativeApi(result_tuple), evidence, monkeypatch=monkeypatch)
        result = candidate.run()
        assert result.cleanup_verified
        assert evidence.events[-1][1]["outcome"] == expected
        assert result.reason in {"deadline_exceeded", "output_limit_exceeded"}


def test_zero_exit_with_wrong_fixed_output_is_not_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    evidence = FakeEvidence()
    api = FakeNativeApi(
        (0, b"wrong\n", b"AETHER_APPContainer_SYNTHETIC_DIAGNOSTIC\n", False, False)
    )
    result = _candidate(tmp_path, api, evidence, monkeypatch=monkeypatch).run()

    assert result.exit_code == 0
    assert result.cleanup_verified
    assert result.reason == "fixed_payload_result_mismatch"
    assert not result.success
    assert evidence.events[-1][1]["outcome"] == "FAILED"


def test_cleanup_uncertainty_blocks_success_even_with_exact_zero_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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
    candidate = _candidate(tmp_path, api, evidence, monkeypatch=monkeypatch)

    def uncertain_cleanup(path: Path) -> None:
        raise OSError("synthetic cleanup uncertainty")

    monkeypatch.setattr(candidate_module, "_safe_remove_tree", uncertain_cleanup)
    result = candidate.run()

    assert result.exit_code == 0
    assert not result.cleanup_verified
    assert not result.success
    assert evidence.events[-1][1]["outcome"] == "CLEANUP_UNCERTAIN"


def test_runtime_manifest_must_cover_every_runtime_file(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    manifest = _runtime_manifest(runtime)
    (runtime / "unlisted.dll").write_bytes(b"not pinned")
    with pytest.raises(NativeCandidateError, match="manifest_file_set_mismatch"):
        manifest.verify_tree(runtime)


def test_security_capabilities_and_attribute_buffers_live_until_list_deletion() -> None:
    import ctypes

    from aether.coding.windows_appcontainer import (
        _SECURITY_CAPABILITIES,
        PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
        PROC_THREAD_ATTRIBUTE_JOB_LIST,
        PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
        _WindowsApi,
    )

    class Kernel:
        def __init__(self) -> None:
            self.attributes: list[int] = []
            self.capability_pointer: int | None = None

        def InitializeProcThreadAttributeList(self, pointer, count, flags, size):
            if not pointer:
                size._obj.value = 512
                return 0
            assert count == 3
            return 1

        def UpdateProcThreadAttribute(self, pointer, flags, attribute, value, size, *_):
            self.attributes.append(attribute)
            if attribute == PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES:
                capabilities = ctypes.cast(value, ctypes.POINTER(_SECURITY_CAPABILITIES)).contents
                assert capabilities.CapabilityCount == 0
                self.capability_pointer = ctypes.addressof(capabilities)
            return 1

        def DeleteProcThreadAttributeList(self, pointer):
            return None

    api = object.__new__(_WindowsApi)
    api.kernel = Kernel()
    api._startup_attribute_storage = ()
    storage, attribute_list = api._create_attribute_list(
        ctypes.c_void_p(123), (ctypes.c_void_p(1), ctypes.c_void_p(2)), ctypes.c_void_p(3)
    )

    assert storage is not None and attribute_list
    assert api.kernel.attributes == [
        PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
        PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
        PROC_THREAD_ATTRIBUTE_JOB_LIST,
    ]
    assert len(api._startup_attribute_storage) == 3
    assert isinstance(api._startup_attribute_storage[0], _SECURITY_CAPABILITIES)
    assert ctypes.addressof(api._startup_attribute_storage[0]) == api.kernel.capability_pointer


def test_profile_sid_is_released_with_freesid_not_localfree() -> None:
    import ctypes

    from aether.coding.windows_appcontainer import _WindowsApi

    class Advapi:
        def __init__(self) -> None:
            self.freed: list[int] = []
            self.local_freed: list[int] = []

        def FreeSid(self, sid):
            self.freed.append(ctypes.cast(sid, ctypes.c_void_p).value or 0)
            return None

        def LocalFree(self, sid):
            self.local_freed.append(ctypes.cast(sid, ctypes.c_void_p).value or 0)
            return None

    api = object.__new__(_WindowsApi)
    api.advapi = Advapi()
    sid = ctypes.c_void_p(0x1234)

    api._free_profile_sid(sid)

    assert api.advapi.freed == [0x1234]
    assert api.advapi.local_freed == []


def test_cli_success_predicate_requires_terminal_success_exact_output_and_cleanup() -> None:
    from aether.coding.windows_appcontainer import NativeHarnessResult

    common = {
        "run_id": "r" * 32,
        "exit_code": 0,
        "stdout": b"AETHER_APPContainer_SYNTHETIC_OK\n",
        "stderr": b"AETHER_APPContainer_SYNTHETIC_DIAGNOSTIC\n",
        "timed_out": False,
        "output_limit_hit": False,
        "cleanup_verified": True,
        "duration_ms": 1,
        "reason": None,
        "outcome": "SUCCEEDED",
    }
    assert NativeHarnessResult(**common).success
    for mutation in (
        {"stdout": b"incorrect"},
        {"stderr": b"incorrect"},
        {"timed_out": True},
        {"output_limit_hit": True},
        {"cleanup_verified": False},
        {"outcome": "FAILED"},
        {"reason": "fixed_payload_result_mismatch"},
    ):
        assert not NativeHarnessResult(**(common | mutation)).success


def test_trusted_manifest_pin_covers_every_file_and_startup_component(tmp_path: Path) -> None:
    import json

    runtime = tmp_path / "runtime"
    runtime.mkdir()
    manifest = _runtime_manifest(runtime)
    document = {
        "schema": "aether.candidate-runtime.v1",
        "candidate_id": "wp03-appcontainer-fixed-synthetic-v1",
        "entrypoint": manifest.entrypoint,
        "files": [
            {
                "path": entry.path,
                "sha256": entry.sha256,
                "size": entry.size,
                "role": entry.role,
            }
            for entry in manifest.entries
        ],
    }
    manifest_path = tmp_path / "runtime-manifest.json"
    raw = json.dumps(document, separators=(",", ":")).encode()
    manifest_path.write_bytes(raw)
    pin = hashlib.sha256(raw).hexdigest()

    loaded = candidate_module.TrustedRuntimeManifest.load(
        runtime_root=runtime, manifest_path=manifest_path, expected_sha256=pin
    )

    assert loaded.digest == pin
    assert loaded.entrypoint == "python.exe"
    assert {entry.role for entry in loaded.entries} == {
        "interpreter",
        "dll",
        "library",
        "startup_config",
    }
    with pytest.raises(NativeCandidateError, match="runtime_manifest_pin_mismatch"):
        candidate_module.TrustedRuntimeManifest.load(
            runtime_root=runtime,
            manifest_path=manifest_path,
            expected_sha256="0" * 64,
        )


def test_candidate_evidence_is_dedicated_append_only_and_blocks_uncertain_runs(
    tmp_path: Path,
) -> None:
    import sqlite3
    from datetime import UTC, datetime

    from aether.coding.windows_appcontainer import DedicatedHarnessEvidence

    database = tmp_path / "candidate" / "evidence.sqlite3"
    database.parent.mkdir()
    evidence = DedicatedHarnessEvidence(database)
    common: dict[str, object] = {
        "run_id": "f" * 32,
        "candidate_id": "wp03-appcontainer-fixed-synthetic-v1",
        "python_sha256": "1" * 64,
        "runtime_root": tmp_path / "runtime",
        "runtime_manifest_sha256": "2" * 64,
        "profile_name": "AetherSynthetic-fixture",
        "job_name": "AetherCandidateJob-fixture",
        "scratch_path": tmp_path / "candidate" / "run",
    }
    now = datetime.now(UTC)
    evidence.begin(started_at=now, **common)
    assert evidence.unresolved()
    evidence.record_profile_identity(profile_sid="S-1-15-2-1234567890", recorded_at=now, **common)
    evidence.finish(
        finished_at=now,
        outcome="CLEANUP_UNCERTAIN",
        output_sha256=None,
        cleanup_verified=False,
        detail="native cleanup could not be proven",
        **common,
    )
    assert evidence.unresolved()
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        evidence._connection.execute("DELETE FROM events")
    evidence.close()
    assert database.exists()


def test_job_cpu_limit_uses_process_time_flag_separate_from_wall_clock() -> None:
    import ctypes

    from aether.coding.windows_appcontainer import (
        _JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_PROCESS_TIME,
        _WindowsApi,
    )

    class Kernel:
        captured: _JOBOBJECT_EXTENDED_LIMIT_INFORMATION | None = None

        def SetInformationJobObject(self, job, info_class, pointer, size):
            self.captured = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION.from_buffer_copy(
                ctypes.string_at(pointer, size)
            )
            return 1

    api = object.__new__(_WindowsApi)
    api.kernel = Kernel()
    api._set_job_limits(ctypes.c_void_p(1), cpu_time_seconds=3)

    limits = api.kernel.captured
    assert limits is not None
    assert limits.BasicLimitInformation.PerProcessUserTimeLimit == 30_000_000
    assert limits.BasicLimitInformation.LimitFlags & JOB_OBJECT_LIMIT_PROCESS_TIME
    assert limits.BasicLimitInformation.ActiveProcessLimit == 8


def test_cleanup_path_security_error_preserves_terminal_uncertain_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    evidence = FakeEvidence()
    api = FakeNativeApi(
        (
            0,
            b"AETHER_APPContainer_SYNTHETIC_OK\\n",
            b"AETHER_APPContainer_SYNTHETIC_DIAGNOSTIC\\n",
            False,
            False,
        )
    )
    candidate = _candidate(tmp_path, api, evidence, monkeypatch=monkeypatch)

    def deny_cleanup(_path: Path) -> None:
        raise NativeCandidateError("cleanup_reparse_point_detected")

    monkeypatch.setattr(candidate_module, "_safe_remove_tree", deny_cleanup)
    result = candidate.run()

    assert result.outcome == "CLEANUP_UNCERTAIN"
    assert not result.cleanup_verified
    assert evidence.events[-1][0] == "terminal"
    assert evidence.events[-1][1]["outcome"] == "CLEANUP_UNCERTAIN"
    assert evidence.events[-1][1]["detail"] == "cleanup_reparse_point_detected"
    assert evidence.is_unresolved


def test_candidate_evidence_started_event_is_atomic_single_owner_reservation(
    tmp_path: Path,
) -> None:
    from datetime import UTC, datetime

    from aether.coding.windows_appcontainer import DedicatedHarnessEvidence

    database = tmp_path / "candidate" / "evidence.sqlite3"
    database.parent.mkdir()
    first = DedicatedHarnessEvidence(database)
    second = DedicatedHarnessEvidence(database)
    event = {
        "run_id": "a" * 32,
        "candidate_id": "candidate",
        "python_sha256": "b" * 64,
        "runtime_root": tmp_path / "runtime",
        "runtime_manifest_sha256": "c" * 64,
        "profile_name": "profile-a",
        "job_name": "job-a",
        "scratch_path": tmp_path / "scratch-a",
    }
    first.begin(started_at=datetime.now(UTC), **event)
    with pytest.raises(NativeCandidateError, match="prior_native_cleanup_unresolved"):
        second.begin(
            started_at=datetime.now(UTC),
            **{**event, "run_id": "d" * 32, "profile_name": "profile-b", "job_name": "job-b"},
        )
    first.finish(
        finished_at=datetime.now(UTC),
        outcome="CLEANUP_UNCERTAIN",
        output_sha256=None,
        cleanup_verified=False,
        detail="synthetic uncertain cleanup",
        **event,
    )
    with pytest.raises(NativeCandidateError, match="prior_native_cleanup_unresolved"):
        second.begin(
            started_at=datetime.now(UTC),
            **{**event, "run_id": "e" * 32, "profile_name": "profile-c", "job_name": "job-c"},
        )
    first.close()
    second.close()


def test_native_manifest_launch_remains_unavailable_until_candidate_pin_is_reviewed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    manifest = _runtime_manifest(runtime)
    python = runtime / "python.exe"
    api = FakeNativeApi((0, b"", b"", False, False))
    monkeypatch.setattr(candidate_module, "CANDIDATE_RUNTIME_MANIFEST_SHA256", None)

    with pytest.raises(NativeCandidateError, match="trusted_runtime_manifest_pin_unconfigured"):
        AppContainerSyntheticHarness(
            python=python,
            python_sha256=hashlib.sha256(python.read_bytes()).hexdigest(),
            runtime_root=runtime,
            scratch_root=_private_scratch_root(tmp_path, monkeypatch),
            runtime_manifest=manifest,
            evidence=FakeEvidence(),  # type: ignore[arg-type]
            authorization=SyntheticHarnessAuthorization(True),
            api=api,  # type: ignore[arg-type]
        )
    assert not api.calls
