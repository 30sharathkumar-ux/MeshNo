# Temporal Graph Memory

Python 3.11+ scaffold for a temporal graph memory service backed by FalkorDB.

## Local development

Install dependencies, start FalkorDB, then run the test suite:

```sh
make setup
make up
make test
```

`make up` waits until FalkorDB reports healthy. The integration smoke test uses
the default local connection (`127.0.0.1:6379`, graph `memory`).

Other tasks:

```sh
make down
make lint
make type-check
make run-api
make run-mcp
```

The graph model, migration behavior, invariants, indexes, and parameterized
Cypher examples are documented in [docs/schema.md](docs/schema.md). The API and
MCP server apply graph migrations at startup.

The [MCP host guide](docs/mcp.md) includes Claude Desktop and Cursor configuration,
tool contracts, and a transcript of a conflict resolved through the stdio plugin.

## Predicate registry

Load the software-ops definitions into a running FalkorDB instance.

```sh
python -m temporal_graph_memory.predicate_registry settings/predicates.yaml
```

Calling `PredicateRegistry.from_yaml(store, path)` loads the same definitions and
applies the YAML's `unknown_policy` to that registry instance. Use `reject` to
raise `UnknownPredicateError`, `ask` to raise `PredicateChoiceRequired` with a
question for the caller, or `auto-register` (the default) to create an unscoped
multi-valued string predicate and log a warning.

`resolve_slot` returns a `SlotKey` and its stored definition. Slot keys casefold
and collapse whitespace in the entity, attribute, scope keys, and scope values.
Scope dimensions must be declared by the predicate. The empty scope is `{}`.
Claim producers should store the key's `entity`, `attribute`, and `scope_json`.

`validate_claim_window` applies the stored cardinality to the existing temporal
overlap check. Change `cardinality: single` to `cardinality: multi` and reload the
YAML to allow overlapping values in that slot. Reloading upserts the listed
definitions and leaves existing claims and unlisted definitions intact. Value
types, comparators, and policy hints are available to the decision engine.

The [decision table](docs/decision-table.md) describes the pure classifier,
versioned policy, time-window edits, optional judge, and ruling persistence.
Run `python -m pytest tests/test_decision_engine.py -q` with FalkorDB running
to check the policy table and graph round trips for all six actions.

## Transactional writes

See the [trust and quarantine guide](docs/trust.md) for identity configuration,
operator review, and the model-facing memory renderer.

The [dependency guide](docs/dependencies.md) covers declaring support, cascade
reports, policy thresholds, and restoring a dependent claim to active status.

The [bi-temporal query guide](docs/temporal.md) covers valid-time and
recorded-time reads, corrections, and gaps in the timeline. Historical
recorded-time snapshots use `TemporalReader.value_known_at`; the schema's
`claims_first_recorded_by` Cypher example is only an original-recording filter
and does not reconstruct past node state.

After connecting a graph store and applying migrations, use `ClaimWriter` for
ingestion, conflict resolution, and undo. The [write path guide](docs/write-path.md)
covers the Python interface, revision checks, retries, and reversal behavior.
Run `python -m pytest tests/test_writes.py -q` with FalkorDB running to exercise
the write service against an isolated graph.

Run the Server A write-path walkthrough against FalkorDB with
`python scripts/demo_server_a.py`. It uses the `server_a_demo` graph by default
and leaves its uniquely named demo records in that graph. Override the dates or
graph with `--effective-date YYYY-MM-DD`, `--reported-date YYYY-MM-DD`, and
`--graph GRAPH_NAME`.

## Intent-routed recall

`RecallPlanner(store).recall(slot, "What database did we use on 2026-06-01?")`
returns a `ContextPacket`. Use `packet.claims` for structured inspection and
`packet.text` for the model-facing rendering. NOW reads the current slot.
AS_OF reads the effective instant requested. WHY_CHANGED includes the slot's
rulings oldest first. CONFLICTS reads claims linked by disputes. Pass
`known_at` in epoch milliseconds to reconstruct what was known at that time.
Keyword and date rules run first. Supplying an `IntentClassifier` enables
classification of otherwise unrecognized questions.

The text budget reserves space for the IDs and labels of both sides of every
relevant dispute. Quarantined values stay hidden. If the labels alone exceed
`token_budget`, `BudgetTooSmall.required` gives the minimum. The structured
packet keeps all rows when text is truncated. The default counter uses UTF-8
bytes as a conservative estimate. Pass a model tokenizer's counting function
as `count_tokens` for its exact token count.

Configuration is read from environment variables: `APP_ENV`, `LOG_LEVEL`,
`FALKORDB_HOST`, `FALKORDB_PORT`, and `FALKORDB_GRAPH`. Defaults are suitable
for local development. Do not put credentials or production secrets in this
repository.

Graph queries take a separate parameter mapping and use FalkorDB's `$name`
parameter syntax; do not interpolate values into query strings. Batch execution
is ordered and fail-fast. FalkorDB does not expose a graph-query transaction
through this client interface, so a failed batch cannot roll back earlier
queries.
