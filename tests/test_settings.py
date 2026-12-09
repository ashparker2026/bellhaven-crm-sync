from bellhaven_sync.endpoints import READ_ONLY_PATHS, WRITE_PATHS
from bellhaven_sync.settings import load_settings


def test_missing_token_is_reported_without_inventing_one(tmp_path, monkeypatch):
    monkeypatch.delenv("BELLHAVEN_API_TOKEN", raising=False)
    monkeypatch.delenv("BELLHAVEN_ALLOW_WRITES", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "BELLHAVEN_API_BASE_URL=https://analyst-assessment-production.up.railway.app/api/v1\n"
        "BELLHAVEN_API_TOKEN=\n"
        "BELLHAVEN_ALLOW_WRITES=no\n",
        encoding="utf-8",
    )
    settings = load_settings(env_file)
    assert settings.has_token is False
    assert settings.allow_writes is False
    assert settings.api_base_url.endswith("/api/v1")


def test_env_file_does_not_override_existing_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("BELLHAVEN_API_TOKEN", "already-set")
    env_file = tmp_path / ".env"
    env_file.write_text("BELLHAVEN_API_TOKEN=from-file\n", encoding="utf-8")
    settings = load_settings(env_file)
    assert settings.api_token == "already-set"


def test_write_paths_use_methods_that_change_data():
    assert READ_ONLY_PATHS
    assert WRITE_PATHS
    for method, path in WRITE_PATHS:
        assert method in {"POST", "PATCH"}
        assert path.startswith("/api/v1/")
    for path in READ_ONLY_PATHS:
        assert path.startswith("/api/v1/")
