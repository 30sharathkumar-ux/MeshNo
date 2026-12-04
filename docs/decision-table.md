# Meshno decision table

The caller supplies an assertion, the accepted claim intervals visible in one recorded-time snapshot, and the predicate definition returned by the registry. Include historical intervals and future starts for the slot. Exclude retracted revisions and quarantined candidates. Supply authenticated evidence types and trust tiers at this boundary. The default tier for an unspecified incumbent is 1.

`classify(new_claim, existing_claims, registry)` consumes an in-memory mapping keyed by canonical attribute. `decide(relation, trust, policy)` returns the action and planned interval edits. Both functions can be replayed offline.

| Condition in evaluation order | Relation | Action under meshno-1 |
|---|---|---|
| Capped confidence below 0.45 | Any | QUARANTINE |
| Incoming interval is empty | UNRELATED | NOOP |
| Several accepted incumbents occupy one single-valued slot at the effective date | CONTRADICTS | ASK |
| A value already present at the effective date matches after normalization | SAME | NOOP |
| A registered comparator confirms a strict refinement of exactly one incumbent | REFINES | MODIFY |
| An independent value is allowed by cardinality | UNRELATED | COEXIST |
| Only other scopes are occupied | SCOPED_COEXIST | COEXIST |
| Empty slot, unrelated entity or attribute, or a gap in history | UNRELATED | COEXIST |
| An incoming single-slot assertion wins precedence and reaches 0.70 confidence | SUPERSEDES or CONTRADICTS | REPLACE |
| The incumbent wins precedence, or the incoming winner falls below 0.70 | SUPERSEDES or CONTRADICTS | QUARANTINE |
| No enabled rule selects a winner | SUPERSEDES or CONTRADICTS | ASK |

**Precedence.** Evaluate the enabled rules in YAML order. The shipped order compares explicit effective dates, then trust tiers, then explicit user assertions. The first unequal comparison decides. A message or document alone carries ordinary precedence. An inference alone cannot establish a later change by date under the default policy. An unresolved tie produces a question naming the slot, scope, and time, with `keep_new`, `keep_old`, and `keep_both` choices. Operators can route ambiguity to reversible quarantine instead.

**Confidence.** Use the minimum of submitted confidence, the caller-supplied trust cap, and relation confidence. A later dated change has a rule score of 0.95. Exact rule evaluations score 1.0, including a confirmed disagreement. These scores describe the classification. The thresholds are starting policy choices.

**Comparators.** Version refinement requires a complete dotted numeric component boundary. For example, 3.12.4 refines 3.12, while 3.120 does not. Numeric ranges use finite decimal bounds written as `low..high` and refine by proper containment. A malformed range raises a validation error. In a multi-valued slot with multiple possible refinement parents, an independently admissible value coexists and the engine leaves the parent choice open.

**Time.** Timestamps are UTC epoch milliseconds and intervals are half-open. If effective time is missing, recorded time supplies the start and the decision sets `date_inferred`. By default this fallback cannot win the date tie-breaker. For REPLACE and MODIFY the target closes at the incoming start. When starts are equal, the previous interval becomes empty in the new snapshot. A historical insertion before the first known value ends at that value's start. For a temporary replacement ending inside its predecessor's interval, `resume_target_at` identifies where to restore the predecessor. For example, replacing part of [10, 40) with [20, 30) closes the predecessor at 20 and resumes it at 30.

**Persistence.** Load the shipped policy with `Policy.load(Path("settings/rulings.yaml"))`. Call `evaluate_and_record(store, incoming, candidates, {definition.name: definition}, trust, policy)` with a connected graph store. Each result creates or retrieves one Ruling, including NOOP and ASK. Its SHA-256 identity covers the assertion, sorted candidates, full predicate definition, policy, and trust snapshot. The stored record carries reasons, target IDs, interval edits and any review question. Creation time uses the assertion's recorded timestamp. Replaying identical inputs returns the first persisted ruling, including its original advice.

**Optional judge.** Inject a `RelationJudge` and enable it in YAML to attach a suggested classification and resolution to an ASK ruling. The bundled stub abstains. Advice is validated against the [strict JSON contract](judge-advice.schema.json). Transport failures and invalid responses leave the question available for human review.

Phase 4 persists the ruling. Applying the interval edits, refinement edge, and claim status together belongs to the transactional ingestion phase.
