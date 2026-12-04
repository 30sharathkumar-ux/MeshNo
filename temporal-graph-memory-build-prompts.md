# Build Playbook: Contradiction-Aware Temporal Graph Memory (From Scratch)

A set of copy-paste prompts for getting a complete working solution out of an LLM or coding agent, one phase at a time.

**Ground rule: reference only.** You will not clone, fork, copy, or port any of the repos below. They are for understanding ideas. Everything you ship is written fresh.

---

## 0. How to use this file

1. Paste the **Master Context Prompt (§3)** at the start of every new chat or session. It carries the project spec and the clean-room rules.
2. Run the **phase prompts (§4)** in order, one per session step. Paste the output of earlier phases (interfaces, schema, file tree) when a prompt says `{{PREVIOUS_ARTIFACTS}}`.
3. Commit after each phase. Do not move on until that phase's acceptance checks pass.
4. Use the **cross-cutting prompts (§5)** for audits, reviews, and long-session handovers.
5. Replace every `{{PLACEHOLDER}}` before sending.

The recommended build order matches your priority list: phases 1 to 6 give a working core, phases 7 to 9 are the differentiators, and 10 to 14 are the delivery surface.

---

## 1. Clean-room rules

**Allowed**
- Reading READMEs, docs, release notes, and papers to understand *what* a system does and *why*.
- Re-deriving the ideas yourself (temporal validity, supersession, provenance, contradiction edges).
- Comparing your design against the references to find gaps and differentiators.

**Not allowed**
- `git clone`, fork, download, or vendor any reference repo.
- Copy-pasting or paraphrasing line by line any source file, Cypher query, prompt template, test, config, or README text.
- Pasting a reference repo's source code into your LLM chat and asking it to "rewrite" it.
- Reusing distinctive names (the project name `chronomem`, tool names like `chronomem_remember`, edge or property names that match one-to-one).

**Do instead**
- Pick your **own project name** and **own vocabulary**. Example mapping: Fact → *Claim*, Decision → *Ruling*, Source → *Evidence*, supersede → *retire*. Keep it consistent everywhere.
- Design the schema from your spec (§3), not from a reference's schema.
- Write your own tests and your own demo data.
- Keep a short `DESIGN_NOTES.md` listing which *ideas* you took from which public source (concept-level credit only, no code).

**Licensing note:** FalkorDB itself is reported as SSPLv1 (source-available, not OSI-approved). Check that fits your use. The storage layer in this playbook sits behind an interface (phase 1) so you can swap the database later.

---

## 2. Reference repositories (use as reading material only)

| Repo | Link | Study this concept only | Notes |
|---|---|---|---|
| Nandan-D14/chronomem | https://github.com/Nandan-D14/chronomem | Overall shape: graph memory on FalkorDB, MCP plugin plus dashboard, contradiction flagging with "who said what", and its Decision-based-on-Fact staleness idea | Your primary reference. Check its license yourself. Not the same project as the SQLite one below. |
| eikarna/chronomem | https://github.com/eikarna/chronomem | Bi-temporal facts, supersede/forget/timeline/contradiction tool set, audit lineage | SQLite based, a different project with the same name. A directory listing shows Apache-2.0; confirm in the repo. |
| getzep/graphiti | https://github.com/getzep/graphiti | Temporal validity windows, episodes as provenance, how an LLM-driven pipeline handles changing facts | Study its weakness too: contradiction judgment is LLM-driven. |
| codesphere-u/cortex-mcp | https://github.com/codesphere-u/cortex-mcp | Automatic supersession with `valid_from`/`valid_until`/`superseded_by`, point-in-time queries | Release notes describe conflict detection and supersession; check how it decides which facts are singular. |
| Gramies/cogram | https://github.com/Gramies/cogram | A Graphiti fork that adds an intent layer | Study it to see what space is already taken, so you differentiate. Its README's clone line shows a different owner (`srk0102`); GitHub may redirect, so verify. |
| teolex2020/aura-memory | https://github.com/teolex2020/aura-memory | Treating a conflict as unresolved when it isn't a clean two-sided dispute | Optional extra reading on contradiction clusters and review queues. |
| FalkorDB/FalkorDB | https://github.com/FalkorDB/FalkorDB | The graph database and its Cypher dialect | License: SSPLv1. |
| falkordb/falkordb-py | https://github.com/falkordb/falkordb-py | Python client | MIT per the FalkorDB client table. |
| FalkorDB agentic-memory docs | https://docs.falkordb.com/agentic-memory/graphiti.html | How FalkorDB positions agent memory | Docs page, not code. |

**Not verified (no reliable link found): search by name yourself**
- `project-3` (the PostgreSQL-based governance project from your earlier notes). The name is too generic to resolve.
- `agent-memory-eval` (the evaluation harness you plan to adapt to).
- `LatticeMind` (appears to be a paper or prototype, not a repo I could confirm). Do not confuse it with the unrelated `Protocol-Lattice/go-agent` or `tefx/lattice` projects.
- The Zep paper "Zep: A Temporal Knowledge Graph Architecture for Agent Memory" (search the title).

> Everything above was checked against READMEs and listing pages, not the source code. Whatever you learn from them is concept-level.

---

## 3. Master Context Prompt (paste first, every session)

````text
You are a senior backend and graph-systems engineer. You are helping me build, FROM SCRATCH, a contradiction-aware, time-aware graph memory system for AI agents. Project name: {{PROJECT_NAME}} (original name, not "chronomem").

TASK BRIEF / EXPECTED OUTPUT (from my assignment):
{{TASK_BRIEF}}

CLEAN-ROOM RULES (strict):
- Do not reproduce, port, or closely paraphrase code, queries, prompts, tests, or docs from any existing project (including Graphiti, cortex-mcp, Cogram, or any "chronomem" repo).
- Use original names for modules, node labels, edge types, properties, and API/tool names. Vocabulary: {{VOCABULARY, e.g. Claim, Evidence, Ruling, retire}}.
- If you notice yourself recalling a specific implementation, design the same behavior differently instead.
- Work only from the spec below.

STACK (defaults, tell me if you want to change any):
- Python 3.11+, uv or pip, FalkorDB via the `falkordb` Python client (Cypher, parameterized queries only), behind a storage interface so the DB is swappable.
- FastAPI for REST, the official MCP Python SDK (stdio) for the agent plugin.
- pytest plus Hypothesis for tests. Docker Compose for local FalkorDB.
- Dashboard: React + Vite + TypeScript.

DESIGN PILLARS (my spec):
1. Memory graph with temporal validity: every claim has valid_from and valid_to.
2. Decision engine in front of "ask the user": classify how a new claim relates to existing claims (same, refines, supersedes, conditional/scoped, contradicts) and choose an action (replace, modify, coexist, reject/quarantine, ask). Only ask when genuinely ambiguous. On replace, the old claim's valid_to = the new claim's effective date, not "now". Every decision is stored as a first-class node with action, reasons, and policy version.
3. Predicate registry: each attribute is declared single-valued or multi-valued (no hard-coded single-valued assumption).
4. "Modify" outcome via a refinement edge (e.g. "3.12" then "3.12.4" merges into a more specific claim, no contradiction).
5. Scope on claims: slot = (entity, attribute, scope). Staging and prod values coexist automatically; manual "keep both" is the exception.
6. Dependency edges with strength plus cascade: when a claim is retired, walk dependents and mark them NEEDS_RECOMPUTE, UNCERTAIN, or STALE. Skip a dependent if another valid source still supports it.
7. Trust gate with quarantine: trust tier per source/agent. Trust can only cap or lower confidence, never raise it. Trust is NOT part of retrieval ranking. "Reject" means reversible quarantine with a reason.
8. Two time axes: valid time (when it was true) and recorded time (when the system learned it). Supports late-arriving history and "as of" queries.
9. Intent-routed retrieval: now, as-of, why-it-changed, show-conflicts. Label every returned claim CURRENT, HISTORICAL, CONTESTED, or STALE, and always disclose contested claims.
10. Provenance: every claim links to its source message/document and to the agent that asserted it.
11. Surfaces: MCP plugin, REST API, dashboard (timeline, decision feed, cascade highlight), and a scripted scenario suite.

WORKING STYLE:
- Small, reviewable steps. State assumptions explicitly instead of asking more than 3 questions.
- Pure functions for decision logic so it is table-testable. No hidden global state.
- Every phase ends with: files created, how to run, tests added, acceptance checklist, and known limitations.
- Never put secrets in code. Never build Cypher by string concatenation.
- Reply "READY" and wait for the first phase prompt.
````

---

## 4. Phase prompts

### Phase 0. Architecture and plan (no code)

````text
Using the project context above, produce an architecture plan. Do NOT write implementation code yet.

Deliver:
1. A one-page architecture overview (components, data flow for write path and read path) with a Mermaid diagram.
2. A repo layout (tree) with a one-line purpose per module.
3. Five ADRs (short): storage interface and DB choice, bi-temporal model, decision engine design (rules first, optional LLM judge behind an interface), trust model, retrieval routing.
4. A risk list (top 8) with mitigations. Include: wrong contradiction detection, cascade explosion, prompt injection via stored memory, clock skew, concurrent writes.
5. A milestone plan for phases 1 to 14 with a definition of done for each.
6. A list of assumptions you made.

Constraints: original naming, clean-room rules apply.
````

### Phase 1. Scaffold and infrastructure

````text
Implement phase 1 from the plan: project scaffold.

Deliver working files for:
- pyproject.toml, src layout, ruff + mypy config, pytest config, pre-commit.
- docker-compose.yml with FalkorDB and a health check.
- Config module (env based, typed, with defaults) and structured logging.
- A `GraphStore` interface (abstract class) with a FalkorDB implementation: connect, run parameterized query, transaction-like batch, health check. Include a tiny in-memory fake for unit tests.
- Makefile or task runner: setup, up, down, test, lint, run-api, run-mcp.
- CI workflow file running lint, type check, and tests (with FalkorDB as a service).
- A smoke test proving the app can connect and write/read one node.

Constraints: parameterized queries only, no secrets in repo, original naming.
Acceptance: `make up && make test` passes on a clean machine. List the exact commands.
````

### Phase 2. Graph schema (Cypher) and migrations

````text
{{PREVIOUS_ARTIFACTS}}

Design and implement the graph schema from my spec (pillars 1, 3, 5, 6, 8, 10). Use original labels and edge names.

Deliver:
1. Node types: Entity, Claim (slot = entity + attribute + scope), Evidence (source message/doc), Agent, Ruling (decision record), Predicate (registry entry). Add anything else you need and justify it.
2. Edge types for: claim-about-entity, asserted-by, derived-from-evidence, retires (supersession), refines, conflicts-with, depends-on (with strength 0..1), ruled-by.
3. Claim properties: valid_from, valid_to (open-ended allowed), recorded_at, retracted_at, status (ACTIVE, RETIRED, QUARANTINED, NEEDS_RECOMPUTE, UNCERTAIN, STALE), confidence, trust_cap, scope (map or normalized string), value, value_type, idempotency_key.
4. Indexes and constraints (check what FalkorDB supports; fall back to app-level checks where it does not and say so).
5. A migration runner with a schema version node and idempotent migrations.
6. A schema document (tables of labels, edges, properties, invariants) plus 10 example Cypher queries: current value of a slot, history of a slot, claims valid at time T, claims known at time T, conflicts open, dependents of a claim, provenance chain, quarantine list, rulings for a claim, slots with overlapping validity (should return none for single-valued).

Invariants to state and enforce: no overlapping validity windows for the same single-valued slot; valid_to >= valid_from; every Claim has at least one Evidence and one Agent.
Acceptance: migration applies twice with no error; example queries return expected rows on seeded test data.
````

### Phase 3. Predicate registry and slot model

````text
{{PREVIOUS_ARTIFACTS}}

Implement the predicate registry (pillar 3) and slot model (pillar 5).

Deliver:
- A registry loaded from a YAML file and persisted to the graph. Each predicate declares: name, cardinality (single | multi), value_type, normalizer, scope dimensions allowed (e.g. env, region, tenant), refinement comparator (e.g. version-prefix, numeric-range-narrowing, none), and default policy hints.
- A `SlotKey` type = (entity, attribute, scope) with canonical normalization (case, whitespace, scope ordering).
- Unknown-predicate behavior: configurable (reject, auto-register as multi, or ask), default = auto-register as multi with a warning.
- A sample registry for a software-ops domain (python_version, owner, deploy_region, db_engine, on_call, etc.).
- Unit tests, including property tests that normalization is idempotent.

Acceptance: switching a predicate from single to multi changes behavior without code changes.
````

### Phase 4. Relation classifier and decision engine

````text
{{PREVIOUS_ARTIFACTS}}

Implement pillar 2: the decision engine. This is the core of the project, so design it carefully.

Deliver:
1. `classify(new_claim, existing_claims, registry) -> Relation` where Relation is one of SAME, REFINES, SUPERSEDES, SCOPED_COEXIST, CONTRADICTS, UNRELATED, with a confidence and reasons. Deterministic rules first (cardinality, scope equality, comparator, effective dates, evidence type). An optional LLM-judge interface for ambiguous cases, off by default, with a stub implementation and a strict JSON schema.
2. `decide(relation, trust, policy) -> Decision` where action is one of REPLACE, MODIFY, COEXIST, QUARANTINE, ASK, NOOP, with reasons[] and policy_version.
3. A policy object (versioned, loaded from YAML): thresholds, effective-date rules, tie-breakers (later effective date wins, higher trust tier wins, explicit user assertion wins).
4. Effective-date semantics: on REPLACE, old.valid_to = new.effective_from (not "now"). Handle: new effective date earlier than old valid_from, equal dates, missing date (use recorded time and flag it).
5. A Decision/Ruling record builder so every decision is persisted with action, reasons, policy version, inputs hash.
6. A decision table document and at least 40 table-driven tests covering the cases above plus edge cases (same value restated, multi-valued predicate, conflicting equal-trust sources, backdated claim).

Constraints: pure functions, no DB calls inside classify/decide. Only return ASK when the policy says the case is genuinely ambiguous, and include the question text and options in the decision.
Acceptance: all table tests pass; show the decision table in the output.
````

### Phase 5. Write path and conflict resolution API

````text
{{PREVIOUS_ARTIFACTS}}

Implement the transactional write path.

Deliver:
- `ingest_claim(...)`: validate input, resolve the entity, create Evidence and Agent links, load candidate claims for the slot, call classify and decide, then apply the action atomically (create claim, retire old one, add refine/conflict edges, write the Ruling).
- Idempotency: same idempotency_key returns the original result without duplicates.
- Concurrency: optimistic check so two writers to the same slot do not both "win"; define retry behavior.
- `resolve_conflict(conflict_id, choice, note)` where choice = keep_new | keep_old | keep_both, writing a Ruling with the human reason.
- `undo_ruling(ruling_id)` that restores prior state where possible and records the reversal.
- Clear error types and a result object describing what changed.

Acceptance: integration tests against FalkorDB for each action; a test where an ingest crashes midway leaves no partial state.
````

### Phase 6. Bi-temporal behavior and late-arriving history

````text
{{PREVIOUS_ARTIFACTS}}

Implement pillar 8 fully.

Deliver:
- Query functions: value_valid_at(slot, T), value_known_at(slot, valid_T, known_T), history(slot), timeline(entity).
- Late-arriving history: inserting "it was 3.9 in 2023" when 3.12 is already current must split or bound intervals correctly without disturbing newer claims. Document the interval algebra with diagrams in text.
- Corrections vs changes: distinguish "the world changed" (new valid interval) from "we were wrong" (retract the old record, keep it visible in recorded-time history).
- Property-based tests (Hypothesis) generating random sequences of claims, asserting: no overlap for single-valued slots, intervals are contiguous or explicitly gapped, and as-of queries are consistent with the write order.

Acceptance: a worked example in the docs showing the same slot queried "as of March" at two different recorded times returning different answers, and why.
````

### Phase 7. Dependency edges and cascade invalidation

````text
{{PREVIOUS_ARTIFACTS}}

Implement pillar 6, the main differentiator.

Deliver:
- API to declare `depends_on(dependent_claim, supporting_claim, strength)`.
- Cascade routine triggered when a claim is retired or quarantined: traverse dependents (depth limit and cycle safe), then set status by strength: strong -> NEEDS_RECOMPUTE, medium -> UNCERTAIN, weak -> STALE (thresholds in policy).
- Alternative-support rule: skip a dependent if it still has another ACTIVE supporting claim that satisfies a configurable minimum.
- Cascade report: a persisted record listing every touched claim, old status, new status, reason, and the triggering ruling. Idempotent re-runs.
- "Clear" path: when a dependent is recomputed or re-supported, how its status returns to ACTIVE.
- Performance guard: configurable max nodes per cascade with a "truncated" flag in the report.

Acceptance: tests for chain A->B->C, diamond dependencies, cycles, alternative support, and truncation. Provide a small worked example (e.g. a runtime version change flagging a build image and a deploy doc).
````

### Phase 8. Trust gate and quarantine

````text
{{PREVIOUS_ARTIFACTS}}

Implement pillar 7.

Deliver:
- Trust tiers on Evidence and Agent nodes (e.g. verified, standard, low, untrusted) loaded from config.
- Confidence cap = min(claim confidence, tier cap). Trust can only lower confidence, never raise it. Add tests that prove it.
- Keep trust OUT of retrieval ranking. Explain in a short doc why (legitimate content from conservatively labeled sources must stay retrievable).
- Quarantine: reversible, with reason, actor, timestamp. `quarantine(claim_id, reason)` and `release(claim_id)`; quarantined claims are excluded from CURRENT answers but visible in a quarantine list and in history.
- Memory-write safety: treat all ingested text as untrusted data. Strip or neutralize instruction-like content when it is later shown to an LLM, and mark such claims for review. Include tests with injection-style payloads.

Acceptance: a quarantined claim never appears as CURRENT; releasing it restores correct validity without losing audit history.
````

### Phase 9. Intent-routed retrieval

````text
{{PREVIOUS_ARTIFACTS}}

Implement pillar 9.

Deliver:
- An intent router with four intents: NOW, AS_OF(t), WHY_CHANGED, CONFLICTS. Rules first (keywords, date expressions); an optional LLM classifier behind an interface, off by default.
- A retrieval planner per intent producing graph queries from the earlier phases.
- A context packet builder that returns structured output AND a compact text rendering for an LLM. Each claim carries a label (CURRENT, HISTORICAL, CONTESTED, STALE, QUARANTINED-hidden), validity window, provenance (who, which source), and ruling summary.
- Always disclose contested claims relevant to the question, even if the question did not ask. Include a test for this.
- Token budget handling: deterministic truncation that never drops a CONTESTED label.
- Explanation mode: for WHY_CHANGED, produce the chain of rulings from oldest to newest.

Acceptance: golden-file tests for each intent against a seeded scenario; a test where a contested fact is omitted from the packet must fail.
````

### Phase 10. MCP server

````text
{{PREVIOUS_ARTIFACTS}}

Implement the MCP plugin (stdio) with original tool names prefixed `{{TOOL_PREFIX}}_`.

Tools (adjust names to my vocabulary): remember, recall, history, conflicts, resolve, quarantine, release, explain_ruling, cascade_status, declare_dependency.

For each tool deliver: JSON schema with clear descriptions written for an LLM caller, input validation, size limits, structured errors, and examples. Include MCP prompts/resources only if they add value.

Also deliver:
- Config snippets for Claude Desktop and Cursor.
- A tool-contract test suite that calls each tool end to end against a test database.
- A short doc explaining how the host agent's own LLM extracts claims and calls the tools (no separate API key required for core features).

Acceptance: a transcript-style example showing an agent storing a claim, hitting a conflict, and resolving it through tools only.
````

### Phase 11. REST API and dashboard

````text
{{PREVIOUS_ARTIFACTS}}

Implement the REST API and the dashboard.

REST (FastAPI): endpoints for ingest, recall, history, conflicts, resolve, quarantine/release, rulings, cascade reports, health. Pydantic models, OpenAPI docs, consistent error format, CORS config, optional API key auth.

Dashboard (React + Vite + TypeScript), small and clean:
1. Timeline view: per entity/slot, intervals drawn on a time axis with valid vs recorded time toggle.
2. Decision feed: live list of rulings with action, reasons, policy version, and an undo button.
3. Conflict queue: side-by-side claims with provenance, resolve buttons (keep new / keep old / keep both).
4. Cascade highlight: when a claim is retired, show the dependency graph with affected nodes colored by status.
5. Quarantine view with release.
Include loading, empty, and error states, keyboard accessibility, and a seeded-demo button.

Acceptance: `make run-api` and `npm run dev` bring the whole demo up; list the manual click-through steps.
````

### Phase 12. Scenario suite and evaluation

````text
{{PREVIOUS_ARTIFACTS}}

Here are the scenarios and expected behavior from my assignment:
{{PASTE THE SIX "SERVER A" SCENARIOS AND EXPECTED OUTPUT HERE}}

Deliver:
1. A scripted, deterministic runner for each scenario (no network or LLM needed) that seeds data, performs the steps, and asserts the expected end state and the decisions taken.
2. A scoring harness with metrics: current-state accuracy, correct decision-action rate, contradiction disclosure rate, stale-dependent detection rate, provenance completeness, late-arriving-history correctness.
3. Two baselines to compare against: naive overwrite, and append-only with latest-wins. Show a results table.
4. An adapter so the suite can plug into an external agent-memory evaluation harness if I add one later (define the adapter interface; do not assume the harness's API).
5. A single command that runs everything and prints a summary table plus writes a JSON report.

Acceptance: all six scenarios pass; the report shows where each baseline fails.
````

### Phase 13. Tests and hardening

````text
{{PREVIOUS_ARTIFACTS}}

Audit and harden the project.

Deliver:
- A coverage report and a list of untested branches in the decision engine, cascade, and temporal code, then tests for them.
- Fuzz/property tests for ingest inputs (unicode, huge values, malformed dates, duplicate keys).
- Security review checklist applied to the code: Cypher injection (confirm every query is parameterized), prompt injection via stored claims, unbounded traversals, auth on REST, secrets handling, dependency pinning.
- A performance smoke test: 10k claims, 1k slots, measure ingest latency, recall latency, cascade latency; report numbers and the top 3 bottlenecks with fixes.
- A failure-mode doc: what happens when the DB is down, a decision is ambiguous, or the LLM judge is unavailable.

Acceptance: CI green, security checklist ticked with evidence, performance numbers recorded.
````

### Phase 14. Docs, demo, and delivery

````text
{{PREVIOUS_ARTIFACTS}}

Produce the delivery package.

Deliver:
- README: what it is, why it differs from simple overwrite or append-only memory, quickstart (under 10 commands), architecture diagram (Mermaid), screenshots placeholders, MCP setup snippets.
- DESIGN_NOTES.md: ideas taken from public sources at concept level only (list: temporal validity windows, supersession, provenance, contradiction flagging, bi-temporal modeling, dependency invalidation), with links to the public sources and a clear statement that no code was copied.
- LIMITATIONS.md: honest list (rule-based classifier limits, LLM judge off by default, cascade truncation, single-node DB).
- A 3-minute demo script with exact steps and narration that showcases: replace with effective date, refine, scoped coexist, contradiction ask, cascade highlight, quarantine, as-of query.
- A license recommendation (and a note about the FalkorDB license) and a NOTICE if needed.
- A final checklist of the 11 design pillars with where each is implemented and tested.
````

---

## 5. Cross-cutting prompts

### A. Clean-room check (run after each phase)

````text
Review the code below for clean-room compliance. I am building {{PROJECT_NAME}} from scratch and must not copy or closely mirror any existing memory project (Graphiti, cortex-mcp, Cogram, any "chronomem" repo, or others).

1. Flag any identifiers, schema names, prompt wording, tool names, or structures that look like they were lifted from a well-known project or are suspiciously generic copies of one.
2. Suggest original renames and, where a design is too similar, an alternative design that still meets my spec.
3. List which parts are obviously standard (e.g. interval logic) versus distinctive, so I know what to double-check.
Do not rewrite everything; return a concise table: location | concern | suggested change.

[PASTE CODE OR SCHEMA]
````

### B. Code review

````text
Act as a strict reviewer for {{PROJECT_NAME}}. Review the following changes for correctness against my design pillars, temporal-interval bugs, race conditions, Cypher safety, error handling, and test gaps. Return: (1) blocking issues, (2) non-blocking suggestions, (3) missing tests as concrete test names, (4) any place the decision engine could silently overwrite instead of recording a ruling.

[PASTE DIFF OR FILES]
````

### C. Debugging template

````text
Bug in {{PROJECT_NAME}}.
Expected: {{EXPECTED}}
Actual: {{ACTUAL}}
Steps to reproduce: {{STEPS}}
Relevant code and logs: {{CODE_AND_LOGS}}

First list 3 hypotheses ranked by likelihood with a way to confirm each. Then fix the most likely one with a minimal patch and add a regression test. Do not refactor unrelated code.
````

### D. Session handover (when a chat gets long)

````text
Summarize the current state of {{PROJECT_NAME}} so I can continue in a fresh session: decisions made (with reasons), final schema (labels, edges, properties), module list with public function signatures, what is tested, what is left per phase, and open questions. Keep it under 800 words and in a form I can paste at the start of a new chat after the Master Context Prompt.
````

### E. "Challenge my design" prompt (optional, before phase 7)

````text
Here is my decision engine and cascade design: {{DESIGN}}. Try to break it. Give 10 concrete adversarial scenarios (conflicting equal-trust sources, backdated claims, dependency cycles, scope typos, restated facts, malicious memory writes) and for each say what my design would do, whether that is acceptable, and the smallest change that fixes it.
````

---

## 6. Suggested schedule and checklist

| Day | Phases | Outcome |
|---|---|---|
| 1 | 0, 1, 2 | Plan, scaffold, schema |
| 2 | 3, 4 | Registry plus decision engine with tests |
| 3 | 5, 6 | Write path plus bi-temporal behavior |
| 4 | 7, 8 | Cascade plus trust and quarantine (your differentiators) |
| 5 | 9, 10 | Retrieval router plus MCP plugin |
| 6 | 11, 12 | Dashboard plus scenario suite |
| 7 | 13, 14 | Hardening, docs, demo |

**Done-checklist**
- [ ] No reference repo was cloned, copied, or pasted into any chat
- [ ] Original project name and vocabulary used everywhere
- [ ] All 11 design pillars implemented and tested
- [ ] Six scenarios pass; baselines compared
- [ ] README, DESIGN_NOTES, LIMITATIONS, and demo script written
- [ ] License chosen (FalkorDB's SSPLv1 considered)
