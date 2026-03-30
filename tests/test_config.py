from pathlib import Path

from src.config import DEFAULT_STORE_PATH, AppConfig, load_config, save_config


class TestLoadConfig:
    def test_load_config_missing_file_returns_defaults(self, tmp_path):
        config = load_config(tmp_path / "absent.toml")
        assert config.model is None
        assert config.default_limit == 5
        assert config.default_since_days == 7

    def test_load_config_reads_model(self, tmp_path):
        p = tmp_path / "config.toml"
        p.write_text('model = "ollama/llama3.2"\n', encoding="utf-8")
        config = load_config(p)
        assert config.model == "ollama/llama3.2"

    def test_load_config_env_overrides_model(self, tmp_path, monkeypatch):
        p = tmp_path / "config.toml"
        p.write_text('model = "ollama/llama3.2"\n', encoding="utf-8")
        monkeypatch.setenv("CHANGE_TRACKER_MODEL", "openai/gpt-4o-mini")
        config = load_config(p)
        assert config.model == "openai/gpt-4o-mini"

    def test_load_config_empty_store_path_uses_default(self, tmp_path):
        p = tmp_path / "config.toml"
        p.write_text('store_path = ""\n', encoding="utf-8")
        config = load_config(p)
        assert config.store_path == DEFAULT_STORE_PATH

    def test_load_config_missing_keys_use_defaults(self, tmp_path):
        p = tmp_path / "config.toml"
        p.write_text('model = "x"\n', encoding="utf-8")
        config = load_config(p)
        assert config.default_limit == 5


class TestSaveConfig:
    def test_save_and_reload_produces_identical_config(self, tmp_path):
        p = tmp_path / "config.toml"
        original = AppConfig(
            model="ollama/llama3.2",
            default_limit=10,
            default_since_days=14,
            store_path=Path("/tmp/store.json"),
        )
        save_config(original, p)
        reloaded = load_config(p)
        assert reloaded.model == original.model
        assert reloaded.default_limit == original.default_limit
        assert reloaded.default_since_days == original.default_since_days
        assert reloaded.store_path == original.store_path

    def test_save_creates_parent_directories(self, tmp_path):
        p = tmp_path / "nested" / "dir" / "config.toml"
        save_config(AppConfig(), p)
        assert p.exists()
