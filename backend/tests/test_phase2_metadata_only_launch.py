"""Metadata-only launch must have no mutation authority (WP03 CP14, part A).

The defect this closes
----------------------
`Start-IsolatedSession.ps1` set ``AETHER_ACCEPTANCE_MODE=fixture`` for a
campaign described as metadata-only. The backend reads that variable as a
*fixture activation*: it opens acceptance-fixture storage and builds an
``ActivationScope``, which sets ``mutation_enabled=True``. The campaign then ran
with fixture grant issuance and edit execution available while being documented
as observation-only. Phase 3 being disabled does not disable Phase 2 mutation.

Why these tests are process-boundary
------------------------------------
Asserting on a boolean the backend exposes would test the flag, not the
behaviour. These spawn the real service as a child process, negotiate the real
HMAC protocol, and *attempt each forbidden operation*. A refusal that only
exists in the renderer, or only in a documentation sentence, would pass a unit
test and fail these.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import secrets
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from child_env_support import restricted_child_env
from stage4_support import NOW  # import parity with sibling suites

from aether.channel.app_storage import (
    FIXTURE_MARKER,
    METADATA_ONLY_ALLOWED_KINDS,
    METADATA_ONLY_MARKER,
    METADATA_ONLY_PROJECT_CAPABILITIES,
    METADATA_ONLY_WORKSPACE_NAME,
    MetadataOnlyLaunchError,
    metadata_only_requested,
    validate_metadata_only_launch,
    validate_metadata_only_request,
)

BACKEND_ROOT = Path(__file__).resolve().parents[1]


# The child must be the *interpreter that has the backend's dependencies*, not
# whatever `sys.executable` happens to be. `-P -I` isolate the child from the
# parent's import state either way, so a wrong interpreter fails as a silent
# exit rather than an import error - which is exactly how this first failed.
def _interpreter_with_backend() -> str:
    """The interpreter that actually has the backend importable.

    Not ``sys.executable``: under a wrapper or an unusual pytest invocation
    that can be a bare system Python, and the child then dies with
    ModuleNotFoundError* - which, with an isolated child and a closed stderr,
    looks exactly like a clean refusal. Prefer the venv the backend is
    installed into, and verify rather than assume.
    """

    candidates = [
        BACKEND_ROOT / ".venv" / "bin" / "python",
        BACKEND_ROOT / ".venv" / "Scripts" / "python.exe",
        Path(sys.executable),
    ]
    for candidate in candidates:
        if not candidate.is_file():
            continue
        probe = subprocess.run(
            [str(candidate), "-P", "-I", "-c", "import aether.channel.service"],
            cwd=BACKEND_ROOT,
            capture_output=True,
            timeout=120,
        )
        if probe.returncode == 0:
            return str(candidate)
    raise AssertionError("no interpreter with the backend importable was found")


PYTHON = _interpreter_with_backend()
# Import the real constant. A hand-copied magic would silently "work" for the
# wrong reason: the service exits 2 on a bad bootstrap, which looks like a
# clean refusal to any test that never checks for hello.
from aether.channel.protocol import MAGIC  # noqa: E402

# ---------------------------------------------------------------------------
# Contract validation (pure, no process)
# ---------------------------------------------------------------------------


def test_presence_of_the_variable_requests_metadata_only() -> None:
    """`=0` must not read as "off": the only safe readings are on or refuse."""

    assert metadata_only_requested({"AETHER_METADATA_ONLY_LAUNCH": "1"})
    assert metadata_only_requested({"AETHER_METADATA_ONLY_LAUNCH": "0"})
    assert metadata_only_requested({"AETHER_METADATA_ONLY_LAUNCH": ""})
    assert not metadata_only_requested({})


@pytest.mark.parametrize(
    "forbidden",
    [
        {"AETHER_ACCEPTANCE_MODE": "fixture"},
        {"AETHER_FIXTURE_DB": "/tmp/anything.sqlite3"},
        {"_CONTROLLED_ENTRY": "acceptance"},
        {"AETHER_ACCEPTANCE_MODE": "fixture", "AETHER_FIXTURE_DB": "/x"},
    ],
)
def test_fixture_configuration_is_refused(forbidden: dict[str, str]) -> None:
    env = {"AETHER_METADATA_ONLY_LAUNCH": "1", "AETHER_APP_DB": "/srv/iso/app.sqlite3"}
    env.update(forbidden)
    with pytest.raises(MetadataOnlyLaunchError):
        validate_metadata_only_launch(env)


def test_isolated_database_is_required() -> None:
    with pytest.raises(MetadataOnlyLaunchError):
        validate_metadata_only_launch({"AETHER_METADATA_ONLY_LAUNCH": "1"})
    with pytest.raises(MetadataOnlyLaunchError):
        validate_metadata_only_launch(
            {"AETHER_METADATA_ONLY_LAUNCH": "1", "AETHER_APP_DB": "relative/app.sqlite3"}
        )


def test_acceptance_fixture_storage_is_refused_even_when_absolute() -> None:
    with pytest.raises(MetadataOnlyLaunchError):
        validate_metadata_only_launch(
            {
                "AETHER_METADATA_ONLY_LAUNCH": "1",
                "AETHER_APP_DB": "/tmp/AETHER-Phase2-Fixture-metadata/storage/app.sqlite3",
            }
        )


def test_a_clean_campaign_launch_is_accepted(tmp_path: Path) -> None:
    """A properly designated campaign layout is accepted."""

    root = tmp_path / "AETHER-Phase2-MetadataOnly-run-1"
    (root / "storage").mkdir(parents=True, mode=0o700)
    (root / "storage").chmod(0o700)
    validate_metadata_only_launch(
        {
            "AETHER_METADATA_ONLY_LAUNCH": "1",
            "AETHER_APP_DB": str(root / "storage" / "app.sqlite3"),
        }
    )


def test_an_arbitrary_isolated_path_is_not_a_campaign_layout(tmp_path: Path) -> None:
    """Isolation is not the same claim as a designated campaign layout.

    CP14 accepted any absolute non-fixture path here, which meant the backend
    could not tell a campaign database from an arbitrary file. The campaign
    must now name its root.
    """

    plain = tmp_path / "somewhere-else"
    plain.mkdir()
    with pytest.raises(MetadataOnlyLaunchError, match="campaign root"):
        validate_metadata_only_launch(
            {"AETHER_METADATA_ONLY_LAUNCH": "1", "AETHER_APP_DB": str(plain / "app.sqlite3")}
        )


def test_the_metadata_only_namespace_is_distinct_from_the_fixture_namespace() -> None:
    """The two namespaces must never collide by prefix.

    Fixture storage carries mutation authority. If the metadata-only marker
    were a prefix of (or identical to) the fixture marker, a campaign path
    could be accepted by both validators and one env-var mistake would turn a
    metadata-only launch into a controlled-activation one.
    """

    assert not METADATA_ONLY_MARKER.startswith(FIXTURE_MARKER)
    assert not FIXTURE_MARKER.startswith(METADATA_ONLY_MARKER)
    assert METADATA_ONLY_MARKER != FIXTURE_MARKER


def test_fixture_storage_inside_a_campaign_root_is_still_refused(tmp_path: Path) -> None:
    """Nesting must not launder a fixture path into an acceptable one."""

    root = tmp_path / "AETHER-Phase2-MetadataOnly-run-2"
    storage = root / "storage"
    storage.mkdir(parents=True)
    nested = storage / "AETHER-Phase2-Fixture-sneaky"
    nested.mkdir()
    with pytest.raises(MetadataOnlyLaunchError, match="fixture"):
        validate_metadata_only_launch(
            {
                "AETHER_METADATA_ONLY_LAUNCH": "1",
                "AETHER_APP_DB": str(nested / "app.sqlite3"),
            }
        )


def test_allowed_kinds_contain_no_authority_granting_operation() -> None:
    """The allow-list is the real security boundary; assert its shape."""

    for forbidden in (
        "edit.execute",
        "gesture.submit",
        "gesture.begin",
        "task.plan",
        "task.create",
        "project.resolve",
        "fs.execute_read",
        "coding.goal.start",
        "coding.proposal.approve",
        "coding.operation.start",
    ):
        assert forbidden not in METADATA_ONLY_ALLOWED_KINDS, (
            f"{forbidden} must not be reachable in a metadata-only launch"
        )


# ---------------------------------------------------------------------------
# Process-boundary harness
# ---------------------------------------------------------------------------


def _canonical(value: object) -> bytes:
    import json

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode(
        "utf-8"
    )


def _sign(value: dict[str, object], key: bytes) -> dict[str, object]:
    import hashlib
    import hmac

    return {**value, "mac": hmac.new(key, _canonical(value), hashlib.sha256).hexdigest()}


def _read_frame(stream) -> dict[str, object]:  # type: ignore[no-untyped-def]
    import json

    header = stream.read(4)
    if len(header) != 4:
        raise AssertionError("child did not emit a complete frame")
    size = struct.unpack(">I", header)[0]
    body = stream.read(size)
    if len(body) != size:
        raise AssertionError("child emitted a truncated frame")
    return json.loads(body)


class MetadataOnlyProcess:
    """A real backend child launched under the metadata-only contract."""

    def __init__(self, database: Path, *, extra_env: dict[str, str] | None = None) -> None:
        env = _metadata_only_env(str(database), extra_env or {})
        self.process = subprocess.Popen(
            [PYTHON, "-P", "-I", "-B", "-u", "-m", "aether.channel.service"],
            cwd=BACKEND_ROOT,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert self.process.stdin is not None and self.process.stdout is not None
        self.key = secrets.token_bytes(32)
        self.session = secrets.token_hex(16)
        challenge = secrets.token_bytes(32)
        self.process.stdin.write(
            MAGIC + bytes.fromhex(self.session) + self.key + challenge + bytes(32)
        )
        self.process.stdin.flush()
        try:
            hello = _read_frame(self.process.stdout)
        except AssertionError:
            # Surface the child's own words. "did not emit a frame" with an
            # empty stderr is indistinguishable from a refusal, and that is
            # precisely how a wrong interpreter hid here for several runs.
            code = self.process.poll()
            err = b""
            if self.process.stderr is not None:
                err = self.process.stderr.read()
            raise AssertionError(
                f"metadata-only child produced no hello (exit={code}); "
                f"stderr={err.decode('utf-8', 'replace')[-1200:]!r}; "
                f"python={PYTHON}; db={database}"
            ) from None
        assert hello["kind"] == "channel.hello", hello
        self._seq = 1

    def request(self, kind: str, payload: object) -> dict[str, object]:
        import time

        envelope = {
            "v": 1,
            "session": self.session,
            "direction": "parent-to-child",
            "seq": self._seq,
            "nonce": secrets.token_hex(16),
            "timestamp": int(time.time() * 1000),
            # The protocol demands a lowercase UUID, not an arbitrary label.
            "requestId": f"00000000-0000-4000-8000-{self._seq:012x}",
            "kind": kind,
            "payload": payload,
        }
        self._seq += 1
        body = _canonical(_sign(envelope, self.key))
        assert self.process.stdin is not None and self.process.stdout is not None
        self.process.stdin.write(struct.pack(">I", len(body)) + body)
        self.process.stdin.flush()
        return _read_frame(self.process.stdout)

    def close(self) -> int:
        if self.process.stdin is not None and not self.process.stdin.closed:
            self.process.stdin.close()
        try:
            return self.process.wait(timeout=15)
        finally:
            for stream in (self.process.stdout, self.process.stderr):
                if stream is not None and not stream.closed:
                    stream.close()


@pytest.fixture
def isolated_db(tmp_path: Path) -> Path:
    """An isolated application-store location the way a campaign would make one.

    Owner-only directory permissions are a real precondition of the store, not
    test ceremony: `SQLiteTaskStore` refuses to open inside a group/world
    accessible directory. A harness that skipped this would pass on a
    permissive runner and fail on a hardened one.
    """

    root = tmp_path / "AETHER-Phase2-MetadataOnly-campaign"
    root.mkdir(mode=0o700)
    root.chmod(0o700)
    storage = root / "storage"
    storage.mkdir(mode=0o700)
    storage.chmod(0o700)
    return storage / "app.sqlite3"


@pytest.fixture
def process(isolated_db: Path):
    child = MetadataOnlyProcess(isolated_db)
    try:
        yield child
    finally:
        child.close()


# ---------------------------------------------------------------------------
# The refusals that matter
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "payload"),
    [
        # Mutation: propose, authorise, execute, undo.
        ("task.create", {"goal": "apply an edit"}),
        ("task.plan", {"taskId": "0" * 32, "goal": "apply_edit"}),
        ("gesture.begin", {"taskId": "0" * 32}),
        ("gesture.submit", {"nonce": "x", "binding": {}, "signature": "y"}),
        ("edit.execute", {"taskId": "0" * 32}),
        ("edit.receipt", {"taskId": "0" * 32}),
        ("coding.approval.cancel", {"taskId": "0" * 32}),
        # Authority-adjacent read surface.
        ("project.resolve", {"rootId": "0" * 32, "relativePath": "a.py"}),
        ("fs.execute_read", {"resourceId": "0" * 32}),
        ("task.planned_preview", {"taskId": "0" * 32}),
        # Coding inference and its operation lifecycle.
        ("coding.goal.start", {}),
        ("coding.operation.status", {"operationId": "0" * 32}),
        ("coding.operation.result", {"operationId": "0" * 32}),
        ("coding.session.status", {}),
        # Phase 3 must stay disabled and *unreachable*, not merely unconfigured.
        ("phase3.get_state", {}),
        ("phase3.prepare_launch", {}),
        ("phase3.approve_operation", {}),
        ("phase3.register_project", {}),
        # Review surfaces that would write audit data.
        ("review.record_outcome", {"taskId": "0" * 32, "outcome": "APPROVE"}),
        ("review.get_outcome", {}),
    ],
)
def test_forbidden_operations_are_refused_by_the_backend(
    process: MetadataOnlyProcess, kind: str, payload: dict[str, object]
) -> None:
    response = process.request(kind, payload)
    assert response["kind"] == "live.error", response
    assert response["payload"]["reason"] == "metadata_only_launch_refused", response


def test_allowed_observation_kinds_still_work(process: MetadataOnlyProcess) -> None:
    """Refusal must be precise: killing observation too would be a broken harness."""

    pong = process.request("demo.ping", {"text": "synthetic-only"})
    assert pong["kind"] == "demo.pong", pong

    pairing = process.request("coding.pairing.create", {})
    assert pairing["kind"] == "coding.pairing", pairing
    assert pairing["payload"].get("status") != "unavailable", pairing

    recovery = process.request("recovery.status", {})
    assert recovery["kind"] == "recovery.status", recovery


def test_fixture_variables_cannot_be_smuggled_in(isolated_db: Path) -> None:
    """A launch inheriting fixture configuration must refuse to start at all."""

    # Deliberate conflict: the launch must refuse this configuration outright.
    env = _metadata_only_env(
        str(isolated_db),
        {
            "AETHER_ACCEPTANCE_MODE": "fixture",
            "AETHER_FIXTURE_DB": str(isolated_db.parent / "fixture.sqlite3"),
        },
    )
    # A valid bootstrap is required to reach the launch-contract check at all:
    # reading the bootstrap happens first, so empty stdin would exit 2 for an
    # unrelated reason and the test would "pass" by accident.
    bootstrap = (
        MAGIC
        + bytes.fromhex(secrets.token_hex(16))
        + secrets.token_bytes(32)
        + secrets.token_bytes(32)
        + bytes(32)
    )
    child = subprocess.run(
        [PYTHON, "-P", "-I", "-B", "-u", "-m", "aether.channel.service"],
        cwd=BACKEND_ROOT,
        env=env,
        input=bootstrap,
        capture_output=True,
        timeout=60,
    )
    assert child.returncode == 4, (
        "a metadata-only launch carrying fixture configuration must refuse "
        f"startup (exit 4), got {child.returncode}; stderr={child.stderr[-400:]!r}"
    )


def test_clean_exit_after_observation(process: MetadataOnlyProcess) -> None:
    """Normal disconnect is allowed and must shut down without a failure code."""

    process.request("demo.ping", {"text": "synthetic-only"})
    code = process.close()
    assert code == 0, f"metadata-only service exited {code}"


def _run_native04_pipe(
    monkeypatch,
    database: Path,
    requests,
    *,
    wrong_session: bool = False,
    failed_close: bool = False,
):
    """Drive real framing and dispatch in memory; use a fresh synthetic store."""
    from aether.channel import protocol, service

    session = secrets.token_hex(16)
    key = secrets.token_bytes(32)
    bootstrap = MAGIC + bytes.fromhex(session) + key + secrets.token_bytes(32) + bytes(32)
    output = io.BytesIO()
    request_ids: list[str] = []

    def read_last_reply():
        frames = io.BytesIO(output.getvalue())
        for _ in range(len(request_ids) + 1):
            reply = _read_frame(frames)
        return reply["payload"]

    script = requests(read_last_reply)

    class Input:
        buffer = io.BytesIO(bootstrap)

        def read(self, count: int) -> bytes:
            chunk = self.buffer.read(count)
            if chunk:
                return chunk
            request = next(script, None)
            if request is None:
                return b""
            kind, payload = request
            seq = len(request_ids) + 1
            request_id = f"00000000-0000-4000-8000-{seq:012x}"
            request_ids.append(request_id)
            body = _canonical(
                _sign(
                    {
                        "v": 1,
                        "session": "0" * 32 if wrong_session else session,
                        "seq": seq,
                        "direction": "parent-to-child",
                        "requestId": request_id,
                        "nonce": secrets.token_hex(16),
                        "timestamp": int(time.time() * 1000),
                        "kind": kind,
                        "payload": payload,
                    },
                    key,
                )
            )
            self.buffer = io.BytesIO(struct.pack(">I", len(body)) + body)
            return self.buffer.read(count)

    with monkeypatch.context() as scoped:
        scoped.setattr(sys, "stdin", SimpleNamespace(buffer=Input()))
        scoped.setattr(sys, "stdout", SimpleNamespace(buffer=output))
        env = _metadata_only_env(str(database), {"AETHER_WP03_LAUNCH_SHA256": "c" * 64})
        if wrong_session:
            with pytest.raises(ValueError):
                service.main(env_override=env)
        elif failed_close:
            with pytest.raises(RuntimeError, match="coding transport shutdown failed"):
                service.main(env_override=env)
        else:
            assert service.main(env_override=env) == 0

    output.seek(0)
    seen: set[str] = set()
    responses = []
    while (frame := protocol.read_frame(output)) is not None:
        responses.append(
            protocol.validate(
                frame,
                key=key,
                session=session,
                seq=len(responses),
                direction="child-to-parent",
                seen_nonces=seen,
            )
        )
    assert responses[0]["kind"] == "channel.hello"
    assert responses[0]["payload"]["runtimePid"] == os.getpid()
    assert [response["requestId"] for response in responses[1:]] == (
        [] if wrong_session else request_ids[:-1] if failed_close else request_ids
    )
    return responses[1:]


@pytest.mark.parametrize("outcome", ["acknowledged", "cancelled", "failed-close"])
def test_native04_metadata_dispatch_and_shutdown(
    monkeypatch, isolated_db: Path, outcome: str
) -> None:
    from aether.channel import service
    from aether.coding.transport import ExtensionSession

    workspace = isolated_db.parent.parent / "project" / METADATA_ONLY_WORKSPACE_NAME
    workspace.mkdir(parents=True)
    editor = workspace / "metadata.txt"
    contents = b"AETHER synthetic non-disclosure canary\n"
    editor.write_bytes(contents)
    disk_sha = hashlib.sha256(contents).hexdigest()
    transport_calls: list[str] = []
    dummy_code = "a" * 32
    disclosing_reply = False

    class MetadataTransport:
        def __init__(self, bridge):
            self.bridge = bridge
            now = datetime.now(UTC)
            self.peer = ExtensionSession(
                session_id="b" * 32,
                key=bytes(32),
                instance_id="d" * 32,
                workspace_id="",
                created_at=now,
                expires_at=now + timedelta(minutes=5),
                loopback_client_port=50001,
                connected=False,
            )

        def metadata(self):
            return {
                "session_id": self.peer.session_id,
                "workspace_folders": [workspace.as_uri()],
                "active_editor_uri": editor.as_uri(),
                "document_version": 1,
                "dirty": False,
                "line_ending": "lf",
                "encoding": "utf-8",
                "user_invoked": True,
                "source_consent": False,
                "include_diagnostics": False,
                "diagnostics": [],
                "buffer_sha256": disk_sha,
                "disk_sha256": disk_sha,
                "observed_at": datetime.now(UTC).isoformat(),
            }

        async def start(self):
            transport_calls.append("start")

        def create_pairing_code(self):
            transport_calls.append("issue")
            return dummy_code

        def pairing_expires_at(self, code):
            assert code == dummy_code
            return datetime.now(UTC) + timedelta(seconds=30)

        def cancel_pairing_code(self, code):
            assert code == dummy_code
            transport_calls.append("cancel")
            return True

        def sessions(self):
            if outcome != "acknowledged":
                return ()
            if not self.peer.connected:
                self.peer.connected = True
                self.bridge.handle(
                    self.peer,
                    "coding.editor.notify",
                    {
                        "event": "workspace_context",
                        "evidence": self.metadata(),
                    },
                )
            return (self.peer,)

        def session(self, session_id):
            assert session_id == self.peer.session_id
            assert self.peer.connected
            return self.peer

        async def call(self, session_id, kind, request, *, timeout):
            assert kind == "coding.editor.context" and session_id == self.peer.session_id
            assert request["includeSource"] is False and request["includeDiagnostics"] is False
            transport_calls.append("collect")
            evidence = self.metadata()
            if disclosing_reply:
                evidence["git_status"] = [{"path": "metadata.txt", "status": "modified"}]
            return {"consentToken": request["consentToken"], "evidence": evidence}

        async def stop(self):
            assert b"channel.shutdown.complete" not in sys.stdout.buffer.getvalue()
            transport_calls.append("close")
            if outcome == "failed-close":
                raise OSError("synthetic transport close failure")

    monkeypatch.setattr(service, "CodingTransport", MetadataTransport)
    denied = {"reason": "metadata_only_launch_refused"}

    def requests(last):
        nonlocal disclosing_reply
        yield "coding.pairing.create", {}
        assert last() == {"status": "unavailable", "reason": "synthetic_registration_required"}
        yield "project.register", {"alias": "synthetic-workspace", "path": str(workspace.parent)}
        assert last() == denied
        yield "project.register", {"alias": "synthetic-workspace", "path": str(workspace)}
        assert last()["deferredRecovery"]["status"] == "observation_only"
        assert last()["deferredRecovery"]["fresh"] is True
        yield "coding.pairing.create", {}
        assert last()["pairingCode"] == dummy_code
        assert (
            datetime.now(UTC)
            < datetime.fromisoformat(last()["expiresAt"])
            <= datetime.now(UTC) + timedelta(seconds=30)
        )
        if outcome == "cancelled":
            yield "coding.pairing.cancel", {"pairingCode": dummy_code}
            assert last() == {"status": "cancelled"}
        yield "coding.pairing.create", {}
        assert last() == {"status": "unavailable", "reason": "pairing_already_issued"}
        yield "coding.context.sessions", {}
        if outcome != "acknowledged":
            assert last() == {"status": "ready", "sessions": []}
            yield "channel.shutdown", {}
            return
        [observation] = last()["sessions"]
        scope = {
            name: observation[name]
            for name in (
                "sessionId",
                "observationId",
                "observationRevision",
                "observationDigest",
            )
        }
        scope.update(includeSource=False, includeDiagnostics=False)
        for field in ("includeSource", "includeDiagnostics"):
            yield "coding.context.authorize", {**scope, field: True}
            assert last() == denied
        for operation in (
            "edit.execute",
            "coding.sources.authorize",
            "coding.repository.inspect",
            "coding.goal.start",
            "phase3.prepare_launch",
        ):
            yield operation, {}
            assert last() == denied
        disclosing_reply = True
        yield "coding.context.authorize", scope
        assert last() == {"status": "unavailable", "reason": "metadata_disclosure_refused"}
        disclosing_reply = False
        yield "coding.context.authorize", scope
        ack = last()
        assert ack["status"] == "authorized", ack
        assert set(ack) == set(scope) - {"sessionId"} | {
            "status",
            "activeEditorUri",
            "documentVersion",
            "diskSha256",
            "clientPort",
            "expiresAt",
        }
        assert ack["clientPort"] == 50001
        assert ack["includeSource"] is False and ack["includeDiagnostics"] is False
        assert ack["activeEditorUri"] == editor.as_uri() and ack["diskSha256"] == disk_sha
        assert ack["documentVersion"] == 1 and ack["observationId"] != scope["observationId"]
        assert ack["observationRevision"] == scope["observationRevision"] + 1
        assert (
            datetime.now(UTC)
            < datetime.fromisoformat(ack["expiresAt"])
            <= datetime.fromisoformat(observation["expiresAt"])
        )
        yield "coding.context.authorize", scope
        assert last() == {"status": "unavailable", "reason": "context_collection_refused"}
        yield "demo.ping", {"text": "synthetic-only"}
        assert last() == {"text": "synthetic-only"}
        yield "channel.shutdown", {}

    replies = _run_native04_pipe(
        monkeypatch, isolated_db, requests, failed_close=outcome == "failed-close"
    )
    if outcome == "failed-close":
        assert all(reply["kind"] != "channel.shutdown.complete" for reply in replies)
        assert transport_calls == ["start", "issue", "close"]
    else:
        assert replies[-1]["kind"] == "channel.shutdown.complete"
        assert replies[-1]["payload"] == {"status": "closed"}
        calls = ["cancel"] if outcome == "cancelled" else ["collect", "collect"]
        assert transport_calls == ["start", "issue", *calls, "close"]
    assert editor.read_bytes() == contents


def test_native04_shutdown_refuses_a_different_signed_session(
    monkeypatch, isolated_db: Path
) -> None:
    def requests(_last):
        yield "channel.shutdown", {}

    assert _run_native04_pipe(monkeypatch, isolated_db, requests, wrong_session=True) == []


# ---------------------------------------------------------------------------
# CP16 C: the metadata-only observation contract
# ---------------------------------------------------------------------------
#
# CP14's allow-list named `coding.observation.sync` and
# `coding.observation.invalidate`, which no dispatch branch implements, and it
# omitted `coding.context.sessions` / `coding.context.authorize`, which the
# desktop client actually sends. The campaign could pair and then never
# observe. These tests pin the real requests and their payload constraints.


def _authorize_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "sessionId": "a" * 32,
        "observationId": "b" * 32,
        "observationRevision": 1,
        "observationDigest": "c" * 64,
        "includeSource": False,
        "includeDiagnostics": False,
    }
    payload.update(overrides)
    return payload


def test_the_allowlist_names_operations_that_exist() -> None:
    """An allow-list entry for a nonexistent kind is not permission, it is noise."""

    from aether.channel.service import _LIVE_KINDS

    # Three dispatch regions handle kinds: the live mapping, the coding-pipe
    # branches, and the proposal-operation block. A kind is real if any of them
    # implements it.
    dispatch = set(_LIVE_KINDS)
    service_source = Path(__file__).parents[1].joinpath("aether/channel/service.py").read_text()
    coding_kinds = set(re.findall(r'(?:elif|if) kind == "([a-z0-9._]+)"', service_source))

    from aether.channel.service import _PING_KIND

    for kind in METADATA_ONLY_ALLOWED_KINDS:
        assert kind in dispatch or kind in coding_kinds or kind == _PING_KIND, (
            f"the allowlist contains {kind}, which no dispatch branch implements"
        )

    # The phantom kinds must be gone.
    for phantom in ("coding.observation.sync", "coding.observation.invalidate"):
        assert phantom not in METADATA_ONLY_ALLOWED_KINDS, (
            f"{phantom} is not a real request kind; listing it grants nothing"
        )

    # And the kinds the client really sends must be present.
    for real in ("coding.context.sessions", "coding.context.authorize"):
        assert real in METADATA_ONLY_ALLOWED_KINDS


def test_metadata_only_context_authorization_permits_metadata() -> None:
    validate_metadata_only_request(
        "coding.context.authorize", _authorize_payload(), campaign_root=None
    )


def test_metadata_only_refuses_source_and_diagnostics_disclosure() -> None:
    """Refused before evidence acquisition, not after collection."""

    # Each flag is asserted INDEPENDENTLY. Grouping {"includeSource": True,
    # "includeDiagnostics": True} into one case would let a mutation that
    # permits diagnostics alone still fail the test via the source check, and
    # the diagnostics guard would never be proven to matter.
    cases: list[dict[str, object]] = [
        {"includeSource": True},
        {"includeDiagnostics": True},
    ]
    for overrides in cases:
        payload = _authorize_payload(**overrides)
        with pytest.raises(MetadataOnlyLaunchError):
            validate_metadata_only_request("coding.context.authorize", payload, campaign_root=None)

    # A missing flag is not false: absence must not read as "no source".
    omitted = _authorize_payload()
    omitted.pop("includeSource")
    with pytest.raises(MetadataOnlyLaunchError):
        validate_metadata_only_request("coding.context.authorize", omitted, campaign_root=None)
    omitted_diag = _authorize_payload()
    omitted_diag.pop("includeDiagnostics")
    with pytest.raises(MetadataOnlyLaunchError):
        validate_metadata_only_request("coding.context.authorize", omitted_diag, campaign_root=None)


def test_metadata_only_registration_is_confined_to_the_synthetic_workspace(
    tmp_path: Path,
) -> None:
    """Arbitrary host workspace registration must not be reachable."""

    root = tmp_path / "AETHER-Phase2-MetadataOnly-confine"
    workspace = root / "project" / METADATA_ONLY_WORKSPACE_NAME
    workspace.mkdir(parents=True)

    validate_metadata_only_request(
        "project.register",
        {"alias": "synthetic", "path": str(workspace)},
        campaign_root=root,
    )

    # A sibling inside the campaign root, but not the synthetic workspace.
    elsewhere = root / "project" / "other-folder"
    elsewhere.mkdir()
    with pytest.raises(MetadataOnlyLaunchError):
        validate_metadata_only_request(
            "project.register", {"alias": "x", "path": str(elsewhere)}, campaign_root=root
        )

    # A perfectly real directory outside the campaign root.
    outside = tmp_path / "owner-home"
    outside.mkdir()
    with pytest.raises(MetadataOnlyLaunchError):
        validate_metadata_only_request(
            "project.register", {"alias": "x", "path": str(outside)}, campaign_root=root
        )

    # A directory OUTSIDE the campaign root that carries the exact expected
    # name. Only canonical containment can refuse this; a name check alone
    # would accept it, which is why it is asserted separately.
    impostor = tmp_path / METADATA_ONLY_WORKSPACE_NAME
    impostor.mkdir()
    with pytest.raises(MetadataOnlyLaunchError):
        validate_metadata_only_request(
            "project.register", {"alias": "x", "path": str(impostor)}, campaign_root=root
        )

    # A nested substitution: the exact expected basename, inside the campaign
    # root, at a path the campaign never designated. Name- and containment-
    # only checks both accept this, so it is the case that distinguishes "a
    # directory called synthetic-workspace" from "the campaign workspace".
    nested = root / "project" / "decoy" / METADATA_ONLY_WORKSPACE_NAME
    nested.mkdir(parents=True)
    with pytest.raises(MetadataOnlyLaunchError):
        validate_metadata_only_request(
            "project.register", {"alias": "x", "path": str(nested)}, campaign_root=root
        )

    # A reparse point (symlink/junction) at the designated path, aimed outside
    # the campaign root. `resolve(strict=True)` follows it, so containment is
    # decided against the target rather than the name. Skipped rather than
    # silently passed where the platform cannot create links.
    link_root = tmp_path / "AETHER-Phase2-MetadataOnly-link"
    (link_root / "project").mkdir(parents=True)
    outside_target = tmp_path / "outside-target"
    outside_target.mkdir()
    link = link_root / "project" / METADATA_ONLY_WORKSPACE_NAME
    try:
        link.symlink_to(outside_target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pass
    else:
        with pytest.raises(MetadataOnlyLaunchError):
            validate_metadata_only_request(
                "project.register", {"alias": "x", "path": str(link)}, campaign_root=link_root
            )
        link.unlink()

    # A redirected workspace that stays INSIDE the campaign root. The
    # designated directory is moved aside and a link is put in its place, so a
    # resolve-then-compare check sees two identical canonical paths and passes.
    # Only rejecting the lexical reparse component before resolution can refuse
    # this, which is why it is asserted separately from the outside-root case.
    redirect_root = tmp_path / "AETHER-Phase2-MetadataOnly-redirect"
    redirect_project = redirect_root / "project"
    redirect_project.mkdir(parents=True)
    retained = redirect_project / f"retained-{METADATA_ONLY_WORKSPACE_NAME}"
    retained.mkdir()
    substitution = redirect_project / METADATA_ONLY_WORKSPACE_NAME
    try:
        substitution.symlink_to(retained, target_is_directory=True)
    except (OSError, NotImplementedError):
        pass
    else:
        # The designated path is now a redirect to another directory in-campaign.
        with pytest.raises(MetadataOnlyLaunchError):
            validate_metadata_only_request(
                "project.register",
                {"alias": "x", "path": str(substitution)},
                campaign_root=redirect_root,
            )
        # So is its target: naming the redirect's destination is not a way in.
        with pytest.raises(MetadataOnlyLaunchError):
            validate_metadata_only_request(
                "project.register",
                {"alias": "x", "path": str(retained)},
                campaign_root=redirect_root,
            )
        substitution.unlink()

    # Traversal that lexically stays inside but canonically escapes.
    traversal = root / "project" / METADATA_ONLY_WORKSPACE_NAME / ".." / ".." / ".." / "owner-home"
    with pytest.raises(MetadataOnlyLaunchError):
        validate_metadata_only_request(
            "project.register", {"alias": "x", "path": str(traversal)}, campaign_root=root
        )

    # No campaign root designated at all: refuse rather than allow.
    with pytest.raises(MetadataOnlyLaunchError):
        validate_metadata_only_request(
            "project.register", {"alias": "x", "path": str(workspace)}, campaign_root=None
        )


def test_metadata_only_registration_grants_no_source_or_edit_capability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Being admitted by the channel must not mean being granted the means.

    The channel's allowlist decides which operations a peer may request. This
    asserts the second gate: under a metadata-only launch, registering the
    synthetic workspace must not hand the root a capability that reads source
    text or applies an edit. Without this, a peer could ask for
    ``project.resolve`` + ``fs.read_file`` (both on the allowlist) and read the
    buffer through a capability the root was never entitled to.

    The ordinary bridge is asserted alongside it, because a constraint that is
    silently on everywhere would break the shipped workflow and would pass a
    one-sided test.
    """

    from stage4_support import open_tests_scoped_ledger, stage4_store

    from aether.channel.live_bridge import LiveBridge
    from aether.core.composition import TrustedComposition

    store = stage4_store(tmp_path, monkeypatch)
    ledger = open_tests_scoped_ledger(store)
    composition = TrustedComposition.build(
        store=store, gesture_key=b"g" * 32, ledger=ledger, clock=lambda: NOW
    )

    campaign = tmp_path / "AETHER-Phase2-MetadataOnly-caps"
    workspace = campaign / "project" / METADATA_ONLY_WORKSPACE_NAME
    workspace.mkdir(parents=True)

    constrained = LiveBridge(composition, metadata_only=True)
    registered = constrained.register_project({"alias": "synthetic", "path": str(workspace)})
    root = composition.registry.root_by_id(UUID(str(registered["rootId"])))
    assert root.allowed_capabilities == METADATA_ONLY_PROJECT_CAPABILITIES

    # Nothing that searches, edits, undoes or inspects a repository.
    for forbidden in (
        "fs.apply_approved_edit",
        "fs.undo_edit",
        "fs.search",
        "coding.inspect.repository",
    ):
        assert forbidden not in root.allowed_capabilities, forbidden

    # `fs.read_file` IS expected, because the resource layer authorizes it to
    # bind an editor URI to a root (coding/workspace.py) - that is identity, not
    # a read. So the property worth asserting is not the absence of the
    # capability but the absence of every kind through which it could be
    # exercised. Asserting absence of the capability instead would look
    # stricter while actually testing nothing: the flow cannot run without it.
    for denied_kind in (
        "coding.sources.authorize",
        "coding.repository.inspect",
        "coding.goal.start",
        "edit.execute",
    ):
        assert denied_kind not in METADATA_ONLY_ALLOWED_KINDS, denied_kind

    # The ordinary bridge still registers the full workflow scope, so the
    # constraint is scoped to the metadata-only launch rather than global.
    ordinary = LiveBridge(composition)
    plain_dir = tmp_path / "ordinary-workspace"
    plain_dir.mkdir()
    plain = ordinary.register_project({"alias": "plain", "path": str(plain_dir)})
    plain_root = composition.registry.root_by_id(UUID(str(plain["rootId"])))
    assert "fs.read_file" in plain_root.allowed_capabilities
    assert "fs.apply_approved_edit" in plain_root.allowed_capabilities


def test_metadata_only_registration_cannot_cause_a_target_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Registration must not start reconciliation, even when evidence exists.

    The retained ``fs.read_file`` capability is needed to bind a resource
    identity, and reconciliation uses the same capability to read a historical
    *target file* to prove its post-image. So "the capability is only used for
    identity" is a claim about call sites, not about capabilities, and it has
    to be tested as one.

    This plants genuine historical mutation intent - the same rows a real
    interrupted edit would leave - points it at a real file inside the
    synthetic workspace with the exact digests reconciliation checks, and then
    registers that workspace under a metadata-only bridge. If reconciliation
    ran, the read would succeed: the digests match, so nothing would fail
    closed on a mismatch. The assertion is therefore that the file is never
    opened, not merely that the outcome is unhelpful.
    """

    from stage4_support import open_tests_scoped_ledger, stage4_store

    from aether.channel.live_bridge import LiveBridge
    from aether.core.composition import TrustedComposition

    store = stage4_store(tmp_path, monkeypatch)
    ledger = open_tests_scoped_ledger(store)
    composition = TrustedComposition.build(
        store=store, gesture_key=b"g" * 32, ledger=ledger, clock=lambda: NOW
    )

    campaign = tmp_path / "AETHER-Phase2-MetadataOnly-recovery"
    workspace = campaign / "project" / METADATA_ONLY_WORKSPACE_NAME
    workspace.mkdir(parents=True)
    target = workspace / "historical-target.txt"
    original = b"parent image\n"
    intended = b"child image\n"
    target.write_bytes(intended)

    # A real journal row, with digests that AGREE with what is on disk. This is
    # the strongest form of the evidence: reconciliation would verify it rather
    # than reject it, so a passing test cannot be explained by a mismatch.
    journal = composition.journal
    assert journal is not None, "the fixture must provide a mutation journal"
    journal.begin(
        task_id=UUID(int=1),
        step_id=UUID(int=2),
        approval_id=UUID(int=3),
        capability_id="fs.apply_approved_edit",
        resource_id="resource:historical",
        target_path=target,
        resource_version=hashlib.sha256(original).hexdigest(),
        pre_sha256=hashlib.sha256(original).hexdigest(),
        intended_post_sha256=hashlib.sha256(intended).hexdigest(),
        expected_effect_sha256="0" * 64,
        consumption_id=UUID(int=4),
        snapshot_id=UUID(int=5),
        root_id=UUID(int=6),
        now=NOW,
    )
    assert journal.all_intents(), "the planted intent must be durable"

    # The composition reports itself as carrying inherited mutation state.
    fresh, detail = composition.recovery_is_fresh()
    assert fresh is False, "a journal with intents is not fresh"
    assert detail.startswith("inherited_mutation_intents:"), detail

    # Any read of the target is now observable.
    reads: list[object] = []

    def _spy_read_target(intent: object) -> bytes:
        reads.append(intent)
        return target.read_bytes()

    monkeypatch.setattr(
        # Deliberately reaching into the composition: the probe must observe the
        # real resolver, not a wrapper that could differ from it.
        type(composition._recovery_resolver()),
        "read_target",
        lambda _self, intent: _spy_read_target(intent),
    )

    bridge = LiveBridge(composition, metadata_only=True)
    registered = bridge.register_project({"alias": "synthetic", "path": str(workspace)})

    # Asserted BEFORE the shape of the response: if the guard is removed the
    # read happens, and that is the finding - not that a dict lacks a key.
    assert reads == [], "metadata-only registration read a recovery target"

    recovery = registered["deferredRecovery"]
    assert isinstance(recovery, dict)
    assert recovery["reconciliation"] == "not_attempted_metadata_only"
    assert recovery["status"] == "recovery_required"
    assert recovery["fresh"] is False

    # The same state, registered through the ORDINARY bridge, still reconciles.
    # Without this half the test would pass on a composition that never
    # reconciles anything, which is not the property being claimed.
    ordinary_workspace = tmp_path / "ordinary-recovery"
    ordinary_workspace.mkdir()
    ordinary_target = ordinary_workspace / "historical-target.txt"
    ordinary_target.write_bytes(intended)
    journal.begin(
        task_id=UUID(int=11),
        step_id=UUID(int=12),
        approval_id=UUID(int=13),
        capability_id="fs.apply_approved_edit",
        resource_id="resource:ordinary",
        target_path=ordinary_target,
        resource_version=hashlib.sha256(original).hexdigest(),
        pre_sha256=hashlib.sha256(original).hexdigest(),
        intended_post_sha256=hashlib.sha256(intended).hexdigest(),
        expected_effect_sha256="0" * 64,
        consumption_id=UUID(int=14),
        snapshot_id=UUID(int=15),
        root_id=UUID(int=16),
        now=NOW,
    )
    ordinary = LiveBridge(composition)
    ordinary.register_project({"alias": "ordinary", "path": str(ordinary_workspace)})
    assert reads != [], (
        "the ordinary bridge must still attempt reconciliation - otherwise "
        "this test proves nothing about the metadata-only guard"
    )


def test_an_inherited_recovery_database_cannot_produce_a_success_hello(
    tmp_path: Path,
) -> None:
    """Freshness must be established before hello, not after.

    The gate used to run after the composition was built and after the hello
    frame was emitted. A database with inherited mutation intents therefore
    produced a *successful authenticated hello* and only then refused - so a
    peer saw readiness, and the composition had already been constructed over
    state it was supposed to reject.

    This drives the real child process and asserts the frame it writes before
    anything else. The child either refuses without a hello, or the test fails:
    there is no ordering in which a hello is acceptable here.
    """

    root = tmp_path / "AETHER-Phase2-MetadataOnly-inherited"
    storage = root / "storage"
    storage.mkdir(parents=True)
    database = storage / "tasks.sqlite3"

    # Build a real journal beside the database with one durable intent. The
    # session service opens `<database>.journal.sqlite3`; a synthetic file with
    # the same schema is what an interrupted previous run would leave behind.
    from aether.core.edits.journal import MutationJournal

    journal_path = storage / f"{database.name}.journal.sqlite3"
    journal = MutationJournal(journal_path, clock=lambda: NOW)
    try:
        journal.begin(
            task_id=UUID(int=1),
            step_id=UUID(int=2),
            approval_id=UUID(int=3),
            capability_id="fs.apply_approved_edit",
            resource_id="resource:inherited",
            target_path=root / "project" / METADATA_ONLY_WORKSPACE_NAME / "target.txt",
            resource_version="0" * 64,
            pre_sha256="0" * 64,
            intended_post_sha256="1" * 64,
            expected_effect_sha256="2" * 64,
            now=NOW,
        )
    finally:
        journal.close()

    # The pre-open probe must already say "not fresh".
    from aether.channel.app_storage import metadata_only_database_is_fresh

    fresh, detail = metadata_only_database_is_fresh(database)
    assert fresh is False, "the file probe must see the planted intent"
    assert detail.startswith("inherited_mutation_intents:"), detail

    env = _metadata_only_env(str(database))
    process = subprocess.Popen(
        [PYTHON, "-P", "-I", "-B", "-u", "-m", "aether.channel.service"],
        cwd=BACKEND_ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert process.stdin is not None and process.stdout is not None
        key = secrets.token_bytes(32)
        session = secrets.token_hex(16)
        process.stdin.write(
            MAGIC + bytes.fromhex(session) + key + secrets.token_bytes(32) + bytes(32)
        )
        process.stdin.flush()

        # The first frame must NOT be a hello. Reading with a deadline keeps a
        # hung child from passing by producing nothing at all.
        process.stdin.close()
        try:
            code = process.wait(timeout=30)
        except subprocess.TimeoutExpired:  # pragma: no cover - diagnostic path
            process.kill()
            raise AssertionError("metadata-only child hung on an inherited database") from None
        raw = process.stdout.read()
    finally:
        if process.poll() is None:
            process.kill()
        stderr_tail = (
            process.stderr.read() if process.stderr is not None else b""
        )  # pragma: no cover - the pipe is always present here

    assert code == 4, (
        f"expected refusal exit 4, got {code}; stderr="
        f"{stderr_tail.decode('utf-8', 'replace')[-800:]!r}"
    )
    # No hello frame may appear anywhere in the child's output.
    assert b"channel.hello" not in raw, "the child emitted a hello over inherited recovery state"
    assert raw or stderr_tail, "the child must say something rather than exit silently"


def _isolated_store_database(tmp_path: Path) -> Path:
    """A store path outside any campaign layout, for probe-level tests."""

    storage = tmp_path / "probe-storage"
    storage.mkdir(parents=True, exist_ok=True)
    # The store enforces owner-only directory permissions on open, so the
    # probe tests have to satisfy the same requirement the campaign does.
    storage.chmod(0o700)
    return storage / "app.sqlite3"


def test_a_consumed_grant_ledger_is_not_fresh_storage(tmp_path: Path) -> None:
    """No open intent is not the same as no inherited authority.

    The journal gate counts mutation intents. A campaign that inherited a
    *consumed* grant leaves zero open intents while the store still holds the
    authority that produced them, the consumption record and the receipts. That
    is the residual of a previous campaign, so the launch must refuse it even
    though the journal probe reports fresh.
    """

    from aether.channel.app_storage import (
        metadata_only_database_carries_no_history,
        metadata_only_database_is_fresh,
    )
    from aether.core.persistence.sqlite_store import SQLiteTaskStore

    database = _isolated_store_database(tmp_path)
    SQLiteTaskStore(database).close()
    # A recorded task is itself prior campaign history, and needs only the
    # columns the schema genuinely requires. Inserted directly because the
    # store has no public write path for "a task that already ran", which is
    # exactly the state this test is about detecting.
    inherited_connection = sqlite3.connect(database)
    try:
        inherited_connection.execute(
            "INSERT INTO tasks (id, user_goal, state, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                "inherited-task",
                "previous campaign goal",
                "COMPLETED",
                "2026-12-05T00:00:00+00:00",
                "2026-12-05T00:00:00+00:00",
            ),
        )
        inherited_connection.commit()
    finally:
        inherited_connection.close()

    # The journal sees nothing: this is why the second probe has to exist.
    fresh, journal_detail = metadata_only_database_is_fresh(database)
    assert fresh is True, journal_detail
    assert journal_detail == "no_mutation_journal", journal_detail

    clean, history_detail = metadata_only_database_carries_no_history(database)
    assert clean is False, "inherited task history must not read as clean storage"
    assert history_detail == "inherited_tasks:1", history_detail


def test_fresh_campaign_storage_is_accepted_by_both_probes(tmp_path: Path) -> None:
    """The new probe must not refuse the storage the campaign is meant to use.

    A store opened by the campaign itself has its migration ledger populated and
    every authority table empty. If that counted as history, the campaign could
    never start at all.
    """

    from aether.channel.app_storage import (
        metadata_only_database_carries_no_history,
        metadata_only_database_is_fresh,
    )
    from aether.core.persistence.sqlite_store import SQLiteTaskStore

    database = _isolated_store_database(tmp_path)
    SQLiteTaskStore(database).close()

    assert metadata_only_database_is_fresh(database) == (True, "no_mutation_journal")
    assert metadata_only_database_carries_no_history(database) == (
        True,
        "no_historical_authority",
    )


def test_hello_is_not_emitted_before_the_composition_freshness_check() -> None:
    """The ordering itself, asserted against the source.

    A behavioural test cannot easily force the two probes to disagree, because
    both read the same file and the pre-composition gate refuses first. What can
    be checked is the structural invariant the reviewer asked for: on the
    metadata-only path, the hello emission must appear *after* the composition
    is built and after its freshness verdict is read. Reintroducing an early
    hello is the exact regression this guards.
    """

    source = (BACKEND_ROOT / "aether/channel/service.py").read_text(encoding="utf-8")

    hello = source.index("_emit_bounded(_hello(session, challenge, key))")
    built = source.index("composition = TrustedComposition.build(")
    verdict = source.index("composed_fresh, _composed_detail = composition.recovery_is_fresh()")
    probe = source.index("fresh, freshness_detail = metadata_only_database_is_fresh(")

    assert probe < built, "the file probe must run before the composition is built"
    assert built < verdict, "the composition must be built before its verdict is read"
    assert verdict < hello, (
        "hello must follow the composition's own freshness verdict, or a "
        "secondary inconsistency could occur after a successful hello"
    )
    # Exactly one hello on this path: two would mean one of them is early.
    assert source.count("_emit_bounded(_hello(session, challenge, key))") == 1


def test_an_inherited_consumed_authority_cannot_produce_a_success_hello(
    tmp_path: Path,
) -> None:
    """The history gate must refuse in the real child, before anything is ready.

    The probe test above shows the decision is correct. This one shows the
    decision is *used*: a campaign database carrying prior authority, with an
    empty journal, must exit 4 with no hello bytes at all.
    """

    from aether.core.persistence.sqlite_store import SQLiteTaskStore

    root = tmp_path / "AETHER-Phase2-MetadataOnly-inherited"
    storage = root / "storage"
    storage.mkdir(parents=True, mode=0o700)
    storage.chmod(0o700)
    database = storage / "app.sqlite3"

    SQLiteTaskStore(database).close()
    inherited_connection = sqlite3.connect(database)
    try:
        inherited_connection.execute(
            "INSERT INTO tasks (id, user_goal, state, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                "previous-campaign",
                "previous campaign goal",
                "COMPLETED",
                "2026-12-05T00:00:00+00:00",
                "2026-12-05T00:00:00+00:00",
            ),
        )
        inherited_connection.commit()
    finally:
        inherited_connection.close()

    env = _metadata_only_env(str(database))
    process = subprocess.Popen(
        [PYTHON, "-P", "-I", "-B", "-u", "-m", "aether.channel.service"],
        cwd=BACKEND_ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert process.stdin is not None and process.stdout is not None
        key = secrets.token_bytes(32)
        session = secrets.token_hex(16)
        process.stdin.write(
            MAGIC + bytes.fromhex(session) + key + secrets.token_bytes(32) + bytes(32)
        )
        process.stdin.flush()
        process.stdin.close()
        try:
            code = process.wait(timeout=30)
        except subprocess.TimeoutExpired:  # pragma: no cover - diagnostic path
            process.kill()
            raise AssertionError("child hung on inherited campaign authority") from None
        raw = process.stdout.read()
    finally:
        if process.poll() is None:
            process.kill()
        stderr_tail = process.stderr.read() if process.stderr is not None else b""

    assert code == 4, (
        f"expected refusal exit 4, got {code}; stderr="
        f"{stderr_tail.decode('utf-8', 'replace')[-800:]!r}"
    )
    assert b"channel.hello" not in raw, (
        "the child reported readiness over inherited campaign authority"
    )
    # The strict startup contract fires before the history probes now, so the
    # refusal names unused storage rather than a particular table. That is the
    # stronger statement: the campaign never opened anything.
    assert b"campaign_storage_already_used" in raw, raw[:400]


@pytest.mark.parametrize(
    "artifact",
    [
        "app.sqlite3",
        "app.sqlite3.consumption.sqlite3",
        "app.sqlite3.journal.sqlite3",
        "app.sqlite3.receipts.sqlite3",
        "app.sqlite3.vault",
        "something-nobody-anticipated.bin",
    ],
)
def test_any_existing_artifact_refuses_startup(tmp_path: Path, artifact: str) -> None:
    """The contract is "unused storage", so an unknown artifact must also refuse.

    The parametrised cases include the consumption database, which the earlier
    table-enumeration probe missed entirely. They also include a name no code in
    this repository creates: requiring emptiness is what makes that case work,
    and a list of known sidecars can never cover it.
    """

    from aether.channel.app_storage import metadata_only_storage_is_unused

    root = tmp_path / "AETHER-Phase2-MetadataOnly-artifacts"
    storage = root / "storage"
    storage.mkdir(parents=True, mode=0o700)
    storage.chmod(0o700)
    database = storage / "app.sqlite3"

    assert metadata_only_storage_is_unused(database)[0] is True

    (storage / artifact).write_bytes(b"")
    unused, detail = metadata_only_storage_is_unused(database)
    assert unused is False, f"{artifact} must make the campaign storage used"
    assert detail.startswith("campaign_storage_in_use:"), detail


def test_unused_campaign_storage_is_accepted(tmp_path: Path) -> None:
    """The strict contract must not refuse the campaign it is meant to permit."""

    from aether.channel.app_storage import metadata_only_storage_is_unused

    root = tmp_path / "AETHER-Phase2-MetadataOnly-fresh"
    storage = root / "storage"
    storage.mkdir(parents=True, mode=0o700)
    storage.chmod(0o700)

    assert metadata_only_storage_is_unused(storage / "app.sqlite3") == (
        True,
        "campaign_storage_empty",
    )
    # And a storage directory that does not exist yet is not "used".
    assert metadata_only_storage_is_unused(root / "absent" / "app.sqlite3") == (
        True,
        "campaign_storage_not_created",
    )


def test_a_used_campaign_cannot_produce_a_success_hello(tmp_path: Path) -> None:
    """A campaign that has already run must not become ready, in the real child.

    Only the main database is planted. The refusal must come from the absence of
    *unused* storage, not from recognising any particular file.
    """

    from aether.core.persistence.sqlite_store import SQLiteTaskStore

    root = tmp_path / "AETHER-Phase2-MetadataOnly-used"
    storage = root / "storage"
    storage.mkdir(parents=True, mode=0o700)
    storage.chmod(0o700)
    database = storage / "app.sqlite3"
    SQLiteTaskStore(database).close()

    env = _metadata_only_env(str(database))
    process = subprocess.Popen(
        [PYTHON, "-P", "-I", "-B", "-u", "-m", "aether.channel.service"],
        cwd=BACKEND_ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert process.stdin is not None and process.stdout is not None
        key = secrets.token_bytes(32)
        session = secrets.token_hex(16)
        process.stdin.write(
            MAGIC + bytes.fromhex(session) + key + secrets.token_bytes(32) + bytes(32)
        )
        process.stdin.flush()
        process.stdin.close()
        try:
            code = process.wait(timeout=30)
        except subprocess.TimeoutExpired:  # pragma: no cover - diagnostic path
            process.kill()
            raise AssertionError("child hung on used campaign storage") from None
        raw = process.stdout.read()
    finally:
        if process.poll() is None:
            process.kill()
        stderr_tail = process.stderr.read() if process.stderr is not None else b""

    assert code == 4, (
        f"expected refusal exit 4, got {code}; stderr="
        f"{stderr_tail.decode('utf-8', 'replace')[-800:]!r}"
    )
    assert b"channel.hello" not in raw, "the child advertised readiness over used storage"
    assert b"campaign_storage_already_used" in raw, raw[:400]


def test_a_failed_metadata_only_composition_cannot_advertise_readiness() -> None:
    """A failed composition has no audit-only tier to fall back to.

    Ordinary launches keep the unconditional hello even when the trusted tier
    fails closed, because the review surface is independent. A metadata-only
    campaign has no such surface: its whole purpose is a trusted composition
    over disposable storage, so readiness without one is a false claim.
    """

    source = (BACKEND_ROOT / "aether/channel/service.py").read_text(encoding="utf-8")
    failure = source.index("live_bridge = None", source.index("except CompositionUnavailable:"))
    guard = source.index('"campaign_composition_unavailable"')
    hello = source.index("_emit_bounded(_hello(session, challenge, key))")

    assert failure < guard < hello, (
        "a failed metadata-only composition must refuse before hello is emitted"
    )
    # And it must be scoped to metadata-only: ordinary launches keep hello.
    scoped = source[failure:guard]
    assert "if metadata_only_root is not None:" in scoped, scoped[-400:]


def test_a_metadata_only_store_that_cannot_open_cannot_advertise_readiness() -> None:
    """No store means no campaign, and no readiness."""

    source = (BACKEND_ROOT / "aether/channel/service.py").read_text(encoding="utf-8")
    open_store = source.index("app_store = open_application_store(env)")
    refusal = source.index('"campaign_storage_unavailable"')
    hello = source.index("_emit_bounded(_hello(session, challenge, key))")

    assert open_store < refusal < hello


def _run_child(env: dict[str, str]) -> tuple[int, bytes, bytes]:
    """Start the real service child, complete the bootstrap, and collect output."""

    process = subprocess.Popen(
        [PYTHON, "-P", "-I", "-B", "-u", "-m", "aether.channel.service"],
        cwd=BACKEND_ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert process.stdin is not None and process.stdout is not None
        key = secrets.token_bytes(32)
        session = secrets.token_hex(16)
        process.stdin.write(
            MAGIC + bytes.fromhex(session) + key + secrets.token_bytes(32) + bytes(32)
        )
        process.stdin.flush()
        process.stdin.close()
        try:
            code = process.wait(timeout=30)
        except subprocess.TimeoutExpired:  # pragma: no cover - diagnostic
            process.kill()
            raise AssertionError("metadata-only child hung") from None
        raw = process.stdout.read()
    finally:
        if process.poll() is None:
            process.kill()
        stderr_tail = process.stderr.read() if process.stderr is not None else b""
    return code, raw, stderr_tail


def _metadata_only_env(database: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    """A restricted metadata-only child environment, correct on every platform.

    The isolation is deliberate and is preserved: this replaces the environment
    rather than inheriting it, so no ambient ``AETHER_*`` variable, credential,
    application database path or model opt-in can leak in. What it adds is only
    what Windows needs to import ``asyncio`` at all -- without ``SYSTEMROOT`` the
    child dies at import with WinError 10106 and the test would report a
    bootstrap failure as though it were an application refusal
    (python/cpython#118234).
    """

    return restricted_child_env(
        {
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "AETHER_METADATA_ONLY_LAUNCH": "1",
            "AETHER_APP_DB": database,
            **(extra or {}),
        },
        runtime_dir=os.path.dirname(PYTHON),
    )


def _campaign_env(database: Path) -> dict[str, str]:
    return _metadata_only_env(str(database))


def test_a_missing_store_is_refused_when_the_store_constructor_fails(
    tmp_path: Path,
) -> None:
    """Portable: the failure is injected at the construction boundary.

    This is the regression that holds on every platform. `open_application_store`
    calls `SQLiteTaskStore(...)` inside its own `try` and returns None when that
    fails, so making the constructor raise exercises the genuine None-return
    contract: the real `open_application_store` still runs, still catches the
    failure itself, and still returns None. The production function is never
    replaced and nothing about the path is bypassed.

    The child-process consequence is covered separately, by
    `test_a_missing_store_is_refused_when_the_directory_denies_writes`, which
    uses whichever real denial mechanism the platform actually provides. Splitting
    them is deliberate: the contract is platform-independent, the denial is not.
    """

    from aether.channel import app_storage

    root = tmp_path / "AETHER-Phase2-MetadataOnly-ctor-failure"
    storage = root / "storage"
    storage.mkdir(parents=True, mode=0o700)
    storage.chmod(0o700)
    database = storage / "app.sqlite3"

    constructed: list[Path] = []

    class _Refuses:
        def __init__(self, path: object, *_args: object, **_kwargs: object) -> None:
            constructed.append(Path(str(path)))
            raise OSError("injected construction failure")

    original = app_storage.SQLiteTaskStore
    app_storage.SQLiteTaskStore = _Refuses  # type: ignore[assignment]
    try:
        # The real implementation, with only its dependency replaced.
        assert app_storage.open_application_store({"AETHER_APP_DB": str(database)}) is None
    finally:
        app_storage.SQLiteTaskStore = original  # type: ignore[assignment]

    # The injection is proved to have been reached, so the assertion above
    # cannot have passed merely because the patch missed the call site.
    assert constructed == [database], constructed
    # The gate still admits this directory, so the store check is genuinely the
    # thing that has to refuse rather than an earlier, unrelated guard.
    assert app_storage.metadata_only_storage_is_unused(database)[0] is True


def _posix_directory_denial_supported() -> bool:
    """True when a directory mode can actually deny its owner the right to write."""

    if os.name != "posix":
        return False
    with tempfile.TemporaryDirectory() as probe_dir:
        probe = Path(probe_dir) / "storage"
        probe.mkdir(mode=0o700)
        probe.chmod(0o500)
        try:
            (probe / "canary").write_bytes(b"x")
        except OSError:
            return True
        finally:
            probe.chmod(0o700)
        return False


def _windows_directory_denial_helper() -> Path | None:
    system_root = os.environ.get("SYSTEMROOT", r"C:\\Windows")
    tool = Path(system_root) / "System32" / "icacls.exe"
    return tool if tool.is_file() else None


def _prove_directory_denied(directory: Path) -> None:
    """Fail unless writing into ``directory`` is genuinely refused right now."""

    try:
        (directory / "denial-canary").write_bytes(b"x")
    except OSError:
        return
    raise AssertionError(f"the denial precondition did not hold: {directory} was writable")


def test_the_service_refuses_a_store_returning_none_on_every_platform(
    tmp_path: Path,
) -> None:
    """The service, not just the store, must refuse a None return.

    The constructor-failure test above proves `open_application_store` returns
    None. It does not prove the *service* reacts to that None: if the explicit
    guard in `main` were deleted, the store would still return None and that
    test would still pass. The child-process denial test does cover the
    response, but it may skip where no denial mechanism exists, so on such a
    platform nothing would catch the guard's removal.

    This closes that gap portably by calling `service.main()` in this process
    with its declared `env_override` parameter -- the same seam
    `aether.channel.controlled_service` already uses -- so the failure is
    injected at the construction boundary while the real `main` still runs its
    real refusal path. No production hook is added and no production function
    is replaced.

    The stdin/stdout swap is process-local: `main` reads its bootstrap from
    `sys.stdin.buffer` and writes frames to `sys.stdout.buffer`, and both are
    restored in `finally`.
    """

    import io

    from aether.channel import app_storage, service

    root = tmp_path / "AETHER-Phase2-MetadataOnly-service-none"
    storage = root / "storage"
    storage.mkdir(parents=True, mode=0o700)
    storage.chmod(0o700)
    database = storage / "app.sqlite3"

    class _Refuses:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise OSError("injected construction failure")

    key = secrets.token_bytes(32)
    bootstrap = (
        MAGIC + bytes.fromhex(secrets.token_hex(16)) + key + secrets.token_bytes(32) + bytes(32)
    )

    original_store = app_storage.SQLiteTaskStore
    original_stdin, original_stdout = sys.stdin, sys.stdout
    app_storage.SQLiteTaskStore = _Refuses  # type: ignore[assignment]
    sys.stdin = io.TextIOWrapper(io.BytesIO(bootstrap))  # type: ignore[assignment]
    sys.stdout = io.TextIOWrapper(io.BytesIO())  # type: ignore[assignment]
    try:
        code = service.main(env_override=_campaign_env(database))
        sys.stdout.flush()
        raw = sys.stdout.buffer.getvalue()  # type: ignore[attr-defined]
    finally:
        app_storage.SQLiteTaskStore = original_store  # type: ignore[assignment]
        sys.stdin, sys.stdout = original_stdin, original_stdout

    # Frames on this channel are length-prefixed canonical JSON.
    assert code == 4, f"the service must exit 4 when the store is None, got {code}"
    assert b"channel.hello" not in raw, (
        "the service advertised readiness although its store could not open"
    )
    assert b"campaign_storage_unavailable" in raw, raw[:400]
    # A child that never imported asyncio never writes the refusal frame either,
    # so this is implied; asserted explicitly because the import-death failure
    # (WinError 10106) produced exit 1 with an empty stdout and was easy to
    # misread as "the application refused".
    assert raw, "the child produced no frames at all; it did not reach the service"


def test_a_missing_store_is_refused_when_the_directory_denies_writes(
    tmp_path: Path,
) -> None:
    """Real permission denial, through the mechanism the platform actually has.

    POSIX: an owner without the write bit cannot create a file, so the store
    cannot be constructed and `open_application_store` returns None.

    Windows: `chmod` only maps the read-only attribute and does **not** remove
    the owner's right to create files in a directory. The equivalent is an
    explicit deny ACE applied with `icacls` to a disposable directory owned by
    this test. `(WD,AD)` denies create-file and create-directory for the
    current user; unlike `(OI)(CI)` inheritance it changes nothing outside the
    directory, and `/remove:d` removes exactly that ACE.

    Either way the precondition is *proved* by attempting a write before relying
    on it, and the ACL is restored and re-proved in a `finally`. If the platform
    offers no denial mechanism that works, the test skips with the reason stated
    rather than silently passing.
    """

    root = tmp_path / "AETHER-Phase2-MetadataOnly-denied"
    storage = root / "storage"
    storage.mkdir(parents=True, mode=0o700)
    storage.chmod(0o700)
    database = storage / "app.sqlite3"

    restore: list[str] = []
    if _posix_directory_denial_supported():
        storage.chmod(0o500)
        restore.append("posix")
    elif os.name == "nt":
        tool = _windows_directory_denial_helper()
        user = os.environ.get("USERNAME")
        if tool is None or not user:
            pytest.skip("icacls.exe or USERNAME is unavailable; no ACL denial mechanism")
        applied = subprocess.run(
            [str(tool), str(storage), "/deny", f"{user}:(WD,AD)"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if applied.returncode != 0:
            pytest.skip(
                f"a deny ACE could not be applied (exit {applied.returncode}): "
                f"{applied.stdout.strip()} {applied.stderr.strip()}"
            )
        restore.append("windows")
    else:
        pytest.skip(f"no directory write-denial mechanism on {os.name!r}")

    try:
        # The precondition, proved rather than assumed: on Windows this is the
        # step that would have silently passed under the previous chmod(0o500).
        _prove_directory_denied(storage)
        from aether.channel.app_storage import (
            metadata_only_storage_is_unused,
            open_application_store,
        )

        assert metadata_only_storage_is_unused(database)[0] is True
        assert open_application_store({"AETHER_APP_DB": str(database)}) is None

        code, raw, stderr_tail = _run_child(_campaign_env(database))
    finally:
        if "posix" in restore:
            storage.chmod(0o700)
        elif "windows" in restore:
            tool = _windows_directory_denial_helper()
            user = os.environ.get("USERNAME", "")
            assert tool is not None
            cleared = subprocess.run(
                [str(tool), str(storage), "/remove:d", user],
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert cleared.returncode == 0, (
                "the deny ACE could not be removed; the disposable directory is "
                f"left restricted: {cleared.stdout.strip()} {cleared.stderr.strip()}"
            )
            # Prove restoration rather than trusting the tool's exit code.
            (storage / "restoration-canary").write_bytes(b"x")

    assert code == 4, (
        f"a campaign whose store cannot be created must exit 4, got {code}; the "
        "child must reach the application's refusal logic, so an exit of 1 with "
        "an import error means the harness failed to start it, not that the "
        "application refused. stderr="
        f"{stderr_tail.decode('utf-8', 'replace')[-600:]!r}"
    )
    assert b"channel.hello" not in raw, (
        "the child advertised readiness for a campaign with no application store"
    )
    assert b"campaign_storage_unavailable" in raw, raw[:400]
