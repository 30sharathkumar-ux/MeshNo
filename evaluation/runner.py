"""Public runner interface for built-in and external adapters."""

from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass

from .scenarios import CASES, METRICS, Case, Dependency, MemoryAdapter, Metric, Write


@dataclass(frozen=True)
class Check:
    metric: Metric
    query: dict[str, object]
    expected: tuple[str, ...]
    actual: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return self.actual == self.expected


def run_case(case: Case, memory: MemoryAdapter) -> list[Check]:
    """Execute writes and links, then check every action and every terminal probe."""
    checks = []
    writes = [s for s in case.steps if isinstance(s, Write)]
    decisions = dict(zip((w.id for w in writes), case.actions, strict=True))
    for step in case.steps:
        if isinstance(step, Dependency):
            memory.link(step)
        else:
            actual = memory.ingest(step)
            checks.append(Check("action", asdict(step), (decisions[step.id],), (actual,)))
    for p in case.probes:
        query = {"slot": asdict(p.slot), "valid": p.valid, "known": p.known}
        actual_values = memory.observe(p.metric, p.slot, p.valid, p.known)
        checks.append(Check(p.metric, query, p.expected, tuple(sorted(actual_values))))
    return checks


def evaluate(factory: Callable[[], MemoryAdapter], cases: Sequence[Case] = CASES) -> dict:
    """Use this entry point to evaluate an external adapter with identical fixtures."""
    results = {}
    totals = {metric: {"correct": 0, "total": 0} for metric in METRICS}
    for case in cases:
        adapter = factory()
        try:
            checks = run_case(case, adapter)
        finally:
            close = getattr(adapter, "close", None)
            if close is not None:
                close()
        results[case.name] = {
            "passed": all(c.passed for c in checks),
            "checks": [{**asdict(c), "passed": c.passed} for c in checks],
        }
        for check in checks:
            # Negative controls gate the case but are outside the recall denominator.
            if check.metric in {"disclosure", "stale"} and not check.expected:
                continue
            count = totals[check.metric]
            count["correct"] += int(check.passed)
            count["total"] += 1
    return {
        "passed": sum(r["passed"] for r in results.values()),
        "scenarios": results,
        "metrics": {
            m: {**c, "rate": c["correct"] / c["total"] if c["total"] else None}
            for m, c in totals.items()
        },
    }
