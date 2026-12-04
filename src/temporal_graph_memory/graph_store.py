"""Graph persistence interface and FalkorDB adapter."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from threading import RLock
from time import monotonic, sleep
from typing import TYPE_CHECKING

from redis.exceptions import RedisError

from temporal_graph_memory.config import Settings

if TYPE_CHECKING:
    from falkordb import FalkorDB
    from falkordb.graph import Graph


@dataclass(frozen=True, slots=True)
class ParameterizedQuery:
    query: str
    parameters: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class QueryResult:
    rows: tuple[tuple[object, ...], ...]


class GraphStore(ABC):
    """Storage contract shared by real and test graph implementations."""

    @abstractmethod
    def connect(self) -> None:
        """Establish the backing-store connection."""

    @abstractmethod
    def run(self, query: str, parameters: Mapping[str, object]) -> QueryResult:
        """Execute one parameterized Cypher query."""

    @abstractmethod
    def batch(self, queries: Sequence[ParameterizedQuery]) -> list[QueryResult]:
        """Execute queries in order as one logical, fail-fast batch."""

    @abstractmethod
    def ensure_range_index(self, label: str, properties: Sequence[str]) -> None:
        """Create a range index if the requested index is absent."""

    @abstractmethod
    def ensure_constraint(
        self,
        constraint_type: str,
        label: str,
        properties: Sequence[str],
        entity_type: str = "NODE",
    ) -> None:
        """Create a node or relationship constraint if it is absent."""

    @abstractmethod
    def health_check(self) -> bool:
        """Return whether the backing store can execute a simple query."""

    @abstractmethod
    def close(self) -> None:
        """Release resources held by the store."""


class FalkorDBGraphStore(GraphStore):
    """FalkorDB-backed graph store."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: FalkorDB | None = None
        self._graph: Graph | None = None
        self._batch_lock = RLock()

    def connect(self) -> None:
        from falkordb import FalkorDB

        self._client = FalkorDB(
            host=self._settings.falkordb_host,
            port=self._settings.falkordb_port,
        )
        self._graph = self._client.select_graph(self._settings.falkordb_graph)
        self.run("RETURN 1", {})

    def run(self, query: str, parameters: Mapping[str, object]) -> QueryResult:
        if self._graph is None:
            raise RuntimeError("GraphStore is not connected; call connect() first")
        result = self._graph.query(query, params=dict(parameters))
        return QueryResult(rows=tuple(tuple(row) for row in result.result_set))

    def batch(self, queries: Sequence[ParameterizedQuery]) -> list[QueryResult]:
        with self._batch_lock:
            return [self.run(item.query, item.parameters) for item in queries]

    def ensure_range_index(self, label: str, properties: Sequence[str]) -> None:
        if self._graph is None:
            raise RuntimeError("GraphStore is not connected; call connect() first")
        requested = tuple(properties)
        if not requested:
            raise ValueError("A range index requires at least one property")
        indexes = self._graph.list_indices().result_set
        if any(
            row[0] == label
            and all(prop in row[1] and "RANGE" in row[2].get(prop, []) for prop in requested)
            for row in indexes
        ):
            return
        self._graph.create_node_range_index(label, *requested)

    def ensure_constraint(
        self,
        constraint_type: str,
        label: str,
        properties: Sequence[str],
        entity_type: str = "NODE",
    ) -> None:
        if self._graph is None:
            raise RuntimeError("GraphStore is not connected; call connect() first")
        normalized_type = constraint_type.upper()
        normalized_entity_type = entity_type.upper()
        if normalized_type not in {"MANDATORY", "UNIQUE"}:
            raise ValueError("constraint_type must be MANDATORY or UNIQUE")
        if normalized_entity_type not in {"NODE", "RELATIONSHIP"}:
            raise ValueError("entity_type must be NODE or RELATIONSHIP")
        requested = tuple(properties)
        if not requested:
            raise ValueError("A constraint requires at least one property")
        constraints = self._graph.list_constraints()
        existing = next(
            (
                item
                for item in constraints
                if item["type"] == normalized_type
                and item["label"] == label
                and item["entitytype"] == normalized_entity_type
                and tuple(item["properties"]) == requested
            ),
            None,
        )
        if existing is None and normalized_entity_type == "RELATIONSHIP":
            if normalized_type != "MANDATORY":
                raise ValueError("FalkorDB relationship constraints only support MANDATORY")
            self._graph.create_edge_mandatory_constraint(label, *requested)
        elif existing is None and normalized_type == "UNIQUE":
            self._graph.create_node_unique_constraint(label, *requested)
        elif existing is None:
            self._graph.create_node_mandatory_constraint(label, *requested)
        self._wait_for_constraint(normalized_type, normalized_entity_type, label, requested)

    def _wait_for_constraint(
        self,
        constraint_type: str,
        entity_type: str,
        label: str,
        properties: tuple[str, ...],
    ) -> None:
        if self._graph is None:
            raise RuntimeError("GraphStore is not connected; call connect() first")
        deadline = monotonic() + 30
        while True:
            constraint = next(
                (
                    item
                    for item in self._graph.list_constraints()
                    if item["type"] == constraint_type
                    and item["entitytype"] == entity_type
                    and item["label"] == label
                    and tuple(item["properties"]) == properties
                ),
                None,
            )
            if constraint is not None:
                status = constraint["status"]
                if status == "OPERATIONAL":
                    return
                if status == "FAILED":
                    raise RuntimeError(
                        f"{constraint_type} constraint on {label}{properties} is in FAILED state"
                    )
            if monotonic() >= deadline:
                raise TimeoutError(
                    f"Timed out waiting for {constraint_type} constraint on {label}{properties}"
                )
            sleep(0.1)

    def health_check(self) -> bool:
        try:
            return self.run("RETURN 1", {}).rows == ((1,),)
        except (OSError, RedisError, RuntimeError):
            return False

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
            self._graph = None


class InMemoryGraphStore(GraphStore):
    """Small in-memory fake supporting the smoke-test node operations."""

    _create = "CREATE (n:Smoke {name: $name}) RETURN n.name"
    _read = "MATCH (n:Smoke {name: $name}) RETURN n.name"

    def __init__(self) -> None:
        self._connected = False
        self._nodes: set[str] = set()
        self._indexes: set[tuple[str, tuple[str, ...]]] = set()
        self._constraints: set[tuple[str, str, str, tuple[str, ...]]] = set()
        self._lock = RLock()

    def connect(self) -> None:
        self._connected = True

    def run(self, query: str, parameters: Mapping[str, object]) -> QueryResult:
        if not self._connected:
            raise RuntimeError("GraphStore is not connected; call connect() first")
        name = parameters.get("name")
        if not isinstance(name, str):
            raise ValueError("The in-memory graph requires a string 'name' parameter")
        with self._lock:
            if query == self._create:
                self._nodes.add(name)
                return QueryResult(rows=((name,),))
            if query == self._read:
                return QueryResult(rows=((name,),) if name in self._nodes else ())
        raise NotImplementedError("The in-memory graph only supports its smoke-test queries")

    def batch(self, queries: Sequence[ParameterizedQuery]) -> list[QueryResult]:
        with self._lock:
            previous_nodes = self._nodes.copy()
            try:
                return [self.run(item.query, item.parameters) for item in queries]
            except (NotImplementedError, RuntimeError, ValueError):
                self._nodes = previous_nodes
                raise

    def ensure_range_index(self, label: str, properties: Sequence[str]) -> None:
        if not self._connected:
            raise RuntimeError("GraphStore is not connected; call connect() first")
        if not properties:
            raise ValueError("A range index requires at least one property")
        self._indexes.add((label, tuple(properties)))

    def ensure_constraint(
        self,
        constraint_type: str,
        label: str,
        properties: Sequence[str],
        entity_type: str = "NODE",
    ) -> None:
        if not self._connected:
            raise RuntimeError("GraphStore is not connected; call connect() first")
        normalized_type = constraint_type.upper()
        normalized_entity_type = entity_type.upper()
        if normalized_type not in {"MANDATORY", "UNIQUE"}:
            raise ValueError("constraint_type must be MANDATORY or UNIQUE")
        if normalized_entity_type not in {"NODE", "RELATIONSHIP"}:
            raise ValueError("entity_type must be NODE or RELATIONSHIP")
        if normalized_entity_type == "RELATIONSHIP" and normalized_type != "MANDATORY":
            raise ValueError("FalkorDB relationship constraints only support MANDATORY")
        if not properties:
            raise ValueError("A constraint requires at least one property")
        self._constraints.add((normalized_entity_type, normalized_type, label, tuple(properties)))

    def health_check(self) -> bool:
        return self._connected

    def close(self) -> None:
        self._connected = False
