# Graph schema

The schema uses the project's own node labels and relationship types. Time
values (`valid_from`, `valid_to`, `recorded_at`, `retracted_at`) are UTC epoch
milliseconds. A missing `valid_to` means the claim has no known end. Validity
intervals are half-open: `[valid_from, valid_to)`. `scope` is a canonical JSON
string (including `"{}"` for an unscoped claim), and `value` is a canonical
JSON-encoded scalar with its `value_type`. In particular, string and
numeric-range values are stored with JSON quotes; use the application value
decoder rather than treating the database property as display text.

## Nodes

| Label | Purpose | Important properties |
|---|---|---|
| `Entity` | Thing described by claims | `entity_id` (unique, required), optional `name`, `entity_type` |
| `Claim` | Time-bounded assertion in an entity/predicate/scope slot | `claim_id` (unique, required), `entity_id`, `predicate`, `scope`, `value`, `value_type`, `valid_from`, optional `valid_to`, `recorded_at`, optional `retracted_at`, `status`, `confidence`, `trust_cap`, optional `idempotency_key` |
| `Evidence` | Source message or document | `evidence_id` (unique, required), `source_kind`, `source_id`, optional `content_ref`, optional `recorded_at` |
| `Agent` | Asserting agent identity | `agent_id` (unique, required), optional `display_name`, `agent_type` |
| `Ruling` | Decision record | `ruling_id` (unique, required), `action`, `reasons`, `policy_version`, `created_at`, optional `inputs_hash` |
| `Predicate` | Registry declaration for an attribute | `name` (unique, required), `cardinality` (`single` or `multi`), `value_type`, optional `scope_dimensions`, `refinement_rule` |
| `SchemaVersion` | Applied migration marker | `version` (unique, required), `applied_at` |

`SchemaVersion` is the only additional node label: it supports repeatable
migrations. `entity_id` and `predicate` are also carried on Claim for indexed
slot lookups; application write code must keep these values consistent with
the connected Entity and Predicate nodes.

Claim statuses are `ACTIVE`, `RETIRED`, `QUARANTINED`, `NEEDS_RECOMPUTE`,
`UNCERTAIN`, and `STALE`. Only approved/non-retracted claims occupy a
single-valued slot; quarantine is excluded from slot-overlap checks.

Migration 2 adds an index on `Ruling.slot_id` and unique constraints on
`Ruling.turn_key` and `Ruling.request_key`. Migration 3 converts legacy Claim
values to canonical JSON and sets `Claim.value_encoding = 'json-v1'`.
The migration also requires this marker on all Claim nodes.
Transactional rulings retain their result and before-images. A retained
contested alternative carries `Claim.contested_only = true` and shares a
`KEEP_BOTH` edge with the incumbent. See the [write path guide](write-path.md)
for revision guards and undo.

## Relationships

| Type | Direction | Properties | Meaning |
|---|---|---|---|
| `ABOUT` | Claim → Entity | — | Claim subject |
| `USES_PREDICATE` | Claim → Predicate | — | Claim's registered attribute |
| `ASSERTED_BY` | Claim → Agent | — | Asserting agent provenance |
| `DERIVED_FROM` | Claim → Evidence | — | Supporting source provenance |
| `RETIRES` | New Claim → prior Claim | optional `effective_at` | Supersession lineage |
| `REFINES` | Refined Claim → less-specific Claim | optional `reason` | Refinement lineage |
| `CONFLICTS_WITH` | Claim ↔ Claim | `status`, optional `reason` | Disputed alternative; open records use `status = 'OPEN'` |
| `DEPENDS_ON` | Dependent Claim → source Claim | `strength` in `[0, 1]` | Dependency used by cascade processing |
| `RULED_BY` | Claim → Ruling | — | Decision provenance |

`USES_PREDICATE` makes registry cardinality available to slot validation and
retrieval. It is an additional relation to the required provenance and
decision edges.

## Indexes and constraints

The initial migration creates range indexes for `SchemaVersion.version`,
`Entity.entity_id`, `Claim.claim_id`, `entity_id`, `predicate`, `scope`,
`status`, `valid_from`, `valid_to`, `recorded_at`, and `idempotency_key`, plus
the identity properties on Evidence, Agent, Ruling, and Predicate. Unique
constraints protect node IDs, Predicate names, and non-null
`Claim.idempotency_key` values. Mandatory-property constraints cover schema
version and node identifiers, Claim slot/time/status/value/trust fields,
Evidence source identity, Predicate cardinality, and `DEPENDS_ON.strength`.

FalkorDB supports range indexes and mandatory/unique node and relationship
constraints. Unique constraints require their supporting range index, which
the FalkorDB client creates when needed. Constraint creation can be
asynchronous; the migration waits for each constraint to become operational
and stops on a failed or timed-out constraint. It checks and preserves existing
definitions. See the [FalkorDB
constraint documentation](https://docs.falkordb.com/commands/graph.constraint-create)
and [index documentation](https://docs.falkordb.com/cypher/indexing).

FalkorDB does not express a constraint spanning multiple Claims, their
relationships, and Predicate cardinality. The application must call
`validate_claim` before persisting a claim and `validate_slot_window` against
the slot's existing claims before inserting a non-quarantined claim. Those
checks enforce `valid_to >= valid_from`, at least one linked Evidence and
Agent, valid status/confidence/trust ranges, and non-overlapping windows for
single-valued slots. `validate_dependency_strength` enforces the inclusive
`[0, 1]` range because FalkorDB has no numeric range constraint. Slot writes
must serialize or use optimistic concurrency to prevent concurrent writers
from both passing the overlap check. Generic `GraphStore.batch` is not atomic;
the phase-five writer instead submits its mutations in one graph query.

## Migrations

Call `apply_migrations(store)` after connecting. It records each successfully
applied version as `(:SchemaVersion {version, applied_at})`. Indexes and
constraints are checked before creation, so a partially completed first run
can be retried safely. Applying the same completed migration again is a no-op.

## Parameterized Cypher examples

Every runtime value below is a `$parameter`; keep values out of query-string
interpolation. `at` is a UTC epoch-millisecond integer. `scope` is the
canonical JSON string for the slot.

1. **Current value of a slot** (`entity_id`, `predicate`, `scope`, `at`):

   ```cypher
   MATCH (c:Claim)-[:ABOUT]->(e:Entity),
         (c)-[:USES_PREDICATE]->(p:Predicate)
   WHERE e.entity_id = $entity_id AND p.name = $predicate
     AND c.scope = $scope AND c.status IN ['ACTIVE', 'RETIRED']
     AND coalesce(c.contested_only, false) = false
     AND c.retracted_at IS NULL AND c.valid_from <= $at
     AND (c.valid_to IS NULL OR c.valid_to > $at)
   RETURN c.claim_id, c.value, c.value_type, c.valid_from, c.valid_to
   ORDER BY c.valid_from DESC
   ```

2. **History of a slot** (`entity_id`, `predicate`, `scope`):

   ```cypher
   MATCH (c:Claim)-[:ABOUT]->(e:Entity),
         (c)-[:USES_PREDICATE]->(p:Predicate)
   WHERE e.entity_id = $entity_id AND p.name = $predicate AND c.scope = $scope
   RETURN c.claim_id, c.value, c.status, c.valid_from, c.valid_to,
          c.recorded_at, c.retracted_at
   ORDER BY c.valid_from, c.recorded_at
   ```

3. **Claims valid at time T** (`entity_id`, `at`):

   ```cypher
   MATCH (c:Claim)
   WHERE c.entity_id = $entity_id AND c.valid_from <= $at
     AND (c.valid_to IS NULL OR c.valid_to > $at)
     AND c.retracted_at IS NULL AND c.status <> 'QUARANTINED'
   RETURN c.claim_id, c.predicate, c.scope, c.value, c.status
   ORDER BY c.entity_id, c.predicate, c.scope
   ```

4. **Claims first recorded by time T** (`entity_id`, `at`; *not* an as-known
   snapshot—the returned status and other properties are current):

   ```cypher
   MATCH (c:Claim)
   WHERE c.entity_id = $entity_id AND c.recorded_at <= $at
   RETURN c.claim_id, c.predicate, c.scope, c.value, c.status, c.recorded_at
   ORDER BY c.recorded_at, c.claim_id
   ```

   To make the stored representation explicit: `c.value` is JSON text. For a
   historical snapshot, use
   `TemporalReader.value_known_at(slot, valid_T, known_T)`. It reconstructs
   recorded-time revisions from ruling before-images; no raw Cypher query
   returns historical Claim properties.

5. **Open conflicts**:

   ```cypher
   MATCH (a:Claim)-[r:CONFLICTS_WITH]-(b:Claim)
   WHERE r.status = 'OPEN' AND a.claim_id < b.claim_id
   RETURN a.claim_id, b.claim_id, r.reason
   ORDER BY a.claim_id, b.claim_id
   ```

6. **Dependents of a claim** (`claim_id`):

   ```cypher
   MATCH (dependent:Claim)-[r:DEPENDS_ON]->(source:Claim {claim_id: $claim_id})
   RETURN dependent.claim_id, dependent.status, r.strength
   ORDER BY dependent.claim_id
   ```

7. **Provenance chain** (`claim_id`):

   ```cypher
   MATCH (c:Claim {claim_id: $claim_id})-[:DERIVED_FROM]->(e:Evidence),
         (c)-[:ASSERTED_BY]->(a:Agent)
   RETURN c.claim_id, e.evidence_id, e.source_kind, e.source_id, e.content_ref,
          a.agent_id, a.display_name
   ORDER BY e.evidence_id, a.agent_id
   ```

8. **Quarantine list**:

   ```cypher
   MATCH (c:Claim)
   WHERE c.status = 'QUARANTINED' AND c.retracted_at IS NULL
   RETURN c.claim_id, c.entity_id, c.predicate, c.scope, c.value
   ORDER BY c.recorded_at, c.claim_id
   ```

9. **Rulings for a claim** (`claim_id`):

   ```cypher
   MATCH (c:Claim {claim_id: $claim_id})-[:RULED_BY]->(r:Ruling)
   RETURN r.ruling_id, r.action, r.reasons, r.policy_version, r.created_at
   ORDER BY r.created_at, r.ruling_id
   ```

10. **Overlapping windows in single-valued slots** (must return no rows):

    ```cypher
    MATCH (a:Claim)-[:USES_PREDICATE]->(p:Predicate {cardinality: 'single'}),
          (b:Claim)-[:USES_PREDICATE]->(p),
          (a)-[:ABOUT]->(e:Entity), (b)-[:ABOUT]->(e)
    WHERE a.claim_id < b.claim_id AND a.scope = b.scope
      AND a.status <> 'QUARANTINED' AND b.status <> 'QUARANTINED'
      AND coalesce(a.contested_only, false) = false AND coalesce(b.contested_only, false) = false
      AND (a.valid_to IS NULL OR a.valid_from < a.valid_to)
      AND (b.valid_to IS NULL OR b.valid_from < b.valid_to)
      AND a.retracted_at IS NULL AND b.retracted_at IS NULL
      AND a.valid_from < coalesce(b.valid_to, 253402300799999)
      AND b.valid_from < coalesce(a.valid_to, 253402300799999)
    RETURN e.entity_id, p.name, a.scope, a.claim_id, b.claim_id
    ORDER BY e.entity_id, p.name, a.scope
    ```

The executable strings are in `temporal_graph_memory.schema_queries`; the
integration test seeds a small graph and checks all ten result sets.
