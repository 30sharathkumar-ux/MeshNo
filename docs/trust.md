# Trust, quarantine, and memory rendering

The writer loads the packaged `trust.yaml` when constructed. Set
`MESHNO_TRUST_CONFIG` to another YAML path or pass a validated `TrustSettings`
instance. Bind agent IDs under `agents` and source identities under `sources`.
For example, a source mapping can bind `document:deploy-manifest` to `verified`.
The calling application supplies authenticated identities and the operator's
audit identity through `ClaimWriter(..., actor="ops-reviewer")`.

Admission takes the minimum of the submitted confidence, agent cap, evidence
cap, and any additional caller cap. Decision rules can lower this further.
The shipped caps are 1.0 for verified, 0.90 for standard, 0.55 for low, and
0.20 for untrusted. Unknown identities use standard. The weaker configured
rank controls the trust tie-breaker. Assertion input cannot promote a source.
The Agent and Evidence nodes record their tier, and each new claim retains
its admission-time tiers. Migration 4 labels existing provenance nodes.
It preserves historical admission decisions. Graph confidence values round
down to FalkorDB's output precision; subnormal scores are stored as zero.

**Retrieval order follows time and stable identity.** A conservatively labeled
source can be the only witness to a historical event. Ranking by tier or capped
confidence could bury that evidence twice. Accepted claims remain retrievable
regardless of tier. Quarantine is a separate, explicit admission state.

## Review

- `writer.quarantine(claim_id, reason)` saves the previous status, actor, recorded
  timestamp and reason. The quarantine triggers the ordinary dependency cascade.
- `writer.quarantine_list()` lists unretracted claims currently in quarantine.
  `TemporalReader.history(slot)` includes their historical quarantine revisions.
  An open dispute can still disclose a quarantined participant's ID as
  CONTESTED. Its value stays hidden in both the recall packet and model context.
- `writer.release(claim_id, reason="Released after review")` records an operator
  ruling and restores the previous status and valid start. For single-valued
  slots it bounds the interval at the next accepted value. An occupied start
  or an unresolved dispute requires conflict review. Release preserves the
  confidence cap, the review flag, and previous audit records.

## Reading memory into an agent

Use `TemporalReader.model_context(slot, valid_T, known_T=None)` for model
input. It emits an untrusted-data JSON object and applies the same text policy
to values, entity names, attributes, and scope components. Short scalar tokens
can pass through. Free-form prose, control characters and role-like markup are
withheld. Recognized instruction patterns also mark the assertion for review.
Human history retains the original value for inspection. The optional judge
abstains when its input would require unrestricted text. Detection is heuristic;
the conservative scalar-only renderer operates independently of detection.
