import socket

import pytest

from evaluation.adapters import TemporalMemory
from evaluation.runner import run_case
from evaluation.scenarios import CASES


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_offline_scenario(case, monkeypatch):
    def network_forbidden(*args, **kwargs):
        raise AssertionError("Scenario attempted to open a socket")

    monkeypatch.setattr(socket, "socket", network_forbidden)
    checks = run_case(case, TemporalMemory())
    assert all(c.passed for c in checks), [c for c in checks if not c.passed]


@pytest.mark.parametrize("real", [False, pytest.param(True, marks=pytest.mark.integration)])
def test_corroborating_provenance_at_recorded_cutoff(real):
    from evaluation.scenarios import NEW, Write
    from evaluation.store import StoreMemory

    memory = StoreMemory() if real else TemporalMemory()
    try:
        assert memory.ingest(NEW) == "COEXIST"
        assert (
            memory.ingest(Write("chat", NEW.slot, NEW.value, 30, 41, "release-chat", "release"))
            == "NOOP"
        )
        assert memory.observe("provenance", NEW.slot, 100, 40) == ("ops/migration",)
        assert memory.observe("provenance", NEW.slot, 100, 41) == (
            "ops/migration",
            "release/release-chat",
        )
        if real:
            (claim,) = memory.services.planner.recall(NEW.slot, "now").claims
            assert claim.agents == ("ops", "release")
            assert claim.sources == ("migration", "release-chat")
    finally:
        if real:
            memory.close()
