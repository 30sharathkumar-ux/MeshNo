"""Graph schema migrations and application-level invariant checks."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from time import time_ns

from temporal_graph_memory.graph_store import GraphStore
from temporal_graph_memory.values import encode_legacy_value, is_value_type

SCHEMA_VERSION = 4


@dataclass(frozen=True, slots=True)
class ClaimRecord:
    claim_id: str
    entity_id: str
    predicate: str
    scope: str
    valid_from: int
    valid_to: int | None
    recorded_at: int
    retracted_at: int | None
    status: str
    confidence: float
    trust_cap: float
    value: str
    value_type: str
    evidence_ids: tuple[str, ...]
    agent_ids: tuple[str, ...]
    idempotency_key: str | None = None
    contested_only: bool = False


class SchemaInvariantError(ValueError):
    """Raised when a claim violates a graph schema invariant."""


def validate_claim(claim: ClaimRecord) -> None:
    """Validate a claim's scalar fields and required provenance links."""
    for field_name in (
        "claim_id",
        "entity_id",
        "predicate",
        "scope",
        "value",
        "value_type",
    ):
        if not getattr(claim, field_name).strip():
            raise SchemaInvariantError(f"{field_name} must not be empty")
    if claim.valid_to is not None and claim.valid_to < claim.valid_from:
        raise SchemaInvariantError("valid_to must be greater than or equal to valid_from")
    if claim.status not in {
        "ACTIVE",
        "RETIRED",
        "QUARANTINED",
        "NEEDS_RECOMPUTE",
        "UNCERTAIN",
        "STALE",
    }:
        raise SchemaInvariantError(f"Unsupported claim status: {claim.status}")
    if not 0 <= claim.confidence <= 1:
        raise SchemaInvariantError("confidence must be between 0 and 1")
    if not 0 <= claim.trust_cap <= 1:
        raise SchemaInvariantError("trust_cap must be between 0 and 1")
    if not claim.evidence_ids:
        raise SchemaInvariantError("every Claim must link to at least one Evidence")
    if not claim.agent_ids:
        raise SchemaInvariantError("every Claim must link to at least one Agent")


def validate_dependency_strength(strength: float) -> None:
    """Ensure a dependency edge's weight is normalized to the inclusive unit range."""
    if not 0 <= strength <= 1:
        raise SchemaInvariantError("dependency strength must be between 0 and 1")


def validate_slot_window(
    candidate: ClaimRecord,
    existing: Sequence[ClaimRecord],
    cardinality: str,
) -> None:
    """Reject overlapping accepted validity windows for a single-valued slot.

    Validity windows are half-open: valid_from is inclusive and valid_to is
    exclusive. Quarantined and retracted claims do not occupy a slot.
    """
    if cardinality not in {"single", "multi"}:
        raise SchemaInvariantError("cardinality must be 'single' or 'multi'")
    if cardinality == "multi" or candidate.status == "QUARANTINED" or candidate.contested_only:
        return
    if candidate.retracted_at is not None or candidate.valid_from == candidate.valid_to:
        return

    for current in existing:
        same_slot = (
            candidate.entity_id == current.entity_id
            and candidate.predicate == current.predicate
            and candidate.scope == current.scope
        )
        if not same_slot or current.status == "QUARANTINED" or current.retracted_at is not None:
            continue
        if current.contested_only or current.valid_from == current.valid_to:
            continue
        starts_before_current_ends = (
            current.valid_to is None or candidate.valid_from < current.valid_to
        )
        current_starts_before_candidate_ends = (
            candidate.valid_to is None or current.valid_from < candidate.valid_to
        )
        if starts_before_current_ends and current_starts_before_candidate_ends:
            raise SchemaInvariantError(
                f"Claim {candidate.claim_id} overlaps {current.claim_id} in a single-valued slot"
            )


def _apply_initial_schema(store: GraphStore) -> None:
    indexes = (
        ("SchemaVersion", ("version",)),
        ("Entity", ("entity_id",)),
        ("Claim", ("claim_id",)),
        ("Claim", ("entity_id",)),
        ("Claim", ("predicate",)),
        ("Claim", ("scope",)),
        ("Claim", ("status",)),
        ("Claim", ("valid_from",)),
        ("Claim", ("valid_to",)),
        ("Claim", ("recorded_at",)),
        ("Claim", ("idempotency_key",)),
        ("Evidence", ("evidence_id",)),
        ("Agent", ("agent_id",)),
        ("Ruling", ("ruling_id",)),
        ("Predicate", ("name",)),
    )
    for label, properties in indexes:
        store.ensure_range_index(label, properties)

    unique_constraints = (
        ("SchemaVersion", ("version",)),
        ("Entity", ("entity_id",)),
        ("Claim", ("claim_id",)),
        ("Claim", ("idempotency_key",)),
        ("Evidence", ("evidence_id",)),
        ("Agent", ("agent_id",)),
        ("Ruling", ("ruling_id",)),
        ("Predicate", ("name",)),
    )
    for label, properties in unique_constraints:
        store.ensure_constraint("UNIQUE", label, properties)

    mandatory_constraints = (
        ("SchemaVersion", ("version",)),
        ("Entity", ("entity_id",)),
        ("Claim", ("claim_id",)),
        ("Claim", ("entity_id",)),
        ("Claim", ("predicate",)),
        ("Claim", ("scope",)),
        ("Claim", ("valid_from",)),
        ("Claim", ("recorded_at",)),
        ("Claim", ("status",)),
        ("Claim", ("confidence",)),
        ("Claim", ("trust_cap",)),
        ("Claim", ("value",)),
        ("Claim", ("value_type",)),
        ("Evidence", ("evidence_id",)),
        ("Evidence", ("source_kind",)),
        ("Evidence", ("source_id",)),
        ("Agent", ("agent_id",)),
        ("Ruling", ("ruling_id",)),
        ("Predicate", ("name",)),
        ("Predicate", ("cardinality",)),
    )
    for label, properties in mandatory_constraints:
        store.ensure_constraint("MANDATORY", label, properties)
    store.ensure_constraint(
        "MANDATORY",
        "DEPENDS_ON",
        ("strength",),
        entity_type="RELATIONSHIP",
    )


def _apply_write_schema(store: GraphStore) -> None:
    store.ensure_range_index("Ruling", ("slot_id",))
    for key in ("turn_key", "request_key"):
        store.ensure_range_index("Ruling", (key,))
        store.ensure_constraint("UNIQUE", "Ruling", (key,))


def _migrate_value_encoding(store: GraphStore) -> None:
    """Convert pre-v3 claim values once, tagging each converted node for safe retry."""
    rows = store.run(
        "MATCH (c:Claim) WHERE c.value_encoding IS NULL OR c.value_encoding <> $encoding "
        "RETURN c.claim_id, c.value, c.value_type",
        {"encoding": "json-v1"},
    ).rows
    updates = []
    for claim_id, value, value_type in rows:
        if not isinstance(claim_id, str) or not isinstance(value, str):
            raise SchemaInvariantError("Legacy Claim has invalid identity or value")
        if not is_value_type(value_type):
            raise SchemaInvariantError(f"Unsupported legacy value type: {value_type}")
        updates.append(
            {
                "claim_id": claim_id,
                "value": encode_legacy_value(value, value_type),
            }
        )
    if updates:
        store.run(
            "UNWIND $updates AS item "
            "MATCH (c:Claim {claim_id: item.claim_id}) "
            "SET c.value = item.value, c.value_encoding = $encoding "
            "RETURN count(c)",
            {"updates": updates, "encoding": "json-v1"},
        )
    store.ensure_constraint("MANDATORY", "Claim", ("value_encoding",))


def _backfill_trust(store: GraphStore) -> None:
    from temporal_graph_memory.admission import TrustSettings

    config = TrustSettings.load()
    store.run(
        """
        MATCH (a:Agent) WHERE a.trust_tier IS NULL
        SET a.trust_tier=coalesce([b IN $agents WHERE b.id=a.agent_id | b.tier][0],$fallback)
        """,
        {
            "agents": [{"id": k, "tier": v} for k, v in config.agents.items()],
            "fallback": config.default,
        },
    )
    store.run(
        """
        MATCH (e:Evidence) WHERE e.trust_tier IS NULL
        SET e.trust_tier=coalesce([b IN $sources WHERE b.id=e.source_kind+':'+e.source_id
                                  | b.tier][0],$fallback)
        """,
        {
            "sources": [{"id": k, "tier": v} for k, v in config.sources.items()],
            "fallback": config.default,
        },
    )


def apply_migrations(store: GraphStore) -> int:
    """Apply all known migrations once and return the latest schema version."""
    applied = 0
    for version, migration in (
        (1, _apply_initial_schema),
        (2, _apply_write_schema),
        (3, _migrate_value_encoding),
        (4, _backfill_trust),
    ):
        found = store.run(
            "MATCH (v:SchemaVersion {version: $version}) RETURN v.version",
            {"version": version},
        )
        if found.rows:
            applied = version
            continue
        migration(store)
        store.run(
            "MERGE (v:SchemaVersion {version: $version}) "
            "ON CREATE SET v.applied_at = $applied_at "
            "RETURN v.version",
            {"version": version, "applied_at": time_ns() // 1_000_000},
        )
        applied = version
    return applied
