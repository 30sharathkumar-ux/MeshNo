from dataclasses import replace
from pathlib import Path
from unittest.mock import create_autospec
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from temporal_graph_memory.config import Settings
from temporal_graph_memory.graph_store import FalkorDBGraphStore, GraphStore, QueryResult
from temporal_graph_memory.predicate_registry import (
    PredicateChoiceRequired,
    PredicateRegistry,
    UnknownPredicateError,
)
from temporal_graph_memory.schema import ClaimRecord, SchemaInvariantError, apply_migrations
from temporal_graph_memory.slots import SlotKey

NONBLANK_TEXT = st.text().filter(lambda value: bool(value.strip()))


@given(entity=NONBLANK_TEXT, attribute=NONBLANK_TEXT, region=NONBLANK_TEXT, env=NONBLANK_TEXT)
def test_slot_normalization_is_idempotent(entity, attribute, region, env):
    slot = SlotKey.from_parts(entity, attribute, {" Region ": region, " ENV ": env})
    assert slot == SlotKey.from_parts(slot.entity, slot.attribute, dict(slot.scope))
    assert slot == SlotKey.from_parts(entity, attribute, {"env": env, "region": region})


def test_slot_scope_is_canonical_and_keeps_environments_distinct():
    prod = SlotKey.from_parts("  Build  Service ", " PYTHON_VERSION ", {" Env ": " PROD "})
    assert (prod.entity, prod.attribute, prod.scope_json) == (
        "build service",
        "python_version",
        '{"env":"prod"}',
    )
    assert prod != SlotKey.from_parts(prod.entity, prod.attribute, {"env": "staging"})
    assert SlotKey.from_parts(prod.entity, prod.attribute).scope_json == "{}"
    with pytest.raises(ValueError, match="Duplicate scope dimension"):
        SlotKey.from_parts(prod.entity, prod.attribute, {"ENV": "prod", " env ": "staging"})


@pytest.mark.parametrize(
    ("policy", "error"),
    [("reject", UnknownPredicateError), ("ask", PredicateChoiceRequired)],
)
def test_unknown_predicate_can_reject_or_ask_without_writing(policy, error):
    store = create_autospec(GraphStore, instance=True)
    store.run.return_value = QueryResult(())
    with pytest.raises(error) as raised:
        PredicateRegistry(store, policy).resolve_slot("service", " Unknown ")
    assert raised.value.name == "unknown"
    if isinstance(raised.value, PredicateChoiceRequired):
        assert "unknown" in raised.value.question
    assert store.run.call_count == 1


def test_malformed_registry_does_not_write(tmp_path):
    config = tmp_path / "registry.yaml"
    config.write_text("predicates: [{name: example, cardinality: many}]", encoding="utf-8")
    store = create_autospec(GraphStore, instance=True)
    with pytest.raises(ValueError, match="cardinality"):
        PredicateRegistry.from_yaml(store, config)
    store.run.assert_not_called()


@pytest.mark.integration
def test_graph_registry_updates_slot_behavior_from_yaml(tmp_path: Path, caplog):
    name = f"predicate_{uuid4().hex}"
    unknown = f"unknown_{uuid4().hex}"
    config = tmp_path / "registry.yaml"
    yaml_text = f"""
predicates:
  - name: {name}
    cardinality: single
    value_type: string
    normalizer: trim
    scope_dimensions: [env, region]
    refinement_comparator: version-prefix
    default_policy_hints: {{prefer_explicit_effective_date: true}}
"""
    store = FalkorDBGraphStore(Settings.from_env())
    store.connect()
    try:
        apply_migrations(store)
        config.write_text(yaml_text, encoding="utf-8")
        registry = PredicateRegistry.from_yaml(store, config)
        slot, definition = registry.resolve_slot(" Service ", name.upper(), {" ENV ": " Prod "})
        assert definition.scope_dimensions == ("env", "region")
        assert definition.refinement_comparator == "version-prefix"
        assert definition.normalize_value(" 3.12 ") == "3.12"
        assert definition.default_policy_hints == {"prefer_explicit_effective_date": True}
        with pytest.raises(ValueError, match="Unsupported scope"):
            registry.resolve_slot("service", name, {"tenant": "north"})

        current = ClaimRecord(
            claim_id="first",
            entity_id=slot.entity,
            predicate=slot.attribute,
            scope=slot.scope_json,
            valid_from=100,
            valid_to=None,
            recorded_at=100,
            retracted_at=None,
            status="ACTIVE",
            confidence=1,
            trust_cap=1,
            value="3.12",
            value_type="string",
            evidence_ids=("evidence",),
            agent_ids=("agent",),
        )
        overlap = replace(current, claim_id="second", value="3.13", valid_from=110)
        staging, _ = registry.resolve_slot("service", name, {"env": "staging"})
        registry.validate_claim_window(replace(overlap, scope=staging.scope_json), [current])
        with pytest.raises(SchemaInvariantError, match="single-valued slot"):
            registry.validate_claim_window(overlap, [current])

        config.write_text(
            yaml_text.replace("cardinality: single", "cardinality: multi"), encoding="utf-8"
        )
        PredicateRegistry.from_yaml(store, config)
        registry.validate_claim_window(overlap, [current])
        assert PredicateRegistry(store).resolve_slot("service", name)[1].cardinality == "multi"

        _, auto = registry.resolve_slot("service", unknown)
        assert auto.cardinality == "multi"
        assert PredicateRegistry(store, "reject").resolve_slot("service", unknown)[1] == auto
        assert "Auto-registering unknown predicate" in caplog.text
    finally:
        try:
            store.run(
                "MATCH (p:Predicate) WHERE p.name IN $names DELETE p",
                {"names": [name, unknown]},
            )
        finally:
            store.close()
