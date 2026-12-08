"""Phase 5 STT/TTS adapters and verified asset manifests (B5, D1, H)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from aether.voice.audio.frames import AudioSegment, synth_silence, synth_tone
from aether.voice.audio.stt import (
    SttError,
    SyntheticSTT,
    WhisperCppSTT,
    verify_private_directory,
)
from aether.voice.audio.tts import (
    KokoroTTS,
    PiperTTS,
    SyntheticTTS,
    TtsError,
    normalize_speech_text,
    segment_sentences,
    synthesizer_for,
)
from aether.voice.contracts import (
    CommandMode,
    TtsEngine,
    VoiceFailureCode,
)
from aether.voice.manifests import (
    AssetLicenseRecord,
    VerifiedAsset,
    VoiceAssetManifest,
    load_voice_asset_manifest,
    verify_asset,
)

_NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def _closed_segment(pcm: bytes | None = None) -> AudioSegment:
    segment = AudioSegment("s-1", 1, sample_rate_hz=16_000, started_at=_NOW)
    from aether.voice.audio.frames import make_frame

    segment.append(make_frame("s-1", 1, 0, 16_000, pcm or synth_tone(300), captured_at=_NOW))
    segment.close(_NOW + timedelta(milliseconds=30))
    return segment


def _manifest(**overrides: object) -> VoiceAssetManifest:
    data: dict[str, object] = {
        "component": "stt.whisper_cpp.model",
        "version": "1.0.0",
        "sha256": "b" * 64,
        "provenance": "synthetic test asset",
        "supported_platform": "windows-x86_64",
        "identity": "whisper-base-ggml",
        "license": {
            "spdx_id": "MIT",
            "component": "weights",
            "redistributable": False,
            "commercial_use": False,
            "notes": "",
        },
        "compatibility": "whisper.cpp >= 1.4",
    }
    data.update(overrides)
    return VoiceAssetManifest.model_validate(data)


# ---------------------------------------------------------------------------
# Manifests (Work Package H)
# ---------------------------------------------------------------------------


def test_manifest_carries_full_provenance_and_license_record() -> None:
    manifest = _manifest()
    assert manifest.version == "1.0.0"
    assert manifest.license.component == "weights"
    assert manifest.license.redistributable is False


def test_redistribution_claim_requires_evidence() -> None:
    with pytest.raises(ValueError):
        _manifest(
            license={
                "spdx_id": "Apache-2.0",
                "component": "code",
                "redistributable": True,
                "commercial_use": True,
                "notes": "",
            }
        )


def test_license_component_distinctions_are_recordable() -> None:
    # openWakeWord code vs weights carry different terms and are recorded
    # as separate license components.
    code = AssetLicenseRecord(
        spdx_id="Apache-2.0", component="code", redistributable=True, notes="per LICENSE file"
    )
    weights = AssetLicenseRecord(
        spdx_id="NC-ShareAlike",
        component="weights",
        redistributable=False,
        commercial_use=False,
        notes="openWakeWord supplied pretrained weights: non-commercial-sharealike",
    )
    assert code.component != weights.component
    assert weights.redistributable is False


def test_verify_asset_detects_missing_and_mismatched_files(tmp_path: Path) -> None:
    target = tmp_path / "model.bin"
    target.write_bytes(b"payload")
    manifest = _manifest(sha256=hashlib.sha256(b"payload").hexdigest())
    ok, detail = verify_asset(VerifiedAsset(manifest, target), str(target))
    assert ok, detail
    target.write_bytes(b"tampered")
    ok, detail = verify_asset(VerifiedAsset(manifest, target), str(target))
    assert not ok
    assert "SHA-256" in detail
    missing = tmp_path / "missing.bin"
    ok, detail = verify_asset(VerifiedAsset(manifest, missing), str(missing))
    assert not ok
    assert "not provisioned" in detail


def test_manifest_loader_is_bounded_and_strict(tmp_path: Path) -> None:
    good = tmp_path / "manifest.json"
    good.write_text(json.dumps(_manifest().model_dump(mode="json")), encoding="utf-8")
    loaded = load_voice_asset_manifest(good)
    assert loaded.component == "stt.whisper_cpp.model"
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        load_voice_asset_manifest(bad)
    huge = tmp_path / "huge.json"
    huge.write_bytes(b"{" + b" " * 70_000 + b"}")
    with pytest.raises(ValueError):
        load_voice_asset_manifest(huge)


# ---------------------------------------------------------------------------
# whisper.cpp STT (Work Package B5)
# ---------------------------------------------------------------------------


class _Runner:
    """Test seam that captures the verified whisper.cpp CLI invocation.

    The corrected contract (WP4): audio is handed over as an explicitly
    ephemeral WAV file via ``-f <path>`` — whisper.cpp does NOT read raw
    PCM from stdin.  The runner snapshots the file *while it exists* so
    the test can verify encoding and deletion afterwards.
    """

    def __init__(self, payload: bytes, *, returncode: int = 0) -> None:
        self.payload = payload
        self.returncode = returncode
        self.calls: list[list[str]] = []
        self.wav_snapshots: list[bytes] = []
        self.wav_paths: list[str] = []

    def __call__(self, *args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        argv = list(args[0])  # type: ignore[arg-type]
        self.calls.append(argv)  # type: ignore[arg-type]
        assert kwargs.get("input") is None, "raw PCM must not travel on stdin"
        assert kwargs.get("shell") is False
        audio_path = argv[argv.index("-f") + 1]
        self.wav_paths.append(audio_path)
        self.wav_snapshots.append(Path(audio_path).read_bytes())
        return subprocess.CompletedProcess(argv, self.returncode, self.payload, b"")


def _stt_with_runner(runner: _Runner, tmp_path: Path, *, wav_dir: str = "") -> WhisperCppSTT:
    # Provision real files with known hashes so integrity verification passes.
    executable = tmp_path / "whisper-cli"
    executable.write_bytes(b"synthetic whisper.cpp binary")
    model = tmp_path / "whisper-base.bin"
    model.write_bytes(b"synthetic whisper model")
    return WhisperCppSTT(
        executable=VerifiedAsset(
            _manifest(component="stt.whisper_cpp.runtime", sha256=_sha_of(executable)),
            executable,
        ),
        model=VerifiedAsset(
            _manifest(component="stt.whisper_cpp.model", sha256=_sha_of(model)),
            model,
        ),
        executable_path=str(executable),
        model_path=str(model),
        deadline_seconds=5.0,
        runner=runner,
        wav_dir=wav_dir,
    )


def _sha_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_whispercpp_uses_fixed_argv_without_shell(tmp_path: Path) -> None:
    runner = _Runner(json.dumps({"text": "open the projects folder", "avg_logprob": -0.2}).encode())
    stt = _stt_with_runner(runner, tmp_path)
    segment = _closed_segment()
    result = stt.transcribe(
        segment,
        session_id="s-1",
        generation=1,
        mode=CommandMode.COMMAND,
        language="en",
        detect_language=False,
    )
    assert result.text == "open the projects folder"
    argv = runner.calls[0]
    assert argv[0] == stt._executable_path
    assert "-m" in argv and "-l" in argv and "-nt" in argv and "-np" in argv
    # No shell string was built; audio travelled as an ephemeral WAV file
    # (16-bit mono PCM), never raw on stdin, and was deleted afterwards.
    assert "-f" in argv
    assert not argv[argv.index("-f") + 1].endswith("-")
    wav = runner.wav_snapshots[0]
    assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE"
    assert wav[20:22] == b"\x01\x00"  # PCM format
    assert wav[22:24] == b"\x01\x00"  # mono
    assert segment.pcm in wav
    assert not Path(runner.wav_paths[0]).exists(), "ephemeral WAV must be deleted"
    # WP6: raw decoder metrics keep their actual meanings; no calibrated
    # probability is fabricated from an arbitrary mapping.
    assert result.confidence.value is None
    assert result.confidence.source == "none"
    assert result.confidence.decoder_metrics["avg_logprob"] == -0.2


def test_whispercpp_never_fabricates_confidence(tmp_path: Path) -> None:
    runner = _Runner(json.dumps({"text": "hello there"}).encode())
    stt = _stt_with_runner(runner, tmp_path)
    result = stt.transcribe(
        _closed_segment(),
        session_id="s-1",
        generation=1,
        mode=CommandMode.COMMAND,
        language="en",
        detect_language=False,
    )
    assert result.confidence.value is None
    assert result.confidence.source == "none"


def test_whispercpp_refuses_empty_and_noisy_transcripts(tmp_path: Path) -> None:
    runner = _Runner(json.dumps({"text": "   "}).encode())
    stt = _stt_with_runner(runner, tmp_path)
    refused = stt.transcribe(
        _closed_segment(),
        session_id="s-1",
        generation=1,
        mode=CommandMode.COMMAND,
        language="en",
        detect_language=False,
    )
    assert refused.refused is True
    assert refused.text == ""

    # Noise-only audio is refused before recognition even runs.
    noise_runner = _Runner(b"{}")
    noise_stt = _stt_with_runner(noise_runner, tmp_path)
    result = noise_stt.transcribe(
        _closed_segment(synth_silence(300)),
        session_id="s-1",
        generation=1,
        mode=CommandMode.COMMAND,
        language="en",
        detect_language=False,
    )
    assert result.refused is True
    assert noise_runner.calls == []


def test_whispercpp_rejects_assets_with_failed_integrity(tmp_path: Path) -> None:
    def timeout_runner(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.TimeoutExpired(cmd="whisper", timeout=1)

    stale = tmp_path / "stale.bin"
    stale.write_bytes(b"tampered content")
    stt = WhisperCppSTT(
        executable=VerifiedAsset(_manifest(component="stt.whisper_cpp.runtime"), stale),
        model=VerifiedAsset(_manifest(), stale),
        executable_path=str(stale),
        model_path=str(stale),
        runner=timeout_runner,
    )
    # The manifest hash does not match the provisioned file; the health gate
    # refuses execution before any subprocess starts.
    with pytest.raises(SttError) as excinfo:
        stt.transcribe(
            _closed_segment(),
            session_id="s-1",
            generation=1,
            mode=CommandMode.COMMAND,
            language="en",
            detect_language=False,
        )
    assert excinfo.value.failure.code is VoiceFailureCode.ASSET_INTEGRITY_FAILED


def test_whispercpp_timeout_is_structured_and_cancellable(tmp_path: Path) -> None:
    def timeout_runner(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.TimeoutExpired(cmd="whisper", timeout=1)

    stt = _stt_with_runner(timeout_runner, tmp_path)
    with pytest.raises(SttError) as excinfo:
        stt.transcribe(
            _closed_segment(),
            session_id="s-1",
            generation=1,
            mode=CommandMode.COMMAND,
            language="en",
            detect_language=False,
        )
    assert excinfo.value.failure.code is VoiceFailureCode.RECOGNITION_TIMEOUT


def test_whispercpp_unavailable_without_provisioned_assets() -> None:
    stt = WhisperCppSTT()
    health = stt.health()
    assert health.state.value == "UNAVAILABLE"
    with pytest.raises(SttError) as excinfo:
        stt.transcribe(
            _closed_segment(),
            session_id="s-1",
            generation=1,
            mode=CommandMode.DICTATION,
            language="en",
            detect_language=False,
        )
    assert excinfo.value.failure.code is VoiceFailureCode.RUNTIME_UNAVAILABLE


def test_synthetic_stt_modes_and_failures() -> None:
    stt = SyntheticSTT(default_transcript="pause the batch", confidence=0.9)
    result = stt.transcribe(
        _closed_segment(),
        session_id="s-1",
        generation=1,
        mode=CommandMode.COMMAND,
        language="en",
        detect_language=False,
    )
    assert result.text == "pause the batch"
    failing = SyntheticSTT(fail_with=VoiceFailureCode.RECOGNITION_TIMEOUT)
    with pytest.raises(SttError):
        failing.transcribe(
            _closed_segment(),
            session_id="s-1",
            generation=1,
            mode=CommandMode.COMMAND,
            language="en",
            detect_language=False,
        )


# ---------------------------------------------------------------------------
# TTS (Work Package D1)
# ---------------------------------------------------------------------------


def test_text_normalization_and_sentence_segmentation() -> None:
    assert normalize_speech_text("  hello   world  ") == "hello world"
    chunks = segment_sentences("First one. Second one! Third one?")
    assert chunks == ["First one.", "Second one!", "Third one?"]
    assert segment_sentences("   ") == []


def test_synthetic_tts_is_chunked_and_bounded() -> None:
    tts = SyntheticTTS()
    from aether.voice.contracts import SynthesisRequest

    request = SynthesisRequest(
        request_id="req-1",
        session_id="s-1",
        generation=1,
        text="One sentence. Another sentence. A third one.",
        created_at=_NOW,
    )
    chunks = tts.synthesize(request)
    assert len(chunks) == 3
    assert [chunk.sequence for chunk in chunks] == [0, 1, 2]


def test_kokoro_reports_honest_unavailability() -> None:
    tts = KokoroTTS()
    health = tts.health()
    assert health.state.value == "UNAVAILABLE"
    assert health.reason is VoiceFailureCode.SYNTHESIS_UNAVAILABLE
    from aether.voice.contracts import SynthesisRequest

    with pytest.raises(TtsError):
        tts.synthesize(
            SynthesisRequest(
                request_id="req-1",
                session_id="s-1",
                generation=1,
                text="hello",
                created_at=_NOW,
            )
        )


def test_piper_reports_gpl_and_unavailability() -> None:
    tts = PiperTTS()
    health = tts.health()
    assert health.state.value == "UNAVAILABLE"
    assert "GPL-3.0" in (health.detail or "")


def test_synthesizer_selection_is_explicit_never_substituted() -> None:
    synthetic = SyntheticTTS()
    assert synthesizer_for(TtsEngine.SYNTHETIC, synthetic=synthetic) is synthetic
    with pytest.raises(TtsError):
        synthesizer_for(TtsEngine.KOKORO)  # no silent substitution
    with pytest.raises(TtsError):
        synthesizer_for(TtsEngine.PIPER)


def test_synthetic_tts_rejects_empty_text() -> None:
    tts = SyntheticTTS()
    from aether.voice.contracts import SynthesisRequest

    with pytest.raises(TtsError):
        tts.synthesize(
            SynthesisRequest(
                request_id="req-1",
                session_id="s-1",
                generation=1,
                text="   ",
                created_at=_NOW,
            )
        )


# ---------------------------------------------------------------------------
# Native privacy: dedicated reviewed private temporary directory (Part B).
# ---------------------------------------------------------------------------


USER_SID = "s-1-5-21-1000-2000-3000-1001"
SYSTEM_SID = "s-1-5-18"
ADMIN_SID = "s-1-5-32-544"


def _acl(*principals: str, owner: str = USER_SID, protected: bool = True):
    from aether.voice.audio.stt import _DirectoryAcl

    return _DirectoryAcl(principals=tuple(principals), owner=owner, protected=protected)


def test_verify_private_directory_enforces_exact_sid_identity(tmp_path: Path) -> None:
    owner_only = tmp_path / "owner-only"
    owner_only.mkdir()
    os.chmod(owner_only, 0o700)
    assert verify_private_directory(str(owner_only), windows=False) is None

    shared = tmp_path / "shared"
    shared.mkdir()
    os.chmod(shared, 0o755)
    reason = verify_private_directory(str(shared), windows=False)
    assert reason is not None and "other users" in reason

    # Windows: exact SID comparison - never account-name suffix matching.
    # The current user, SYSTEM and Administrators are permitted; anything
    # else (localized names cannot confuse this) is refused fail-closed.
    good = _acl(USER_SID, SYSTEM_SID, ADMIN_SID)
    assert (
        verify_private_directory(
            str(owner_only),
            windows=True,
            user_sid=USER_SID,
            acl_provider=lambda _p: good,
            reparse_checker=lambda _p: False,
        )
        is None
    )
    everyone = _acl(USER_SID, "s-1-1-0")
    reason = verify_private_directory(
        str(owner_only),
        windows=True,
        user_sid=USER_SID,
        acl_provider=lambda _p: everyone,
        reparse_checker=lambda _p: False,
    )
    assert reason is not None and "s-1-1-0" in reason

    # Ownership must be the current user (or SYSTEM/Administrators).
    reason = verify_private_directory(
        str(owner_only),
        windows=True,
        user_sid=USER_SID,
        acl_provider=lambda _p: _acl(USER_SID, owner="s-1-5-21-9-9-9-500"),
        reparse_checker=lambda _p: False,
    )
    assert reason is not None and "owner" in reason

    # Inheritance must be disabled (explicit ACEs only).
    reason = verify_private_directory(
        str(owner_only),
        windows=True,
        user_sid=USER_SID,
        acl_provider=lambda _p: _acl(USER_SID, protected=False),
        reparse_checker=lambda _p: False,
    )
    assert reason is not None and "inherits" in reason

    # A reparse point is refused before any ACL reading.
    reason = verify_private_directory(
        str(owner_only),
        windows=True,
        user_sid=USER_SID,
        acl_provider=lambda _p: good,
        reparse_checker=lambda _p: True,
    )
    assert reason is not None and "reparse" in reason

    # An ACL that cannot be established fails closed.
    assert (
        verify_private_directory(
            str(owner_only),
            windows=True,
            user_sid=USER_SID,
            acl_provider=lambda _p: None,
            reparse_checker=lambda _p: False,
        )
        is not None
    )
    # An unestablishable current-user SID fails closed.
    assert (
        verify_private_directory(
            str(owner_only),
            windows=True,
            user_sid="",
            acl_provider=lambda _p: good,
            reparse_checker=lambda _p: False,
        )
        is not None
    )
    assert verify_private_directory(str(tmp_path / "missing"), windows=False) is not None
    assert (
        verify_private_directory(
            str(owner_only),
            windows=False,
            reparse_checker=lambda _p: True,
        )
        is not None
    )


def test_whispercpp_refuses_unverified_private_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aether.voice.audio import stt as stt_module

    monkeypatch.setattr(stt_module, "_WINDOWS", True)
    monkeypatch.setattr(stt_module, "_current_user_sid", lambda: USER_SID)
    private = tmp_path / "stt-private"
    private.mkdir()
    with pytest.raises(ValueError, match="required on Windows"):
        stt_module.WhisperCppSTT()
    with pytest.raises(ValueError, match="ACL grants access"):
        stt_module.WhisperCppSTT(
            wav_dir=str(private),
            acl_provider=lambda _p: _acl(USER_SID, "s-1-1-0"),
        )
    with pytest.raises(ValueError, match="ACL could not be established"):
        stt_module.WhisperCppSTT(wav_dir=str(private), acl_provider=lambda _p: None)
    stt = stt_module.WhisperCppSTT(
        wav_dir=str(private),
        acl_provider=lambda _p: _acl(USER_SID, SYSTEM_SID, ADMIN_SID),
    )
    assert stt._wav_dir == str(private)
    assert stt.owned_temporary_resources() == ()

def test_whispercpp_ephemeral_wav_stays_in_the_private_directory_and_is_deleted(
    tmp_path: Path,
) -> None:
    private = tmp_path / "stt-private"
    private.mkdir()
    os.chmod(private, 0o700)
    runner = _Runner(json.dumps({"text": "open the projects folder"}).encode())
    stt = _stt_with_runner(runner, tmp_path, wav_dir=str(private))
    result = stt.transcribe(
        _closed_segment(),
        session_id="s-1",
        generation=1,
        mode=CommandMode.COMMAND,
        language="en",
        detect_language=False,
    )
    assert result.text == "open the projects folder"
    # The WAV was created INSIDE the reviewed private directory ...
    assert runner.wav_paths and runner.wav_paths[0].startswith(str(private))
    # ... and deleted by exact path afterwards: nothing lingers, and no
    # wildcard cleanup is ever involved.
    assert list(private.iterdir()) == []

    # Owned ephemeral resources are tracked and drain on settlement.
    assert stt.owned_temporary_resources() == ()
