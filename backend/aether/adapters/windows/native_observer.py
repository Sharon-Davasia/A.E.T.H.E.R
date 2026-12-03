"""Native Windows observer source (Phase 3, corrected sec.2.1/2.2).

One dedicated native observer thread owns message-queue
initialization, ``SetWinEventHook`` registration, callback lifetime,
the message pump, unregistration and final cleanup — registration,
pumping and unregistration never happen on any other thread, as the
Win32 API requires. Startup completes only after the native thread
acknowledges initialization (bounded wait); a failed initialization
is reported truthfully and no hook is left registered. Shutdown keeps
its thread reference when a join times out and reports failure.

Metadata providers (ctypes, Windows-only): process creation time,
session id, minimal process name, elevation (unknown — never false —
when inspection fails), top-level window enumeration and foreground
identification. No command lines, environment, or document content
are inspected.

Activation remains disabled: ordinary startup never constructs this
class, the composition root does not import it, and ``start()``
requires an :class:`ActivationContext` mintable only by the future
trusted-composition factory or the explicit fake-API test seam.
Python module privacy is not claimed to be a security boundary; the
actual enablement security design is in PHASE3_R1_DESIGN/ADR-015.
"""

from __future__ import annotations

import contextlib
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol

from aether.core.apps.launch_authority import (
    IntegrityEvidence,
    evidence_satisfies_method,
    integrity_digest_of,
)
from aether.core.contracts.app_window import LaunchMethod, application_identity_key
from aether.world_state.observer import ObserverUnavailable, WindowEvent, WindowEventKind
from aether.world_state.privacy import ContextClassification

EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_OBJECT_CREATE = 0x8000
EVENT_OBJECT_DESTROY = 0x8001
EVENT_OBJECT_SHOW = 0x8002
EVENT_OBJECT_HIDE = 0x8003
EVENT_OBJECT_STATECHANGE = 0x800A
OBJID_WINDOW = 0
CHILDID_SELF = 0

_EVENT_MAP = {
    EVENT_SYSTEM_FOREGROUND: WindowEventKind.FOREGROUND_CHANGED,
    EVENT_OBJECT_CREATE: WindowEventKind.WINDOW_CREATED,
    EVENT_OBJECT_DESTROY: WindowEventKind.WINDOW_DESTROYED,
    EVENT_OBJECT_SHOW: WindowEventKind.WINDOW_STATE_CHANGED,
    EVENT_OBJECT_HIDE: WindowEventKind.WINDOW_STATE_CHANGED,
    EVENT_OBJECT_STATECHANGE: WindowEventKind.WINDOW_STATE_CHANGED,
}


class NativeObserverDisabled(RuntimeError):
    """Native observation was requested without activation context."""


@dataclass(frozen=True, slots=True)
class ActivationContext:
    issuer: str
    # A03: the validated bootstrap bindings are retained and enforced,
    # never discarded after validation.
    session_id: str = ""
    activation_epoch: str = ""
    activation_scope: str = ""
    worker_id: str = ""
    permitted_operations: frozenset[str] = frozenset({"inspect", "invoke", "health", "shutdown"})
    expires_at: float = 0.0  # epoch seconds; 0 = no expiry minted

    def operation_permitted(self, operation: str, *, now: float) -> bool:
        if self.expires_at and now > self.expires_at:
            return False
        return operation in self.permitted_operations


_COMPOSITION_ISSUER = "aether-trusted-composition"


def _mint_activation_context() -> ActivationContext:  # pragma: no cover - future wiring
    return ActivationContext(issuer=_COMPOSITION_ISSUER)


def activation_context_from_parent_bootstrap(payload: object) -> ActivationContext:
    """Mint an activation context from a parent-owned bootstrap.

    The bootstrap arrives only over the worker's private parent-owned
    stdin pipe before any request is served (the same trusted
    bootstrap channel the desktop service uses). It must name the
    trusted-composition issuer and bounded session/epoch/scope
    identities; anything else is refused and the worker never starts.
    This is not an environment flag, CLI argument or importable token:
    without a parent that owns the pipe and writes this first line,
    no context exists.
    """
    if not isinstance(payload, dict):
        raise ValueError("worker bootstrap is malformed")
    if payload.get("issuer") != _COMPOSITION_ISSUER:
        raise ValueError("worker bootstrap issuer is not trusted")
    for field_name in ("session_id", "activation_epoch", "activation_scope"):
        value = payload.get(field_name)
        if not isinstance(value, str) or not value or len(value) > 128:
            raise ValueError("worker bootstrap identity is malformed")
    operations = payload.get("permitted_operations", ["inspect", "invoke", "health", "shutdown"])
    if (
        not isinstance(operations, list)
        or not operations
        or not all(
            isinstance(o, str) and o in ("inspect", "invoke", "health", "shutdown")
            for o in operations
        )
    ):
        raise ValueError("worker bootstrap operations are malformed")
    expires = payload.get("expires_at", 0)
    if not isinstance(expires, (int, float)) or isinstance(expires, bool) or expires < 0:
        raise ValueError("worker bootstrap expiry is malformed")
    import time as _time

    if expires and _time.time() > float(expires):
        raise ValueError("worker bootstrap has expired")
    return ActivationContext(
        issuer=_COMPOSITION_ISSUER,
        session_id=str(payload["session_id"]),
        activation_epoch=str(payload["activation_epoch"]),
        activation_scope=str(payload["activation_scope"]),
        worker_id=str(payload.get("worker_id", "")),
        permitted_operations=frozenset(operations),
        expires_at=float(expires),
    )


class Win32ObserverApi(Protocol):
    """Injectable Win32 surface. All hook/pump calls are thread-affine."""

    def initialize_message_queue(self) -> None: ...
    def set_win_event_hook(
        self, event_type: int, callback: Callable[[int, int, int, int], None]
    ) -> int: ...
    def unhook_win_event(self, handle: int) -> bool: ...
    def message_pump(self, should_stop: Callable[[], bool]) -> None: ...
    def post_pump_quit(self) -> None: ...
    def get_window_process_id(self, hwnd: int) -> int: ...
    def get_process_creation_time(self, pid: int) -> str | None: ...
    def get_process_session_id(self, pid: int) -> int | None: ...
    def get_process_name(self, pid: int) -> str | None: ...

    def get_process_image_path(self, pid: int) -> str | None: ...

    def get_process_aumid(self, pid: int) -> str | None: ...

    def get_process_package_full_name(self, pid: int) -> str | None: ...
    def is_process_elevated(self, pid: int) -> bool | None: ...  # None = unknown
    def enumerate_windows(self) -> list[tuple[int, int]]: ...  # raises on failure
    def get_foreground_window(self) -> int: ...


def native_observer_available() -> tuple[bool, str]:
    if sys.platform != "win32":
        return (False, "native_observer_requires_windows")
    return (True, "available_but_not_activated")


class NativeWindowsEventSource:
    """WinEvent source whose dedicated thread owns all native state."""

    def __init__(
        self, *, api: Win32ObserverApi, activation: ActivationContext | None = None
    ) -> None:
        self._api = api
        self._activation = activation
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._emit: Callable[[WindowEvent], None] | None = None
        self._lock = threading.Lock()

    @classmethod
    def for_testing(cls, api: Win32ObserverApi) -> NativeWindowsEventSource:
        """Explicit test seam for fake APIs (never native evidence)."""
        return cls(api=api, activation=ActivationContext(issuer="test-fake-api"))

    @classmethod
    def production(cls) -> NativeWindowsEventSource:  # pragma: no cover - win32 only
        if sys.platform != "win32":
            raise ObserverUnavailable("native_observer_requires_windows")
        return cls(api=_CtypesWin32Api(), activation=None)

    # -- lifecycle -------------------------------------------------------
    def start(self, emit: Callable[[WindowEvent], None], *, timeout: float = 5.0) -> None:
        if self._activation is None:
            raise NativeObserverDisabled(
                "native observation requires a trusted-composition activation context"
            )
        with self._lock:
            if self._thread is not None:
                return
            self._emit = emit
            self._stop.clear()
            started = threading.Event()
            failure: list[BaseException] = []

            def _run() -> None:
                hooks: list[int] = []
                try:
                    self._api.initialize_message_queue()
                    for event_type in _EVENT_MAP:
                        handle = self._api.set_win_event_hook(event_type, self._on_native_event)
                        if not handle:
                            raise ObserverUnavailable("SetWinEventHook registration failed")
                        hooks.append(handle)
                except BaseException as exc:  # initialization failure
                    # Partial initialization must not leak hooks:
                    # unhook whatever was installed, on this (the
                    # owning) thread, before reporting the failure.
                    for handle in hooks:
                        with contextlib.suppress(Exception):
                            self._api.unhook_win_event(handle)
                    failure.append(exc)
                    started.set()
                    return
                started.set()  # startup acknowledged only after hooks live
                try:
                    self._api.message_pump(lambda: self._stop.is_set())
                finally:
                    for handle in hooks:
                        with contextlib.suppress(Exception):
                            self._api.unhook_win_event(handle)

            thread = threading.Thread(target=_run, name="aether-native-observer", daemon=True)
            self._thread = thread
            thread.start()
            if not started.wait(timeout=timeout):
                self._stop.set()
                with contextlib.suppress(Exception):
                    self._api.post_pump_quit()
                raise ObserverUnavailable("native observer startup acknowledgement timed out")
            if failure:
                thread.join(timeout=timeout)
                self._thread = None
                self._emit = None
                raise ObserverUnavailable(f"native observer failed to start: {failure[0]}")

    def stop(self, timeout: float = 2.0) -> bool:
        """Bounded shutdown; False (thread retained) if it stays alive."""
        self._stop.set()
        with contextlib.suppress(Exception):
            self._api.post_pump_quit()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
            if thread.is_alive():
                return False  # reference retained; never discarded
            self._thread = None
        self._emit = None
        return True

    def reconcile(self) -> list[WindowEvent]:
        """Complete enumeration snapshot; failure raises (never empty)."""
        if self._activation is None:
            raise NativeObserverDisabled(
                "native observation requires a trusted-composition activation context"
            )
        windows = self._api.enumerate_windows()  # may raise -> uncertainty upstream
        foreground = 0
        with contextlib.suppress(Exception):
            foreground = self._api.get_foreground_window()
        events: list[WindowEvent] = []
        for hwnd, pid in windows:
            event_type = (
                EVENT_SYSTEM_FOREGROUND if hwnd == foreground and hwnd else EVENT_OBJECT_SHOW
            )
            events.append(self._normalize(event_type, hwnd, pid))
        return events

    # -- internals ---------------------------------------------------------
    def _on_native_event(self, event_type: int, hwnd: int, _id_object: int, _id_child: int) -> None:
        # Only top-level window events: child/accessibility object
        # events must not masquerade as window lifecycle events.
        if _id_object != OBJID_WINDOW or _id_child != CHILDID_SELF:
            return
        if self._emit is None or self._stop.is_set():
            return
        pid = 0
        with contextlib.suppress(Exception):
            pid = self._api.get_window_process_id(hwnd)
        self._emit(self._normalize(event_type, hwnd, pid))

    def _normalize(self, event_type: int, hwnd: int, pid: int) -> WindowEvent:
        """Capture only the process-instance and privilege facts.

        Attribution/integrity verification runs after this event has
        entered the bounded observer consumer (or reconciliation
        snapshot path), never in the native callback. In particular,
        a process basename is not an application identity and is not
        copied into the event as a fallback.
        """
        kind = _EVENT_MAP.get(event_type, WindowEventKind.WINDOW_STATE_CHANGED)
        creation: str | None = None
        elevated: bool | None = None
        if pid:
            with contextlib.suppress(Exception):
                creation = self._api.get_process_creation_time(pid)
            with contextlib.suppress(Exception):
                elevated = self._api.is_process_elevated(pid)
        return WindowEvent(
            kind=kind,
            hwnd=hwnd,
            pid=pid,
            process_creation_time=creation,
            app_identity=None,
            identity_method=None,
            # Exact attribution is required before the composition
            # boundary can positively classify metadata collection.
            classification=ContextClassification.UNKNOWN,
            elevated=elevated,
            source="windows-winevent",
        )


class _CtypesWin32Api:  # pragma: no cover - exercised only on Windows
    """Real ctypes Win32 implementation (Windows only, not activated).

    Pointer-width-safe signatures are declared for every call used.
    """

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise ObserverUnavailable("native_observer_requires_windows")
        import ctypes

        self._ctypes: Any = ctypes
        self._user32: Any = ctypes.windll.user32
        self._kernel32: Any = ctypes.windll.kernel32
        self._callback_type: Any = ctypes.WINFUNCTYPE(
            None,
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_long,
            ctypes.c_long,
            ctypes.c_uint,
            ctypes.c_uint,
        )
        self._callbacks: list[object] = []
        self._thread_id: int = 0
        user32 = self._user32
        user32.SetWinEventHook.restype = ctypes.c_void_p
        user32.SetWinEventHook.argtypes = [
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_uint,
        ]
        # Win32 BOOL is a 4-byte int, not a 1-byte C bool (N3-R5).
        user32.UnhookWinEvent.restype = ctypes.c_int
        user32.UnhookWinEvent.argtypes = [ctypes.c_void_p]
        user32.GetWindowThreadProcessId.restype = ctypes.c_uint
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
        kernel32 = self._kernel32
        # Handle-width safety: process handles are pointer-width and
        # must never be truncated through a default C-int restype.
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.OpenProcess.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_uint]  # BOOL as int
        kernel32.CloseHandle.restype = ctypes.c_int  # BOOL
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.GetApplicationUserModelId.restype = ctypes.c_long
        kernel32.GetApplicationUserModelId.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.c_wchar_p,
        ]
        kernel32.GetPackageFullName.restype = ctypes.c_long
        kernel32.GetPackageFullName.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.c_wchar_p,
        ]

    # -- hook/pump (observer thread only) ---------------------------------
    def initialize_message_queue(self) -> None:
        ctypes = self._ctypes
        self._thread_id = int(self._kernel32.GetCurrentThreadId())
        msg = ctypes.create_string_buffer(48)
        self._user32.PeekMessageW(msg, None, 0, 0, 0)  # create the queue

    def set_win_event_hook(self, event_type: int, callback: Any) -> int:
        def _hook(_h, event, hwnd, id_object, id_child, _t, _time):  # type: ignore[no-untyped-def]
            callback(int(event), int(hwnd or 0), int(id_object), int(id_child))

        c_callback = self._callback_type(_hook)
        self._callbacks.append(c_callback)
        handle = self._user32.SetWinEventHook(
            event_type,
            event_type,
            None,
            c_callback,
            0,
            0,
            0,  # WINEVENT_OUTOFCONTEXT
        )
        return int(handle or 0)

    def unhook_win_event(self, handle: int) -> bool:
        return bool(self._user32.UnhookWinEvent(handle))

    def message_pump(self, should_stop: Any) -> None:
        ctypes = self._ctypes
        msg = ctypes.create_string_buffer(48)
        while not should_stop():
            result = self._user32.GetMessageW(msg, None, 0, 0)
            if result in (0, -1):
                break
            self._user32.TranslateMessage(msg)
            self._user32.DispatchMessageW(msg)

    def post_pump_quit(self) -> None:
        if self._thread_id:
            self._user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)

    # -- bounded metadata providers ----------------------------------------
    def get_window_process_id(self, hwnd: int) -> int:
        ctypes = self._ctypes
        pid = ctypes.c_uint(0)
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    def _open_process(self, pid: int) -> Any:
        # PROCESS_QUERY_LIMITED_INFORMATION (0x1000) only.
        return self._kernel32.OpenProcess(0x1000, False, pid)

    def get_process_aumid(self, pid: int) -> str | None:
        """Exact application user model id of a packaged process.

        Platform-reported via GetApplicationUserModelId; a process
        without a package (ERROR_APPMODEL_NO_PACKAGE) or any failure
        yields None, which the observation provider treats as no
        packaged identity - never as a guess.
        """
        ctypes = self._ctypes
        kernel32 = self._kernel32
        ERROR_APPMODEL_NO_PACKAGE = 15700
        ERROR_INSUFFICIENT_BUFFER = 122
        handle = self._open_process(pid)
        if not handle:
            return None
        try:
            length = ctypes.c_uint32(0)
            result = kernel32.GetApplicationUserModelId(handle, ctypes.byref(length), None)
            if result == ERROR_APPMODEL_NO_PACKAGE:
                return None
            if result != ERROR_INSUFFICIENT_BUFFER or length.value == 0 or length.value > 1024:
                return None
            buffer = ctypes.create_unicode_buffer(length.value)
            result = kernel32.GetApplicationUserModelId(handle, ctypes.byref(length), buffer)
            if result != 0:
                return None
            return str(buffer.value) or None
        finally:
            kernel32.CloseHandle(handle)

    def get_process_package_full_name(self, pid: int) -> str | None:
        """Exact package full name of a running packaged process.

        Platform-reported via GetPackageFullName on the process
        handle; a process without a package
        (ERROR_APPMODEL_NO_PACKAGE) or any failure yields None,
        which the observation provider treats as unavailable live
        identity and denies packaged attribution - never as a guess
        from the registered catalogue.
        """
        ctypes = self._ctypes
        kernel32 = self._kernel32
        ERROR_APPMODEL_NO_PACKAGE = 15700
        ERROR_INSUFFICIENT_BUFFER = 122
        handle = self._open_process(pid)
        if not handle:
            return None
        try:
            length = ctypes.c_uint32(0)
            result = kernel32.GetPackageFullName(handle, ctypes.byref(length), None)
            if result == ERROR_APPMODEL_NO_PACKAGE:
                return None
            if result != ERROR_INSUFFICIENT_BUFFER or length.value == 0 or length.value > 1024:
                return None
            buffer = ctypes.create_unicode_buffer(length.value)
            result = kernel32.GetPackageFullName(handle, ctypes.byref(length), buffer)
            if result != 0:
                return None
            return str(buffer.value) or None
        finally:
            kernel32.CloseHandle(handle)

    def get_process_creation_time(self, pid: int) -> str | None:
        ctypes = self._ctypes
        handle = self._open_process(pid)
        if not handle:
            return None
        try:
            creation = ctypes.c_ulonglong(0)
            exit_time = ctypes.c_ulonglong(0)
            kernel = ctypes.c_ulonglong(0)
            user = ctypes.c_ulonglong(0)
            ok = self._kernel32.GetProcessTimes(
                handle,
                ctypes.byref(creation),
                ctypes.byref(exit_time),
                ctypes.byref(kernel),
                ctypes.byref(user),
            )
            if not ok:
                return None
            # FILETIME (100ns since 1601) -> unix seconds -> ISO.
            import datetime as _dt

            unix = (int(creation.value) - 116444736000000000) / 10_000_000
            return _dt.datetime.fromtimestamp(unix, tz=_dt.UTC).isoformat()
        finally:
            self._kernel32.CloseHandle(handle)

    def get_process_session_id(self, pid: int) -> int | None:
        ctypes = self._ctypes
        session = ctypes.c_uint(0)
        ok = self._kernel32.ProcessIdToSessionId(pid, ctypes.byref(session))
        return int(session.value) if ok else None

    def get_process_name(self, pid: int) -> str | None:
        ctypes = self._ctypes
        handle = self._open_process(pid)
        if not handle:
            return None
        try:
            size = ctypes.c_uint(1024)
            buffer = ctypes.create_unicode_buffer(1024)
            ok = self._kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size))
            if not ok:
                return None
            path = buffer.value
            return path.replace("\\", "/").rsplit("/", 1)[-1] or None
        finally:
            self._kernel32.CloseHandle(handle)

    def get_process_image_path(self, pid: int) -> str | None:
        ctypes = self._ctypes
        handle = self._open_process(pid)
        if not handle:
            return None
        try:
            size = ctypes.c_uint(1024)
            buffer = ctypes.create_unicode_buffer(1024)
            ok = self._kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size))
            if not ok:
                return None
            return buffer.value or None
        finally:
            self._kernel32.CloseHandle(handle)

    def is_process_elevated(self, pid: int) -> bool | None:
        ctypes = self._ctypes
        handle = self._open_process(pid)
        if not handle:
            return None  # unknown, never "confirmed non-elevated"
        try:
            token = ctypes.c_void_p(0)
            if not self._ctypes.windll.advapi32.OpenProcessToken(
                handle, 0x0008, ctypes.byref(token)
            ):
                return None
            try:
                elevation = ctypes.c_uint(0)
                returned = ctypes.c_uint(0)
                ok = self._ctypes.windll.advapi32.GetTokenInformation(
                    token,
                    20,
                    ctypes.byref(elevation),
                    ctypes.sizeof(elevation),
                    ctypes.byref(returned),
                )
                if not ok:
                    return None
                return bool(elevation.value)
            finally:
                self._kernel32.CloseHandle(token)
        finally:
            self._kernel32.CloseHandle(handle)

    def enumerate_windows(self) -> list[tuple[int, int]]:
        ctypes = self._ctypes
        found: list[tuple[int, int]] = []
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _enum(hwnd, _lparam):  # type: ignore[no-untyped-def]
            if self._user32.IsWindowVisible(hwnd) and not self._user32.GetParent(hwnd):
                found.append((int(hwnd), self.get_window_process_id(hwnd)))
            return True

        c_callback = callback_type(_enum)
        if not self._user32.EnumWindows(c_callback, None):
            raise ObserverUnavailable("EnumWindows failed")
        return found

    def get_foreground_window(self) -> int:
        return int(self._user32.GetForegroundWindow() or 0)


def _live_package_matches(evidence: object, live_package_full_name: str | None) -> bool:
    """Running package identity must equal the fresh authorized one.

    Compares the process's own package full name (platform-reported)
    against the fresh integrity evidence for the registered record,
    including the version embedded in the full name. Missing or
    malformed identity on either side never matches.
    """
    if not live_package_full_name:
        return False
    from aether.adapters.windows.native_launcher import package_version_from_full_name

    authorized_full_name = getattr(evidence, "package_identity", None)
    if not authorized_full_name or str(authorized_full_name).casefold() != (
        live_package_full_name.casefold()
    ):
        return False
    authorized_version = getattr(evidence, "package_version", None)
    if authorized_version:
        live_version = package_version_from_full_name(live_package_full_name)
        if live_version is None or live_version != str(authorized_version):
            return False
    return True


@dataclass(frozen=True, slots=True)
class VerifiedProcessAttribution:
    """One process identity verified by method, instance, session and integrity."""

    app_id: str
    identity: str
    launch_method: LaunchMethod
    process_token: str
    process_creation_time: str
    integrity_sha256: str


class NativeObservationProvider:
    """Independent, method-aware native process observation (A01).

    Executable records require an exact absolute image path; AppsFolder
    records require the process's exact AUMID and live package evidence.
    Both routes require unique registration, known creation/session identity,
    and fresh method-appropriate integrity evidence. No basename, display-name,
    or catalogue-only fallback can attribute a process.
    """

    def __init__(
        self,
        *,
        api: Win32ObserverApi,
        records: list[Any],
        integrity_verifier: object,
    ) -> None:
        self._api = api
        self._records = tuple(records)
        self._verifier = integrity_verifier
        # Index both identity namespaces independently. Unsupported launch
        # methods still count as claimants for ambiguity, but are never
        # returned as an authorized attribution.
        self._by_executable_path: dict[tuple[str, str], list[Any]] = {}
        self._by_aumid: dict[tuple[str, str], list[Any]] = {}
        for record in self._records:
            identity = getattr(record, "executable_identity", None)
            path_key = application_identity_key(LaunchMethod.APPROVED_EXECUTABLE, identity)
            if path_key is not None:
                self._by_executable_path.setdefault(path_key, []).append(record)
            aumid_key = application_identity_key(LaunchMethod.APPS_FOLDER_ACTIVATION, identity)
            if aumid_key is not None:
                self._by_aumid.setdefault(aumid_key, []).append(record)

    def _session_id(self, pid: int) -> int | None:
        getter = getattr(self._api, "get_process_session_id", None)
        if not callable(getter):
            return None
        try:
            value = getter(pid)
        except Exception:
            return None
        if not isinstance(value, int) or isinstance(value, bool):
            return None
        return value

    def _fresh_integrity_evidence(self, record: Any) -> IntegrityEvidence | None:
        verify = getattr(self._verifier, "verify", None)
        if not callable(verify):
            return None
        try:
            evidence = verify(record)
        except Exception:
            return None
        if not isinstance(evidence, IntegrityEvidence):
            return None
        if evidence.location_digest != getattr(record, "location_digest", None):
            return None
        method = getattr(record, "launch_method", None)
        if not isinstance(method, LaunchMethod) or not evidence_satisfies_method(evidence, method):
            return None
        return evidence

    def _attribute_process(
        self,
        pid: int,
        *,
        own_session: int,
        expected_creation_time: str | None = None,
    ) -> VerifiedProcessAttribution | None:
        if pid <= 0:
            return None

        image_path: str | None = None
        image_getter = getattr(self._api, "get_process_image_path", None)
        if callable(image_getter):
            try:
                observed_path = image_getter(pid)
            except Exception:
                observed_path = None
            if isinstance(observed_path, str):
                image_path = observed_path
        path_key = application_identity_key(LaunchMethod.APPROVED_EXECUTABLE, image_path)
        path_claimants = self._by_executable_path.get(path_key, []) if path_key else []
        if len(path_claimants) > 1:
            return None  # duplicate exact executable identity: ambiguous
        path_record = path_claimants[0] if path_claimants else None

        observed_aumid: str | None = None
        aumid_getter = getattr(self._api, "get_process_aumid", None)
        if callable(aumid_getter):
            try:
                value = aumid_getter(pid)
            except Exception:
                value = None
            if isinstance(value, str):
                observed_aumid = value
        aumid_key = application_identity_key(LaunchMethod.APPS_FOLDER_ACTIVATION, observed_aumid)
        aumid_claimants = self._by_aumid.get(aumid_key, []) if aumid_key else []
        if len(aumid_claimants) > 1:
            return None  # duplicate exact AUMID identity: ambiguous
        aumid_record = aumid_claimants[0] if aumid_claimants else None

        if path_record is not None and aumid_record is not None and path_record is not aumid_record:
            return None  # independent exact identity routes disagree
        if aumid_record is not None:
            if (
                getattr(aumid_record, "launch_method", None)
                is not LaunchMethod.APPS_FOLDER_ACTIVATION
            ):
                return None  # a matching but unsupported record cannot authorize
            record = aumid_record
            identity = observed_aumid
            launch_method = LaunchMethod.APPS_FOLDER_ACTIVATION
        elif (
            path_record is not None
            and getattr(path_record, "launch_method", None) is LaunchMethod.APPROVED_EXECUTABLE
        ):
            record = path_record
            identity = image_path
            launch_method = LaunchMethod.APPROVED_EXECUTABLE
        else:
            return None  # unknown, unsupported or inaccessible identity
        if not identity or application_identity_key(launch_method, identity) is None:
            return None

        creation_getter = getattr(self._api, "get_process_creation_time", None)
        if not callable(creation_getter):
            return None
        try:
            creation = creation_getter(pid)
        except Exception:
            return None
        if not isinstance(creation, str) or not creation:
            return None
        if expected_creation_time is not None and creation != expected_creation_time:
            return None  # PID changed between event capture and attribution

        session = self._session_id(pid)
        if session is None or session != own_session:
            return None  # unknown or foreign session: deny identity

        evidence = self._fresh_integrity_evidence(record)
        if evidence is None:
            return None
        if launch_method is LaunchMethod.APPS_FOLDER_ACTIVATION:
            full_name_getter = getattr(self._api, "get_process_package_full_name", None)
            if not callable(full_name_getter):
                return None
            try:
                live_package_full_name = full_name_getter(pid)
            except Exception:
                return None
            if not isinstance(live_package_full_name, str) or not _live_package_matches(
                evidence, live_package_full_name
            ):
                return None  # live package/version is absent or disagrees

        return VerifiedProcessAttribution(
            app_id=str(getattr(record, "app_id", "")),
            identity=identity,
            launch_method=launch_method,
            process_token=f"{pid}:{creation}",
            process_creation_time=creation,
            integrity_sha256=integrity_digest_of(evidence),
        )

    def attribute_process(
        self, pid: int, *, expected_creation_time: str | None = None
    ) -> VerifiedProcessAttribution | None:
        """Resolve one process using the same policy as full observation."""
        import os

        own_session = self._session_id(os.getpid())
        if own_session is None:
            return None
        return self._attribute_process(
            pid,
            own_session=own_session,
            expected_creation_time=expected_creation_time,
        )

    def attribute_event(self, event: WindowEvent) -> WindowEvent:
        """Return a native event with verified identity or fail-closed unknown.

        This is called by the bounded observer consumer/snapshot path, not the
        WinEvent callback. Caller-supplied identity fields are always cleared
        before verification, so an event basename or display label cannot
        survive as an authorization claim.
        """
        unknown = replace(
            event,
            app_identity=None,
            identity_method=None,
            classification=ContextClassification.UNKNOWN,
        )
        if event.kind in (
            WindowEventKind.WINDOW_DESTROYED,
            WindowEventKind.PROCESS_EXITED,
            WindowEventKind.RECONCILIATION_REQUIRED,
        ):
            return unknown
        if event.elevated is not False or not event.process_creation_time:
            return unknown  # positive non-elevated classification is required
        attribution = self.attribute_process(
            event.pid, expected_creation_time=event.process_creation_time
        )
        if attribution is None:
            return unknown
        # Freshness after the (slow) verification: the HWND must still
        # belong to this exact process instance. An HWND recycled to
        # another process, or a PID whose creation time changed while
        # attribution ran, is never this window's identity.
        try:
            if int(self._api.get_window_process_id(event.hwnd)) != event.pid:
                return unknown
            if self._api.get_process_creation_time(event.pid) != event.process_creation_time:
                return unknown
        except Exception:
            return unknown
        return replace(
            unknown,
            app_identity=attribution.identity,
            identity_method=attribution.launch_method,
            classification=ContextClassification.PERMITTED_METADATA,
        )

    def observe(self):  # type: ignore[no-untyped-def]
        """Return only processes/windows passing the same verified attribution."""
        import os

        from aether.core.apps.verification import (
            ObservedProcess,
            ObservedWindow,
            PlatformObservation,
        )

        own_session = self._session_id(os.getpid())
        if own_session is None:
            return PlatformObservation(processes=(), windows=(), complete=False)
        try:
            enumerated = self._api.enumerate_windows()
        except Exception:
            return PlatformObservation(processes=(), windows=(), complete=False)

        processes: dict[str, ObservedProcess] = {}
        windows: list[ObservedWindow] = []
        for hwnd, pid in enumerated:
            attribution = self._attribute_process(pid, own_session=own_session)
            if attribution is None:
                continue
            existing = processes.get(attribution.process_token)
            if existing is not None and (
                existing.app_id != attribution.app_id
                or existing.integrity_sha256 != attribution.integrity_sha256
            ):
                continue  # process identity changed across windows: ambiguous
            if existing is None:
                processes[attribution.process_token] = ObservedProcess(
                    process_token=attribution.process_token,
                    app_id=attribution.app_id,
                    integrity_sha256=attribution.integrity_sha256,
                    started_after_attempt=True,
                )
            windows.append(
                ObservedWindow(
                    window_token=f"hwnd:{hwnd}",
                    process_token=attribution.process_token,
                    app_id=attribution.app_id,
                )
            )
        return PlatformObservation(
            processes=tuple(processes.values()), windows=tuple(windows), complete=True
        )

    def observe_fixture(self, fixture=None, process_token=None, hwnd=None, *, app_id=None):  # type: ignore[no-untyped-def]
        """Fixture-only live observation for the exact approved executable.

        This returns only the requested fixture process/window instance. The
        record must use the approved executable method and its full absolute
        image path must have one unique claimant. Creation/session identity and
        fresh method-appropriate integrity evidence are mandatory.
        """
        import os

        from aether.core.apps.verification import (
            ObservedProcess,
            ObservedWindow,
            PlatformObservation,
        )

        record = None
        if (
            fixture is not None
            and hasattr(fixture, "app_id")
            and hasattr(fixture, "executable_identity")
        ):
            record = fixture
        else:
            wanted = app_id or (fixture if isinstance(fixture, str) else None)
            if wanted is None and fixture is not None:
                wanted = getattr(fixture, "app_id", None)
            matches = [r for r in self._records if getattr(r, "app_id", None) == wanted]
            if len(matches) != 1:
                return PlatformObservation(processes=(), windows=(), complete=False)
            record = matches[0]

        identity = getattr(record, "executable_identity", None)
        identity_key = application_identity_key(LaunchMethod.APPROVED_EXECUTABLE, identity)
        if (
            getattr(record, "launch_method", None) is not LaunchMethod.APPROVED_EXECUTABLE
            or identity_key is None
        ):
            return PlatformObservation(processes=(), windows=(), complete=False)
        claimants = [
            r
            for r in self._records
            if application_identity_key(
                LaunchMethod.APPROVED_EXECUTABLE, getattr(r, "executable_identity", None)
            )
            == identity_key
        ]
        if len(claimants) != 1 or getattr(claimants[0], "app_id", None) != record.app_id:
            return PlatformObservation(processes=(), windows=(), complete=False)
        evidence = self._fresh_integrity_evidence(record)
        if evidence is None:
            return PlatformObservation(processes=(), windows=(), complete=False)
        digest = integrity_digest_of(evidence)

        own_session = self._session_id(os.getpid())
        if own_session is None:
            return PlatformObservation(processes=(), windows=(), complete=False)
        target_pid: int | None = None
        if process_token is not None:
            try:
                target_pid = int(str(process_token).split(":", 1)[0])
            except (TypeError, ValueError):
                return PlatformObservation(processes=(), windows=(), complete=False)
        try:
            enumerated = self._api.enumerate_windows()
        except Exception:
            return PlatformObservation(processes=(), windows=(), complete=False)

        processes: dict[str, ObservedProcess] = {}
        windows: list[ObservedWindow] = []
        for found_hwnd, pid in enumerated:
            if hwnd is not None and found_hwnd != hwnd:
                continue
            if target_pid is not None and pid != target_pid:
                continue
            image_getter = getattr(self._api, "get_process_image_path", None)
            if not callable(image_getter):
                continue
            try:
                image_path = image_getter(pid)
            except Exception:
                continue
            if (
                application_identity_key(LaunchMethod.APPROVED_EXECUTABLE, image_path)
                != identity_key
            ):
                continue
            creation_getter = getattr(self._api, "get_process_creation_time", None)
            if not callable(creation_getter):
                continue
            try:
                creation = creation_getter(pid)
            except Exception:
                continue
            if not isinstance(creation, str) or not creation:
                continue
            token = f"{pid}:{creation}"
            if process_token is not None and token != process_token:
                continue
            session = self._session_id(pid)
            if session is None or session != own_session:
                continue
            if token not in processes:
                processes[token] = ObservedProcess(
                    process_token=token,
                    app_id=record.app_id,
                    integrity_sha256=digest,
                    started_after_attempt=False,
                )
            windows.append(
                ObservedWindow(
                    window_token=f"hwnd:{found_hwnd}",
                    process_token=token,
                    app_id=record.app_id,
                )
            )
        return PlatformObservation(
            processes=tuple(processes.values()), windows=tuple(windows), complete=True
        )


class NativeForegroundProvider:  # pragma: no cover - Windows only
    """Bounded native window activation + foreground verification."""

    def __init__(self, *, user32: Any = None) -> None:
        if user32 is None:
            import ctypes

            windll: Any = getattr(ctypes, "windll", None)
            user32 = windll.user32
        self._user32: Any = user32

    def activate(self, hwnd: int) -> bool:
        """Bounded SetForegroundWindow attempt, verified by polling."""
        import time

        user32 = self._user32
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        except Exception:
            return False
        for _ in range(10):  # at most ~0.5s, then truthful failure
            if self.foreground_hwnd() == hwnd:
                return True
            time.sleep(0.05)
        return False

    def foreground_hwnd(self) -> int | None:
        try:
            hwnd = int(self._user32.GetForegroundWindow())
        except Exception:
            return None
        return hwnd or None
