import pytest

from temporal_graph_memory.graph_store import (
    InMemoryGraphStore,
    ParameterizedQuery,
)

CREATE_NODE = "CREATE (n:Smoke {name: $name}) RETURN n.name"
READ_NODE = "MATCH (n:Smoke {name: $name}) RETURN n.name"


def test_in_memory_store_writes_and_reads_parameterized_node() -> None:
    store = InMemoryGraphStore()
    store.connect()

    store.run(CREATE_NODE, {"name": "unit-test"})
    result = store.run(READ_NODE, {"name": "unit-test"})

    assert result.rows == (("unit-test",),)


def test_in_memory_batch_rolls_back_after_failure() -> None:
    store = InMemoryGraphStore()
    store.connect()

    with pytest.raises(NotImplementedError):
        store.batch(
            [
                ParameterizedQuery(CREATE_NODE, {"name": "temporary"}),
                ParameterizedQuery("INVALID", {"name": "unused"}),
            ]
        )

    assert store.run(READ_NODE, {"name": "temporary"}).rows == ()


def test_in_memory_store_requires_connection() -> None:
    with pytest.raises(RuntimeError, match="connect"):
        InMemoryGraphStore().run(READ_NODE, {"name": "unit-test"})
