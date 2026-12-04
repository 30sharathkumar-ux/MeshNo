from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from falkordb import FalkorDB

from temporal_graph_memory.config import Settings
from temporal_graph_memory.decision_engine import Policy
from temporal_graph_memory.graph_store import FalkorDBGraphStore
from temporal_graph_memory.predicate_registry import PredicateRegistry
from temporal_graph_memory.schema import apply_migrations
from temporal_graph_memory.writes import ClaimWriter

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def store():
    settings = replace(Settings.from_env(), falkordb_graph="write_test_" + uuid4().hex)
    db = FalkorDBGraphStore(settings)
    db.connect()
    try:
        apply_migrations(db)
        PredicateRegistry.from_yaml(db, ROOT / "settings/predicates.yaml")
        yield db
    finally:
        client = FalkorDB(host=settings.falkordb_host, port=settings.falkordb_port)
        try:
            client.select_graph(settings.falkordb_graph).delete()
        finally:
            client.close()
            db.close()


@pytest.fixture
def writer(store):
    return ClaimWriter(store, Policy.load(ROOT / "settings/rulings.yaml"), clock=lambda: 100)
