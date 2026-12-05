"""Tool arguments, model-facing projections, and the stdio discovery catalog."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from temporal_graph_memory.admission import model_text
from temporal_graph_memory.graph_store import GraphStore
from temporal_graph_memory.recall import RecallPlanner
from temporal_graph_memory.slots import SlotKey
from temporal_graph_memory.writes import (
    Choice,
    ClaimWriter,
    IngestRequest,
    MissingRecord,
    WriteResult,
)

Id = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"\S")]
Prose = Annotated[str, StringConstraints(min_length=1, max_length=2048, pattern=r"\S")]
Instant = Annotated[int, Field(ge=-(2**63), lt=2**63)]
Score = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Data = dict[str, Any]


@dataclass
class Services:
    store: GraphStore
    writer: ClaimWriter
    planner: RecallPlanner
    agent_id: str


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    example: ClassVar[Data]

    def execute(self, services: Services) -> Data:
        raise NotImplementedError


class Slot(Arguments):
    entity: Id = Field(description="Stable entity identifier, such as billing.")
    attribute: Id = Field(description="Registered predicate name, such as db_engine.")
    scope: dict[Id, Id] = Field(
        default_factory=dict,
        max_length=8,
        description="Registered dimensions, such as env=prod. Omit for the global slot.",
    )

    def key(self) -> SlotKey:
        return SlotKey.from_parts(self.entity, self.attribute, self.scope)


def receipt(result: WriteResult) -> Data:
    return {
        "action": result.action,
        "ruling_id": result.ruling_id,
        "claim_id": result.claim_id,
        "revision": result.revision,
        "conflict_id": result.conflict_id,
        "options": result.options,
    }


class Remember(Slot):
    """Store one assertion with provenance. Retry with the same key. ASK opens a dispute."""

    example = {
        "entity": "billing",
        "attribute": "db_engine",
        "value": "postgres",
        "source_kind": "document",
        "source_id": "manifest",
        "idempotency_key": "manifest-db-v1",
        "effective_from": 100,
    }
    value: Prose = Field(description="One asserted value in the predicate's format.")
    source_kind: Literal["message", "document"] = Field(
        description="Type of the originating evidence."
    )
    source_id: Id = Field(description="Stable identifier of the originating message or document.")
    idempotency_key: Id = Field(
        description="Unique assertion key. Reuse only for an identical retry."
    )
    confidence: Score = Field(
        default=1, description="Host confidence before configured source and agent caps."
    )
    effective_from: Instant | None = Field(
        default=None, description="Inclusive valid start in Unix milliseconds. Omit if unknown."
    )
    valid_to: Instant | None = Field(
        default=None, description="Exclusive valid end in Unix milliseconds. Omit for open-ended."
    )
    evidence_type: Literal["message", "document", "explicit_user", "inference"] | None = Field(
        default=None, description="How the claim was obtained. Mark inferred claims as inference."
    )
    corrects_claim_id: Id | None = Field(
        default=None, description="Existing claim ID only when correcting an erroneous assertion."
    )

    def execute(self, services: Services) -> Data:
        request = IngestRequest(**self.model_dump(), agent_id=services.agent_id)
        return receipt(services.writer.ingest_claim(request))


class Recall(Slot):
    """Answer a slot question at the requested time and disclose all relevant disputes."""

    example = {"entity": "billing", "attribute": "db_engine", "question": "What is current?"}
    question: Prose = Field(
        default="now", description="Retrieval question. Use an ISO date for as-of recall."
    )
    known_at: Instant | None = Field(
        default=None, description="Optional recorded-time cutoff in Unix milliseconds."
    )
    token_budget: int = Field(
        default=4096,
        ge=1,
        le=16384,
        description="Maximum model text budget, conservatively counted as UTF-8 bytes.",
    )

    def execute(self, services: Services) -> Data:
        slot = self.key()
        packet = services.planner.recall(
            slot, self.question, known_at=self.known_at, token_budget=self.token_budget
        )
        return {
            "intent": packet.intent.model_dump(),
            "valid_at": packet.valid_at,
            "known_at": packet.known_at,
            "claims": [c.for_model(slot) for c in packet.claims],
            "text": packet.text,
            "contested_ids": packet.contested_ids,
            "truncated": packet.truncated,
            "chain": [
                {"ruling_id": r.id, "action": r.action, "time": r.time} for r in packet.chain
            ],
        }


class Page(Arguments):
    offset: int = Field(
        default=0, ge=0, le=2**31 - 1, description="Zero-based position in the ordered results."
    )
    limit: int = Field(default=20, ge=1, le=100, description="Maximum items in this page (1–100).")

    def page(self, rows: Sequence[Any]) -> Data:
        items = rows[: self.limit]
        return {
            "items": items,
            "next_offset": self.offset + len(items) if len(rows) > self.limit else None,
        }


class History(Slot, Page):
    """Read a page of validity and recorded-time revisions, including hidden quarantine entries."""

    example = {"entity": "billing", "attribute": "db_engine", "limit": 10}

    def execute(self, services: Services) -> Data:
        rows = services.planner.reader.history(self.key())
        items = []
        for revision in rows[self.offset : self.offset + self.limit + 1]:
            row = revision.for_model()
            if revision.status == "QUARANTINED":
                row["value"] = None
            row.update(retracted_at=revision.retracted_at, complete=revision.complete)
            items.append(row)
        return self.page(items)


class Conflicts(Slot, Page):
    """List disputed pairs. Pass an OPEN conflict_id to resolve after the user chooses."""

    example = {"entity": "billing", "attribute": "db_engine"}

    def execute(self, services: Services) -> Data:
        slot = self.key()
        rows = services.store.run(
            """
            MATCH (a:Claim {entity_id:$entity,predicate:$attribute,scope:$scope})
                  -[e:CONFLICTS_WITH]->(b:Claim)
            WHERE e.status IN ['OPEN','KEEP_BOTH']
            RETURN e.conflict_id,e.status,a.claim_id,b.claim_id
            ORDER BY e.conflict_id,a.claim_id,b.claim_id
            SKIP $offset LIMIT $limit
        """,
            {
                "entity": slot.entity,
                "attribute": slot.attribute,
                "scope": slot.scope_json,
                "offset": self.offset,
                "limit": self.limit + 1,
            },
        ).rows
        return self.page(
            [
                dict(
                    zip(
                        ("conflict_id", "status", "challenger_id", "incumbent_id"),
                        [model_text(str(v)) if v is not None else None for v in row],
                        strict=True,
                    )
                )
                for row in rows
            ]
        )


class Resolve(Arguments):
    """Record the user's decision on an open dispute. keep_both retains explicit contestation."""

    example = {
        "conflict_id": "ruling-from-remember",
        "choice": "keep_new",
        "reason": "Manifest confirmed",
    }
    conflict_id: Id = Field(description="Open dispute ID returned by remember or conflicts.")
    choice: Choice = Field(description="Select challenger, incumbent, or retain both as contested.")
    reason: Prose = Field(description="Audit note recording why the reviewer chose this outcome.")

    def execute(self, services: Services) -> Data:
        return receipt(services.writer.resolve_conflict(self.conflict_id, self.choice, self.reason))


class Quarantine(Arguments):
    """Hide a claim from current answers while retaining its validity and audit history."""

    example = {"claim_id": "claim-from-remember", "reason": "Checking the manifest"}
    claim_id: Id = Field(description="Stored claim identifier.")
    reason: Prose = Field(description="Reason to record in the operator audit history.")

    def execute(self, services: Services) -> Data:
        return receipt(services.writer.quarantine(self.claim_id, self.reason))


class Release(Arguments):
    """Restore a reviewed claim within its valid interval. Use resolve for an open dispute."""

    example = {"claim_id": "claim-from-remember", "reason": "Source verified"}
    claim_id: Id = Field(description="Identifier of the quarantined claim.")
    reason: Prose = Field(
        default="Released after review", description="Release rationale for the audit history."
    )

    def execute(self, services: Services) -> Data:
        return receipt(services.writer.release(self.claim_id, self.reason))


class ExplainRuling(Arguments):
    """Inspect a decision's action, reasons, policy version, and audit actor by ruling ID."""

    example = {"ruling_id": "ruling-from-remember"}
    ruling_id: Id = Field(description="Ruling ID from a write receipt or explanation chain.")

    def execute(self, services: Services) -> Data:
        rows = services.store.run(
            """
            MATCH (r:Ruling {ruling_id:$id})
            RETURN r.action,r.reasons,r.policy_version,r.created_at,r.actor,r.relation,
                   r.detail IS NOT NULL
        """,
            {"id": self.ruling_id},
        ).rows
        if not rows:
            raise MissingRecord("Unknown ruling")
        action, reasons, policy, at, actor, relation, engine = rows[0]
        # Decision-engine reasons are generated from policy. Operator notes are ingested prose.
        return {
            "ruling_id": model_text(self.ruling_id),
            "action": model_text(str(action)),
            "reasons": [str(r) if engine else model_text(str(r)) for r in reasons]
            if isinstance(reasons, list)
            else [],
            "policy_version": model_text(str(policy)),
            "recorded_at": at,
            "actor": model_text(str(actor)) if actor else None,
            "relation": model_text(str(relation)) if relation else None,
        }


class CascadeStatus(Page):
    """Read the dependency report committed by a ruling, including unchanged dependents."""

    example = {"ruling_id": "ruling-from-quarantine", "limit": 10}
    ruling_id: Id = Field(
        description="Trigger ruling ID, for example from quarantine or replacement."
    )

    def execute(self, services: Services) -> Data:
        report = services.writer.run_cascade(self.ruling_id)
        return {
            "ruling_id": report.ruling_id,
            "effective_at": report.effective_at,
            "roots": report.roots,
            "truncated": report.truncated,
            **self.page(
                [e.model_dump() for e in report.entries[self.offset : self.offset + self.limit + 1]]
            ),
        }


class DeclareDependency(Arguments):
    """Link a dependent to its support. Changes to the support may invalidate the dependent."""

    example = {
        "dependent_claim": "decision-claim",
        "supporting_claim": "fact-claim",
        "strength": 0.9,
    }
    dependent_claim: Id = Field(
        description="Claim whose conclusion relies on the supporting claim."
    )
    supporting_claim: Id = Field(
        description="Distinct active claim supplying evidence for the dependent."
    )
    strength: Score = Field(description="Dependency strength from 0 through 1, inclusive.")

    def execute(self, services: Services) -> Data:
        services.writer.depends_on(self.dependent_claim, self.supporting_claim, self.strength)
        return {
            "dependent_claim": model_text(self.dependent_claim),
            "supporting_claim": model_text(self.supporting_claim),
            "strength": self.strength,
        }


TOOLS: dict[str, type[Arguments]] = {
    "remember": Remember,
    "recall": Recall,
    "history": History,
    "conflicts": Conflicts,
    "resolve": Resolve,
    "quarantine": Quarantine,
    "release": Release,
    "explain_ruling": ExplainRuling,
    "cascade_status": CascadeStatus,
    "declare_dependency": DeclareDependency,
}
