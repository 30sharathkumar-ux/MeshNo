"""Human audit projections and the isolated dashboard walkthrough."""

import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pydantic import BaseModel

from temporal_graph_memory.cascade import CascadeReport, DependencyEdge
from temporal_graph_memory.mcp_tools import Services
from temporal_graph_memory.values import is_value_type, value_text
from temporal_graph_memory.writes import ClaimWriter, IngestRequest


class SlotInfo(BaseModel):
    entity: str
    attribute: str
    scope: dict[str, str]


class AuditClaim(SlotInfo):
    claim_id: str
    value: str
    agents: list[str]
    sources: list[str]
    status: str
    reason: str | None = None
    actor: str | None = None
    timestamp: int | None = None


class Dispute(BaseModel):
    conflict_id: str | None
    challenger: AuditClaim
    incumbent: AuditClaim


class FeedItem(BaseModel):
    ruling_id: str
    entity: str
    attribute: str
    action: str
    reasons: list[str]
    policy_version: str
    created_at: int
    revision: int
    can_undo: bool
    has_cascade: bool


class CascadeView(BaseModel):
    report: CascadeReport
    labels: dict[str, str]
    edges: list[DependencyEdge]


def slots(s: Services) -> list[SlotInfo]:
    rows = s.store.run(
        "MATCH (c:Claim) RETURN DISTINCT c.entity_id,c.predicate,c.scope "
        "ORDER BY c.entity_id,c.predicate,c.scope",
        {},
    ).rows
    return [
        SlotInfo(entity=str(e), attribute=str(a), scope=json.loads(str(scope)))
        for e, a, scope in rows
    ]


def audit_claims(
    s: Services, entity: str | None, ids: list[str] | None = None
) -> dict[str, AuditClaim]:
    rows = s.store.run(
        """
        MATCH (c:Claim) WHERE ($all OR c.entity_id=$entity) AND
          (($queue AND c.status='QUARANTINED' AND c.retracted_at IS NULL) OR c.claim_id IN $ids)
        OPTIONAL MATCH (c)-[:ASSERTED_BY]->(a:Agent)
        OPTIONAL MATCH (c)-[:DERIVED_FROM]->(e:Evidence)
        RETURN properties(c),collect(DISTINCT a.agent_id),collect(DISTINCT e.source_id)
        ORDER BY c.recorded_at DESC,c.claim_id
    """,
        {"all": entity is None, "entity": entity, "queue": ids is None, "ids": ids or []},
    ).rows
    result = {}
    for c, agents, sources in rows:
        assert isinstance(c, dict) and isinstance(agents, list) and isinstance(sources, list)
        result[c["claim_id"]] = AuditClaim(
            entity=c["entity_id"],
            attribute=c["predicate"],
            scope=json.loads(c["scope"]),
            claim_id=c["claim_id"],
            value=value_text(c["value"], c["value_type"]),
            agents=sorted(agents),
            sources=sorted(sources),
            status=c["status"],
            reason=c.get("quarantine_reason"),
            actor=c.get("quarantine_actor"),
            timestamp=c.get("quarantine_at"),
        )
    return result


def disputes(s: Services, entity: str | None) -> list[Dispute]:
    rows = s.store.run(
        """
        MATCH (a:Claim)-[e:CONFLICTS_WITH]->(b:Claim)
        WHERE e.status='OPEN' AND ($all OR a.entity_id=$entity)
        RETURN e.conflict_id,a.claim_id,b.claim_id ORDER BY e.conflict_id,b.claim_id
    """,
        {"all": entity is None, "entity": entity},
    ).rows
    claims = (
        audit_claims(s, entity, sorted({str(i) for _, a, b in rows for i in (a, b)}))
        if rows
        else {}
    )
    return [
        Dispute(
            conflict_id=str(i) if i else None, challenger=claims[str(a)], incumbent=claims[str(b)]
        )
        for i, a, b in rows
    ]


def feed(s: Services, entity: str | None, limit: int, offset: int = 0) -> list[FeedItem]:
    rows = s.store.run(
        """
        MATCH (r:Ruling) WHERE r.slot_id IS NOT NULL AND ($all OR r.entity=$entity)
        WITH r ORDER BY r.created_at DESC,r.revision DESC,r.ruling_id SKIP $offset LIMIT $limit
        CALL { WITH r MATCH (h:Ruling {slot_id:r.slot_id})
               RETURN h.logical_head AS head ORDER BY h.revision DESC LIMIT 1 }
        RETURN r.ruling_id,r.entity,r.attribute,r.action,r.reasons,r.policy_version,
               r.created_at,r.revision,head=r.ruling_id,r.cascade_report IS NOT NULL
        ORDER BY r.created_at DESC,r.revision DESC,r.ruling_id
    """,
        {"all": entity is None, "entity": entity, "limit": limit, "offset": offset},
    ).rows
    return [
        FeedItem(
            ruling_id=str(i),
            entity=str(e),
            attribute=str(a),
            action=str(action),
            reasons=reasons if isinstance(reasons, list) else [],
            policy_version=str(policy),
            created_at=int(str(at)),
            revision=int(str(rev)),
            can_undo=bool(head) and action not in {"UNDO", "CASCADE", "CASCADE_UNDO"},
            has_cascade=bool(cascade),
        )
        for i, e, a, action, reasons, policy, at, rev, head, cascade in rows
    ]


def cascade_view(s: Services, ruling_id: str) -> CascadeView:
    report = s.writer.run_cascade(ruling_id)
    ids = [*report.roots, *(e.claim_id for e in report.entries)]
    rows = s.store.run(
        """
        MATCH (c:Claim) WHERE c.claim_id IN $ids RETURN c.claim_id,c.predicate,c.value,c.value_type
    """,
        {"ids": ids},
    ).rows
    labels = {str(i): f"{a} · {value_text(str(v), t)}" for i, a, v, t in rows if is_value_type(t)}
    if report.edges is not None:
        return CascadeView(report=report, labels=labels, edges=list(report.edges))
    # Older reports carry historical statuses but only current dependency edges are available.
    links = s.store.run(
        """
        MATCH (d:Claim)-[e:DEPENDS_ON]->(c:Claim) WHERE d.claim_id IN $ids AND c.claim_id IN $ids
        RETURN c.claim_id,d.claim_id,e.strength ORDER BY c.claim_id,d.claim_id
    """,
        {"ids": ids},
    ).rows
    return CascadeView(
        report=report,
        labels=labels,
        edges=[
            DependencyEdge(source=str(c), dependent=str(d), strength=float(str(w)))
            for c, d, w in links
        ],
    )


def seed_demo(s: Services) -> SlotInfo:
    entity = "atlas-" + uuid4().hex[:10]
    day = 86_400_000
    today = int(datetime.now(UTC).timestamp() * 1000) // day * day
    recorded = iter(today - day * n for n in [27, 24, 22, 16, 6, 5, 4, 3])
    writer = ClaimWriter(
        s.store,
        s.writer.policy,
        s.writer.registry,
        clock=lambda: next(recorded),
        actor=s.writer.actor,
        trust_settings=s.writer.trust_settings,
    )

    def add(attribute: str, value: str, days: int, source: str, **fields: Any) -> str:
        result = writer.ingest_claim(
            IngestRequest(
                entity=entity,
                attribute=attribute,
                value=value,
                effective_from=today - day * days,
                source_kind="document",
                source_id=source,
                idempotency_key=f"{entity}/{source}",
                agent_id="release-observer",
                **fields,
            )
        )
        assert result.claim_id
        return result.claim_id

    baseline = add("python_version", "3.10", 30, "platform-runbook")
    build = add("owner", "Build team", 28, "build-manifest")
    deploy = add("on_call", "Platform team", 27, "rotation")
    writer.depends_on(build, baseline, 0.9)
    writer.depends_on(deploy, build, 0.5)
    add("python_version", "3.11", 18, "migration-log")
    add("python_version", "3.12", 8, "release-manifest")
    add("db_engine", "postgres", 10, "service-catalog")
    add("db_engine", "sqlite", 10, "deployment-report")
    add("deploy_region", "eu-west-1", 5, "regional-inventory", confidence=0.18)
    return SlotInfo(entity=entity, attribute="python_version", scope={})
