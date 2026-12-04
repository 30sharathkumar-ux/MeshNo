import pytest

from temporal_graph_memory.config import Settings


def test_settings_read_typed_environment_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FALKORDB_PORT", "6380")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("APP_ENV", "test")

    settings = Settings.from_env()

    assert settings.falkordb_port == 6380
    assert settings.log_level == "DEBUG"
    assert settings.app_env == "test"


def test_settings_reject_invalid_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FALKORDB_PORT", "not-a-port")

    with pytest.raises(ValueError, match="integer"):
        Settings.from_env()
