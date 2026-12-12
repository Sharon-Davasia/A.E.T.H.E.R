"""P5-B01 — strict runtime identity validation against real native output.

The owner-side native llama.cpp probe produced::

    EXECUTABLE_IDENTITY=PASS
    EXPECTED_VERSION=b13071
    EXPECTED_BUILD_ID=b13071
    VERSION_EXIT_CODE=0
    STDOUT=""
    STDERR="version: 1.1.1-dev (build 13071, commit 309dc3403)\\nbuilt with Clang 22.1.8 for Windows x86_64\\n"

while provisioning recorded the release tag ``b13071``.  These tests pin the
strict parsing and the exact release-tag/build-number equivalence, and prove
that wrong-build, longer-number, malformed, contradictory, nonzero-exit and
hash-mismatch inputs are all refused before any child process is created.
"""

from __future__ import annotations

import hashlib

import pytest

from aether.core.contracts.model import ModelManifest
from aether.model_runtime.supervisor import (
    IdentityError,
    LlamaCppSupervisor,
    SupervisorError,
    parse_llama_identity,
)

#: The EXACT native output observed on the owner's Windows hardware.
NATIVE_VERSION_OUTPUT = (
    "version: 1.1.1-dev (build 13071, commit 309dc3403)\n"
    "built with Clang 22.1.8 for Windows x86_64\n"
)


class FakeProcess:
    pid = 4242
    returncode = None
    terminated = False
    killed = False

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        self.killed = True

    async def wait(self) -> int:
        return 0


def _manifest(tmp_path, *, version: str, build_id: str, commit: str | None = None):
    asset = b"not-a-real-model"
    root = tmp_path / "models"
    model_dir = root / "fixture"
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "fixture.gguf").write_bytes(asset)
    executable = tmp_path / "llama-server.exe"
    executable.write_bytes(b"synthetic executable marker")
    runtime = {
        "version": version,
        "build_id": build_id,
        "executable_sha256": hashlib.sha256(b"synthetic executable marker").hexdigest(),
    }
    if commit is not None:
        runtime["commit"] = commit
    manifest = ModelManifest(
        model_id="synthetic",
        publisher="test",
        source_repository="test-source",
        source_revision="a" * 40,
        conversion_repository="test-conversion",
        conversion_revision="b" * 40,
        architecture="synthetic",
        quantisation="Q4_K_M",
        files=[
            {
                "filename": "fixture.gguf",
                "size_bytes": len(asset),
                "sha256": hashlib.sha256(asset).hexdigest(),
            }
        ],
        license="TEST",
        local_install_path="fixture",
        context_length=4096,
        chat_template="fixture",
        runtime=runtime,
        text_generation=True,
    )
    return root, executable, manifest


def _supervisor(tmp_path, probe, *, version="b13071", build_id="b13071", commit=None):
    root, executable, manifest = _manifest(
        tmp_path, version=version, build_id=build_id, commit=commit
    )
    launches: list[int] = []

    async def launch(*args, **kwargs):
        launches.append(1)
        return FakeProcess()

    supervisor = LlamaCppSupervisor(
        executable=executable,
        manifest=manifest,
        model_root=root,
        process_launcher=launch,
        version_probe=probe,
    )
    return supervisor, lambda: len(launches)


# --------------------------------------------------------------------------
# Strict parsing of the exact native output.
# --------------------------------------------------------------------------


def test_native_output_parses_to_expected_identity():
    identity = parse_llama_identity(NATIVE_VERSION_OUTPUT)
    assert identity.semantic_version == "1.1.1-dev"
    assert identity.build_number == "13071"
    assert identity.commit == "309dc3403"


def test_release_tag_build_number_equivalence_is_exact():
    identity = parse_llama_identity(NATIVE_VERSION_OUTPUT)
    # The exact release-tag/build-number equivalence.
    assert identity.matches("b13071") is True
    assert identity.matches("13071") is True
    assert identity.matches("1.1.1-dev") is True
    # Never arbitrary numeric substrings or longer numbers.
    assert identity.matches("1307") is False
    assert identity.matches("3071") is False
    assert identity.matches("130710") is False
    assert identity.matches("b130710") is False
    assert identity.matches("b1307") is False
    assert identity.matches("B13071") is False


def test_legacy_main_build_line_supported():
    identity = parse_llama_identity("main: build = 13071 (b13071)\nmain: built with cc\n")
    assert identity.build_number == "13071"
    assert identity.matches("b13071") and identity.matches("13071")


def test_legacy_version_tag_line_supported():
    identity = parse_llama_identity("version: 3246 (b3246)\n")
    assert identity.build_number == "3246"
    assert identity.matches("b3246") and identity.matches("3246")


def test_semver_without_commit_supported():
    identity = parse_llama_identity("version: 1.0.0 (build 999)\n")
    assert identity.semantic_version == "1.0.0"
    assert identity.build_number == "999"
    assert identity.commit is None


# --------------------------------------------------------------------------
# Refusals: malformed, contradictory, unsupported.
# --------------------------------------------------------------------------


def test_malformed_identity_output_is_refused():
    with pytest.raises(IdentityError) as exc:
        parse_llama_identity("version: ??? (build abc)\n")
    assert exc.value.reason == "runtime_identity_malformed"


def test_unsupported_identity_output_is_refused():
    with pytest.raises(IdentityError) as exc:
        parse_llama_identity("some unrelated banner\n")
    assert exc.value.reason == "runtime_identity_unsupported"


def test_contradictory_tag_and_build_are_refused():
    with pytest.raises(IdentityError) as exc:
        parse_llama_identity("main: build = 13072 (b13071)\n")
    assert exc.value.reason == "runtime_identity_contradictory"


def test_malformed_identity_line_after_a_valid_identity_is_refused():
    # Review P1-2 case 1: the valid native identity followed by
    # `version: invalid` must REFUSE - a malformed identity-bearing line is
    # never ignorable noise after a well-formed identity.
    with pytest.raises(IdentityError) as excinfo:
        parse_llama_identity(
            "version: 1.1.1-dev (build 13071, commit 309dc3403)\nversion: invalid\n"
        )
    assert excinfo.value.reason == "runtime_identity_malformed"
    with pytest.raises(IdentityError) as excinfo:
        parse_llama_identity("main: build = 13071 (b13071)\nmain: build = nonsense\n")
    assert excinfo.value.reason == "runtime_identity_malformed"
    # Ordinary non-identity runtime noise stays ignorable (preserved contract).
    identity = parse_llama_identity(
        "version: 1.1.1-dev (build 13071, commit 309dc3403)\n"
        "built with Clang 22.1.8 for Windows x86_64\n"
    )
    assert identity.build_number == "13071"


def test_over_limit_output_is_rejected_not_silently_truncated():
    # Review P1-2 case 2: a valid identity followed by enough padding to
    # exceed the identity-output limit and then a CONTRADICTORY build
    # identity must REFUSE.  The parser must never accept the truncated
    # prefix and ignore the contradiction beyond the limit.
    padding = "\n" + ("x" * 120)
    body = (
        "version: 1.1.1-dev (build 13071, commit 309dc3403)"
        + padding * 60
        + "\nversion: 1.1.1-dev (build 99999, commit 309dc3403)\n"
    )
    assert len(body) > 4096
    with pytest.raises(IdentityError) as excinfo:
        parse_llama_identity(body)
    assert excinfo.value.reason == "runtime_identity_malformed"
    # Even a VALID identity beyond the limit is refused (no partial accept).
    with pytest.raises(IdentityError) as excinfo:
        parse_llama_identity(
            ("noise line " * 480) + "\nversion: 1.1.1-dev (build 13071, commit 309dc3403)\n"
        )
    assert excinfo.value.reason == "runtime_identity_malformed"
    # The limit applies to the whole identity output (stdout + stderr).
    exact = "version: 1.1.1-dev (build 13071, commit 309dc3403)\n"
    assert parse_llama_identity(exact).build_number == "13071"
    with pytest.raises(IdentityError):
        parse_llama_identity(exact + ("y" * (4097 - len(exact))))


def test_contradictory_duplicate_identity_lines_are_refused():
    output = NATIVE_VERSION_OUTPUT + "version: 1.1.1-dev (build 13072, commit 309dc3403)\n"
    with pytest.raises(IdentityError) as exc:
        parse_llama_identity(output)
    assert exc.value.reason == "runtime_identity_contradictory"


def test_supported_without_commit_prefix_never_substring_matches():
    identity = parse_llama_identity("version: 1.1.1-dev (build 13071)\n")
    assert identity.matches("09dc3403") is False
    assert identity.commit is None


# --------------------------------------------------------------------------
# Supervisor integration: refusals before any child process exists.
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_exact_native_output_verifies_against_b_tag_manifest(tmp_path):

    def probe(_exe):
        return 0, NATIVE_VERSION_OUTPUT

    supervisor, count = _supervisor(tmp_path, probe)
    # The owner's approved manifest pins the release tag on both fields.
    supervisor._verify_runtime()  # must not refuse the exact native output
    assert count() == 0  # verification creates no child process


@pytest.mark.asyncio
async def test_wrong_build_is_refused(tmp_path):
    supervisor, count = _supervisor(
        tmp_path, lambda _e: (0, "version: 1.1.1-dev (build 13072, commit 309dc3403)\n"),
        version="b13071",
        build_id="b13071",
    )
    with pytest.raises(SupervisorError, match=r"runtime_version_mismatch|runtime_build_mismatch"):
        await supervisor.start()
    assert count() == 0


@pytest.mark.asyncio
async def test_longer_build_number_never_matches(tmp_path):
    supervisor, count = _supervisor(
        tmp_path, lambda _e: (0, "version: 1.1.1-dev (build 130710, commit 309dc3403)\n"),
    )
    with pytest.raises(SupervisorError, match=r"runtime_version_mismatch|runtime_build_mismatch"):
        await supervisor.start()
    assert count() == 0


@pytest.mark.asyncio
async def test_malformed_output_is_refused_before_launch(tmp_path):
    supervisor, count = _supervisor(tmp_path, lambda _e: (0, "version: broken!\n"))
    with pytest.raises(SupervisorError, match="runtime_identity_malformed"):
        await supervisor.start()
    assert count() == 0


@pytest.mark.asyncio
async def test_contradictory_identity_is_refused_before_launch(tmp_path):
    supervisor, count = _supervisor(
        tmp_path, lambda _e: (0, "main: build = 13072 (b13071)\n")
    )
    with pytest.raises(SupervisorError, match="runtime_identity_contradictory"):
        await supervisor.start()
    assert count() == 0


@pytest.mark.asyncio
async def test_unsupported_output_is_refused_before_launch(tmp_path):
    supervisor, count = _supervisor(tmp_path, lambda _e: (0, "banner only\n"))
    with pytest.raises(SupervisorError, match="runtime_identity_unsupported"):
        await supervisor.start()
    assert count() == 0


@pytest.mark.asyncio
async def test_nonzero_probe_exit_is_refused(tmp_path):
    supervisor, count = _supervisor(tmp_path, lambda _e: (1, NATIVE_VERSION_OUTPUT))
    with pytest.raises(SupervisorError, match="runtime_version_mismatch"):
        await supervisor.start()
    assert count() == 0


@pytest.mark.asyncio
async def test_hash_mismatch_is_refused_before_identity_check(tmp_path):
    root, executable, manifest = _manifest(
        tmp_path, version="b13071", build_id="b13071"
    )
    executable.write_bytes(b"tampered runtime executable")

    async def launch(*args, **kwargs):
        raise AssertionError("must not launch")

    supervisor = LlamaCppSupervisor(
        executable=executable,
        manifest=manifest,
        model_root=root,
        process_launcher=launch,
        version_probe=lambda _e: (0, NATIVE_VERSION_OUTPUT),
    )
    with pytest.raises(SupervisorError, match="model_or_runtime_integrity_failed"):
        await supervisor.start()


@pytest.mark.asyncio
async def test_manifest_commit_pin_is_validated_when_specified(tmp_path):
    ok, _ = _supervisor(
        tmp_path, lambda _e: (0, NATIVE_VERSION_OUTPUT), commit="309dc3403"
    )
    ok._verify_runtime()
    bad, _ = _supervisor(
        tmp_path, lambda _e: (0, NATIVE_VERSION_OUTPUT), commit="309dc3404"
    )
    with pytest.raises(SupervisorError, match="runtime_commit_mismatch"):
        bad._verify_runtime()


@pytest.mark.asyncio
async def test_semver_manifest_format_still_supported(tmp_path):
    supervisor, _count = _supervisor(
        tmp_path,
        lambda _e: (0, NATIVE_VERSION_OUTPUT),
        version="1.1.1-dev",
        build_id="13071",
    )
    supervisor._verify_runtime()


@pytest.mark.asyncio
async def test_build_number_manifest_format_still_supported(tmp_path):
    supervisor, _count = _supervisor(
        tmp_path,
        lambda _e: (0, NATIVE_VERSION_OUTPUT),
        version="13071",
        build_id="13071",
    )
    supervisor._verify_runtime()
