"""Tests for deep merge config defaults in config_runtime."""

import json
from pathlib import Path

import pytest

from monitor_instagram.config_runtime import (
    DEFAULT_CONFIG,
    _deep_merge_defaults,
    load_config,
    normalize_category_profiles,
    normalize_posts_config,
)


def _write_config(tmp_path: Path, cfg: dict) -> Path:
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return config_path


class TestDeepMergeDefaults:
    def test_empty_user_returns_defaults(self):
        result = _deep_merge_defaults({}, {"a": 1, "b": {"c": 2}})
        assert result == {"a": 1, "b": {"c": 2}}

    def test_user_value_overrides_default(self):
        result = _deep_merge_defaults({"a": 99}, {"a": 1, "b": 2})
        assert result == {"a": 99, "b": 2}

    def test_nested_merge_preserves_user_and_fills_missing(self):
        user = {"alerts": {"language": "en-US"}}
        defaults = {
            "alerts": {
                "language": "pt-BR",
                "include_debug": False,
                "quiet_hours": {"enabled": False, "start_hour": 23},
            },
        }
        result = _deep_merge_defaults(user, defaults)
        assert result["alerts"]["language"] == "en-US"
        assert result["alerts"]["include_debug"] is False
        assert result["alerts"]["quiet_hours"]["start_hour"] == 23

    def test_user_extra_keys_preserved(self):
        result = _deep_merge_defaults({"extra": "value"}, {"a": 1})
        assert result == {"a": 1, "extra": "value"}

    def test_user_list_replaces_default_list(self):
        result = _deep_merge_defaults(
            {"formats": ["csv"]},
            {"formats": ["json", "csv"]},
        )
        assert result["formats"] == ["csv"]


class TestLoadConfigDeepMerge:
    def test_minimal_config_gets_all_defaults(self, tmp_path: Path):
        cfg = _write_config(tmp_path, {"profiles": ["user1"], "categories": ["stories"]})
        result = load_config(cfg)

        assert Path(result["output_dir"]) == (tmp_path / "downloads").resolve()
        assert result["timeouts"]["download_retries"] == 4
        assert result["operational"]["lock_file"] == ".stories_downloader.lock"
        assert result["observability"]["daily_summary"]["enabled"] is True
        assert result["observability"]["weekly_digest"]["window_days"] == 7
        assert result["alerts"]["quiet_hours"]["start_hour"] == 23
        assert result["alerts"]["channels"]["telegram"]["min_severity"] == "warning"
        assert result["alerts"]["channels"]["smtp"]["min_severity"] == "critical"
        assert result["alerts"]["events"]["new_stories"]["enabled"] is False
        assert result["alerts"]["events"]["new_stories"]["min_downloaded"] == 1
        assert result["alerts"]["events"]["new_stories"]["include_profiles"] is True
        assert result["provider_preference"] == ["anonyig", "instasaved"]
        assert result["category_profiles"] == {}
        assert result["posts"]["enabled"] is False
        assert result["posts"]["lookback_days"] == 3
        assert result["posts"]["max_pages"] == 2

    def test_partial_alerts_fills_nested_defaults(self, tmp_path: Path):
        cfg = _write_config(tmp_path, {
            "profiles": ["user1"],
            "categories": ["stories"],
            "alerts": {"language": "en-US"},
        })
        result = load_config(cfg)

        assert result["alerts"]["language"] == "en-US"
        assert result["alerts"]["include_debug"] is False
        assert result["alerts"]["quiet_hours"]["enabled"] is False
        assert result["alerts"]["quiet_hours"]["silence_severities"] == ["warning", "info"]
        assert result["alerts"]["channels"]["telegram"]["min_severity"] == "warning"

    def test_partial_observability_fills_nested_defaults(self, tmp_path: Path):
        cfg = _write_config(tmp_path, {
            "profiles": ["user1"],
            "categories": ["stories"],
            "observability": {
                "daily_summary": {"enabled": False},
            },
        })
        result = load_config(cfg)

        assert result["observability"]["daily_summary"]["enabled"] is False
        assert result["observability"]["daily_summary"]["output_dir"] == "./runs/daily"
        assert result["observability"]["daily_digest"]["send_at_hour"] == 22
        assert result["observability"]["weekly_digest"]["window_days"] == 7

    def test_full_config_preserved(self, tmp_path: Path):
        full = dict(DEFAULT_CONFIG)
        full["profiles"] = ["alpha", "beta"]
        cfg = _write_config(tmp_path, full)
        result = load_config(cfg)

        assert result["profiles"] == ["alpha", "beta"]
        assert result["timeouts"] == DEFAULT_CONFIG["timeouts"]
        assert result["alerts"]["quiet_hours"] == DEFAULT_CONFIG["alerts"]["quiet_hours"]

    def test_category_profiles_are_normalized(self, tmp_path: Path):
        cfg = _write_config(tmp_path, {
            "profiles": ["fallback"],
            "categories": ["stories", "posts"],
            "category_profiles": {
                "stories": [" alice ", "alice", "bob"],
                "posts": "all",
            },
        })
        result = load_config(cfg)

        assert result["category_profiles"]["stories"] == ["alice", "bob"]
        assert result["category_profiles"]["posts"] == "all"

    def test_v2_config_is_normalized_to_runtime_shape(self, tmp_path: Path):
        cfg = _write_config(tmp_path, {
            "version": 2,
            "app": {"download_dir": "./media", "language": "pt-BR"},
            "profiles": [
                {"username": "story_user", "stories": True, "posts": False},
                {"username": "post_user", "stories": False, "posts": True},
            ],
            "posts": {"lookback_days": 5, "max_pages": 1},
            "advanced": {"providers": {"stories": ["anonyig"]}},
        })
        result = load_config(cfg)

        assert Path(result["output_dir"]) == (tmp_path / "media").resolve()
        assert result["categories"] == ["stories", "posts"]
        assert result["category_profiles"]["stories"] == ["story_user"]
        assert result["category_profiles"]["posts"] == ["post_user"]
        assert result["posts"]["enabled"] is True
        assert result["posts"]["lookback_days"] == 5
        assert result["alerts"]["language"] == "pt-BR"


class TestNormalizePostsConfig:
    def test_accepts_recurring_posts_config(self):
        result = normalize_posts_config({
            "enabled": True,
            "lookback_days": 7,
            "max_pages": 3,
            "max_items_per_profile": 40,
            "download_unknown_date": False,
            "old_non_pinned_streak_limit": 20,
        })

        assert result["enabled"] is True
        assert result["lookback_days"] == 7
        assert result["max_items_per_profile"] == 40

    def test_rejects_lookback_outside_limit(self):
        with pytest.raises(ValueError, match="posts.lookback_days invalido"):
            normalize_posts_config({"lookback_days": 31})

    def test_rejects_backfill_fields_when_enabled(self):
        with pytest.raises(ValueError, match="backfill ainda nao suportado"):
            normalize_posts_config({"enabled": True, "since": "2026-05-01"})

    def test_rejects_invalid_posts_shape(self):
        with pytest.raises(ValueError, match="posts invalido"):
            normalize_posts_config([])


class TestNormalizeCategoryProfiles:
    def test_rejects_invalid_category(self):
        with pytest.raises(ValueError, match="categoria invalida"):
            normalize_category_profiles({"invalid": ["alice"]})

    def test_rejects_invalid_profile_list(self):
        with pytest.raises(ValueError, match="lista de usernames"):
            normalize_category_profiles({"stories": "alice"})

    def test_accepts_all_keyword(self):
        assert normalize_category_profiles({"posts": "all"}) == {"posts": "all"}

    def test_accepts_all_keyword_inside_single_item_list(self):
        assert normalize_category_profiles({"stories": ["all"]}) == {"stories": "all"}
