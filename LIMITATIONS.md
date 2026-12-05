# Limitations

- Classification uses registered normalizers, comparators and deterministic rules. It does not understand arbitrary prose or establish real-world truth.
- The LLM judge is disabled by default. When enabled, its advice is optional and does not decide the write. A judge integration needs its own timeout.
- Cascades are bounded by the configured depth and node limits. A report can be truncated and must be inspected before assuming every dependent was reached.
- The demo uses one FalkorDB node. Replication, failover, backup and production deployment are outside this package.
- API key authentication is optional and disabled unless configured. The dashboard and human review endpoints expose raw claim values.
- Prompt-injection filters are heuristic. Model-facing projections withhold untrusted prose, so they can omit useful detail.
- The offline evaluator uses nine project-derived cases because the six assignment scenarios were not supplied. Its in-memory adapter models a subset of the write path.
- The dashboard polls for updates. The current decision feed loads at most 200 rulings for an entity.
- Recorded-time provenance for claims inherited through resumed intervals and legacy records depends on the available audit links. Older cascade reports may use current dependency edges.
- The performance report is a serial local smoke test and does not predict concurrent throughput.
