"""Environment-backed application settings."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Settings:
    app_env: str = "development"
    log_level: str = "INFO"
    falkordb_host: str = "127.0.0.1"
    falkordb_port: int = 6379
    falkordb_graph: str = "memory"

    @classmethod
    def from_env(cls) -> Settings:
        defaults = cls()
        port_text = os.environ.get("FALKORDB_PORT", str(defaults.falkordb_port))
        try:
            port = int(port_text)
        except ValueError as exc:
            raise ValueError("FALKORDB_PORT must be an integer") from exc
        if not 1 <= port <= 65535:
            raise ValueError("FALKORDB_PORT must be between 1 and 65535")

        log_level = os.environ.get("LOG_LEVEL", defaults.log_level).upper()
        if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"Unsupported LOG_LEVEL: {log_level}")

        return cls(
            app_env=os.environ.get("APP_ENV", defaults.app_env),
            log_level=log_level,
            falkordb_host=os.environ.get("FALKORDB_HOST", defaults.falkordb_host),
            falkordb_port=port,
            falkordb_graph=os.environ.get("FALKORDB_GRAPH", defaults.falkordb_graph),
        )
