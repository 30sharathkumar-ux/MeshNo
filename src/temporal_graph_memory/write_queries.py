"""A write plan is submitted as one FalkorDB query. All labels and edge types are static."""

HEAD = """
MATCH (clock:SchemaVersion {version:1})
OPTIONAL MATCH (r:Ruling {slot_id:$slot_id})
RETURN r.revision, r.logical_head, r.created_at, coalesce(clock.write_epoch,0)
ORDER BY r.revision DESC LIMIT 1
"""

CLAIMS = """
MATCH (c:Claim {entity_id:$entity, predicate:$attribute, scope:$scope})
WHERE c.retracted_at IS NULL
RETURN properties(c)
"""

SIBLING = """
MATCH (c:Claim {entity_id:$entity, predicate:$attribute})
WHERE c.scope<>$scope AND c.retracted_at IS NULL AND c.status<>'QUARANTINED'
  AND coalesce(c.contested_only,false)=false
RETURN properties(c) ORDER BY c.claim_id LIMIT 1
"""

COMMIT = """
MATCH (clock:SchemaVersion {version:1})
WHERE NOT $guard_epoch OR coalesce(clock.write_epoch,0)=$epoch
WITH clock
OPTIONAL MATCH (taken:Ruling {turn_key:$turn})
WITH clock,taken WHERE taken IS NULL
OPTIONAL MATCH (receipt:Ruling {request_key:$request})
WITH clock,receipt WHERE receipt IS NULL
OPTIONAL MATCH (prior:Predicate {name:$attribute})
WITH clock,prior WHERE (prior IS NULL AND $no_predicate) OR properties(prior) = $snapshot
SET clock.write_epoch=coalesce(clock.write_epoch,0)+1
MERGE (p:Predicate {name:$attribute})
ON CREATE SET p += $definition
CREATE (r:Ruling)
SET r = $ruling
WITH p,r
CALL {
    WITH r
    UNWIND $sources AS s
    MERGE (a:Agent {agent_id:s.agent})
    SET a.trust_tier=s.agent_tier
    MERGE (e:Evidence {evidence_id:s.evidence})
    ON CREATE SET e.source_kind=s.kind, e.source_id=s.source, e.content_ref=s.ref
    SET e.trust_tier=s.evidence_tier
    CREATE (r)-[:ASSERTED_BY]->(a), (r)-[:DERIVED_FROM]->(e)
    RETURN count(*) AS sources_written
}
CALL {
    WITH r,p
    UNWIND $claims AS fields
    MATCH (r)-[:ASSERTED_BY]->(a:Agent), (r)-[:DERIVED_FROM]->(e:Evidence)
    MERGE (subject:Entity {entity_id:fields.entity_id})
    CREATE (c:Claim) SET c = fields
    CREATE (c)-[:ABOUT]->(subject), (c)-[:USES_PREDICATE]->(p),
           (c)-[:ASSERTED_BY]->(a), (c)-[:DERIVED_FROM]->(e)
    RETURN count(*) AS claims_written
}
CALL {
    WITH r,p
    UNWIND $tails AS t
    MATCH (old:Claim {claim_id:t.source})-[:ABOUT]->(subject:Entity)
    CREATE (tail:Claim) SET tail = properties(old), tail.claim_id=t.id,
           tail.idempotency_key=null, tail.valid_from=t.start, tail.date_inferred=false,
           tail.recorded_at=r.created_at
    CREATE (tail)-[:ABOUT]->(subject), (tail)-[:USES_PREDICATE]->(p),
           (tail)-[:RESUMES]->(old)
    WITH old,tail
    MATCH (old)-[:ASSERTED_BY]->(agent:Agent), (old)-[:DERIVED_FROM]->(evidence:Evidence)
    MERGE (tail)-[:ASSERTED_BY]->(agent)
    MERGE (tail)-[:DERIVED_FROM]->(evidence)
    RETURN count(DISTINCT tail) AS tails_written
}
CALL {
    WITH r
    MATCH (c:Claim) WHERE c.claim_id IN $patch_ids
    WITH c, [patch IN $patches WHERE patch.id=c.claim_id | patch.fields][0] AS fields
    SET c += fields
    RETURN count(c) AS claims_updated
}
CALL {
    WITH r
    UNWIND $links AS link
    MATCH (a:Claim {claim_id:link.source}), (b:Claim {claim_id:link.target})
    WITH a,b,r,link
    FOREACH (i IN CASE WHEN link.kind='REPLACE' THEN [1] ELSE [] END |
        CREATE (a)-[:RETIRES {effective_at:a.valid_from, ruling_id:r.ruling_id}]->(b))
    FOREACH (i IN CASE WHEN link.kind='MODIFY' THEN [1] ELSE [] END |
        CREATE (a)-[:REFINES {ruling_id:r.ruling_id}]->(b))
    FOREACH (i IN CASE WHEN link.kind='CORRECT' THEN [1] ELSE [] END |
        CREATE (a)-[:CORRECTS {ruling_id:r.ruling_id}]->(b))
    FOREACH (i IN CASE WHEN link.kind='ASK' THEN [1] ELSE [] END |
        CREATE (a)-[:CONFLICTS_WITH {
            conflict_id:r.ruling_id, status:'OPEN', reason:r.reasons[0]}]->(b))
    RETURN count(a) AS links_written
}
CALL {
    WITH r
    MATCH (:Claim)-[edge:CONFLICTS_WITH]->(:Claim) WHERE edge.conflict_id IN $dispute_ids
    WITH edge,[change IN $disputes WHERE change.id=edge.conflict_id | change.status][0] AS state
    SET edge.status=state
    RETURN count(*) AS disputes_updated
}
CALL {
    WITH r
    MATCH (touched:Claim) WHERE touched.claim_id IN $affected
    WITH touched,r
    CREATE (touched)-[:RULED_BY]->(r)
    RETURN count(*) AS claims_linked
}
CALL {
    WITH r
    MATCH (previous:Ruling) WHERE previous.ruling_id IN $reversals
    WITH previous,r
    CREATE (r)-[:REVERSES]->(previous)
    RETURN count(*) AS reversed
}
CALL {
    WITH r
    UNWIND $branches AS branch
    CREATE (audit:Ruling) SET audit=branch.fields
    CREATE (audit)-[:TRIGGERED_BY]->(r)
    WITH audit,branch
    MATCH (dependent:Claim) WHERE dependent.claim_id IN branch.ids
    WITH audit,dependent,[item IN branch.changes WHERE item.id=dependent.claim_id | item.status][0]
         AS next_status
    SET dependent.status=next_status
    CREATE (dependent)-[:RULED_BY]->(audit)
    RETURN count(dependent) AS branch_writes
}
CALL {
    WITH r
    MATCH ()-[lineage:RETIRES|REFINES|CORRECTS]->() WHERE lineage.ruling_id IN $reversals
    SET lineage.reversed_by=r.ruling_id
    RETURN count(lineage) AS lineage_reversed
}
CALL {
    WITH p,r
    WITH p,r WHERE p.cardinality='single'
    MATCH (a:Claim), (b:Claim {entity_id:r.entity, predicate:r.attribute, scope:r.scope})
    WHERE a.claim_id IN $changed_ids AND a.claim_id<>b.claim_id
      AND a.retracted_at IS NULL AND b.retracted_at IS NULL
      AND a.status<>'QUARANTINED' AND b.status<>'QUARANTINED'
      AND coalesce(a.contested_only,false)=false AND coalesce(b.contested_only,false)=false
      AND (a.valid_to IS NULL OR a.valid_from<a.valid_to)
      AND (b.valid_to IS NULL OR b.valid_from<b.valid_to)
      AND (a.valid_to IS NULL OR b.valid_from<a.valid_to)
      AND (b.valid_to IS NULL OR a.valid_from<b.valid_to)
    RETURN count(*) AS overlaps
}
// A missing endpoint must roll back the whole plan. The schema requires ruling_id.
SET r.ruling_id = CASE WHEN claims_written=size($claims) AND sources_written=size($sources)
    AND tails_written=size($tails) AND claims_updated=size($patches)
    AND links_written=size($links) AND claims_linked=size($affected)
    AND disputes_updated>=size($disputes) AND reversed=size($reversals) AND overlaps=0
    AND branch_writes=$branch_count
    THEN r.ruling_id ELSE null END,
    r.turn_key=$turn, r.request_key=$request
RETURN r.result
"""
