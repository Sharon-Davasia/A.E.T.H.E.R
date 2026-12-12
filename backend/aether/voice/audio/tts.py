"""Local speech synthesis adapters (Phase 5, Work Package D1 + runtime WP1/WP8).

* :class:`KokoroTTS` — Kokoro-82M synthesis through the verified local
  ``kokoro-onnx`` runtime interface.  Runtime, model and voice identities are
  each verified against THEIR OWN provisioned paths, immediately before use.
* :class:`PiperTTS` — explicitly selected local alternative through the
  ``piper`` CLI; the maintained fork is GPL-3.0 which has redistribution
  implications.  Piper is never an automatic fallback.
* :class:`SyntheticTTS` — deterministic real-PCM synthesis for tests.  It is
  an explicitly identified synthetic substitute: its output is a real
  ``AudioPayload`` waveform, but never claims acoustic quality.

Every synthesizer returns :class:`~aether.voice.audio.payload.SynthesisOutput`
— pairs of public UI event metadata and bounded internal PCM payloads.  A
synthesizer that cannot produce audio raises :class:`TtsError`; it never
returns text-only chunks pretending to be speech.  The active engine is
selected by explicit configuration; the system never silently switches
providers and never falls back to cloud TTS.
"""

from __future__ import annotations

import json
import math
import re
import struct
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable
from uuid import uuid4

from aether.voice.audio.payload import (
    AudioPayload,
    AudioPayloadError,
    SynthesisOutput,
    SynthesizedChunk,
)
from aether.voice.contracts import (
    RuntimeComponentState,
    RuntimeHealth,
    SpeechChunk,
    SpeechChunkState,
    SynthesisRequest,
    TtsEngine,
    VoiceFailure,
    VoiceFailureCode,
)
from aether.voice.manifests import VerifiedAsset, verify_asset

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
MAX_CHUNK_CHARS = 400


class TtsError(Exception):
    def __init__(self, failure: VoiceFailure) -> None:
        super().__init__(failure.message)
        self.failure = failure


def normalize_speech_text(text: str) -> str:
    """Conservative text normalization: collapse whitespace, bound length."""
    return " ".join(text.split())


def segment_sentences(text: str) -> list[str]:
    """Split normalized text into speakable chunks at sentence boundaries.

    One chunk per sentence keeps barge-in granularity; oversized sentences
    are hard-split at ``MAX_CHUNK_CHARS``.
    """
    normalized = normalize_speech_text(text)
    if not normalized:
        return []
    sentences = [part.strip() for part in _SENTENCE_SPLIT.split(normalized) if part.strip()]
    chunks: list[str] = []
    for sentence in sentences:
        if len(sentence) > MAX_CHUNK_CHARS:
            chunks.extend(
                sentence[start : start + MAX_CHUNK_CHARS]
                for start in range(0, len(sentence), MAX_CHUNK_CHARS)
            )
        else:
            chunks.append(sentence)
    return chunks


@runtime_checkable
class SpeechSynthesizer(Protocol):
    def synthesize(self, request: SynthesisRequest) -> SynthesisOutput: ...

    def health(self) -> RuntimeHealth: ...


def _speech_chunk(request: SynthesisRequest, index: int, piece: str) -> SpeechChunk:
    return SpeechChunk(
        chunk_id=str(uuid4()),
        request_id=request.request_id,
        session_id=request.session_id,
        generation=request.generation,
        sequence=index,
        text=piece,
        state=SpeechChunkState.QUEUED,
        created_at=datetime.now(UTC),
        duration_ms=0,
    )


def _pair(
    request: SynthesisRequest,
    pieces: list[str],
    pcms: list[AudioPayload],
) -> SynthesisOutput:
    """Pair speakable pieces with their real PCM payloads.

    ``duration_ms`` is derived from the ACTUAL audio payload, never guessed
    from text length.
    """
    if len(pcms) != len(pieces):
        raise TtsError(
            VoiceFailure(
                code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                message="synthesizer produced an audio/text pairing mismatch",
                component="tts",
            )
        )
    out: list[SynthesizedChunk] = []
    for index, (piece, payload) in enumerate(zip(pieces, pcms, strict=True)):
        event = _speech_chunk(request, index, piece)
        event.duration_ms = payload.duration_ms
        out.append(SynthesizedChunk(event=event, audio=payload))
    return tuple(out)


def _f32_to_s16le(samples: object) -> bytes:
    """Convert float32 samples in [-1, 1] to interleaved s16le PCM."""
    import struct as _struct

    values = [float(v) for v in samples]  # type: ignore[attr-defined]
    out = bytearray()
    for value in values:
        clipped = max(-1.0, min(1.0, value))
        out += _struct.pack("<h", int(clipped * 32767))
    return bytes(out)


class SyntheticTTS:
    """Deterministic real-PCM synthesis for automated tests.

    EXPLICITLY IDENTIFIED SYNTHETIC SUBSTITUTE (WP12): emits an actual
    ``AudioPayload`` sine waveform derived deterministically from the text —
    real PCM that exercises the full synthesis → playback contract — while
    never claiming to be operational speech synthesis.
    """

    def __init__(
        self,
        *,
        chars_per_second: float = 15.0,
        sample_rate_hz: int = 16_000,
    ) -> None:
        self._chars_per_second = chars_per_second
        self._sample_rate_hz = sample_rate_hz
        self.requests: list[SynthesisRequest] = []

    def synthesize(self, request: SynthesisRequest) -> SynthesisOutput:
        self.requests.append(request)
        pieces = segment_sentences(request.text)
        if not pieces:
            raise TtsError(
                VoiceFailure(
                    code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                    message="synthesis request carries no speakable text",
                    component="tts.synthetic",
                )
            )
        pcms: list[AudioPayload] = []
        for piece in pieces:
            duration_s = max(0.02, len(piece) / self._chars_per_second)
            frames = int(duration_s * self._sample_rate_hz)
            # Deterministic tone: pitch varies with the piece so tests can
            # distinguish chunks; amplitude is bounded well below clipping.
            frequency = 220.0 + (sum(piece.encode("utf-8")) % 440)
            pcm = bytearray()
            for frame in range(frames):
                value = 0.25 * math.sin(2 * math.pi * frequency * frame / self._sample_rate_hz)
                pcm += struct.pack("<h", int(value * 32767))
            pcms.append(AudioPayload.from_s16le(bytes(pcm), sample_rate_hz=self._sample_rate_hz))
        return _pair(request, pieces, pcms)

    def health(self) -> RuntimeHealth:
        return RuntimeHealth(
            component="tts.synthetic",
            state=RuntimeComponentState.AVAILABLE,
            detail="synthetic real-PCM substitute for tests; not operational speech",
            checked_at=datetime.now(UTC),
        )


#: Real Kokoro runtime bridge: (text, voice_id, speed) -> (s16le pcm, rate).
KokoroInference = Callable[[str, str, float], tuple[bytes, int]]

#: The INTENDED default Kokoro voice (the adapter's concrete default).  The
#: configuration placeholder "default" is an unresolved sentinel, never a
#: Kokoro voice name: it resolves to this engine default at the configuration
#: boundary and an unresolved placeholder is never sent to Kokoro (P5-N03).
KOKORO_DEFAULT_VOICE_ID = "af_sarah"


def resolve_kokoro_voice_id(configured: str) -> str:
    """Engine-specific default voice resolution (P5-N03).

    The voice configuration default is the generic placeholder ``"default"``;
    the Kokoro engine's concrete default is :data:`KOKORO_DEFAULT_VOICE_ID`.
    Any explicitly configured non-placeholder identity is preserved exactly -
    explicit selection is never silently substituted.  This is the INITIAL
    tested acceptance default, not a permanent owner voice preference.
    """
    value = (configured or "").strip()
    if value in {"", "default"}:
        return KOKORO_DEFAULT_VOICE_ID
    return value


def _kokoro_onnx_bridge(model_path: str, voices_path: str, runtime_path: str) -> KokoroInference:
    """Build the real inference bridge through the ``kokoro-onnx`` runtime.

    The runtime module is imported once at activation and the initialized
    ``Kokoro`` runtime is REUSED for every phrase (WP1/B) — the verified
    model is not reloaded per sentence.  Runtime identity is bound: the
    executing ``kokoro_onnx`` package must resolve under the reviewed
    runtime installation path, so a verified unrelated file cannot stand in
    for the package that actually executes.
    """
    holder: dict[str, object] = {}
    runtime_dir = Path(runtime_path).resolve().parent if runtime_path else None

    def _fail(
        message: str, code: VoiceFailureCode = VoiceFailureCode.SYNTHESIS_UNAVAILABLE
    ) -> TtsError:
        return TtsError(VoiceFailure(code=code, message=message, component="tts.kokoro"))

    def infer(text: str, voice_id: str, speed: float) -> tuple[bytes, int]:
        try:
            import importlib as _importlib

            kokoro_onnx = _importlib.import_module("kokoro_onnx")
            Kokoro = kokoro_onnx.Kokoro
        except (ImportError, AttributeError) as exc:
            raise _fail("kokoro-onnx runtime is not provisioned") from exc
        # Dependency identity: the package that actually executes must come
        # from the reviewed runtime installation (WP1.5/A).
        if runtime_dir is not None:
            package_file = getattr(kokoro_onnx, "__file__", None)
            try:
                resolved = Path(str(package_file)).resolve()
            except (OSError, ValueError) as exc:
                raise _fail("kokoro-onnx package identity cannot be established") from exc
            if runtime_dir not in resolved.parents:
                raise _fail(
                    "kokoro-onnx executing package is outside the reviewed runtime installation",
                    VoiceFailureCode.ASSET_INTEGRITY_FAILED,
                )
        kokoro: Any = holder.get("runtime")
        if kokoro is None:
            try:
                kokoro = Kokoro(model_path, voices_path)
            except Exception as exc:
                raise _fail(
                    "kokoro runtime failed to initialise against the provisioned assets",
                    VoiceFailureCode.ASSET_INTEGRITY_FAILED,
                ) from exc
            holder["runtime"] = kokoro
        # Honest explicit-voice rejection (P5-N03): the requested identity is
        # checked against the provisioned voice package when enumerable, and
        # the runtime's own lookup failure is mapped to the same bounded
        # failure - never a silent substitution and never a raw diagnostic.
        available = getattr(kokoro, "voices", None)
        if isinstance(available, dict) and voice_id not in available:
            raise TtsError(
                VoiceFailure(
                    code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                    message="requested voice is not available in the provisioned voice package",
                    component="tts.kokoro",
                    detail=f"voice:{voice_id}"[:64],
                )
            )
        try:
            samples, sample_rate = kokoro.create(text, voice=voice_id, speed=speed)
        except TtsError:
            raise
        except ValueError as exc:  # unknown voice / malformed request — honest
            raise TtsError(
                VoiceFailure(
                    code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                    message="requested voice is not available in the provisioned voice package",
                    component="tts.kokoro",
                    detail=f"voice:{voice_id}"[:64],
                )
            ) from exc
        except Exception as exc:  # runtime/model failure — fail closed
            raise _fail(
                "kokoro inference failed against the provisioned assets",
            ) from exc
        pcm = _f32_to_s16le(samples)
        if not pcm:
            raise TtsError(
                VoiceFailure(
                    code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                    message="kokoro produced empty audio",
                    component="tts.kokoro",
                )
            )
        return pcm, int(sample_rate)

    def reset() -> None:
        """Release the initialized runtime (verified worker shutdown)."""
        holder.clear()

    infer.reset = reset  # type: ignore[attr-defined]
    return infer


class KokoroTTS:
    """Kokoro-82M adapter: genuine local inference over verified assets.

    Runtime, model and voice package are THREE separate identities, each
    verified against its own provisioned path immediately before use.  Real
    PCM audio is generated; a synthesizer that cannot produce audio fails
    closed instead of returning text-only chunks.
    """

    def __init__(
        self,
        *,
        runtime: VerifiedAsset | None = None,
        model: VerifiedAsset | None = None,
        voice_package: VerifiedAsset | None = None,
        runtime_path: str = "",
        model_path: str = "",
        voices_path: str = "",
        voice_id: str = "af_sarah",
        speed: float = 1.0,
        deadline_seconds: float = 30.0,
        inference: KokoroInference | None = None,
    ) -> None:
        self._runtime = runtime
        self._model = model
        self._voice_package = voice_package
        self._runtime_path = runtime_path
        self._model_path = model_path
        self._voices_path = voices_path
        self._bridge: KokoroInference | None = None
        # Never hold the unresolved placeholder: the adapter's configured
        # voice is always a concrete Kokoro voice identity (P5-N03).  An
        # explicit configured identity is preserved exactly.
        self._voice_id = resolve_kokoro_voice_id(voice_id)
        self._speed = min(2.0, max(0.5, speed))
        self._deadline_seconds = deadline_seconds
        self._inference = inference

    def synthesize(self, request: SynthesisRequest) -> SynthesisOutput:
        health = self.health()
        if health.state is not RuntimeComponentState.AVAILABLE:
            raise TtsError(
                VoiceFailure(
                    code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                    message="Kokoro runtime, model or voice package is not provisioned",
                    component="tts.kokoro",
                    detail=health.detail,
                )
            )
        pieces = segment_sentences(request.text)
        if not pieces:
            raise TtsError(
                VoiceFailure(
                    code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                    message="synthesis request carries no speakable text",
                    component="tts.kokoro",
                )
            )
        # Request placeholder "default" resolves to the configured engine
        # default; an explicit request voice is passed through exactly and
        # rejected honestly below when the voice package does not carry it.
        voice_id = request.voice_id if request.voice_id != "default" else self._voice_id
        if self._inference is not None:
            infer = self._inference
        else:
            # ONE persistent runtime per synthesizer lifecycle: the verified
            # Kokoro model loads once and is reused for every phrase (WP1/B).
            if self._bridge is None:
                self._bridge = _kokoro_onnx_bridge(
                    self._model_path, self._voices_path, self._runtime_path
                )
            infer = self._bridge
        pcms: list[AudioPayload] = []
        for piece in pieces:
            try:
                pcm, rate = infer(piece, voice_id, self._speed)
            except TtsError:
                raise
            except ValueError as exc:
                # Honest explicit-voice rejection (P5-N03): the runtime's
                # voice-lookup failure is a bounded voice-selection failure -
                # never a silent substitution, never a raw diagnostic.
                raise TtsError(
                    VoiceFailure(
                        code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                        message="requested voice is not available in the provisioned voice package",
                        component="tts.kokoro",
                        detail=f"voice:{voice_id}"[:64],
                    )
                ) from exc
            except Exception as exc:
                raise TtsError(
                    VoiceFailure(
                        code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                        message="kokoro inference raised unexpectedly",
                        component="tts.kokoro",
                        detail=type(exc).__name__,
                    )
                ) from exc
            try:
                pcms.append(AudioPayload.from_s16le(pcm, sample_rate_hz=rate))
            except AudioPayloadError as exc:
                raise TtsError(
                    VoiceFailure(
                        code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                        message="kokoro produced malformed audio",
                        component="tts.kokoro",
                        detail=str(exc),
                    )
                ) from exc
        return _pair(request, pieces, pcms)

    def close(self) -> None:
        """Verified worker shutdown: release the initialized runtime."""
        reset = getattr(self._bridge or self._inference, "reset", None)
        if callable(reset):
            reset()
        self._bridge = None

    def health(self) -> RuntimeHealth:
        if self._inference is not None:
            return RuntimeHealth(
                component="tts.kokoro",
                state=RuntimeComponentState.AVAILABLE,
                detail="injected inference seam (explicitly synthetic in tests)",
                checked_at=datetime.now(UTC),
            )
        # Each identity is verified against ITS OWN provisioned path (WP1.1).
        for label, asset, path in (
            ("kokoro.runtime", self._runtime, self._runtime_path),
            ("kokoro.model", self._model, self._model_path),
            ("kokoro.voice", self._voice_package, self._voices_path),
        ):
            if asset is None or not path:
                return RuntimeHealth(
                    component="tts.kokoro",
                    state=RuntimeComponentState.UNAVAILABLE,
                    reason=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                    detail=f"{label}: not provisioned",
                    checked_at=datetime.now(UTC),
                )
            ok, detail = verify_asset(asset, path)
            if not ok:
                return RuntimeHealth(
                    component="tts.kokoro",
                    state=RuntimeComponentState.UNAVAILABLE,
                    reason=VoiceFailureCode.ASSET_INTEGRITY_FAILED,
                    detail=detail,
                    checked_at=datetime.now(UTC),
                )
        return RuntimeHealth(
            component="tts.kokoro",
            state=RuntimeComponentState.AVAILABLE,
            detail="kokoro runtime, model and voice each verified against their own path",
            checked_at=datetime.now(UTC),
        )


def _piper_sample_rate(voice_model_path: str) -> int:
    """Read the pinned sample rate from the voice's configuration sidecar."""
    sidecar = Path(str(voice_model_path) + ".json")
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return 22_050  # Piper default; the sidecar is advisory
    audio = data.get("audio") if isinstance(data, dict) else None
    rate = audio.get("sample_rate") if isinstance(audio, dict) else None
    if isinstance(rate, int) and 8_000 <= rate <= 48_000:
        return rate
    return 22_050


class PiperTTS:
    """Piper CLI adapter with verified executable + voice model gating.

    The exact pinned invocation is ``piper --model <voice.onnx> --output_raw``
    with the text on stdin; stdout is raw s16le mono PCM at the voice's pinned
    sample rate.  The generated audio is CONSUMED and checked: a non-zero
    exit, empty output or malformed PCM fails closed.  Cancellation and
    deadlines kill the owned worker.

    License note: the maintained Piper fork is GPL-3.0; redistribution
    implications must be resolved before bundling.  Piper is an explicitly
    selected local alternative — never an automatic fallback — and nothing
    here downloads voices or models.
    """

    def __init__(
        self,
        *,
        executable: VerifiedAsset | None = None,
        voice_model: VerifiedAsset | None = None,
        executable_path: str = "",
        voice_model_path: str = "",
        deadline_seconds: float = 30.0,
        runner: Callable[..., subprocess.CompletedProcess[bytes]] | None = None,
    ) -> None:
        self._executable = executable
        self._voice_model = voice_model
        self._executable_path = executable_path
        self._voice_model_path = voice_model_path
        self._deadline_seconds = deadline_seconds
        self._runner = runner
        self._cancelled = False

    def cancel(self) -> None:
        """Request cancellation of active synthesis (kills the worker)."""
        self._cancelled = True

    def _run(self, argv: list[str], text: str) -> bytes:
        if self._cancelled:
            raise TtsError(
                VoiceFailure(
                    code=VoiceFailureCode.CANCELLED,
                    message="Piper synthesis was cancelled before completion",
                    component="tts.piper",
                )
            )
        try:
            if self._runner is not None:
                completed = self._runner(
                    argv,
                    input=text.encode("utf-8"),
                    capture_output=True,
                    timeout=self._deadline_seconds,
                    shell=False,
                    check=False,
                )
                if self._cancelled:
                    raise TtsError(
                        VoiceFailure(
                            code=VoiceFailureCode.CANCELLED,
                            message="Piper synthesis was cancelled",
                            component="tts.piper",
                        )
                    )
                if completed.returncode != 0:
                    raise TtsError(
                        VoiceFailure(
                            code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                            message="Piper exited unsuccessfully",
                            component="tts.piper",
                            detail=f"exit={completed.returncode}",
                        )
                    )
                return bytes(completed.stdout or b"")
            # Owned worker: killed on deadline or cancellation.
            process = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                shell=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise TtsError(
                VoiceFailure(
                    code=VoiceFailureCode.SYNTHESIS_TIMEOUT,
                    message="Piper synthesis exceeded its deadline",
                    component="tts.piper",
                    retriable=True,
                )
            ) from exc
        except OSError as exc:
            raise TtsError(
                VoiceFailure(
                    code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                    message="Piper executable could not be started",
                    component="tts.piper",
                )
            ) from exc
        if self._runner is not None:
            return b""  # unreachable: handled above
        # Bounded reads (WP-G): never accumulate unbounded subprocess output
        # before applying limits.  Read at most the payload ceiling + one
        # probe byte; a stream that still has data is refused and the worker
        # is killed.
        import time as _time

        from aether.voice.audio.payload import MAX_PCM_BYTES

        limit = MAX_PCM_BYTES + 2
        try:
            assert process.stdin is not None and process.stdout is not None
            process.stdin.write(text.encode("utf-8"))
            process.stdin.close()
            deadline = _time.monotonic() + self._deadline_seconds
            chunks: list[bytes] = []
            total = 0
            while total < limit:
                if self._cancelled:
                    process.kill()
                    raise TtsError(
                        VoiceFailure(
                            code=VoiceFailureCode.CANCELLED,
                            message="Piper synthesis was cancelled",
                            component="tts.piper",
                        )
                    )
                if _time.monotonic() > deadline:
                    process.kill()
                    raise TtsError(
                        VoiceFailure(
                            code=VoiceFailureCode.SYNTHESIS_TIMEOUT,
                            message="Piper synthesis exceeded its deadline",
                            component="tts.piper",
                            retriable=True,
                        )
                    )
                chunk = process.stdout.read(min(65_536, limit - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
            stdout = b"".join(chunks)
            if total >= limit:
                # Unbounded output attempt: refuse and kill the worker.
                process.kill()
                raise TtsError(
                    VoiceFailure(
                        code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                        message="Piper output exceeded the bounded payload contract",
                        component="tts.piper",
                    )
                )
            process.wait(timeout=self._deadline_seconds)
        except subprocess.TimeoutExpired as exc:
            process.kill()
            raise TtsError(
                VoiceFailure(
                    code=VoiceFailureCode.SYNTHESIS_TIMEOUT,
                    message="Piper synthesis exceeded its deadline",
                    component="tts.piper",
                    retriable=True,
                )
            ) from exc
        if process.returncode != 0:
            raise TtsError(
                VoiceFailure(
                    code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                    message="Piper exited unsuccessfully",
                    component="tts.piper",
                    detail=f"exit={process.returncode}",
                )
            )
        return bytes(stdout or b"")

    def synthesize(self, request: SynthesisRequest) -> SynthesisOutput:
        self._cancelled = False
        health = self.health()
        if health.state is not RuntimeComponentState.AVAILABLE:
            raise TtsError(
                VoiceFailure(
                    code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                    message="Piper runtime or voice model is not provisioned",
                    component="tts.piper",
                    detail=health.detail,
                )
            )
        pieces = segment_sentences(request.text)
        if not pieces:
            raise TtsError(
                VoiceFailure(
                    code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                    message="synthesis request carries no speakable text",
                    component="tts.piper",
                )
            )
        argv = [
            self._executable_path,
            "--model",
            self._voice_model_path,
            "--output_raw",
        ]
        rate = _piper_sample_rate(self._voice_model_path)
        pcms: list[AudioPayload] = []
        for piece in pieces:
            raw = self._run(argv, piece)
            if not raw:
                raise TtsError(
                    VoiceFailure(
                        code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                        message="Piper produced empty audio",
                        component="tts.piper",
                    )
                )
            if len(raw) % 2:
                raise TtsError(
                    VoiceFailure(
                        code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                        message="Piper produced malformed audio",
                        component="tts.piper",
                        detail="odd-length PCM",
                    )
                )
            try:
                pcms.append(AudioPayload.from_s16le(raw, sample_rate_hz=rate))
            except AudioPayloadError as exc:
                raise TtsError(
                    VoiceFailure(
                        code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                        message="Piper produced malformed audio",
                        component="tts.piper",
                        detail=str(exc),
                    )
                ) from exc
        return _pair(request, pieces, pcms)

    def health(self) -> RuntimeHealth:
        if self._executable is None or not self._executable_path:
            return RuntimeHealth(
                component="tts.piper",
                state=RuntimeComponentState.UNAVAILABLE,
                reason=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                detail="piper executable is not provisioned (GPL-3.0 fork; not bundled)",
                checked_at=datetime.now(UTC),
            )
        ok, detail = verify_asset(self._executable, self._executable_path)
        if not ok:
            return RuntimeHealth(
                component="tts.piper",
                state=RuntimeComponentState.UNAVAILABLE,
                reason=VoiceFailureCode.ASSET_INTEGRITY_FAILED,
                detail=detail,
                checked_at=datetime.now(UTC),
            )
        if self._voice_model is None or not self._voice_model_path:
            return RuntimeHealth(
                component="tts.piper",
                state=RuntimeComponentState.UNAVAILABLE,
                reason=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                detail="piper voice model is not provisioned",
                checked_at=datetime.now(UTC),
            )
        ok, detail = verify_asset(self._voice_model, self._voice_model_path)
        if not ok:
            return RuntimeHealth(
                component="tts.piper",
                state=RuntimeComponentState.UNAVAILABLE,
                reason=VoiceFailureCode.ASSET_INTEGRITY_FAILED,
                detail=detail,
                checked_at=datetime.now(UTC),
            )
        return RuntimeHealth(
            component="tts.piper",
            state=RuntimeComponentState.AVAILABLE,
            detail="piper runtime and voice model each verified against their own path",
            checked_at=datetime.now(UTC),
        )


def synthesizer_for(
    engine: TtsEngine,
    *,
    kokoro: KokoroTTS | None = None,
    piper: PiperTTS | None = None,
    synthetic: SyntheticTTS | None = None,
) -> SpeechSynthesizer:
    """Select the EXPLICITLY configured synthesizer; never substitute."""
    selected: SpeechSynthesizer | None
    if engine is TtsEngine.KOKORO:
        selected = kokoro
    elif engine is TtsEngine.PIPER:
        selected = piper
    else:
        selected = synthetic
    if selected is None:
        raise TtsError(
            VoiceFailure(
                code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                message=f"no {engine.value} synthesizer was explicitly composed",
                component="tts",
            )
        )
    return selected


__all__ = [
    "KokoroInference",
    "KokoroTTS",
    "PiperTTS",
    "SpeechSynthesizer",
    "SyntheticTTS",
    "TtsError",
    "normalize_speech_text",
    "segment_sentences",
    "synthesizer_for",
]
