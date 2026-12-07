"""Run the offline comparison and write the complete check-level report."""

import argparse
import json
from collections.abc import Callable
from pathlib import Path

from .adapters import EffectiveTime, LatestWins, RulesLite, TemporalMemory
from .runner import evaluate
from .scenarios import CASES, METRICS, MemoryAdapter
from .store import StoreMemory


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=[c.name for c in CASES])
    parser.add_argument("--report", type=Path, default=Path("evaluation-report.json"))
    args = parser.parse_args()
    cases = [c for c in CASES if not args.scenario or c.name == args.scenario]
    systems: dict[str, Callable[[], MemoryAdapter]] = {
        "Temporal (in-memory)": TemporalMemory,
        "Temporal (FalkorDB)": StoreMemory,
        "Append + effective time": EffectiveTime,
        "Rules-lite": RulesLite,
        "Naive overwrite": lambda: LatestWins(append=False),
        "Append latest-wins": lambda: LatestWins(append=True),
    }
    reports = {name: evaluate(factory, cases) for name, factory in systems.items()}
    output = {"schema_version": 2, "suite": "project-derived-server-a", "systems": reports}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"{'System':20} {'cases':>7}" + "".join(f"{m:>12}" for m in METRICS))
    for name, report in reports.items():
        cells = [f"{report['passed']}/{len(cases)}"]
        for c in report["metrics"].values():
            cells.append(f"{c['correct']}/{c['total']}" if c["total"] else "-")
        print(f"{name:20} {cells[0]:>7}" + "".join(f"{v:>12}" for v in cells[1:]))
        for scenario, result in report["scenarios"].items():
            if not result["passed"]:
                failed = sorted({c["metric"] for c in result["checks"] if not c["passed"]})
                print(f"  {scenario} ({', '.join(failed)})")
    print(f"Report written to {args.report}")
    return int(
        any(
            reports[name]["passed"] != len(cases)
            for name in ("Temporal (in-memory)", "Temporal (FalkorDB)")
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
