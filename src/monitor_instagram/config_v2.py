from copy import deepcopy


def is_config_v2(raw: dict[str, object]) -> bool:
    """Return whether a raw config uses the user-friendly v2 shape.

    Example: is_config_v2({"app": {}, "profiles": []}) is True
    """
    return isinstance(raw.get("app"), dict) or raw.get("version") == 2


def migrate_config_v1_to_v2(raw: dict[str, object]) -> dict[str, object]:
    """Convert a legacy runtime config into the user-friendly v2 shape.

    Example: migrate_config_v1_to_v2({"profiles": ["alice"], "categories": ["stories"]})
    """
    profiles = _migrate_profiles(raw)
    return {
        "version": 2,
        "app": _build_v2_app(raw),
        "profiles": profiles,
        "schedule": _build_v2_schedule(raw),
        "posts": _build_v2_posts(raw),
        "reels": deepcopy(raw.get("reels", {})) if isinstance(raw.get("reels"), dict) else {},
        "highlights": deepcopy(raw.get("highlights", {})) if isinstance(raw.get("highlights"), dict) else {},
        "advanced": _build_v2_advanced(raw),
    }


def normalize_config_v2_to_runtime(raw: dict[str, object]) -> dict[str, object]:
    """Convert a v2 config into the internal runtime config shape.

    Example: normalize_config_v2_to_runtime({"profiles": [{"username": "alice"}]})
    """
    profiles = _read_v2_profiles(raw.get("profiles"))
    categories = _enabled_categories_from_profiles(profiles)
    return {
        "profiles": [item["username"] for item in profiles],
        "category_profiles": _category_profiles_from_v2(profiles),
        "output_dir": _read_v2_app_value(raw, "download_dir", "./downloads"),
        "state_dir": _read_v2_app_value(raw, "state_dir", "./state"),
        "log_dir": _read_v2_app_value(raw, "log_dir", "./runs/logs"),
        "categories": categories,
        "provider_preference": _read_v2_story_providers(raw),
        "posts": _runtime_posts_from_v2(raw, "posts" in categories),
        "reels": _runtime_section_from_v2(raw, "reels", "reels" in categories),
        "highlights": _runtime_section_from_v2(raw, "highlights", "highlights" in categories),
        "headless": _read_v2_advanced_bool(raw, "headless", True),
        "timeouts": _read_v2_advanced_dict(raw, "timeouts"),
        "operational": _read_v2_advanced_dict(raw, "operational"),
        "observability": _read_v2_advanced_dict(raw, "observability"),
        "alerts": _runtime_alerts_from_v2(raw),
        "schedule": deepcopy(raw.get("schedule", {})),
    }


def _migrate_profiles(raw: dict[str, object]) -> list[dict[str, object]]:
    profiles = raw.get("profiles", [])
    if not isinstance(profiles, list):
        profiles = []
    ordered_usernames = _collect_v1_usernames(raw, profiles)
    stories = _profiles_for_category(raw, "stories", profiles)
    posts = _profiles_for_category(raw, "posts", profiles)
    reels = _profiles_for_category(raw, "reels", profiles)
    highlights = _profiles_for_category(raw, "highlights", profiles)
    return [
        {
            "username": username,
            "stories": username in stories,
            "posts": username in posts,
            "reels": username in reels,
            "highlights": username in highlights,
        }
        for username in ordered_usernames
    ]


def _collect_v1_usernames(raw: dict[str, object], profiles: list[object]) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    sources: list[object] = list(profiles)
    category_profiles = raw.get("category_profiles")
    if isinstance(category_profiles, dict):
        for value in category_profiles.values():
            if _is_all_profile_selection(value) or not isinstance(value, list):
                continue
            sources.extend(value)
    for item in sources:
        if not isinstance(item, str):
            continue
        username = item.strip()
        if not username or username.lower() in seen:
            continue
        seen.add(username.lower())
        ordered.append(username)
    return ordered


def _profiles_for_category(raw: dict[str, object], category: str, fallback: list[object]) -> set[str]:
    category_profiles = raw.get("category_profiles")
    if isinstance(category_profiles, dict) and _is_all_profile_selection(category_profiles.get(category)):
        return {item.strip() for item in fallback if isinstance(item, str) and item.strip()}
    if isinstance(category_profiles, dict) and isinstance(category_profiles.get(category), list):
        return {item.strip() for item in category_profiles[category] if isinstance(item, str) and item.strip()}
    categories = raw.get("categories", [])
    if category not in categories:
        return set()
    return {item.strip() for item in fallback if isinstance(item, str) and item.strip()}


def _is_all_profile_selection(value: object) -> bool:
    if isinstance(value, str):
        return value.strip().lower() == "all"
    return isinstance(value, list) and len(value) == 1 and isinstance(value[0], str) and value[0].strip().lower() == "all"


def _build_v2_app(raw: dict[str, object]) -> dict[str, object]:
    return {
        "download_dir": raw.get("output_dir", "./downloads"),
        "state_dir": raw.get("state_dir", "./state"),
        "log_dir": raw.get("log_dir", "./runs/logs"),
        "language": raw.get("alerts", {}).get("language", "pt-BR") if isinstance(raw.get("alerts"), dict) else "pt-BR",
    }


def _build_v2_schedule(raw: dict[str, object]) -> dict[str, object]:
    categories = raw.get("categories", [])
    return {
        "stories": {"enabled": "stories" in categories, "frequency": "hourly", "interval_hours": 1},
        "posts": {"enabled": "posts" in categories, "frequency": "daily", "times": ["09:00", "21:00"]},
    }


def _build_v2_posts(raw: dict[str, object]) -> dict[str, object]:
    posts = raw.get("posts", {})
    return deepcopy(posts) if isinstance(posts, dict) else {}


def _build_v2_advanced(raw: dict[str, object]) -> dict[str, object]:
    return {
        "headless": raw.get("headless", True),
        "providers": {"stories": raw.get("provider_preference", ["anonyig", "instasaved"]), "posts": ["anonyig"]},
        "timeouts": deepcopy(raw.get("timeouts", {})),
        "operational": deepcopy(raw.get("operational", {})),
        "observability": deepcopy(raw.get("observability", {})),
        "alerts": deepcopy(raw.get("alerts", {})),
    }


def _read_v2_profiles(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        raise ValueError(f"profiles invalido: {value!r}. Esperado lista de objetos")
    return [_normalize_v2_profile(item) for item in value]


def _normalize_v2_profile(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"profile invalido: {value!r}. Esperado objeto com username")
    username = value.get("username")
    if not isinstance(username, str) or not username.strip():
        raise ValueError(f"profile.username invalido: {username!r}. Esperado string nao vazia")
    return {
        "username": username.strip(),
        "stories": bool(value.get("stories", False)),
        "posts": bool(value.get("posts", False)),
        "reels": bool(value.get("reels", False)),
        "highlights": bool(value.get("highlights", False)),
    }


def _enabled_categories_from_profiles(profiles: list[dict[str, object]]) -> list[str]:
    categories: list[str] = []
    for cat in ("stories", "posts", "reels", "highlights"):
        if any(bool(item.get(cat)) for item in profiles):
            categories.append(cat)
    if not categories:
        categories.append("stories")
    return categories


def _category_profiles_from_v2(profiles: list[dict[str, object]]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for cat in ("stories", "posts", "reels", "highlights"):
        out[cat] = [str(item["username"]) for item in profiles if bool(item.get(cat))]
    return out


def _read_v2_app_value(raw: dict[str, object], key: str, default: str) -> str:
    app = raw.get("app", {})
    if not isinstance(app, dict):
        return default
    value = app.get(key, default)
    return value if isinstance(value, str) and value.strip() else default


def _read_v2_story_providers(raw: dict[str, object]) -> list[str]:
    providers = _read_v2_advanced_dict(raw, "providers")
    stories = providers.get("stories") if isinstance(providers, dict) else None
    return stories if isinstance(stories, list) else ["anonyig", "instasaved"]


def _runtime_section_from_v2(raw: dict[str, object], section: str, enabled: bool) -> dict[str, object]:
    block = raw.get(section, {})
    out = deepcopy(block) if isinstance(block, dict) else {}
    out["enabled"] = enabled
    return out


def _runtime_posts_from_v2(raw: dict[str, object], enabled: bool) -> dict[str, object]:
    return _runtime_section_from_v2(raw, "posts", enabled)


def _runtime_alerts_from_v2(raw: dict[str, object]) -> dict[str, object]:
    alerts = _read_v2_advanced_dict(raw, "alerts")
    app = raw.get("app", {})
    language = app.get("language") if isinstance(app, dict) else None
    if isinstance(language, str) and language.strip():
        alerts["language"] = language.strip()
    return alerts


def _read_v2_advanced_bool(raw: dict[str, object], key: str, default: bool) -> bool:
    advanced = raw.get("advanced", {})
    value = advanced.get(key, default) if isinstance(advanced, dict) else default
    return value if isinstance(value, bool) else default


def _read_v2_advanced_dict(raw: dict[str, object], key: str) -> dict[str, object]:
    advanced = raw.get("advanced", {})
    value = advanced.get(key, {}) if isinstance(advanced, dict) else {}
    return deepcopy(value) if isinstance(value, dict) else {}
