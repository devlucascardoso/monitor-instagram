import json
import os
from pathlib import Path
from typing import Iterable, List, Set

ALLOWED_CATEGORIES = {"posts", "stories", "highlights", "reels"}
MISSION_CATEGORY = "stories"
ALLOWED_STORY_PROVIDERS = ("instasaved", "anonyig")


def normalize_categories(categories: Iterable[str]) -> List[str]:
    normalized = [str(category).strip().lower() for category in categories if str(category).strip()]
    if not normalized:
        raise ValueError("categories nao pode ser vazio")

    invalid = [category for category in normalized if category not in ALLOWED_CATEGORIES]
    if invalid:
        raise ValueError(f"categories invalidas: {invalid}. Permitidas: {sorted(ALLOWED_CATEGORIES)}")

    seen: Set[str] = set()
    out: List[str] = []
    for category in normalized:
        if category in seen:
            continue
        seen.add(category)
        out.append(category)
    return out


def normalize_provider_preference(value: object) -> List[str]:
    raw = value if isinstance(value, list) else []
    out: List[str] = []
    for provider in raw:
        item = str(provider).strip().lower()
        if item in ALLOWED_STORY_PROVIDERS and item not in out:
            out.append(item)

    if not out:
        out = list(ALLOWED_STORY_PROVIDERS)

    for provider in ALLOWED_STORY_PROVIDERS:
        if provider not in out:
            out.append(provider)

    return out


DEFAULT_CONFIG: dict = {
    "profiles": [],
    "output_dir": "./downloads",
    "state_dir": "./state",
    "log_dir": "./runs/logs",
    "categories": [MISSION_CATEGORY],
    "provider_preference": ["instasaved", "anonyig"],
    "headless": True,
    "timeouts": {
        "page_load_ms": 30000,
        "download_ms": 30000,
        "download_retries": 4,
        "extract_retries": 2,
    },
    "operational": {
        "lock_file": ".stories_downloader.lock",
        "lock_stale_minutes": 180,
    },
        "observability": {
            "daily_summary": {
                "enabled": True,
                "output_dir": "./runs/daily",
                "formats": ["json", "csv"],
                "backfill_on_start": True,
                "backfill_days": 14,
                "only_if_runs_exist": True,
            },
            "daily_digest": {
                "enabled": False,
                "send_at_hour": 22,
                "catchup_days": 2,
                "send_channels": ["telegram", "smtp"],
            },
            "weekly_digest": {
                "enabled": False,
                "send_weekday": 0,
            "send_at_hour": 22,
            "window_days": 7,
            "send_channels": ["telegram", "smtp"],
        },
    },
    "alerts": {
        "language": "pt-BR",
        "include_debug": False,
        "quiet_hours": {
            "enabled": False,
            "start_hour": 23,
            "end_hour": 7,
            "silence_severities": ["warning", "info"],
        },
        "channels": {
            "telegram": {"min_severity": "warning"},
            "smtp": {"min_severity": "critical"},
        },
        "events": {
            "new_stories": {
                "enabled": False,
                "min_downloaded": 1,
                "include_profiles": True,
            }
        },
    },
}


def _deep_merge_defaults(user: dict, defaults: dict) -> dict:
    """Recursively merge *defaults* into *user* without overwriting existing values."""
    merged = dict(defaults)
    for key, value in user.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = _deep_merge_defaults(value, merged[key])
        else:
            merged[key] = value
    return merged


def load_config(path: str | os.PathLike = "config.json") -> dict:
    config_path = Path(path)
    with config_path.open("r", encoding="utf-8") as file:
        cfg = json.load(file)

    cfg = _deep_merge_defaults(cfg, DEFAULT_CONFIG)

    cfg["categories"] = normalize_categories(cfg["categories"])
    cfg["provider_preference"] = normalize_provider_preference(cfg.get("provider_preference"))

    if not isinstance(cfg["profiles"], list) or not all(isinstance(item, str) and item.strip() for item in cfg["profiles"]):
        raise ValueError("profiles deve ser uma lista de strings (usernames)")

    if not isinstance(cfg.get("timeouts"), dict):
        raise ValueError("timeouts deve ser um objeto (dict) no config.json")

    if not isinstance(cfg.get("operational"), dict):
        raise ValueError("operational deve ser um objeto (dict) no config.json")

    if not isinstance(cfg.get("observability"), dict):
        raise ValueError("observability deve ser um objeto (dict) no config.json")

    if not isinstance(cfg.get("alerts"), dict):
        raise ValueError("alerts deve ser um objeto (dict) no config.json")

    return cfg


def ensure_project_dirs(cfg: dict) -> None:
    Path(cfg["output_dir"]).mkdir(parents=True, exist_ok=True)
    Path(cfg["state_dir"]).mkdir(parents=True, exist_ok=True)
    Path(cfg["log_dir"]).mkdir(parents=True, exist_ok=True)
