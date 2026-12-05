# Eleven design pillars

| # | Pillar | Implementation | Evidence |
|---|---|---|---|
| 1 | Temporal claim windows | [schema](../src/temporal_graph_memory/schema.py), [temporal reader](../src/temporal_graph_memory/temporal.py) | [schema tests](../tests/test_schema.py), [temporal tests](../tests/test_temporal_audit.py) |
| 2 | Classification, decision and ruling history | [decision engine](../src/temporal_graph_memory/decision_engine.py), [write path](../src/temporal_graph_memory/writes.py), [rulings](../src/temporal_graph_memory/rulings.py) | [decision tests](../tests/test_decision_engine.py), [write tests](../tests/test_writes.py) |
| 3 | Single- and multi-valued predicate registry | [registry](../src/temporal_graph_memory/predicate_registry.py), [definitions](../settings/predicates.yaml) | [registry tests](../tests/test_predicate_registry.py) |
| 4 | Refinement and modify | [classifier](../src/temporal_graph_memory/decision_engine.py), [refinement edges](../src/temporal_graph_memory/write_queries.py) | [decision tests](../tests/test_decision_engine.py), [write tests](../tests/test_writes.py) |
| 5 | Scoped slots and coexistence | [slot keys](../src/temporal_graph_memory/slots.py), [classifier](../src/temporal_graph_memory/decision_engine.py) | [decision tests](../tests/test_decision_engine.py), [write tests](../tests/test_writes.py) |
| 6 | Weighted dependencies and cascade | [cascade planner](../src/temporal_graph_memory/cascade.py), [writer](../src/temporal_graph_memory/writes.py) | [cascade tests](../tests/test_cascade.py) |
| 7 | Trust cap and reversible quarantine | [admission](../src/temporal_graph_memory/admission.py), [write path](../src/temporal_graph_memory/writes.py) | [admission tests](../tests/test_admission.py) |
| 8 | Valid and recorded time, including late history | [temporal reader](../src/temporal_graph_memory/temporal.py), [writer](../src/temporal_graph_memory/writes.py) | [temporal tests](../tests/test_temporal_audit.py), [write tests](../tests/test_writes.py) |
| 9 | Intent-routed recall and conflict disclosure | [intent router](../src/temporal_graph_memory/intents.py), [recall planner](../src/temporal_graph_memory/recall.py) | [recall tests](../tests/test_recall.py) |
| 10 | Source and agent provenance | [write query](../src/temporal_graph_memory/write_queries.py), [recall planner](../src/temporal_graph_memory/recall.py) | [evaluation tests](../tests/test_evaluation.py), [recall tests](../tests/test_recall.py) |
| 11 | MCP, REST, dashboard and scenario suite | [MCP server](../src/temporal_graph_memory/mcp_server.py), [API](../src/temporal_graph_memory/api.py), [dashboard](../dashboard/main.tsx), [evaluation](../evaluation/) | [MCP tests](../tests/test_mcp_contract.py), [API tests](../tests/test_api.py), [scenario tests](../tests/test_evaluation.py). Dashboard interaction was manually verified and is not covered by an automated browser suite. |
