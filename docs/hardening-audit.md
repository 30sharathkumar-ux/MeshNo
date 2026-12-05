# Hardening audit

## Verification and branch coverage

On 5 December 2026 the local CI commands passed with Python 3.11, the constrained dev dependencies and a real FalkorDB container. The full suite passed 197 tests. Both temporal evaluation adapters passed 9/9. Ruff, mypy and the dashboard production build passed. These are local results for the working tree. The hosted workflow runs on push or pull request.

| Measurement | Before | After |
| --- | ---: | ---: |
| Decision engine branch outcomes | 69/74 | 74/74 |
| Cascade branch outcomes | 29/36 | 36/36 |
| Temporal reader branch outcomes | 27/44 | 44/44 |
| Whole package branch outcomes | 455/620 | 489/622 |
| Whole package executed statements | 1,896/2,196 | 1,938/2,204 |
| Whole package combined statement and branch coverage | 83.5% | 85.9% |

Originally untested paths, grouped by behavior:

- Decision engine (lines 64, 83, 121-124, 154-159). Reject inverted severity thresholds, duplicate tie breakers, nonnumeric or unordered/nonfinite ranges, incompatible scope, and repeated candidate IDs. Tests exercise the classifier and policy validators. [Decision tests](../tests/test_decision_engine.py)
- Cascade (lines 108, 116-125, 138-141, 153-155). Ignore out-of-window support, stop propagation through a non-active protected node, propagate independent protection over strong edges, discover a second support path through a spared node, and hit the effective depth cap with both visited and unseen downstream nodes. Tests build these graphs in FalkorDB. [Cascade tests](../tests/test_cascade.py)
- Temporal reader (lines 50, 97-98, 142-143, 168-182, 237-263). Exercise model serialization, malformed store rows, missing recorded-time history, reversed gap windows, quarantined gaps, claims predating rulings, and legacy undo for creation, replacement, refinement, coexistence and missing before-images. Tests supply historical result rows to the production reader. [Temporal tests](../tests/test_temporal_audit.py)

To reproduce, run the following with FalkorDB running. Coverage measures Python in the pytest process. In particular, the stdio MCP subprocess is outside this measurement.

```sh
python -m coverage run --branch --source=temporal_graph_memory -m pytest
python -m coverage report -m
python -m coverage report --include="*decision_engine.py,*cascade.py,*temporal.py" --fail-under=100
```

## Ingest properties

Hypothesis generates Unicode values for a real write/read round trip and verifies identical retry receipts, rejection of changed payloads under the same idempotency key and a single stored revision. Generated dates cover text, booleans, floats and integers against the signed 64-bit epoch contract. Oversize values of up to 100,000 characters must fail at both the public input model and native writer boundary. REST additionally rejects repeated JSON object keys, including nested scope keys, before writing. The 2,048-character writer limit also applies to direct Python callers. [Property tests](../tests/test_ingest_properties.py) and [REST tests](../tests/test_api.py)

## Security review

- [x] **Cypher binding.** Reviewed production graph-store calls, query constants, migration commands and demo writes. Every application query carrying request data passes it in a parameter mapping. Constant queries such as the health probe use an empty mapping. The registry interpolates only a fixed choice of two assignment clauses. DDL uses driver methods with schema-defined identifiers. The low-level Python graph-store interface accepts trusted query text. [Driver](../src/temporal_graph_memory/graph_store.py), [registry](../src/temporal_graph_memory/predicate_registry.py), [write queries](../src/temporal_graph_memory/write_queries.py)
- [x] **Stored instructions.** Model-facing claims, provenance and identifiers pass through bounded scalar rendering. Untrusted prose is withheld. The optional judge checks its inputs, and cannot select a write action. The dashboard and human-review endpoints expose raw data for review. Downstream clients must use model-facing recall for agent context. [Admission tests](../tests/test_admission.py), [ruling tests](../tests/test_decision_engine.py)
- [x] **Traversal bounds.** Cascade discovery visits each ID once and requests at most the remaining node allowance plus one per level. Default limits are eight levels and 256 dependent nodes. Reports expose truncation. No application Cypher query uses an unrestricted variable-length dependency path. The cap bounds visited nodes, while dense edge sets, slot histories and the unpaginated review lists can still make reads expensive. [Planner](../src/temporal_graph_memory/cascade.py), [policy](../settings/rulings.yaml)
- [x] **REST access.** When configured, the app-wide API-key dependency checks the header using constant-time comparison. Without a configured key, access is anonymous by design. The development server and database use loopback. Swagger and the schema are public. CORS is independently configurable and does not authenticate requests. [API](../src/temporal_graph_memory/api.py), [authenticated integration test](../tests/test_api.py)
- [x] **Secrets.** The server reads the key from the environment and the dashboard holds it in page memory. The tracked-file check found no credential filenames, private-key headers, AWS access-key IDs or GitHub classic-token matches. This check covered the current tracked tree. It cannot establish that all arbitrary strings or repository history are secret-free. [Dashboard](../dashboard/main.tsx), [ignore file](../.gitignore)
- [x] **Dependency pinning.** Setup and CI constrain Python runtime and dev dependencies to exact resolved versions. The wheel backend is pinned. The JS build uses npm ci and the integrity-bearing lockfile. Compose and CI use the same immutable FalkorDB digest. CI actions use commit SHAs with read-only repository access. Python constraints are version pins without artifact hashes. [Constraints](../requirements-ci.txt), [npm lock](../package-lock.json), [workflow](../.github/workflows/ci.yml)

## Latency smoke test

Run `python -m evaluation.performance` against loopback FalkorDB. It owns a disposable graph, checks the 10,000 stored claims, verifies the returned values and cascade size, and deletes the graph in a finally block. The workload performs ten successive writes on each of 1,000 slots. Recall reads ten revisions per slot. The cascade workload plans an eight-dependent chain in the populated graph.

Measured on Windows, Python 3.11.15, Core i5-13450HX, Docker Desktop Linux engine, 16 logical CPUs available and approximately 7.6 GiB Docker memory. One serial local run, wall-clock client latency. Setup and dependency creation are excluded. Cache state was uncontrolled, and other local services were running.

| Operation | Samples | Median | p95 |
| --- | ---: | ---: | ---: |
| Write including classification and atomic commit | 10,000 | 13.533 ms | 21.686 ms |
| Structured recall via real-store adapter | 100 | 16.331 ms | 17.828 ms |
| Cascade planning, including graph reads | 100 | 20.182 ms | 30.312 ms |

Cascade latency measures dependency discovery and status computation. Persisting those changes adds commit cost. These measurements do not estimate concurrent throughput or HTTP latency.

### Three largest measured query costs

Ranked by cumulative client time across this workload. These include serialization, transport and database execution. The proposed fixes need separate before/after timing.

| Query | Calls | Total | Candidate fix |
| --- | ---: | ---: | --- |
| Atomic COMMIT | 10,000 | 70.70 s | Profile the common insertion and replacement plans. Elide subqueries for empty mutation lists in fixed query variants while retaining epoch, receipt, overlap and endpoint guards in the same atomic commit. |
| Reverse dependency discovery | 9,000 | 18.86 s | Test an indexed root lookup per frontier ID before expanding incoming edges. Most replacements here had zero dependents. Preserve the extra-row truncation check. |
| Slot candidate snapshot | 10,000 | 12.30 s | Profile a composite slot lookup and an explicit projection of required fields. Preserve historical predecessors, successors and before-images used for late writes and undo. |

## Failure modes

| Failure | Observable behavior | Recovery |
| --- | --- | --- |
| DB unavailable at startup | Service initialization connects and migrates before serving. Startup fails if the graph cannot be opened. Compose waits for database health. | Restore the database and restart the host. |
| DB lost during a request | A failed health probe or Redis exception yields HTTP 503 with the structured store-unavailable error. A dropped connection can leave the caller uncertain whether its last write committed. | Retry ingestion with the identical payload and key. An existing receipt returns the original result. A reused key with a different payload yields HTTP 409. |
| Ambiguous equal-trust assertions | The default policy emits ASK, preserves the incumbent and creates a reviewable dispute. Recall discloses the contested IDs. | Review the evidence and submit keep-new, keep-old or keep-both with a reason. |
| Optional judge unavailable | The default policy disables the judge. For an enabled judge, transport failures covered by OSError and schema-invalid advice produce undetermined advice while the deterministic ASK stands. | Continue with operator review. An external judge implementation must supply its own timeout. An unrelated uncaught implementation error can still fail the request. |

Implementation evidence: [REST error mapping](../src/temporal_graph_memory/api.py), [write receipts](../src/temporal_graph_memory/writes.py), [judge handling](../src/temporal_graph_memory/rulings.py).
