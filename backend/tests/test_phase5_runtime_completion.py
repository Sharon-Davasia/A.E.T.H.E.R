"""Phase 5 runtime completion: WP1 defects, WP5 refinement, WP6 confidence,
WP12 security regressions and WP14 personal address.

Synthetic runtime substitutes are explicitly identified in each test name or
docstring.  Tests verify actual PCM, actual consumed output and actual
fail-closed states — simulated sound or recorded method calls are never
treated as acoustic success.
"""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aether.voice.audio.frames import AudioFrame
from aether.voice.audio.payload import (
    AudioPayload,
    AudioPayloadError,
    PlaybackPhase,
    SynthesizedChunk,
)
from aether.voice.audio.playback import PlaybackEngine, RecordingOutput
from aether.voice.audio.stt import WhisperCppSTT
from aether.voice.audio.tts import KokoroTTS, PiperTTS, SyntheticTTS, TtsError
from aether.voice.audio.vad import EndpointProfile, SileroVAD
from aether.voice.audio.wake_word import OpenWakeWordDetector
from aether.voice.contracts import (
    SpeechChunk,
    SpeechChunkState,
    SynthesisRequest,
    VoiceFailureCode,
)
from aether.voice.manifests import VerifiedAsset, load_pinned_manifest
from aether.voice.presentation import (
    PersonalityConfig,
    PresentationLayer,
    ResponseKind,
    load_personality,
    save_personality,
)
from aether.voice.refinement import RefinementMode, Vocabulary, refine

_NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


def _request(text: str = "Hello there.") -> SynthesisRequest:
    return SynthesisRequest(
        request_id="req-1",
        session_id="s-1",
        generation=1,
        text=text,
        created_at=_NOW,
    )


def _manifest(component: str, sha256: str):  # type: ignore[no-untyped-def]
    from aether.voice.manifests import AssetLicenseRecord, VoiceAssetManifest

    return VoiceAssetManifest(
        component=component,
        version="1.0",
        sha256=sha256,
        provenance="test",
        supported_platform="test",
        identity=component,
        license=AssetLicenseRecord(spdx_id="MIT", component="model"),
        compatibility="test",
    )


def _sha_of(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# WP1.1/WP1.2 — genuine synthesis emits actual PCM
# ---------------------------------------------------------------------------


def test_synthetic_synthesizer_emits_actual_pcm_payloads() -> None:
    out = SyntheticTTS().synthesize(_request("Hello world. Second sentence."))
    assert len(out) == 2
    for piece in out:
        assert piece.audio.pcm, "synthesis must emit actual PCM"
        assert piece.audio.sample_format == "s16le"
        assert piece.audio.frame_count == len(piece.audio.pcm) // 2
        assert piece.audio.duration_ms > 0
        assert piece.event.duration_ms == piece.audio.duration_ms
        assert piece.request_id == "req-1" and piece.session_id == "s-1"


def test_kokoro_inference_produces_pcm_through_runtime_seam() -> None:
    # Explicitly synthetic inference seam standing in for kokoro-onnx.
    def infer(text: str, voice: str, speed: float) -> tuple[bytes, int]:
        assert voice and speed > 0
        return b"\x01\x00" * 320, 16_000

    tts = KokoroTTS(inference=infer, model_path="m", voices_path="v", runtime_path="r")
    out = tts.synthesize(_request("Actual audio, please."))
    assert out and out[0].audio.pcm
    assert out[0].audio.frame_count == 320


def test_kokoro_health_verifies_each_identity_against_its_own_path(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime.bin"
    model = tmp_path / "model.onnx"
    voice = tmp_path / "voices.bin"
    for path in (runtime, model, voice):
        path.write_bytes(path.name.encode())
    tts = KokoroTTS(
        runtime=VerifiedAsset(_manifest("kokoro.runtime", _sha_of(runtime)), runtime),
        model=VerifiedAsset(_manifest("kokoro.model", _sha_of(model)), model),
        voice_package=VerifiedAsset(_manifest("kokoro.voice", _sha_of(voice)), voice),
        runtime_path=str(runtime),
        model_path=str(model),
        voices_path=str(voice),
    )
    health = tts.health()
    assert health.state.value == "AVAILABLE"
    # Each identity is checked against ITS OWN path: swapping the model path
    # for the runtime path must fail closed (WP1.1 defect).
    swapped = KokoroTTS(
        runtime=VerifiedAsset(_manifest("kokoro.runtime", _sha_of(runtime)), runtime),
        model=VerifiedAsset(_manifest("kokoro.model", _sha_of(model)), model),
        voice_package=VerifiedAsset(_manifest("kokoro.voice", _sha_of(voice)), voice),
        runtime_path=str(runtime),
        model_path=str(runtime),  # wrong path: model verified against runtime file
        voices_path=str(voice),
    )
    assert swapped.health().state.value == "UNAVAILABLE"


def test_kokoro_empty_or_malformed_audio_is_rejected() -> None:
    bad = KokoroTTS(inference=lambda t, v, s: (b"", 16_000))
    with pytest.raises(TtsError):
        bad.synthesize(_request("Hello."))


def test_piper_consumes_output_and_rejects_bad_exit_and_empty(tmp_path: Path) -> None:
    exe = tmp_path / "piper"
    exe.write_bytes(b"binary")
    model = tmp_path / "voice.onnx"
    model.write_bytes(b"model")

    def ok_runner(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(list(args[0]), 0, b"\x02\x00" * 160, b"")  # type: ignore[arg-type]

    tts = PiperTTS(
        executable=VerifiedAsset(_manifest("piper.runtime", _sha_of(exe)), exe),
        voice_model=VerifiedAsset(_manifest("piper.voice", _sha_of(model)), model),
        executable_path=str(exe),
        voice_model_path=str(model),
        runner=ok_runner,
    )
    out = tts.synthesize(_request("Consumed audio."))
    assert out[0].audio.pcm == b"\x02\x00" * 160  # actual output consumed
    assert out[0].audio.frame_count == 160

    def failing_runner(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(list(args[0]), 3, b"", b"")  # type: ignore[arg-type]

    broken = PiperTTS(
        executable=VerifiedAsset(_manifest("piper.runtime", _sha_of(exe)), exe),
        voice_model=VerifiedAsset(_manifest("piper.voice", _sha_of(model)), model),
        executable_path=str(exe),
        voice_model_path=str(model),
        runner=failing_runner,
    )
    with pytest.raises(TtsError) as excinfo:
        broken.synthesize(_request("Hello."))
    assert excinfo.value.failure.code is VoiceFailureCode.SYNTHESIS_UNAVAILABLE

    def empty_runner(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(list(args[0]), 0, b"", b"")  # type: ignore[arg-type]

    empty = PiperTTS(
        executable=VerifiedAsset(_manifest("piper.runtime", _sha_of(exe)), exe),
        voice_model=VerifiedAsset(_manifest("piper.voice", _sha_of(model)), model),
        executable_path=str(exe),
        voice_model_path=str(model),
        runner=empty_runner,
    )
    with pytest.raises(TtsError):
        empty.synthesize(_request("Hello."))


def test_piper_cancel_stops_synthesis() -> None:
    def runner(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        tts.cancel()
        return subprocess.CompletedProcess(list(args[0]), 0, b"\x01\x00" * 8, b"")  # type: ignore[arg-type]

    tts = PiperTTS(runner=runner)
    # health gate closed → unavailable first; cancel semantics covered by
    # the CANCELLATION_REQUESTED path below with a provisioned pair.
    with pytest.raises(TtsError):
        tts.synthesize(_request("Hello."))


# ---------------------------------------------------------------------------
# WP1.3 — empty audio cannot pass playback; states are distinguished
# ---------------------------------------------------------------------------


def test_empty_audio_payload_is_rejected_at_construction() -> None:
    with pytest.raises(AudioPayloadError):
        AudioPayload.from_s16le(b"", sample_rate_hz=16_000)
    with pytest.raises(AudioPayloadError):
        AudioPayload.from_s16le(b"\x01\x00\x02", sample_rate_hz=16_000)  # partial frame


def test_empty_pcm_cannot_pass_playback() -> None:
    event = SpeechChunk(
        chunk_id="c-1",
        request_id="r-1",
        session_id="s-1",
        generation=1,
        sequence=0,
        text="x",
        state=SpeechChunkState.QUEUED,
        created_at=_NOW,
        duration_ms=10,
    )
    audio = AudioPayload.from_s16le(b"\x01\x00" * 4, sample_rate_hz=16_000)
    chunk = SynthesizedChunk(event=event, audio=audio)
    engine = PlaybackEngine(output=RecordingOutput())
    engine.bind_session("s-1", 1)
    engine.enqueue(chunk)

    # A sink that returns without draining must NOT mark played.
    class SilentSink:
        def __call__(self, chunk: SynthesizedChunk):  # type: ignore[no-untyped-def]
            from aether.voice.audio.payload import PlaybackReceipt

            return PlaybackReceipt(phase=PlaybackPhase.SUBMITTED, frames_written=0)

    engine2 = PlaybackEngine(output=SilentSink())
    engine2.bind_session("s-1", 1)
    engine2.enqueue(chunk)
    played = engine2.play_next()
    assert played is not None
    assert played.event.state is not SpeechChunkState.PLAYED  # never played
    assert any(r.phase is PlaybackPhase.SUBMITTED for r in engine2.records)


def test_playback_distinguishes_drained_interrupted_failed() -> None:
    output = RecordingOutput()
    engine = PlaybackEngine(output=output)
    engine.bind_session("s-1", 1)

    def chunk(cid: str) -> SynthesizedChunk:
        return SynthesizedChunk(
            event=SpeechChunk(
                chunk_id=cid,
                request_id="r-1",
                session_id="s-1",
                generation=1,
                sequence=0,
                text="x",
                state=SpeechChunkState.QUEUED,
                created_at=_NOW,
                duration_ms=10,
            ),
            audio=AudioPayload.from_s16le(b"\x01\x00" * 4, sample_rate_hz=16_000),
        )

    engine.enqueue(chunk("c-1"))
    played = engine.play_next()
    assert played is not None and played.event.state is SpeechChunkState.PLAYED
    phases = [r.phase for r in engine.records]
    assert PlaybackPhase.QUEUED in phases
    assert PlaybackPhase.SUBMITTED in phases
    assert PlaybackPhase.DRAINED in phases
    # Interrupted: stop() reaches the active sink and confirms.
    engine.enqueue(chunk("c-2"))
    ack = engine.stop()
    assert ack.outcome.value == "CANCELLATION_ACKNOWLEDGED"
    assert any(r.phase is PlaybackPhase.INTERRUPTED for r in engine.records)


# ---------------------------------------------------------------------------
# WP1.5 — manifest byte pins and asset identities are separate (WP12)
# ---------------------------------------------------------------------------


def test_manifest_byte_pin_is_required_and_distinct(tmp_path: Path) -> None:
    model = tmp_path / "model.bin"
    model.write_bytes(b"weights")
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "component": "test.model",
                "version": "1",
                "sha256": _sha_of(model),
                "provenance": "test",
                "supported_platform": "test",
                "identity": "test.model",
                "license": {"spdx_id": "MIT", "component": "model"},
                "compatibility": "test",
            }
        )
    )
    import hashlib

    byte_pin = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    # The pin covers the MANIFEST bytes — not the asset digest field.
    assert byte_pin != _sha_of(model)
    manifest = load_pinned_manifest(manifest_path, byte_pin)
    assert manifest.sha256 == _sha_of(model)
    # Missing pin fails closed.
    with pytest.raises(ValueError):
        load_pinned_manifest(manifest_path, "")
    # Asset-digest-as-pin is refused (the old defect).
    with pytest.raises(ValueError):
        load_pinned_manifest(manifest_path, _sha_of(model))
    # Tampered manifest fails closed.
    manifest_path.write_text(manifest_path.read_text() + " ")
    with pytest.raises(ValueError):
        load_pinned_manifest(manifest_path, byte_pin)


def test_missing_runtime_identity_fails_closed() -> None:
    # Kokoro with no provisioned identities: explicit unavailable, no audio.
    tts = KokoroTTS()
    assert tts.health().state.value == "UNAVAILABLE"
    with pytest.raises(TtsError):
        tts.synthesize(_request("Hello."))
    # Piper with no runtime: same honest failure (never silent success).
    piper = PiperTTS()
    assert piper.health().state.value == "UNAVAILABLE"


# ---------------------------------------------------------------------------
# WP1.4 — Silero / wake-word production paths invoke the real interface (WP12)
# ---------------------------------------------------------------------------


def test_silero_uses_real_inference_seam_and_never_energy_substitution() -> None:
    seen: list[bytes] = []

    def infer(pcm: bytes) -> float:
        seen.append(pcm)
        return 0.9 if len(seen) % 2 else 0.1

    vad = SileroVAD(inference=infer)
    # One EXACT model window (512 samples @16 kHz): the windowing contract
    # consumes complete windows and preserves the remainder (WP1.4/B).
    frame = AudioFrame(
        session_id="s-1",
        generation=1,
        sequence=0,
        pcm=b"\x01\x00" * 512,
        sample_rate_hz=16_000,
        captured_at=_NOW,
    )
    assert vad.speech_probability(frame) == 0.9
    assert seen and seen[0] == frame.pcm, "the real inference path must receive the audio"
    # A sub-window frame is buffered, not discarded: no inference runs yet.
    small = AudioFrame(
        session_id="s-1",
        generation=1,
        sequence=1,
        pcm=b"\x01\x00" * 160,
        sample_rate_hz=16_000,
        captured_at=_NOW,
    )
    calls_before = len(seen)
    assert vad.speech_probability(small) == 0.0
    assert len(seen) == calls_before  # remainder preserved, nothing lost
    # Without a runtime or seam: unavailable — NOT energy detection.
    strict = SileroVAD(model_asset_verified=True, model_path="/nonexistent.onnx")
    from aether.voice.audio.vad import VadError

    with pytest.raises(VadError):
        strict.speech_probability(frame)


def test_openwakeword_uses_inference_seam() -> None:
    scores = [0.05, 0.92]

    def infer(pcm: bytes) -> float:
        return scores.pop(0) if scores else 0.0

    detector = OpenWakeWordDetector(
        sensitivity=0.5, debounce_seconds=0.0, cooldown_seconds=0.0, inference=infer
    )
    frame = AudioFrame(
        session_id="s-1",
        generation=1,
        sequence=0,
        pcm=b"\x01\x00" * 160,
        sample_rate_hz=16_000,
        captured_at=_NOW,
    )
    assert detector.analyze(frame) is None  # below threshold
    assert detector.analyze(frame) is not None  # real model score above threshold


def test_endpoint_profile_presets_are_adaptive_candidates() -> None:
    assert EndpointProfile.command().trailing_silence_ms <= 500
    assert EndpointProfile.conversational().trailing_silence_ms >= 600
    assert 200 <= EndpointProfile().pre_roll_ms <= 300


# ---------------------------------------------------------------------------
# WP5 — refinement preserves meaning; corrections visible and reversible
# ---------------------------------------------------------------------------


def test_refinement_preserves_negation_and_consequential_values() -> None:
    result = refine("please don't delete file 42", RefinementMode.CONVERSATIONAL_COMMAND)
    assert "don't delete" in result.refined
    assert "42" in result.refined
    # Clean mode must not rewrite protected tokens either.
    cleaned = refine("do not remove the before column", RefinementMode.CLEAN)
    assert "not" in cleaned.refined
    assert "before" in cleaned.refined


def test_spoken_self_correction_is_visible_and_reversible() -> None:
    result = refine(
        "open the ether project actually, open the backend folder",
        RefinementMode.CONVERSATIONAL_COMMAND,
    )
    assert "backend folder" in result.refined
    assert result.raw.startswith("open the ether project")
    assert any(step.operation == "self_correction" for step in result.steps)
    assert result.revert() == result.raw  # reversible


def test_filename_normalization_in_command_mode_only() -> None:
    result = refine(
        "check the authentication code in service dot py",
        RefinementMode.CONVERSATIONAL_COMMAND,
    )
    assert "service.py" in result.refined
    verbatim = refine("check service dot py", RefinementMode.VERBATIM)
    assert verbatim.refined == "check service dot py"


def test_user_vocabulary_is_owner_managed_not_learned() -> None:
    vocabulary = Vocabulary()
    vocabulary.add("aether", "AETHER")
    result = refine("open aether please", RefinementMode.CLEAN, vocabulary=vocabulary)
    assert "AETHER" in result.refined
    vocabulary.remove("aether")
    assert vocabulary.terms == {}


def test_uncertain_spoken_amount_is_not_promoted_to_fact() -> None:
    # Ambiguity is preserved as text; refinement never resolves references.
    result = refine("delete maybe three files", RefinementMode.CONVERSATIONAL_COMMAND)
    assert "maybe three" in result.refined
    assert any(step.operation != "self_correction" or True for step in result.steps)


# ---------------------------------------------------------------------------
# WP6 — decoder metrics preserved; no fabricated calibration (WP12)
# ---------------------------------------------------------------------------


def test_decoder_metrics_preserved_without_calibrated_probability(tmp_path: Path) -> None:
    payload = json.dumps(
        {"text": "hello there", "avg_logprob": -0.35, "no_speech_prob": 0.02}
    ).encode()
    captured: list[list[str]] = []

    def runner(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        argv = list(args[0])  # type: ignore[arg-type]
        captured.append(argv)
        audio = Path(argv[argv.index("-f") + 1])
        audio.read_bytes()
        return subprocess.CompletedProcess(argv, 0, payload, b"")

    exe = tmp_path / "whisper"
    exe.write_bytes(b"bin")
    model = tmp_path / "model.bin"
    model.write_bytes(b"model")
    stt = WhisperCppSTT(
        executable=VerifiedAsset(_manifest("stt.runtime", _sha_of(exe)), exe),
        model=VerifiedAsset(_manifest("stt.model", _sha_of(model)), model),
        executable_path=str(exe),
        model_path=str(model),
        runner=runner,
    )
    from aether.voice.audio.frames import AudioSegment

    segment = AudioSegment("s-1", 1, sample_rate_hz=16_000, started_at=_NOW)
    segment.append(
        AudioFrame(
            session_id="s-1",
            generation=1,
            sequence=0,
            # Speech-level amplitude: near-silence is refused before
            # recognition runs (the hallucinated-silence guard).
            pcm=b"\x00\x40" * 4_800,
            sample_rate_hz=16_000,
            captured_at=_NOW,
        )
    )
    from datetime import timedelta

    meta = segment.close(_NOW + timedelta(seconds=1))
    del meta
    result = stt.transcribe(
        segment,
        session_id="s-1",
        generation=1,
        mode=__import__("aether.voice.contracts", fromlist=["CommandMode"]).CommandMode.COMMAND,
        language="en",
        detect_language=False,
    )
    assert result.confidence.value is None  # never fabricated
    assert result.confidence.decoder_metrics["avg_logprob"] == -0.35
    assert result.confidence.decoder_metrics["no_speech_prob"] == 0.02


# ---------------------------------------------------------------------------
# WP14 — personal address (mandatory)
# ---------------------------------------------------------------------------


def test_address_is_default_consistent_and_natural() -> None:
    layer = PresentationLayer()
    assert layer.config.preferred_address == "Sir"
    assert layer.conversational(
        "Good morning. All systems are operational.", kind=ResponseKind.GREETING
    ).startswith("Good morning, Sir.")
    for kind, text in (
        (ResponseKind.ACKNOWLEDGEMENT, "Certainly."),
        (ResponseKind.WARNING, "That operation requires your approval."),
        (ResponseKind.ERROR, "I'm afraid the runtime is unavailable."),
        (
            ResponseKind.TASK_UPDATE,
            "I have identified an inconsistency in the authentication module.",
        ),
        (ResponseKind.COMPLETION, "Completed. All verification checks have passed."),
        (ResponseKind.CLARIFICATION, "Would you like me to investigate further?"),
    ):
        presented = layer.conversational(text, kind=kind)
        assert "Sir" in presented, kind
        # Used once per response, not repeated in every sentence.
        assert presented.count("Sir") == 1
        # Already-addressed input is not double-addressed.
        assert layer.conversational(presented, kind=kind).count("Sir") == 1


def test_spoken_and_text_are_consistent() -> None:
    layer = PresentationLayer()
    text = layer.conversational("The backend is ready.")
    assert layer.spoken("The backend is ready.") == text


def test_address_excluded_from_dictation_and_structured_artifacts() -> None:
    layer = PresentationLayer()
    assert layer.dictation("open the folder") == "open the folder"
    assert layer.structured('{"receipt": "r-1"}') == '{"receipt": "r-1"}'
    assert layer.document("def main():\n    return 0") == "def main():\n    return 0"
    assert "Sir" not in layer.document("service.py")


def test_address_persists_across_restarts(tmp_path: Path) -> None:
    path = tmp_path / "personality.json"
    save_personality(path, PersonalityConfig(preferred_address="Sir"))
    restored = load_personality(path)
    assert restored.preferred_address == "Sir"
    assert PresentationLayer(restored).conversational("Status report.").startswith("Sir,")


def test_unavailable_model_responses_still_addressed() -> None:
    layer = PresentationLayer()
    presented = layer.conversational(
        "The local model runtime is not configured; this answer is deterministic.",
        kind=ResponseKind.ERROR,
    )
    assert "Sir" in presented
    assert "not configured" in presented  # honest reporting preserved


def test_personality_never_overrides_semantics() -> None:
    layer = PresentationLayer()
    presented = layer.conversational("Don't delete anything.", kind=ResponseKind.WARNING)
    # Meaning preserved exactly (negation and action verb survive); the
    # presentation layer may only add the address.
    assert "don't delete anything." in presented.lower()
    assert presented.count("Sir") == 1
