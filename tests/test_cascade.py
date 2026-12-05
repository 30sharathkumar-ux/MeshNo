from uuid import uuid4

import pytest

from temporal_graph_memory import write_queries
from temporal_graph_memory.decision_engine import CascadePolicy
from temporal_graph_memory.slots import SlotKey
from temporal_graph_memory.temporal import TemporalReader
from temporal_graph_memory.writes import (
    ClaimWriter,
    CommitRejected,
    IngestRequest,
    InvalidWrite,
    ReviewUnavailable,
)

pytestmark = pytest.mark.integration


def claim(writer, entity=None, **overrides):
    fields = dict(
        entity=entity or uuid4().hex,
        attribute="python_version",
        value="3.12",
        agent_id="ops",
        source_kind="document",
        source_id=uuid4().hex,
        idempotency_key=uuid4().hex,
        effective_from=10,
    )
    fields.update(overrides)
    return writer.ingest_claim(IngestRequest(**fields))


def statuses(store, *ids):
    return dict(
        store.run(
            "MATCH (c:Claim) WHERE c.claim_id IN $ids RETURN c.claim_id,c.status",
            {"ids": list(ids)},
        ).rows
    )


def test_chain_retirement_atomic_history_replay_and_undo(store, writer):
    entity, image_entity = uuid4().hex, uuid4().hex
    runtime = claim(writer, entity).claim_id
    image = claim(writer, image_entity).claim_id
    doc = claim(writer).claim_id
    writer.depends_on(image, runtime, 0.9)
    writer.depends_on(doc, image, 0.5)
    later = ClaimWriter(store, writer.policy, clock=lambda: 200)
    changed = claim(later, entity, value="3.13", effective_from=150)
    report = later.run_cascade(changed.ruling_id)
    assert not report.truncated and report.roots == (runtime,)
    assert [(e.claim_id, e.previous, e.current, e.depth) for e in report.entries] == [
        (image, "ACTIVE", "NEEDS_RECOMPUTE", 1),
        (doc, "ACTIVE", "UNCERTAIN", 2),
    ]
    assert statuses(store, image, doc) == {image: "NEEDS_RECOMPUTE", doc: "UNCERTAIN"}
    slot = SlotKey.from_parts(image_entity, "python_version")
    reader = TemporalReader(store)
    assert reader.value_known_at(slot, 160, 199)[0].status == "ACTIVE"
    assert reader.value_known_at(slot, 160, 200)[0].status == "NEEDS_RECOMPUTE"
    later.undo_ruling(changed.ruling_id)
    assert statuses(store, image, doc) == {image: "ACTIVE", doc: "ACTIVE"}
    assert later.run_cascade(changed.ruling_id) == report


def test_diamond_cycle_uses_strongest_lost_edge_once(store, writer):
    a, b, c, d = [claim(writer).claim_id for _ in range(4)]
    for child, parent, strength in [
        (b, a, 0.4),
        (c, a, 0.2),
        (d, b, 0.3),
        (d, c, 0.8),
        (b, d, 0.7),
        (a, d, 0.9),
    ]:
        writer.depends_on(child, parent, strength)
    result = writer.quarantine_claim(a, "Source document withdrawn")
    report = writer.run_cascade(result.ruling_id)
    assert len(report.entries) == 3
    assert statuses(store, a, b, c, d) == {
        a: "QUARANTINED",
        b: "UNCERTAIN",
        c: "STALE",
        d: "NEEDS_RECOMPUTE",
    }


@pytest.mark.parametrize(
    "weight,end,expected",
    [(0.6, None, "ACTIVE"), (0.59, None, "NEEDS_RECOMPUTE"), (0.9, 100, "NEEDS_RECOMPUTE")],
)
def test_alternative_strength_and_validity(store, writer, weight, end, expected):
    source, dependent = [claim(writer).claim_id for _ in range(2)]
    alternate = claim(writer, valid_to=end).claim_id
    writer.depends_on(dependent, source, 0.8)
    writer.depends_on(dependent, alternate, weight)
    result = writer.quarantine_claim(source, "Source unverified")
    (entry,) = writer.run_cascade(result.ruling_id).entries
    assert entry.claim_id == dependent and entry.current == expected
    assert statuses(store, dependent)[dependent] == expected


@pytest.mark.parametrize(
    "depth,nodes,count,truncated",
    [(1, 10, 1, True), (10, 1, 1, True), (2, 2, 2, False), (0, 10, 0, True)],
)
def test_bounded_traversal(store, writer, depth, nodes, count, truncated):
    writer = ClaimWriter(
        store,
        writer.policy.model_copy(
            update={"cascade": CascadePolicy(max_depth=depth, max_nodes=nodes)}
        ),
        clock=lambda: 100,
    )
    a, b, c = [claim(writer).claim_id for _ in range(3)]
    writer.depends_on(b, a, 1)
    writer.depends_on(c, b, 1)
    result = writer.quarantine_claim(a, "review")
    report = writer.run_cascade(result.ruling_id)
    assert len(report.entries) == count and report.truncated == truncated
    assert sum(s == "NEEDS_RECOMPUTE" for s in statuses(store, b, c).values()) == count


def test_clear_by_recomputation_or_new_support(store, writer):
    a, b, c, other = [claim(writer).claim_id for _ in range(4)]
    writer.depends_on(b, a, 0.2)
    writer.depends_on(c, a, 0.5)
    result = writer.quarantine_claim(a, "review")
    with pytest.raises(ReviewUnavailable):
        writer.clear_dependency_status(b, "checked")
    writer.clear_dependency_status(b, "rebuilt image", recomputed=True)
    writer.depends_on(c, other, 0.9)
    writer.clear_dependency_status(c, "replacement manifest verified")
    assert statuses(store, b, c) == {b: "ACTIVE", c: "ACTIVE"}
    assert len(writer.run_cascade(result.ruling_id).entries) == 2
    with pytest.raises(ReviewUnavailable):
        writer.undo_ruling(result.ruling_id)
    with pytest.raises(InvalidWrite):
        writer.depends_on(other, other, 0.5)


def test_anchor_cuts_off_descendants_and_node_budget_counts_inspections(store, writer):
    limited = ClaimWriter(
        store,
        writer.policy.model_copy(update={"cascade": CascadePolicy(max_nodes=2)}),
        clock=lambda: 100,
    )
    root, branch, backup = [claim(writer).claim_id for _ in range(3)]
    children = [claim(writer).claim_id for _ in range(3)]
    writer.depends_on(branch, root, 1)
    writer.depends_on(branch, backup, 1)
    for child in children:
        writer.depends_on(child, branch, 0.1)
    report = limited.run_cascade(limited.quarantine_claim(root, "archived").ruling_id)
    assert report.truncated and len(report.entries) == 2
    assert set(statuses(store, branch, *children).values()) == {"ACTIVE"}


def test_failed_cascade_rolls_back_trigger_and_all_dependent_slots(store, writer, monkeypatch):
    root, dependent = [claim(writer).claim_id for _ in range(2)]
    writer.depends_on(dependent, root, 1)
    run = store.run
    count = "MATCH (r:Ruling) RETURN count(r)"
    before = run(count, {}).rows

    def fail_terminal_check(query, parameters):
        if query == write_queries.COMMIT:
            parameters = {**parameters, "branch_count": parameters["branch_count"] + 1}
        return run(query, parameters)

    monkeypatch.setattr(store, "run", fail_terminal_check)
    with pytest.raises(CommitRejected):
        writer.quarantine_claim(root, "archived")
    assert statuses(store, root, dependent) == {root: "ACTIVE", dependent: "ACTIVE"}
    assert run(count, {}).rows == before


def test_dependency_changed_before_commit_forces_replan(store, writer, monkeypatch):
    entity = uuid4().hex
    source = claim(writer, entity).claim_id
    dependent, backup = [claim(writer).claim_id for _ in range(2)]
    writer.depends_on(dependent, source, 1)
    run = store.run
    attempts = 0

    def resupport_before_commit(query, parameters):
        nonlocal attempts
        if query == write_queries.COMMIT:
            attempts += 1
            if attempts == 1:
                writer.depends_on(dependent, backup, 1)
        return run(query, parameters)

    monkeypatch.setattr(store, "run", resupport_before_commit)
    result = claim(writer, entity, value="3.13", effective_from=20)
    assert attempts == 2
    (entry,) = writer.run_cascade(result.ruling_id).entries
    assert entry.current == entry.previous == "ACTIVE"


def test_late_retirement_checks_support_when_dependent_first_applies(store, writer):
    entity = uuid4().hex
    root = claim(writer, entity).claim_id
    backup = claim(writer, valid_to=30).claim_id
    dependent = claim(writer, effective_from=40).claim_id
    writer.depends_on(dependent, root, 0.9)
    writer.depends_on(dependent, backup, 0.9)
    changed = claim(writer, entity, value="3.13", effective_from=20)
    report = writer.run_cascade(changed.ruling_id)
    assert report.effective_at == 20
    assert statuses(store, dependent) == {dependent: "NEEDS_RECOMPUTE"}


def test_configured_thresholds_and_multiple_dependents_in_one_slot(store, writer):
    policy = writer.policy.model_copy(
        update={"cascade": CascadePolicy(strong=0.65, medium=0.25, alternative_minimum=0.8)}
    )
    configured = ClaimWriter(store, policy, clock=lambda: 100)
    entity = uuid4().hex
    root = claim(writer).claim_id
    first = claim(writer, entity, attribute="owner", value="one").claim_id
    second = claim(writer, entity, attribute="owner", value="two").claim_id
    backup = claim(writer).claim_id
    writer.depends_on(first, root, 0.65)
    writer.depends_on(first, backup, 0.75)
    writer.depends_on(second, root, 0.25)
    result = configured.quarantine_claim(root, "withdrawn")
    assert statuses(store, first, second) == {first: "NEEDS_RECOMPUTE", second: "UNCERTAIN"}
    configured.undo_ruling(result.ruling_id)
    assert statuses(store, first, second) == {first: "ACTIVE", second: "ACTIVE"}


def test_cascade_alternative_support_paths(store, writer):
    from temporal_graph_memory.cascade import plan_cascade

    root, anchor, guarded, weak, shared, strong, expired = [
        claim(writer).claim_id for _ in range(7)
    ]
    for child, parent, weight in [
        (guarded, root, 0.8),
        (guarded, anchor, 0.9),
        (weak, guarded, 0.2),
        (shared, weak, 0.9),
        (shared, root, 0.5),
        (strong, guarded, 0.9),
        (expired, guarded, 0.9),
    ]:
        writer.depends_on(child, parent, weight)
    # This dependent outlives the interval of its supporting claim.
    store.run("MATCH (c:Claim {claim_id:$id}) SET c.valid_from=30", {"id": expired})
    store.run("MATCH (c:Claim {claim_id:$id}) SET c.valid_to=25", {"id": guarded})
    report = plan_cascade(store, "test", [root], 15, CascadePolicy())
    assert all(e.current == "ACTIVE" for e in report.entries)
    assert "Independent" in next(e.reason for e in report.entries if e.claim_id == shared)
    store.run("MATCH (c:Claim {claim_id:$id}) SET c.status='UNCERTAIN'", {"id": guarded})
    report = plan_cascade(store, "test", [root], 15, CascadePolicy())
    assert next(e.current for e in report.entries if e.claim_id == guarded) == "UNCERTAIN"


def test_cascade_depth_limit_after_protected_shortcut(store, writer):
    from temporal_graph_memory.cascade import plan_cascade

    root, anchor, guarded, b, c, tail = [claim(writer).claim_id for _ in range(6)]
    for child, parent in [(guarded, root), (guarded, anchor), (b, root), (c, b), (tail, c), (b, c)]:
        writer.depends_on(child, parent, 0.9)
    writer.depends_on(tail, guarded, 0.2)
    report = plan_cascade(store, "depth", [root], 15, CascadePolicy(max_depth=2))
    states = {e.claim_id: e.current for e in report.entries}
    assert report.truncated and states[tail] == "ACTIVE"
    assert states[b] == states[c] == "NEEDS_RECOMPUTE"
