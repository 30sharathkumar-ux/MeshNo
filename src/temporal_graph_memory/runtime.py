"""Initialize the graph services shared by the local protocol servers."""

import os
from pathlib import Path

from temporal_graph_memory.decision_engine import Policy
from temporal_graph_memory.graph_store import GraphStore
from temporal_graph_memory.mcp_tools import Services
from temporal_graph_memory.predicate_registry import PredicateRegistry
from temporal_graph_memory.recall import RecallPlanner
from temporal_graph_memory.schema import apply_migrations
from temporal_graph_memory.writes import ClaimWriter


def initialize(store: GraphStore, default_agent: str) -> Services:
    store.connect()
    apply_migrations(store)
    packaged = Path(__file__).with_name("settings")
    defaults = packaged if packaged.is_dir() else Path(__file__).resolve().parents[2] / "settings"
    registry = PredicateRegistry.from_yaml(
        store, defaults / "predicates.yaml", initialize_only=True
    )
    agent = os.environ.get("MESHNO_AGENT_ID", default_agent)
    if not agent.strip() or len(agent) > 128:
        raise ValueError("MESHNO_AGENT_ID must contain 1–128 characters")
    writer = ClaimWriter(
        store,
        Policy.load(defaults / "rulings.yaml"),
        registry,
        actor=os.environ.get("MESHNO_ACTOR", agent),
    )
    return Services(store, writer, RecallPlanner(store), agent)
