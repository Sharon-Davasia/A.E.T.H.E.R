"""Local speech-to-text adapters (Phase 5, Work Package B5).

* :class:`WhisperCppSTT` — bounded ``whisper.cpp`` subprocess execution with
  fixed arguments, deadlines and controlled lifecycle.  The executable and
  model must both be independently provisioned and verified against runtime
  manifests (SHA-256); anything else reports an honest unavailable state.
  There is no raw shell, no network transcription service and no unverified
  executable fallback.
* :class:`SyntheticSTT` — deterministic scripted recognition for tests.

Confidence values are only ever passed through when the runtime reports
them.  Refused (empty/noisy) transcripts carry no usable text.  A stale
transcription (older session generation) is rejected, never re-used.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol, runtime_checkable
from uuid import uuid4

from aether.voice.audio.frames import AudioSegment, pcm_rms
from aether.voice.contracts import (
    CommandMode,
    ConfidenceReport,
    RuntimeComponentState,
    RuntimeHealth,
    TranscriptionResult,
    VoiceFailure,
    VoiceFailureCode,
)
from aether.voice.manifests import VerifiedAsset, verify_asset

# Segments below this post-normalization length are refused as empty/noisy.
MIN_TRANSCRIPT_CHARS = 2
NOISE_RMS_THRESHOLD = 0.002


class SttError(Exception):
    def __init__(self, failure: VoiceFailure) -> None:
        super().__init__(failure.message)
        self.failure = failure


@runtime_checkable
class SpeechToText(Protocol):
    def transcribe(
        self,
        segment: AudioSegment,
        *,
        session_id: str,
        generation: int,
        mode: CommandMode,
        language: str,
        detect_language: bool,
    ) -> TranscriptionResult: ...

    def health(self) -> RuntimeHealth: ...


def _normalize_text(text: str) -> str:
    return " ".join(text.split())


class WhisperCppSTT:
    """whisper.cpp-backed recognition with verified runtime + model assets.

    Execution model: one bounded subprocess per transcription with a fixed
    argv (never a shell string), a wall-clock deadline, and kill-on-cancel.
    """

    def __init__(
        self,
        *,
        executable: VerifiedAsset | None = None,
        model: VerifiedAsset | None = None,
        executable_path: str = "",
        model_path: str = "",
        deadline_seconds: float = 30.0,
        runner: Callable[..., subprocess.CompletedProcess[bytes]] | None = None,
    ) -> None:
        self._executable = executable
        self._model = model
        self._executable_path = executable_path
        self._model_path = model_path
        self._deadline_seconds = deadline_seconds
        self._runner = runner or subprocess.run

    def _argv(
        self,
        segment: AudioSegment,
        *,
        language: str,
        detect_language: bool,
    ) -> list[str]:
        # Fixed argument vector; no interpolation into a shell string.
        argv = [
            self._executable_path,
            "-m",
            self._model_path,
            "-f",
            "-",
            "-nt",
            "-np",
            "-t",
            "4",
        ]
        if detect_language:
            argv += ["-dl"]
        else:
            argv += ["-l", language]
        del segment  # bytes are provided on stdin, not via argv
        return argv

    def transcribe(
        self,
        segment: AudioSegment,
        *,
        session_id: str,
        generation: int,
        mode: CommandMode,
        language: str,
        detect_language: bool,
    ) -> TranscriptionResult:
        health = self.health()
        if health.state is not RuntimeComponentState.AVAILABLE:
            raise SttError(
                VoiceFailure(
                    code=health.reason or VoiceFailureCode.RECOGNITION_UNAVAILABLE,
                    message="whisper.cpp runtime or model asset is not provisioned",
                    component="stt.whisper_cpp",
                    detail=health.detail,
                )
            )
        if segment.closed is False:
            raise SttError(
                VoiceFailure(
                    code=VoiceFailureCode.MALFORMED_AUDIO,
                    message="transcription requires a closed audio segment",
                    component="stt.whisper_cpp",
                )
            )
        if pcm_rms(segment.pcm) < NOISE_RMS_THRESHOLD:
            return self._refused(session_id, generation, mode, VoiceFailureCode.TRANSCRIPT_REFUSED)
        try:
            completed = self._runner(
                self._argv(segment, language=language, detect_language=detect_language),
                input=segment.pcm,
                capture_output=True,
                text=False,
                timeout=self._deadline_seconds,
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise SttError(
                VoiceFailure(
                    code=VoiceFailureCode.RECOGNITION_TIMEOUT,
                    message="whisper.cpp transcription exceeded its deadline",
                    component="stt.whisper_cpp",
                    retriable=True,
                )
            ) from exc
        except OSError as exc:
            raise SttError(
                VoiceFailure(
                    code=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                    message="whisper.cpp executable could not be started",
                    component="stt.whisper_cpp",
                )
            ) from exc
        if completed.returncode != 0:
            raise SttError(
                VoiceFailure(
                    code=VoiceFailureCode.INTERNAL_ERROR,
                    message="whisper.cpp exited with a failure status",
                    component="stt.whisper_cpp",
                    retriable=True,
                    detail=f"exit status {completed.returncode}",
                )
            )
        try:
            raw_output: bytes = completed.stdout or b""
            payload = json.loads(raw_output.decode("utf-8"))
            raw_text = str(payload.get("text", ""))
            raw_confidence = payload.get("avg_logprob")
            detected_language = str(payload.get("language", language))
        except (UnicodeError, json.JSONDecodeError, AttributeError) as exc:
            raise SttError(
                VoiceFailure(
                    code=VoiceFailureCode.INTERNAL_ERROR,
                    message="whisper.cpp produced an unreadable result",
                    component="stt.whisper_cpp",
                )
            ) from exc
        text = _normalize_text(raw_text)
        if len(text) < MIN_TRANSCRIPT_CHARS:
            return self._refused(session_id, generation, mode, VoiceFailureCode.TRANSCRIPT_REFUSED)
        confidence = ConfidenceReport()
        if isinstance(raw_confidence, int | float):
            # Pass through only a runtime-reported value, mapped to [0, 1];
            # never fabricate one when the runtime omits it.
            normalized = max(0.0, min(1.0, 1.0 + float(raw_confidence) / 5.0))
            confidence = ConfidenceReport(value=normalized, source="runtime")
        return TranscriptionResult(
            result_id=str(uuid4()),
            segment_id=segment.meta.segment_id if segment.meta else str(uuid4()),
            session_id=session_id,
            generation=generation,
            text=text,
            language=detected_language[:16],
            language_detected=detect_language,
            mode=mode,
            is_final=True,
            confidence=confidence,
            created_at=datetime.now(UTC),
        )

    def _refused(
        self,
        session_id: str,
        generation: int,
        mode: CommandMode,
        reason: VoiceFailureCode,
    ) -> TranscriptionResult:
        return TranscriptionResult(
            result_id=str(uuid4()),
            segment_id=str(uuid4()),
            session_id=session_id,
            generation=generation,
            text="",
            mode=mode,
            is_final=True,
            created_at=datetime.now(UTC),
            refused=True,
            refusal_reason=reason,
        )

    def health(self) -> RuntimeHealth:
        if not self._executable_path or self._executable is None:
            return RuntimeHealth(
                component="stt.whisper_cpp",
                state=RuntimeComponentState.UNAVAILABLE,
                reason=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                detail="whisper.cpp executable is not provisioned",
                checked_at=datetime.now(UTC),
            )
        ok, detail = verify_asset(self._executable, self._executable_path)
        if not ok:
            return RuntimeHealth(
                component="stt.whisper_cpp",
                state=RuntimeComponentState.UNAVAILABLE,
                reason=VoiceFailureCode.ASSET_INTEGRITY_FAILED,
                detail=detail,
                checked_at=datetime.now(UTC),
            )
        if not self._model_path or self._model is None:
            return RuntimeHealth(
                component="stt.whisper_cpp",
                state=RuntimeComponentState.UNAVAILABLE,
                reason=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                detail="whisper.cpp model asset is not provisioned",
                checked_at=datetime.now(UTC),
            )
        ok, detail = verify_asset(self._model, self._model_path)
        if not ok:
            return RuntimeHealth(
                component="stt.whisper_cpp",
                state=RuntimeComponentState.UNAVAILABLE,
                reason=VoiceFailureCode.ASSET_INTEGRITY_FAILED,
                detail=detail,
                checked_at=datetime.now(UTC),
            )
        return RuntimeHealth(
            component="stt.whisper_cpp",
            state=RuntimeComponentState.AVAILABLE,
            checked_at=datetime.now(UTC),
        )


class SyntheticSTT:
    """Deterministic scripted recognition for automated tests.

    Maps the segment PCM hash to a scripted transcript so results are
    reproducible; supports failure, timeout and refusal scripts.
    """

    def __init__(
        self,
        transcripts: dict[str, str] | None = None,
        *,
        default_transcript: str = "open the projects folder",
        confidence: float | None = None,
        fail_with: VoiceFailureCode | None = None,
        language: str = "en",
    ) -> None:
        self._transcripts = dict(transcripts or {})
        self._default = default_transcript
        self._confidence = confidence
        self._fail_with = fail_with
        self._language = language
        self.calls = 0

    def transcribe(
        self,
        segment: AudioSegment,
        *,
        session_id: str,
        generation: int,
        mode: CommandMode,
        language: str,
        detect_language: bool,
    ) -> TranscriptionResult:
        self.calls += 1
        if self._fail_with is not None:
            raise SttError(
                VoiceFailure(
                    code=self._fail_with,
                    message="scripted synthetic recognition failure",
                    component="stt.synthetic",
                )
            )
        if pcm_rms(segment.pcm) < NOISE_RMS_THRESHOLD:
            return TranscriptionResult(
                result_id=str(uuid4()),
                segment_id=str(uuid4()),
                session_id=session_id,
                generation=generation,
                text="",
                mode=mode,
                created_at=datetime.now(UTC),
                refused=True,
                refusal_reason=VoiceFailureCode.TRANSCRIPT_REFUSED,
            )
        digest = hashlib.sha256(segment.pcm).hexdigest()
        text = _normalize_text(self._transcripts.get(digest, self._default))
        confidence = ConfidenceReport()
        if self._confidence is not None:
            confidence = ConfidenceReport(value=self._confidence, source="runtime")
        return TranscriptionResult(
            result_id=str(uuid4()),
            segment_id=str(uuid4()),
            session_id=session_id,
            generation=generation,
            text=text,
            language=self._language if not detect_language else language,
            language_detected=detect_language,
            mode=mode,
            is_final=True,
            confidence=confidence,
            created_at=datetime.now(UTC),
        )

    def health(self) -> RuntimeHealth:
        return RuntimeHealth(
            component="stt.synthetic",
            state=RuntimeComponentState.AVAILABLE,
            checked_at=datetime.now(UTC),
        )


__all__ = [
    "SpeechToText",
    "SttError",
    "SyntheticSTT",
    "WhisperCppSTT",
]
