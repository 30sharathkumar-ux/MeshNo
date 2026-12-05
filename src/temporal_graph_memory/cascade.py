"""Bounded planning over reverse dependency edges."""

from __future__ import annotations

from collections import defaultdict, deque

from temporal_graph_memory.decision_engine import CascadePolicy, Record
from temporal_graph_memory.graph_store import GraphStore


class CascadeEntry(Record):
    claim_id: str
    previous: str
    current: str
    reason: str
    depth: int
    strength: float | None = None


class DependencyEdge(Record):
    source: str
    dependent: str
    strength: float


class CascadeReport(Record):
    ruling_id: str
    roots: tuple[str, ...]
    effective_at: int
    policy: CascadePolicy
    entries: tuple[CascadeEntry, ...]
    truncated: bool
    edges: tuple[DependencyEdge, ...] | None = None


NEIGHBORS = """
MATCH (s:Claim)<-[:DEPENDS_ON]-(d:Claim)
WHERE s.claim_id IN $frontier AND NOT d.claim_id IN $visited
  AND d.status IN ['ACTIVE','NEEDS_RECOMPUTE','UNCERTAIN','STALE']
  AND d.retracted_at IS NULL AND coalesce(d.contested_only,false)=false
  AND (d.valid_to IS NULL OR ($at < d.valid_to AND d.valid_from < d.valid_to))
RETURN DISTINCT d.claim_id,d.status ORDER BY d.claim_id LIMIT $limit
"""

INTERNAL = """
MATCH (d:Claim)-[e:DEPENDS_ON]->(s:Claim)
WHERE d.claim_id IN $nodes AND s.claim_id IN $visited
WITH d,s,e,CASE WHEN d.valid_from>$at THEN d.valid_from ELSE $at END AS impact
RETURN d.claim_id,s.claim_id,e.strength,
       s.valid_from<=impact AND (s.valid_to IS NULL OR impact<s.valid_to)
"""

EXTERNAL = """
MATCH (d:Claim)-[e:DEPENDS_ON]->(s:Claim)
WHERE d.claim_id IN $nodes AND NOT s.claim_id IN $visited AND e.strength >= $minimum
  AND s.status='ACTIVE' AND s.retracted_at IS NULL AND coalesce(s.contested_only,false)=false
WITH d,s,CASE WHEN d.valid_from>$at THEN d.valid_from ELSE $at END AS impact
WHERE s.valid_from <= impact AND (s.valid_to IS NULL OR impact < s.valid_to)
RETURN DISTINCT d.claim_id
"""

_SEVERITY = ("ACTIVE", "STALE", "UNCERTAIN", "NEEDS_RECOMPUTE")


def dependent_status(previous: str, weight: float, policy: CascadePolicy) -> str:
    severity = 3 if weight >= policy.strong else 2 if weight >= policy.medium else 1
    return _SEVERITY[max(severity, _SEVERITY.index(previous))]


def plan_cascade(
    store: GraphStore, ruling_id: str, roots: list[str], at: int, policy: CascadePolicy
) -> CascadeReport:
    roots = sorted(set(roots))
    visited = set(roots)
    frontier = roots
    status: dict[str, str] = {}
    depths: dict[str, int] = {}
    truncated = False
    depth = 0
    while frontier:
        depth += 1
        room = policy.max_nodes - len(status) if depth <= policy.max_depth else 0
        rows = store.run(
            NEIGHBORS,
            {"frontier": frontier, "visited": sorted(visited), "at": at, "limit": room + 1},
        ).rows
        truncated |= len(rows) > room
        frontier = []
        for identifier, old in rows[:room]:
            key = str(identifier)
            status[key] = str(old)
            depths[key] = depth
            frontier.append(key)
        visited.update(frontier)
        if truncated:
            break

    params = {
        "nodes": list(status),
        "visited": sorted(visited),
        "at": at,
        "minimum": policy.alternative_minimum,
    }
    children: dict[str, list[tuple[str, float]]] = defaultdict(list)
    valid_edges: set[tuple[str, str]] = set()
    for child, source, weight, covers_impact in store.run(INTERNAL, params).rows if status else ():
        children[str(source)].append((str(child), float(str(weight))))
        if covers_impact:
            valid_edges.add((str(source), str(child)))
    protected = {str(row[0]) for row in store.run(EXTERNAL, params).rows} if status else set()
    # Only an independent, valid anchor can protect a cycle. Propagate protection
    # through ACTIVE anchors and qualifying edges before propagating invalidation.
    queue = deque(protected)
    while queue:
        source = queue.popleft()
        if status[source] != "ACTIVE":
            continue
        for child, weight in children[source]:
            if (
                child not in protected
                and weight >= policy.alternative_minimum
                and (source, child) in valid_edges
            ):
                protected.add(child)
                queue.append(child)

    # A protected parent cuts the propagation path even along weak outgoing edges.
    # Children spared this way remain valid alternative sources on a second path.
    while True:
        affected: dict[str, float] = {}
        distance = dict.fromkeys(roots, 0)
        queue = deque(roots)
        while queue:
            source = queue.popleft()
            for child, weight in children[source]:
                if child in protected:
                    continue
                if distance[source] >= policy.max_depth:
                    if child not in distance:
                        truncated = True
                    continue
                if child not in affected:
                    distance[child] = distance[source] + 1
                    queue.append(child)
                affected[child] = max(weight, affected.get(child, 0.0))
        spared = {c for c in status if c not in affected and status[c] == "ACTIVE"}
        additional = {
            child
            for s in spared
            for child, w in children[s]
            if w >= policy.alternative_minimum and child in affected and (s, child) in valid_edges
        }
        if not additional:
            break
        protected.update(additional)
    entries = []
    for claim, old in status.items():
        weight = affected.get(claim)
        new = old
        if weight is None:
            reason = (
                "Independent active support meets the minimum."
                if claim in protected
                else "Invalidation stopped at an upstream dependent."
            )
        else:
            new = dependent_status(old, weight, policy)
            reason = f"Lost support with dependency strength {weight:g}."
        entries.append(
            CascadeEntry(
                claim_id=claim,
                previous=old,
                current=new,
                reason=reason,
                depth=depths[claim],
                strength=weight,
            )
        )
    return CascadeReport(
        ruling_id=ruling_id,
        roots=tuple(roots),
        effective_at=at,
        policy=policy,
        entries=tuple(entries),
        truncated=truncated,
        edges=tuple(
            DependencyEdge(source=source, dependent=child, strength=weight)
            for source in sorted(children)
            for child, weight in sorted(children[source])
        ),
    )
