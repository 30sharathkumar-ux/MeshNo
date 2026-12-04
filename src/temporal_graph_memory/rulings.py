"""Application boundary for optional judge advice and durable ruling records."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Literal, Protocol

from pydantic import ConfigDict, Field, ValidationError

from temporal_graph_memory.admission import model_text, slot_text
from temporal_graph_memory.decision_engine import (
    Assertion,
    Decision,
    Policy,
    Record,
    Relation,
    Trust,
    classify,
    decide,
)
from temporal_graph_memory.graph_store import GraphStore
from temporal_graph_memory.predicate_registry import PredicateDefinition


class JudgeAdvice(Record):
    """Use model_json_schema() for the wire contract and validate raw JSON on receipt."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    suggested_relation: Literal["SAME", "REFINES", "CONTRADICTS", "undetermined"]
    recommendation: Literal["keep_new", "keep_old", "keep_both", "undetermined"]
    reason: str = Field(min_length=1, max_length=500)


class RelationJudge(Protocol):
    def review(self, relation: Relation) -> str:
        """Return JSON conforming to JudgeAdvice or raise OSError on transport failure."""
        ...


class StubJudge:
    def review(self, relation: Relation) -> str:
        return JudgeAdvice(
            suggested_relation="undetermined",
            recommendation="undetermined",
            reason="Stub has no additional evidence.",
        ).model_dump_json()


class Ruling(Record):
    ruling_id: str
    inputs_hash: str
    claim_id: str
    created_at: int
    relation: str
    decision: Decision
    advice: JudgeAdvice | None


def build_ruling(
    new_claim: Assertion,
    existing_claims: Sequence[Assertion],
    registry: Mapping[str, PredicateDefinition],
    trust: Trust,
    policy: Policy,
    *,
    judge: RelationJudge | None = None,
) -> Ruling:
    relation = classify(new_claim, existing_claims, registry)
    decision = decide(relation, trust, policy)
    advice = None
    if policy.judge_enabled and judge is not None and decision.action == "ASK":
        # Never send unrestricted memory prose to the optional external judge.
        safe = all(
            model_text(text) == text
            for c in (relation.incoming, *relation.targets)
            for text in (c.claim_id, c.value, *slot_text(c.slot))
        )
        try:
            if safe:
                advice = JudgeAdvice.model_validate_json(judge.review(relation))
        except (ValidationError, OSError):
            advice = JudgeAdvice(
                suggested_relation="undetermined",
                recommendation="undetermined",
                reason="Judge unavailable or invalid response.",
            )
    inputs = {
        "incoming": new_claim.model_dump(mode="json"),
        "candidates": [
            c.model_dump(mode="json") for c in sorted(existing_claims, key=lambda c: c.claim_id)
        ],
        "predicate": registry[new_claim.slot.attribute].model_dump(mode="json"),
        "trust": trust.model_dump(mode="json"),
        "policy": policy.model_dump(mode="json"),
    }
    encoded = json.dumps(
        inputs, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    )
    digest = hashlib.sha256(encoded.encode("ascii")).hexdigest()
    return Ruling(
        ruling_id=f"ruling-{digest}",
        inputs_hash=digest,
        claim_id=new_claim.claim_id,
        created_at=new_claim.recorded_at,
        relation=relation.kind,
        decision=decision,
        advice=advice,
    )


def evaluate_and_record(
    store: GraphStore,
    new_claim: Assertion,
    existing_claims: Sequence[Assertion],
    registry: Mapping[str, PredicateDefinition],
    trust: Trust,
    policy: Policy,
    *,
    judge: RelationJudge | None = None,
) -> Ruling:
    ruling = build_ruling(new_claim, existing_claims, registry, trust, policy, judge=judge)
    result = store.run(
        """
        MERGE (r:Ruling {ruling_id: $id})
        ON CREATE SET r.action = $action, r.reasons = $reasons, r.policy_version = $version,
                      r.inputs_hash = $digest, r.created_at = $created, r.claim_id = $claim,
                      r.relation = $relation, r.detail = $detail
        RETURN r.detail
        """,
        {
            "id": ruling.ruling_id,
            "action": ruling.decision.action,
            "reasons": list(ruling.decision.reasons),
            "version": policy.version,
            "digest": ruling.inputs_hash,
            "created": ruling.created_at,
            "claim": ruling.claim_id,
            "relation": ruling.relation,
            "detail": ruling.model_dump_json(),
        },
    )
    detail = result.rows[0][0]
    if not isinstance(detail, str):
        raise ValueError("Stored ruling is missing its decision detail")
    return Ruling.model_validate_json(detail)
