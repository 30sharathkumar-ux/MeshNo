import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier, local
from uuid import uuid4

import pytest
from falkordb import FalkorDB
from hypothesis import given
from hypothesis import settings as hypothesis_settings
from hypothesis import strategies as st
from redis.exceptions import ResponseError

from temporal_graph_memory import write_queries as queries
from temporal_graph_memory.config import Settings
from temporal_graph_memory.decision_engine import Policy
from temporal_graph_memory.graph_store import FalkorDBGraphStore
from temporal_graph_memory.predicate_registry import PredicateRegistry
from temporal_graph_memory.schema import apply_migrations
from temporal_graph_memory.schema_queries import CLAIMS_FIRST_RECORDED_BY
from temporal_graph_memory.slots import SlotKey
from temporal_graph_memory.temporal import TemporalReader
from temporal_graph_memory.writes import (
    ClaimWriter,
    CommitRejected,
    IngestRequest,
    InvalidWrite,
    KeyReuse,
    ReviewUnavailable,
)

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def store():
    settings = replace(Settings.from_env(), falkordb_graph="write_test_" + uuid4().hex)
    db = FalkorDBGraphStore(settings)
    db.connect()
    try:
        apply_migrations(db)
        PredicateRegistry.from_yaml(db, ROOT / "settings/predicates.yaml")
        yield db
    finally:
        client = FalkorDB(host=settings.falkordb_host, port=settings.falkordb_port)
        try:
            client.select_graph(settings.falkordb_graph).delete()
        finally:
            client.close()
            db.close()


@pytest.fixture
def writer(store):
    return ClaimWriter(store, Policy.load(ROOT / "settings/rulings.yaml"), clock=lambda: 100)


def request(entity, value="3.12", start=10, **kw):
    return IngestRequest(
        entity=entity,
        attribute=kw.pop("attribute", "python_version"),
        value=value,
        effective_from=start,
        source_id=uuid4().hex,
        source_kind="document",
        agent_id=uuid4().hex,
        idempotency_key=uuid4().hex,
        **kw,
    )


def claims(store, entity):
    rows = store.run(
        "MATCH (c:Claim {entity_id:$entity}) WHERE c.retracted_at IS NULL "
        "RETURN c.value,c.valid_from,c.valid_to,c.status ORDER BY c.valid_from,c.value",
        {"entity": entity},
    ).rows
    return tuple((json.loads(row[0]), *row[1:]) for row in rows)


def test_recorded_time_snapshot_preserves_claim_state_before_later_retirement(store):
    entity = f"known-at-{uuid4().hex}"
    clock = iter((100, 200))
    writer = ClaimWriter(
        store, Policy.load(ROOT / "settings/rulings.yaml"), clock=lambda: next(clock)
    )
    original = writer.ingest_claim(request(entity, "3.10", 10))
    writer.ingest_claim(request(entity, "3.12", 20))

    reader = TemporalReader(store)
    slot = SlotKey.from_parts(entity, "python_version")

    snapshot = reader.value_known_at(slot, valid_T=25, known_T=150)
    assert [(claim.claim_id, claim.value, claim.status, claim.valid_to) for claim in snapshot] == [
        (original.claim_id, "3.10", "ACTIVE", None)
    ]


def test_first_recorded_by_query_is_not_a_historical_snapshot(store):
    entity = f"first-recorded-{uuid4().hex}"
    clock = iter((100, 200))
    writer = ClaimWriter(
        store, Policy.load(ROOT / "settings/rulings.yaml"), clock=lambda: next(clock)
    )
    original = writer.ingest_claim(request(entity, "3.10", 10))
    writer.ingest_claim(request(entity, "3.12", 20))

    rows = store.run(
        CLAIMS_FIRST_RECORDED_BY,
        {"entity_id": entity, "at": 150},
    ).rows

    assert rows == ((original.claim_id, "python_version", "{}", '"3.10"', "RETIRED", 100),)


def test_recorded_time_snapshot_tracks_retirement_and_undo(store):
    entity = f"retirement-undo-{uuid4().hex}"
    clock = iter((100, 200, 300))
    writer = ClaimWriter(
        store, Policy.load(ROOT / "settings/rulings.yaml"), clock=lambda: next(clock)
    )
    original = writer.ingest_claim(request(entity, "3.10", 10))
    replacement = writer.ingest_claim(request(entity, "3.12", 20))
    reader = TemporalReader(store)
    slot = SlotKey.from_parts(entity, "python_version")

    assert [claim.value for claim in reader.value_known_at(slot, 25, 150)] == ["3.10"]
    assert [claim.value for claim in reader.value_known_at(slot, 25, 250)] == ["3.12"]
    writer.undo_ruling(replacement.ruling_id)
    restored = reader.value_known_at(slot, 25, 350)
    assert [(claim.claim_id, claim.value) for claim in restored] == [(original.claim_id, "3.10")]


def test_backdated_correction_changes_only_later_recorded_snapshots(store):
    entity = f"correction-{uuid4().hex}"
    clock = iter((100, 200, 300))
    writer = ClaimWriter(
        store, Policy.load(ROOT / "settings/rulings.yaml"), clock=lambda: next(clock)
    )
    original = writer.ingest_claim(request(entity, "3.12", 10))
    correction = writer.ingest_claim(
        request(entity, "3.11", None, corrects_claim_id=original.claim_id)
    )
    reader = TemporalReader(store)
    slot = SlotKey.from_parts(entity, "python_version")

    assert [claim.value for claim in reader.value_known_at(slot, 15, 150)] == ["3.12"]
    assert [claim.value for claim in reader.value_known_at(slot, 15, 250)] == ["3.11"]
    writer.undo_ruling(correction.ruling_id)
    assert [claim.value for claim in reader.value_known_at(slot, 15, 350)] == ["3.12"]


@pytest.mark.parametrize(
    "value,start,cap,action,edge",
    [
        ("3.12", 20, 1, "NOOP", None),
        ("3.12.4", 20, 1, "MODIFY", "REFINES"),
        ("3.13", 20, 1, "REPLACE", "RETIRES"),
        ("3.13", 5, 1, "COEXIST", None),
        ("3.13", 10, 1, "ASK", "CONFLICTS_WITH"),
        ("3.13", 20, 0.1, "QUARANTINE", None),
    ],
)
def test_ingest_and_undo_all_actions(store, writer, value, start, cap, action, edge):
    entity = uuid4().hex
    old = writer.ingest_claim(request(entity))
    before = claims(store, entity)
    req = request(entity, value, start, trust_cap=cap)
    result = writer.ingest_claim(req)
    assert result.action == action
    assert writer.ingest_claim(req) == result
    assert store.run(
        "MATCH (r:Ruling {ruling_id:$id})-[:DERIVED_FROM]->(e:Evidence), "
        "(r)-[:ASSERTED_BY]->(a:Agent) RETURN e.source_id,a.agent_id",
        {"id": result.ruling_id},
    ).rows == ((req.source_id, req.agent_id),)
    if result.created:
        assert store.run(
            "MATCH (c:Claim {claim_id:$id})-[:ABOUT]->(s:Entity), "
            "(c)-[:DERIVED_FROM]->(e:Evidence),(c)-[:ASSERTED_BY]->(a:Agent), "
            "(c)-[:USES_PREDICATE]->(p:Predicate),(c)-[:RULED_BY]->(r:Ruling) "
            "RETURN s.entity_id,e.source_id,a.agent_id,p.name,r.action",
            {"id": result.claim_id},
        ).rows == ((entity, req.source_id, req.agent_id, "python_version", action),)
    if edge:
        assert store.run(
            "MATCH (c:Claim {claim_id:$new})-[e]->(:Claim {claim_id:$old}) RETURN type(e)",
            {"new": result.claim_id, "old": old.claim_id},
        ).rows == ((edge,),)
    if action in {"REPLACE", "MODIFY"}:
        assert claims(store, entity)[0] == ("3.12", 10, start, "RETIRED")
    if action in {"ASK", "QUARANTINE"}:
        assert ("3.13", start, None, "QUARANTINED") in claims(store, entity)
    if action == "COEXIST":
        assert claims(store, entity)[0] == ("3.13", 5, 10, "ACTIVE")
    if action == "NOOP":
        assert claims(store, entity) == before
    writer.undo_ruling(result.ruling_id)
    assert claims(store, entity) == before
    if action in {"REPLACE", "MODIFY"}:
        assert store.run(
            "MATCH ()-[e]->() WHERE e.ruling_id=$id RETURN e.reversed_by IS NOT NULL",
            {"id": result.ruling_id},
        ).rows == ((True,),)
    assert writer.ingest_claim(req) == result


@pytest.mark.parametrize("choice", ["keep_new", "keep_old", "keep_both"])
def test_resolution_and_reversal(store, writer, choice):
    entity = uuid4().hex
    writer.ingest_claim(request(entity))
    ask = writer.ingest_claim(request(entity, "3.13"))
    before = claims(store, entity)
    resolution = writer.resolve_conflict(ask.conflict_id, choice, "Reviewed deploy manifest")
    assert resolution.reasons == ("Reviewed deploy manifest",)
    state = "MATCH ()-[e:CONFLICTS_WITH {conflict_id:$id}]->() RETURN e.status"
    assert store.run(state, {"id": ask.conflict_id}).rows == ((choice.upper(),),)
    if choice == "keep_new":
        assert claims(store, entity) == (("3.12", 10, 10, "RETIRED"), ("3.13", 10, None, "ACTIVE"))
    if choice == "keep_both":
        assert store.run(
            "MATCH (c:Claim {claim_id:$id}) RETURN c.status,c.contested_only", {"id": ask.claim_id}
        ).rows == (("ACTIVE", True),)
    with pytest.raises(ReviewUnavailable):
        writer.resolve_conflict(ask.conflict_id, choice, "duplicate review")
    writer.undo_ruling(resolution.ruling_id)
    assert claims(store, entity) == before
    assert store.run(state, {"id": ask.conflict_id}).rows == (("OPEN",),)
    writer.undo_ruling(ask.ruling_id)


def test_temporary_replacement(store, writer):
    entity = uuid4().hex
    writer.ingest_claim(request(entity))
    result = writer.ingest_claim(request(entity, "3.13", 20, valid_to=30))
    assert claims(store, entity) == (
        ("3.12", 10, 20, "RETIRED"),
        ("3.13", 20, 30, "ACTIVE"),
        ("3.12", 30, None, "ACTIVE"),
    )
    writer.undo_ruling(result.ruling_id)
    assert claims(store, entity) == (("3.12", 10, None, "ACTIVE"),)


@pytest.mark.parametrize("has_predecessor", [False, True])
def test_database_failure_after_graph_mutations_rolls_everything_back(
    store, writer, monkeypatch, has_predecessor
):
    entity = uuid4().hex
    if has_predecessor:
        writer.ingest_claim(request(entity))
    attribute = "python_version" if has_predecessor else uuid4().hex
    req = request(entity, "3.13", 20, attribute=attribute)
    run = store.run

    def fail_late(query, parameters):
        if query == queries.COMMIT:
            # An absent endpoint trips the terminal constraint after the mutations.
            parameters = {**parameters, "affected": [*parameters["affected"], "missing-endpoint"]}
        return run(query, parameters)

    counts = "MATCH (n) RETURN count(n)"
    edges = "MATCH ()-[e]->() RETURN count(e)"
    before = (run(counts, {}), run(edges, {}))
    timeline = claims(store, entity)
    with monkeypatch.context() as patch:
        patch.setattr(store, "run", fail_late)
        with pytest.raises(CommitRejected) as error:
            writer.ingest_claim(req)
        assert isinstance(error.value.__cause__, ResponseError)
    assert (run(counts, {}), run(edges, {})) == before
    assert claims(store, entity) == timeline
    assert writer.ingest_claim(req).revision == (2 if has_predecessor else 1)


@pytest.mark.parametrize("duplicate", [True, False])
def test_concurrent_writers_start_from_same_revision(store, writer, monkeypatch, duplicate):
    entity = uuid4().hex
    left = request(entity)
    right = left if duplicate else request(entity, "3.13")
    run = store.run
    seen = local()
    barrier = Barrier(2)

    def synchronized(query, parameters):
        if query == queries.COMMIT and not getattr(seen, "ready", False):
            seen.ready = True
            barrier.wait(timeout=10)
        return run(query, parameters)

    monkeypatch.setattr(store, "run", synchronized)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(writer.ingest_claim, [left, right]))
    if duplicate:
        assert results[0] == results[1]
        with pytest.raises(KeyReuse):
            writer.ingest_claim(left.model_copy(update={"value": "different"}))
    else:
        assert {r.action for r in results} == {"COEXIST", "ASK"}
    assert sum(row[3] == "ACTIVE" for row in claims(store, entity)) == 1


def test_lost_commit_reply_returns_stored_result_on_retry(store, writer, monkeypatch):
    req = request(uuid4().hex)
    run = store.run

    def lose_reply(query, params):
        result = run(query, params)
        if query == queries.COMMIT:
            raise ConnectionError("simulated disconnect after commit")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(store, "run", lose_reply)
        with pytest.raises(ConnectionError):
            writer.ingest_claim(req)
    assert writer.ingest_claim(req).revision == 1
    assert len(claims(store, req.entity)) == 1


def test_invalid_window_and_unknown_predicate_leave_graph_untouched(store, writer):
    attribute = uuid4().hex
    req = request(uuid4().hex, attribute=attribute, valid_to=9)
    with pytest.raises(InvalidWrite):
        writer.ingest_claim(req)
    assert (
        store.run("MATCH (p:Predicate {name:$name}) RETURN p.name", {"name": attribute}).rows == ()
    )


def test_undo_requires_reverse_slot_order(writer):
    entity = uuid4().hex
    first = writer.ingest_claim(request(entity))
    second = writer.ingest_claim(request(entity, "3.13", 20))
    with pytest.raises(ReviewUnavailable):
        writer.undo_ruling(first.ruling_id)
    reverse = writer.undo_ruling(second.ruling_id)
    assert writer.undo_ruling(second.ruling_id) == reverse
    assert writer.undo_ruling(first.ruling_id).revision == 4


def test_independent_scopes_are_classified_without_sharing_revision(store, writer):
    entity = uuid4().hex
    first = writer.ingest_claim(request(entity, scope={"env": "prod"}))
    second = writer.ingest_claim(request(entity, "3.13", scope={"env": "staging"}))
    assert first.revision == second.revision == 1
    assert second.action == "COEXIST"
    assert store.run(
        "MATCH (r:Ruling {ruling_id:$id}) RETURN r.relation", {"id": second.ruling_id}
    ).rows == (("SCOPED_COEXIST",),)


def test_predicate_reload_during_ingest_replans_before_commit(store, writer, monkeypatch):
    name = uuid4().hex
    store.run("CREATE (:Predicate {name:$name, cardinality:'single'})", {"name": name})
    entity = uuid4().hex
    writer.ingest_claim(request(entity, attribute=name))
    run = store.run
    attempts = 0

    def reload_on_first_commit(query, parameters):
        nonlocal attempts
        if query == queries.COMMIT:
            attempts += 1
            if attempts == 1:
                run("MATCH (p:Predicate {name:$name}) SET p.cardinality='multi'", {"name": name})
        return run(query, parameters)

    monkeypatch.setattr(store, "run", reload_on_first_commit)
    result = writer.ingest_claim(request(entity, "3.13", attribute=name))
    assert attempts == 2
    assert result.action == "COEXIST"
    assert result.revision == 2
    assert all(row[3] == "ACTIVE" for row in claims(store, entity))


def test_march_as_known_in_april_and_june(store):
    from datetime import date

    def day(text):
        return (date.fromisoformat(text) - date(1970, 1, 1)).days * 86_400_000

    clock = iter(map(day, ["2024-04-01", "2024-06-01", "2024-07-01"]))
    writer = ClaimWriter(
        store, Policy.load(ROOT / "settings/rulings.yaml"), clock=lambda: next(clock)
    )
    entity = uuid4().hex
    slot = SlotKey.from_parts(entity, "python_version")
    old = writer.ingest_claim(request(entity, "3.12", day("2024-03-01")))
    correction = writer.ingest_claim(request(entity, "3.11", None, corrects_claim_id=old.claim_id))
    reader = TemporalReader(store)
    march = day("2024-03-15")
    assert [r.value for r in reader.value_known_at(slot, march, day("2024-04-15"))] == ["3.12"]
    assert [r.value for r in reader.value_known_at(slot, march, day("2024-06-01"))] == ["3.11"]
    assert correction.action == "CORRECT"
    assert any(
        r.claim_id == old.claim_id and r.retracted_at == day("2024-06-01")
        for r in reader.history(slot)
    )
    writer.undo_ruling(correction.ruling_id)
    assert [r.value for r in reader.value_known_at(slot, march, day("2024-06-15"))] == ["3.11"]
    assert [r.value for r in reader.value_valid_at(slot, march)] == ["3.12"]
    assert reader.timeline(entity.upper()) == reader.history(slot)


@hypothesis_settings(max_examples=18, deadline=None)
@given(
    st.lists(
        st.tuples(st.integers(0, 9), st.one_of(st.none(), st.integers(1, 4))),
        min_size=2,
        max_size=7,
        unique_by=lambda entry: entry[0],
    )
)
def test_temporal_sequences_against_discrete_calendar(store, sequence):
    entity = uuid4().hex
    slot = SlotKey.from_parts(entity, "python_version")
    clock = iter(range(100, 120))
    writer = ClaimWriter(
        store, Policy.load(ROOT / "settings/rulings.yaml"), clock=lambda: next(clock)
    )
    reader = TemporalReader(store)
    calendar = [None] * 14
    snapshots = [calendar.copy()]
    for step, (start, duration) in enumerate(sequence):
        value = f"build-{step}"
        end = start + duration if duration else None
        # A generated start can coincide with a resumed interval. Give that
        # equal-date conflict an explicit winner so the oracle tests interval algebra.
        writer.ingest_claim(request(entity, value, start, valid_to=end, trust_tier=step + 1))
        incumbent = calendar[start]
        for t in range(start, min(end or len(calendar), len(calendar))):
            if calendar[t] != incumbent:
                break
            calendar[t] = value
        snapshots.append(calendar.copy())
    history = reader.history(slot)
    for step, expected in enumerate(snapshots):
        known = 99 + step
        holes = reader.gaps(slot, 0, len(expected), known)
        point = sequence[max(0, step - 1)][0]
        assert [r.value for r in reader.value_known_at(slot, point, known)] == (
            [] if expected[point] is None else [expected[point]]
        )
        for t, value in enumerate(expected):
            observed = [
                r
                for r in history
                if r.known_from <= known
                and (r.known_to is None or known < r.known_to)
                and r.covers(t)
                and r.retracted_at is None
                and r.status != "QUARANTINED"
            ]
            assert [r.value for r in observed] == ([] if value is None else [value])
            assert any(a <= t < b for a, b in holes) == (value is None)


def test_same_millisecond_and_backward_clock(store):
    entity = uuid4().hex
    clock = iter((100, 90, 110))
    writer = ClaimWriter(
        store, Policy.load(ROOT / "settings/rulings.yaml"), clock=lambda: next(clock)
    )
    reader = TemporalReader(store)
    slot = SlotKey.from_parts(entity, "python_version")
    writer.ingest_claim(request(entity, "3.9", 10))
    replacement = writer.ingest_claim(request(entity, "3.12", 20))
    assert reader.value_known_at(slot, 25, 99) == ()
    assert [r.value for r in reader.value_known_at(slot, 25, 100)] == ["3.12"]
    writer.undo_ruling(replacement.ruling_id)
    assert [r.value for r in reader.value_known_at(slot, 25, 109)] == ["3.12"]
    assert [r.value for r in reader.value_known_at(slot, 25, 110)] == ["3.9"]
    assert all(r.known_to is None or r.known_to >= r.known_from for r in reader.history(slot))


def test_late_history_and_explicit_gap(store, writer):
    entity = uuid4().hex
    reader = TemporalReader(store)
    slot = SlotKey.from_parts(entity, "python_version")
    writer.ingest_claim(request(entity, "3.12", 2024))
    writer.ingest_claim(request(entity, "3.9", 2023))
    writer.ingest_claim(request(entity, "3.8", 2020, valid_to=2022))
    assert [(r.value, r.valid_from, r.valid_to) for r in reader.history(slot)] == [
        ("3.8", 2020, 2022),
        ("3.9", 2023, 2024),
        ("3.12", 2024, None),
    ]
    assert reader.gaps(slot, 2020, 2025, 100) == ((2022, 2023),)
    assert reader.value_valid_at(slot, 2022) == ()
    assert [r.value for r in reader.value_valid_at(slot, 2024)] == ["3.12"]


def test_timeline_across_scopes_and_multi_values(store, writer):
    entity = uuid4().hex
    writer.ingest_claim(request(entity, "alpha", attribute="owner", scope={"env": "prod"}))
    writer.ingest_claim(request(entity, "beta", attribute="owner", scope={"env": "prod"}))
    writer.ingest_claim(request(entity, "gamma", attribute="owner", scope={"env": "stage"}))
    reader = TemporalReader(store)
    prod = SlotKey.from_parts(entity, "owner", {"env": "prod"})
    assert {r.value for r in reader.value_known_at(prod, 10, 100)} == {"alpha", "beta"}
    assert {r.value for r in reader.timeline(entity)} == {"alpha", "beta", "gamma"}
