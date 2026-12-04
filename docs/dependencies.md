# Dependencies and cascade reports

Call `writer.depends_on(dependent_claim, supporting_claim, strength)` with claim
IDs. Strength is a number from 0 through 1. Repeating a declaration updates the
strength on the existing edge. The supporting claim must be active. Distinct
claims can form cycles.

## Worked example

A build image was tested against Python 3.12. Its deployment guide includes the
image's runtime requirements. Given the three claim IDs, record these links:

```python
writer.depends_on(image_id, runtime_id, 0.90)
writer.depends_on(guide_id, image_id, 0.50)
```

Ingesting Python 3.13 for the same single-valued runtime slot retires 3.12
at the change's effective date. The replacement ruling and the following
changes commit in the same database query.

| Claim | Dependency depth | Previous status | New status | Reason |
|---|---:|---|---|---|
| Build image | 1 | ACTIVE | NEEDS_RECOMPUTE | Lost its 0.90 runtime dependency |
| Deployment guide | 2 | ACTIVE | UNCERTAIN | Lost its 0.50 image dependency |

Read `writer.run_cascade(replacement.ruling_id)` to get the recorded result.
The report includes the triggering ruling, root IDs, effective time, policy
settings, affected and skipped claims, reasons, and truncation flag. Reading it
again returns the original report, including after a clear or undo.

If a second active validation claim also supported the image at strength 0.75,
the default policy would leave both the image and the guide active. The
alternative must cover the impact time. For a later-starting dependent, that
is the start of its interval. For a dependent already valid when the root
lost support, it is the effective time of the loss. Expired intervals,
quarantined claims, and contested-only alternatives cannot supply that support.

## Policy and recovery

The `cascade` section in `settings/rulings.yaml` sets the following defaults.

| Setting | Default | Behavior |
|---|---:|---|
| strong | 0.80 | Strength at or above this value requires recomputation |
| medium | 0.40 | Medium edges produce UNCERTAIN; weaker edges produce STALE |
| alternative_minimum | 0.60 | Minimum strength for independent active support |
| max_depth | 8 | Direct dependents are at depth one |
| max_nodes | 256 | Cap on inspected dependents, including skipped claims |

Traversal discovers dependents breadth-first with stable claim-ID ordering.
Each inspected claim gets one report entry. Multiple lost paths use the
strongest lost incoming edge. A cycle needs independent active support to
protect its members. Existing dependency flags can escalate. A weaker
invalidation preserves a stronger existing flag.

`writer.quarantine_claim(claim_id, reason)` also triggers the cascade.
After rebuilding the image, call
`writer.clear_dependency_status(image_id, "Rebuilt and tested on 3.13", recomputed=True)`.
Alternatively, declare a qualifying active source and call
`clear_dependency_status(image_id, "Verified replacement validation")`.
Clear each affected claim after its own evidence or recomputation is ready.
These status changes have rulings and recorded-time history.

Cross-slot changes receive per-slot audit rulings linked to the trigger.
A graph revision check detects writes and dependency edits made during
planning. Ingest retries a stale plan. An explicit review operation can raise
`WriteContention` and be retried. Undo of the trigger restores its dependent
changes together when the affected slots are still at those rulings.

A truncated report covers only the inspected portion of the graph. Unvisited
claims retain their status. The flag also records a depth cutoff. The node cap
limits the number of dependent claims materialized, while the database still
examines adjacency and supporting edges to find those claims.
