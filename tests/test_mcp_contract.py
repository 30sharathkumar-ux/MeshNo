import asyncio
import json
import os
import sys
from uuid import uuid4

import jsonschema
import pytest
from falkordb import FalkorDB
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from temporal_graph_memory.config import Settings


@pytest.mark.integration
def test_wire_contract():
    graph = "mcp_contract_" + uuid4().hex
    settings = Settings.from_env()
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "temporal_graph_memory.mcp_server"],
        env={
            **os.environ,
            "FALKORDB_GRAPH": graph,
            "TOOL_PREFIX": "contract",
            "MESHNO_ACTOR": "reviewer",
            "MESHNO_AGENT_ID": "host",
        },
    )
    try:
        asyncio.run(exercise(params))
    finally:
        client = FalkorDB(host=settings.falkordb_host, port=settings.falkordb_port)
        try:
            if graph in client.list_graphs():
                client.select_graph(graph).delete()
        finally:
            client.close()


async def exercise(params):
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        slot = {"entity": "billing", "attribute": "db_engine"}
        seen = set()

        async def call(tool, args, *, error=None):
            result = await client.call_tool("contract_" + tool, args)
            body = result.structuredContent
            assert body == json.loads(result.content[0].text)
            assert body["ok"] is (error is None) and result.isError is (error is not None)
            if error:
                assert body["error"]["code"] == error
                return body["error"]
            seen.add("contract_" + tool)
            return body["data"]

        tools = (await client.list_tools()).tools
        assert len(tools) == 10
        for tool in tools:
            schema = tool.inputSchema
            assert tool.description and schema["additionalProperties"] is False
            assert all(p["description"] for p in schema["properties"].values())
            jsonschema.validate(schema["examples"][0], schema)
            await call(tool.name.removeprefix("contract_"), {"unknown": 1}, error="invalid_input")

        first = {
            **slot,
            "value": "postgres",
            "effective_from": 100,
            "source_kind": "document",
            "source_id": "manifest",
            "idempotency_key": "fact-1",
        }
        original = await call("remember", first)
        assert original["action"] == "COEXIST" and await call("remember", first) == original
        await call("remember", {**first, "value": "sqlite"}, error="key_reuse")
        await call("remember", {**first, "value": "x" * 2049}, error="invalid_input")
        await call("remember", {**first, "value": "x" * 17000}, error="input_too_large")
        challenger = await call(
            "remember",
            {**first, "value": "sqlite", "source_id": "report", "idempotency_key": "fact-2"},
        )
        assert challenger["action"] == "ASK"
        packet = await call("recall", slot)
        assert {c["label"] for c in packet["claims"]} == {"CONTESTED"}
        assert set(packet["contested_ids"]) == {original["claim_id"], challenger["claim_id"]}
        await call("recall", {**slot, "token_budget": 1}, error="budget_too_small")
        (conflict,) = (await call("conflicts", slot))["items"]
        assert conflict["conflict_id"] == challenger["conflict_id"] and conflict["status"] == "OPEN"
        explain = await call("explain_ruling", {"ruling_id": challenger["ruling_id"]})
        assert explain["action"] == "ASK" and explain["reasons"]
        resolution = await call(
            "resolve",
            {
                "conflict_id": conflict["conflict_id"],
                "choice": "keep_new",
                "reason": "Manifest confirmed",
            },
        )
        assert resolution["action"] == "KEEP_NEW" and not (await call("conflicts", slot))["items"]
        (claim,) = (await call("recall", slot))["claims"]
        assert (claim["value"], claim["label"], claim["agents"]) == ("sqlite", "CURRENT", ["host"])
        dependent = await call(
            "remember", {**first, "attribute": "owner", "value": "ops", "idempotency_key": "fact-3"}
        )
        link = {
            "dependent_claim": dependent["claim_id"],
            "supporting_claim": claim["claim_id"],
            "strength": 0.9,
        }
        assert await call("declare_dependency", link) == link
        hold = await call("quarantine", {"claim_id": claim["claim_id"], "reason": "Reviewing"})
        assert not (await call("recall", slot))["claims"]
        cascade = await call("cascade_status", {"ruling_id": hold["ruling_id"]})
        assert cascade["items"][0]["claim_id"] == dependent["claim_id"]
        assert cascade["items"][0]["current"] == "NEEDS_RECOMPUTE"
        released = await call("release", {"claim_id": claim["claim_id"]})
        assert released["action"] == "RELEASE"
        assert (await call("recall", slot))["claims"][0]["label"] == "CURRENT"
        page = await call("history", {**slot, "limit": 1})
        assert page["next_offset"] == 1
        rest = await call("history", {**slot, "offset": 1})
        assert any(r["status"] == "QUARANTINED" and r["value"] is None for r in rest["items"])
        await call("explain_ruling", {"ruling_id": "missing"}, error="not_found")
        assert seen == {tool.name for tool in tools}
