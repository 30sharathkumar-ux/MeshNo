# Three-minute demo

Before the timer, run the quickstart in the README, open the dashboard at http://127.0.0.1:5173 and the API explorer at http://127.0.0.1:8001/docs in separate tabs. If API key authentication is enabled, authorize in Swagger and enter the same key under **API access** in the dashboard. In Swagger, expand **POST /ingest**, select **Try it out**, and keep the editor open. Choose a unique entity name, such as `presentation-2026-12-05`, and use it consistently below. Use a fresh name for each rehearsal. Times are UTC Unix milliseconds.

## 0:00–0:35 · Replacement at an effective date

**Action.** In the ingest editor, submit the following object with **Execute**.

```json
{"entity":"presentation-2026-12-05","attribute":"python_version","scope":{"env":"prod"},"value":"3.11","effective_from":1672531200000,"source_kind":"document","source_id":"runbook","idempotency_key":"presentation-2026-12-05-base"}
```

Change the value to `3.12`, effective time to `1704067200000`, source ID to `migration`, and idempotency key to `presentation-2026-12-05-migration`. Execute again. Show the **REPLACE** receipt.

**Say.** “The migration report says 3.12 became effective on January 1, 2024. The decision closes 3.11 at that effective date and keeps its history.”

## 0:35–1:05 · Refinement and scoped coexistence

**Action.** In the same ingest editor, change the value to `3.12.4`, source ID to `patch`, and key to `presentation-2026-12-05-patch`. Keep the 2024 effective timestamp. Execute and show **MODIFY**. Change the scope to `{"env":"staging"}`, value to `3.13`, source ID to `staging`, and key to `presentation-2026-12-05-staging`. Execute and show **COEXIST**.

**Say.** “A more specific version refines the existing claim. Staging has its own scoped slot and can use a different version.”

## 1:05–1:25 · As-of query

**Action.** Expand **POST /recall**, click **Try it out**, and execute this body using the same unique entity name.

```json
{"entity":"presentation-2026-12-05","attribute":"python_version","scope":{"env":"prod"},"question":"as of 2023-06-01"}
```

Show the `HISTORICAL` claim with value `3.11`.

**Say.** “An as-of query returns the version valid on that date, even after the replacement and refinement were recorded.”

## 1:25–2:20 · Contradiction and cascade

**Action.** Switch to the dashboard and click **Seed demo**. The new Atlas entity is selected. Open **Conflict queue** and point to the Postgres incumbent and SQLite challenger. Enter a reason and select **keep new**. Open **Decision feed**, locate the `python_version` **replace** ruling at revision 2, and click its **Cascade** button.

**Say.** “The equal-date database assertions resulted in an ASK ruling. Both sources are available for review. This earlier runtime replacement also affected its dependents. Build team needs recomputation and Platform team is uncertain.”

## 2:20–3:00 · Quarantine and close

**Action.** Open **Quarantine**, show the `eu-west-1` claim and its reason, then click **Release**. Return to **Timeline** and choose `deploy_region`. Switch between **Valid time** and **Recorded time** and expand **Exact interval timestamps**.

**Say.** “A low-confidence assertion is held for review. Release records the operator decision. The timeline separates when a fact applied from when memory learned it.”
