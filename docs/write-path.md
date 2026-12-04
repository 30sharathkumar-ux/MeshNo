# Transactional writes

Use the service with a connected store. Schema migration 2 installs the unique constraints for slot revisions and request receipts. Load a domain registry once or supply an existing registry to the writer. Supply trust and explicit-user evidence classifications from the trusted caller.

```python
from pathlib import Path

from temporal_graph_memory.config import Settings
from temporal_graph_memory.decision_engine import Policy
from temporal_graph_memory.graph_store import FalkorDBGraphStore
from temporal_graph_memory.predicate_registry import PredicateRegistry
from temporal_graph_memory.schema import apply_migrations
from temporal_graph_memory.writes import ClaimWriter, IngestRequest

store = FalkorDBGraphStore(Settings.from_env())
store.connect()
try:
    apply_migrations(store)
    registry = PredicateRegistry.from_yaml(store, Path("settings/predicates.yaml"))
    writer = ClaimWriter(store, Policy.load(Path("settings/rulings.yaml")), registry)
    result = writer.ingest_claim(
        IngestRequest(
            idempotency_key="deploy-42/runtime",
            entity="build-service",
            attribute="python_version",
            scope={"env": "prod"},
            value="3.12",
            effective_from=1_735_689_600_000,
            agent_id="release-reader",
            source_kind="document",
            source_id="deploy-42",
        )
    )
    print(result.model_dump())
finally:
    store.close()
```

The result includes the action, ruling ID, slot revision, primary claim ID, reasons, and IDs of created or updated claims. An ASK also includes the conflict ID, question, and options. Claims are located by canonical entity ID, predicate, and scope. Evidence identity combines source kind and source ID.

| Decision | Changes committed with the ruling |
|---|---|
| COEXIST | Insert the assertion with its effective interval and provenance. |
| REPLACE | End the predecessor at the effective start, insert the successor, and add a RETIRES edge. A temporary replacement creates a continuation with the predecessor's provenance. |
| MODIFY | Apply the interval change and connect the more specific claim to its predecessor with REFINES. |
| NOOP | Record the new evidence and agent on the ruling and link the matched claims to it. An empty interval can produce a ruling without a matched claim. |
| QUARANTINE | Create a quarantined claim with the decision reasons and provenance. |
| ASK | Retain the challenger in quarantine pending review and connect it to each disputed incumbent with an OPEN conflict edge. |

## Concurrency and retries

Each ingest reads the slot revision before loading candidate intervals. It classifies using that snapshot, then submits one parameterized graph query. The query checks the expected next revision, request receipt, and predicate definition. It writes the ruling, provenance, claim edits, relationships, and receipt together. Database uniqueness on `Ruling.turn_key` and `Ruling.request_key` enforces the guards across connections. Unknown predicates eligible for automatic registration are created inside the same query.

On contention the writer reloads candidates and recomputes the ruling, with four attempts by default. `WriteContention` signals an exhausted ingest or a competing human review. Retry an ingest with its original key and payload, including after a lost commit reply. A replay returns the original result even after undo. Reusing a key for another payload raises `KeyReuse`.

## Review and undo

Call `writer.resolve_conflict(conflict_id, choice, note)` with a nonblank reason. The method records the note on a new ruling and closes the open conflict.

- `keep_new` promotes the challenger and closes the disputed incumbents at the challenger's effective date. The writer checks the current timeline before changing it.
- `keep_old` leaves the challenger quarantined and records the rejection.
- `keep_both` promotes the challenger as an explicit contested alternative. Its `contested_only` flag keeps the accepted single-valued interval unique. The `KEEP_BOTH` conflict edge identifies both values for disclosure after the review queue closes.

Call `writer.undo_ruling(ruling_id)` in reverse order within a slot. Undo restores saved field values and conflict status, retracts newly created claims and continuation intervals, and marks reversed retirement and refinement edges with `reversed_by`. A REVERSES edge connects the reversal ruling to its original. The physical revision always increases, while the logical head returns to the previous ruling. Other slots can advance independently.

Invalid request fields raise Pydantic validation errors. Invalid values and intervals raise `InvalidWrite`. Registry errors distinguish unknown predicates and invalid scopes. `MissingRecord` identifies unknown ruling or conflict IDs. `ReviewUnavailable` reports closed conflicts, changed incumbents, out-of-order undo, or a ruling without before-images. A transport failure can leave commit acknowledgement unknown. The stored receipt resolves that uncertainty on retry.

The concurrency contract covers writers using this service against a migrated graph. Before-images support reversal and audit. Full recorded-time reconstruction belongs to the bi-temporal query phase.
