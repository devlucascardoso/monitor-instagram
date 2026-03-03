"""Tests for deep merge config defaults in config_runtime."""

import json
from pathlib import Path

import pytest

from monitor_instagram.config_runtime import DEFAULT_CONFIG, _deep_merge_defaults, load_config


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

        assert result["output_dir"] == "./downloads"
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
