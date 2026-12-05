"""Meshno MCP server. Protocol messages use stdout and diagnostics use stderr."""

import asyncio
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from pydantic import ValidationError
from redis.exceptions import RedisError

from temporal_graph_memory.config import Settings
from temporal_graph_memory.decision_engine import Policy
from temporal_graph_memory.graph_store import FalkorDBGraphStore
from temporal_graph_memory.logging_config import configure_logging
from temporal_graph_memory.mcp_tools import TOOLS, Services
from temporal_graph_memory.predicate_registry import PredicateRegistry
from temporal_graph_memory.recall import BudgetTooSmall, RecallPlanner
from temporal_graph_memory.schema import apply_migrations
from temporal_graph_memory.temporal import IncompleteHistory
from temporal_graph_memory.writes import (
    ClaimWriter,
    CommitRejected,
    KeyReuse,
    MissingRecord,
    ReviewUnavailable,
    WriteContention,
)

INPUT_BYTES = 16_384
OUTPUT_BYTES = 65_536


def response(payload: dict[str, Any], *, failed: bool = False) -> types.CallToolResult:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if len(encoded.encode()) > OUTPUT_BYTES:
        return error("result_too_large", "Narrow the slot or date, or request a smaller page.")
    return types.CallToolResult(
        isError=failed,
        structuredContent=payload,
        content=[types.TextContent(type="text", text=encoded)],
    )


def error(code: str, message: str, **details: object) -> types.CallToolResult:
    return response(
        {"ok": False, "error": {"code": code, "message": message, **details}}, failed=True
    )


def create_server(services: Services, prefix: str) -> Server:
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,39}", prefix):
        raise ValueError(
            "TOOL_PREFIX must be 1–40 ASCII identifier characters, starting with a letter"
        )
    server = Server("Meshno temporal graph memory")
    catalog = {f"{prefix}_{suffix}": model for suffix, model in TOOLS.items()}

    @server.list_tools()  # type: ignore[no-untyped-call,untyped-decorator]
    async def list_tools() -> list[types.Tool]:
        return [
            types.Tool(
                name=name,
                description=model.__doc__,
                inputSchema={
                    **model.model_json_schema(),
                    "examples": [model.example],
                },
            )
            for name, model in catalog.items()
        ]

    # Validate with the same model that exports the schema so validation errors also
    # carry machine-readable codes. Never echo input values into the model's context.
    @server.call_tool(validate_input=False)  # type: ignore[untyped-decorator]
    async def call_tool(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
        model = catalog.get(name)
        if model is None:
            return error("unknown_tool", "Choose a name from tools/list.")
        try:
            if (
                len(json.dumps(arguments, ensure_ascii=False, separators=(",", ":")).encode())
                > INPUT_BYTES
            ):
                return error("input_too_large", "Arguments exceed 16384 UTF-8 bytes.")
            command = model.model_validate(arguments)
            return response({"ok": True, "data": command.execute(services)})
        except ValidationError as exc:
            fields = []
            for entry in exc.errors(include_input=False)[:12]:
                loc = entry["loc"]
                field = loc[0] if loc and loc[0] in model.model_fields else None
                fields.append({"field": field, "type": entry["type"]})
            return error(
                "invalid_input",
                "Check the indicated fields against the tool schema.",
                fields=fields,
            )
        except BudgetTooSmall as exc:
            return error(
                "budget_too_small",
                "Increase the budget to include all contested labels.",
                required=exc.required,
            )
        except MissingRecord:
            return error("not_found", "The requested record or cascade report does not exist.")
        except KeyReuse:
            return error(
                "key_reuse", "Use the original arguments for a retry, or a new assertion key."
            )
        except ReviewUnavailable as exc:
            return error("review_unavailable", str(exc))
        except IncompleteHistory:
            return error(
                "incomplete_history", "The requested snapshot lacks a complete audit trail."
            )
        except ValueError:
            return error(
                "invalid_input", "Check the slot, validity window, IDs and predicate value."
            )
        except WriteContention:
            return error("write_contention", "Refresh the slot and retry the operation.")
        except CommitRejected:
            return error("commit_rejected", "The graph rejected the atomic write.")
        except RedisError:
            return error("store_unavailable", "Check the graph connection before retrying.")
        except Exception:
            logging.getLogger(__name__).exception("Tool failed: %s", name)
            return error("internal_error", "The operation could not be completed.")

    return server


async def serve() -> None:
    settings = Settings.from_env()
    configure_logging(settings.log_level)
    store = FalkorDBGraphStore(settings)
    packaged = Path(__file__).with_name("settings")
    defaults = packaged if packaged.is_dir() else Path(__file__).resolve().parents[2] / "settings"
    try:
        store.connect()
        apply_migrations(store)
        registry = PredicateRegistry.from_yaml(
            store, defaults / "predicates.yaml", initialize_only=True
        )
        agent = os.environ.get("MESHNO_AGENT_ID", "local-host")
        if not agent.strip() or len(agent) > 128:
            raise ValueError("MESHNO_AGENT_ID must contain 1–128 characters")
        writer = ClaimWriter(
            store,
            Policy.load(defaults / "rulings.yaml"),
            registry,
            actor=os.environ.get("MESHNO_ACTOR", agent),
        )
        server = create_server(
            Services(store, writer, RecallPlanner(store), agent),
            os.environ.get("TOOL_PREFIX", "meshno"),
        )
        async with stdio_server() as (reader, writer_stream):
            await server.run(reader, writer_stream, server.create_initialization_options())
    finally:
        store.close()


def main() -> None:
    asyncio.run(serve())


if __name__ == "__main__":
    main()
