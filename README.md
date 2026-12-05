# Temporal Graph Memory

Temporal graph memory backed by FalkorDB, with a FastAPI service and a React review dashboard.

Each assertion has a scoped identity, provenance and validity window. A decision engine records why a claim was accepted, refined, quarantined or sent for review. Overwrite memory discards the earlier state. An append-only latest-wins store keeps the records but can choose a late historical report as the current value and leave contradictions undisclosed. Meshno keeps both valid-time and recorded-time history and tracks the dependencies affected by a change.

## Architecture

```mermaid
flowchart LR
  Agent[Agent or MCP host] --> MCP[MCP stdio server]
  UI[React dashboard] --> API[FastAPI REST]
  MCP --> Writer[Claim writer and policy]
  API --> Writer
  MCP --> Recall[Intent-routed recall]
  API --> Recall
  Writer --> Cascade[Dependency cascade]
  Writer --> Graph[(FalkorDB graph)]
  Cascade --> Graph
  Recall --> Graph
```

The writer classifies an incoming assertion against its scoped slot, commits the ruling and claim changes, and records cascade results. Recall reconstructs claim history and discloses relevant conflicts.

## Screenshots

- **Timeline placeholder** — insert a screenshot of the valid and recorded time toggle and claim intervals.
- **Decision and cascade placeholder** — insert a screenshot of the ruling feed and affected dependency graph.
- **Review placeholder** — insert a screenshot of the conflict queue and quarantine view.

The [three-minute demo script](docs/demo-script.md) gives exact actions and narration. The [design notes](DESIGN_NOTES.md), [limitations](LIMITATIONS.md), and [design pillar checklist](docs/design-pillars.md) accompany the demo. License recommendations and third-party attribution are in [NOTICE](NOTICE.md).

## Run the demo

From the repository root, with Python 3.11+, Node.js 22.12+, GNU Make and Docker Compose installed, start Docker and install the dependencies once.

```sh
make setup
npm ci
```

Run `make run-api` in one terminal and `npm run dev` in another. The API target starts FalkorDB and waits for it to become healthy. Open the [dashboard](http://127.0.0.1:5173) or the [interactive API reference](http://127.0.0.1:8001/docs). Vite proxies dashboard requests to port 8001.

### Manual click-through

1. Click **Seed demo**. Each click creates and selects a fresh Atlas entity. Its `python_version` timeline shows versions 3.10, 3.11 and 3.12.
2. Switch from **Valid time** to **Recorded time** to see when the graph learned about each migration. Expand **Exact interval timestamps** to inspect UTC boundaries.
3. Open **Decision feed**. Inspect the reasons and policy version on the `python_version` **replace** ruling at revision 2. Click its **Cascade** button. The retired 3.10 claim leads to Build team (**NEEDS_RECOMPUTE**) and Platform team (**UNCERTAIN**).
4. Open **Conflict queue**. Compare the source and agent for the Postgres and SQLite claims. Enter a review reason and choose **keep new**. The dispute leaves the queue.
5. In **Decision feed**, click **Undo** on the **keep new** ruling. The dispute reappears in **Conflict queue**, where you can try **keep old** or **keep both**. To watch live updates, keep the feed open in a second tab on the same entity. It refreshes every five seconds.
6. In **Quarantine**, click **Release** on `eu-west-1`. It leaves quarantine. Return to **Timeline**, select `deploy_region`, and inspect its recorded history.

### REST configuration

Set `MESHNO_API_KEY` before startup to require the `X-API-Key` header. Use **API access** in the dashboard or **Authorize** in Swagger UI to enter it. The dashboard keeps the key in page memory. Set `MESHNO_CORS_ORIGINS` to a comma-separated list of allowed origins. The defaults allow localhost and 127.0.0.1 on port 5173.

The [OpenAPI schema](http://127.0.0.1:8001/openapi.json) includes request and response models for ingestion, recall, history, conflict resolution, quarantine, release, rulings, undo, cascade reports and health. API errors use `{"error":{"code":"...","message":"..."}}`.

### MCP setup

With FalkorDB running and the package installed, add this to Claude Desktop's `claude_desktop_config.json` or Cursor's `.cursor/mcp.json`. Replace the executable path with the absolute path to the Python interpreter used by `make setup`.

```json
{
  "mcpServers": {
    "meshno": {
      "command": "C:/absolute/path/to/python.exe",
      "args": ["-m", "temporal_graph_memory.mcp_server"],
      "env": {"FALKORDB_GRAPH": "memory", "MESHNO_AGENT_ID": "my-agent"}
    }
  }
}
```

The [MCP guide](docs/mcp.md) covers host-specific paths, tools and an example exchange.

The [hardening audit](docs/hardening-audit.md) records coverage, security evidence, failure behavior and the 10,000-claim benchmark.

## Local development

### Offline Server A evaluation

Run `python -m evaluation` with FalkorDB running on loopback port 6379.
The suite uses local settings and creates and removes a unique graph per case.
It requires no internet service or LLM. The real adapter calls the production
writer and scores recall packets. The in-memory adapter scores policy decisions
and its own revision projection. Rules-lite ignores scope and dependencies and
selects by recording time with a ten-tick penalty for chat sources.

The command prints all five rows and writes `evaluation-report.json` with each
expected and observed result. Use `--scenario late-history` to replay one case
or `--report PATH` to select the output. Either temporal adapter failing a case
gives a nonzero exit after the report is written. The nine project-derived
fixtures include three additional equal-date disagreements requiring review.

Each fraction counts exact matches over eligible checks. Current-state checks
compare the accepted values per scoped slot. Action checks compare every write.
Disclosure requires both disputed claim IDs. Stale detection requires the affected ID
and status. Clean-slot controls also gate the case. Provenance requires the
complete set of agent/source pairs. History checks independently specify valid
and recorded cutoffs, including the migration boundary and the late backfill.

Overwrite retains one record per scoped slot. Append retains every record and
returns the most recently received eligible value. Both respect query cutoffs.
Insertions count as COEXIST and replacement of a winner counts as REPLACE.
Append can recover earlier records and corroborating sources, but selects the
late archive entry as current. Both baselines silently select the database
challenger and miss the retired support's impact on the build team.

For an external harness, implement `MemoryAdapter` from `evaluation.scenarios`.
Its `ingest` method returns a decision action, `link` records a weighted dependency,
and `observe` returns values, disputed alternatives, `claim_id/status` strings or
`agent/source` strings for the requested metric and time cutoffs. Return an empty
tuple for an empty result. Call `evaluation.runner.evaluate(adapter_factory)` for
the complete report, or `run_case(case, adapter)` for individual check objects.
The factory supplies a fresh instance for every case.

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

Configuration is read from environment variables: `APP_ENV`, `LOG_LEVEL`,
`FALKORDB_HOST`, `FALKORDB_PORT`, and `FALKORDB_GRAPH`. Defaults are suitable
for local development. Do not put credentials or production secrets in this
repository.

Graph queries take a separate parameter mapping and use FalkorDB's `$name`
parameter syntax; do not interpolate values into query strings. Batch execution
is ordered and fail-fast. FalkorDB does not expose a graph-query transaction
through this client interface, so a failed batch cannot roll back earlier
queries.
