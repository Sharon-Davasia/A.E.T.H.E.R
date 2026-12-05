"""Supported application storage initialization (FI-02A).

The shipped desktop passes ``AETHER_APP_DB`` (an absolute path inside
the OS per-user application-data directory, chosen by Electron main)
for every build — packaged or development. This module opens that
database as *the* application store, independent of the development
review seed (``AETHER_REVIEW_DB``), which remains a dev-only fixture
mechanism.

Safety properties are inherited from ``SQLiteTaskStore`` and not
re-implemented here:

* exclusive owner lock (a second live store on the same file fails);
* private storage permissions (owner-only directory/database);
* explicit migration authorization: only the shipped
  ``ACTIVE_SCHEMA_VERSION`` is applied — pending migrations are never
  applied implicitly, so opening an existing database never silently
  upgrades it;
* fail-closed startup recovery and integrity checks.

Any misconfiguration (relative path, unusable location, locked or
corrupt database) returns ``None``: the channel service keeps its
ping path working and answers live kinds with
``composition_unavailable``. Nothing is created anywhere else, and no
fallback path is invented.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from aether.core.persistence.sqlite_store import SQLiteTaskStore
from aether.core.resources.path_safety import PathSafetyError, reject_reparse_components

APP_DB_ENV = "AETHER_APP_DB"
ACCEPTANCE_MODE_ENV = "AETHER_ACCEPTANCE_MODE"
FIXTURE_DB_ENV = "AETHER_FIXTURE_DB"
FIXTURE_MARKER = "AETHER-Phase2-Fixture-"
#: The metadata-only campaign namespace. Deliberately a *different* marker from
#: :data:`FIXTURE_MARKER`: fixture storage carries mutation authority through
#: ``ActivationScope``, and a metadata-only launch must not be able to reach it.
#: A distinct name means the two layouts can never be confused by a prefix test,
#: and the fixture refusal below stays exactly as strict as it was.
METADATA_ONLY_MARKER = "AETHER-Phase2-MetadataOnly-"


class AcceptanceStorageError(RuntimeError):
    """Acceptance-launch fixture storage is invalid: refuse startup.

    Raised instead of falling back to the real application database.
    The channel service turns this into a startup refusal (the backend
    never becomes ready), so an acceptance launch can never silently
    run against user storage.
    """


def _is_fixture_path(candidate: Path) -> bool:
    return any(part.startswith(FIXTURE_MARKER) for part in candidate.parts)


def fixture_root_for(candidate: Path) -> Path | None:
    """Locate the designated fixture root of a fixture path, if any.

    Provenance discipline: the ``AETHER-Phase2-Fixture-*`` name only
    *locates* the root the operator designated for this launch; a name
    prefix is never evidence of ownership or safety. Safety comes
    solely from the canonical validation in :func:`fixture_layout`
    (exact designated subtrees, reparse rejection before and after
    resolution, canonical containment).
    """

    for parent in (candidate, *candidate.parents):
        if parent.name.startswith(FIXTURE_MARKER):
            return parent
    return None


@dataclass(frozen=True, slots=True)
class FixtureLayout:
    """The canonical controlled-activation fixture layout.

    ``fixture_root`` is the ``AETHER-Phase2-Fixture-*`` directory. Only
    ``project_dir`` (``<root>/project``) holds resources the workflow
    may register or mutate; ``storage_dir`` (``<root>/storage``) is
    private application persistence; anything else under or beside the
    root (e.g. ``<root>/outside``) is unauthorized test material and
    must never be registered.
    """

    fixture_root: Path
    project_dir: Path
    storage_dir: Path


def fixture_layout(env: dict[str, str]) -> FixtureLayout:
    """Derive and validate the canonical fixture layout, or refuse.

    Runs before storage is opened and before Activation B is enabled:
    a misconfigured layout refuses the launch, never falls back.

    Validation order matters and is deliberate:

    1. reparse components are rejected on the *original lexical*
       root, project, storage and database paths before anything is
       resolved — a junction/symlink redirect (e.g. ``project``
       pointing at a sibling inside the fixture) must not be concealed
       by resolution;
    2. after resolution, the canonical results are re-checked and the
       canonical project must be *exactly* the designated
       ``<canonical-root>/project`` directory, with project/storage
       separation preserved.

    The fixture name locates the designated root (see
    :func:`fixture_root_for`); it does not prove ownership. These
    canonical checks are the safety evidence.
    """

    if env.get("AETHER_REVIEW_DB"):
        raise AcceptanceStorageError(
            "development review-seed configuration must not redirect an acceptance launch"
        )
    raw = env.get(FIXTURE_DB_ENV)
    if not raw:
        raise AcceptanceStorageError("acceptance launch requires explicit fixture storage")
    candidate = Path(raw)
    if not candidate.is_absolute():
        raise AcceptanceStorageError("fixture storage path must be absolute")
    root = fixture_root_for(candidate)
    if root is None:
        raise AcceptanceStorageError(
            "fixture storage must live under an AETHER-Phase2-Fixture-* directory"
        )
    storage_dir = candidate.parent
    if storage_dir.parent != root or storage_dir.name != "storage":
        raise AcceptanceStorageError(
            "fixture storage must live in the designated storage directory (<root>/storage)"
        )
    project_dir = root / "project"
    # 1. Reparse rejection on the original lexical paths, BEFORE any
    #    resolution can conceal a redirect.
    try:
        reject_reparse_components(candidate)
        reject_reparse_components(root)
        reject_reparse_components(project_dir)
        reject_reparse_components(storage_dir)
    except (OSError, PathSafetyError) as exc:
        raise AcceptanceStorageError(
            "fixture layout contains a reparse point in its original paths"
        ) from exc
    if not project_dir.is_dir():
        raise AcceptanceStorageError(
            "the designated fixture project directory (<root>/project) does not exist"
        )
    # 2. Post-resolution validation: re-check the canonical results and
    #    require exact designated subtrees.
    try:
        canonical_root = root.resolve(strict=True)
        reject_reparse_components(canonical_root)
        canonical_project = project_dir.resolve(strict=True)
        reject_reparse_components(canonical_project)
        canonical_storage = (
            storage_dir.resolve(strict=True) if storage_dir.exists() else storage_dir
        )
        if storage_dir.exists():
            reject_reparse_components(canonical_storage)
    except (OSError, PathSafetyError) as exc:
        raise AcceptanceStorageError("fixture layout could not be validated") from exc
    if canonical_project != canonical_root / "project":
        raise AcceptanceStorageError(
            "the canonical project directory is not exactly the designated <root>/project"
        )
    if storage_dir.exists() and canonical_storage != canonical_root / "storage":
        raise AcceptanceStorageError(
            "the canonical storage directory is not exactly the designated <root>/storage"
        )
    if canonical_project == canonical_storage or canonical_project.is_relative_to(
        canonical_storage
    ):
        raise AcceptanceStorageError("fixture project and storage must remain separate")
    return FixtureLayout(
        fixture_root=canonical_root,
        project_dir=canonical_project,
        storage_dir=canonical_storage,
    )


def open_fixture_store(env: dict[str, str]) -> SQLiteTaskStore:
    """Open the explicitly configured acceptance fixture store.

    Dedicated fixture storage only: the path must be absolute and live
    under an ``AETHER-Phase2-Fixture-*`` directory. A development
    review seed must not redirect an acceptance launch, so its
    presence is itself a refusal.
    """

    if env.get("AETHER_REVIEW_DB"):
        raise AcceptanceStorageError(
            "development review-seed configuration must not redirect an acceptance launch"
        )
    raw = env.get(FIXTURE_DB_ENV)
    if not raw:
        raise AcceptanceStorageError("acceptance launch requires explicit fixture storage")
    candidate = Path(raw)
    if not candidate.is_absolute():
        raise AcceptanceStorageError("fixture storage path must be absolute")
    if not _is_fixture_path(candidate):
        raise AcceptanceStorageError(
            "fixture storage must live under an AETHER-Phase2-Fixture-* directory"
        )
    try:
        return SQLiteTaskStore(candidate)
    except Exception as exc:
        raise AcceptanceStorageError("fixture storage could not be opened") from exc


METADATA_ONLY_ENV = "AETHER_METADATA_ONLY_LAUNCH"

#: Operations a metadata-only launch may still attempt. Everything not listed
#: here is refused by the backend, not by convention.
#:
#: The list is deliberately about *observation*: pair, look, invalidate, leave.
#: It contains no kind that can create, spend or restore authority.
#:
#: Every entry here is a kind some dispatch branch actually implements, asserted
#: by ``test_the_allowlist_names_operations_that_exist``. An earlier revision
#: listed ``coding.observation.sync``, ``coding.observation.invalidate`` and
#: ``coding.proposal.operations.cancel`` - none of which exist - while omitting
#: ``coding.context.sessions`` and ``coding.context.authorize``, which the
#: desktop client really sends. The campaign could pair and then never observe,
#: and the list read as though observation were permitted.
#:
#: Being on this list is *necessary, not sufficient*: payloads are constrained
#: by :func:`validate_metadata_only_request`, which is where source and
#: diagnostics are actually refused.
METADATA_ONLY_ALLOWED_KINDS = frozenset(
    {
        "demo.ping",  # the authenticated transport itself must still work
        "coding.pairing.create",
        "coding.pairing.cancel",
        "coding.context.sessions",
        "coding.context.authorize",
        "coding.operation.cancel",
        "recovery.status",
        "project.register",
    }
)

#: The only workspace a metadata-only campaign may register: the synthetic
#: workspace the launcher created.
METADATA_ONLY_WORKSPACE_NAME = "synthetic-workspace"

#: Where that workspace lives, relative to the campaign root. The name alone is
#: not enough: any directory called ``synthetic-workspace`` anywhere inside the
#: root would satisfy it, including a nested substitution such as
#: ``project/decoy/synthetic-workspace``. The campaign designates exactly one
#: path, so exactly one path is accepted - ``<root>/project/synthetic-workspace``.
#:
#: The launcher scripts must agree with this constant. They are checked against
#: it by ``test_wp03_windows_acceptance_scripts.py``, because a launcher that
#: builds ``project/workspace`` and a backend that accepts ``project/
#: synthetic-workspace`` would fail only at launch time, on the owner's host.
METADATA_ONLY_WORKSPACE_RELATIVE = ("project", METADATA_ONLY_WORKSPACE_NAME)

#: Capabilities a metadata-only registration may hold: the smallest set that
#: still lets the observation flow describe a workspace, and nothing that
#: searches, edits, undoes, inspects a repository or issues a grant.
#:
#: ``fs.read_file`` is present and this is not an oversight. The shared
#: resource layer binds an active editor URI to a registered root by resolving
#: the relative path and authorizing ``fs.read_file`` (``coding/workspace.py``);
#: without it, *naming the editor* inside the root is refused as
#: ``capability_outside_root_scope`` and the campaign cannot observe anything at
#: all. That call authorizes a reference; it does not read bytes. Every kind
#: that could turn it into an actual read is absent from
#: :data:`METADATA_ONLY_ALLOWED_KINDS` - ``coding.sources.authorize``,
#: ``coding.repository.inspect``, ``coding.goal.start`` and ``edit.execute`` are
#: all refused by the channel before the bridge sees them. So the read
#: capability is reachable only as an authorization check, never as a read.
#:
#: Recording this because the tempting "tidy-up" is to delete ``fs.read_file``
#: for looking like a disclosure; that silently breaks observation instead of
#: tightening it.
METADATA_ONLY_PROJECT_CAPABILITIES = frozenset(
    {
        "fs.inspect_file",
        "fs.open_folder",
        "fs.read_file",
    }
)


def metadata_only_requested(env: dict[str, str]) -> bool:
    """True when this process was launched as a metadata-only campaign.

    Presence is what counts, not a truthy value: ``AETHER_METADATA_ONLY_LAUNCH=0``
    must not read as "off". An operator who sets the variable has asked for the
    *safer* mode, so the only honest interpretations are "requested" or "an
    invalid configuration we refuse".
    """

    return METADATA_ONLY_ENV in env


class MetadataOnlyLaunchError(RuntimeError):
    """A metadata-only launch was configured in a way that could grant authority."""


def _metadata_only_refusal(reason: str) -> MetadataOnlyLaunchError:
    return MetadataOnlyLaunchError(reason)


def validate_metadata_only_request(
    kind: str, payload: object, *, campaign_root: Path | None
) -> None:
    """Constrain a metadata-only request that the kind allowlist admits.

    The allowlist says *which* operations may be attempted. It cannot say
    whether a particular payload turns an observational operation into a
    source-disclosing one: ``coding.context.authorize`` is the same kind whether
    it asks for metadata or for the buffer. So the kind list is necessary and
    this is the sufficient half.

    Raises :class:`MetadataOnlyLaunchError` - the same type the launch contract
    uses - so a refused payload is indistinguishable to the caller from a
    refused launch: one refusal vocabulary, no way to tell which check fired.
    """

    if kind == "project.register":
        if not isinstance(payload, dict):
            raise _metadata_only_refusal("metadata-only project registration must be an object")
        path = payload.get("path")
        if not isinstance(path, str) or not path:
            raise _metadata_only_refusal("metadata-only project registration requires a path")
        candidate = Path(path)
        if not candidate.is_absolute():
            raise _metadata_only_refusal(
                "metadata-only project registration requires an absolute path"
            )
        if campaign_root is None:
            raise _metadata_only_refusal(
                "metadata-only project registration has no designated campaign root"
            )
        canonical_root = campaign_root.resolve(strict=True)

        # Lexical reparse rejection, on BOTH paths, BEFORE either is resolved.
        #
        # Resolving first is a real hole: if the designated workspace is itself
        # a junction, `resolve()` maps requested and designated to the same
        # target and the equality check below passes. A renamed substitution -
        # the designated directory moved aside and a junction put in its place -
        # would then be indistinguishable from the real workspace. The check has
        # to look at the *names on disk*, not at where they point.
        try:
            reject_reparse_components(candidate)
            reject_reparse_components(canonical_root)
            designated_lexical = canonical_root.joinpath(*METADATA_ONLY_WORKSPACE_RELATIVE)
            reject_reparse_components(designated_lexical)
        except PathSafetyError as exc:
            raise _metadata_only_refusal(
                "metadata-only project registration may not pass through a "
                "reparse point or symbolic link"
            ) from exc

        # Now resolution is safe to use for containment.
        try:
            resolved = candidate.resolve(strict=True)
            designated = designated_lexical.resolve(strict=True)
        except OSError as exc:
            raise _metadata_only_refusal(
                "metadata-only project registration path does not exist"
            ) from exc

        if not resolved.is_relative_to(canonical_root):
            raise _metadata_only_refusal(
                "metadata-only project registration must stay inside the campaign root"
            )

        # The exact designated workspace, not merely a matching basename
        # somewhere inside the root. Checked independently of containment so a
        # nested substitution is refused for its own reason rather than
        # incidentally by a parent check.
        if resolved != designated:
            raise _metadata_only_refusal(
                "metadata-only project registration must target the designated "
                f"campaign workspace ({'/'.join(METADATA_ONLY_WORKSPACE_RELATIVE)})"
            )
        return

    if kind == "coding.context.authorize":
        if not isinstance(payload, dict):
            raise _metadata_only_refusal("metadata-only context authorization must be an object")
        # Metadata-only means metadata. A source or diagnostics request is
        # refused here, before the bridge can acquire any evidence at all, so
        # the refusal cannot depend on what the bridge would have done next.
        if payload.get("includeSource") is not False:
            raise _metadata_only_refusal(
                "metadata-only context authorization refuses source disclosure"
            )
        if payload.get("includeDiagnostics") is not False:
            raise _metadata_only_refusal(
                "metadata-only context authorization refuses diagnostics disclosure"
            )


def metadata_only_campaign_root_for(candidate: Path) -> Path | None:
    """Locate the designated metadata-only campaign root of a path, if any."""

    for parent in (candidate, *candidate.parents):
        if parent.name.startswith(METADATA_ONLY_MARKER):
            return parent
    return None


def metadata_only_database_is_fresh(database: Path | str) -> tuple[bool, str]:
    """True when the campaign database carries no mutation intents.

    This runs *before* the trusted composition is built, so the readiness gate
    cannot be preceded by a successful hello or by any recovery processing. It
    therefore cannot ask ``TrustedComposition.recovery_is_fresh()`` - that needs
    a composition, which is the thing being gated.

    The check is read-only and additive: it opens the journal database if it
    exists, counts rows, and closes it. A missing journal file means no mutation
    history, which is fresh. It never creates the journal, never migrates it and
    never writes to it - constructing a ``MutationJournal`` here would create
    schema as a side effect of a *check*, which is the wrong shape for a gate.

    Reading the count directly is deliberate rather than a shortcut around the
    composition's own check: both must agree, and the startup path asserts this
    probe and ``recovery_is_fresh()`` reach the same verdict once the
    composition exists.
    """

    database = Path(database)
    journal_path = database.parent / f"{database.name}.journal.sqlite3"
    if not journal_path.exists():
        return True, "no_mutation_journal"
    connection = None
    try:
        # Read-only URI mode: a check must not be able to modify the file.
        connection = sqlite3.connect(f"file:{journal_path}?mode=ro", uri=True)
        row = connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='mutation_intents'"
        ).fetchone()
        if not row or not row[0]:
            # The file exists but carries no intent table: nothing to inherit.
            return True, "no_mutation_intents_table"
        count = connection.execute("SELECT COUNT(*) FROM mutation_intents").fetchone()
        inherited = int(count[0]) if count else 0
    except sqlite3.Error as exc:
        # Unreadable is not the same as fresh. Refuse rather than assume.
        return False, f"journal_unreadable:{type(exc).__name__}"
    finally:
        if connection is not None:
            connection.close()
    if inherited:
        return False, f"inherited_mutation_intents:{inherited}"
    return True, "no_mutation_intents"


# Tables in the campaign store that hold *historical authority*: granted,
# consumed or receipted permission to act. None of them is consulted by the
# journal probe above, because the journal only ever records mutation intents.
#
# The distinction matters. A campaign can inherit a grant ledger in which every
# intent has been resolved and consumed - no open intent, so the journal gate
# sees nothing - while the database still contains the authority that produced
# those intents, the consumption records that prove it was spent, and the
# receipts that bind it to effects on real files. That is not fresh storage; it
# is the residual record of a previous campaign.
#
# ``schema_migrations`` is deliberately absent: it is the ledger of applied
# migrations, present with two rows in every store, and carries no authority.
_HISTORICAL_AUTHORITY_TABLES: tuple[str, ...] = (
    # Durable approval scope and lifecycle counters.
    "exact_approval_grants",
    "exact_approval_grant_state",
    "exact_approval_grant_events",
    # Evidence that authority was spent.
    "exact_approval_grant_consumptions",
    "approval_records",
    # Task/step/plan history and the effects attributed to it.
    "tasks",
    "task_plans",
    "task_steps",
    "task_events",
)


def metadata_only_database_carries_no_history(database: Path | str) -> tuple[bool, str]:
    """True when the campaign store holds no prior authority, consumption or receipts.

    Companion to :func:`metadata_only_database_is_fresh`, which covers the
    journal only. Both run before the composition is built, and both are
    read-only: this one never creates the store or applies a migration.

    "Clean" means every table that could carry historical authority is empty.
    A missing store is clean - a campaign that has never run has no database
    yet. A *present but unreadable* store is not clean, for the same reason an
    unreadable journal is not fresh: unreadable is not the same as empty.

    The receipt store is a separate database (``<name>.receipts.sqlite3``) and is
    checked too, because a receipt binds an approval to a real effect and is
    exactly the kind of inherited record this campaign must not carry.
    """

    database = Path(database)
    if not database.exists():
        # No store at all: nothing has run here.
        return True, "no_campaign_store"

    connection = None
    try:
        connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
        present = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        # Iterate the constant, not the database: a table the schema no longer
        # defines is still history if it has rows, and a table that is absent
        # cannot have rows. Only tables that actually exist are counted.
        for table in _HISTORICAL_AUTHORITY_TABLES:
            if table not in present:
                continue
            counted = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
            populated = int(counted[0]) if counted else 0
            if populated:
                return False, f"inherited_{table}:{populated}"
    except sqlite3.Error as exc:
        return False, f"store_unreadable:{type(exc).__name__}"
    finally:
        if connection is not None:
            connection.close()

    receipts_path = database.parent / f"{database.name}.receipts.sqlite3"
    if receipts_path.exists():
        receipt_connection = None
        try:
            receipt_connection = sqlite3.connect(
                f"file:{receipts_path}?mode=ro", uri=True
            )
            counted = receipt_connection.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='action_receipts'"
            ).fetchone()
            if counted and counted[0]:
                rows = receipt_connection.execute(
                    "SELECT COUNT(*) FROM action_receipts"
                ).fetchone()
                inherited = int(rows[0]) if rows else 0
                if inherited:
                    return False, f"inherited_action_receipts:{inherited}"
        except sqlite3.Error as exc:
            return False, f"receipts_unreadable:{type(exc).__name__}"
        finally:
            if receipt_connection is not None:
                receipt_connection.close()

    return True, "no_historical_authority"



# Every sidecar ``TrustedComposition`` creates beside the campaign database.
# Derived from composition.py, where they are constructed:
#
#   <name>.consumption.sqlite3   ConsumptionLedger  -- budgets, consumption, attempts
#   <name>.journal.sqlite3       MutationJournal    -- mutation intents
#   <name>.receipts.sqlite3      ReceiptStore       -- action receipts
#   <name>.vault                 UndoVault          -- a directory: key, objects/
#
# This tuple is used to *explain* a refusal, not to decide one. Deciding by
# enumerating artifacts is the mistake this function is written to avoid: the
# previous probe listed tables, then missed an entire database because the list
# was about the tables it knew rather than the storage that exists.
_METADATA_ONLY_SIDECARS: tuple[str, ...] = (
    ".consumption.sqlite3",
    ".journal.sqlite3",
    ".receipts.sqlite3",
    ".vault",
)


def metadata_only_storage_is_unused(database: Path | str) -> tuple[bool, str]:
    """True only when the campaign has never run: its storage directory is empty.

    This is the startup contract, and it is deliberately stronger than asking
    "are any known artifacts present?". A campaign is disposable: it is created
    once, runs once, and is discarded. So the honest precondition is that
    *nothing exists yet* - not that nothing recognisable exists yet.

    Enumerating tables or sidecars requires the list to be complete forever.
    It was not: the consumption database was missed because the check asked
    about the tables it knew. Inverting the test removes that failure mode -
    an artifact nobody anticipated still makes the directory non-empty, and
    unknown artifacts are exactly the ones a table list cannot see.

    Read-only. It never creates the directory, never opens a database, and
    never migrates anything, because initialization is what it is gating.

    A *missing* directory returns True: a campaign whose storage has not been
    created cannot have inherited anything. An unreadable directory is **not**
    treated as empty - unreadable is not the same as unused.
    """

    database = Path(database)
    storage = database.parent
    if not storage.exists():
        return True, "campaign_storage_not_created"
    try:
        entries = sorted(entry.name for entry in storage.iterdir())
    except OSError as exc:
        return False, f"campaign_storage_unreadable:{type(exc).__name__}"
    if entries:
        # Name the artifact when it is a known one; otherwise say only that
        # something is there, because an unknown name is host information the
        # peer has no reason to receive.
        for name in entries:
            for suffix in _METADATA_ONLY_SIDECARS:
                if name == f"{database.name}{suffix}":
                    return False, f"campaign_storage_in_use:{suffix}"
        return False, f"campaign_storage_in_use:{entries[0] if len(entries) == 1 else 'multiple'}"
    return True, "campaign_storage_empty"

@dataclass(frozen=True, slots=True)
class MetadataOnlyCampaignLayout:
    """The validated metadata-only campaign layout.

    Mirrors :class:`FixtureLayout` in shape but grants nothing. The marker
    *locates* the campaign root the operator designated; canonical validation
    is what makes the layout trustworthy.
    """

    campaign_root: Path
    storage_dir: Path


def validate_metadata_only_campaign_layout(candidate: Path) -> MetadataOnlyCampaignLayout:
    """Validate the metadata-only campaign layout, or refuse.

    Separate from :func:`fixture_layout` on purpose. Reusing the fixture
    layout would mean reusing the fixture *namespace*, and a metadata-only
    launch sitting in an ``AETHER-Phase2-Fixture-*`` directory is one env-var
    mistake away from controlled activation. The two layouts therefore have
    distinct markers, distinct validation and no shared acceptance.

    Requirements: the root is named with the metadata-only marker, the database
    lives in ``<root>/storage``, no reparse point appears in the original or
    canonical paths, and the canonical storage directory is exactly the
    designated one. There is no project directory — a metadata-only campaign
    must not register or mutate a project tree.
    """

    root = metadata_only_campaign_root_for(candidate)
    if root is None:
        raise MetadataOnlyLaunchError(
            "metadata-only application database must live under an "
            f"{METADATA_ONLY_MARKER}* campaign root"
        )
    storage_dir = candidate.parent
    if storage_dir.parent != root or storage_dir.name != "storage":
        raise MetadataOnlyLaunchError(
            "metadata-only database must live in the designated <root>/storage directory"
        )
    try:
        reject_reparse_components(candidate)
        reject_reparse_components(root)
        reject_reparse_components(storage_dir)
    except (OSError, PathSafetyError) as exc:
        raise MetadataOnlyLaunchError(
            "metadata-only campaign layout contains a reparse point"
        ) from exc
    if not storage_dir.is_dir():
        raise MetadataOnlyLaunchError(
            "the designated metadata-only storage directory (<root>/storage) does not exist"
        )
    try:
        canonical_root = root.resolve(strict=True)
        reject_reparse_components(canonical_root)
        canonical_storage = storage_dir.resolve(strict=True)
        reject_reparse_components(canonical_storage)
    except (OSError, PathSafetyError) as exc:
        raise MetadataOnlyLaunchError(
            "metadata-only campaign layout could not be validated"
        ) from exc
    if canonical_storage != canonical_root / "storage":
        raise MetadataOnlyLaunchError(
            "the canonical metadata-only storage directory is not exactly "
            "the designated <root>/storage"
        )
    return MetadataOnlyCampaignLayout(
        campaign_root=canonical_root, storage_dir=canonical_storage
    )


def validate_metadata_only_launch(env: dict[str, str]) -> None:
    """Refuse any configuration that contradicts metadata-only operation.

    Absence of authority must be *constructed absent*, not inferred from a
    variable nobody set. This function turns "we did not set the fixture
    variables" into an explicit, testable refusal, because a launch that
    quietly inherited them would silently acquire fixture mutation authority.
    """

    conflicting = [
        name
        for name in (ACCEPTANCE_MODE_ENV, FIXTURE_DB_ENV, "_CONTROLLED_ENTRY")
        if env.get(name)
    ]
    if conflicting:
        raise MetadataOnlyLaunchError(
            "metadata-only launch refuses fixture/controlled-activation configuration: "
            + ", ".join(sorted(conflicting))
        )
    raw = env.get(APP_DB_ENV)
    if not raw:
        raise MetadataOnlyLaunchError(
            "metadata-only launch requires an explicit isolated application database"
        )
    if not Path(raw).is_absolute():
        raise MetadataOnlyLaunchError(
            "metadata-only application database must be an absolute isolated path"
        )
    if fixture_root_for(Path(raw)) is not None:
        raise MetadataOnlyLaunchError(
            "metadata-only launch must not use acceptance-fixture storage"
        )
    # The campaign namespace is validated, not merely permitted. An isolated
    # path is not the same thing as a *campaign* path: the former only says
    # where the file is, the latter says the owner designated a throwaway
    # layout for this run.
    validate_metadata_only_campaign_layout(Path(raw))


def open_application_store(env: dict[str, str]) -> SQLiteTaskStore | None:
    """Open the supported application store, or fail closed to None."""

    raw = env.get(APP_DB_ENV)
    if raw is None:
        return None
    candidate = Path(raw)
    if not candidate.is_absolute():
        return None
    try:
        return SQLiteTaskStore(candidate)
    except Exception:
        return None


__all__ = [
    "ACCEPTANCE_MODE_ENV",
    "APP_DB_ENV",
    "FIXTURE_DB_ENV",
    "METADATA_ONLY_ALLOWED_KINDS",
    "METADATA_ONLY_ENV",
    "METADATA_ONLY_MARKER",
    "METADATA_ONLY_PROJECT_CAPABILITIES",
    "METADATA_ONLY_WORKSPACE_NAME",
    "METADATA_ONLY_WORKSPACE_RELATIVE",
    "AcceptanceStorageError",
    "FixtureLayout",
    "MetadataOnlyCampaignLayout",
    "MetadataOnlyLaunchError",
    "fixture_layout",
    "fixture_root_for",
    "metadata_only_campaign_root_for",
    "metadata_only_database_is_fresh",
    "metadata_only_requested",
    "open_application_store",
    "open_fixture_store",
    "validate_metadata_only_campaign_layout",
    "validate_metadata_only_launch",
]
