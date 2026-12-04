"""Run the Server A temporal-memory story against a dedicated FalkorDB graph."""

from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import chain
from pathlib import Path
from typing import Literal
from uuid import uuid4

from temporal_graph_memory.config import Settings
from temporal_graph_memory.decision_engine import Policy
from temporal_graph_memory.graph_store import FalkorDBGraphStore
from temporal_graph_memory.predicate_registry import PredicateRegistry
from temporal_graph_memory.schema import apply_migrations
from temporal_graph_memory.slots import SlotKey
from temporal_graph_memory.temporal import ClaimRevision, TemporalReader
from temporal_graph_memory.writes import ClaimWriter, IngestRequest

ROOT = Path(__file__).resolve().parents[1]
SourceKind = Literal["message", "document"]


def _epoch_ms(value: date) -> int:
    return int(datetime.combine(value, datetime.min.time(), tzinfo=UTC).timestamp() * 1000)


def _display(values: tuple[ClaimRevision, ...]) -> list[str]:
    return [f"{claim.value} ({claim.claim_id})" for claim in values]


def _request(
    *,
    entity: str,
    attribute: str,
    value: str,
    source_kind: SourceKind,
    source_id: str,
    effective_from: int,
    scope: dict[str, str] | None = None,
) -> IngestRequest:
    return IngestRequest(
        idempotency_key=f"server-a-demo/{uuid4().hex}",
        entity=entity,
        attribute=attribute,
        scope=scope or {},
        value=value,
        source_kind=source_kind,
        source_id=source_id,
        agent_id="server-a-demo",
        effective_from=effective_from,
        evidence_type=source_kind,
        trust_tier=1,
        trust_cap=1.0,
    )


def run_demo(effective_date: date, reported_date: date, graph_name: str) -> None:
    if reported_date <= effective_date:
        raise ValueError("The migration report date must be after its effective date")

    baseline_date = effective_date - timedelta(days=180)
    effective_at = _epoch_ms(effective_date)
    reported_at = _epoch_ms(reported_date)
    clock_values = iter(
        chain(
            (_epoch_ms(baseline_date), reported_at),
            range(reported_at + 1, reported_at + 5),
        )
    )
    settings = replace(Settings.from_env(), falkordb_graph=graph_name)
    store = FalkorDBGraphStore(settings)
    entity = f"server-a-{uuid4().hex}"
    production_slot = SlotKey.from_parts(entity, "python_version", {"env": "prod"})
    staging_slot = SlotKey.from_parts(entity, "python_version", {"env": "staging"})
    db_slot = SlotKey.from_parts(entity, "db_engine", {"env": "prod"})

    try:
        store.connect()
        apply_migrations(store)
        registry = PredicateRegistry.from_yaml(store, ROOT / "settings" / "predicates.yaml")
        writer = ClaimWriter(
            store,
            Policy.load(ROOT / "settings" / "rulings.yaml"),
            registry,
            clock=lambda: next(clock_values),
        )
        reader = TemporalReader(store)

        initial = writer.ingest_claim(
            _request(
                entity=entity,
                attribute="python_version",
                value="3.10",
                source_kind="document",
                source_id="runbook.md",
                effective_from=_epoch_ms(baseline_date),
                scope={"env": "prod"},
            )
        )
        print(f"1. Runbook: Server A uses Python 3.10 -> {initial.action}")

        migration = writer.ingest_claim(
            _request(
                entity=entity,
                attribute="python_version",
                value="3.12",
                source_kind="document",
                source_id="migration-record.md",
                effective_from=effective_at,
                scope={"env": "prod"},
            )
        )
        old_interval = store.run(
            "MATCH (c:Claim {claim_id:$claim_id}) RETURN c.status, c.valid_to",
            {"claim_id": initial.claim_id},
        ).rows[0]
        print(
            f"2. Migration report: Python 3.12 effective {effective_date.isoformat()} "
            f"-> {migration.action}; Python 3.10 closed at "
            f"{old_interval[1]} ({old_interval[0]})"
        )

        now = reader.value_valid_at(production_slot, reported_at + 10)
        before_migration = reader.value_valid_at(production_slot, effective_at - 1)
        before_report = reader.value_known_at(production_slot, effective_at + 1, reported_at - 1)
        print(f"3. Query NOW -> {_display(now)}")
        print(f"   AS_OF {effective_date - timedelta(days=1)} -> {_display(before_migration)}")
        print(
            f"   AS_OF valid {effective_date}, known before {reported_date} "
            f"report -> {_display(before_report)}"
        )

        staging = writer.ingest_claim(
            _request(
                entity=entity,
                attribute="python_version",
                value="3.13",
                source_kind="message",
                source_id="staging-deploy-message",
                effective_from=effective_at,
                scope={"env": "staging"},
            )
        )
        staging_values = reader.value_valid_at(staging_slot, reported_at + 10)
        print(f"4. Staging reports Python 3.13 -> {staging.action}: {_display(staging_values)}")

        claims_before_corroboration = len(reader.history(production_slot))
        slack = writer.ingest_claim(
            _request(
                entity=entity,
                attribute="python_version",
                value="3.12",
                source_kind="message",
                source_id="slack-release-confirmation",
                effective_from=effective_at,
                scope={"env": "prod"},
            )
        )
        claims_after_corroboration = len(reader.history(production_slot))
        print(
            f"5. Slack confirms Python 3.12 -> {slack.action}; "
            f"claim count {claims_before_corroboration} -> {claims_after_corroboration}"
        )

        first_database = writer.ingest_claim(
            _request(
                entity=entity,
                attribute="db_engine",
                value="postgres",
                source_kind="document",
                source_id="database-runbook.md",
                effective_from=effective_at,
                scope={"env": "prod"},
            )
        )
        disagreement = writer.ingest_claim(
            _request(
                entity=entity,
                attribute="db_engine",
                value="redis",
                source_kind="message",
                source_id="database-slack-message",
                effective_from=effective_at,
                scope={"env": "prod"},
            )
        )
        print(f"6. Database baseline -> {first_database.action} at trust tier 1")
        print(
            f"   Current accepted database value -> "
            f"{_display(reader.value_valid_at(db_slot, reported_at + 10))}"
        )
        print(
            f"   Equal-trust disagreement -> "
            f"{'CONTESTED' if disagreement.action == 'ASK' else disagreement.action}; "
            f"ruling {disagreement.ruling_id}; conflict {disagreement.conflict_id}"
        )
        print(f"Demo data remains in FalkorDB graph {graph_name!r}; entity {entity!r}.")
    finally:
        store.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--effective-date", type=date.fromisoformat, default=date(2024, 6, 1))
    parser.add_argument("--reported-date", type=date.fromisoformat, default=date(2024, 6, 15))
    parser.add_argument("--graph", default="server_a_demo")
    args = parser.parse_args()
    run_demo(args.effective_date, args.reported_date, args.graph)


if __name__ == "__main__":
    main()
