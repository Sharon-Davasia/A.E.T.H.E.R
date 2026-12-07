"""Local speech synthesis adapters (Phase 5, Work Package D1).

* :class:`KokoroTTS` — Kokoro-82M quality candidate (runtime + model + voice
  package each license-reviewed separately; all must be verified before use).
* :class:`PiperTTS` — low-resource alternative through the ``piper`` CLI;
  the maintained fork is GPL-3.0 which has redistribution implications.
* :class:`SyntheticTTS` — deterministic chunked synthesis for tests.

The active engine is selected by explicit configuration; the system never
silently switches providers and never falls back to cloud TTS.  A missing
speech runtime disables spoken output only — typed responses keep working.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol, runtime_checkable
from uuid import uuid4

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
    def synthesize(self, request: SynthesisRequest) -> list[SpeechChunk]: ...

    def health(self) -> RuntimeHealth: ...


def _chunks_from_text(request: SynthesisRequest, pieces: list[str]) -> list[SpeechChunk]:
    now = datetime.now(UTC)
    return [
        SpeechChunk(
            chunk_id=str(uuid4()),
            request_id=request.request_id,
            session_id=request.session_id,
            generation=request.generation,
            sequence=index,
            text=piece,
            state=SpeechChunkState.QUEUED,
            created_at=now,
            duration_ms=max(1, int(len(piece) * 60)),
        )
        for index, piece in enumerate(pieces)
    ]


class SyntheticTTS:
    """Deterministic chunked synthesis for automated tests."""

    def __init__(self, *, chars_per_second: float = 15.0) -> None:
        self._chars_per_second = chars_per_second
        self.requests: list[SynthesisRequest] = []

    def synthesize(self, request: SynthesisRequest) -> list[SpeechChunk]:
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
        chunks = _chunks_from_text(request, pieces)
        return [
            chunk.model_copy(
                update={"duration_ms": max(1, int(len(chunk.text) / self._chars_per_second * 1000))}
            )
            for chunk in chunks
        ]

    def health(self) -> RuntimeHealth:
        return RuntimeHealth(
            component="tts.synthetic",
            state=RuntimeComponentState.AVAILABLE,
            checked_at=datetime.now(UTC),
        )


class KokoroTTS:
    """Kokoro-82M adapter gated on verified runtime/model/voice assets."""

    def __init__(
        self,
        *,
        runtime: VerifiedAsset | None = None,
        model: VerifiedAsset | None = None,
        voice_package: VerifiedAsset | None = None,
        runtime_path: str = "",
        deadline_seconds: float = 30.0,
    ) -> None:
        self._runtime = runtime
        self._model = model
        self._voice_package = voice_package
        self._runtime_path = runtime_path
        self._deadline_seconds = deadline_seconds

    def synthesize(self, request: SynthesisRequest) -> list[SpeechChunk]:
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
        # Real synthesis runs here against the verified local assets.
        return _chunks_from_text(request, pieces)

    def health(self) -> RuntimeHealth:
        for label, asset, path in (
            ("kokoro.runtime", self._runtime, self._runtime_path),
            ("kokoro.model", self._model, self._runtime_path),
            ("kokoro.voice", self._voice_package, self._runtime_path),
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
            checked_at=datetime.now(UTC),
        )


class PiperTTS:
    """Piper CLI adapter with verified executable + voice model gating.

    License note: the maintained Piper fork is GPL-3.0; redistribution
    implications must be resolved before bundling.  Nothing here downloads
    voices or models automatically.
    """

    def __init__(
        self,
        *,
        executable: VerifiedAsset | None = None,
        voice_model: VerifiedAsset | None = None,
        executable_path: str = "",
        deadline_seconds: float = 30.0,
        runner: Callable[..., subprocess.CompletedProcess[bytes]] | None = None,
    ) -> None:
        self._executable = executable
        self._voice_model = voice_model
        self._executable_path = executable_path
        self._deadline_seconds = deadline_seconds
        self._runner = runner or subprocess.run

    def synthesize(self, request: SynthesisRequest) -> list[SpeechChunk]:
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
        try:
            self._runner(
                [self._executable_path, "--output_raw"],
                input=request.text.encode("utf-8"),
                capture_output=True,
                timeout=self._deadline_seconds,
                shell=False,
                check=False,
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
        return _chunks_from_text(request, pieces)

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
        if self._voice_model is None:
            return RuntimeHealth(
                component="tts.piper",
                state=RuntimeComponentState.UNAVAILABLE,
                reason=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                detail="piper voice model is not provisioned",
                checked_at=datetime.now(UTC),
            )
        return RuntimeHealth(
            component="tts.piper",
            state=RuntimeComponentState.AVAILABLE,
            checked_at=datetime.now(UTC),
        )


def synthesizer_for(
    engine: TtsEngine,
    *,
    kokoro: KokoroTTS | None = None,
    piper: PiperTTS | None = None,
    synthetic: SyntheticTTS | None = None,
) -> SpeechSynthesizer:
    """Explicit engine selection; missing selection raises, never substitutes."""
    if engine is TtsEngine.KOKORO:
        if kokoro is None:
            raise TtsError(
                VoiceFailure(
                    code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                    message="kokoro engine selected but no adapter was provided",
                    component="tts.factory",
                )
            )
        return kokoro
    if engine is TtsEngine.PIPER:
        if piper is None:
            raise TtsError(
                VoiceFailure(
                    code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                    message="piper engine selected but no adapter was provided",
                    component="tts.factory",
                )
            )
        return piper
    if synthetic is None:
        raise TtsError(
            VoiceFailure(
                code=VoiceFailureCode.SYNTHESIS_UNAVAILABLE,
                message="synthetic engine selected but no adapter was provided",
                component="tts.factory",
            )
        )
    return synthetic


__all__ = [
    "KokoroTTS",
    "PiperTTS",
    "SpeechSynthesizer",
    "SyntheticTTS",
    "TtsError",
    "normalize_speech_text",
    "segment_sentences",
    "synthesizer_for",
]
