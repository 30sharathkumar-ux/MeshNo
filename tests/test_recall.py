import json
from itertools import count
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import UUID

import pytest
from pydantic import ValidationError

from temporal_graph_memory.decision_engine import Policy
from temporal_graph_memory.intents import Route, route
from temporal_graph_memory.recall import BudgetTooSmall, ContextPacket, RecallPlanner
from temporal_graph_memory.slots import SlotKey
from temporal_graph_memory.writes import ClaimWriter, IngestRequest

ROOT = Path(__file__).resolve().parents[1]
DAY = 86_400_000
SLOT = SlotKey.from_parts("billing", "db_engine", {"env": "prod"})
QUESTIONS = {
    "NOW": "What database do we use now?",
    "AS_OF": "What database did we use on 1970-01-02?",
    "WHY_CHANGED": "What changed?",
    "CONFLICTS": "Show disputes",
}


@pytest.fixture(scope="module")
def scenario(store):
    ticks = iter([DAY, 2 * DAY, 3 * DAY, 4 * DAY])
    writer = ClaimWriter(store, Policy.load(ROOT / "settings/rulings.yaml"), clock=ticks.__next__)
    sequence = count(1)
    with patch("temporal_graph_memory.writes.uuid4", side_effect=lambda: UUID(int=next(sequence))):
        for value, start, end, confidence, action in [
            ("sqlite", DAY, None, 1, "COEXIST"),
            ("postgres", 2 * DAY, None, 1, "REPLACE"),
            ("mysql", 2 * DAY, 6 * DAY, 1, "ASK"),
            ("oracle", 3 * DAY, None, 0.1, "QUARANTINE"),
        ]:
            result = writer.ingest_claim(
                IngestRequest(
                    entity=SLOT.entity,
                    attribute=SLOT.attribute,
                    scope=dict(SLOT.scope),
                    value=value,
                    effective_from=start,
                    valid_to=end,
                    confidence=confidence,
                    source_kind="document",
                    source_id=f"{value}-manifest",
                    agent_id=f"{value}-reader",
                    idempotency_key=value,
                )
            )
            assert result.action == action
    return RecallPlanner(store, clock=lambda: 5 * DAY)


@pytest.mark.integration
@pytest.mark.parametrize("intent", QUESTIONS)
def test_seeded_packet_matches_golden(scenario, intent):
    packet = scenario.recall(SLOT, QUESTIONS[intent])
    expected = ROOT / "tests" / "golden" / "recall" / f"{intent.lower()}.json"
    assert packet.model_dump(mode="json") == json.loads(expected.read_text(encoding="utf-8"))


@pytest.mark.integration
def test_now_requires_both_sides_even_without_a_conflict_question(scenario):
    packet = scenario.recall(SLOT, QUESTIONS["NOW"])
    assert {c.sources for c in packet.claims if c.label == "CONTESTED"} == {
        ("mysql-manifest",),
        ("postgres-manifest",),
    }
    fields = packet.model_dump()
    with pytest.raises(ValidationError, match="CONTESTED"):
        ContextPacket.model_validate({**fields, "claims": packet.claims[1:]})
    with pytest.raises(ValidationError, match="rendered CONTESTED"):
        ContextPacket.model_validate({**fields, "text": packet.text.split("\n", 1)[1]})


@pytest.mark.integration
def test_budget_reserves_each_contested_label_before_other_content(scenario):
    packet = scenario.recall(SLOT, QUESTIONS["WHY_CHANGED"])
    minimum = "\n".join(f"CONTESTED {cid}" for cid in packet.contested_ids)
    budget = len(minimum.encode())
    for _ in range(2):
        shortened = scenario.recall(SLOT, QUESTIONS["WHY_CHANGED"], token_budget=budget)
        assert shortened.truncated and shortened.text == minimum
        assert shortened.claims == packet.claims and shortened.chain == packet.chain
    with pytest.raises(BudgetTooSmall) as exc:
        scenario.recall(SLOT, QUESTIONS["WHY_CHANGED"], token_budget=budget - 1)
    assert exc.value.required == budget
    assert exc.value.contested_ids == packet.contested_ids


@pytest.mark.integration
def test_dispute_only_applies_during_shared_validity_and_after_recording(scenario):
    after_expiry = scenario.recall(SLOT, Route(intent="AS_OF", at=6 * DAY))
    assert after_expiry.contested_ids == ()
    assert [c.value for c in after_expiry.claims] == ["postgres"]
    before_report = scenario.recall(SLOT, "now", known_at=2 * DAY)
    assert before_report.contested_ids == ()
    assert [c.value for c in before_report.claims] == ["postgres"]


def test_router_prefers_rules_then_optional_classifier():
    classifier = Mock()
    classifier.classify.return_value = '{"intent":"CONFLICTS"}'
    assert route("yesterday", 5 * DAY, classifier) == Route(intent="AS_OF", at=4 * DAY)
    assert route("current database", 5 * DAY, classifier) == Route(intent="NOW")
    classifier.classify.assert_not_called()
    assert route("Anything unusual?", 5 * DAY) == Route(intent="NOW")
    assert route("Anything unusual?", 5 * DAY, classifier) == Route(intent="CONFLICTS")
    classifier.classify.return_value = '{"intent":"NOW","at":1}'
    assert route("Anything unusual?", 5 * DAY, classifier) == Route(intent="NOW")
