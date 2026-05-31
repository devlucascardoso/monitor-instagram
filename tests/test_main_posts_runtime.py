import contextlib
from pathlib import Path

import monitor_instagram.main as stories_main
from monitor_instagram.reporting import PostsProfileRunStats


def _cfg(tmp_path: Path) -> dict:
    return {
        "categories": ["stories", "posts"],
        "profiles": ["alice"],
        "headless": True,
        "timeouts": {
            "page_load_ms": 1000,
            "download_ms": 1000,
            "download_retries": 1,
            "extract_retries": 1,
        },
        "provider_preference": ["anonyig"],
        "posts": {"enabled": True, "lookback_days": 3, "max_pages": 1, "max_items_per_profile": 10},
        "output_dir": str(tmp_path / "downloads"),
        "state_dir": str(tmp_path / "state"),
        "log_dir": str(tmp_path / "logs"),
        "operational": {"lock_file": ".stories_downloader.lock", "lock_stale_minutes": 5},
    }


def test_main_includes_posts_report_block(tmp_path: Path, monkeypatch):
    cfg = _cfg(tmp_path)
    captured: dict[str, dict] = {}
    monkeypatch.setattr(stories_main, "load_config", lambda _path: cfg)
    monkeypatch.setattr(stories_main, "ensure_project_dirs", lambda _cfg: None)
    monkeypatch.setattr(stories_main, "configure_logging", lambda *_args, **_kwargs: tmp_path / "run.log")
    monkeypatch.setattr(stories_main, "exclusive_lock", lambda *_args, **_kwargs: contextlib.nullcontext())
    monkeypatch.setattr(
        stories_main,
        "extract_story_items",
        lambda **_kwargs: ([], {"anonyig": 0}, [], {"anonyig": "no_stories"}, {}),
    )

    def fake_posts_profile(**_kwargs):
        return PostsProfileRunStats(
            username="alice",
            extracted=2,
            downloaded_posts=1,
            downloaded_media=2,
            provider_statuses={"anonyig": "ok"},
        )

    def fake_write_report(_log_dir: Path, report: dict) -> Path:
        captured["report"] = report
        return tmp_path / "report.json"

    monkeypatch.setattr(stories_main, "process_posts_profile", fake_posts_profile)
    monkeypatch.setattr(stories_main, "write_run_report", fake_write_report)

    assert stories_main.main() == 0
    posts_totals = captured["report"]["posts"]["totals"]
    assert posts_totals["downloaded_posts"] == 1
    assert posts_totals["downloaded_media"] == 2


def test_main_uses_category_specific_profile_lists(tmp_path: Path, monkeypatch):
    cfg = _cfg(tmp_path)
    cfg["profiles"] = ["fallback"]
    cfg["category_profiles"] = {"stories": ["story_a"], "posts": ["post_a", "post_b"]}
    calls: dict[str, list[str]] = {"stories": [], "posts": []}
    monkeypatch.setattr(stories_main, "load_config", lambda _path: cfg)
    monkeypatch.setattr(stories_main, "ensure_project_dirs", lambda _cfg: None)
    monkeypatch.setattr(stories_main, "configure_logging", lambda *_args, **_kwargs: tmp_path / "run.log")
    monkeypatch.setattr(stories_main, "exclusive_lock", lambda *_args, **_kwargs: contextlib.nullcontext())

    def fake_story_items(**kwargs):
        calls["stories"].append(kwargs["username"])
        return [], {"anonyig": 0}, [], {"anonyig": "no_stories"}, {}

    def fake_posts_profile(**kwargs):
        calls["posts"].append(kwargs["username"])
        return PostsProfileRunStats(username=kwargs["username"], provider_statuses={"anonyig": "no_posts"})

    monkeypatch.setattr(stories_main, "extract_story_items", fake_story_items)
    monkeypatch.setattr(stories_main, "process_posts_profile", fake_posts_profile)
    monkeypatch.setattr(stories_main, "write_run_report", lambda _log_dir, _report: tmp_path / "report.json")

    assert stories_main.main() == 0
    assert calls["stories"] == ["story_a"]
    assert calls["posts"] == ["post_a", "post_b"]


def test_main_category_profiles_all_uses_global_profiles(tmp_path: Path, monkeypatch):
    cfg = _cfg(tmp_path)
    cfg["profiles"] = ["post_a", "post_b"]
    cfg["category_profiles"] = {"stories": ["story_a"], "posts": "all"}
    calls: dict[str, list[str]] = {"stories": [], "posts": []}
    monkeypatch.setattr(stories_main, "load_config", lambda _path: cfg)
    monkeypatch.setattr(stories_main, "ensure_project_dirs", lambda _cfg: None)
    monkeypatch.setattr(stories_main, "configure_logging", lambda *_args, **_kwargs: tmp_path / "run.log")
    monkeypatch.setattr(stories_main, "exclusive_lock", lambda *_args, **_kwargs: contextlib.nullcontext())
    monkeypatch.setattr(
        stories_main,
        "extract_story_items",
        lambda **kwargs: calls["stories"].append(kwargs["username"]) or ([], {}, [], {}, {}),
    )
    monkeypatch.setattr(
        stories_main,
        "process_posts_profile",
        lambda **kwargs: calls["posts"].append(kwargs["username"]) or PostsProfileRunStats(username=kwargs["username"]),
    )
    monkeypatch.setattr(stories_main, "write_run_report", lambda _log_dir, _report: tmp_path / "report.json")

    assert stories_main.main() == 0
    assert calls["stories"] == ["story_a"]
    assert calls["posts"] == ["post_a", "post_b"]
