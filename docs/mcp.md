# Meshno tools over stdio

Claude Desktop or Cursor launches Meshno as a local subprocess. The host's own
model extracts one assertion per tool call. For “Billing uses Postgres in
production,” it selects entity `billing`, attribute `db_engine`, scope
`{"env":"prod"}`, and value `postgres`. It supplies the actual source ID, a
stable retry key, and the effective date when known. Meshno applies the graph
policy and returns a receipt. Core features require a running FalkorDB and
the installed Python package. No separate model API key is required.

## Connect a host

From the project directory, run `docker compose up -d --wait` and install the
package with `python -m pip install .`. Get the installed interpreter's absolute
path with `python -c "import sys; print(sys.executable)"`. Substitute it for
the example command below. The server initializes missing predicates and
records review actions under `MESHNO_ACTOR`, which defaults to `MESHNO_AGENT_ID`.
Set `TOOL_PREFIX` to change the default `meshno_` naming prefix.

**Claude Desktop.** Merge this entry into `claude_desktop_config.json` and
restart the app. On Windows the file is under `%APPDATA%\Claude`. On macOS it
is under `~/Library/Application Support/Claude`. [Claude Desktop setup](https://py.sdk.modelcontextprotocol.io/get-started/real-host/)

```json
{
  "mcpServers": {
    "meshno": {
      "command": "C:/absolute/path/to/python.exe",
      "args": ["-m", "temporal_graph_memory.mcp_server"],
      "env": {"FALKORDB_GRAPH": "memory", "MESHNO_AGENT_ID": "claude-desktop"}
    }
  }
}
```

**Cursor.** Use this entry in the project's `.cursor/mcp.json`. The two examples
share a graph and record distinct agent identities. [Cursor MCP configuration](https://cursor.com/guides/coding-agent-mcp)

```json
{
  "mcpServers": {
    "meshno": {
      "command": "C:/absolute/path/to/python.exe",
      "args": ["-m", "temporal_graph_memory.mcp_server"],
      "env": {"FALKORDB_GRAPH": "memory", "MESHNO_AGENT_ID": "cursor"}
    }
  }
}
```

## Tool contract

`tools/list` publishes each tool's JSON input schema, field descriptions,
bounds, and an example argument object. IDs in the examples stand for IDs
from earlier receipts. All times use Unix milliseconds. Successful calls
return `{"ok":true,"data":...}` in both structured content and JSON text.
Failures set MCP `isError` and return `{"ok":false,"error":{"code":...,"message":...}}`.
For example, `key_reuse` means a retry changed its payload. A `budget_too_small`
error includes the minimum budget required to disclose every contested claim.

| Tool suffix | What the host receives |
| --- | --- |
| `remember` | Action, claim and ruling IDs, revision, and conflict options when review is needed |
| `recall` | Model-safe claims with provenance, labels, rendered text, and the ruling chain for explanations |
| `history` | Claim revisions with effective and recorded-time windows |
| `conflicts` | Dispute IDs, states, and the IDs of the incumbent and challenger |
| `resolve` | Review receipt for `keep_old`, `keep_new`, or `keep_both` |
| `quarantine` / `release` | Audited status-change receipt |
| `explain_ruling` | Action, reasons, policy version, time, actor, and relation when available |
| `cascade_status` | Stored cascade report with roots and dependent status changes |
| `declare_dependency` | Dependent ID, supporting ID, and stored strength |

Arguments are limited to 16 KiB of compact UTF-8 JSON per call. Results are
limited to 64 KiB per representation. History, conflicts, and cascade entries
use `limit` (1–100) and `offset`. Follow `next_offset` until it is null.
An oversized result returns `result_too_large`. Recall preserves contested
labels and withholds quarantined values. The host should surface disputes to
the user and carry their decision into `resolve`.

## Example conversation

This exchange shows selected response fields. C1, C2 and R2 abbreviate the
opaque IDs returned by the server. Pass the full returned IDs in actual calls.

```text
User: The billing manifest says the database is Postgres, effective at timestamp 100.
Agent → meshno_remember {"entity":"billing","attribute":"db_engine","value":"postgres","effective_from":100,"source_kind":"document","source_id":"manifest","idempotency_key":"fact-1"}
Tool  → {"action":"COEXIST","claim_id":"C1"}

User: The deployment report says SQLite for the same effective date.
Agent → meshno_remember {"entity":"billing","attribute":"db_engine","value":"sqlite","effective_from":100,"source_kind":"document","source_id":"report","idempotency_key":"fact-2"}
Tool  → {"action":"ASK","claim_id":"C2","conflict_id":"R2","options":["keep_new","keep_old","keep_both"]}
Agent → meshno_conflicts {"entity":"billing","attribute":"db_engine"}
Tool  → {"items":[{"conflict_id":"R2","status":"OPEN","challenger_id":"C2","incumbent_id":"C1"}],"next_offset":null}
Agent: The sources disagree for the same date. Which value should apply?
User: Keep the deployment report. I checked the running service.
Agent → meshno_resolve {"conflict_id":"R2","choice":"keep_new","reason":"User checked the running service"}
Tool  → {"action":"KEEP_NEW","claim_id":"C2","conflict_id":"R2"}
Agent → meshno_recall {"entity":"billing","attribute":"db_engine","question":"What is current?"}
Tool  → {"claims":[{"claim_id":"C2","label":"CURRENT","value":"sqlite","sources":["report"]}],"contested_ids":[]}
Agent: Billing uses SQLite. The deployment report is the source for the current value.
```

Run `python -m pytest -q tests/test_mcp_contract.py` to exercise this exchange
and all ten tools through the stdio client on an isolated graph.
