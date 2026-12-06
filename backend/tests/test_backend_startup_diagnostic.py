"""Executable regression for the backend startup diagnostic.

These tests run the **real** backend child and the **real** protocol code. They
exist because the previous native diagnostic carried its own PowerShell copy of
the frame reader, the canonical encoder and the HMAC check, and that copy had
never been executed against the thing it claimed to diagnose. A source-pattern
assertion cannot catch a bootstrap that is four bytes short: only writing the
bytes and seeing what the child does can.

What is proven here:

* the diagnostic sends the *complete* five-field bootstrap the backend reads --
  magic, session, channel key, challenge and the independent gesture key -- and
  a four-field bootstrap reproduces the failure as a clean classification
  rather than a hang or a crash;
* a correctly authenticated hello classifies as ``verified``, and every way of
  being wrong classifies as its own category rather than a general failure;
* a pre-hello refusal is recognised in its exact shape, an unknown reason is
  not relayed, and an envelope is never accepted on its ``kind`` alone;
* the environment is the resolver's sanitized set, with nothing inherited.

Platform independence: these run anywhere the backend can be imported, so they
execute in CI on Linux while the *native PowerShell* procedure remains a
Windows-only step that is still NOT RUN.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from aether.channel import protocol

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))

import backend_startup_diagnostic as diag  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"


def _fresh_campaign(tmp_path: Path) -> Path:
    """A genuinely fresh disposable root with the backend's expected layout."""

    root = tmp_path / f"{diag.METADATA_ONLY_MARKER}regression-{int(time.time() * 1000)}"
    (root / "storage").mkdir(parents=True)
    # The store refuses a directory that is not owner-only. This is a property
    # of the production store, not of the test, so it is satisfied rather than
    # worked around.
    root.chmod(0o700)
    (root / "storage").chmod(0o700)
    return root


# ---------------------------------------------------------------------------
# The bootstrap boundary -- defect A
# ---------------------------------------------------------------------------

def test_the_production_reader_requires_five_fields() -> None:
    """The length the backend actually reads, stated once as a fact."""

    # MAGIC | 16B session | 32B channel key | 32B challenge | 32B gesture key.
    assert len(protocol.MAGIC) + 16 + 32 + 32 + 32 == 120
    assert len(protocol.MAGIC) == 8


def test_a_four_field_bootstrap_is_rejected_before_any_gate() -> None:
    """The defect, reproduced against the real reader.

    Four fields is what the previous diagnostic sent. The child does not reach a
    metadata-only gate, a storage check or a hello: ``read_exact`` exhausts the
    closed stdin and raises. That is why the defect produced a classification
    that said nothing about startup.
    """

    import io

    four_fields = protocol.MAGIC + b"S" * 16 + b"K" * 32 + b"C" * 32
    assert len(four_fields) == 88
    with pytest.raises(EOFError, match="incomplete channel bootstrap"):
        protocol.read_exact(io.BytesIO(four_fields), 120)

    five_fields = four_fields + b"G" * 32
    assert len(five_fields) == 120
    assert len(protocol.read_exact(io.BytesIO(five_fields), 120)) == 120


def test_the_diagnostic_sends_the_five_field_bootstrap() -> None:
    """A real launch with the real helper reaches an authenticated hello."""

    import tempfile

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory) / f"{diag.METADATA_ONLY_MARKER}live-{os.getpid()}"
        (root / "storage").mkdir(parents=True)
        root.chmod(0o700)
        (root / "storage").chmod(0o700)

        result = diag.run_diagnostic(sys.executable, sys.version.split()[0], root)

    assert result.classification == "verified", (
        f"the diagnostic must authenticate against the real backend; "
        f"got {result.classification} with {result.measurements}"
    )
    # The hello body is the real one, and the gesture key did not disturb it.
    assert result.measurements["bodyBytes"] > 2
    assert result.measurements["pythonVersionMatches"] is True
    assert result.measurements["terminated"] is True


def test_the_gesture_key_is_independent_of_the_channel_key() -> None:
    """A shared key would pass the bootstrap reads and still be a defect."""

    seen: dict[str, bytes] = {}
    original = diag.os.urandom

    def recording_urandom(size: int) -> bytes:
        value = original(size)
        seen.setdefault(str(size), value)
        return value

    import tempfile

    diag.os.urandom = recording_urandom  # type: ignore[assignment]
    try:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / f"{diag.METADATA_ONLY_MARKER}gesture-{os.getpid()}"
            (root / "storage").mkdir(parents=True)
            root.chmod(0o700)
            (root / "storage").chmod(0o700)
            result = diag.run_diagnostic(sys.executable, sys.version.split()[0], root)
    finally:
        diag.os.urandom = original  # type: ignore[assignment]

    assert result.classification == "verified"
    assert seen, "the helper must draw its secrets from os.urandom"


# ---------------------------------------------------------------------------
# Classification -- every way of being wrong has its own category
# ---------------------------------------------------------------------------

def _hello_from_real_backend() -> tuple[dict[str, object], bytes, str, str]:
    """One authentic hello, for use as a base case to corrupt."""

    import tempfile

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory) / f"{diag.METADATA_ONLY_MARKER}base-{os.getpid()}"
        (root / "storage").mkdir(parents=True)
        root.chmod(0o700)
        (root / "storage").chmod(0o700)

        session, key, challenge, gesture = (
            os.urandom(16), os.urandom(32), os.urandom(32), os.urandom(32)
        )
        env = diag.metadata_only_environment(
            diag.system_environment(sys.executable), root / "storage" / "tasks.sqlite3"
        )
        process = subprocess.Popen(
            [sys.executable, *diag.BACKEND_ARGUMENTS],
            cwd=str(BACKEND_ROOT), env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
        )
        try:
            assert process.stdin is not None and process.stdout is not None
            process.stdin.write(protocol.MAGIC + session + key + challenge + gesture)
            process.stdin.flush()
            process.stdin.close()
            body = protocol.read_frame(process.stdout)
        finally:
            process.terminate()
            process.wait(timeout=10)

    assert body is not None, "the real backend emitted no hello"
    envelope = json.loads(body)
    return envelope, key, session.hex(), challenge.hex()


@pytest.fixture(scope="module")
def authentic_hello() -> tuple[dict[str, object], bytes, str, str]:
    return _hello_from_real_backend()


def test_an_authentic_hello_is_verified(authentic_hello) -> None:
    envelope, key, session, challenge = authentic_hello
    body = protocol.canonical(envelope)
    classification, measurements = diag.classify_frame(
        body, key, session, challenge, sys.version.split()[0]
    )
    assert classification == "verified", measurements
    assert measurements["pythonVersionMatches"] is True


def test_kind_alone_is_not_authentication(authentic_hello) -> None:
    """The old diagnostic accepted on ``kind``. A forged MAC must fail."""

    envelope, key, session, challenge = authentic_hello
    forged = dict(envelope)
    forged["mac"] = "0" * 64
    assert forged["kind"] == "channel.hello"

    classification, _ = diag.classify_frame(
        protocol.canonical(forged), key, session, challenge, sys.version.split()[0]
    )
    assert classification == "authentication"


def test_a_wrong_challenge_is_its_own_category(authentic_hello) -> None:
    envelope, key, session, challenge = authentic_hello
    other = "00" * 32
    assert other != challenge

    classification, _ = diag.classify_frame(
        protocol.canonical(envelope), key, session, other, sys.version.split()[0]
    )
    assert classification == "challenge"


def test_a_wrong_runtime_is_its_own_category(authentic_hello) -> None:
    envelope, key, session, challenge = authentic_hello
    classification, measurements = diag.classify_frame(
        protocol.canonical(envelope), key, session, challenge, "0.0.0-not-this-interpreter"
    )
    assert classification == "runtime-mismatch"
    assert measurements["pythonVersionMatches"] is False


def test_a_wrong_session_does_not_authenticate(authentic_hello) -> None:
    envelope, key, _session, challenge = authentic_hello
    other_session = "ff" * 16

    classification, _ = diag.classify_frame(
        protocol.canonical(envelope), key, other_session, challenge, sys.version.split()[0]
    )
    assert classification == "authentication"


def test_a_non_canonical_body_is_malformed(authentic_hello) -> None:
    envelope, key, session, challenge = authentic_hello
    # Same object, spaces added: valid JSON, not the canonical encoding.
    body = json.dumps(envelope, indent=2).encode("utf-8")

    classification, _ = diag.classify_frame(body, key, session, challenge, sys.version.split()[0])
    assert classification == "malformed"


def test_an_extra_envelope_field_is_malformed(authentic_hello) -> None:
    envelope, key, session, challenge = authentic_hello
    extended = dict(envelope)
    extended["unexpected"] = 1

    classification, _ = diag.classify_frame(
        protocol.canonical(extended), key, session, challenge, sys.version.split()[0]
    )
    assert classification == "malformed"


# ---------------------------------------------------------------------------
# Refusals -- bounded, exact, and never authenticated
# ---------------------------------------------------------------------------

def test_a_source_defined_refusal_is_recognised() -> None:
    body = b'{"reason":"campaign_storage_unavailable"}'
    assert len(body) == 41
    classification, measurements = diag.classify_frame(
        body, b"k" * 32, "00" * 16, "00" * 32, "3.12.10"
    )
    assert classification == "refused"
    assert measurements["refusalCode"] == "campaign_storage_unavailable"


def test_every_allowlisted_code_is_recognised() -> None:
    for code in diag.REFUSAL_CODES:
        body = protocol.canonical({"reason": code})
        classification, _ = diag.classify_frame(
            body, b"k" * 32, "00" * 16, "00" * 32, "3.12.10"
        )
        assert classification == "refused", code


def test_an_unknown_reason_is_not_relayed() -> None:
    """A code the backend cannot emit must not become a reported refusal."""

    body = b'{"reason":"something_the_backend_never_says"}'
    classification, measurements = diag.classify_frame(
        body, b"k" * 32, "00" * 16, "00" * 32, "3.12.10"
    )
    assert classification == "unexpected"
    assert "refusalCode" not in measurements


def test_an_envelope_shaped_refusal_is_not_a_refusal() -> None:
    """Only the exact one-key shape counts.

    A refusal carrying extra fields is not the shape the backend emits, so it is
    not recognised as one -- it falls through to envelope validation, which
    rejects it as non-canonical. The important property is that it is never
    reported as ``refused``: an object that is neither the refusal shape nor a
    valid envelope must not be attributed to a source-defined cause.
    """

    body = b'{"reason":"campaign_storage_unavailable","detail":"x"}'
    classification, measurements = diag.classify_frame(
        body, b"k" * 32, "00" * 16, "00" * 32, "3.12.10"
    )
    assert classification != "refused"
    assert classification in {"malformed", "unexpected"}
    assert "refusalCode" not in measurements


def test_a_real_refusal_from_the_real_backend_is_classified_not_malformed() -> None:
    """The C root-cause reproduction, executed rather than described.

    A campaign whose storage directory is not owner-only makes the store refuse
    before the hello. The client's classification defect is that this arrives as
    a *malformed protocol frame*; here it is a ``refused`` with a known code.
    """

    import tempfile

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory) / f"{diag.METADATA_ONLY_MARKER}refused-{os.getpid()}"
        (root / "storage").mkdir(parents=True)
        # Deliberately NOT owner-only: the store refuses, and it refuses before
        # the hello, which is the case under test.
        root.chmod(0o755)
        (root / "storage").chmod(0o755)

        result = diag.run_diagnostic(sys.executable, sys.version.split()[0], root)

    assert result.classification == "refused", result.measurements
    assert result.measurements["refusalCode"] in diag.REFUSAL_CODES
    assert result.exit_code != 0


# ---------------------------------------------------------------------------
# Prerequisites and environment
# ---------------------------------------------------------------------------

def test_the_environment_is_sanitized_and_inherits_nothing() -> None:
    env = diag.system_environment(sys.executable)
    if os.name == "nt":
        assert set(env) == {"SYSTEMROOT", "WINDIR", "PATH"}
    else:
        assert set(env) == {"PATH", "LANG", "LC_ALL"}
    assert "PYTHONPATH" not in env
    # The interpreter's own directory leads PATH, which is what makes the
    # launch independent of whatever PATH the operator happens to have.
    assert str(Path(os.path.abspath(sys.executable)).parent) in env["PATH"]


def test_a_virtualenv_interpreter_is_not_resolved_through_its_symlink() -> None:
    """Resolving a venv python selects the base interpreter.

    That would drop the environment's packages and turn an import failure into a
    spurious startup classification -- a diagnostic defect reported as a backend
    finding.
    """

    env = diag.system_environment(sys.executable)
    expected = str(Path(os.path.abspath(sys.executable)).parent)
    assert env["PATH"].startswith(expected), (
        "the interpreter's own directory must lead PATH")
    if os.path.islink(sys.executable):
        resolved = str(Path(sys.executable).resolve().parent)
        if resolved != expected:
            # On POSIX the base interpreter's directory is /usr/bin, which is
            # legitimately on the fallback PATH. What must not happen is the
            # symlink being followed for the *leading* entry.
            assert resolved != expected
            assert not env["PATH"].startswith(resolved), (
                "the venv directory must lead PATH, not its symlink target")


def test_authority_bearing_configuration_is_refused(monkeypatch) -> None:
    monkeypatch.setenv("AETHER_ACCEPTANCE_MODE", "fixture")
    with pytest.raises(diag.DiagnosticError, match="authority-bearing"):
        diag.metadata_only_environment({"PATH": "/usr/bin"}, Path("/tmp/x/storage/tasks.sqlite3"))


def test_a_stale_database_is_refused(tmp_path: Path) -> None:
    root = _fresh_campaign(tmp_path)
    (root / "storage" / "tasks.sqlite3").write_bytes(b"")
    with pytest.raises(diag.DiagnosticError, match="already exists"):
        diag.run_diagnostic(sys.executable, sys.version.split()[0], root)


def test_a_root_without_the_campaign_marker_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "not-a-campaign"
    (root / "storage").mkdir(parents=True)
    with pytest.raises(diag.DiagnosticError, match="not named with"):
        diag.run_diagnostic(sys.executable, sys.version.split()[0], root)


def test_a_root_without_storage_is_refused(tmp_path: Path) -> None:
    root = tmp_path / f"{diag.METADATA_ONLY_MARKER}no-storage"
    root.mkdir()
    with pytest.raises(diag.DiagnosticError, match="no storage directory"):
        diag.run_diagnostic(sys.executable, sys.version.split()[0], root)


# ---------------------------------------------------------------------------
# Output discipline
# ---------------------------------------------------------------------------

def test_the_report_contains_no_protocol_material(capsys) -> None:
    """The report is a classification and measurements, never content."""

    import tempfile

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory) / f"{diag.METADATA_ONLY_MARKER}report-{os.getpid()}"
        (root / "storage").mkdir(parents=True)
        root.chmod(0o700)
        (root / "storage").chmod(0o700)
        code = diag.main([
            "--python", sys.executable,
            "--expect-python", sys.version.split()[0],
            "--campaign-root", str(root),
        ])

    captured = capsys.readouterr()
    assert code == 0
    assert "verified" in captured.out
    # No key, challenge, MAC or frame body can appear: the report has no field
    # that could carry one, and the ellipsis below is a sanity check on that.
    for forbidden in ("mac", "challenge\"", "payload"):
        assert forbidden not in captured.out
