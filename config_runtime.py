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


def load_config(path: str | os.PathLike = "config.json") -> dict:
    config_path = Path(path)
    with config_path.open("r", encoding="utf-8") as file:
        cfg = json.load(file)

    cfg.setdefault("profiles", [])
    cfg.setdefault("output_dir", "./downloads")
    cfg.setdefault("state_dir", "./state")
    cfg.setdefault("log_dir", "./runs/logs")
    cfg.setdefault("categories", [MISSION_CATEGORY])
    cfg.setdefault("provider_preference", ["instasaved", "anonyig"])
    cfg.setdefault("headless", True)
    cfg.setdefault(
        "timeouts",
        {
            "page_load_ms": 30000,
            "download_ms": 30000,
            "download_retries": 4,
            "extract_retries": 2,
        },
    )
    cfg.setdefault(
        "operational",
        {
            "lock_file": ".stories_downloader.lock",
            "lock_stale_minutes": 180,
        },
    )
    cfg.setdefault(
        "observability",
        {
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
    )
    cfg.setdefault(
        "alerts",
        {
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
        },
    )

    cfg["categories"] = normalize_categories(cfg["categories"])
    cfg["provider_preference"] = normalize_provider_preference(cfg.get("provider_preference"))

    if not isinstance(cfg["profiles"], list) or not all(isinstance(item, str) and item.strip() for item in cfg["profiles"]):
        raise ValueError("profiles deve ser uma lista de strings (usernames)")

    if not isinstance(cfg.get("timeouts"), dict):
        raise ValueError("timeouts deve ser um objeto (dict) no config.json")
    cfg["timeouts"].setdefault("download_retries", 4)
    cfg["timeouts"].setdefault("extract_retries", 2)

    if not isinstance(cfg.get("operational"), dict):
        raise ValueError("operational deve ser um objeto (dict) no config.json")
    cfg["operational"].setdefault("lock_file", ".stories_downloader.lock")
    cfg["operational"].setdefault("lock_stale_minutes", 180)

    if not isinstance(cfg.get("observability"), dict):
        raise ValueError("observability deve ser um objeto (dict) no config.json")
    cfg["observability"].setdefault("daily_summary", {})
    cfg["observability"].setdefault("daily_digest", {})
    cfg["observability"].setdefault("weekly_digest", {})

    if not isinstance(cfg.get("alerts"), dict):
        raise ValueError("alerts deve ser um objeto (dict) no config.json")
    cfg["alerts"].setdefault("language", "pt-BR")
    cfg["alerts"].setdefault("include_debug", False)
    cfg["alerts"].setdefault("quiet_hours", {})
    cfg["alerts"].setdefault("channels", {})

    return cfg


def ensure_project_dirs(cfg: dict) -> None:
    Path(cfg["output_dir"]).mkdir(parents=True, exist_ok=True)
    Path(cfg["state_dir"]).mkdir(parents=True, exist_ok=True)
    Path(cfg["log_dir"]).mkdir(parents=True, exist_ok=True)
