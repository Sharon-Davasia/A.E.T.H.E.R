"""Production voice composition for the authenticated channel service.

This factory builds the operational :class:`~aether.voice.service.VoiceService`
from explicitly provisioned, manifest-verified local runtimes.  It is the
single production composition point: the synthetic adapters in
``aether.voice.audio`` remain available for tests, but production never
selects them implicitly.

Configuration (all optional; absence yields honest UNAVAILABLE health and
degradation to typed interaction — never an automatic download, cloud
fallback or unverified executable):

* ``AETHER_VOICE_MIC``            ``sounddevice`` (default) | ``disabled``
* ``AETHER_VOICE_WAKE``           ``disabled`` (default) | ``energy`` | ``openwakeword``
* ``AETHER_VOICE_VAD``            ``energy`` (default) | ``silero``
* ``AETHER_VOICE_STT``            ``whisper_cpp`` (default) | ``disabled``
* ``AETHER_VOICE_STT_RUNTIME``    path to the whisper.cpp executable
* ``AETHER_VOICE_STT_RUNTIME_MANIFEST`` / ``..._SHA256`` manifest + pin
* ``AETHER_VOICE_STT_MODEL``      path to the GGML model
* ``AETHER_VOICE_STT_MODEL_MANIFEST`` / ``..._SHA256``
* ``AETHER_VOICE_TTS``            ``kokoro`` (default) | ``piper``
* ``AETHER_VOICE_KOKORO_*`` / ``AETHER_VOICE_PIPER_*`` runtime/model/voice
  paths with matching ``*_MANIFEST`` entries.
* ``AETHER_VOICE_OUTPUT``         ``sounddevice`` (default) | ``none``

Every runtime identity is re-verified immediately before its asset is used
(the adapters do this at call time), so substitution between verification
and launch fails closed.  No weights, executables or recordings live in
version control, and nothing here downloads anything.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aether.voice.audio.microphone import (
    DisabledMicrophone,
    MicrophoneAdapter,
    SoundDeviceMicrophone,
)
from aether.voice.audio.playback import PlaybackEngine, SoundDevicePlaybackSink
from aether.voice.audio.stt import SpeechToText, WhisperCppSTT
from aether.voice.audio.tts import (
    KokoroTTS,
    PiperTTS,
    SpeechSynthesizer,
    resolve_kokoro_voice_id,
    synthesizer_for,
)
from aether.voice.audio.vad import SileroVAD
from aether.voice.audio.wake_word import DisabledWakeWord, EnergyWakeWord, OpenWakeWordDetector
from aether.voice.contracts import TtsEngine, VadEngine, VoiceConfig, WakeWordEngine
from aether.voice.followup import FollowUpWindowManager
from aether.voice.manifests import VerifiedAsset, load_pinned_manifest
from aether.voice.notifications import NotificationPolicy
from aether.voice.permissions import MicrophonePermissionController
from aether.voice.service import VoiceService

__all__ = ["ProductionVoiceRuntime", "build_production_voice_service"]


def _manifest_asset(
    env: dict[str, str], prefix: str, path_key: str
) -> tuple[VerifiedAsset | None, str]:
    """Load one asset under the corrected trust model (WP1.5); fail closed.

    * the MANIFEST must be pinned by its independently approved SHA-256 byte
      pin (``{prefix}_MANIFEST_SHA256``) — an absent or mismatched pin is an
      explicit unavailable state, never silently trusted;
    * the asset hash lives INSIDE the manifest and is checked against the
      asset file by :func:`verify_asset` at every use;
    * the asset must sit at a canonical reviewed runtime path: strictly under
      the approved root (``AETHER_VOICE_RUNTIME_ROOT``);
    * no pin is ever created automatically here.
    """
    raw_path = env.get(path_key, "")
    if not raw_path:
        return None, ""
    manifest_path = env.get(f"{prefix}_MANIFEST", "")
    pinned = env.get(f"{prefix}_MANIFEST_SHA256", "").strip()
    approved_root = env.get("AETHER_VOICE_RUNTIME_ROOT", "").strip()
    if not manifest_path or not pinned or not approved_root:
        # Required pin or canonical root absent: explicit unavailable state.
        return None, raw_path
    try:
        root = Path(approved_root).resolve()
        resolved = Path(raw_path).resolve()
        if resolved == root or root not in resolved.parents:
            # Unreviewed dependency substitution: refuse.
            return None, raw_path
        manifest = load_pinned_manifest(Path(manifest_path), pinned)
        return VerifiedAsset(manifest, Path(raw_path)), raw_path
    except Exception:
        return None, raw_path


class ProductionVoiceRuntime:
    """Owned voice runtime resources with explicit shutdown."""

    def __init__(self, service: VoiceService, *, clock: Callable[[], datetime]) -> None:
        self.service = service
        self._clock = clock
        self._closed = False

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        with contextlib.suppress(Exception):
            self.service.shutdown()


def build_production_voice_service(
    env: dict[str, str] | None = None,
    *,
    clock: Callable[[], datetime] | None = None,
    capture_boundary: object | None = None,
) -> ProductionVoiceRuntime:
    """Compose the operational voice pipeline from provisioned local runtimes.

    ``capture_boundary`` is an EXPLICITLY INJECTED synthetic voice-capture
    TEST boundary (P5-N15): ordinary production startup passes nothing, the
    integration test host is its only injection point, and no environment
    switch exists.  When present, ONLY the hardware adapters (microphone,
    wake word, recognition, synthesis, output) are the controlled synthetic
    ones - the service, authority protocol, capture ownership and every
    other subsystem are the real production ones.
    """
    values: dict[str, str] = dict(os.environ if env is None else env)
    now = clock or (lambda: datetime.now(UTC))

    config = VoiceConfig()
    wake_engine = values.get("AETHER_VOICE_WAKE", "disabled").lower()
    if wake_engine == "energy" or wake_engine == "openwakeword":
        config = config.model_copy(update={"wake_word_engine": WakeWordEngine.OPENWAKEWORD})
    vad_engine = values.get("AETHER_VOICE_VAD", "energy").lower()
    if vad_engine == "silero":
        config = config.model_copy(update={"vad_engine": VadEngine.SILERO})
    tts_engine = values.get("AETHER_VOICE_TTS", "kokoro").lower()
    config = config.model_copy(
        update={"tts_engine": TtsEngine.PIPER if tts_engine == "piper" else TtsEngine.KOKORO}
    )

    permissions = MicrophonePermissionController(clock=now)

    # Capture: production capture lives in this Python process (native
    # capture).  Electron keeps its global media denial; no Chromium
    # microphone permission exception exists (Work Package B1/WP3).
    mic_setting = values.get("AETHER_VOICE_MIC", "sounddevice").lower()
    microphone: MicrophoneAdapter
    if mic_setting == "disabled":
        microphone = DisabledMicrophone(reason="capture disabled by configuration")
    else:
        microphone = SoundDeviceMicrophone(
            permissions,
            sample_rate_hz=config.sample_rate_hz,
            frame_ms=config.frame_ms,
            # P5-N22 (P0-1): the production composition binds the SAME
            # UTC-aware clock the service and permission controller use -
            # frame timestamps, segmentation and release timestamps must be
            # on one timeline.
            clock=now,
        )

    if wake_engine == "openwakeword":
        wake_model, wake_path = _manifest_asset(
            values, "AETHER_VOICE_WAKE_MODEL", "AETHER_VOICE_WAKE_MODEL_PATH"
        )
        wake_word: Any = OpenWakeWordDetector(
            phrase=config.wake_phrase,
            sensitivity=config.wake_sensitivity,
            debounce_seconds=config.wake_debounce_seconds,
            cooldown_seconds=config.wake_cooldown_seconds,
            # Both flags come from the SAME reviewed manifest: the asset is
            # verified and its license record is on file, or neither is true.
            model_asset_verified=wake_model is not None,
            model_license_recorded=wake_model is not None,
            # The exact verified model path is passed to the detector so the
            # inference worker loads THIS reviewed asset (WP-A).
            model_path=wake_path if wake_model is not None else "",
        )
    elif wake_engine == "energy":
        wake_word = EnergyWakeWord()
    else:
        wake_word = DisabledWakeWord()

    # The segmenter is owned by the service (one per session); only its
    # verification state is composed here.  The chosen engine still gates
    # on runtime + verified asset inside ``make_segmenter``.
    silero_model, silero_path = _manifest_asset(
        values, "AETHER_VOICE_SILERO_MODEL", "AETHER_VOICE_SILERO_MODEL_PATH"
    )
    vad_model_verified = vad_engine == "silero" and silero_model is not None
    # Typed detector boundary (WP-A): ONE owned Silero worker with the
    # verified asset and its exact model path; each per-session segmenter
    # reuses it after an explicit lifecycle reset.  The Boolean flag alone
    # never carries runtime identity.
    vad_detector_factory: Callable[[], Any] | None = None
    if vad_engine == "silero" and vad_model_verified:
        owned_silero = SileroVAD(model_asset_verified=True, model_path=silero_path)

        def vad_detector_factory() -> Any:
            owned_silero.reset()
            return owned_silero

    stt_setting = values.get("AETHER_VOICE_STT", "whisper_cpp").lower()
    stt: SpeechToText
    if stt_setting == "disabled":
        from aether.voice.audio.stt import DisabledSTT

        stt = DisabledSTT()
    else:
        stt_runtime, stt_runtime_path = _manifest_asset(
            values, "AETHER_VOICE_STT_RUNTIME", "AETHER_VOICE_STT_RUNTIME_PATH"
        )
        stt_model, stt_model_path = _manifest_asset(
            values, "AETHER_VOICE_STT_MODEL", "AETHER_VOICE_STT_MODEL_PATH"
        )
        stt = WhisperCppSTT(
            executable=stt_runtime,
            model=stt_model,
            executable_path=stt_runtime_path,
            model_path=stt_model_path,
            sample_rate_hz=config.sample_rate_hz,
            wav_dir=values.get("AETHER_VOICE_STT_TMPDIR", "").strip(),
        )

    kokoro_model, kokoro_path = _manifest_asset(
        values, "AETHER_VOICE_KOKORO_RUNTIME", "AETHER_VOICE_KOKORO_RUNTIME_PATH"
    )
    kokoro_weights, kokoro_weights_path = _manifest_asset(
        values, "AETHER_VOICE_KOKORO_MODEL", "AETHER_VOICE_KOKORO_MODEL_PATH"
    )
    kokoro_voice, kokoro_voice_path = _manifest_asset(
        values, "AETHER_VOICE_KOKORO_VOICE", "AETHER_VOICE_KOKORO_VOICE_PATH"
    )
    piper_runtime, piper_runtime_path = _manifest_asset(
        values, "AETHER_VOICE_PIPER_RUNTIME", "AETHER_VOICE_PIPER_RUNTIME_PATH"
    )
    piper_voice, piper_voice_path = _manifest_asset(
        values, "AETHER_VOICE_PIPER_VOICE", "AETHER_VOICE_PIPER_VOICE_PATH"
    )
    # Each identity keeps its OWN exact path (WP-A): one asset path is never
    # used as the identity of another, and Piper's model configuration
    # (sidecar sample rate) is read from the verified voice model path.
    tts: SpeechSynthesizer = synthesizer_for(
        config.tts_engine,
        kokoro=KokoroTTS(
            runtime=kokoro_model,
            model=kokoro_weights,
            voice_package=kokoro_voice,
            runtime_path=kokoro_path,
            model_path=kokoro_weights_path,
            voices_path=kokoro_voice_path,
            # P5-N03: engine-specific default voice resolution at the
            # production configuration boundary.  The unresolved placeholder
            # "default" resolves to the intended Kokoro default here - the
            # synthesizer never receives the placeholder, and an explicit
            # voice selection is preserved exactly.
            voice_id=resolve_kokoro_voice_id(config.tts_voice_id),
        ),
        piper=PiperTTS(
            executable=piper_runtime,
            voice_model=piper_voice,
            executable_path=piper_runtime_path,
            voice_model_path=piper_voice_path,
        ),
    )

    # Playback: the production sink writes to the real audio device via
    # ``sounddevice`` (never the recording-only test sink).  Output may be
    # explicitly disabled (headless operation) — the sink then refuses
    # honestly instead of pretending speech was spoken.
    output_setting = values.get("AETHER_VOICE_OUTPUT", "sounddevice").lower()
    sink = SoundDevicePlaybackSink(
        enabled=output_setting != "none", sample_rate_hz=config.sample_rate_hz
    )
    # The COMPLETE cancellation interface (WP-A/WP9): cancellation reaches
    # the active output stream, not only the play function.
    playback = PlaybackEngine(output=sink, clock=now)

    # WP-F: personality + owner vocabulary live in the approved application
    # configuration storage (next to the authoritative app database).  No
    # unrestricted settings path is introduced; absence means the safe
    # defaults (address "Sir", empty vocabulary).
    from aether.voice.presentation import PersonalityConfig, PresentationLayer, load_personality
    from aether.voice.refinement import Vocabulary, load_vocabulary

    app_db = values.get("AETHER_APP_DB") or values.get("AETHER_FIXTURE_DB") or ""
    storage_dir = Path(app_db).resolve().parent if app_db else None
    personality = (
        load_personality(storage_dir / "personality.json")
        if storage_dir is not None
        else PersonalityConfig()
    )
    vocabulary = (
        load_vocabulary(storage_dir / "vocabulary.json")
        if storage_dir is not None
        else Vocabulary()
    )

    if capture_boundary is not None:
        # P5-N15: explicitly injected synthetic hardware for Linux
        # integration testing - the protocol and service stay real.
        from aether.voice.audio.microphone import SyntheticMicrophone
        from aether.voice.audio.playback import RecordingOutput
        from aether.voice.audio.stt import SyntheticSTT
        from aether.voice.audio.tts import SyntheticTTS

        microphone = SyntheticMicrophone(
            permissions,
            capture_boundary.frames,
            sample_rate_hz=capture_boundary.sample_rate_hz,
            device_available=capture_boundary.device_available,
        )
        wake_word = DisabledWakeWord()
        stt = SyntheticSTT(default_transcript=capture_boundary.transcript)
        tts = SyntheticTTS()
        playback = PlaybackEngine(output=RecordingOutput(), clock=now)

    service = VoiceService(
        config,
        microphone=microphone,
        wake_word=wake_word,
        stt=stt,
        tts=tts,
        playback=playback,
        permissions=permissions,
        follow_up=FollowUpWindowManager(
            enabled=config.follow_up_enabled,
            window_seconds=config.follow_up_window_seconds,
            max_extensions=config.follow_up_max_extensions,
            max_total_seconds=config.follow_up_max_total_seconds,
            clock=now,
        ),
        notifications=NotificationPolicy(clock=now),
        vad_model_verified=vad_model_verified,
        vad_detector_factory=vad_detector_factory,
        vocabulary=vocabulary,
        presentation=PresentationLayer(personality),
        acquire_frames=True,
        clock=now,
    )
    return ProductionVoiceRuntime(service, clock=now)
