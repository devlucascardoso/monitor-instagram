import json
import os
from datetime import date
from pathlib import Path
from typing import Iterable, List, Set

from .config_v2 import is_config_v2, normalize_config_v2_to_runtime
from .extractors.common import is_valid_instagram_username

ALLOWED_CATEGORIES = {"posts", "stories", "highlights", "reels"}
MISSION_CATEGORY = "stories"
ALLOWED_STORY_PROVIDERS = ("instasaved", "anonyig", "storynavigation", "sssinstagram")
DEFAULT_POSTS_CONFIG: dict[str, object] = {
    "enabled": False,
    "lookback_days": 3,
    "since": None,
    "until": None,
    "max_pages": 2,
    "max_items_per_profile": 30,
    "download_unknown_date": False,
    "old_non_pinned_streak_limit": 12,
}
DEFAULT_REELS_CONFIG: dict[str, object] = {
    "enabled": False,
    "lookback_days": 3,
    "since": None,
    "until": None,
    "max_pages": 1,
    "max_items_per_profile": 30,
    "download_unknown_date": False,
    "old_non_pinned_streak_limit": 12,
}
DEFAULT_HIGHLIGHTS_CONFIG: dict[str, object] = {
    "enabled": False,
    "max_albums_per_profile": 10,
    "max_items_per_profile": 50,
}
DEFAULT_CATEGORY_PROFILES: dict[str, list[str]] = {}
POSTS_INT_LIMITS = {
    "lookback_days": (1, 30),
    "max_pages": (1, 5),
    "max_items_per_profile": (1, 100),
    "old_non_pinned_streak_limit": (1, 100),
}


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
        return ["anonyig", "instasaved"]

    return out


def normalize_profile_list(value: object, *, key: str) -> List[str]:
    if not isinstance(value, list):
        raise ValueError(f"{key} deve ser uma lista de usernames")
    out: List[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{key} invalido: {value!r}. Esperado lista de strings nao vazias")
        username = item.strip()
        if not is_valid_instagram_username(username):
            raise ValueError(
                f"{key} username invalido: {username!r}. Esperado handle valido (A-Z, a-z, 0-9, '.', '_', 1-30 chars)"
            )
        if username not in out:
            out.append(username)
    return out


def normalize_category_profiles(value: object) -> dict[str, List[str] | str]:
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"category_profiles invalido: {value!r}. Esperado objeto por categoria")
    out: dict[str, List[str] | str] = {}
    for category, profiles in value.items():
        clean_category = str(category).strip().lower()
        if clean_category not in ALLOWED_CATEGORIES:
            raise ValueError(f"category_profiles categoria invalida: {category!r}. Permitidas: {sorted(ALLOWED_CATEGORIES)}")
        if isinstance(profiles, str) and profiles.strip().lower() == "all":
            out[clean_category] = "all"
            continue
        if _is_all_profile_list(profiles):
            out[clean_category] = "all"
            continue
        out[clean_category] = normalize_profile_list(profiles, key=f"category_profiles.{clean_category}")
    return out


def _is_all_profile_list(value: object) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 1
        and isinstance(value[0], str)
        and value[0].strip().lower() == "all"
    )


def _read_bool_setting(settings: dict[str, object], key: str, section: str = "posts") -> bool:
    raw = settings.get(key)
    if isinstance(raw, bool):
        return raw
    raise ValueError(f"{section}.{key} invalido: {raw!r}. Esperado booleano true/false")


def _read_int_setting(
    settings: dict[str, object], key: str, minimum: int, maximum: int, section: str = "posts"
) -> int:
    raw = settings.get(key)
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"{section}.{key} invalido: {raw!r}. Esperado inteiro entre {minimum} e {maximum}")
    if raw < minimum or raw > maximum:
        raise ValueError(f"{section}.{key} invalido: {raw!r}. Esperado inteiro entre {minimum} e {maximum}")
    return raw


def _read_optional_date_setting(settings: dict[str, object], key: str, section: str = "posts") -> str | None:
    raw = settings.get(key)
    if raw in (None, ""):
        return None
    if not isinstance(raw, str):
        raise ValueError(f"{section}.{key} invalido: {raw!r}. Esperado data YYYY-MM-DD ou null")
    try:
        date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"{section}.{key} invalido: {raw!r}. Esperado data YYYY-MM-DD ou null") from exc
    return raw


def _normalize_windowed_category_config(
    value: object, *, section: str, defaults: dict[str, object]
) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"{section} invalido: {value!r}. Esperado objeto com configuracao de {section}")

    settings = dict(defaults)
    settings.update(value)
    out: dict[str, object] = {
        "enabled": _read_bool_setting(settings, "enabled", section),
        "download_unknown_date": _read_bool_setting(settings, "download_unknown_date", section),
    }
    for key, (minimum, maximum) in POSTS_INT_LIMITS.items():
        out[key] = _read_int_setting(settings, key, minimum, maximum, section)

    out["since"] = _read_optional_date_setting(settings, "since", section)
    out["until"] = _read_optional_date_setting(settings, "until", section)
    if bool(out["enabled"]) and (out["since"] or out["until"]):
        raise ValueError(f"{section}.since/until invalidos no MVP. Esperado null; backfill ainda nao suportado")
    return out


def normalize_posts_config(value: object) -> dict[str, object]:
    return _normalize_windowed_category_config(value, section="posts", defaults=DEFAULT_POSTS_CONFIG)


def normalize_reels_config(value: object) -> dict[str, object]:
    return _normalize_windowed_category_config(value, section="reels", defaults=DEFAULT_REELS_CONFIG)


def normalize_highlights_config(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"highlights invalido: {value!r}. Esperado objeto com configuracao de highlights")
    settings = dict(DEFAULT_HIGHLIGHTS_CONFIG)
    settings.update(value)
    enabled = settings.get("enabled")
    if not isinstance(enabled, bool):
        raise ValueError(f"highlights.enabled invalido: {enabled!r}. Esperado booleano true/false")
    max_albums = settings.get("max_albums_per_profile")
    if isinstance(max_albums, bool) or not isinstance(max_albums, int) or max_albums < 1 or max_albums > 50:
        raise ValueError(f"highlights.max_albums_per_profile invalido: {max_albums!r}. Esperado inteiro entre 1 e 50")
    max_items = settings.get("max_items_per_profile")
    if isinstance(max_items, bool) or not isinstance(max_items, int) or max_items < 1 or max_items > 200:
        raise ValueError(f"highlights.max_items_per_profile invalido: {max_items!r}. Esperado inteiro entre 1 e 200")
    return {
        "enabled": enabled,
        "max_albums_per_profile": max_albums,
        "max_items_per_profile": max_items,
    }


DEFAULT_CONFIG: dict = {
    "profiles": [],
    "category_profiles": DEFAULT_CATEGORY_PROFILES,
    "output_dir": "./downloads",
    "state_dir": "./state",
    "log_dir": "./runs/logs",
    "categories": [MISSION_CATEGORY],
    "provider_preference": ["anonyig", "instasaved"],
    "posts": DEFAULT_POSTS_CONFIG,
    "reels": DEFAULT_REELS_CONFIG,
    "highlights": DEFAULT_HIGHLIGHTS_CONFIG,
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

    if is_config_v2(cfg):
        cfg = normalize_config_v2_to_runtime(cfg)

    cfg = _deep_merge_defaults(cfg, DEFAULT_CONFIG)

    cfg["categories"] = normalize_categories(cfg["categories"])
    cfg["provider_preference"] = normalize_provider_preference(cfg.get("provider_preference"))
    cfg["posts"] = normalize_posts_config(cfg.get("posts"))
    cfg["reels"] = normalize_reels_config(cfg.get("reels"))
    cfg["highlights"] = normalize_highlights_config(cfg.get("highlights"))

    cfg["profiles"] = normalize_profile_list(cfg["profiles"], key="profiles")
    cfg["category_profiles"] = normalize_category_profiles(cfg.get("category_profiles"))

    if not isinstance(cfg.get("timeouts"), dict):
        raise ValueError("timeouts deve ser um objeto (dict) no config.json")

    if not isinstance(cfg.get("operational"), dict):
        raise ValueError("operational deve ser um objeto (dict) no config.json")

    if not isinstance(cfg.get("observability"), dict):
        raise ValueError("observability deve ser um objeto (dict) no config.json")

    if not isinstance(cfg.get("alerts"), dict):
        raise ValueError("alerts deve ser um objeto (dict) no config.json")

    config_dir = config_path.resolve().parent
    for key in ("output_dir", "state_dir", "log_dir"):
        raw_dir = cfg.get(key)
        if isinstance(raw_dir, str) and raw_dir.strip():
            dir_path = Path(raw_dir)
            cfg[key] = str(dir_path.resolve() if dir_path.is_absolute() else (config_dir / dir_path).resolve())

    return cfg


def ensure_project_dirs(cfg: dict) -> None:
    Path(cfg["output_dir"]).mkdir(parents=True, exist_ok=True)
    Path(cfg["state_dir"]).mkdir(parents=True, exist_ok=True)
    Path(cfg["log_dir"]).mkdir(parents=True, exist_ok=True)
