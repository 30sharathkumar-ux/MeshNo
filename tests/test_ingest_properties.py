from uuid import uuid4

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from temporal_graph_memory.mcp_tools import Remember
from temporal_graph_memory.slots import SlotKey
from temporal_graph_memory.temporal import TemporalReader
from temporal_graph_memory.writes import IngestRequest, KeyReuse


@given(st.one_of(st.text(max_size=80), st.integers(), st.booleans(), st.floats()))
def test_ingest_date_contract(raw):
    data = {**Remember.example, "effective_from": raw}
    if type(raw) is int and -(2**63) <= raw < 2**63:
        assert Remember.model_validate(data).effective_from == raw
    else:
        with pytest.raises(ValidationError):
            Remember.model_validate(data)


@given(st.integers(2049, 100000), st.sampled_from(["a", "\u754c", "\U0001fab4"]))
def test_oversize_ingest_rejected(size, char):
    fields = {**Remember.example, "value": char * size}
    with pytest.raises(ValidationError, match="2048"):
        Remember.model_validate(fields)
    with pytest.raises(ValidationError, match="2048"):
        IngestRequest.model_validate({**fields, "agent_id": "ops"})


@pytest.mark.integration
@settings(max_examples=24, deadline=None)
@given(value=st.text(min_size=1, max_size=60).filter(lambda v: bool(v.strip())))
def test_unicode_writer_replays_only_identical_keys(store, value):
    from pathlib import Path

    from temporal_graph_memory.decision_engine import Policy
    from temporal_graph_memory.writes import ClaimWriter

    unique = uuid4().hex
    writer = ClaimWriter(store, Policy.load(Path("settings/rulings.yaml")), clock=lambda: 100)
    req = IngestRequest(
        entity=unique,
        attribute="owner",
        value=value,
        agent_id="ops",
        source_kind="document",
        source_id="fuzz",
        idempotency_key=unique,
    )
    first = writer.ingest_claim(req)
    assert writer.ingest_claim(req) == first
    with pytest.raises(KeyReuse):
        writer.ingest_claim(req.model_copy(update={"value": value + "!"}))
    rows = TemporalReader(store).history(SlotKey.from_parts(unique, "owner"))
    assert len(rows) == 1 and rows[0].value == value.strip()
