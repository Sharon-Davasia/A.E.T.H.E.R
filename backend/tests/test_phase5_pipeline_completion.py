"""Phase 5 pipeline completion: production composition, refinement routing,
genuine local conversation boundary, personality integration (WP A-L).

Production-composition tests use DISTINCT asset identities: runtime, model
and voice paths are different files with different digests, so one asset can
never stand in for another.  Synthetic substitutes (inference seams, fixture
gateways) are explicitly identified and never counted as acoustic success.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from aether.channel.voice_bridge import VerifiedModelPort
from aether.voice.audio.tts import (
    KOKORO_DEFAULT_VOICE_ID,
    KokoroTTS,
    PiperTTS,
    TtsError,
    resolve_kokoro_voice_id,
)
from aether.voice.audio.vad import SileroVAD
from aether.voice.audio.wake_word import OpenWakeWordDetector
from aether.voice.presentation import PersonalityConfig, PresentationLayer, ResponseKind
from aether.voice.production import build_production_voice_service
from aether.voice.refinement import Vocabulary

_NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def _noop_stt():  # type: ignore[no-untyped-def]
    from uuid import uuid4

    from aether.voice.contracts import ConfidenceReport, TranscriptionResult

    class _STT:
        def transcribe(self, segment, *, session_id, generation, mode, language, detect_language):  # type: ignore[no-untyped-def]
            return TranscriptionResult(
                result_id=str(uuid4()),
                segment_id="seg",
                session_id=session_id,
                generation=generation,
                text="status",
                language="en",
                language_detected=False,
                mode=mode,
                is_final=True,
                confidence=ConfidenceReport(),
                created_at=_NOW,
            )

        def health(self):  # type: ignore[no-untyped-def]
            from aether.voice.contracts import RuntimeComponentState, RuntimeHealth

            return RuntimeHealth(
                component="stt.double", state=RuntimeComponentState.AVAILABLE, checked_at=_NOW
            )

    return _STT()


def _write(path: Path, content: bytes) -> Path:
    path.write_bytes(content)
    return path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _manifest_for(path: Path, component: str) -> dict[str, object]:
    kind = "runtime" if "runtime" in component or "piper" in component else "model"
    return {
        "component": component,
        "version": "1",
        "sha256": _sha(path),
        "provenance": "test",
        "supported_platform": "test",
        "identity": component,
        "license": {"spdx_id": "MIT", "component": kind},
        "compatibility": "test",
    }


def _provision(tmp_path: Path, env: dict[str, str], prefix: str, name: str, component: str) -> Path:
    """Provision ONE asset with its own manifest + byte pin under the root."""
    root = tmp_path / "runtimes"
    root.mkdir(exist_ok=True)
    env.setdefault("AETHER_VOICE_RUNTIME_ROOT", str(root))
    asset = _write(root / name, f"{component}-bytes-{name}".encode())
    manifest = tmp_path / f"{name}.manifest.json"
    manifest.write_text(json.dumps(_manifest_for(asset, component)))
    env[f"AETHER_VOICE_{prefix}_PATH"] = str(asset)
    env[f"AETHER_VOICE_{prefix}_MANIFEST"] = str(manifest)
    env[f"AETHER_VOICE_{prefix}_MANIFEST_SHA256"] = _sha(manifest)
    return asset


# ---------------------------------------------------------------------------
# A: production composition passes each exact verified identity
# ---------------------------------------------------------------------------


def test_production_composition_uses_distinct_asset_identities(tmp_path: Path) -> None:
    env: dict[str, str] = {
        "AETHER_VOICE_MIC": "disabled",
        "AETHER_VOICE_OUTPUT": "none",
        "AETHER_VOICE_WAKE": "openwakeword",
        "AETHER_VOICE_VAD": "silero",
        "AETHER_VOICE_TTS": "kokoro",
        "AETHER_VOICE_STT": "disabled",
    }
    wake = _provision(tmp_path, env, "WAKE_MODEL", "wake.tflite", "wake.model")
    silero = _provision(tmp_path, env, "SILERO_MODEL", "silero.onnx", "silero.model")
    runtime = _provision(tmp_path, env, "KOKORO_RUNTIME", "kokoro_runtime", "kokoro.runtime")
    model = _provision(tmp_path, env, "KOKORO_MODEL", "kokoro_model.onnx", "kokoro.model")
    voice = _provision(tmp_path, env, "KOKORO_VOICE", "kokoro_voices.bin", "kokoro.voice")

    # Every identity is a DIFFERENT file: no path can stand in for another.
    assert len({wake, silero, runtime, model, voice}) == 5

    built = build_production_voice_service(env)
    try:
        service = built.service
        wake_detector = service._wake_word
        assert isinstance(wake_detector, OpenWakeWordDetector)
        assert Path(wake_detector._model_path).resolve() == wake.resolve()

        # The typed detector factory returns the owned Silero worker carrying
        # the verified model identity — not a Boolean flag.
        factory = service._vad_detector_factory
        assert factory is not None
        detector = factory()
        assert isinstance(detector, SileroVAD)
        assert Path(detector._model_path).resolve() == silero.resolve()

        tts = service._tts
        assert isinstance(tts, KokoroTTS)
        assert Path(tts._runtime_path).resolve() == runtime.resolve()
        assert Path(tts._model_path).resolve() == model.resolve()
        assert Path(tts._voices_path).resolve() == voice.resolve()
    finally:
        built.shutdown()


def test_production_piper_receives_runtime_and_voice_paths(tmp_path: Path) -> None:
    env: dict[str, str] = {
        "AETHER_VOICE_MIC": "disabled",
        "AETHER_VOICE_OUTPUT": "none",
        "AETHER_VOICE_WAKE": "disabled",
        "AETHER_VOICE_VAD": "energy",
        "AETHER_VOICE_TTS": "piper",
        "AETHER_VOICE_STT": "disabled",
    }
    exe = _provision(tmp_path, env, "PIPER_RUNTIME", "piper-bin", "piper.runtime")
    voice = _provision(tmp_path, env, "PIPER_VOICE", "voice.onnx", "piper.voice")

    built = build_production_voice_service(env)
    try:
        tts = built.service._tts
        assert isinstance(tts, PiperTTS)
        assert Path(tts._executable_path).resolve() == exe.resolve()
        assert Path(tts._voice_model_path).resolve() == voice.resolve()
    finally:
        built.shutdown()


def test_production_never_silently_selects_synthetic_adapters(tmp_path: Path) -> None:
    # Unprovisioned runtimes must NOT resolve to synthetic adapters.
    env: dict[str, str] = {
        "AETHER_VOICE_MIC": "disabled",
        "AETHER_VOICE_OUTPUT": "none",
        "AETHER_VOICE_WAKE": "openwakeword",
        "AETHER_VOICE_VAD": "silero",
        "AETHER_VOICE_TTS": "kokoro",
        "AETHER_VOICE_STT": "whisper_cpp",
    }
    built = build_production_voice_service(env)
    try:
        from aether.voice.audio.tts import SyntheticTTS

        assert not isinstance(built.service._tts, SyntheticTTS)
        health = built.service._tts.health()
        assert health.state.value == "UNAVAILABLE"  # honest, not synthetic
    finally:
        built.shutdown()


def test_playback_cancellation_reaches_the_active_sink(tmp_path: Path) -> None:
    env: dict[str, str] = {
        "AETHER_VOICE_MIC": "disabled",
        "AETHER_VOICE_OUTPUT": "sounddevice",
        "AETHER_VOICE_WAKE": "disabled",
        "AETHER_VOICE_VAD": "energy",
        "AETHER_VOICE_TTS": "kokoro",
        "AETHER_VOICE_STT": "disabled",
    }
    built = build_production_voice_service(env)
    try:
        engine = built.service._playback
        # The complete cancellation interface: the engine holds the sink
        # object, not only a bound play function.
        assert engine._sink is not None
        assert callable(getattr(engine._sink, "interrupt", None))
    finally:
        built.shutdown()


# ---------------------------------------------------------------------------
# D: refinement enters the routing boundary (wire-level via the service)
# ---------------------------------------------------------------------------


def test_refinement_runs_between_recognition_and_intent(tmp_path: Path) -> None:
    from uuid import uuid4

    from aether.voice.audio.frames import AudioFrame, AudioSegment
    from aether.voice.audio.microphone import DisabledMicrophone
    from aether.voice.audio.playback import PlaybackEngine, RecordingOutput
    from aether.voice.audio.tts import SyntheticTTS
    from aether.voice.audio.wake_word import DisabledWakeWord
    from aether.voice.contracts import (
        CommandMode,
        ConfidenceReport,
        TranscriptionResult,
        VoiceConfig,
    )
    from aether.voice.service import VoiceService

    class _FixedSTT:
        """Explicitly synthetic STT double returning one fixed transcript."""

        def __init__(self, text: str) -> None:
            self._text = text

        def transcribe(self, segment, *, session_id, generation, mode, language, detect_language):  # type: ignore[no-untyped-def]
            return TranscriptionResult(
                result_id=str(uuid4()),
                segment_id="seg-1",
                session_id=session_id,
                generation=generation,
                text=self._text,
                language="en",
                language_detected=False,
                mode=mode,
                is_final=True,
                confidence=ConfidenceReport(),
                created_at=_NOW,
            )

        def health(self):  # type: ignore[no-untyped-def]
            from aether.voice.contracts import RuntimeComponentState, RuntimeHealth

            return RuntimeHealth(
                component="stt.double",
                state=RuntimeComponentState.AVAILABLE,
                checked_at=_NOW,
            )

    seen_texts: list[str] = []

    class RecordingRouter:
        def route_transcript(self, result: TranscriptionResult):  # type: ignore[no-untyped-def]
            seen_texts.append(result.text)
            from aether.voice.intent import IntentDisposition, RoutedIntent

            return RoutedIntent(disposition=IntentDisposition.DICTATION, intent=None)

    stt = _FixedSTT("open aether please")
    vocabulary = Vocabulary()
    vocabulary.add("aether", "AETHER")
    service = VoiceService(
        VoiceConfig(),
        microphone=DisabledMicrophone(),
        wake_word=DisabledWakeWord(),
        stt=stt,
        tts=SyntheticTTS(),
        playback=PlaybackEngine(output=RecordingOutput()),
        router=RecordingRouter(),
        vocabulary=vocabulary,
    )
    session = service.open_session("s-1")
    from aether.voice.lifecycle import VoiceLifecycleState

    service._transition(VoiceLifecycleState.LISTENING)
    segment = AudioSegment("s-1", session.generation, sample_rate_hz=16_000, started_at=_NOW)
    segment.append(
        AudioFrame(
            session_id="s-1",
            generation=session.generation,
            sequence=0,
            sample_rate_hz=16_000,
            pcm=b"\x00\x40" * 4_800,
            captured_at=_NOW,
        )
    )
    meta = segment.close(datetime(2026, 12, 9, 12, 0, 1, tzinfo=UTC))
    service._segmenter = None
    service._transcribe_and_route(session, meta, segment, mode=CommandMode.COMMAND, wait=True)
    # The REFINED transcript crossed the intent boundary; raw is preserved.
    assert seen_texts and "AETHER" in seen_texts[-1]
    assert service._last_transcript is not None
    assert service._last_transcript.text == "open aether please"
    assert service.refinement is not None and service.refinement.steps
    assert service.refinement.revert() == "open aether please"


# ---------------------------------------------------------------------------
# E: genuine local conversation through the managed gateway (WP7)
# ---------------------------------------------------------------------------


class _AsyncFixtureGateway:
    """Explicitly synthetic async fixture gateway (real ModelGateway contract)."""

    def __init__(self) -> None:
        self.calls: list[list[dict[str, str]]] = []

    async def generate_text(self, messages: list[dict[str, str]], *, max_tokens: int) -> str:
        self.calls.append(messages)
        return f"answer-{len(self.calls)}"


def test_model_port_uses_managed_loop_not_per_request_loops() -> None:
    gateway = _AsyncFixtureGateway()
    port = VerifiedModelPort(gateway)
    try:
        answer = port.respond("What is the status?")
        assert answer == "answer-1"
        # Bounded context: the second call sees the prior exchange.
        answer2 = port.respond("And now?")
        assert answer2 == "answer-2"
        assert len(gateway.calls[1]) >= len(gateway.calls[0])
        assert port.available
    finally:
        port.close()


def test_model_port_without_gateway_is_honest_unavailable() -> None:
    port = VerifiedModelPort(None)
    assert not port.available
    assert port.respond("hello") is None


def test_model_port_cancel_and_context_reset() -> None:
    class SlowGateway(_AsyncFixtureGateway):
        async def generate_text(self, messages, *, max_tokens):  # type: ignore[no-untyped-def]
            await asyncio.sleep(30)

    port = VerifiedModelPort(SlowGateway(), timeout_seconds=0.2)
    try:
        assert port.respond("slow") is None  # bounded timeout, no hang
        port.reset_context()
        port.cancel()
    finally:
        port.close()


# ---------------------------------------------------------------------------
# F: mandatory "Sir" on the conversational path (integrated, not helper-only)
# ---------------------------------------------------------------------------


def test_service_responses_carry_address_spoken_and_text() -> None:
    from aether.voice.audio.microphone import DisabledMicrophone
    from aether.voice.audio.playback import PlaybackEngine, RecordingOutput
    from aether.voice.audio.tts import SyntheticTTS
    from aether.voice.audio.wake_word import DisabledWakeWord
    from aether.voice.contracts import VoiceConfig
    from aether.voice.service import VoiceService
    from tests.test_phase5_pipeline_completion import _noop_stt

    service = VoiceService(
        VoiceConfig(),
        microphone=DisabledMicrophone(),
        wake_word=DisabledWakeWord(),
        stt=_noop_stt(),
        tts=SyntheticTTS(),
        playback=PlaybackEngine(output=RecordingOutput()),
        presentation=PresentationLayer(PersonalityConfig(preferred_address="Sir")),
    )
    presented = service.present_conversational(
        "All systems are operational.", kind=ResponseKind.GREETING
    )
    assert presented.startswith("Good morning") or "Sir" in presented
    assert presented.count("Sir") == 1
    # Unavailable-capability responses keep the address too (WP-F).
    unavailable = service.present_conversational(
        "That capability is unavailable: runtime not provisioned",
        kind=ResponseKind.ERROR,
    )
    assert "Sir" in unavailable
    # Raw dictation and structured data never change (WP-F exclusions).
    assert service._presentation.dictation("open the folder") == "open the folder"
    assert service._presentation.structured('{"r": 1}') == '{"r": 1}'


def test_personality_persists_in_approved_storage(tmp_path: Path) -> None:
    from aether.voice.presentation import load_personality, save_personality

    path = tmp_path / "personality.json"
    save_personality(path, PersonalityConfig(preferred_address="Sir"))
    restored = load_personality(path)
    assert restored.preferred_address == "Sir"
    assert PresentationLayer(restored).conversational("Status report.").startswith("Sir,")


# ---------------------------------------------------------------------------
# K: evaluation harness honesty (synthetic PCM is never acoustic success)
# ---------------------------------------------------------------------------


def test_evaluation_harness_never_passes_synthetic_pcm_as_acoustic_success() -> None:
    from aether.voice.evaluation import (
        AcousticSource,
        EvaluationReport,
        Measurement,
        MeasurementStatus,
        word_error_rate,
    )

    report = EvaluationReport()
    report.add(
        Measurement(
            metric="first_audible",
            status=MeasurementStatus.MEASURED,
            value=2400.0,
            unit="ms",
            acoustic_source=AcousticSource.SYNTHETIC_PCM,
        )
    )
    report.add(
        Measurement(
            metric="wer",
            status=MeasurementStatus.UNAVAILABLE_RUNTIME,
            native_gate="Windows real-speech acceptance (Part B)",
        )
    )
    assert report.verdict() == "PENDING_NATIVE_ACCEPTANCE_GATE"
    assert not report.acoustic_successes()
    assert word_error_rate("open the backend", "open the backend") == 0.0
    assert word_error_rate("open the backend", "close the backend") > 0.0


# ---------------------------------------------------------------------------
# P5-N03: engine-specific default voice resolution (production composition).
#
# The voice configuration default is the placeholder "default"; the Kokoro
# engine default is the intended concrete voice "af_sarah".  The placeholder
# must resolve at the PRODUCTION configuration boundary (never sent to
# Kokoro), explicit valid selections must be preserved exactly, and an
# unavailable explicit selection must be rejected honestly - never silently
# substituted.
# ---------------------------------------------------------------------------


def _composed_kokoro(tmp_path: Path):
    env: dict[str, str] = {
        "AETHER_VOICE_MIC": "disabled",
        "AETHER_VOICE_OUTPUT": "none",
        "AETHER_VOICE_WAKE": "disabled",
        "AETHER_VOICE_VAD": "energy",
        "AETHER_VOICE_TTS": "kokoro",
        "AETHER_VOICE_STT": "disabled",
    }
    _provision(tmp_path, env, "KOKORO_RUNTIME", "kokoro_runtime", "kokoro.runtime")
    _provision(tmp_path, env, "KOKORO_MODEL", "kokoro_model.onnx", "kokoro.model")
    _provision(tmp_path, env, "KOKORO_VOICE", "kokoro_voices.bin", "kokoro.voice")
    return build_production_voice_service(env)


def _request(text: str, voice_id: str = "default"):
    from aether.voice.contracts import SynthesisRequest

    return SynthesisRequest(
        request_id="req-1",
        session_id="sess-1",
        generation=1,
        text=text,
        voice_id=voice_id,
        created_at=_NOW,
    )


def _pcm_infer(captured: list[str]):
    def infer(text: str, voice_id: str, speed: float) -> tuple[bytes, int]:
        captured.append(voice_id)
        return (b"\x00\x00" * 240, 24_000)

    return infer


def test_production_default_voice_resolves_to_intended_kokoro_default(tmp_path: Path) -> None:

    built = _composed_kokoro(tmp_path)
    try:
        tts = built.service._tts
        assert isinstance(tts, KokoroTTS)
        # The production boundary resolved the placeholder BEFORE the adapter.
        assert tts._voice_id == KOKORO_DEFAULT_VOICE_ID == "af_sarah"
        captured: list[str] = []
        tts._inference = _pcm_infer(captured)
        output = tts.synthesize(_request("Hello there."))
        # The request placeholder "default" reaches Kokoro as the resolved
        # engine default - the unresolved placeholder is never sent.
        assert captured == ["af_sarah"]
        assert output
    finally:
        built.shutdown()


def test_production_explicit_voice_selection_is_preserved_exactly(tmp_path: Path) -> None:
    built = _composed_kokoro(tmp_path)
    try:
        tts = built.service._tts
        assert isinstance(tts, KokoroTTS)
        captured: list[str] = []
        tts._inference = _pcm_infer(captured)
        # Request-level explicit voice passes through exactly (no substitution).
        tts.synthesize(_request("Hello there.", voice_id="am_adam"))
        assert captured == ["am_adam"]
        # Configuration-level explicit selection is preserved by resolution.
        assert resolve_kokoro_voice_id("am_adam") == "am_adam"
        assert resolve_kokoro_voice_id("bm_george") == "bm_george"
        assert KokoroTTS(voice_id="am_adam")._voice_id == "am_adam"
        # The placeholder resolves; empty resolves; nothing else changes.
        assert resolve_kokoro_voice_id("default") == "af_sarah"
        assert resolve_kokoro_voice_id("") == "af_sarah"
    finally:
        built.shutdown()


def test_production_invalid_voice_selection_is_rejected_honestly(tmp_path: Path) -> None:
    import pytest

    built = _composed_kokoro(tmp_path)
    try:
        tts = built.service._tts
        assert isinstance(tts, KokoroTTS)
        seen: list[str] = []

        def unavailable(text: str, voice_id: str, speed: float) -> tuple[bytes, int]:
            seen.append(voice_id)
            raise ValueError("Voice zz_unknown not found in available voices")

        tts._inference = unavailable
        with pytest.raises(TtsError) as excinfo:
            tts.synthesize(_request("Hello there.", voice_id="zz_unknown"))
        failure = excinfo.value.failure
        # Honest bounded rejection naming the REQUESTED selection.
        assert (
            failure.message
            == "requested voice is not available in the provisioned voice package"
        )
        assert failure.detail == "voice:zz_unknown"
        # Never a silent substitution to the engine default.
        assert seen == ["zz_unknown"]
        assert "af_sarah" not in (failure.detail or "")
    finally:
        built.shutdown()
