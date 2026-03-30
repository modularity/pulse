from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import tomli_w

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "pulse" / "config.toml"
DEFAULT_STORE_PATH = Path.home() / ".local" / "share" / "pulse" / "store.json"


@dataclass
class AppConfig:
    model: str | None = None
    github_token: str | None = None
    default_limit: int = 5
    default_since_days: int = 7
    store_path: Path = field(default_factory=lambda: DEFAULT_STORE_PATH)


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> AppConfig:
    data: dict = {}
    if path.exists():
        with path.open("rb") as f:
            data = tomllib.load(f)

    raw_model = data.get("model", None)
    model: str | None = raw_model if raw_model else None

    env_model = os.environ.get("CHANGE_TRACKER_MODEL", "")
    if env_model:
        model = env_model

    raw_token = data.get("github_token") or None
    github_token: str | None = raw_token

    default_limit = data.get("default_limit", 5)
    default_since_days = data.get("default_since_days", 7)

    raw_store_path = data.get("store_path", "")
    store_path = Path(raw_store_path) if raw_store_path else DEFAULT_STORE_PATH

    return AppConfig(
        model=model,
        github_token=github_token,
        default_limit=default_limit,
        default_since_days=default_since_days,
        store_path=store_path,
    )


def save_config(config: AppConfig, path: Path = DEFAULT_CONFIG_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "model": config.model if config.model is not None else "",
        "github_token": config.github_token if config.github_token is not None else "",
        "default_limit": config.default_limit,
        "default_since_days": config.default_since_days,
        "store_path": str(config.store_path),
    }
    with path.open("wb") as f:
        tomli_w.dump(data, f)
