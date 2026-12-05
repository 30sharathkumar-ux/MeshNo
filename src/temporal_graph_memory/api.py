"""REST endpoints for temporal recall and human graph review."""

import json
import os
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Security
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, ConfigDict
from redis.exceptions import RedisError
from starlette.exceptions import HTTPException as HTTPError

from temporal_graph_memory import dashboard
from temporal_graph_memory.config import Settings
from temporal_graph_memory.graph_store import FalkorDBGraphStore
from temporal_graph_memory.intents import Route
from temporal_graph_memory.mcp_tools import (
    ExplainRuling,
    Id,
    Prose,
    Recall,
    Remember,
    Services,
    Slot,
)
from temporal_graph_memory.recall import BudgetTooSmall
from temporal_graph_memory.runtime import initialize
from temporal_graph_memory.temporal import ClaimRevision, IncompleteHistory
from temporal_graph_memory.writes import (
    Choice,
    CommitRejected,
    IngestRequest,
    KeyReuse,
    MissingRecord,
    ReviewUnavailable,
    WriteContention,
    WriteResult,
)


class Note(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Prose


class Decision(Note):
    choice: Choice


class Problem(BaseModel):
    code: str
    message: str


class Failure(BaseModel):
    error: Problem


class Health(BaseModel):
    status: Literal["ok"]


class RecalledClaim(BaseModel):
    claim_id: str
    label: Literal["CURRENT", "HISTORICAL", "CONTESTED", "STALE", "QUARANTINED-hidden"]
    entity: str
    attribute: str
    scope: list[tuple[str, str]]
    value: str | None
    valid_from: int
    valid_to: int | None
    known_from: int
    known_to: int | None
    needs_review: bool
    status: str
    contested_only: bool
    agents: list[str]
    sources: list[str]
    ruling: str | None


class RulingReference(BaseModel):
    ruling_id: str
    action: str
    time: int


class RecallResponse(BaseModel):
    intent: Route
    valid_at: int
    known_at: int | None
    claims: list[RecalledClaim]
    text: str
    contested_ids: list[str]
    truncated: bool
    chain: list[RulingReference]


class RulingDetail(BaseModel):
    ruling_id: str
    action: str
    reasons: list[str]
    policy_version: str
    recorded_at: int
    actor: str | None
    relation: str | None


def services(req: Request) -> Services:
    result: Services = req.app.state.services
    return result


S = Annotated[Services, Depends(services)]
api_key = APIKeyHeader(name="X-API-Key", auto_error=False)


async def unique_ingest_fields(request: Request) -> None:
    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("Duplicate JSON object key in ingest request")
        return fields

    json.loads(await request.body(), object_pairs_hook=unique)


def create_app() -> FastAPI:
    key = os.environ.get("MESHNO_API_KEY")

    def authenticate(provided: Annotated[str | None, Security(api_key)]) -> None:
        if key and not secrets.compare_digest((provided or "").encode(), key.encode()):
            raise HTTPException(401, "A valid API key is required.")

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        store = FalkorDBGraphStore(Settings.from_env())
        try:
            application.state.services = initialize(store, "rest-host")
            yield
        finally:
            store.close()

    app = FastAPI(
        title="Meshno Memory API",
        version="1.0",
        lifespan=lifespan,
        dependencies=[Depends(authenticate)] if key else [],
        responses={n: {"model": Failure} for n in (401, 404, 409, 422, 500, 503)},
    )
    origins = os.environ.get("MESHNO_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in origins.split(",") if o.strip()],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-API-Key"],
    )

    def failed(status: int, code: str, message: str) -> JSONResponse:
        return JSONResponse(
            status_code=status, content={"error": {"code": code, "message": message}}
        )

    @app.exception_handler(Exception)
    async def unexpected(_: Request, exc: Exception) -> JSONResponse:
        return failed(500, "internal_error", "The server could not complete the operation.")

    @app.exception_handler(HTTPError)
    async def http_error(_: Request, exc: HTTPError) -> JSONResponse:
        return failed(
            exc.status_code,
            {401: "unauthorized", 404: "not_found", 503: "store_unavailable"}.get(
                exc.status_code, "http_error"
            ),
            str(exc.detail),
        )

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        issue = exc.errors()[0]
        return failed(422, "invalid_request", f"{'.'.join(map(str, issue['loc']))}: {issue['msg']}")

    async def domain(_: Request, exc: Exception) -> JSONResponse:
        if isinstance(exc, RedisError):
            return failed(503, "store_unavailable", "FalkorDB is unavailable.")
        if isinstance(exc, MissingRecord):
            return failed(404, "not_found", str(exc))
        if isinstance(exc, BudgetTooSmall):
            return failed(422, "budget_too_small", str(exc))
        if isinstance(exc, ValueError) and not isinstance(exc, IncompleteHistory):
            return failed(422, "invalid_input", str(exc))
        return failed(409, "conflict", str(exc))

    for cls in (
        RedisError,
        MissingRecord,
        KeyReuse,
        ReviewUnavailable,
        CommitRejected,
        WriteContention,
        ValueError,
        IncompleteHistory,
    ):
        app.add_exception_handler(cls, domain)

    @app.get("/health")
    def health(s: S) -> Health:
        if not s.store.health_check():
            raise HTTPException(503, "FalkorDB is unavailable.")
        return Health(status="ok")

    @app.post("/ingest", dependencies=[Depends(unique_ingest_fields)])
    def ingest(body: Remember, s: S) -> WriteResult:
        return s.writer.ingest_claim(IngestRequest(**body.model_dump(), agent_id=s.agent_id))

    @app.post("/recall")
    def recall(body: Recall, s: S) -> RecallResponse:
        return RecallResponse.model_validate(body.execute(s))

    @app.get("/slots")
    def slots(s: S) -> list[dashboard.SlotInfo]:
        return dashboard.slots(s)

    @app.post("/history")
    def history(body: Slot, s: S) -> list[ClaimRevision]:
        return list(s.planner.reader.history(body.key()))

    @app.get("/conflicts")
    def conflicts(s: S, entity: Id | None = None) -> list[dashboard.Dispute]:
        return dashboard.disputes(s, entity)

    @app.post("/conflicts/{conflict_id}/resolve")
    def resolve(conflict_id: Id, body: Decision, s: S) -> WriteResult:
        return s.writer.resolve_conflict(conflict_id, body.choice, body.reason)

    @app.get("/quarantine")
    def quarantined(s: S, entity: Id | None = None) -> list[dashboard.AuditClaim]:
        return list(dashboard.audit_claims(s, entity).values())

    @app.post("/claims/{claim_id}/quarantine")
    def quarantine(claim_id: Id, body: Note, s: S) -> WriteResult:
        return s.writer.quarantine(claim_id, body.reason)

    @app.post("/claims/{claim_id}/release")
    def release(claim_id: Id, s: S, body: Note | None = None) -> WriteResult:
        return s.writer.release(claim_id, body.reason) if body else s.writer.release(claim_id)

    @app.get("/rulings")
    def rulings(
        s: S,
        entity: Id | None = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> list[dashboard.FeedItem]:
        return dashboard.feed(s, entity, limit, offset)

    @app.get("/rulings/{ruling_id}")
    def ruling(ruling_id: Id, s: S) -> RulingDetail:
        return RulingDetail.model_validate(ExplainRuling(ruling_id=ruling_id).execute(s))

    @app.post("/rulings/{ruling_id}/undo")
    def undo(ruling_id: Id, s: S) -> WriteResult:
        return s.writer.undo_ruling(ruling_id)

    @app.get("/rulings/{ruling_id}/cascade")
    def cascade(ruling_id: Id, s: S) -> dashboard.CascadeView:
        return dashboard.cascade_view(s, ruling_id)

    @app.post("/demo", status_code=201)
    def demo(s: S) -> dashboard.SlotInfo:
        """Create an independent sample entity and return its initial timeline slot."""
        return dashboard.seed_demo(s)

    return app


app = create_app()
