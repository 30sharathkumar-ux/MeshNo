from uuid import uuid4

import pytest

from temporal_graph_memory.config import Settings
from temporal_graph_memory.graph_store import FalkorDBGraphStore
from temporal_graph_memory.schema import SCHEMA_VERSION, apply_migrations
from temporal_graph_memory.schema_queries import EXAMPLE_QUERIES

pytestmark = pytest.mark.integration

SEED_GRAPH = """
CREATE
  (entity:Entity {entity_id: $entity_id, name: 'Example service', seed_token: $seed}),
  (version:Predicate {name: 'software_version', cardinality: 'single',
    value_type: 'string', seed_token: $seed}),
  (note:Predicate {name: 'risk_note', cardinality: 'multi',
    value_type: 'string', seed_token: $seed}),
  (agent:Agent {agent_id: $agent_id, display_name: 'Test agent', seed_token: $seed}),
  (old_evidence:Evidence {evidence_id: $old_evidence_id, source_kind: 'message',
    source_id: 'message-old', content_ref: 'test://old', seed_token: $seed}),
  (current_evidence:Evidence {evidence_id: $current_evidence_id,
    source_kind: 'document', source_id: 'document-current',
    content_ref: 'test://current', seed_token: $seed}),
  (quarantine_evidence:Evidence {evidence_id: $quarantine_evidence_id,
    source_kind: 'message', source_id: 'message-quarantine',
    content_ref: 'test://quarantine', seed_token: $seed}),
  (dependent_evidence:Evidence {evidence_id: $dependent_evidence_id,
    source_kind: 'message', source_id: 'message-dependent',
    content_ref: 'test://dependent', seed_token: $seed}),
  (old:Claim {claim_id: $old_id, entity_id: $entity_id,
    predicate: 'software_version', scope: '{}', value: '"3.11"',
    value_type: 'string', value_encoding: 'json-v1', valid_from: 100,
    valid_to: 200, recorded_at: 110,
    status: 'RETIRED', confidence: 0.8, trust_cap: 0.9, seed_token: $seed}),
  (current:Claim {claim_id: $current_id, entity_id: $entity_id,
    predicate: 'software_version', scope: '{}', value: '"3.12"',
    value_type: 'string', value_encoding: 'json-v1', valid_from: 200, recorded_at: 210,
    status: 'ACTIVE', confidence: 0.9, trust_cap: 0.95, seed_token: $seed}),
  (quarantined:Claim {claim_id: $quarantine_id, entity_id: $entity_id,
    predicate: 'software_version', scope: '{}', value: '"3.13"',
    value_type: 'string', value_encoding: 'json-v1', valid_from: 200, recorded_at: 220,
    status: 'QUARANTINED', confidence: 0.4, trust_cap: 0.5, seed_token: $seed}),
  (dependent:Claim {claim_id: $dependent_id, entity_id: $entity_id,
    predicate: 'risk_note', scope: '{}', value: '"review dependency"',
    value_type: 'string', value_encoding: 'json-v1', valid_from: 210, recorded_at: 215,
    status: 'ACTIVE', confidence: 0.7, trust_cap: 0.8, seed_token: $seed}),
  (ruling:Ruling {ruling_id: $ruling_id, action: 'REPLACE',
    reasons: ['later effective date'], policy_version: 'test-v1',
    created_at: 212, seed_token: $seed})
CREATE
  (old)-[:ABOUT]->(entity),
  (current)-[:ABOUT]->(entity),
  (quarantined)-[:ABOUT]->(entity),
  (dependent)-[:ABOUT]->(entity),
  (old)-[:USES_PREDICATE]->(version),
  (current)-[:USES_PREDICATE]->(version),
  (quarantined)-[:USES_PREDICATE]->(version),
  (dependent)-[:USES_PREDICATE]->(note),
  (old)-[:DERIVED_FROM]->(old_evidence),
  (current)-[:DERIVED_FROM]->(current_evidence),
  (quarantined)-[:DERIVED_FROM]->(quarantine_evidence),
  (dependent)-[:DERIVED_FROM]->(dependent_evidence),
  (old)-[:ASSERTED_BY]->(agent),
  (current)-[:ASSERTED_BY]->(agent),
  (quarantined)-[:ASSERTED_BY]->(agent),
  (dependent)-[:ASSERTED_BY]->(agent),
  (current)-[:CONFLICTS_WITH {status: 'OPEN', reason: 'unverified alternative'}]
    ->(quarantined),
  (dependent)-[:DEPENDS_ON {strength: 0.75}]->(current),
  (current)-[:RULED_BY]->(ruling)
RETURN $entity_id
"""

DELETE_SEED = "MATCH (n) WHERE n.seed_token = $seed DETACH DELETE n"


def test_migration_is_idempotent_and_example_queries_return_seeded_rows() -> None:
    store = FalkorDBGraphStore(Settings.from_env())
    store.connect()
    seed = uuid4().hex
    ids = {
        key: f"{key}-{seed}"
        for key in (
            "entity_id",
            "agent_id",
            "old_evidence_id",
            "current_evidence_id",
            "quarantine_evidence_id",
            "dependent_evidence_id",
            "old_id",
            "current_id",
            "quarantine_id",
            "dependent_id",
            "ruling_id",
        )
    }
    ids["seed"] = seed
    try:
        assert apply_migrations(store) == SCHEMA_VERSION
        assert apply_migrations(store) == SCHEMA_VERSION
        store.run(SEED_GRAPH, ids)

        slot = {
            "entity_id": ids["entity_id"],
            "predicate": "software_version",
            "scope": "{}",
            "at": 250,
        }
        assert store.run(EXAMPLE_QUERIES["current_value"], slot).rows == (
            (ids["current_id"], '"3.12"', "string", 200, None),
        )
        history = store.run(EXAMPLE_QUERIES["slot_history"], slot).rows
        assert [row[0] for row in history] == [
            ids["old_id"],
            ids["current_id"],
            ids["quarantine_id"],
        ]
        valid_at = store.run(
            EXAMPLE_QUERIES["claims_valid_at"],
            {"entity_id": ids["entity_id"], "at": 150},
        ).rows
        assert [row[0] for row in valid_at] == [ids["old_id"]]
        known_at = store.run(
            EXAMPLE_QUERIES["claims_first_recorded_by"],
            {"entity_id": ids["entity_id"], "at": 215},
        ).rows
        assert {row[0] for row in known_at} == {
            ids["old_id"],
            ids["current_id"],
            ids["dependent_id"],
        }
        conflicts = store.run(EXAMPLE_QUERIES["open_conflicts"], {}).rows
        assert len(conflicts) == 1
        assert set(conflicts[0][:2]) == {ids["current_id"], ids["quarantine_id"]}
        dependents = store.run(EXAMPLE_QUERIES["dependents"], {"claim_id": ids["current_id"]}).rows
        assert dependents == ((ids["dependent_id"], "ACTIVE", 0.75),)
        provenance = store.run(
            EXAMPLE_QUERIES["provenance_chain"], {"claim_id": ids["current_id"]}
        ).rows
        assert provenance == (
            (
                ids["current_id"],
                ids["current_evidence_id"],
                "document",
                "document-current",
                "test://current",
                ids["agent_id"],
                "Test agent",
            ),
        )
        quarantined = store.run(EXAMPLE_QUERIES["quarantined_claims"], {}).rows
        assert [row[0] for row in quarantined] == [ids["quarantine_id"]]
        rulings = store.run(EXAMPLE_QUERIES["claim_rulings"], {"claim_id": ids["current_id"]}).rows
        assert rulings == (
            (
                ids["ruling_id"],
                "REPLACE",
                ["later effective date"],
                "test-v1",
                212,
            ),
        )
        assert store.run(EXAMPLE_QUERIES["single_slot_overlaps"], {}).rows == ()
    finally:
        store.run(DELETE_SEED, {"seed": seed})
        store.close()


def test_value_encoding_migration_converts_existing_claims() -> None:
    store = FalkorDBGraphStore(Settings.from_env())
    store.connect()
    token = uuid4().hex
    claim_ids = [
        f"legacy-{value_type}-{token}"
        for value_type in (
            "string",
            "boolean",
            "integer",
            "number",
            "numeric-range",
        )
    ]
    legacy = [
        {
            "claim_id": claim_id,
            "entity_id": f"legacy-entity-{token}",
            "predicate": "legacy_value",
            "scope": "{}",
            "value": value,
            "value_type": value_type,
            "value_encoding": "legacy-v0",
            "valid_from": 1,
            "recorded_at": 1,
            "status": "ACTIVE",
            "confidence": 1.0,
            "trust_cap": 1.0,
        }
        for claim_id, value_type, value in zip(
            claim_ids,
            ("string", "boolean", "integer", "number", "numeric-range"),
            ("plain text", "true", "12", "1.25", "1..6"),
            strict=True,
        )
    ]
    try:
        apply_migrations(store)
        store.run(
            "MATCH (v:SchemaVersion {version: $version}) DELETE v",
            {"version": SCHEMA_VERSION},
        )
        store.run("UNWIND $claims AS fields CREATE (c:Claim) SET c = fields", {"claims": legacy})

        assert apply_migrations(store) == SCHEMA_VERSION
        migrated = store.run(
            "MATCH (c:Claim) WHERE c.claim_id IN $ids "
            "RETURN c.claim_id, c.value, c.value_encoding ORDER BY c.claim_id",
            {"ids": claim_ids},
        ).rows
        assert {row[0]: (row[1], row[2]) for row in migrated} == {
            claim_ids[0]: ('"plain text"', "json-v1"),
            claim_ids[1]: ("true", "json-v1"),
            claim_ids[2]: ("12", "json-v1"),
            claim_ids[3]: ("1.25", "json-v1"),
            claim_ids[4]: ('"1..6"', "json-v1"),
        }
        assert apply_migrations(store) == SCHEMA_VERSION
    finally:
        store.run("MATCH (c:Claim) WHERE c.claim_id IN $ids DELETE c", {"ids": claim_ids})
        store.close()
