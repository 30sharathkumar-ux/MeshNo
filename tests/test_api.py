from uuid import uuid4

import pytest
from falkordb import FalkorDB
from fastapi.testclient import TestClient

from temporal_graph_memory.api import create_app
from temporal_graph_memory.config import Settings


@pytest.fixture
def client(monkeypatch):
    graph = "rest_test_" + uuid4().hex
    monkeypatch.setenv("FALKORDB_GRAPH", graph)
    monkeypatch.setenv("MESHNO_API_KEY", "local-test")
    monkeypatch.setenv("MESHNO_CORS_ORIGINS", "http://example.test")
    settings = Settings.from_env()
    db = FalkorDB(host=settings.falkordb_host, port=settings.falkordb_port)
    try:
        with TestClient(create_app()) as http:
            yield http
    finally:
        try:
            if graph in db.list_graphs():
                db.select_graph(graph).delete()
        finally:
            db.close()


@pytest.mark.integration
def test_http_review_workflow(client):
    assert client.get("/health").json()["error"]["code"] == "unauthorized"
    client.headers["X-API-Key"] = "local-test"
    assert client.get("/health").json() == {"status": "ok"}
    preflight = client.options(
        "/ingest",
        headers={
            "Origin": "http://example.test",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "X-API-Key",
        },
    )
    assert preflight.headers["access-control-allow-origin"] == "http://example.test"
    schema = client.get("/openapi.json").json()
    assert (
        "/rulings/{ruling_id}/undo" in schema["paths"] and schema["components"]["securitySchemes"]
    )
    assert client.get("/slots").json() == []
    invalid = client.post("/ingest", json={})
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "invalid_request"

    slot = client.post("/demo").json()
    assert slot in client.get("/slots").json()
    rows = client.post("/history", json=slot).json()
    assert {r["value"] for r in rows} == {"3.10", "3.11", "3.12"}
    assert any(r["known_to"] is not None for r in rows)
    rulings = client.get("/rulings", params={"entity": slot["entity"]}).json()
    trigger = next(r for r in rulings if r["action"] == "REPLACE" and r["revision"] == 2)
    report = client.get(f"/rulings/{trigger['ruling_id']}/cascade").json()
    assert len(report["edges"]) == 2 and report["report"]["edges"] == report["edges"]
    assert {e["current"] for e in report["report"]["entries"]} == {"NEEDS_RECOMPUTE", "UNCERTAIN"}
    (dispute,) = client.get("/conflicts").json()
    assert dispute["challenger"]["sources"] == ["deployment-report"]
    assert dispute["incumbent"]["value"] == "postgres"
    receipt = client.post(
        f"/conflicts/{dispute['conflict_id']}/resolve",
        json={"choice": "keep_new", "reason": "Reviewed source"},
    ).json()
    assert receipt["action"] == "KEEP_NEW" and client.get("/conflicts").json() == []
    assert client.get(f"/rulings/{receipt['ruling_id']}").json()["action"] == "KEEP_NEW"
    assert client.post(f"/rulings/{receipt['ruling_id']}/undo").json()["action"] == "UNDO"
    assert client.get("/conflicts").json()[0]["conflict_id"] == dispute["conflict_id"]

    item = next(c for c in client.get("/quarantine").json() if c["attribute"] == "deploy_region")
    cid = item["claim_id"]
    assert client.post(f"/claims/{cid}/release").json()["action"] == "RELEASE"
    assert (
        client.post(f"/claims/{cid}/quarantine", json={"reason": "Check again"}).json()["action"]
        == "QUARANTINE"
    )
    request = {
        **slot,
        "attribute": "owner",
        "value": "ops",
        "source_kind": "document",
        "source_id": "inventory",
        "idempotency_key": "rest-assertion",
    }
    receipt = client.post("/ingest", json=request).json()
    packet = client.post("/recall", json={**slot, "attribute": "owner"}).json()
    assert any(c["claim_id"] == receipt["claim_id"] for c in packet["claims"])
    assert client.get("/rulings/missing").status_code == 404


@pytest.mark.integration
@pytest.mark.parametrize(
    "fields", ['"value":"first","value":"second"', '"scope":{"env":"a","env":"b"}']
)
def test_duplicate_ingest_fields_leave_graph_empty(client, fields):
    import json

    from temporal_graph_memory.mcp_tools import Remember

    body = json.dumps(Remember.example)[:-1] + "," + fields + "}"
    client.headers["X-API-Key"] = "local-test"
    response = client.post("/ingest", content=body, headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    assert "Duplicate" in response.json()["error"]["message"]
    assert client.get("/slots").json() == []
