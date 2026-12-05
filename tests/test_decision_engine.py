import json
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from temporal_graph_memory.config import Settings
from temporal_graph_memory.decision_engine import Assertion, Policy, Trust, classify, decide
from temporal_graph_memory.graph_store import FalkorDBGraphStore
from temporal_graph_memory.predicate_registry import PredicateDefinition
from temporal_graph_memory.rulings import (
    JudgeAdvice,
    StubJudge,
    build_ruling,
    evaluate_and_record,
)
from temporal_graph_memory.slots import SlotKey

ROOT = Path(__file__).resolve().parents[1]
POLICY = Policy.load(ROOT / "settings/rulings.yaml")
SLOT = SlotKey.from_parts("build", "runtime", {"env": "prod"})
OLD = Assertion(claim_id="old", slot=SLOT, value="3.12", effective_from=10, recorded_at=12)
NEW = Assertion(claim_id="new", slot=SLOT, value="3.13", effective_from=10, recorded_at=50)
PRED = PredicateDefinition(
    name="runtime",
    cardinality="single",
    normalizer="trim",
    value_type="string",
    scope_dimensions=("env",),
    refinement_comparator="version-prefix",
    default_policy_hints={},
)


# Rows describe only deviations from the shared, equal-date conflict.
@pytest.mark.parametrize(
    "changes,kind,action",
    [
        ({}, "CONTRADICTS", "ASK"),
        ({"value": "3.12"}, "SAME", "NOOP"),
        ({"value": " 3.12  "}, "SAME", "NOOP"),
        ({"value": "3.12.0"}, "REFINES", "MODIFY"),
        ({"value": "3.12.4.1"}, "REFINES", "MODIFY"),
        ({"value": "3.120"}, "CONTRADICTS", "ASK"),
        ({"value": "3.12.rc1"}, "CONTRADICTS", "ASK"),
        ({"value": "3.12."}, "CONTRADICTS", "ASK"),
        ({"value": "3.12.4", "comparator": "none"}, "CONTRADICTS", "ASK"),
        ({"start": 11}, "SUPERSEDES", "REPLACE"),
        ({"start": 11, "cap": 0.699}, "SUPERSEDES", "QUARANTINE"),
        ({"start": 11, "cap": 0.70}, "SUPERSEDES", "REPLACE"),
        ({"start": 11, "incoming_tier": 0}, "SUPERSEDES", "REPLACE"),
        (
            {"start": 11, "incoming_tier": 0, "rules": ["trust_tier", "effective_date"]},
            "SUPERSEDES",
            "QUARANTINE",
        ),
        ({"start": 9}, "UNRELATED", "COEXIST"),
        ({"start": 0}, "UNRELATED", "COEXIST"),
        ({"start": None}, "CONTRADICTS", "ASK"),
        ({"start": None, "allow_fallback": True}, "CONTRADICTS", "REPLACE"),
        ({"start": None, "user": "explicit_user"}, "CONTRADICTS", "REPLACE"),
        ({"incoming_tier": 2}, "CONTRADICTS", "REPLACE"),
        ({"incoming_tier": 0}, "CONTRADICTS", "QUARANTINE"),
        ({"old_tier": 2}, "CONTRADICTS", "QUARANTINE"),
        ({"old_tier": 0}, "CONTRADICTS", "REPLACE"),
        ({"old_tier": 2, "incoming_tier": 2}, "CONTRADICTS", "ASK"),
        ({"user": "explicit_user"}, "CONTRADICTS", "REPLACE"),
        ({"old_user": "explicit_user"}, "CONTRADICTS", "QUARANTINE"),
        ({"user": "explicit_user", "old_user": "explicit_user"}, "CONTRADICTS", "ASK"),
        ({"user": "document", "old_user": "message"}, "CONTRADICTS", "ASK"),
        ({"user": "inference", "start": 20}, "CONTRADICTS", "ASK"),
        ({"user": "inference", "start": 20, "allow_inference": True}, "CONTRADICTS", "REPLACE"),
        ({"ambiguous": "QUARANTINE"}, "CONTRADICTS", "QUARANTINE"),
        ({"rules": [], "start": 20}, "SUPERSEDES", "ASK"),
        ({"score": 0.4499}, "CONTRADICTS", "QUARANTINE"),
        ({"score": 0.45}, "CONTRADICTS", "ASK"),
        ({"cap": 0.44, "value": "3.12"}, "SAME", "QUARANTINE"),
        ({"cap": 0.44, "value": "3.12.4"}, "REFINES", "QUARANTINE"),
        ({"cap": 0.44, "start": 15}, "SUPERSEDES", "QUARANTINE"),
        ({"multi": True}, "UNRELATED", "COEXIST"),
        ({"multi": True, "value": "3.12"}, "SAME", "NOOP"),
        ({"multi": True, "value": "3.12.4"}, "REFINES", "MODIFY"),
        ({"env": "staging"}, "SCOPED_COEXIST", "COEXIST"),
        ({"env": "staging", "value": "3.12"}, "SCOPED_COEXIST", "COEXIST"),
        ({"entity": "other"}, "UNRELATED", "COEXIST"),
        ({"old_end": 10}, "UNRELATED", "COEXIST"),
        ({"old_end": 15, "start": 15}, "UNRELATED", "COEXIST"),
        ({"old_end": 15, "start": 14}, "SUPERSEDES", "REPLACE"),
        ({"end": 10}, "UNRELATED", "NOOP"),
        (
            {"value": "2..5", "old": "1..6", "comparator": "numeric-range-narrowing"},
            "REFINES",
            "MODIFY",
        ),
        (
            {"value": "1..5", "old": "1..6", "comparator": "numeric-range-narrowing"},
            "REFINES",
            "MODIFY",
        ),
        (
            {"value": "1..6", "old": "1.0..6.0", "comparator": "numeric-range-narrowing"},
            "SAME",
            "NOOP",
        ),
        (
            {"value": "0..5", "old": "1..6", "comparator": "numeric-range-narrowing"},
            "CONTRADICTS",
            "ASK",
        ),
        ({"old": "Team A", "value": " TEAM a ", "normalizer": "casefold"}, "SAME", "NOOP"),
    ],
)
def test_decision_table(changes, kind, action):
    c = changes
    new = NEW.model_copy(
        update=dict(
            value=c.get("value", NEW.value),
            confidence=c.get("score", 1),
            effective_from=c.get("start", 10),
            valid_to=c.get("end"),
            evidence_type=c.get("user", "message"),
            slot=SlotKey.from_parts(
                c.get("entity", "build"), "runtime", {"env": c.get("env", "prod")}
            ),
        )
    )
    old = OLD.model_copy(
        update=dict(
            value=c.get("old", OLD.value),
            valid_to=c.get("old_end"),
            evidence_type=c.get("old_user", "message"),
        )
    )
    pred = PRED.model_copy(
        update=dict(
            refinement_comparator=c.get("comparator", "version-prefix"),
            cardinality="multi" if c.get("multi") else "single",
            normalizer=c.get("normalizer", "trim"),
        )
    )
    policy = POLICY.model_copy(
        update=dict(
            ambiguous_action=c.get("ambiguous", "ASK"),
            tie_breakers=tuple(c.get("rules", POLICY.tie_breakers)),
            use_inferred_date_for_precedence=c.get("allow_fallback", False),
            allow_inference_to_establish_change=c.get("allow_inference", False),
        )
    )
    trust = Trust(
        incoming_tier=c.get("incoming_tier", 1),
        existing_tiers={"old": c.get("old_tier", 1)},
        confidence_cap=c.get("cap", 1),
    )
    relation = classify(new, [old], {"runtime": pred})
    result = decide(relation, trust, policy)
    assert (relation.kind, result.action) == (kind, action)
    assert result.reasons and result.policy_version == policy.version
    assert result.confidence <= min(new.confidence, trust.confidence_cap)
    assert result.date_inferred == (new.effective_from is None)
    assert result.effective_from == new.start
    assert result.close_at == (new.start if action in {"MODIFY", "REPLACE"} else None)
    assert bool(result.question) == bool(result.options) == (action == "ASK")
    if new.start < old.start:
        assert result.incoming_valid_to == old.start


def test_history_between_predecessor_and_successor():
    earlier = OLD.model_copy(update={"effective_from": 1, "valid_to": 20})
    later = OLD.model_copy(update={"claim_id": "later", "effective_from": 20})
    args = ({"runtime": PRED}, Trust(), POLICY)
    ruling = build_ruling(NEW, [earlier, later], *args)
    assert ruling == build_ruling(NEW, [later, earlier], *args)
    assert ruling.decision.target_ids == ("old",)
    assert (ruling.decision.close_at, ruling.decision.incoming_valid_to) == (10, 20)
    assert ruling.inputs_hash != build_ruling(NEW, [earlier], *args).inputs_hash


def test_bounded_replacement_resumes_predecessor():
    new = NEW.model_copy(update={"effective_from": 11, "valid_to": 17})
    result = build_ruling(new, [OLD], {"runtime": PRED}, Trust(), POLICY).decision
    assert (result.close_at, result.incoming_valid_to, result.resume_target_at) == (11, 17, 17)


def test_multiple_single_incumbents_require_review():
    duplicate = OLD.model_copy(update={"claim_id": "other"})
    result = build_ruling(NEW, [OLD, duplicate], {"runtime": PRED}, Trust(incoming_tier=5), POLICY)
    assert result.decision.action == "ASK"
    assert result.decision.target_ids == ("old", "other")


def test_judge_is_optional_strict_and_advisory():
    assert JudgeAdvice.model_json_schema() == json.loads(
        (ROOT / "docs/judge-advice.schema.json").read_text()
    )
    judge = Mock(wraps=StubJudge())
    args = (NEW, [OLD], {"runtime": PRED}, Trust())
    assert build_ruling(*args, POLICY, judge=judge).advice is None
    judge.review.assert_not_called()
    enabled = POLICY.model_copy(update={"judge_enabled": True})
    ruling = build_ruling(*args, enabled, judge=judge)
    assert ruling.advice.recommendation == "undetermined"
    judge.review.assert_called_once()
    judge.review.return_value = (
        '{"suggested_relation":"SAME","recommendation":"keep_new","reason":"review","extra":1}'
    )
    with pytest.raises(ValidationError):
        JudgeAdvice.model_validate_json(judge.review.return_value)
    assert build_ruling(*args, enabled, judge=judge).decision.action == "ASK"
    build_ruling(NEW, [], {"runtime": PRED}, Trust(), enabled, judge=judge)
    assert judge.review.call_count == 2


@pytest.mark.integration
@pytest.mark.parametrize(
    "value,start,cap,action",
    [
        ("3.12", 10, 1, "NOOP"),
        ("3.12.4", 10, 1, "MODIFY"),
        ("3.13", 11, 1, "REPLACE"),
        ("3.13", 9, 1, "COEXIST"),
        ("3.13", 10, 1, "ASK"),
        ("3.13", 10, 0, "QUARANTINE"),
    ],
)
def test_persisted_ruling_is_retryable(value, start, cap, action):
    store = FalkorDBGraphStore(Settings.from_env())
    store.connect()
    new = NEW.model_copy(update={"claim_id": uuid4().hex, "value": value, "effective_from": start})
    args = (store, new, [OLD], {"runtime": PRED}, Trust(confidence_cap=cap), POLICY)
    try:
        ruling = evaluate_and_record(*args)
        assert evaluate_and_record(*args) == ruling
        rows = store.run(
            "MATCH (r:Ruling {claim_id:$claim}) RETURN r.action, r.inputs_hash, "
            "r.policy_version, r.reasons",
            {"claim": new.claim_id},
        ).rows
        assert rows == (
            (action, ruling.inputs_hash, POLICY.version, list(ruling.decision.reasons)),
        )
    finally:
        store.run("MATCH (r:Ruling {claim_id:$claim}) DELETE r", {"claim": new.claim_id})
        store.close()


@pytest.mark.parametrize("value", ["x..1", "NaN..1", "3..2", "1..Infinity"])
def test_invalid_range_rejected_by_classifier(value):
    pred = PRED.model_copy(update={"refinement_comparator": "numeric-range-narrowing"})
    with pytest.raises(ValueError, match="finite numeric range"):
        classify(NEW.model_copy(update={"value": value}), [], {"runtime": pred})


def test_invalid_policy_and_candidate_snapshot():
    from temporal_graph_memory.decision_engine import CascadePolicy

    with pytest.raises(ValueError, match="medium must be below strong"):
        CascadePolicy(medium=0.8, strong=0.8)
    with pytest.raises(ValueError, match="Repeated tie-breaker"):
        Policy.model_validate({**POLICY.model_dump(), "tie_breakers": ["trust_tier"] * 2})
    with pytest.raises(ValueError, match="match the registered predicate"):
        classify(NEW, [], {"runtime": PRED.model_copy(update={"scope_dimensions": ()})})
    with pytest.raises(ValueError, match="distinct"):
        classify(NEW, [NEW], {"runtime": PRED})
