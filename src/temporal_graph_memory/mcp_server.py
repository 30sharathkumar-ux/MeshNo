"""Minimal MCP stdio server for the scaffold."""

from mcp.server.fastmcp import FastMCP

from temporal_graph_memory.config import Settings
from temporal_graph_memory.graph_store import FalkorDBGraphStore
from temporal_graph_memory.logging_config import configure_logging
from temporal_graph_memory.schema import apply_migrations

settings = Settings.from_env()
configure_logging(settings.log_level)
store = FalkorDBGraphStore(settings)
server = FastMCP("Temporal Graph Memory")


@server.tool()
def graph_health() -> bool:
    """Check whether the configured graph database is reachable."""
    return store.health_check()


def main() -> None:
    store.connect()
    apply_migrations(store)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
