"""Transactional claim ingestion and human review over one canonical slot."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from time import time_ns
from typing import Any, Literal
from uuid import uuid4

from pydantic import Field, ValidationError, field_validator
from redis.exceptions import ResponseError

from temporal_graph_memory import write_queries as queries
from temporal_graph_memory.admission import TrustSettings, graph_score, needs_review, slot_text
from temporal_graph_memory.cascade import CascadeReport, plan_cascade
from temporal_graph_memory.decision_engine import Assertion, Policy, Record, Score, Tier, Trust
from temporal_graph_memory.graph_store import GraphStore
from temporal_graph_memory.predicate_registry import PredicateDefinition, PredicateRegistry
from temporal_graph_memory.rulings import RelationJudge, build_ruling
from temporal_graph_memory.schema import validate_dependency_strength
from temporal_graph_memory.slots import SlotKey
from temporal_graph_memory.values import encode_value, value_text

Properties = dict[str, Any]
Choice = Literal["keep_new", "keep_old", "keep_both"]


class WriteError(Exception):
    """Base class for write-service errors."""


class InvalidWrite(WriteError, ValueError):
    pass


class KeyReuse(WriteError):
    pass


class WriteContention(WriteError):
    pass


class CommitRejected(WriteError):
    """The graph rejected the atomic plan. The underlying database error is chained."""


class MissingRecord(WriteError):
    pass


class ReviewUnavailable(WriteError):
    pass


class IngestRequest(Record):
    corrects_claim_id: str | None = Field(default=None, min_length=1)
    idempotency_key: str
    entity: str
    attribute: str
    scope: dict[str, str] = Field(default_factory=dict)
    value: str = Field(max_length=2048)
    source_kind: Literal["message", "document"]
    source_id: str
    agent_id: str
    content_ref: str | None = None
    evidence_type: Literal["message", "document", "explicit_user", "inference"] | None = None
    effective_from: int | None = Field(default=None, strict=True, ge=-(2**63), lt=2**63)
    valid_to: int | None = Field(default=None, strict=True, ge=-(2**63), lt=2**63)
    confidence: Score = 1.0
    trust_tier: Tier = 1
    trust_cap: Score = 1.0

    @field_validator("idempotency_key", "entity", "attribute", "value", "source_id", "agent_id")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Expected nonblank text")
        return value


class WriteResult(Record):
    ruling_id: str
    action: str
    revision: int
    claim_id: str | None
    created: tuple[str, ...]
    updated: tuple[str, ...]
    reasons: tuple[str, ...]
    conflict_id: str | None = None
    question: str | None = None
    options: tuple[str, ...] = ()


def _digest(value: object) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def _slot_id(slot: SlotKey) -> str:
    return _digest([slot.entity, slot.attribute, slot.scope])


@dataclass
class Mutation:
    claims: list[Properties] = field(default_factory=list)
    sources: list[Properties] = field(default_factory=list)
    tails: list[Properties] = field(default_factory=list)
    links: list[Properties] = field(default_factory=list)
    patches: list[Properties] = field(default_factory=list)
    before: list[Properties] = field(default_factory=list)
    disputes: list[Properties] = field(default_factory=list)
    prior_disputes: list[Properties] = field(default_factory=list)
    references: list[str] = field(default_factory=list)

    def change(self, claim: Properties, **fields: object) -> None:
        self.patches.append({"id": claim["claim_id"], "fields": fields})
        self.before.append({"id": claim["claim_id"], "fields": {k: claim.get(k) for k in fields}})

    def retire(self, claim: Properties, start: int, resume: int | None) -> None:
        if resume is not None:
            self.tails.append({"id": uuid4().hex, "source": claim["claim_id"], "start": resume})
        self.change(claim, status="RETIRED", valid_to=start)

    def dispute(self, identifier: str, old: str, new: str) -> None:
        self.disputes.append({"id": identifier, "status": new})
        self.prior_disputes.append({"id": identifier, "status": old})

    @property
    def created(self) -> tuple[str, ...]:
        return tuple(c["claim_id"] for c in self.claims) + tuple(t["id"] for t in self.tails)


def _assertion(row: Properties, slot: SlotKey) -> Assertion:
    return Assertion(
        claim_id=row["claim_id"],
        slot=slot,
        value=value_text(row["value"], row["value_type"]),
        effective_from=None if row.get("date_inferred") else row["valid_from"],
        valid_to=row.get("valid_to"),
        recorded_at=row["recorded_at"],
        confidence=row["confidence"],
        evidence_type=row.get("evidence_type", "message"),
    )


class ClaimWriter:
    def __init__(
        self,
        store: GraphStore,
        policy: Policy,
        registry: PredicateRegistry | None = None,
        *,
        clock: Callable[[], int] = lambda: time_ns() // 1_000_000,
        attempts: int = 4,
        judge: RelationJudge | None = None,
        trust_settings: TrustSettings | None = None,
        actor: str = "local-operator",
    ) -> None:
        if attempts < 1:
            raise ValueError("attempts must be positive")
        self.store = store
        self.policy = policy
        self.registry = registry or PredicateRegistry(store)
        self.clock = clock
        self.attempts = attempts
        self.judge = judge
        self.trust_settings = trust_settings or TrustSettings.load()
        if not actor.strip():
            raise InvalidWrite("An audit actor is required")
        self.actor = actor

    def _head(self, slot_id: str) -> tuple[int, str, int, int]:
        rows = self.store.run(queries.HEAD, {"slot_id": slot_id}).rows
        if not rows:
            raise InvalidWrite("Apply graph migrations before writing claims")
        revision, identifier, recorded, epoch = rows[0]
        return (
            int(str(revision or 0)),
            str(identifier or ""),
            int(str(recorded)) if recorded is not None else -(2**63),
            int(str(epoch)),
        )

    def _claims(self, slot: SlotKey) -> dict[str, Properties]:
        rows = self.store.run(
            queries.CLAIMS,
            {"entity": slot.entity, "attribute": slot.attribute, "scope": slot.scope_json},
        ).rows
        return {row[0]["claim_id"]: row[0] for row in rows if isinstance(row[0], dict)}

    def _receipt(self, key: str, fingerprint: str) -> WriteResult | None:
        rows = self.store.run(
            "MATCH (r:Ruling {request_key:$key}) RETURN r.payload_hash,r.result", {"key": key}
        ).rows
        if not rows:
            return None
        if rows[0][0] != fingerprint:
            raise KeyReuse("This idempotency key belongs to a different request")
        return WriteResult.model_validate_json(str(rows[0][1]))

    def _write(
        self,
        *,
        slot: SlotKey,
        definition: PredicateDefinition,
        snapshot: Properties | None,
        head: tuple[int, str, int, int],
        mutation: Mutation,
        result: WriteResult,
        metadata: Properties,
        request: str,
        fingerprint: str,
        now: int,
        reverses: str | None = None,
        restored_head: str = "",
    ) -> WriteResult:
        slot_id = _slot_id(slot)
        roots = [
            p["id"]
            for p in mutation.patches
            if p["fields"].get("status") in {"RETIRED", "QUARANTINED"}
        ]
        roots.extend(c["claim_id"] for c in mutation.claims if c["status"] == "QUARANTINED")
        correction = metadata.get("correction_target")
        if result.action == "CORRECT" and correction:
            roots.append(correction)
        branches: list[Properties] = []
        if roots:
            dates = [
                p["fields"]["valid_to"]
                for p in mutation.patches
                if p["fields"].get("status") == "RETIRED"
                and p["fields"].get("valid_to") is not None
            ]
            report = plan_cascade(
                self.store, result.ruling_id, roots, min(dates, default=now), self.policy.cascade
            )
            metadata["cascade_report"] = report.model_dump_json()
            changes = {
                entry.claim_id: (entry.previous, entry.current)
                for entry in report.entries
                if entry.previous != entry.current
            }
            branches = self._cascade_branches(slot, result.ruling_id, changes, mutation, now)
        if reverses:
            branches.extend(self._reverse_branches(reverses, result.ruling_id, now))
        result = result.model_copy(update={"updated": tuple(p["id"] for p in mutation.patches)})
        turn = f"{slot_id}/{result.revision}"
        fields = {
            "actor": self.actor,
            **metadata,
            "ruling_id": result.ruling_id,
            "slot_id": slot_id,
            "entity": slot.entity,
            "attribute": slot.attribute,
            "scope": slot.scope_json,
            "revision": result.revision,
            "parent_head": head[1],
            "logical_head": restored_head if reverses else result.ruling_id,
            "claim_id": result.claim_id,
            "action": result.action,
            "reasons": list(result.reasons),
            "policy_version": self.policy.version,
            "created_at": now,
            "result": result.model_dump_json(),
            "payload_hash": fingerprint,
            "before": json.dumps(mutation.before),
            "prior_disputes": json.dumps(mutation.prior_disputes),
        }
        params = {
            "epoch": head[3],
            "guard_epoch": bool(roots or branches or result.action == "CLEAR_DEPENDENCY"),
            "branches": branches,
            "branch_count": sum(len(b["ids"]) for b in branches),
            "ruling": fields,
            "turn": turn,
            "attribute": slot.attribute,
            "request": request,
            "no_predicate": snapshot is None,
            "snapshot": snapshot or {},
            "definition": definition.graph_properties(),
            "claims": mutation.claims,
            "sources": mutation.sources,
            "tails": mutation.tails,
            "patches": mutation.patches,
            "disputes": mutation.disputes,
            "links": mutation.links,
            "patch_ids": list(result.updated),
            "changed_ids": [*result.created, *result.updated],
            "affected": sorted(set((*result.created, *result.updated, *mutation.references))),
            "dispute_ids": [d["id"] for d in mutation.disputes],
            "reversals": [reverses] if reverses else [],
        }
        try:
            committed = self.store.run(queries.COMMIT, params)
        except ResponseError as exc:
            replay = self._receipt(request, fingerprint)
            if replay:
                return replay
            if self._head(slot_id) != head:
                raise WriteContention("Slot revision changed") from None
            raise CommitRejected("The database rejected the write plan and rolled it back") from exc
        if not committed.rows:
            replay = self._receipt(request, fingerprint)
            if replay:
                return replay
            raise WriteContention("Slot revision or predicate definition changed")
        return result

    def _branch(
        self,
        slot: SlotKey,
        trigger: str,
        changes: dict[str, tuple[str, str]],
        now: int,
        reverse: Properties | None = None,
    ) -> Properties:
        slot_id = _slot_id(slot)
        head = self._head(slot_id)
        if reverse and head[1] != reverse["ruling_id"]:
            raise ReviewUnavailable("Undo later rulings in the dependent slot first")
        identifier = uuid4().hex
        receipt = WriteResult(
            ruling_id=identifier,
            action="CASCADE_UNDO" if reverse else "CASCADE",
            revision=head[0] + 1,
            claim_id=None,
            created=(),
            updated=tuple(changes),
            reasons=(f"Dependency status changed by ruling {trigger}",),
        )
        return {
            "ids": list(changes),
            "changes": [{"id": k, "status": v[1]} for k, v in changes.items()],
            "fields": {
                "ruling_id": identifier,
                "action": receipt.action,
                "reasons": list(receipt.reasons),
                "revision": receipt.revision,
                "turn_key": f"{slot_id}/{receipt.revision}",
                "slot_id": slot_id,
                "entity": slot.entity,
                "attribute": slot.attribute,
                "scope": slot.scope_json,
                "created_at": max(now, head[2]),
                "policy_version": self.policy.version,
                "parent_head": head[1],
                "logical_head": reverse["parent_head"] if reverse else identifier,
                "result": receipt.model_dump_json(),
                "inputs_hash": _digest([trigger, changes]),
                "before": json.dumps(
                    [{"id": k, "fields": {"status": v[0]}} for k, v in changes.items()]
                ),
            },
        }

    def _cascade_branches(
        self,
        primary: SlotKey,
        trigger: str,
        changes: dict[str, tuple[str, str]],
        mutation: Mutation,
        now: int,
    ) -> list[Properties]:
        groups: dict[SlotKey, dict[str, tuple[str, str]]] = {}
        rows = (
            self.store.run(
                "MATCH (c:Claim) WHERE c.claim_id IN $ids "
                "RETURN c.claim_id,c.entity_id,c.predicate,c.scope",
                {"ids": list(changes)},
            ).rows
            if changes
            else ()
        )
        for claim, entity, name, scope in rows:
            slot = SlotKey.from_parts(str(entity), str(name), json.loads(str(scope)))
            old, new = changes[str(claim)]
            if slot == primary:
                mutation.change({"claim_id": claim, "status": old}, status=new)
            else:
                groups.setdefault(slot, {})[str(claim)] = (old, new)
        return [self._branch(slot, trigger, updates, now) for slot, updates in groups.items()]

    def _reverse_branches(self, original: str, trigger: str, now: int) -> list[Properties]:
        branches = []
        rows = self.store.run(
            "MATCH (a:Ruling)-[:TRIGGERED_BY]->(:Ruling {ruling_id:$id}) RETURN properties(a)",
            {"id": original},
        ).rows
        for (audit,) in rows:
            if not isinstance(audit, dict):
                raise InvalidWrite("Invalid cascade audit record")
            slot = SlotKey.from_parts(
                audit["entity"], audit["attribute"], json.loads(audit["scope"])
            )
            before = json.loads(audit["before"])
            current = self._claims(slot)
            if any(p["id"] not in current for p in before):
                raise ReviewUnavailable("A dependent was retracted after this cascade")
            changes = {p["id"]: (current[p["id"]]["status"], p["fields"]["status"]) for p in before}
            branches.append(self._branch(slot, trigger, changes, now, audit))
        return branches

    def depends_on(self, dependent_claim: str, supporting_claim: str, strength: float) -> None:
        validate_dependency_strength(strength)
        if dependent_claim == supporting_claim:
            raise InvalidWrite("A claim cannot support itself")
        rows = self.store.run(
            """
            MATCH (d:Claim {claim_id:$dependent}), (s:Claim {claim_id:$support}),
                  (clock:SchemaVersion {version:1})
            WHERE d.retracted_at IS NULL AND s.retracted_at IS NULL AND s.status='ACTIVE'
              AND coalesce(s.contested_only,false)=false
            MERGE (d)-[e:DEPENDS_ON]->(s) SET e.strength=$weight,
                clock.write_epoch=coalesce(clock.write_epoch,0)+1 RETURN e.strength
        """,
            {"dependent": dependent_claim, "support": supporting_claim, "weight": strength},
        ).rows
        if not rows:
            raise InvalidWrite(
                "Dependency requires an existing dependent and an active supporting claim"
            )

    def run_cascade(self, ruling_id: str) -> CascadeReport:
        """Replay returns the immutable report already committed with the trigger."""
        record = self._record(ruling_id)
        if not record.get("cascade_report"):
            raise MissingRecord("This ruling did not trigger a cascade")
        return CascadeReport.model_validate_json(record["cascade_report"])

    def quarantine_claim(self, claim_id: str, reason: str) -> WriteResult:
        return self.quarantine(claim_id, reason)

    def quarantine(self, claim_id: str, reason: str) -> WriteResult:
        return self._change_health(claim_id, reason, "QUARANTINED", False)

    def release(self, claim_id: str, reason: str = "Released after review") -> WriteResult:
        return self._change_health(claim_id, reason, "RELEASE", False)

    def quarantine_list(self) -> list[Properties]:
        rows = self.store.run(
            """
            MATCH (c:Claim {status:'QUARANTINED'}) WHERE c.retracted_at IS NULL
            RETURN properties(c) ORDER BY c.recorded_at,c.claim_id
        """,
            {},
        ).rows
        return [row[0] for row in rows if isinstance(row[0], dict)]

    def clear_dependency_status(
        self, claim_id: str, reason: str, *, recomputed: bool = False
    ) -> WriteResult:
        return self._change_health(claim_id, reason, "ACTIVE", recomputed)

    def _change_health(
        self, claim_id: str, reason: str, status: str, recomputed: bool
    ) -> WriteResult:
        if not reason.strip():
            raise InvalidWrite("Supply a reason for the status change")
        rows = self.store.run(
            "MATCH (c:Claim {claim_id:$id}) RETURN c.entity_id,c.predicate,c.scope",
            {"id": claim_id},
        ).rows
        if not rows:
            raise MissingRecord("Unknown claim")
        entity, attribute, scope = rows[0]
        slot, definition, snapshot = self.registry.prepare_slot(
            str(entity), str(attribute), json.loads(str(scope))
        )
        head = self._head(_slot_id(slot))
        now = max(head[2], self.clock())
        claims = self._claims(slot)
        claim = claims.get(claim_id)
        if not claim or (status != "RELEASE" and claim["status"] == "QUARANTINED"):
            raise ReviewUnavailable("Claim is already retired, quarantined or retracted")
        if status == "ACTIVE":
            if claim["status"] not in {"STALE", "UNCERTAIN", "NEEDS_RECOMPUTE"}:
                raise ReviewUnavailable("Claim has no dependency status to clear")
            if (
                not recomputed
                and not self.store.run(
                    """
                MATCH (:Claim {claim_id:$id})-[e:DEPENDS_ON]->(s:Claim)
                WHERE e.strength >= $minimum AND s.status='ACTIVE' AND s.retracted_at IS NULL
                  AND coalesce(s.contested_only,false)=false AND s.valid_from <= $at
                  AND (s.valid_to IS NULL OR $at<s.valid_to) RETURN s.claim_id LIMIT 1
            """,
                    {"id": claim_id, "minimum": self.policy.cascade.alternative_minimum, "at": now},
                ).rows
            ):
                raise ReviewUnavailable("Recomputation or valid alternative support is required")
        plan = Mutation()
        if status == "RELEASE":
            if claim["status"] != "QUARANTINED":
                raise ReviewUnavailable("Only quarantined claims can be released")
            if self.store.run(
                "MATCH (:Claim {claim_id:$id})-[e:CONFLICTS_WITH]->() "
                "WHERE e.status IN ['OPEN','KEEP_OLD'] RETURN e.status LIMIT 1",
                {"id": claim_id},
            ).rows:
                raise ReviewUnavailable("Use conflict review to resolve this challenger")
            end = claim.get("valid_to")
            if definition.cardinality == "single" and not claim.get("contested_only"):
                for other in claims.values():
                    if (
                        other["status"] == "QUARANTINED"
                        or other.get("contested_only")
                        or other.get("valid_to") == other["valid_from"]
                    ):
                        continue
                    start = other["valid_from"]
                    if start <= claim["valid_from"] and (
                        other.get("valid_to") is None or claim["valid_from"] < other["valid_to"]
                    ):
                        raise ReviewUnavailable(
                            "An accepted value occupies the original effective date"
                        )
                    if start > claim["valid_from"] and (end is None or start < end):
                        end = start
            plan.change(
                claim,
                status=claim.get("prior_status") or "ACTIVE",
                valid_to=end,
                prior_status=None,
                quarantine_actor=None,
                quarantine_reason=None,
                quarantine_at=None,
            )
        elif status == "QUARANTINED":
            plan.change(
                claim,
                status=status,
                prior_status=claim["status"],
                quarantine_reason=reason,
                quarantine_actor=self.actor,
                quarantine_at=now,
            )
        else:
            plan.change(claim, status=status)
        identifier = uuid4().hex
        result = WriteResult(
            ruling_id=identifier,
            action={
                "QUARANTINED": "QUARANTINE",
                "RELEASE": "RELEASE",
                "ACTIVE": "CLEAR_DEPENDENCY",
            }[status],
            revision=head[0] + 1,
            claim_id=claim_id,
            created=(),
            updated=(claim_id,),
            reasons=(reason,),
        )
        return self._write(
            slot=slot,
            definition=definition,
            snapshot=snapshot,
            head=head,
            mutation=plan,
            result=result,
            metadata={
                "actor": self.actor,
                "inputs_hash": _digest([claim_id, status, reason, recomputed, head, self.actor]),
            },
            request="status/" + identifier,
            fingerprint=identifier,
            now=now,
        )

    def ingest_claim(self, request: IngestRequest) -> WriteResult:
        payload = request.model_dump(mode="json")
        if request.corrects_claim_id is None:
            del payload["corrects_claim_id"]
        fingerprint = _digest(payload)
        key = "ingest/" + request.idempotency_key
        replay = self._receipt(key, fingerprint)
        if replay:
            return replay
        now, identifier = self.clock(), uuid4().hex
        for _ in range(self.attempts):
            try:
                return self._ingest(request, fingerprint, key, now, identifier)
            except WriteContention:
                continue
        raise WriteContention("Ingest retry limit reached; retry with the same key")

    def _ingest(
        self, req: IngestRequest, fingerprint: str, key: str, now: int, identifier: str
    ) -> WriteResult:
        slot, definition, snapshot = self.registry.prepare_slot(
            req.entity, req.attribute, req.scope
        )
        head = self._head(_slot_id(slot))
        now = max(now, head[2])
        rows = self._claims(slot)
        accepted = [
            c for c in rows.values() if c["status"] != "QUARANTINED" and not c.get("contested_only")
        ]
        correction = None
        agent_tier, evidence_tier, rank, cap = self.trust_settings.assess(
            req.agent_id, req.source_kind, req.source_id
        )
        if "trust_tier" in req.model_fields_set:
            rank = min(rank, req.trust_tier)
        cap = min(cap, req.trust_cap)
        review = needs_review(
            req.value,
            *slot_text(slot),
            req.source_id,
            req.agent_id,
            req.content_ref or "",
            req.idempotency_key,
        )
        start, end = req.effective_from, req.valid_to
        if req.corrects_claim_id is not None:
            correction = rows.get(req.corrects_claim_id)
            if correction is None or correction not in accepted:
                replay = self._receipt(key, fingerprint)
                if replay:
                    return replay
                raise InvalidWrite("Correction requires an accepted target in this slot")
            if (start is not None and start != correction["valid_from"]) or (
                end is not None and end != correction.get("valid_to")
            ):
                raise InvalidWrite("A value correction inherits the target interval")
            if (
                rank < correction.get("trust_tier", 1)
                or min(req.confidence, cap) < self.policy.minimum_replacement_confidence
            ):
                raise InvalidWrite("Insufficient trust or confidence to retract the target")
            start, end = correction["valid_from"], correction.get("valid_to")
            accepted.remove(correction)
        try:
            value = definition.normalize_value(req.value)
            encoded_value = encode_value(value, definition.value_type)
            incoming = Assertion(
                claim_id=identifier,
                slot=slot,
                value=value,
                recorded_at=now,
                effective_from=start,
                valid_to=end,
                confidence=req.confidence,
                evidence_type=req.evidence_type or req.source_kind,
            )
            candidates = [_assertion(c, slot) for c in accepted]
            sibling = self.store.run(
                queries.SIBLING,
                {"entity": slot.entity, "attribute": slot.attribute, "scope": slot.scope_json},
            ).rows
            if sibling and isinstance(sibling[0][0], dict):
                row = sibling[0][0]
                other_slot = SlotKey.from_parts(
                    slot.entity, slot.attribute, json.loads(row["scope"])
                )
                candidates.append(_assertion(row, other_slot))
            ruling = build_ruling(
                incoming,
                candidates,
                {definition.name: definition},
                Trust(
                    incoming_tier=rank,
                    existing_tiers={c["claim_id"]: c.get("trust_tier", 1) for c in accepted},
                    confidence_cap=cap,
                ),
                self.policy,
                judge=self.judge,
            )
        except (ValidationError, ValueError) as exc:
            raise InvalidWrite(str(exc)) from exc
        d = ruling.decision
        plan = Mutation(references=list(d.target_ids))
        plan.sources.append(
            {
                "agent": req.agent_id,
                "agent_tier": agent_tier,
                "evidence_tier": evidence_tier,
                "evidence": _digest([req.source_kind, req.source_id]),
                "kind": req.source_kind,
                "source": req.source_id,
                "ref": req.content_ref,
            }
        )
        if d.action != "NOOP":
            plan.claims.append(
                {
                    "claim_id": identifier,
                    "entity_id": slot.entity,
                    "predicate": slot.attribute,
                    "scope": slot.scope_json,
                    "valid_from": incoming.start,
                    "valid_to": d.incoming_valid_to,
                    "recorded_at": now,
                    "date_inferred": d.date_inferred,
                    "value": encoded_value,
                    "value_type": definition.value_type,
                    "value_encoding": "json-v1",
                    "confidence": graph_score(d.confidence),
                    "trust_cap": graph_score(cap),
                    "submitted_confidence": str(req.confidence),
                    "trust_tier": rank,
                    "agent_tier": agent_tier,
                    "evidence_tier": evidence_tier,
                    "needs_review": review,
                    "quarantine_reason": " ".join(d.reasons)
                    if d.action in {"ASK", "QUARANTINE"}
                    else None,
                    "quarantine_actor": "meshno-policy"
                    if d.action in {"ASK", "QUARANTINE"}
                    else None,
                    "quarantine_at": now if d.action in {"ASK", "QUARANTINE"} else None,
                    "evidence_type": incoming.evidence_type,
                    "status": "QUARANTINED" if d.action in {"ASK", "QUARANTINE"} else "ACTIVE",
                    "idempotency_key": req.idempotency_key,
                }
            )
        for target in d.target_ids:
            if d.action == "NOOP" and review and not rows[target].get("needs_review"):
                plan.change(rows[target], needs_review=True)
            if d.close_at is not None:
                plan.retire(rows[target], d.close_at, d.resume_target_at)
            if d.action in {"REPLACE", "MODIFY", "ASK"}:
                plan.links.append({"source": identifier, "target": target, "kind": d.action})
        conflict = ruling.ruling_id if d.action == "ASK" else None
        corrected = correction is not None and d.action in {"COEXIST", "NOOP", "MODIFY", "REPLACE"}
        if correction is not None and corrected:
            plan.change(correction, retracted_at=now)
            replacement_id = identifier if plan.claims else next(iter(d.target_ids), None)
            if replacement_id:
                plan.links.append(
                    {"source": replacement_id, "target": correction["claim_id"], "kind": "CORRECT"}
                )
        if conflict:
            plan.prior_disputes.append({"id": conflict, "status": "UNDONE"})
        result = WriteResult(
            ruling_id=ruling.ruling_id,
            action="CORRECT" if corrected else d.action,
            revision=head[0] + 1,
            claim_id=identifier if plan.claims else next(iter(d.target_ids), None),
            created=plan.created,
            updated=tuple(p["id"] for p in plan.patches),
            reasons=(*d.reasons, "Retracted the identified assertion as erroneous.")
            if corrected
            else d.reasons,
            conflict_id=conflict,
            question=d.question,
            options=d.options,
        )
        return self._write(
            slot=slot,
            definition=definition,
            snapshot=snapshot,
            head=head,
            mutation=plan,
            result=result,
            metadata={
                "inputs_hash": _digest([ruling.inputs_hash, req.corrects_claim_id])
                if corrected
                else ruling.inputs_hash,
                "correction_target": req.corrects_claim_id,
                "detail": ruling.model_dump_json(),
                "relation": ruling.relation,
                "actor": "meshno-policy",
                "needs_review": review,
                "agent_tier": agent_tier,
                "evidence_tier": evidence_tier,
            },
            request=key,
            fingerprint=fingerprint,
            now=now,
        )

    def _record(self, identifier: str) -> Properties:
        rows = self.store.run(
            "MATCH (r:Ruling {ruling_id:$id}) RETURN properties(r)", {"id": identifier}
        ).rows
        if not rows or not isinstance(rows[0][0], dict):
            raise MissingRecord(f"Unknown ruling or conflict {identifier}")
        record = rows[0][0]
        if "slot_id" not in record:
            raise ReviewUnavailable("This ruling predates transactional before-images")
        return record

    def resolve_conflict(self, conflict_id: str, choice: Choice, note: str) -> WriteResult:
        if choice not in {"keep_new", "keep_old", "keep_both"} or not note.strip():
            raise InvalidWrite("Choose keep_new, keep_old, or keep_both and supply a reason")
        original = self._record(conflict_id)
        if original["action"] != "ASK":
            raise ReviewUnavailable("The ruling did not open a dispute")
        slot, definition, snapshot = self.registry.prepare_slot(
            original["entity"], original["attribute"], json.loads(original["scope"])
        )
        head = self._head(original["slot_id"])
        edges = self.store.run(
            """
            MATCH (a:Claim)-[e:CONFLICTS_WITH {conflict_id:$id}]->(b:Claim)
            RETURN a.claim_id,b.claim_id,e.status ORDER BY b.claim_id
            """,
            {"id": conflict_id},
        ).rows
        if not edges or any(e[2] != "OPEN" for e in edges):
            raise ReviewUnavailable("Conflict is closed or reversed")
        rows = self._claims(slot)
        new_id = str(edges[0][0])
        targets = [str(e[1]) for e in edges]
        plan = Mutation(references=[new_id, *targets])
        if new_id not in rows:
            raise ReviewUnavailable("Challenger was retracted")
        new = rows[new_id]
        start = new["valid_from"]
        if choice != "keep_old":
            accepted = [
                c
                for c in rows.values()
                if c["status"] != "QUARANTINED" and not c.get("contested_only")
            ]
            occupants = {
                c["claim_id"]
                for c in accepted
                if c["valid_from"] <= start and (c.get("valid_to") is None or start < c["valid_to"])
            }
            if occupants != set(targets):
                raise ReviewUnavailable("The disputed incumbents have changed")
        if choice == "keep_both":
            plan.change(new, status="ACTIVE", contested_only=True)
        if choice == "keep_new":
            bounds = [
                v
                for v in [new.get("valid_to"), *(rows[t].get("valid_to") for t in targets)]
                if v is not None
            ]
            bounds.extend(c["valid_from"] for c in accepted if c["valid_from"] > start)
            end = min(bounds, default=None)
            plan.change(new, status="ACTIVE", valid_to=end)
            for t in targets:
                old_end = rows[t].get("valid_to")
                resume = end if end is not None and (old_end is None or end < old_end) else None
                plan.retire(rows[t], start, resume)
                plan.links.append({"source": new_id, "target": t, "kind": "REPLACE"})
        plan.dispute(conflict_id, "OPEN", choice.upper())
        result = WriteResult(
            ruling_id=uuid4().hex,
            action=choice.upper(),
            revision=head[0] + 1,
            claim_id=new_id,
            created=plan.created,
            updated=tuple(p["id"] for p in plan.patches),
            conflict_id=conflict_id,
            reasons=(note,),
        )
        return self._write(
            slot=slot,
            definition=definition,
            snapshot=snapshot,
            head=head,
            mutation=plan,
            result=result,
            metadata={
                "inputs_hash": _digest([conflict_id, head, choice, note]),
                "resolves": conflict_id,
            },
            request="review/" + result.ruling_id,
            fingerprint=_digest(note),
            now=max(self.clock(), head[2]),
        )

    def undo_ruling(self, ruling_id: str) -> WriteResult:
        replay = self._receipt("undo/" + ruling_id, ruling_id)
        if replay:
            return replay
        original = self._record(ruling_id)
        if original["action"] in {"CASCADE", "CASCADE_UNDO"}:
            raise ReviewUnavailable("Undo the triggering ruling to reverse a cascade")
        head = self._head(original["slot_id"])
        if head[1] != ruling_id or original["action"] == "UNDO":
            raise ReviewUnavailable("Undo the later slot rulings first")
        slot, definition, snapshot = self.registry.prepare_slot(
            original["entity"], original["attribute"], json.loads(original["scope"])
        )
        previous = WriteResult.model_validate_json(original["result"])
        now = max(self.clock(), head[2])
        plan = Mutation(
            patches=json.loads(original["before"]), disputes=json.loads(original["prior_disputes"])
        )
        plan.patches.extend({"id": c, "fields": {"retracted_at": now}} for c in previous.created)
        affected = self.store.run(
            "MATCH (c:Claim) WHERE c.claim_id IN $ids RETURN properties(c)",
            {"ids": [p["id"] for p in plan.patches]},
        ).rows
        state = {row[0]["claim_id"]: row[0] for row in affected if isinstance(row[0], dict)}
        plan.before = [
            {"id": p["id"], "fields": {k: state[p["id"]].get(k) for k in p["fields"]}}
            for p in plan.patches
        ]
        result = WriteResult(
            ruling_id=uuid4().hex,
            action="UNDO",
            revision=head[0] + 1,
            claim_id=previous.claim_id,
            created=(),
            updated=tuple(p["id"] for p in plan.patches),
            conflict_id=previous.conflict_id,
            reasons=(f"Reversed ruling {ruling_id}",),
        )
        return self._write(
            slot=slot,
            definition=definition,
            snapshot=snapshot,
            head=head,
            mutation=plan,
            result=result,
            metadata={"inputs_hash": _digest([ruling_id, head])},
            request="undo/" + ruling_id,
            fingerprint=ruling_id,
            now=now,
            reverses=ruling_id,
            restored_head=original.get("parent_head", ""),
        )
