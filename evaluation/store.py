"""Real local FalkorDB adapter. Each instance owns one disposable graph."""

from uuid import uuid4

from falkordb import FalkorDB

from temporal_graph_memory.config import Settings
from temporal_graph_memory.graph_store import FalkorDBGraphStore
from temporal_graph_memory.intents import Route
from temporal_graph_memory.runtime import initialize
from temporal_graph_memory.slots import SlotKey
from temporal_graph_memory.writes import IngestRequest

from .scenarios import Dependency, Metric, Write


class StoreMemory:
    def __init__(self) -> None:
        self.name = "server_a_eval_" + uuid4().hex
        self.settings = Settings(falkordb_graph=self.name)
        self.store = FalkorDBGraphStore(self.settings)
        self.time = 0
        try:
            self.services = initialize(self.store, "evaluation")
        except Exception:
            self.close()
            raise
        self.services.writer.clock = lambda: self.time
        self.services.planner.clock = lambda: 100
        self.ids: dict[str, str] = {}
        self.aliases: dict[str, str] = {}

    def close(self) -> None:
        self.store.close()
        db = FalkorDB(host=self.settings.falkordb_host, port=self.settings.falkordb_port)
        try:
            if self.name in db.list_graphs():
                db.select_graph(self.name).delete()
        finally:
            db.close()

    def ingest(self, event: Write) -> str:
        self.time = event.recorded
        result = self.services.writer.ingest_claim(
            IngestRequest(
                idempotency_key=event.id,
                entity=event.slot.entity,
                attribute=event.slot.attribute,
                scope=dict(event.slot.scope),
                value=event.value,
                effective_from=event.valid,
                source_kind="message" if "chat" in event.source else "document",
                source_id=event.source,
                agent_id=event.agent,
            )
        )
        if result.claim_id:
            self.ids[event.id] = result.claim_id
            self.aliases.setdefault(result.claim_id, event.id)
        return result.action

    def link(self, edge: Dependency) -> None:
        self.services.writer.depends_on(
            self.ids[edge.dependent], self.ids[edge.support], edge.weight
        )

    def observe(self, metric: Metric, slot: SlotKey, valid: int, known: int) -> tuple[str, ...]:
        packet = self.services.planner.recall(slot, Route(intent="AS_OF", at=valid), known_at=known)
        if metric == "disclosure":
            return tuple(sorted(self.aliases[i] for i in packet.contested_ids))
        values = []
        for c in packet.claims:
            if metric == "stale":
                if c.label == "STALE":
                    values.append(f"{self.aliases[c.claim_id]}/{c.status}")
            elif c.value is not None and not c.contested_only and c.label != "STALE":
                if metric == "provenance":
                    values.extend(f"{agent}/{source}" for agent, source in c.support)
                else:
                    values.append(c.value)
        return tuple(sorted(values))
