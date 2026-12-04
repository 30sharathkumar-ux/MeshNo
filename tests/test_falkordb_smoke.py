from uuid import uuid4

import pytest

from temporal_graph_memory.config import Settings
from temporal_graph_memory.graph_store import FalkorDBGraphStore

pytestmark = pytest.mark.integration


def test_connect_and_write_read_one_node() -> None:
    store = FalkorDBGraphStore(Settings.from_env())
    store.connect()
    name = f"phase-one-smoke-{uuid4().hex}"
    try:
        assert store.health_check()
        store.run(
            "CREATE (n:Smoke {name: $name}) RETURN n.name",
            {"name": name},
        )
        result = store.run(
            "MATCH (n:Smoke {name: $name}) RETURN n.name",
            {"name": name},
        )
        assert result.rows == ((name,),)
    finally:
        store.close()
