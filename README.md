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

Configuration is read from environment variables: `APP_ENV`, `LOG_LEVEL`,
`FALKORDB_HOST`, `FALKORDB_PORT`, and `FALKORDB_GRAPH`. Defaults are suitable
for local development. Do not put credentials or production secrets in this
repository.

Graph queries take a separate parameter mapping and use FalkorDB's `$name`
parameter syntax; do not interpolate values into query strings. Batch execution
is ordered and fail-fast. FalkorDB does not expose a graph-query transaction
through this client interface, so a failed batch cannot roll back earlier
queries.
