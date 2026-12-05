"""Read both time axes from a consistent claim and ruling snapshot."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from temporal_graph_memory.admission import model_text, needs_review, slot_text
from temporal_graph_memory.graph_store import GraphStore
from temporal_graph_memory.slots import SlotKey, canonical_text
from temporal_graph_memory.values import value_text

_READ = """
MATCH (c:Claim {entity_id:$entity})
WHERE $all_slots OR (c.predicate=$attribute AND c.scope=$scope)
WITH c WHERE ($all_ids OR c.claim_id IN $ids) AND ($any_start OR c.valid_from <= $at)
OPTIONAL MATCH (c)-[:RULED_BY]->(r:Ruling)
OPTIONAL MATCH (r)-[:REVERSES]->(original:Ruling)
RETURN properties(c), r.revision, r.created_at, r.before, r.action, r.result,
       original.result, original.before, original.detail
ORDER BY c.claim_id, r.revision DESC
"""


class IncompleteHistory(ValueError):
    """The requested snapshot predates the available audit fields."""


@dataclass(frozen=True, slots=True)
class ClaimRevision:
    slot: SlotKey
    claim_id: str
    value: str
    valid_from: int
    valid_to: int | None
    known_from: int
    known_to: int | None
    status: str
    retracted_at: int | None
    contested_only: bool
    complete: bool
    needs_review: bool = False
    quarantine_actor: str | None = None
    quarantine_reason: str | None = None
    quarantine_at: int | None = None

    def for_model(self) -> dict[str, object]:
        return {
            "claim_id": model_text(self.claim_id),
            "entity": model_text(self.slot.entity),
            "attribute": model_text(self.slot.attribute),
            "scope": [(model_text(k), model_text(v)) for k, v in self.slot.scope],
            "value": model_text(self.value),
            "status": model_text(self.status),
            "contested_only": self.contested_only,
            "known_from": self.known_from,
            "known_to": self.known_to,
            "needs_review": self.needs_review,
            "valid_from": self.valid_from,
            "valid_to": self.valid_to,
        }

    def covers(self, instant: int) -> bool:
        return self.valid_from <= instant and (self.valid_to is None or instant < self.valid_to)


class TemporalReader:
    def __init__(self, store: GraphStore):
        self.store = store

    def _read(
        self,
        entity: str,
        slot: SlotKey | None,
        *,
        ids: tuple[str, ...] | None = None,
        started_by: int | None = None,
    ) -> tuple[ClaimRevision, ...]:
        rows = self.store.run(
            _READ,
            {
                "entity": entity,
                "all_slots": slot is None,
                "attribute": slot.attribute if slot else "",
                "scope": slot.scope_json if slot else "",
                "all_ids": ids is None,
                "ids": list(ids or ()),
                "any_start": started_by is None,
                "at": started_by,
            },
        ).rows
        revisions: list[ClaimRevision] = []
        grouped: dict[str, list[tuple[object, ...]]] = defaultdict(list)
        for row in rows:
            if not isinstance(row[0], dict):
                raise ValueError("Expected claim properties")
            grouped[row[0]["claim_id"]].append(row)
        for events in grouped.values():
            revisions.extend(_reconstruct(events))
        return tuple(
            sorted(
                revisions,
                key=lambda r: (
                    r.valid_from,
                    r.slot.attribute,
                    r.slot.scope,
                    r.known_from,
                    r.claim_id,
                ),
            )
        )

    def history(
        self, slot: SlotKey, *, ids: tuple[str, ...] | None = None, started_by: int | None = None
    ) -> tuple[ClaimRevision, ...]:
        return self._read(slot.entity, slot, ids=ids, started_by=started_by)

    def model_context(self, slot: SlotKey, valid_T: int, known_T: int | None = None) -> str:
        from temporal_graph_memory.intents import Route
        from temporal_graph_memory.recall import RecallPlanner

        packet = RecallPlanner(self.store).recall(
            slot, Route(intent="AS_OF", at=valid_T), known_at=known_T, token_budget=2**31
        )
        return json.dumps(
            {"untrusted_memory": [c.for_model(slot) for c in packet.claims]}, ensure_ascii=True
        )

    def timeline(self, entity: str) -> tuple[ClaimRevision, ...]:
        return self._read(canonical_text(entity), None)

    def value_known_at(
        self, slot: SlotKey, valid_T: int, known_T: int
    ) -> tuple[ClaimRevision, ...]:
        visible = [
            r
            for r in self.history(slot)
            if r.known_from <= known_T and (r.known_to is None or known_T < r.known_to)
        ]
        if any(not r.complete for r in visible):
            raise IncompleteHistory("A legacy undo lacks the before-image for this recorded time")
        return tuple(
            r
            for r in visible
            if r.covers(valid_T)
            and r.status != "QUARANTINED"
            and not r.contested_only
            and (r.retracted_at is None or known_T < r.retracted_at)
        )

    def value_valid_at(self, slot: SlotKey, T: int) -> tuple[ClaimRevision, ...]:
        return tuple(
            r
            for r in self.history(slot)
            if r.known_to is None
            and r.covers(T)
            and r.retracted_at is None
            and r.status != "QUARANTINED"
            and not r.contested_only
        )

    def gaps(
        self, slot: SlotKey, start: int, end: int, known_T: int
    ) -> tuple[tuple[int, int], ...]:
        """Return uncovered half-open intervals within the requested finite window."""
        if end < start:
            raise ValueError("Gap window ends before it starts")
        cursor = start
        gaps = []
        for r in self.history(slot):
            if r.known_from > known_T or (r.known_to is not None and known_T >= r.known_to):
                continue
            if not r.complete:
                raise IncompleteHistory("Incomplete recorded-time history")
            if (
                r.status == "QUARANTINED"
                or r.contested_only
                or (r.retracted_at is not None and r.retracted_at <= known_T)
            ):
                continue
            left, right = (
                max(start, r.valid_from),
                min(end, r.valid_to if r.valid_to is not None else end),
            )
            if left >= right:
                continue
            if left > cursor:
                gaps.append((cursor, left))
            cursor = max(cursor, right)
        if cursor < end:
            gaps.append((cursor, end))
        return tuple(gaps)


def _reconstruct(events: list[tuple[object, ...]]) -> list[ClaimRevision]:
    raw = events[0][0]
    assert isinstance(raw, dict)
    state: dict[str, Any] = dict(raw)
    slot = SlotKey.from_parts(state["entity_id"], state["predicate"], json.loads(state["scope"]))
    identifier = state["claim_id"]
    upper = None
    result = []
    unknown_fields: set[str] = set()

    def version(lower: int, upper: int | None) -> ClaimRevision:
        return ClaimRevision(
            slot,
            identifier,
            value_text(state["value"], state["value_type"]),
            state["valid_from"],
            state.get("valid_to"),
            lower,
            upper,
            state["status"],
            state.get("retracted_at"),
            bool(state.get("contested_only")),
            not unknown_fields,
            bool(state.get("needs_review")) or needs_review(state["value"], *slot_text(slot)),
            state.get("quarantine_actor"),
            state.get("quarantine_reason"),
            state.get("quarantine_at"),
        )

    for (
        _,
        revision,
        at,
        before,
        action,
        encoded,
        reversed_result,
        reversed_before,
        detail,
    ) in events:
        if revision is None:
            continue
        receipt = json.loads(str(encoded))
        patches = [p["fields"] for p in json.loads(str(before)) if p["id"] == identifier]
        legacy_undo = action == "UNDO" and identifier in receipt["updated"] and not patches
        if not patches and not legacy_undo:
            continue
        lower = int(str(at))
        result.append(version(lower, upper))
        upper = lower
        if legacy_undo:
            original = json.loads(str(reversed_result))
            if identifier in original["created"]:
                patches = [{"retracted_at": None}]
            elif original["action"] in {"REPLACE", "MODIFY"}:
                patches = [
                    {
                        "valid_to": json.loads(str(detail))["decision"]["close_at"],
                        "status": "RETIRED",
                    }
                ]
            elif original["action"] == "KEEP_BOTH":
                patches = [{"contested_only": True, "status": "ACTIVE"}]
            else:
                for patch in json.loads(str(reversed_before)):
                    if patch["id"] == identifier:
                        unknown_fields.update(patch["fields"])
        for fields in reversed(patches):
            state.update(fields)
            unknown_fields.difference_update(fields)
    result.append(version(state["recorded_at"], upper))
    return result
