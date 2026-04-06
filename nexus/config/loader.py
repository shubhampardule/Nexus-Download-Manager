from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from nexus.config.schema import AppConfig

try:
	import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover
	import tomli as tomllib  # type: ignore[no-redef]


_config_singleton: AppConfig | None = None


def _resolve_config_path() -> Path:
	configured_path = os.getenv("NEXUS_CONFIG_PATH", "./config.toml")
	return Path(configured_path).expanduser().resolve()


def _read_toml(config_path: Path) -> dict[str, Any]:
	if not config_path.exists():
		raise FileNotFoundError(
			f"Config file not found at '{config_path}'. "
			"Set NEXUS_CONFIG_PATH to a valid TOML file path."
		)

	with config_path.open("r", encoding="utf-8-sig") as f:
		return tomllib.loads(f.read())


def load_config(*, force_reload: bool = False) -> AppConfig:
	global _config_singleton

	if _config_singleton is not None and not force_reload:
		return _config_singleton

	config_path = _resolve_config_path()
	raw_config = _read_toml(config_path)
	_config_singleton = AppConfig.model_validate(raw_config)
	return _config_singleton


def get_config() -> AppConfig:
	return load_config()
