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

import contextlib
import hashlib
import json
import os
import stat
import subprocess
import tempfile
import threading
import time
import wave
from collections.abc import Callable
from datetime import UTC, datetime
from typing import NamedTuple, Protocol, runtime_checkable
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

# Output is bounded *while* it is read, never only after accumulation.
_MAX_STDOUT_BYTES = 256 * 1024
_MAX_STDERR_TAIL = 4096
_READ_CHUNK = 8192


class _SttTimeout(Exception):
    pass


#: True when this interpreter runs on Windows (patchable test seam).
_WINDOWS = os.name == "nt"

#: Well-known SIDs permitted alongside the current user: LOCAL SYSTEM and
#: BUILTIN\Administrators.  Comparisons are exact SID strings - never
#: account-name suffixes - so localized Windows names cannot confuse them.
_ALLOWED_SYSTEM_SIDS = ("s-1-5-18", "s-1-5-32-544")

_SID_PREFIX = "s-1-"


class _DirectoryAcl(NamedTuple):
    """A directory's security identity: ACE trustees, owner, protection."""

    principals: tuple[str, ...]  # SID strings, lowercased
    owner: str  # SID string, lowercased
    protected: bool  # True = inheritance disabled (explicit ACEs only)


def _current_user_sid() -> str:
    """The executing user's exact SID (Windows only; empty elsewhere)."""
    try:
        import win32api  # type: ignore
        import win32security  # type: ignore
    except ImportError:
        return ""
    try:
        token = win32security.OpenProcessToken(
            win32api.GetCurrentProcess(), win32security.TOKEN_QUERY
        )
        user, _ = win32security.GetTokenInformation(token, win32security.TokenUser)
        return str(win32security.ConvertSidToStringSid(user)).lower()
    except Exception:
        return ""


def _windows_directory_acl(path: str) -> _DirectoryAcl | None:
    """Read the DACL/owner/protection of ``path`` via the Windows security API.

    Exact SIDs only - no localized ``icacls`` text parsing.  Returns ``None``
    when the ACL cannot be established, and the caller then FAILS CLOSED
    rather than writing audio into an unverified directory.
    """
    try:
        import win32security
    except ImportError:
        return None
    try:
        security = win32security.GetNamedSecurityInfo(
            path,
            win32security.SE_FILE_OBJECT,
            win32security.OWNER_SECURITY_INFORMATION
            | win32security.DACL_SECURITY_INFORMATION,
        )
        owner = security.GetSecurityDescriptorOwner()
        dacl = security.GetSecurityDescriptorDacl()
        principals: list[str] = []
        if dacl is not None:
            for index in range(dacl.GetAceCount()):
                ace = dacl.GetAce(index)
                trustee = ace[-1]
                sid = win32security.ConvertSidToStringSid(trustee)
                principals.append(str(sid).lower())
        control, _revision = security.GetSecurityDescriptorControl()
        protected = bool(control & 0x1000)  # SE_DACL_PROTECTED
        return _DirectoryAcl(
            principals=tuple(principals),
            owner=str(win32security.ConvertSidToStringSid(owner)).lower(),
            protected=protected,
        )
    except Exception:
        return None


def verify_private_directory(
    path: str,
    *,
    windows: bool,
    user_sid: str = "",
    acl_provider: Callable[[str], _DirectoryAcl | None] | None = None,
    reparse_checker: Callable[[str], bool] | None = None,
) -> str | None:
    """Verify ``path`` is a directory private to the current user only.

    Returns ``None`` when verified, otherwise a bounded refusal reason.
    Windows (``chmod`` is not ACL enforcement there): the directory must not
    be a reparse point; inheritance must be disabled (explicit ACEs only);
    the OWNER must be the current user, SYSTEM or Administrators; and every
    ACE trustee must be one of those exact SIDs.  POSIX: no symlink and no
    group/other permission bits.
    """
    if not path:
        return "private temporary directory is not configured"
    try:
        info = os.lstat(path)
    except OSError:
        return "private temporary directory is missing"
    if not stat.S_ISDIR(info.st_mode):
        return "private temporary directory is not a directory"
    checker = reparse_checker or _is_reparse_point_path
    if checker(path):
        return "private temporary directory is a reparse point"
    if windows:
        provider = acl_provider or _windows_directory_acl
        acl = provider(path)
        if acl is None:
            return "private temporary directory ACL could not be established"
        user = user_sid.strip().lower() or _current_user_sid()
        if not user.startswith(_SID_PREFIX):
            return "current user SID could not be established"
        allowed = {user, *_ALLOWED_SYSTEM_SIDS}
        if acl.owner not in allowed:
            return f"private temporary directory owner is not the current user: {acl.owner}"
        if not acl.protected:
            return "private temporary directory inherits access rules"
        for principal in acl.principals:
            if principal not in allowed:
                return f"private temporary directory ACL grants access to {principal}"
        return None
    if stat.S_IMODE(info.st_mode) & 0o077:
        return "private temporary directory is accessible to other users"
    return None


def _is_reparse_point_path(path: str) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


class _SttCancelled(Exception):
    pass


def _write_ephemeral_wav(pcm: bytes, sample_rate_hz: int, wav_dir: str = "") -> str:
    """Write one explicitly ephemeral 16-bit mono WAV for the CLI.

    Privacy contract (documented in PHASE5_VOICE_AMBIENT_ACCEPTANCE.md):
    the file lives in the REVIEWED private temporary directory (ACL/
    ownership verified before use; ``wav_dir``) — or, only where POSIX
    permissions are real, the OS temporary directory with user-only
    permissions — is never placed in the workspace, model root or any
    persistent store, and the caller deletes THIS exact file on every path.
    It is a transport format for the subprocess, not a recording.
    """
    fd, path = tempfile.mkstemp(
        prefix="aether-stt-", suffix=".wav", dir=wav_dir or None
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            os.chmod(path, 0o600)
            with wave.open(handle, "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(sample_rate_hz)
                wav.writeframes(pcm)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(path)
        raise
    return path


def _parse_whisper_output(
    stdout: bytes, default_language: str
) -> tuple[str, dict[str, float], str]:
    """Parse the pinned runtime's stdout honestly.

    The verified contract is plain transcription text on stdout (whisper-cli
    ``-nt -np``).  A JSON object carrying ``text`` is also accepted for
    runtimes built with JSON stdout; a reported ``avg_logprob`` passes
    through unmapped-but-bounded.  No confidence is ever fabricated when
    the runtime omits one.
    """
    raw = stdout.decode("utf-8", "replace").strip()
    if raw.startswith("{"):
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            text = str(payload.get("text", ""))
            metrics: dict[str, float] = {}
            for key in ("avg_logprob", "no_speech_prob", "compression_ratio"):
                value = payload.get(key)
                if isinstance(value, int | float) and not isinstance(value, bool):
                    metrics[key] = float(value)
            language = str(payload.get("language", default_language))
            return text, metrics, language
    return raw, {}, default_language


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
        sample_rate_hz: int = 16_000,
        runner: Callable[..., subprocess.CompletedProcess[bytes]] | None = None,
        wav_dir: str = "",
        acl_provider: Callable[[str], _DirectoryAcl | None] | None = None,
        reparse_checker: Callable[[str], bool] | None = None,
    ) -> None:
        self._executable = executable
        self._model = model
        self._executable_path = executable_path
        self._model_path = model_path
        self._deadline_seconds = deadline_seconds
        self._sample_rate_hz = sample_rate_hz
        # ``runner`` is an explicit test seam.  Production uses the bounded
        # Popen path below; the seam is never selected implicitly.
        self._runner = runner
        self._active: subprocess.Popen[bytes] | None = None
        self._cancel_requested = False
        # Private ephemeral-WAV directory (Phase 5 Part B native privacy).
        # The directory is verified to be current-user-only BEFORE any audio
        # is written (exact SID comparison on Windows: owner, complete ACE
        # set, disabled inheritance, no reparse points); refusal here is
        # fail-closed.  Every WAV created is tracked as an owned resource and
        # deleted by EXACT path (never a wildcard).
        self._owned_wavs: list[str] = []
        self._wav_dir = self._verified_wav_dir(wav_dir, acl_provider, reparse_checker)

    def owned_temporary_resources(self) -> tuple[str, ...]:
        """Exact owned ephemeral WAVs currently on disk (all deleted on settle)."""
        return tuple(self._owned_wavs)

    def _verified_wav_dir(
        self,
        wav_dir: str,
        acl_provider: Callable[[str], _DirectoryAcl | None] | None = None,
        reparse_checker: Callable[[str], bool] | None = None,
    ) -> str:
        if not wav_dir:
            if _WINDOWS:
                raise ValueError(
                    "a verified private temporary directory is required on Windows"
                )
            return ""
        reason = verify_private_directory(
            wav_dir,
            windows=_WINDOWS,
            acl_provider=acl_provider,
            reparse_checker=reparse_checker,
        )
        if reason is not None:
            raise ValueError(reason)
        return wav_dir

    def _argv(
        self,
        audio_path: str,
        *,
        language: str,
        detect_language: bool,
    ) -> list[str]:
        """The verified whisper.cpp CLI contract.

        whisper.cpp's CLI (``main``/``whisper-cli``) reads an audio *file*
        via ``-f <path>`` (WAV, 16-bit PCM mono).  It does NOT accept raw
        PCM on stdin, so segments are written to an explicitly ephemeral
        WAV file (see :meth:`transcribe`).  ``-nt`` suppresses timestamps
        and ``-np`` suppresses progress prints; the result is the plain
        transcription text on stdout.  A fixed argument vector is used;
        nothing is interpolated into a shell string.
        """
        argv = [
            self._executable_path,
            "-m",
            self._model_path,
            "-f",
            audio_path,
            "-nt",
            "-np",
            "-t",
            "4",
        ]
        if detect_language:
            argv += ["-dl"]
        else:
            argv += ["-l", language]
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
        # Integrity is re-verified immediately before the spawn so an asset
        # swapped after health() cannot run (supply-chain TOCTOU, WP9).
        for asset, path, label in (
            (self._executable, self._executable_path, "runtime"),
            (self._model, self._model_path, "model"),
        ):
            if asset is None or not path:
                raise SttError(
                    VoiceFailure(
                        code=VoiceFailureCode.RUNTIME_UNAVAILABLE,
                        message=f"whisper.cpp {label} asset is not provisioned",
                        component="stt.whisper_cpp",
                    )
                )
            ok, detail = verify_asset(asset, path)
            if not ok:
                raise SttError(
                    VoiceFailure(
                        code=VoiceFailureCode.ASSET_INTEGRITY_FAILED,
                        message=f"whisper.cpp {label} asset failed re-verification",
                        component="stt.whisper_cpp",
                        detail=detail,
                    )
                )
        # Privacy: raw audio touches disk only as an explicitly ephemeral
        # WAV file (user-only permissions, OS temp directory, never inside
        # the workspace or model root) and is deleted in the ``finally``
        # below on every path including cancellation and timeout.  Raw-audio
        # persistence remains disabled; this file is not a recording.
        audio_path = _write_ephemeral_wav(
            segment.pcm, self._sample_rate_hz, self._wav_dir
        )
        self._owned_wavs.append(audio_path)
        try:
            try:
                returncode, stdout, stderr_tail = self._invoke(
                    self._argv(audio_path, language=language, detect_language=detect_language)
                )
            except _SttTimeout as exc:
                raise SttError(
                    VoiceFailure(
                        code=VoiceFailureCode.RECOGNITION_TIMEOUT,
                        message="whisper.cpp transcription exceeded its deadline",
                        component="stt.whisper_cpp",
                        retriable=True,
                    )
                ) from exc
            except _SttCancelled as exc:
                raise SttError(
                    VoiceFailure(
                        code=VoiceFailureCode.CANCELLED,
                        message="whisper.cpp transcription was cancelled",
                        component="stt.whisper_cpp",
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
        finally:
            with contextlib.suppress(OSError):
                os.unlink(audio_path)
            with contextlib.suppress(ValueError):
                self._owned_wavs.remove(audio_path)
        if returncode != 0:
            raise SttError(
                VoiceFailure(
                    code=VoiceFailureCode.INTERNAL_ERROR,
                    message="whisper.cpp exited with a failure status",
                    component="stt.whisper_cpp",
                    retriable=True,
                    detail=f"exit status {returncode}: {stderr_tail[:200]}",
                )
            )
        raw_text, decoder_metrics, detected_language = _parse_whisper_output(stdout, language)
        text = _normalize_text(raw_text)
        if len(text) < MIN_TRANSCRIPT_CHARS:
            return self._refused(session_id, generation, mode, VoiceFailureCode.TRANSCRIPT_REFUSED)
        # WP6: raw decoder metrics keep their actual meanings.  The whisper.cpp
        # CLI exposes NO calibrated probability, so ``value`` stays None — the
        # former arbitrary linear mapping of avg_logprob is removed and never
        # presented as calibrated confidence.
        confidence = ConfidenceReport(decoder_metrics=dict(decoder_metrics))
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

    def _invoke(self, argv: list[str]) -> tuple[int, bytes, str]:
        if self._runner is not None:
            try:
                completed = self._runner(
                    argv,
                    capture_output=True,
                    text=False,
                    timeout=self._deadline_seconds,
                    shell=False,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise _SttTimeout() from exc
            stderr = completed.stderr or b""
            return (
                completed.returncode,
                completed.stdout or b"",
                stderr.decode("utf-8", "replace")[-_MAX_STDERR_TAIL:],
            )
        return self._run_bounded(argv)

    def _run_bounded(self, argv: list[str]) -> tuple[int, bytes, str]:
        """Spawn whisper.cpp with bounded reads, a deadline and kill-on-cancel."""
        self._cancel_requested = False
        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
            )
        except OSError:
            raise
        self._active = proc
        stdout = bytearray()
        stderr = bytearray()

        def drain(stream: object, sink: bytearray, cap: int) -> None:
            try:
                while True:
                    chunk = stream.read(_READ_CHUNK)  # type: ignore[attr-defined]
                    if not chunk:
                        break
                    if len(sink) < cap:
                        sink.extend(chunk[: cap - len(sink)])
            except Exception:
                pass

        readers = [
            threading.Thread(
                target=drain, args=(proc.stdout, stdout, _MAX_STDOUT_BYTES), daemon=True
            ),
            threading.Thread(
                target=drain, args=(proc.stderr, stderr, _MAX_STDERR_TAIL), daemon=True
            ),
        ]
        for thread in readers:
            thread.start()
        deadline = time.monotonic() + self._deadline_seconds
        try:
            while proc.poll() is None:
                if self._cancel_requested:
                    proc.kill()
                    proc.wait(timeout=5)
                    raise _SttCancelled()
                if time.monotonic() > deadline:
                    proc.kill()
                    proc.wait(timeout=5)
                    raise _SttTimeout()
                time.sleep(0.02)
            for thread in readers:
                thread.join(timeout=2.0)
        finally:
            self._active = None
            if proc.poll() is None:  # pragma: no cover - defensive
                with contextlib.suppress(Exception):
                    proc.kill()
        return (
            proc.returncode,
            bytes(stdout),
            bytes(stderr).decode("utf-8", "replace")[-_MAX_STDERR_TAIL:],
        )

    def cancel(self) -> None:
        """Cancel the owned active worker; bounded cleanup, no orphan process."""
        self._cancel_requested = True
        active = self._active
        if active is not None and active.poll() is None:
            with contextlib.suppress(Exception):
                active.kill()

    def shutdown(self) -> None:
        self.cancel()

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


class DisabledSTT:
    """Speech recognition explicitly disabled; typed input is unaffected."""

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
        del segment, session_id, generation, mode, language, detect_language
        raise SttError(
            VoiceFailure(
                code=VoiceFailureCode.RECOGNITION_UNAVAILABLE,
                message="speech recognition is disabled by configuration",
                component="stt.disabled",
            )
        )

    def health(self) -> RuntimeHealth:
        return RuntimeHealth(
            component="stt.disabled",
            state=RuntimeComponentState.UNAVAILABLE,
            reason=VoiceFailureCode.RECOGNITION_UNAVAILABLE,
            detail="speech recognition is disabled by configuration",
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
