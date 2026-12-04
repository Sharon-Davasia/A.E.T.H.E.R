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

import os
import secrets
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from stage4_support import NOW  # noqa: F401  (import parity with sibling suites)

from aether.channel.app_storage import (
    FIXTURE_MARKER,
    METADATA_ONLY_ALLOWED_KINDS,
    METADATA_ONLY_MARKER,
    MetadataOnlyLaunchError,
    metadata_only_requested,
    validate_metadata_only_launch,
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

    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")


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
        env = {
            "PATH": os.path.dirname(PYTHON),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "AETHER_METADATA_ONLY_LAUNCH": "1",
            "AETHER_APP_DB": str(database),
        }
        if extra_env:
            env.update(extra_env)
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

    env = {
        "PATH": os.path.dirname(PYTHON),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "AETHER_METADATA_ONLY_LAUNCH": "1",
        "AETHER_APP_DB": str(isolated_db),
        "AETHER_ACCEPTANCE_MODE": "fixture",
        "AETHER_FIXTURE_DB": str(isolated_db.parent / "fixture.sqlite3"),
    }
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
