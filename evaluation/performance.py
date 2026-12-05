"""Local serial FalkorDB smoke test. Run with python -m evaluation.performance."""

from collections import Counter
from statistics import median
from time import perf_counter

from temporal_graph_memory import write_queries
from temporal_graph_memory.cascade import plan_cascade
from temporal_graph_memory.slots import SlotKey

from .scenarios import Write
from .store import StoreMemory


def main():
    db = StoreMemory()
    samples = {"ingest": [], "recall": [], "cascade": []}
    durations = Counter()
    calls = Counter()
    phase = "ingest"
    original = db.store.run

    def measured(query, parameters):
        start = perf_counter()
        try:
            return original(query, parameters)
        finally:
            key = (phase, query.strip())
            durations[key] += perf_counter() - start
            calls[key] += 1

    db.store.run = measured
    try:
        slots = [SlotKey.from_parts(f"perf-{i}", "python_version") for i in range(1000)]
        for i in range(10000):
            start = perf_counter()
            action = db.ingest(Write(str(i), slots[i % 1000], str(i // 1000), i, i, "manifest"))
            assert action == ("COEXIST" if i < 1000 else "REPLACE")
            samples["ingest"].append(perf_counter() - start)
        assert db.store.run("MATCH (c:Claim) RETURN count(c)", {}).rows == ((10000,),)
        phase = "recall"
        for slot in slots[::10]:
            start = perf_counter()
            assert db.observe("current", slot, 10000, 10000) == ("9",)
            samples["recall"].append(perf_counter() - start)
        phase = "link setup"
        for i in range(1, 9):
            db.services.writer.depends_on(db.ids[str(9000 + i)], db.ids[str(8999 + i)], 0.9)
        phase = "cascade"
        for _ in range(100):
            start = perf_counter()
            report = plan_cascade(
                db.store, "probe", [db.ids["9000"]], 10000, db.services.writer.policy.cascade
            )
            assert len(report.entries) == 8
            samples["cascade"].append(perf_counter() - start)
        for name, times in samples.items():
            times.sort()
            print(
                f"{name} n={len(times)} median={1000 * median(times):.3f} ms "
                f"p95={1000 * times[(95 * len(times) - 1) // 100]:.3f} ms"
            )
        names = {
            v.strip(): k
            for k, v in vars(write_queries).items()
            if k.isupper() and isinstance(v, str)
        }
        for (phase, query), duration in durations.most_common(3):
            print(phase, names.get(query, query[:90]), calls[phase, query], f"{duration:.2f} s")
    finally:
        db.close()


if __name__ == "__main__":
    main()
