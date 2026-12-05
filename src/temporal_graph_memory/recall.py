"""Intent-routed packets with mandatory dispute disclosure."""

from __future__ import annotations

import json
from collections.abc import Callable
from time import time_ns
from typing import Literal

from pydantic import model_validator

from temporal_graph_memory.admission import model_text
from temporal_graph_memory.decision_engine import Record
from temporal_graph_memory.graph_store import GraphStore
from temporal_graph_memory.intents import IntentClassifier, Route, route
from temporal_graph_memory.slots import SlotKey
from temporal_graph_memory.temporal import IncompleteHistory, TemporalReader

_EPOCH = "MATCH (s:SchemaVersion {version:1}) RETURN coalesce(s.write_epoch,0)"
_SOURCES = """
MATCH (c:Claim {entity_id:$entity,predicate:$attribute,scope:$scope})
WHERE c.claim_id IN $ids
OPTIONAL MATCH (c)-[:ASSERTED_BY]->(a:Agent)
OPTIONAL MATCH (c)-[:DERIVED_FROM]->(e:Evidence)
RETURN c.claim_id,collect(DISTINCT a.agent_id),collect(DISTINCT e.source_id)
"""
_RULING_SOURCES = """
MATCH (c:Claim {entity_id:$entity,predicate:$attribute,scope:$scope})-[:RULED_BY]->(r:Ruling)
WHERE c.claim_id IN $ids AND (r.claim_id=c.claim_id OR r.action='NOOP')
  AND ($latest OR r.created_at <= $known)
OPTIONAL MATCH (undo:Ruling)-[:REVERSES]->(r)
WITH c,r,undo WHERE undo IS NULL OR (NOT $latest AND undo.created_at > $known)
MATCH (r)-[:ASSERTED_BY]->(a:Agent), (r)-[:DERIVED_FROM]->(e:Evidence)
RETURN DISTINCT c.claim_id,a.agent_id,e.source_id
"""
_DISPUTES = """
MATCH (c:Claim {entity_id:$entity,predicate:$attribute,scope:$scope})-[e:CONFLICTS_WITH]->(b:Claim)
RETURN c.claim_id,b.claim_id,e.conflict_id,e.status
"""
_AUDIT = """
MATCH (r:Ruling {entity:$entity,attribute:$attribute,scope:$scope})
WHERE $latest OR r.created_at <= $known
OPTIONAL MATCH (r)-[:REVERSES]->(p:Ruling)
RETURN r.ruling_id,r.action,r.created_at,r.policy_version,r.reasons,r.resolves,
       p.ruling_id,p.action,p.resolves,r.result,r.revision
ORDER BY r.created_at,r.revision,r.ruling_id
"""


class Summary(Record):
    id: str
    action: str
    time: int
    policy: str
    reasons: tuple[str, ...]


class PacketClaim(Record):
    claim_id: str
    label: Literal["CURRENT", "HISTORICAL", "CONTESTED", "STALE", "QUARANTINED-hidden"]
    value: str | None
    valid_from: int
    valid_to: int | None
    agents: tuple[str, ...]
    sources: tuple[str, ...]
    support: tuple[tuple[str, str], ...] = ()
    ruling: Summary | None
    status: str
    needs_review: bool
    known_from: int
    known_to: int | None
    contested_only: bool

    def for_model(self, slot: SlotKey) -> dict[str, object]:
        return {
            "claim_id": model_text(self.claim_id),
            "label": self.label,
            "entity": model_text(slot.entity),
            "attribute": model_text(slot.attribute),
            "scope": [(model_text(k), model_text(v)) for k, v in slot.scope],
            "value": model_text(self.value) if self.value is not None else None,
            "valid_from": self.valid_from,
            "valid_to": self.valid_to,
            "known_from": self.known_from,
            "known_to": self.known_to,
            "needs_review": self.needs_review,
            "status": model_text(self.status),
            "contested_only": self.contested_only,
            "agents": [model_text(a) for a in self.agents],
            "sources": [model_text(s) for s in self.sources],
            "ruling": model_text(self.ruling.action) if self.ruling else None,
        }


class ContextPacket(Record):
    intent: Route
    slot: SlotKey
    valid_at: int
    known_at: int | None
    claims: tuple[PacketClaim, ...]
    contested_ids: tuple[str, ...]
    chain: tuple[Summary, ...]
    text: str
    truncated: bool

    @model_validator(mode="after")
    def check_disclosures(self) -> ContextPacket:
        if set(self.contested_ids) != {c.claim_id for c in self.claims if c.label == "CONTESTED"}:
            raise ValueError("Missing or inconsistent CONTESTED claim disclosure")
        rendered = [
            line.removeprefix("CONTESTED ").partition(" ")[0]
            for line in self.text.splitlines()
            if line.startswith("CONTESTED ")
        ]
        expected = sorted(model_text(cid) for cid in self.contested_ids)
        if sorted(rendered) != expected:
            raise ValueError("Missing or inconsistent rendered CONTESTED disclosure")
        return self


class BudgetTooSmall(ValueError):
    def __init__(self, required: int, disclosures: tuple[str, ...]):
        self.required = required
        self.contested_ids = disclosures
        super().__init__(f"Mandatory disclosures need a budget of at least {required}")


def _render(
    claims: list[PacketClaim], chain: list[Summary], budget: int, count: Callable[[str], int]
) -> tuple[str, bool]:
    if budget < 0:
        raise ValueError("Negative token budget")

    def signature(c: PacketClaim) -> str:
        return f"{c.label} {model_text(c.claim_id)}"

    def line(c: PacketClaim) -> str:
        agents = ",".join(model_text(a) for a in c.agents)
        sources = ",".join(model_text(s) for s in c.sources)
        action = model_text(c.ruling.action) if c.ruling else "unknown"
        value = model_text(c.value) if c.value is not None else "[hidden]"
        valid_to = c.valid_to if c.valid_to is not None else "open"
        return (
            f"{signature(c)} {value} [{c.valid_from},{valid_to}) "
            f"agent={agents} source={sources} ruling={action}"
        )

    mandatory = [c for c in claims if c.label == "CONTESTED"]
    lines = [signature(c) for c in mandatory]
    required = count("\n".join(lines))
    if required > budget:
        raise BudgetTooSmall(required, tuple(c.claim_id for c in mandatory))
    truncated = False
    for i, c in enumerate(mandatory):
        proposed = lines.copy()
        proposed[i] = line(c)
        if count("\n".join(proposed)) <= budget:
            lines = proposed
        else:
            truncated = True
    # Preserve chronological order among the explanation rows that fit.
    extras = [
        f"RULING {r.time} {model_text(r.id)} {model_text(r.action)} policy={model_text(r.policy)}"
        for r in chain
    ]
    extras.extend(line(c) for c in claims if c.label != "CONTESTED")
    for extra in extras:
        if count("\n".join([*lines, extra])) <= budget:
            lines.append(extra)
        else:
            truncated = True
    return "\n".join(lines), truncated


class RecallPlanner:
    def __init__(
        self,
        store: GraphStore,
        *,
        clock: Callable[[], int] = lambda: time_ns() // 1_000_000,
        classifier: IntentClassifier | None = None,
        count_tokens: Callable[[str], int] = lambda s: len(s.encode("utf-8")),
    ):
        self.store = store
        self.reader = TemporalReader(store)
        self.clock = clock
        self.classifier = classifier
        self.count_tokens = count_tokens

    def recall(
        self,
        slot: SlotKey,
        question: str | Route,
        *,
        known_at: int | None = None,
        token_budget: int = 4096,
    ) -> ContextPacket:
        now = self.clock()
        intent = question if isinstance(question, Route) else route(question, now, self.classifier)
        at = intent.at if intent.at is not None else now
        params = {
            "entity": slot.entity,
            "attribute": slot.attribute,
            "scope": slot.scope_json,
            "known": known_at,
            "latest": known_at is None,
        }
        for _ in range(4):
            epoch = self.store.run(_EPOCH, {}).rows
            disputes = self.store.run(_DISPUTES, params).rows
            ids = (
                tuple(sorted({str(x) for edge in disputes for x in edge[:2]}))
                if intent.intent == "CONFLICTS"
                else None
            )
            history = self.reader.history(
                slot, ids=ids, started_by=at if intent.intent in {"NOW", "AS_OF"} else None
            )
            audit = self.store.run(_AUDIT, params).rows
            source_params = {**params, "ids": sorted({c.claim_id for c in history})}
            sources = self.store.run(_SOURCES, source_params).rows
            ruling_sources = self.store.run(_RULING_SOURCES, source_params).rows
            if self.store.run(_EPOCH, {}).rows == epoch:
                break
        else:
            raise RuntimeError("Recall snapshot changed repeatedly; retry the read")
        visible = {
            c.claim_id: c
            for c in history
            if (
                c.known_to is None
                if known_at is None
                else c.known_from <= known_at and (c.known_to is None or known_at < c.known_to)
            )
        }
        if any(not c.complete for c in visible.values()):
            raise IncompleteHistory("Incomplete recorded-time snapshot")
        provenance = {
            str(cid): (tuple(sorted(map(str, agents))), tuple(sorted(map(str, docs))))
            for cid, agents, docs in sources
            if isinstance(agents, list) and isinstance(docs, list)
        }
        support: dict[str, set[tuple[str, str]]] = {}
        for claim_id, agent, source in ruling_sources:
            support.setdefault(str(claim_id), set()).add((str(agent), str(source)))
        chain = []
        last: dict[str, Summary] = {}
        states: dict[str, str] = {}
        for (
            rid,
            action,
            stamp,
            version,
            reasons,
            resolves,
            parent,
            parent_action,
            parent_resolves,
            receipt_json,
            _rev,
        ) in audit:
            summary = Summary(
                id=str(rid),
                action=str(action),
                time=int(str(stamp)),
                policy=str(version),
                reasons=tuple(map(str, reasons)) if isinstance(reasons, list) else (),
            )
            chain.append(summary)
            # RULED_BY also links incumbents consulted while rejecting another claim.
            # Only attribute a ruling to its subject and the claims it actually changed.
            if isinstance(receipt_json, str):
                receipt = json.loads(receipt_json)
                affected = [*receipt["created"], *receipt["updated"]]
                if receipt.get("claim_id"):
                    affected.append(receipt["claim_id"])
                last.update({cid: summary for cid in affected})
            if action == "ASK":
                states[str(rid)] = "OPEN"
            elif resolves:
                states[str(resolves)] = str(action)
            elif action == "UNDO" and parent_action == "ASK":
                states[str(parent)] = "UNDONE"
            elif action == "UNDO" and parent_resolves:
                states[str(parent_resolves)] = "OPEN"
        required: set[str] = set()
        whole_history = intent.intent in {"WHY_CHANGED", "CONFLICTS"} and intent.at is None
        for challenger, incumbent, conflict_id, current in disputes:
            a, b = str(challenger), str(incumbent)
            state = (
                states.get(str(conflict_id)) if conflict_id and known_at is not None else current
            )
            if conflict_id is None:
                state = current
            if state not in {"OPEN", "KEEP_BOTH"} or a not in visible or b not in visible:
                continue
            if whole_history or all(
                c.covers(at)
                and (c.retracted_at is None or known_at is not None and known_at < c.retracted_at)
                for c in (visible[a], visible[b])
            ):
                required.update((a, b))
        claims = []
        for cid, c in visible.items():
            retracted = c.retracted_at is not None and (
                known_at is None or c.retracted_at <= known_at
            )
            label: Literal["CURRENT", "HISTORICAL", "CONTESTED", "STALE", "QUARANTINED-hidden"]
            if cid in required:
                label = "CONTESTED"
            elif intent.intent == "CONFLICTS":
                continue
            elif intent.intent != "WHY_CHANGED" and (
                retracted or not c.covers(at) or c.status == "QUARANTINED" or c.contested_only
            ):
                continue
            elif c.status == "QUARANTINED":
                label = "QUARANTINED-hidden"
            elif c.status in {"STALE", "NEEDS_RECOMPUTE", "UNCERTAIN"}:
                label = "STALE"
            elif retracted or not c.covers(now) or intent.intent == "AS_OF" and at < now:
                label = "HISTORICAL"
            else:
                label = "CURRENT"
            agents, docs = provenance.get(cid, ((), ()))
            pairs = tuple(sorted(support.get(cid, set())))
            claims.append(
                PacketClaim(
                    claim_id=cid,
                    label=label,
                    value=None if c.status == "QUARANTINED" else c.value,
                    valid_from=c.valid_from,
                    valid_to=c.valid_to,
                    agents=tuple(sorted(set(agents).union(a for a, _ in pairs))),
                    sources=tuple(sorted(set(docs).union(s for _, s in pairs))),
                    support=pairs,
                    ruling=last.get(cid),
                    status=c.status,
                    needs_review=c.needs_review,
                    known_from=c.known_from,
                    known_to=c.known_to,
                    contested_only=c.contested_only,
                )
            )
        claims.sort(key=lambda c: (c.label != "CONTESTED", c.valid_from, c.claim_id))
        explanation = chain if intent.intent == "WHY_CHANGED" else []
        text, truncated = _render(claims, explanation, token_budget, self.count_tokens)
        return ContextPacket(
            intent=intent,
            slot=slot,
            valid_at=at,
            known_at=known_at,
            claims=tuple(claims),
            contested_ids=tuple(sorted(required)),
            chain=tuple(explanation),
            text=text,
            truncated=truncated,
        )
