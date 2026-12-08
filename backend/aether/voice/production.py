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
from aether.voice.audio.tts import KokoroTTS, PiperTTS, SpeechSynthesizer, synthesizer_for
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
) -> ProductionVoiceRuntime:
    """Compose the operational voice pipeline from provisioned local runtimes."""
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
            permissions, sample_rate_hz=config.sample_rate_hz, frame_ms=config.frame_ms
        )

    if wake_engine == "openwakeword":
        wake_model, wake_path = _manifest_asset(
            values, "AETHER_VOICE_WAKE_MODEL", "AETHER_VOICE_WAKE_MODEL_PATH"
        )
        del wake_path  # identity is pinned through the verified manifest
        wake_word: Any = OpenWakeWordDetector(
            phrase=config.wake_phrase,
            sensitivity=config.wake_sensitivity,
            debounce_seconds=config.wake_debounce_seconds,
            cooldown_seconds=config.wake_cooldown_seconds,
            # Both flags come from the SAME reviewed manifest: the asset is
            # verified and its license record is on file, or neither is true.
            model_asset_verified=wake_model is not None,
            model_license_recorded=wake_model is not None,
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
    del silero_path  # identity is pinned through the verified manifest
    vad_model_verified = vad_engine == "silero" and silero_model is not None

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
    piper_voice, _piper_voice_path = _manifest_asset(
        values, "AETHER_VOICE_PIPER_VOICE", "AETHER_VOICE_PIPER_VOICE_PATH"
    )
    tts: SpeechSynthesizer = synthesizer_for(
        config.tts_engine,
        kokoro=KokoroTTS(
            runtime=kokoro_model,
            model=kokoro_weights,
            voice_package=kokoro_voice,
            runtime_path=kokoro_path or kokoro_weights_path or kokoro_voice_path,
        ),
        piper=PiperTTS(
            executable=piper_runtime,
            voice_model=piper_voice,
            executable_path=piper_runtime_path,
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
    playback = PlaybackEngine(output=sink.play, clock=now)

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
        clock=now,
    )
    return ProductionVoiceRuntime(service, clock=now)
