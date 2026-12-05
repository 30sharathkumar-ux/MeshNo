import json
from unittest.mock import Mock

import pytest

from temporal_graph_memory.graph_store import QueryResult
from temporal_graph_memory.slots import SlotKey
from temporal_graph_memory.temporal import IncompleteHistory, TemporalReader

SLOT = SlotKey.from_parts("fixture", "owner")
CLAIM = dict(
    claim_id="id",
    entity_id="fixture",
    predicate="owner",
    scope="{}",
    value='"ops"',
    value_type="string",
    status="ACTIVE",
    recorded_at=5,
    valid_from=5,
)


def reader(rows):
    store = Mock()
    store.run.return_value = QueryResult(rows=tuple(rows))
    return TemporalReader(store)


@pytest.mark.parametrize(
    "action,created,expected",
    [
        ("COEXIST", ["id"], ("ACTIVE", None, False)),
        ("REPLACE", [], ("RETIRED", 12, False)),
        ("MODIFY", [], ("RETIRED", 12, False)),
        ("KEEP_BOTH", [], ("ACTIVE", None, True)),
    ],
)
def test_legacy_undo_reconstructs_known_fields(action, created, expected):
    r = reader(
        [
            (
                CLAIM,
                2,
                20,
                "[]",
                "UNDO",
                '{"updated":["id"]}',
                json.dumps(dict(action=action, created=created)),
                "[]",
                '{"decision":{"close_at":12}}',
            )
        ]
    )
    before, after = r.history(SLOT)
    assert (before.status, before.valid_to, before.contested_only) == expected
    assert before.known_to == after.known_from == 20
    assert before.for_model()["value"] == "ops"


def test_unknown_legacy_fields_fail_closed():
    r = reader(
        [
            (
                CLAIM,
                2,
                20,
                "[]",
                "UNDO",
                '{"updated":["id"]}',
                '{"action":"RELEASE","created":[]}',
                '[{"id":"other","fields":{}},{"id":"id","fields":{"status":"QUARANTINED"}}]',
                None,
            )
        ]
    )
    with pytest.raises(IncompleteHistory):
        r.value_known_at(SLOT, 10, 10)
    with pytest.raises(IncompleteHistory):
        r.gaps(SLOT, 5, 15, 10)


def test_legacy_unruled_claim_and_invalid_rows():
    r = reader([({**CLAIM, "status": "QUARANTINED"}, *([None] * 8))])
    assert r.gaps(SLOT, 2, 12, 10) == ((2, 12),)
    with pytest.raises(ValueError, match="ends before"):
        r.gaps(SLOT, 12, 2, 10)
    with pytest.raises(ValueError, match="Expected claim properties"):
        reader([(None,)]).history(SLOT)
