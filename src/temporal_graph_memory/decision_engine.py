"""Deterministic rulings over an already-resolved registry and candidate snapshot."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from temporal_graph_memory.predicate_registry import PredicateDefinition
from temporal_graph_memory.slots import SlotKey

Kind = Literal["SAME", "REFINES", "SUPERSEDES", "SCOPED_COEXIST", "CONTRADICTS", "UNRELATED"]
Action = Literal["REPLACE", "MODIFY", "COEXIST", "QUARANTINE", "ASK", "NOOP"]
Score = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Tier = Annotated[int, Field(strict=True, ge=0)]
TieBreaker = Literal["effective_date", "trust_tier", "explicit_user"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Assertion(Record):
    claim_id: str = Field(min_length=1)
    slot: SlotKey
    value: str
    recorded_at: int = Field(strict=True)
    effective_from: int | None = Field(default=None, strict=True)
    valid_to: int | None = Field(default=None, strict=True)
    confidence: Score = 1.0
    evidence_type: Literal["document", "message", "explicit_user", "inference"] = "message"

    @property
    def start(self) -> int:
        return self.recorded_at if self.effective_from is None else self.effective_from

    @model_validator(mode="after")
    def valid_window(self) -> Assertion:
        if self.valid_to is not None and self.valid_to < self.start:
            raise ValueError("Validity ends before the assertion starts")
        return self


class Trust(Record):
    incoming_tier: Tier = 1
    existing_tiers: dict[str, Tier] = Field(default_factory=dict)
    confidence_cap: Score = 1.0


class CascadePolicy(Record):
    strong: Score = 0.8
    medium: Score = 0.4
    alternative_minimum: Score = 0.6
    max_depth: int = Field(default=8, ge=0)
    max_nodes: int = Field(default=256, ge=0)

    @model_validator(mode="after")
    def ordered(self) -> CascadePolicy:
        if self.medium >= self.strong:
            raise ValueError("medium must be below strong")
        return self


class Policy(Record):
    version: str = Field(min_length=1)
    minimum_confidence: Score
    minimum_replacement_confidence: Score = 0.7
    use_inferred_date_for_precedence: bool
    allow_inference_to_establish_change: bool = False
    tie_breakers: tuple[TieBreaker, ...]
    ambiguous_action: Literal["ASK", "QUARANTINE"]
    judge_enabled: bool = False
    cascade: CascadePolicy = Field(default_factory=CascadePolicy)

    @field_validator("tie_breakers")
    @classmethod
    def unique_rules(cls, rules: tuple[TieBreaker, ...]) -> tuple[TieBreaker, ...]:
        if len(set(rules)) != len(rules):
            raise ValueError("Repeated tie-breaker")
        return rules

    @classmethod
    def load(cls, path: Path) -> Policy:
        return cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


class Relation(Record):
    kind: Kind
    confidence: Score
    reasons: tuple[str, ...]
    incoming: Assertion
    targets: tuple[Assertion, ...]
    incoming_valid_to: int | None


class Decision(Record):
    action: Action
    reasons: tuple[str, ...]
    policy_version: str
    confidence: Score
    effective_from: int
    date_inferred: bool
    incoming_valid_to: int | None
    target_ids: tuple[str, ...]
    # Only accepted replacements and refinements close a predecessor.
    close_at: int | None = None
    resume_target_at: int | None = None
    question: str | None = None
    options: tuple[str, ...] = ()


def _bounds(value: str) -> tuple[Decimal, Decimal]:
    lo, sep, hi = value.partition("..")
    try:
        low, high = Decimal(lo), Decimal(hi)
    except InvalidOperation as exc:
        raise ValueError("Expected a finite numeric range low..high") from exc
    if not sep or not low.is_finite() or not high.is_finite() or low > high:
        raise ValueError("Expected an ordered finite numeric range low..high")
    return low, high


def _compare(value: str, other: str, predicate: PredicateDefinition) -> Kind:
    if predicate.refinement_comparator == "numeric-range-narrowing":
        lo, hi = _bounds(value)
        old_lo, old_hi = _bounds(other)
        if (lo, hi) == (old_lo, old_hi):
            return "SAME"
        if old_lo <= lo and hi <= old_hi:
            return "REFINES"
    if value == other:
        return "SAME"
    if (
        predicate.refinement_comparator == "version-prefix"
        and all(re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", text) for text in (value, other))
        and value.startswith(other + ".")
    ):
        return "REFINES"
    return "CONTRADICTS"


def classify(
    new_claim: Assertion,
    existing_claims: Sequence[Assertion],
    registry: Mapping[str, PredicateDefinition],
) -> Relation:
    new = new_claim
    predicate = registry[new.slot.attribute]
    if predicate.name != new.slot.attribute or set(dict(new.slot.scope)) - set(
        predicate.scope_dimensions
    ):
        raise ValueError("Slot does not match the registered predicate")
    if len({new.claim_id, *(c.claim_id for c in existing_claims)}) != len(existing_claims) + 1:
        raise ValueError("Claim IDs must be distinct within a classification snapshot")
    related = [
        c
        for c in existing_claims
        if (c.slot.entity, c.slot.attribute) == (new.slot.entity, new.slot.attribute)
    ]
    same_slot = [c for c in related if c.slot == new.slot and c.valid_to != c.start]
    active = tuple(
        sorted(
            (
                c
                for c in same_slot
                if c.start <= new.start and (c.valid_to is None or new.start < c.valid_to)
            ),
            key=lambda c: c.claim_id,
        )
    )
    ends = [new.valid_to] if new.valid_to is not None else []
    if predicate.cardinality == "single":
        ends.extend(c.start for c in same_slot if c.start > new.start)
    value = predicate.normalize_value(new.value)
    if predicate.refinement_comparator == "numeric-range-narrowing":
        _bounds(value)

    def result(
        kind: Kind, reason: str, targets: tuple[Assertion, ...] = (), confidence: float = 1.0
    ) -> Relation:
        return Relation(
            kind=kind,
            confidence=confidence,
            reasons=(reason,),
            incoming=new,
            targets=targets,
            incoming_valid_to=min(ends, default=None),
        )

    if new.valid_to == new.start:
        return result("UNRELATED", "The assertion covers an empty validity window.")
    if predicate.cardinality == "single" and len(active) > 1:
        return result(
            "CONTRADICTS", "Multiple single-slot incumbents cover the effective date.", active
        )
    comparisons = [
        (c, _compare(value, predicate.normalize_value(c.value), predicate)) for c in active
    ]
    matches = tuple(c for c, kind in comparisons if kind == "SAME")
    if matches:
        return result("SAME", "Registered normalization gives the same value.", matches)
    refinements = tuple(c for c, kind in comparisons if kind == "REFINES")
    if len(refinements) == 1:
        return result(
            "REFINES", "The registered comparator confirms a strict refinement.", refinements
        )
    if active and predicate.cardinality == "multi":
        return result("UNRELATED", "The predicate admits independent values.")
    if active:
        if (
            new.effective_from is not None
            and new.start > active[0].start
            and new.evidence_type != "inference"
        ):
            return result(
                "SUPERSEDES", "A different value has a later explicit effective date.", active, 0.95
            )
        reason = f"Incompatible single-slot value asserted by {new.evidence_type} evidence."
        return result("CONTRADICTS", reason, active)
    if any(c.slot != new.slot for c in related):
        return result("SCOPED_COEXIST", "Other scopes occupy independent slots.")
    return result("UNRELATED", "No accepted value occupies this slot at the effective date.")


def decide(relation: Relation, trust: Trust, policy: Policy) -> Decision:
    new = relation.incoming
    reasons = list(relation.reasons)
    if new.effective_from is None:
        reasons.append("Recorded time supplies the missing effective date.")
    confidence = min(new.confidence, trust.confidence_cap, relation.confidence)

    def outcome(action: Action, reason: str) -> Decision:
        changing = action in {"MODIFY", "REPLACE"}
        ends = [relation.incoming_valid_to]
        if changing:
            ends.extend(c.valid_to for c in relation.targets)
        end = min((end for end in ends if end is not None), default=None)
        resume = None
        if changing and end is not None:
            old_end = relation.targets[0].valid_to
            if old_end is None or end < old_end:
                resume = end
        return Decision(
            action=action,
            reasons=(*reasons, reason),
            policy_version=policy.version,
            confidence=confidence,
            effective_from=new.start,
            date_inferred=new.effective_from is None,
            incoming_valid_to=end,
            resume_target_at=resume,
            target_ids=tuple(c.claim_id for c in relation.targets),
            close_at=new.start if changing else None,
            question=(
                f"Which assertion should apply to {new.slot.entity} / {new.slot.attribute} "
                f"in {new.slot.scope_json} at {new.start}?"
            )
            if action == "ASK"
            else None,
            options=("keep_new", "keep_old", "keep_both") if action == "ASK" else (),
        )

    if confidence < policy.minimum_confidence:
        return outcome("QUARANTINE", "Capped confidence falls below the admission threshold.")
    if relation.kind == "SAME" or new.valid_to == new.start:
        return outcome("NOOP", "Retain the existing timeline.")
    if relation.kind == "REFINES":
        return outcome("MODIFY", "Link the more specific assertion to its predecessor.")
    if relation.kind in {"SCOPED_COEXIST", "UNRELATED"}:
        return outcome("COEXIST", "Admit the value within its scope and interval.")
    if len(relation.targets) == 1:
        old = relation.targets[0]
        for rule in policy.tie_breakers:
            if rule == "effective_date":
                if (
                    new.evidence_type == "inference"
                    and not policy.allow_inference_to_establish_change
                ):
                    continue
                if (
                    new.effective_from is None or old.effective_from is None
                ) and not policy.use_inferred_date_for_precedence:
                    continue
                incoming, incumbent = new.start, old.start
            elif rule == "trust_tier":
                incoming, incumbent = trust.incoming_tier, trust.existing_tiers.get(old.claim_id, 1)
            else:
                incoming = int(new.evidence_type == "explicit_user")
                incumbent = int(old.evidence_type == "explicit_user")
            if incoming != incumbent:
                if incoming > incumbent and confidence < policy.minimum_replacement_confidence:
                    return outcome(
                        "QUARANTINE", "Capped confidence is too low to replace the incumbent."
                    )
                return outcome(
                    "REPLACE" if incoming > incumbent else "QUARANTINE",
                    f"Precedence decided by {rule}.",
                )
    return outcome(policy.ambiguous_action, "Policy cannot select a unique winner.")
