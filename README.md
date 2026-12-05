# Temporal Graph Memory

Temporal graph memory backed by FalkorDB, with a FastAPI service and a React review dashboard.

## Run the dashboard

Use Python 3.11+, Node 22.12+ with npm, GNU Make, and a running Docker engine.
From the repository root, install dependencies once with `make setup` and `npm ci`.
Then run these commands in two terminals.

```sh
make run-api
```

```sh
npm run dev
```

Open the [dashboard](http://127.0.0.1:5173). The API target starts FalkorDB and
waits for it to be healthy. Vite forwards `/api` requests to port 8000. The
[OpenAPI explorer](http://127.0.0.1:8000/docs) includes ingestion, recall,
history, review actions, rulings, undo, cascade reports, demo seeding, and health.
`npm run build` type-checks and builds the dashboard.

### Manual click-through

1. Click **Seed demo**. Each click adds an independent Atlas entity with five
   slots and selects its Python version timeline.
2. Compare **Valid time** and **Recorded time**. Python 3.10, 3.11, and 3.12
   have three effective intervals. Recorded time also shows what the graph
   believed before each migration report. Expand **Exact interval timestamps**
   to inspect the UTC boundaries.
3. In **Decision feed**, find the **replace** ruling for `python_version` at
   revision 2. Click **Cascade**. Follow Python 3.10 to the build team and
   then the platform team. The report marks them **NEEDS_RECOMPUTE** and
   **UNCERTAIN** respectively.
4. Open **Conflict queue**. Compare the service catalog's Postgres assertion
   with the deployment report's SQLite assertion. Enter a review reason and
   click **keep new**. The dispute leaves the queue.
5. In **Decision feed**, click **Undo** on the new **keep new** ruling.
   Return to **Conflict queue** to see the reopened dispute. The feed polls
   every five seconds and refreshes after local actions.
6. In **Quarantine**, release the separate `eu-west-1` claim. Return to
   **Timeline**, select `deploy_region`, and inspect its recorded history.
   The database challenger has a **Review dispute** action.

### API configuration

Set `MESHNO_API_KEY` before starting the API to require an `X-API-Key` header.
Enter it under **API access** in the dashboard or **Authorize** in Swagger UI.
The dashboard keeps the key in page memory. Set `MESHNO_CORS_ORIGINS` to a
comma-separated origin list. Defaults permit localhost and 127.0.0.1 on port 5173.
Set `FALKORDB_GRAPH` to choose the database graph (default `memory`).

REST errors use `{"error":{"code":"…","message":"…"}}`. Recall returns
model-safe context. History, conflicts, and quarantine expose the original
claim values for human review. Cascade reports record the dependency edges
and strengths at decision time. For older reports, the dashboard combines
the stored node statuses with the available graph edges.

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
