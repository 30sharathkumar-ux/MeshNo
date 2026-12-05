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
