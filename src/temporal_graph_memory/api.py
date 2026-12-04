"""Minimal REST health endpoint for the scaffold."""

from fastapi import FastAPI, HTTPException

from temporal_graph_memory.config import Settings
from temporal_graph_memory.graph_store import FalkorDBGraphStore
from temporal_graph_memory.logging_config import configure_logging
from temporal_graph_memory.schema import apply_migrations

settings = Settings.from_env()
configure_logging(settings.log_level)
store = FalkorDBGraphStore(settings)
store.connect()
apply_migrations(store)

app = FastAPI(title="Temporal Graph Memory")


@app.get("/health")
def health() -> dict[str, str]:
    if not store.health_check():
        raise HTTPException(status_code=503, detail="FalkorDB is unavailable")
    return {"status": "ok"}
