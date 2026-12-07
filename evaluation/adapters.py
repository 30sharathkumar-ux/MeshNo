"""Offline projections for the scoped Server A workload."""

from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from temporal_graph_memory.cascade import dependent_status
from temporal_graph_memory.decision_engine import Assertion, Policy, Trust, classify, decide
from temporal_graph_memory.predicate_registry import RegistrySettings
from temporal_graph_memory.slots import SlotKey

from .scenarios import Dependency, Metric, Write


def evidence(event: Write) -> str:
    return f"{event.agent}/{event.source}"


@dataclass
class Claim:
    assertion: Assertion
    evidence: set[str]
    dispute: set[str] = field(default_factory=set)
    status: str = "ACTIVE"


class TemporalMemory:
    """Production classifier, decision policy and severity rules with in-memory revisions."""

    def __init__(self) -> None:
        settings = Path(__file__).resolve().parents[1] / "settings"
        self.policy = Policy.load(settings / "rulings.yaml")
        registry = RegistrySettings.model_validate(
            yaml.safe_load((settings / "predicates.yaml").read_text(encoding="utf-8"))
        )
        self.predicates = {p.name: p for p in registry.predicates}
        self.claims: dict[str, Claim] = {}
        self.snapshots: list[tuple[int, dict[str, Claim]]] = []
        self.edges: list[Dependency] = []

    def link(self, edge: Dependency) -> None:
        if edge.support not in self.claims or edge.dependent not in self.claims:
            raise ValueError("Dependency endpoint does not exist")
        self.edges.append(edge)

    def ingest(self, event: Write) -> str:
        incoming = Assertion(
            claim_id=event.id,
            slot=event.slot,
            value=event.value,
            effective_from=event.valid,
            recorded_at=event.recorded,
        )
        relation = classify(incoming, [c.assertion for c in self.claims.values()], self.predicates)
        ruling = decide(relation, Trust(), self.policy)
        for target in ruling.target_ids:
            old = self.claims[target]
            if ruling.action == "ASK":
                old.dispute.update((target, event.id))
            elif ruling.action == "NOOP":
                old.evidence.add(evidence(event))
            elif ruling.close_at is not None:
                old.assertion = old.assertion.model_copy(update={"valid_to": ruling.close_at})
                for edge in self.edges:
                    if edge.support == target:
                        child = self.claims[edge.dependent]
                        child.status = dependent_status(
                            child.status, edge.weight, self.policy.cascade
                        )
        if ruling.action in {"COEXIST", "MODIFY", "REPLACE"}:
            self.claims[event.id] = Claim(
                incoming.model_copy(update={"valid_to": ruling.incoming_valid_to}),
                {evidence(event)},
            )
        self.snapshots.append((event.recorded, deepcopy(self.claims)))
        return ruling.action

    def observe(self, metric: Metric, slot: SlotKey, valid: int, known: int) -> tuple[str, ...]:
        snapshot = next((s for time, s in reversed(self.snapshots) if time <= known), {})
        result: list[str] = []
        for claim in snapshot.values():
            a = claim.assertion
            if (
                a.slot != slot
                or valid < a.start
                or (a.valid_to is not None and valid >= a.valid_to)
            ):
                continue
            if metric == "disclosure":
                result.extend(claim.dispute)
            elif metric == "provenance":
                result.extend(claim.evidence)
            elif metric == "stale":
                if claim.status != "ACTIVE":
                    result.append(f"{a.claim_id}/{claim.status}")
            elif claim.status == "ACTIVE":
                result.append(a.value)
        return tuple(sorted(result))


class LatestWins:
    """Overwrite discards previous slot records. Append retains all arrival records."""

    def __init__(self, *, append: bool) -> None:
        self.append = append
        self.rows: dict[SlotKey, list[Write]] = {}

    def winner(self, eligible: list[Write]) -> Write:
        return eligible[-1]

    def ingest(self, event: Write) -> str:
        rows = self.rows.setdefault(event.slot, [])
        # Normalize the observable outcome to the same decision vocabulary.
        action = "REPLACE" if rows else "COEXIST"
        if not self.append:
            rows.clear()
        rows.append(event)
        return action

    def link(self, edge: Dependency) -> None:
        pass

    def observe(self, metric: Metric, slot: SlotKey, valid: int, known: int) -> tuple[str, ...]:
        eligible = [r for r in self.rows.get(slot, []) if r.valid <= valid and r.recorded <= known]
        if not eligible or metric in {"disclosure", "stale"}:
            return ()
        winner = self.winner(eligible)
        if metric == "provenance":
            return tuple(sorted({evidence(r) for r in eligible if r.value == winner.value}))
        return (winner.value,)


class EffectiveTime(LatestWins):
    """Keep every report. Break effective-time ties by recorded time, then greatest ID."""

    def __init__(self) -> None:
        super().__init__(append=True)

    def winner(self, eligible: list[Write]) -> Write:
        return max(eligible, key=lambda row: (row.valid, row.recorded, row.id))

    def ingest(self, event: Write) -> str:
        rows = self.rows.setdefault(event.slot, [])
        previous = self.winner(rows) if rows else None
        rows.append(event)
        if previous is None:
            return "COEXIST"
        if previous.value == event.value:
            return "NOOP"
        return "REPLACE" if self.winner(rows) == event else "COEXIST"


class RulesLite(LatestWins):
    """One winner per entity/attribute. Chat evidence carries a ten-tick recency penalty."""

    def __init__(self) -> None:
        super().__init__(append=True)

    @staticmethod
    def rank(event: Write) -> tuple[int, int, str]:
        penalty = 10 if "chat" in event.source else 0
        return event.recorded - penalty, event.recorded, event.id

    def ingest(self, event: Write) -> str:
        rows = self.rows.setdefault(SlotKey(event.slot.entity, event.slot.attribute), [])
        old = max(rows, key=self.rank, default=None)
        rows.append(event)
        if old is None:
            return "COEXIST"
        return "REPLACE" if self.rank(event) > self.rank(old) else "NOOP"

    def observe(self, metric: Metric, slot: SlotKey, valid: int, known: int) -> tuple[str, ...]:
        rows = self.rows.get(SlotKey(slot.entity, slot.attribute), [])
        winner = max(
            (r for r in rows if r.valid <= valid and r.recorded <= known),
            key=self.rank,
            default=None,
        )
        if winner is None or metric in {"stale", "disclosure"}:
            return ()
        return (evidence(winner) if metric == "provenance" else winner.value,)
