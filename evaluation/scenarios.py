"""Project-derived Server A fixtures. All times are fixed integer ticks."""

from dataclasses import dataclass
from typing import Literal, Protocol

from temporal_graph_memory.slots import SlotKey

Metric = Literal["current", "action", "disclosure", "stale", "provenance", "history"]
METRICS: tuple[Metric, ...] = ("current", "action", "disclosure", "stale", "provenance", "history")


@dataclass(frozen=True)
class Write:
    id: str
    slot: SlotKey
    value: str
    valid: int
    recorded: int
    source: str
    agent: str = "ops"


@dataclass(frozen=True)
class Dependency:
    dependent: str
    support: str
    weight: float


@dataclass(frozen=True)
class Probe:
    metric: Metric
    slot: SlotKey
    expected: tuple[str, ...]
    valid: int = 100
    known: int = 100


class MemoryAdapter(Protocol):
    """One fresh instance per case. Observe receives only the query, never the oracle."""

    def ingest(self, event: Write) -> str: ...
    def link(self, edge: Dependency) -> None: ...
    def observe(self, metric: Metric, slot: SlotKey, valid: int, known: int) -> tuple[str, ...]: ...


@dataclass(frozen=True)
class Case:
    name: str
    steps: tuple[Write | Dependency, ...]
    actions: tuple[str, ...]
    probes: tuple[Probe, ...]


PY = SlotKey.from_parts("server a", "python_version", {"env": "prod"})
STAGE = SlotKey.from_parts("server a", "python_version", {"env": "staging"})
DB = SlotKey.from_parts("server a", "db_engine", {"env": "prod"})
BUILD = SlotKey.from_parts("server a", "owner")
OLD = Write("old", PY, "3.10", 10, 10, "runbook")
NEW = Write("new", PY, "3.12", 30, 40, "migration")

CASES = (
    Case(
        "migration",
        (OLD, NEW),
        ("COEXIST", "REPLACE"),
        (
            Probe("current", PY, ("3.12",)),
            Probe("history", PY, ("3.10",), 29),
            Probe("history", PY, ("3.10",), 30, 39),
            Probe("history", PY, ("3.12",), 30, 40),
            Probe("provenance", PY, ("ops/migration",)),
        ),
    ),
    Case(
        "staging",
        (NEW, Write("stage", STAGE, "3.13", 30, 41, "staging-log")),
        ("COEXIST", "COEXIST"),
        (
            Probe("current", PY, ("3.12",)),
            Probe("current", STAGE, ("3.13",)),
            Probe("disclosure", STAGE, ()),
        ),
    ),
    Case(
        "corroboration",
        (NEW, Write("chat", PY, "3.12", 30, 41, "release-chat", "release")),
        ("COEXIST", "NOOP"),
        (
            Probe("current", PY, ("3.12",)),
            Probe("provenance", PY, ("ops/migration", "release/release-chat")),
        ),
    ),
    Case(
        "database-dispute",
        (
            Write("db", DB, "postgres", 10, 10, "database-runbook"),
            Write("alt", DB, "redis", 10, 12, "database-chat"),
        ),
        ("COEXIST", "ASK"),
        (
            Probe("current", DB, ("postgres",)),
            Probe("disclosure", DB, ("alt", "db")),
            Probe("provenance", DB, ("ops/database-runbook",)),
        ),
    ),
    Case(
        "retired-support",
        (
            OLD,
            Write("build", BUILD, "Build team", 12, 12, "build-manifest"),
            Dependency("build", "old", 0.9),
            NEW,
        ),
        ("COEXIST", "COEXIST", "REPLACE"),
        (
            Probe("current", PY, ("3.12",)),
            Probe("stale", BUILD, ("build/NEEDS_RECOMPUTE",)),
            Probe("stale", PY, ()),
        ),
    ),
    Case(
        "late-history",
        (NEW, Write("archive", PY, "3.9", 5, 50, "archive")),
        ("COEXIST", "COEXIST"),
        (
            Probe("current", PY, ("3.12",)),
            Probe("history", PY, (), 5, 49),
            Probe("history", PY, ("3.9",), 5, 50),
            Probe("history", PY, ("3.9",), 29),
            Probe("history", PY, ("3.12",), 30),
            Probe("provenance", PY, ("ops/archive",), 5),
        ),
    ),
)

# Independent variations exercise distinct slots, arrival intervals and cascade thresholds.
for name, slot, first, challenger, weight, stale in (
    ("runtime-review", STAGE, "3.11", "3.13", 0.5, "UNCERTAIN"),
    ("database-review", DB, "sqlite", "mysql", 0.2, "STALE"),
    ("runtime-backfill", PY, "3.11", "3.14", 0.85, "NEEDS_RECOMPUTE"),
):
    CASES += (
        Case(
            name,
            (
                Write("base", slot, first, 10, 15, "catalog"),
                Write("team", BUILD, "Ops", 12, 16, "roster"),
                Dependency("team", "base", weight),
                Write("upgrade", slot, challenger, 25, 35, "release-log"),
                Write("alternative", slot, "unknown", 25, 38, "incident-chat"),
            ),
            ("COEXIST", "COEXIST", "REPLACE", "ASK"),
            (
                Probe("disclosure", slot, ("alternative", "upgrade")),
                Probe("stale", BUILD, (f"team/{stale}",)),
                Probe("history", slot, (first,), 25, 34),
                Probe("history", slot, (challenger,), 25, 35),
                Probe("provenance", slot, ("ops/release-log",)),
                Probe("current", slot, (challenger,)),
            ),
        ),
    )


REGIONAL_DB = SlotKey.from_parts("server b", "db_engine", {"region": "west"})
ADDITIONAL_CASES = (
    Case(
        "regional-migration",
        (
            Write("catalog", REGIONAL_DB, "postgres", 10, 12, "catalog"),
            Write("cutover", REGIONAL_DB, "mysql", 30, 40, "release-log"),
        ),
        ("COEXIST", "REPLACE"),
        (
            Probe("history", REGIONAL_DB, ("postgres",), 30, 39),
            Probe("history", REGIONAL_DB, ("mysql",), 30, 40),
            Probe("current", REGIONAL_DB, ("mysql",)),
            Probe("provenance", REGIONAL_DB, ("ops/release-log",)),
        ),
    ),
    Case(
        "regional-disagreement",
        (
            Write("inventory", REGIONAL_DB, "sqlite", 20, 24, "inventory"),
            Write("inspection", REGIONAL_DB, "redis", 20, 28, "inspection"),
        ),
        ("COEXIST", "ASK"),
        (
            Probe("history", REGIONAL_DB, ("sqlite",), 20, 27),
            Probe("current", REGIONAL_DB, ("sqlite",)),
            Probe("disclosure", REGIONAL_DB, ("inspection", "inventory")),
            Probe("provenance", REGIONAL_DB, ("ops/inventory",)),
        ),
    ),
)
CASES += ADDITIONAL_CASES
