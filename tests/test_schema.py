from dataclasses import replace

import pytest

from temporal_graph_memory.schema import (
    ClaimRecord,
    SchemaInvariantError,
    validate_claim,
    validate_dependency_strength,
    validate_slot_window,
)


def claim_record(
    claim_id: str,
    *,
    valid_from: int = 100,
    valid_to: int | None = None,
    status: str = "ACTIVE",
    predicate: str = "software_version",
    evidence_ids: tuple[str, ...] = ("evidence-1",),
    agent_ids: tuple[str, ...] = ("agent-1",),
    retracted_at: int | None = None,
) -> ClaimRecord:
    return ClaimRecord(
        claim_id=claim_id,
        entity_id="service-1",
        predicate=predicate,
        scope="{}",
        valid_from=valid_from,
        valid_to=valid_to,
        recorded_at=150,
        retracted_at=retracted_at,
        status=status,
        confidence=0.8,
        trust_cap=0.9,
        value="3.12",
        value_type="string",
        evidence_ids=evidence_ids,
        agent_ids=agent_ids,
    )


def test_validate_claim_requires_evidence_and_agent() -> None:
    with pytest.raises(SchemaInvariantError, match="Evidence"):
        validate_claim(claim_record("claim-1", evidence_ids=()))
    with pytest.raises(SchemaInvariantError, match="Agent"):
        validate_claim(claim_record("claim-1", agent_ids=()))


def test_validate_claim_rejects_reversed_window_and_invalid_confidence() -> None:
    with pytest.raises(SchemaInvariantError, match="valid_to"):
        validate_claim(claim_record("claim-1", valid_from=200, valid_to=100))
    with pytest.raises(SchemaInvariantError, match="confidence"):
        validate_claim(replace(claim_record("claim-1"), confidence=1.5))


def test_single_valued_slot_rejects_overlap_but_allows_adjacent_windows() -> None:
    existing = [claim_record("old", valid_from=100, valid_to=200, status="RETIRED")]

    validate_slot_window(claim_record("new", valid_from=200), existing, "single")
    with pytest.raises(SchemaInvariantError, match="overlaps"):
        validate_slot_window(claim_record("overlap", valid_from=199), existing, "single")


def test_multi_quarantined_and_retracted_claims_do_not_occupy_slot() -> None:
    existing = [
        claim_record("quarantined", status="QUARANTINED"),
        claim_record("retracted", retracted_at=160),
    ]

    validate_slot_window(claim_record("new"), existing, "single")
    validate_slot_window(claim_record("multi"), existing, "multi")


@pytest.mark.parametrize("strength", [0.0, 0.5, 1.0])
def test_dependency_strength_accepts_unit_interval(strength: float) -> None:
    validate_dependency_strength(strength)


@pytest.mark.parametrize("strength", [-0.01, 1.01])
def test_dependency_strength_rejects_out_of_range_values(strength: float) -> None:
    with pytest.raises(SchemaInvariantError, match="strength"):
        validate_dependency_strength(strength)
