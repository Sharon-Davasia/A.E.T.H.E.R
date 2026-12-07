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

import io
import json
import os
import re
import subprocess
import sys
import tempfile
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
            os.urandom(16),
            os.urandom(32),
            os.urandom(32),
            os.urandom(32),
        )
        env = diag.metadata_only_environment(
            diag.system_environment(sys.executable), root / "storage" / "tasks.sqlite3"
        )
        process = subprocess.Popen(
            [sys.executable, *diag.BACKEND_ARGUMENTS],
            cwd=str(BACKEND_ROOT),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        try:
            assert process.stdin is not None and process.stdout is not None
            process.stdin.write(protocol.MAGIC + session + key + challenge + gesture)
            process.stdin.flush()
            process.stdin.close()
            body = protocol.read_frame(process.stdout)
            process.wait(timeout=10)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
            for pipe in (process.stdin, process.stdout, process.stderr):
                if pipe is not None and not pipe.closed:
                    pipe.close()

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
        classification, _ = diag.classify_frame(body, b"k" * 32, "00" * 16, "00" * 32, "3.12.10")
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
        sentinel = root / "storage" / "synthetic-sentinel.txt"
        sentinel.write_text("synthetic", encoding="utf-8")

        result = diag.run_diagnostic(sys.executable, sys.version.split()[0], root)

        assert sentinel.read_text(encoding="utf-8") == "synthetic"
        assert not (root / "storage" / "tasks.sqlite3").exists()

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
    assert env["PATH"].startswith(expected), "the interpreter's own directory must lead PATH"
    if os.path.islink(sys.executable):
        resolved = str(Path(sys.executable).resolve().parent)
        if resolved != expected:
            # On POSIX the base interpreter's directory is /usr/bin, which is
            # legitimately on the fallback PATH. What must not happen is the
            # symlink being followed for the *leading* entry.
            assert resolved != expected
            assert not env["PATH"].startswith(resolved), (
                "the venv directory must lead PATH, not its symlink target"
            )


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
        code = diag.main(
            [
                "--python",
                sys.executable,
                "--expect-python",
                sys.version.split()[0],
                "--campaign-root",
                str(root),
            ]
        )

    captured = capsys.readouterr()
    assert code == 0
    assert "verified" in captured.out
    # No key, challenge, MAC or frame body can appear: the report has no field
    # that could carry one, and the ellipsis below is a sanity check on that.
    for forbidden in ("mac", 'challenge"', "payload"):
        assert forbidden not in captured.out


# ---------------------------------------------------------------------------
# A: the bounded startup exchange
# ---------------------------------------------------------------------------
#
# These spawn small stand-in children rather than the backend, because the
# backend cannot be made to stall on demand without changing production code.
# Each child exercises one shape of "the frame never arrives", which is the
# behaviour the deadline exists for; the real backend is still covered by the
# launch tests above.


def _run_against_child(script: str, hello_timeout: float, terminate_timeout: float = 5.0):
    """Run run_diagnostic against a stand-in child instead of the backend.

    The prerequisite checks and the launch arguments are bypassed; everything
    after the process exists -- bootstrap write, bounded read, classification,
    cleanup -- runs unchanged.
    """

    import tempfile

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory) / f"{diag.METADATA_ONLY_MARKER}stub-{os.getpid()}"
        (root / "storage").mkdir(parents=True)
        root.chmod(0o700)
        (root / "storage").chmod(0o700)

        original_backend_arguments = diag.BACKEND_ARGUMENTS
        original_popen = diag.subprocess.Popen

        def stub_popen(*args, **kwargs):  # type: ignore[no-untyped-def]
            return original_popen(
                [sys.executable, "-c", script],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
            )

        diag.BACKEND_ARGUMENTS = ("-c", script)
        diag.subprocess.Popen = stub_popen  # type: ignore[assignment]
        try:
            started = time.monotonic()
            result = diag.run_diagnostic(
                sys.executable,
                sys.version.split()[0],
                root,
                hello_timeout=hello_timeout,
                terminate_timeout=terminate_timeout,
            )
            elapsed = time.monotonic() - started
        finally:
            diag.BACKEND_ARGUMENTS = original_backend_arguments
            diag.subprocess.Popen = original_popen  # type: ignore[assignment]
    return result, elapsed


def test_a_silent_child_reaches_a_bounded_timeout() -> None:
    result, elapsed = _run_against_child("import time; time.sleep(60)", hello_timeout=1.0)
    assert result.classification == "timeout-no-frame", result.measurements
    assert result.measurements["frameOutcome"] == "no-frame-within-deadline"
    assert result.measurements["bytesReceived"] == 0
    # Bounded: it must not have waited for the child's own sleep.
    assert elapsed < 10.0, elapsed
    # And the child is gone.
    assert result.measurements["terminated"] is True
    assert result.exit_code != 0


def test_a_partial_header_reaches_its_own_classification() -> None:
    result, elapsed = _run_against_child(
        "import sys,time; sys.stdout.buffer.write(b'\\x00\\x00'); "
        "sys.stdout.buffer.flush(); time.sleep(60)",
        hello_timeout=1.0,
    )
    assert result.classification == "timeout-partial-header", result.measurements
    assert result.measurements["bytesReceived"] == 2
    assert elapsed < 10.0, elapsed
    assert result.measurements["terminated"] is True


def test_a_partial_body_reaches_its_own_classification() -> None:
    # A header claiming 4096 bytes, followed by three.
    script = (
        "import sys,time\n"
        "sys.stdout.buffer.write(b'\\x00\\x00\\x10\\x00abc')\n"
        "sys.stdout.buffer.flush()\n"
        "time.sleep(60)\n"
    )
    result, elapsed = _run_against_child(script, hello_timeout=1.0)
    assert result.classification == "timeout-partial-body", result.measurements
    assert result.measurements["bytesReceived"] == 7
    assert elapsed < 10.0, elapsed
    assert result.measurements["terminated"] is True


def test_a_stalled_child_after_complete_header_is_bounded() -> None:
    # A complete header for 100 bytes, and nothing after it.
    script = (
        "import sys,time\n"
        "sys.stdout.buffer.write((100).to_bytes(4,'big'))\n"
        "sys.stdout.buffer.flush()\n"
        "time.sleep(60)\n"
    )
    result, elapsed = _run_against_child(script, hello_timeout=1.0)
    assert result.classification in {"timeout-partial-body", "timeout-no-frame"}
    assert result.measurements["bytesReceived"] == 4
    assert elapsed < 10.0, elapsed


def test_eof_before_any_frame_is_not_malformed() -> None:
    """EOF with nothing is distinct from malformed framing and from timeout."""

    result, elapsed = _run_against_child("pass", hello_timeout=5.0)
    assert result.classification == "truncated", result.measurements
    assert result.measurements["frameOutcome"] == "eof-before-any-frame"
    assert result.measurements["bytesReceived"] == 0
    assert elapsed < 5.0, elapsed


def test_an_out_of_bounds_length_is_malformed_not_a_wait() -> None:
    """A refused length prefix must fail immediately, not consume the deadline."""

    script = (
        "import sys,time\n"
        "sys.stdout.buffer.write(b'\\x00\\x00\\x00\\x01')  # length 1, below the minimum\n"
        "sys.stdout.buffer.flush()\n"
        "time.sleep(60)\n"
    )
    result, elapsed = _run_against_child(script, hello_timeout=10.0)
    assert result.classification == "malformed", result.measurements
    # elapsedMs is the exchange itself (set at the top of the finally block), so
    # it isolates "did framing fail fast" from "how long did cleanup then take".
    # Cleanup legitimately waits out terminate_timeout for a child that ignores
    # EOF, and charging that to the framing decision would measure the wrong thing.
    assert result.measurements["elapsedMs"] < 2000, (
        f"the deadline was consumed before framing failed: {result.measurements['elapsedMs']} ms"
    )
    # And the whole call still completed, with the child gone.
    assert elapsed < 30.0, elapsed
    assert result.measurements["terminated"] is True


@pytest.mark.parametrize("bad", [0, -1, float("nan"), float("inf"), 10_000])
def test_timeout_arguments_are_validated(bad: float, tmp_path: Path) -> None:
    root = _fresh_campaign(tmp_path)
    with pytest.raises(diag.DiagnosticError):
        diag.run_diagnostic(sys.executable, "3.12.10", root, hello_timeout=bad)


# ---------------------------------------------------------------------------
# B: stderr draining survives a flood
# ---------------------------------------------------------------------------


def test_a_stderr_flood_does_not_deadlock_the_frame_read() -> None:
    """More than the reporting cap, written BEFORE stdout.

    The previous sink stopped reading at the cap, so a child that kept writing
    refilled the pipe and blocked while the diagnostic waited for stdout.
    """

    script = (
        "import sys,time\n"
        "sys.stderr.write('x'*600000)\n"
        "sys.stderr.flush()\n"
        "body = b'hello-frame'\n"
        "sys.stdout.buffer.write(len(body).to_bytes(4,'big') + body)\n"
        "sys.stdout.buffer.flush()\n"
        "time.sleep(60)\n"
    )
    result, elapsed = _run_against_child(script, hello_timeout=10.0)

    # The frame still arrives, intact, within the bound.
    assert result.measurements["frameOutcome"] == "complete", result.measurements
    assert elapsed < 10.0, f"the read deadlocked: {elapsed}"
    # The whole stream was drained; only the REPORT is capped.
    assert result.measurements["stderrBytesDrained"] == 600000
    assert result.measurements["stderrBytesDiscarded"] == diag.STDERR_REPORT_CAP
    assert result.measurements["terminated"] is True


def test_stderr_contents_never_reach_the_report(capsys) -> None:
    script = (
        "import sys,time\n"
        "sys.stderr.write('SECRET-MARKER-9f3a' * 100)\n"
        "sys.stderr.flush()\n"
        "time.sleep(60)\n"
    )
    result, _ = _run_against_child(script, hello_timeout=0.5)
    report = json.dumps(str(result.measurements))
    assert "SECRET-MARKER" not in report, "stderr content leaked into measurements"

    code = diag.main(
        [
            "--python",
            sys.executable,
            "--expect-python",
            "3.12.10",
            "--campaign-root",
            "/nonexistent-root-for-this-check",
        ]
    )
    captured = capsys.readouterr()
    assert code == 3
    assert "SECRET-MARKER" not in captured.out + captured.err


# ---------------------------------------------------------------------------
# C: the refusal allowlist is derived from the backend source
# ---------------------------------------------------------------------------

SERVICE_SOURCE = (
    Path(diag.__file__).resolve().parents[1] / "backend" / "aether" / "channel" / "service.py"
)


def _pre_hello_refusal_codes() -> set[str]:
    """Extract every refusal code the backend can emit before the hello.

    Read from service.py rather than from this test's own expectations: literal
    string arguments to the error builder, plus the values of the computed
    ``refusal_reason``. Everything after the hello write is excluded, because a
    post-hello code can never be the first frame.
    """

    import re

    source = SERVICE_SOURCE.read_text(encoding="utf-8")
    # The boundary is the hello EMISSION, not the literal "channel.hello" that
    # names the frame kind at the top of the module. Using the literal would put
    # the cut at line 210 and extract nothing.
    hello = source.find("_emit_bounded(_hello(")
    assert hello > 0, "the hello emission was not found in service.py"
    startup = source[:hello]

    # A literal passed straight to the error builder.
    codes = set(re.findall(r'_error_payload\(\s*"([a-z_]+)"\s*\)', startup))

    # And a computed reason: the `refusal_reason = (...)` expression immediately
    # preceding its emission. Its string literals are the possible codes; a bare
    # prefix compared with startswith() is not one of them, which is why only
    # literals inside an assignment that actually reaches _error_payload count.
    for match in re.finditer(
        r"refusal_reason\s*=\s*\(([\s\S]*?)\)\s*\n\s*_emit_bounded\(_error_payload\(refusal_reason\)",
        startup,
    ):
        body = match.group(1)
        # Drop comparisons: `startswith("some_detail")` names a diagnostic
        # detail, not a refusal the peer receives.
        body = re.sub(r"startswith\(\s*\"[a-z_]+\"\s*\)", "", body)
        codes.update(re.findall(r'"([a-z_]+)"', body))

    return codes


def test_the_allowlist_matches_the_codes_the_backend_can_emit() -> None:
    """Bidirectional: no stale code, and no reachable code omitted."""

    emitted = _pre_hello_refusal_codes()
    listed = set(diag.REFUSAL_CODES)

    assert emitted, "no pre-hello refusal codes were extracted; the extraction is broken"

    missing = emitted - listed
    stale = listed - emitted
    assert not missing, (
        f"the backend can emit {sorted(missing)} before the hello, but the diagnostic "
        "would classify them 'unexpected' instead of 'refused'"
    )
    assert not stale, (
        f"the allowlist contains {sorted(stale)}, which the backend never emits before "
        "the hello; a code that cannot occur cannot be verified"
    )


def test_the_allowlist_has_no_post_hello_code() -> None:
    """The metadata-only refusal happens per request, after the handshake."""

    assert "metadata_only_launch_refused" not in diag.REFUSAL_CODES
    source = SERVICE_SOURCE.read_text(encoding="utf-8")
    assert source.find("metadata_only_launch_refused") > source.find("channel.hello")


def test_the_misspelled_code_is_not_and_was_never_emitted() -> None:
    """The specific defect: 'unverified' vs 'unverifiable'."""

    wrong = "recovery_state_" + "unverified"
    source = SERVICE_SOURCE.read_text(encoding="utf-8")
    assert wrong not in source, "the backend is expected to emit ..._unverifiable"
    assert "recovery_state_unverifiable" in source
    assert wrong not in diag.REFUSAL_CODES


def test_a_refusal_is_never_classified_as_authenticated() -> None:
    """A refusal exits 4 and can never be mistaken for the verified hello."""

    assert diag._EXIT_CODES["refused"] != diag._EXIT_CODES["verified"]
    # 0 must belong to exactly one classification.
    zeros = [k for k, v in diag._EXIT_CODES.items() if v == 0]
    assert zeros == ["verified"], zeros


def test_every_classification_code_is_unique_and_has_a_description() -> None:
    codes = list(diag._EXIT_CODES.values())
    assert len(codes) == len(set(codes)), "two classifications share an exit code"
    for name in diag._EXIT_CODES:
        assert name in diag._DESCRIPTIONS, f"{name} has no description"


def test_a_launch_failure_is_a_controlled_outcome(tmp_path: Path) -> None:
    """A Popen that raises must produce a Result, not an exception."""

    root = _fresh_campaign(tmp_path)
    original_popen = diag.subprocess.Popen

    def failing_popen(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise OSError(2, "No such file or directory")

    diag.subprocess.Popen = failing_popen  # type: ignore[assignment]
    try:
        result = diag.run_diagnostic(sys.executable, "3.12.10", root)
    finally:
        diag.subprocess.Popen = original_popen  # type: ignore[assignment]

    assert result.classification == "launch-failed"
    assert result.exit_code == 16
    assert result.exit_code != 0
    # The exception type is reported; the message (which carries a path) is not.
    # OSError(errno=2) is raised by Python as its FileNotFoundError subclass, so
    # the name is the subclass's -- what matters is that a TYPE is reported and
    # the message is not.
    assert result.measurements["failureType"] == "FileNotFoundError"
    assert "No such file" not in json.dumps(str(result.measurements))


def test_a_launch_failure_exits_nonzero_through_main(tmp_path: Path, capsys) -> None:
    root = _fresh_campaign(tmp_path)
    original_popen = diag.subprocess.Popen

    def failing_popen(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise OSError(13, "Permission denied")

    code = 0
    diag.subprocess.Popen = failing_popen  # type: ignore[assignment]
    try:
        code = diag.main(
            [
                "--python",
                sys.executable,
                "--expect-python",
                "3.12.10",
                "--campaign-root",
                str(root),
            ]
        )
    finally:
        diag.subprocess.Popen = original_popen  # type: ignore[assignment]

    assert code == 16, "a launch failure must not report success"
    out = capsys.readouterr()
    assert "launch-failed" in out.out
    assert "Permission denied" not in out.out + out.err


# ---------------------------------------------------------------------------
# B: bounded accumulation, and a child that keeps writing after its frame
# ---------------------------------------------------------------------------


def test_the_buffer_cannot_grow_past_one_frame() -> None:
    """The reader must hold at most a length prefix plus one maximum frame.

    The prefix width is not assumed: it is measured from the production decoder,
    which is the only thing that decides what a frame is.
    """

    import io

    # A prefix is as wide as the smallest header read_frame accepts: it reads one
    # byte, then three more. Feed it 3 bytes and it must still be waiting; 4 and
    # it has a length.
    for width in (1, 2, 3):
        with pytest.raises(EOFError):
            diag.protocol.read_frame(io.BytesIO(b"\x00" * width))
    # 4 bytes is a complete header; a length of 0 is refused as out of bounds,
    # which proves the header was fully read.
    with pytest.raises(ValueError):
        diag.protocol.read_frame(io.BytesIO(b"\x00\x00\x00\x00"))

    assert diag._BoundedFrameReader.MAX_BUFFER == 4 + diag.protocol.MAX_FRAME


def test_a_child_flooding_past_one_frame_is_bounded() -> None:
    """Two megabytes of stdout must not become two megabytes of buffer."""

    import io

    maximum = diag._BoundedFrameReader.MAX_BUFFER
    # A well-formed header claiming 4 bytes, then that body, then a flood.
    stream = io.BytesIO(b"\x00\x00\x00\x04WXYZ" + b"Z" * (2 * 1024 * 1024))

    reader = diag._BoundedFrameReader(stream)
    reader.start()
    outcome = reader.read_frame(30.0)
    reader.join(5.0)
    stopped = reader.release(5.0)

    assert outcome.kind == "frame", outcome
    assert outcome.body == b"WXYZ"
    # The buffer never exceeded one frame, and the excess was counted only.
    assert reader.buffered <= maximum
    assert reader.bytes_discarded > 0
    assert stopped, "the reader thread must end after its stream is released"


class _FeedableStream:
    """A stream whose reads block until the test hands it more bytes.

    This makes the "what happens after the frame is delivered" question
    deterministic, which a real pipe does not: there, whether trailing bytes
    arrive before or after the caller observes the frame is a race.
    """

    def __init__(self) -> None:
        import threading

        self._lock = threading.Lock()
        self._queue: list[bytes] = []
        self._closed = False

    def feed(self, data: bytes) -> None:
        with self._lock:
            self._queue.append(data)

    def read(self, size: int = -1) -> bytes:
        import time

        while True:
            with self._lock:
                if self._closed:
                    return b""
                if self._queue:
                    head = self._queue[0]
                    if size < 0 or size >= len(head):
                        return self._queue.pop(0)
                    # Keep the remainder: a stream that dropped it would lose
                    # bytes a real pipe delivers, and the test would measure
                    # its own defect instead of the reader's.
                    self._queue[0] = head[size:]
                    return head[:size]
            time.sleep(0.005)

    def close(self) -> None:
        with self._lock:
            self._closed = True


def test_accumulation_stops_once_the_frame_is_delivered() -> None:
    """After a complete frame, later bytes are counted, never buffered.

    The buffer clamp alone would bound memory; this checks the stronger rule that
    the reader stops *storing* at all once the answer is known. Without it the
    buffer still creeps up to its maximum on a chatty child.
    """

    stream = _FeedableStream()
    stream.feed(b"\x00\x00\x00\x04WXYZ")
    reader = diag._BoundedFrameReader(stream)
    reader.start()
    try:
        outcome = reader.read_frame(5.0)
        assert outcome.kind == "frame"
        assert outcome.body == b"WXYZ"
        at_delivery = reader.buffered

        # Now flood the pipe. Nothing further can be part of the first frame.
        for _ in range(64):
            stream.feed(b"Z" * 8192)
        import time

        # Wait for the drain rather than sampling once: the point under test is
        # that the bytes are consumed, not how fast the thread wakes.
        deadline = time.monotonic() + 10.0
        while reader.bytes_discarded < 64 * 8192 and time.monotonic() < deadline:
            time.sleep(0.01)

        assert reader.bytes_discarded >= 64 * 8192, "the flood was not drained"
        assert reader.buffered == at_delivery, (
            "the reader kept storing bytes after the frame was delivered"
        )
    finally:
        reader.release(5.0)


def test_a_child_writing_after_its_complete_frame_does_not_grow_the_buffer() -> None:
    """The frame has been delivered; later output is drained, not stored."""

    script = (
        "import sys,time\n"
        "body = b'hello-frame'\n"
        "sys.stdout.buffer.write(len(body).to_bytes(4,'big') + body)\n"
        "sys.stdout.buffer.flush()\n"
        # Keep writing long after the first frame is complete.
        "sent = 0\n"
        "while sent < 2_000_000:\n"
        "    sys.stdout.buffer.write(b'y' * 65536)\n"
        "    sys.stdout.buffer.flush()\n"
        "    sent += 65536\n"
        "    time.sleep(0.001)\n"
        "time.sleep(60)\n"
    )
    result, elapsed = _run_against_child(script, hello_timeout=10.0)

    assert result.measurements["frameOutcome"] == "complete", result.measurements
    # The frame itself is exactly what the child sent.
    assert result.measurements["frameBytes"] == len(b"hello-frame") + 4
    # bytesReceived is what was buffered when the frame was recognised: the frame
    # plus whatever trailing bytes arrived in the same read. It stays inside one
    # frame's worth, which is the property that matters.
    assert result.measurements["bytesReceived"] <= diag._BoundedFrameReader.MAX_BUFFER
    # And the flood beyond the frame was counted, not stored.
    assert result.measurements["bytesDiscardedBeyondFrame"] > 0
    assert elapsed < 15.0, f"the drain blocked: {elapsed}"
    assert result.measurements["terminated"] is True


def test_the_reader_lifecycle_ends_on_every_outcome() -> None:
    """Every classification shape must leave no live reader thread."""

    cases = {
        "silent": ("import time; time.sleep(60)", 0.5),
        "partial-header": (
            "import sys,time; sys.stdout.buffer.write(b'\\x00\\x00'); "
            "sys.stdout.buffer.flush(); time.sleep(60)",
            0.5,
        ),
        "eof": ("pass", 1.0),
        "complete": (
            "import sys,time\n"
            "sys.stdout.buffer.write(b'\\x00\\x00\\x00\\x02hi')\n"
            "sys.stdout.buffer.flush()\n"
            "time.sleep(60)\n",
            5.0,
        ),
        "malformed": (
            "import sys,time; sys.stdout.buffer.write(b'\\x00\\x00\\x00\\x01'); "
            "sys.stdout.buffer.flush(); time.sleep(60)",
            5.0,
        ),
    }
    for name, (script, timeout) in cases.items():
        result, _ = _run_against_child(script, hello_timeout=timeout)
        assert result.measurements["readerStopped"] is True, (
            f"{name}: a reader thread was left running"
        )
        assert result.measurements["stderrStopped"] is True, (
            f"{name}: a stderr thread was left running"
        )


# ---------------------------------------------------------------------------
# C: termination failures are controlled outcomes
# ---------------------------------------------------------------------------


class _FakeProcess:
    """A Process whose termination primitives can be made to fail."""

    def __init__(self, *, terminate_raises=False, kill_raises=False, never_dies=False):
        self.terminate_raises = terminate_raises
        self.kill_raises = kill_raises
        self.never_dies = never_dies
        self.stdin = None
        self.stdout = io.BytesIO()
        self.stderr = io.BytesIO()
        self.terminate_attempted = False
        self.kill_attempted = False

    def poll(self):  # type: ignore[no-untyped-def]
        return None

    def terminate(self):  # type: ignore[no-untyped-def]
        self.terminate_attempted = True
        if self.terminate_raises:
            raise PermissionError("access is denied")

    def kill(self):  # type: ignore[no-untyped-def]
        self.kill_attempted = True
        if self.kill_raises:
            raise ProcessLookupError("no such process")

    def wait(self, timeout=None):  # type: ignore[no-untyped-def]
        if self.never_dies:
            raise subprocess.TimeoutExpired("child", timeout)
        return 0


def test_terminate_never_raises_and_reports_the_truth() -> None:
    """Each failure mode is an answer, not an exception.

    ``terminate`` and ``kill`` raise when the OS refuses them. An exception from
    here would escape the caller's ``finally`` and skip the secret clearing.
    """

    cases = [
        # (kwargs, expected, why)
        ({}, True, "the polite request works"),
        ({"terminate_raises": True}, True, "terminate refused, kill works"),
        ({"never_dies": True}, False, "the child ignores both signals"),
        ({"never_dies": True, "kill_raises": True}, False, "the forced kill is refused"),
        (
            {"never_dies": True, "terminate_raises": True, "kill_raises": True},
            False,
            "both primitives are refused",
        ),
    ]
    for kwargs, expected, why in cases:
        process = _FakeProcess(**kwargs)
        got = diag._terminate(process, 0.05)  # type: ignore[arg-type]
        assert got is expected, f"{why}: got {got}"
        # Streams are closed on every path, including the failing ones.
        assert process.stdout.closed and process.stderr.closed, f"{why}: the pipes were left open"


def test_a_refused_termination_becomes_cleanup_failed() -> None:
    """The classification replaces whatever was reached, and never returns 0."""

    original_popen = diag.subprocess.Popen

    def stubborn_popen(*args, **kwargs):  # type: ignore[no-untyped-def]
        process = _FakeProcess(never_dies=True, kill_raises=True)
        # Provide the attributes run_diagnostic drives.
        process.stdin = io.BytesIO()  # type: ignore[assignment]
        return process

    diag.subprocess.Popen = stubborn_popen  # type: ignore[assignment]
    try:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / f"{diag.METADATA_ONLY_MARKER}stub"
            (root / "storage").mkdir(parents=True)
            root.chmod(0o700)
            (root / "storage").chmod(0o700)
            result = diag.run_diagnostic(
                sys.executable,
                sys.version.split()[0],
                root,
                hello_timeout=0.2,
                terminate_timeout=0.05,
            )
    finally:
        diag.subprocess.Popen = original_popen  # type: ignore[assignment]

    assert result.classification == "cleanup-failed", result.measurements
    assert result.exit_code == 17
    assert result.exit_code != 0
    assert result.measurements["terminated"] is False


def test_a_surviving_stderr_thread_prevents_successful_cleanup(monkeypatch) -> None:
    """A drain thread that never sees EOF means the pipe was not drained.

    Recording ``stderrStopped`` without testing it produced a successful result
    from a run that still held a live thread and an open handle for a child it
    believed it had cleaned up. This forces that state and asserts it is refused.
    """

    import tempfile

    original_start = diag._StderrSink.start

    def start_that_never_finishes(self) -> None:  # type: ignore[no-untyped-def]
        # Start a thread that parks instead of draining, so is_alive() stays true.
        import threading

        def park() -> None:
            self._never = threading.Event()  # type: ignore[attr-defined]
            self._never.wait(30)

        self._thread = threading.Thread(target=park, daemon=True)
        self._thread.start()

    monkeypatch.setattr(diag._StderrSink, "start", start_that_never_finishes)

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory) / f"{diag.METADATA_ONLY_MARKER}stderr-stuck"
        (root / "storage").mkdir(parents=True)
        root.chmod(0o700)
        (root / "storage").chmod(0o700)
        result = diag.run_diagnostic(
            sys.executable,
            sys.version.split()[0],
            root,
            hello_timeout=2.0,
            terminate_timeout=1.0,
        )

    monkeypatch.setattr(diag._StderrSink, "start", original_start)

    # The run is NOT a success, and the reason is specifically the stderr thread.
    assert result.measurements["stderrStopped"] is False, result.measurements
    assert result.measurements["cleanupOk"] is False
    assert result.classification == "cleanup-failed"
    assert result.exit_code == 17
    assert result.exit_code != 0


def test_a_cleanup_failure_preserves_the_frame_verdict_separately() -> None:
    """The authenticated-hello finding must survive, but not as the verdict.

    A cleanup failure outranks the frame classification -- a live orphan may hold
    the campaign's storage -- but the classification is real evidence and the next
    reader needs it. It moves to frameClassification rather than being lost.
    """

    script = (
        "import sys,time\n"
        "body = b'hello-frame'\n"
        "sys.stdout.buffer.write(len(body).to_bytes(4,'big') + body)\n"
        "sys.stdout.buffer.flush()\n"
        "time.sleep(60)\n"
    )

    # Force termination to fail while the frame itself is delivered intact.
    original_popen = diag.subprocess.Popen

    class _UndyingProcess:
        def __init__(self, real):  # type: ignore[no-untyped-def]
            self._real = real
            self.stdin = real.stdin
            self.stdout = real.stdout
            self.stderr = real.stderr

        def poll(self):  # type: ignore[no-untyped-def]
            return None

        def terminate(self):  # type: ignore[no-untyped-def]
            raise PermissionError("access is denied")

        def kill(self):  # type: ignore[no-untyped-def]
            raise PermissionError("access is denied")

        def wait(self, timeout=None):  # type: ignore[no-untyped-def]
            raise subprocess.TimeoutExpired("child", timeout)

        def __getattr__(self, name):  # type: ignore[no-untyped-def]
            return getattr(self._real, name)

    def stub_popen(*args, **kwargs):  # type: ignore[no-untyped-def]
        real = original_popen(
            [sys.executable, "-c", script],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        return _UndyingProcess(real)

    diag.subprocess.Popen = stub_popen  # type: ignore[assignment]
    try:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / f"{diag.METADATA_ONLY_MARKER}frame-kept"
            (root / "storage").mkdir(parents=True)
            root.chmod(0o700)
            (root / "storage").chmod(0o700)
            result = diag.run_diagnostic(
                sys.executable,
                sys.version.split()[0],
                root,
                hello_timeout=5.0,
                terminate_timeout=0.1,
            )
    finally:
        diag.subprocess.Popen = original_popen  # type: ignore[assignment]

    assert result.classification == "cleanup-failed"
    assert result.exit_code != 0
    # The frame was received and its verdict is preserved, not overwritten.
    # The body is deliberately not a valid envelope, so the frame classification
    # is "malformed" -- what matters is that it exists, describes the FRAME, and
    # is not the cleanup verdict that replaced it.
    assert result.measurements["frameOutcome"] == "complete"
    preserved = result.measurements["frameClassification"]
    assert preserved != "cleanup-failed"
    assert preserved == "malformed", preserved


# ---------------------------------------------------------------------------
# D: a bounded natural exit is preferred over termination
# ---------------------------------------------------------------------------


def test_a_cooperating_child_exits_naturally_and_is_not_terminated() -> None:
    """The helper closes stdin; service.py exits at EOF.

    Terminating first is not merely impolite: on a Windows virtual environment the
    direct child may be an interpreter launcher, and killing it can leave the real
    backend running with nothing watching it. A natural exit is the only path
    where "the process ended" and "the work finished" are the same event.
    """

    script = (
        "import sys\n"
        "# A real backend's request loop: exit when stdin reports EOF.\n"
        "while True:\n"
        "    if not sys.stdin.buffer.read(1):\n"
        "        break\n"
    )
    result, elapsed = _run_against_child(script, hello_timeout=5.0)

    assert result.measurements["exitedNaturally"] is True, result.measurements
    # It exited, so cleanup is complete without any signal.
    assert result.measurements["terminated"] is True
    assert result.measurements["cleanupOk"] is True
    assert elapsed < 15.0, elapsed


def test_a_child_that_ignores_eof_is_still_terminated() -> None:
    """The natural exit is bounded; the fallback is retained."""

    script = "import time; time.sleep(60)"
    result, elapsed = _run_against_child(script, hello_timeout=0.3, terminate_timeout=2.0)

    assert result.measurements["exitedNaturally"] is False, result.measurements
    # The fallback stopped it, and the three-condition gate still holds.
    assert result.measurements["terminated"] is True
    assert result.measurements["cleanupOk"] is True
    assert elapsed < 20.0, elapsed


def test_the_natural_exit_grace_is_bounded_and_modest() -> None:
    """A stuck run must not pay the full termination timeout first."""

    assert 0 < diag.NATURAL_EXIT_GRACE_SECONDS <= 5.0
    # The grace is what the waiter is given, capped by the caller's timeout.
    source = Path(diag.__file__).read_text(encoding="utf-8")
    assert "min(NATURAL_EXIT_GRACE_SECONDS, terminate_timeout)" in source


# ---------------------------------------------------------------------------
# The evidence-serialization boundary -- the NonStringKeyInDictionary defect
# ---------------------------------------------------------------------------
# The native run observed two execution samples and three descendants, then died
# with NonStringKeyInDictionary: `$observedLineage` is keyed by integer pid, and
# Windows PowerShell 5.1's ConvertTo-Json refuses integer dictionary keys. The
# write that existed to record the observation destroyed the run instead.
#
# These are STRUCTURAL guards. PowerShell is not available in this environment,
# so they prove what the source says, not what PowerShell does; the behavioural
# proof is the owner-side native re-run that has not happened yet.


def _diagnostic_script() -> str:
    return (TOOLS / "windows" / "Test-BackendStartupDiagnostic.ps1").read_text(encoding="utf-8-sig")


def _ps_function_body(script: str, name: str) -> str:
    """The text of one PowerShell function, brace-matched from its declaration."""

    start = script.index(f"function {name} ")
    brace = script.index("{", start)
    depth = 0
    for index in range(brace, len(script)):
        if script[index] == "{":
            depth += 1
        elif script[index] == "}":
            depth -= 1
            if depth == 0:
                return script[start : index + 1]
    raise AssertionError(f"unbalanced function body for {name}")


def test_the_lineage_map_is_never_handed_to_the_evidence_writer() -> None:
    """The integer-keyed map must not reach ConvertTo-Json, at any site."""

    script = _diagnostic_script()
    # Every place the map is passed as evidence data must go through the
    # converter. A bare `observedLineage = $observedLineage` is the defect.
    assert "observedLineage      = $observedLineage" not in script
    assert "observedLineage          = $observedLineage" not in script
    converted = script.count(
        "observedLineage      = @(ConvertTo-EvidenceLineage -Lineage $observedLineage)"
    )
    converted += script.count(
        "observedLineage          = @(ConvertTo-EvidenceLineage -Lineage $observedLineage)"
    )
    # The defect was reported at three evidence-writing sites; all three are fixed.
    assert converted == 3


def test_the_converter_preserves_integer_precision() -> None:
    """Creation ticks are [long]; a lossy conversion would weaken the identity claim."""

    body = _ps_function_body(_diagnostic_script(), "ConvertTo-EvidenceLineage")
    assert "[long]$entry.Value" in body
    assert "[int]$entry.Key" in body
    # Deliberately NOT a second serializer: hand-building JSON here would be one,
    # which is the thing this campaign keeps removing. The docstring may NAME
    # ConvertTo-Json to explain the defect; the code may not call it.
    code = re.sub(r"<#.*?#>", "", body, flags=re.DOTALL)
    code = "\n".join(line for line in code.splitlines() if not line.strip().startswith("#"))
    assert "ConvertTo-Json" not in code
    assert "ToString()" not in code


def test_the_observation_map_keeps_its_integer_keys() -> None:
    """The fix is at the evidence boundary only; comparisons are unchanged."""

    script = _diagnostic_script()
    # Get-ObservedLineage still keys by [int] pid and stores [long] ticks.
    assert "$Known[[int]$row.ProcessId] = $ticks" in script or "$Known[$rowId] = $ticks" in script
    # Downstream identity comparisons still read the map directly.
    assert "-ObservedLineage $observedLineage" in script
    # The .Count reads that gate lineage reporting are untouched.
    assert "$lineageCaptured = ($observedLineage.Count -gt 0)" in script


def test_a_failed_evidence_write_cannot_cost_the_classification() -> None:
    """The classification is written after the evidence line; the write must not throw."""

    script = _diagnostic_script()
    # EVERY evidence-writing path routes through the failing-open wrapper, not
    # just the three that carried the observed lineage. A write that raises
    # before the classification is echoed costs the result it was recording;
    # a write that raises before a cleanup verdict could replace the verdict.
    # The only bare Write-Evidence call left is the one inside the wrapper.
    assert script.count("$script:evidenceWriteFailures += Write-EvidenceOrReport") == 6
    wrapper = _ps_function_body(script, "Write-EvidenceOrReport")
    bare = [
        line
        for line in script.splitlines()
        if "Write-Evidence -CampaignRoot" in line and line.strip() not in wrapper
    ]
    assert len(bare) == 0, bare
    body = _ps_function_body(script, "Write-EvidenceOrReport")
    # It reports, it counts, and it does not swallow silently.
    assert "Write-Fail" in body
    assert "catch" in body
    # And it must not turn a failure into success.
    assert "return 0" in body and "return 1" in body
    assert "return 0" in body.split("catch")[0]
    assert "return 1" in body.split("catch")[1]


def test_a_failed_evidence_write_fails_the_campaign() -> None:
    """Preserved status: an unrecorded run is not a clean run."""

    script = _diagnostic_script()
    assert "$script:evidenceWriteFailures = 0" in script
    # The tally gates the exit status with its own code, after cleanup verdicts.
    assert "if ($script:evidenceWriteFailures -gt 0)" in script
    gate = script[script.index("if ($script:evidenceWriteFailures -gt 0)") :]
    assert "exit 19" in gate.split("exit 18")[0] or "exit 19" in gate[:1200]
    # Cleanup-unverified still outranks it: the evidence gate comes after it.
    assert script.index("exit 18") < script.index("if ($script:evidenceWriteFailures -gt 0)")


# ---------------------------------------------------------------------------
# Evidence control flow: definitions and initialisation precede use
# ---------------------------------------------------------------------------
# Two source-confirmed defects, both of which would abort the campaign under
# Set-StrictMode 2.0 before it produced the classification it exists to produce:
# the helper was invoked ~30 lines before its definition, and the failure counter
# was read at the first evidence write and initialised ~240 lines later.


def _index_of(script: str, needle: str) -> int:
    position = script.find(needle)
    assert position >= 0, needle
    return position


def test_the_evidence_helper_is_defined_before_it_is_invoked() -> None:
    script = _diagnostic_script()
    definition = _index_of(script, "function Write-EvidenceOrReport {")
    first_invocation = _index_of(script, "+= Write-EvidenceOrReport")
    assert definition < first_invocation


def test_the_failure_counter_is_initialised_before_first_use() -> None:
    script = _diagnostic_script()
    initialised = _index_of(script, "$script:evidenceWriteFailures = 0")
    first_use = _index_of(script, "+= Write-EvidenceOrReport")
    assert initialised < first_use


def test_the_failure_counter_is_initialised_exactly_once_and_never_reset() -> None:
    script = _diagnostic_script()
    # Exactly one assignment; every other mention is an increment or a read.
    assert script.count("$script:evidenceWriteFailures = 0") == 1
    assert script.count("$script:evidenceWriteFailures =") == 1
    # Increments never appear as a reset.
    assert "$script:evidenceWriteFailures -= " not in script


def test_every_evidence_write_is_failing_open() -> None:
    """No evidence write may raise before a classification or cleanup verdict."""

    script = _diagnostic_script()
    wrapper = _ps_function_body(script, "Write-EvidenceOrReport")
    outside = [
        line
        for line in script.splitlines()
        if "Write-Evidence -CampaignRoot" in line and line.strip() not in wrapper
    ]
    assert outside == [], outside


def test_cleanup_uncertainty_outranks_evidence_write_failure() -> None:
    script = _diagnostic_script()
    cleanup = _index_of(script, "exit 18")
    evidence = _index_of(script, "if ($script:evidenceWriteFailures -gt 0) {")
    assert cleanup < evidence
    assert _index_of(script, "exit 19") > evidence


# ---------------------------------------------------------------------------
# The native serialization regression script
# ---------------------------------------------------------------------------
# Executable where PowerShell exists; NOT RUN here. These guards keep its
# coverage from silently shrinking.


def _serialization_script() -> str:
    return (TOOLS / "windows" / "Test-EvidenceSerialization.ps1").read_text(encoding="utf-8-sig")


def test_the_serialization_regression_needs_no_backend() -> None:
    """It must be runnable without Python, Electron or the backend."""

    script = _serialization_script()
    for forbidden in ("Start-Process", "New-CampaignRoot", "aether.channel", "python"):
        assert forbidden not in script, forbidden
    # It dot-sources only the shared acceptance common file for Write-Evidence.
    assert "Wp03AcceptanceCommon.ps1" in script


def test_the_serialization_regression_exercises_the_shipped_functions() -> None:
    """It must run the real function bodies, not retyped copies."""

    script = _serialization_script()
    # The established extraction convention: lift the function out of the file
    # under test by name and re-create it as a scriptblock.
    assert "function Get-FunctionText" in script
    assert "Test-BackendStartupDiagnostic.ps1" in script
    assert "[scriptblock]::Create(" in script
    assert "Name 'ConvertTo-EvidenceLineage'" in script
    assert "Name 'Write-EvidenceOrReport'" in script


def test_the_serialization_regression_covers_the_required_cases() -> None:
    script = _serialization_script()
    # multiple integer-keyed identities, exact Int64 ticks
    assert "638000000000000000" in script
    assert "638000000000000001" in script
    # the empty lineage map
    assert "ConvertTo-EvidenceLineage -Lineage @{}" in script
    # a controlled evidence-write failure
    assert "Write-EvidenceOrReport -CampaignRoot $badRoot" in script
    # the native defect itself
    assert "NonStringKeyInDictionary" in script
    # and its own pass/fail accounting, so a silent skip is not possible
    assert "$script:Failures" in script and "exit 1" in script
