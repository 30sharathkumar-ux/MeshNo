"""Parameterized Cypher examples for common temporal graph reads."""

CURRENT_VALUE = """
MATCH (c:Claim)-[:ABOUT]->(e:Entity),
      (c)-[:USES_PREDICATE]->(p:Predicate)
WHERE e.entity_id = $entity_id
  AND p.name = $predicate
  AND c.scope = $scope
  AND c.status IN ['ACTIVE', 'RETIRED']
  AND coalesce(c.contested_only, false) = false
  AND c.retracted_at IS NULL
  AND c.valid_from <= $at
  AND (c.valid_to IS NULL OR c.valid_to > $at)
RETURN c.claim_id, c.value, c.value_type, c.valid_from, c.valid_to
ORDER BY c.valid_from DESC
"""

SLOT_HISTORY = """
MATCH (c:Claim)-[:ABOUT]->(e:Entity),
      (c)-[:USES_PREDICATE]->(p:Predicate)
WHERE e.entity_id = $entity_id
  AND p.name = $predicate
  AND c.scope = $scope
RETURN c.claim_id, c.value, c.status, c.valid_from, c.valid_to,
       c.recorded_at, c.retracted_at
ORDER BY c.valid_from, c.recorded_at
"""

CLAIMS_VALID_AT = """
MATCH (c:Claim)
WHERE c.entity_id = $entity_id
  AND c.valid_from <= $at
  AND (c.valid_to IS NULL OR c.valid_to > $at)
  AND c.retracted_at IS NULL
  AND c.status <> 'QUARANTINED'
RETURN c.claim_id, c.predicate, c.scope, c.value, c.status
ORDER BY c.entity_id, c.predicate, c.scope
"""

CLAIMS_FIRST_RECORDED_BY = """
MATCH (c:Claim)
WHERE c.entity_id = $entity_id
  AND c.recorded_at <= $at
RETURN c.claim_id, c.predicate, c.scope, c.value, c.status, c.recorded_at
ORDER BY c.recorded_at, c.claim_id
"""

OPEN_CONFLICTS = """
MATCH (a:Claim)-[r:CONFLICTS_WITH]-(b:Claim)
WHERE r.status = 'OPEN'
  AND a.claim_id < b.claim_id
RETURN a.claim_id, b.claim_id, r.reason
ORDER BY a.claim_id, b.claim_id
"""

DEPENDENTS = """
MATCH (dependent:Claim)-[r:DEPENDS_ON]->(source:Claim {claim_id: $claim_id})
RETURN dependent.claim_id, dependent.status, r.strength
ORDER BY dependent.claim_id
"""

PROVENANCE_CHAIN = """
MATCH (c:Claim {claim_id: $claim_id})-[:DERIVED_FROM]->(e:Evidence),
      (c)-[:ASSERTED_BY]->(a:Agent)
RETURN c.claim_id, e.evidence_id, e.source_kind, e.source_id, e.content_ref,
       a.agent_id, a.display_name
ORDER BY e.evidence_id, a.agent_id
"""

QUARANTINED_CLAIMS = """
MATCH (c:Claim)
WHERE c.status = 'QUARANTINED'
  AND c.retracted_at IS NULL
RETURN c.claim_id, c.entity_id, c.predicate, c.scope, c.value
ORDER BY c.recorded_at, c.claim_id
"""

CLAIM_RULINGS = """
MATCH (c:Claim {claim_id: $claim_id})-[:RULED_BY]->(r:Ruling)
RETURN r.ruling_id, r.action, r.reasons, r.policy_version, r.created_at
ORDER BY r.created_at, r.ruling_id
"""

SINGLE_SLOT_OVERLAPS = """
MATCH (a:Claim)-[:USES_PREDICATE]->(p:Predicate {cardinality: 'single'}),
      (b:Claim)-[:USES_PREDICATE]->(p),
      (a)-[:ABOUT]->(e:Entity),
      (b)-[:ABOUT]->(e)
WHERE a.claim_id < b.claim_id
  AND a.scope = b.scope
  AND a.status <> 'QUARANTINED'
  AND b.status <> 'QUARANTINED'
  AND coalesce(a.contested_only, false) = false
  AND coalesce(b.contested_only, false) = false
  AND (a.valid_to IS NULL OR a.valid_from < a.valid_to)
  AND (b.valid_to IS NULL OR b.valid_from < b.valid_to)
  AND a.retracted_at IS NULL
  AND b.retracted_at IS NULL
  AND a.valid_from < coalesce(b.valid_to, 253402300799999)
  AND b.valid_from < coalesce(a.valid_to, 253402300799999)
RETURN e.entity_id, p.name, a.scope, a.claim_id, b.claim_id
ORDER BY e.entity_id, p.name, a.scope
"""

EXAMPLE_QUERIES = {
    "current_value": CURRENT_VALUE,
    "slot_history": SLOT_HISTORY,
    "claims_valid_at": CLAIMS_VALID_AT,
    "claims_first_recorded_by": CLAIMS_FIRST_RECORDED_BY,
    "open_conflicts": OPEN_CONFLICTS,
    "dependents": DEPENDENTS,
    "provenance_chain": PROVENANCE_CHAIN,
    "quarantined_claims": QUARANTINED_CLAIMS,
    "claim_rulings": CLAIM_RULINGS,
    "single_slot_overlaps": SINGLE_SLOT_OVERLAPS,
}
