import json
import os
from datetime import date, timedelta
from pathlib import Path

from monitor_instagram.status import (
    _build_provider_availability,
    _build_weekly_trend,
    build_status_snapshot,
    render_status_text,
)


def _write(path: Path, payload: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def test_build_weekly_trend_counts_only_existing(tmp_path: Path):
    daily_dir = tmp_path / "runs" / "daily"
    today = date.today()
    day_a = today.isoformat()
    day_b = (today - timedelta(days=2)).isoformat()

    _write(
        daily_dir / f"stories_daily_{day_a}.json",
        {"date": day_a, "runs": {"count": 1}, "totals": {"extracted": 3, "downloaded": 2, "failed_downloads": 0}},
    )
    _write(
        daily_dir / f"stories_daily_{day_b}.json",
        {"date": day_b, "runs": {"count": 2}, "totals": {"extracted": 5, "downloaded": 4, "failed_downloads": 1}},
    )

    trend = _build_weekly_trend(daily_dir=daily_dir, window_days=7)
    assert trend["days_with_data"] == 2
    assert trend["runs_total"] == 3
    assert trend["downloaded_total"] == 6
    assert trend["failed_downloads_total"] == 1


def test_build_status_snapshot_minimal_paths(tmp_path: Path):
    cfg_path = tmp_path / "config.json"
    output_dir = tmp_path / "downloads"
    state_dir = tmp_path / "state"
    log_dir = tmp_path / "runs" / "logs"
    daily_dir = tmp_path / "runs" / "daily"

    _write(
        log_dir / "stories_run_20260101_000000.json",
        {"run_id": "r1", "totals": {"extracted": 1, "downloaded": 1, "profile_status_counts": {"ok": 1}}},
    )
    _write(
        state_dir / "stories_job_state.json",
        {"last_run_at": "2026-01-01T00:00:00Z", "last_report_file": "stories_run_20260101_000000.json", "zero_extracted_streak": 0},
    )
    _write(
        daily_dir / f"stories_daily_{date.today().isoformat()}.json",
        {"date": date.today().isoformat(), "runs": {"count": 1}, "totals": {"extracted": 1, "downloaded": 1, "failed_downloads": 0}},
    )

    cfg = {
        "profiles": ["u1"],
        "output_dir": str(output_dir),
        "state_dir": str(state_dir),
        "log_dir": str(log_dir),
        "categories": ["stories"],
        "observability": {"daily_summary": {"output_dir": str(daily_dir)}},
    }
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    snapshot = build_status_snapshot(str(cfg_path))
    assert snapshot["profiles_count"] == 1
    assert snapshot["latest_run"]["run_id"] == "r1"
    assert snapshot["storage"]["downloads_bytes"] == 0
    assert snapshot["weekly_trend"]["days_with_data"] >= 1


def test_build_provider_availability_and_posts_block(tmp_path: Path):
    cfg_path = tmp_path / "config.json"
    log_dir = tmp_path / "runs" / "logs"
    _write(
        log_dir / "stories_run_20260101_010000.json",
        {
            "run_id": "r1",
            "profiles": [
                {"username": "u1", "provider_statuses": {"anonyig": "ok", "instasaved": "timeout"}},
            ],
            "totals": {"extracted": 2, "downloaded": 1, "failed_downloads": 0},
        },
    )
    _write(
        log_dir / "stories_run_20260101_020000.json",
        {
            "run_id": "r2",
            "profiles": [
                {"username": "u1", "provider_statuses": {"anonyig": "no_stories", "instasaved": "ok"}},
            ],
            "posts": {
                "profiles": [
                    {"username": "u1", "provider_statuses": {"anonyig": "ok"}},
                ],
                "totals": {
                    "profiles": 1,
                    "extracted": 3,
                    "downloaded_posts": 1,
                    "downloaded_media": 2,
                    "skipped_seen": 1,
                    "failed_downloads": 0,
                },
            },
            "totals": {"extracted": 0, "downloaded": 0, "failed_downloads": 0},
        },
    )
    for report_name in ("stories_run_20260101_010000.json", "stories_run_20260101_020000.json"):
        os.utime(log_dir / report_name, (1_700_000_000, 1_700_000_000))
    cfg_path.write_text(
        json.dumps({"profiles": ["u1"], "log_dir": str(log_dir), "output_dir": str(tmp_path / "dl"), "state_dir": str(tmp_path / "st")}),
        encoding="utf-8",
    )

    avail = _build_provider_availability(log_dir)
    assert avail["anonyig"]["availability_pct"] == 100.0
    assert avail["anonyig"]["total"] == 3
    assert avail["instasaved"]["availability_pct"] == 50.0
    assert avail["instasaved"]["errors"] == 1

    snapshot = build_status_snapshot(str(cfg_path))
    assert snapshot["latest_run"]["posts"]["downloaded_posts"] == 1
    assert snapshot["latest_run"]["posts"]["downloaded_media"] == 2
    rendered = render_status_text(snapshot)
    assert "Posts:" in rendered
    assert "Providers" in rendered
    assert "anonyig" in rendered


def test_render_status_text_attention_on_non_story_failures() -> None:
    snapshot = {
        "generated_at": "2026-12-22T12:00:00",
        "profiles_count": 1,
        "profiles": ["u1"],
        "latest_run": {
            "run_id": "r9",
            "finished_at": "2026-12-22T12:00:00Z",
            "extracted": 0,
            "downloaded": 0,
            "failed_downloads": 0,
            "posts": {"extracted": 1, "downloaded_posts": 0, "downloaded_media": 0, "failed_downloads": 1},
            "reels": {"extracted": 1, "downloaded_reels": 0, "failed_downloads": 0},
            "highlights": {"extracted": 0, "downloaded_albums": 0, "downloaded_media": 0, "failed_downloads": 0},
        },
        "job_state": {"zero_extracted_streak": 0},
        "storage": {"downloads_human": "0 B"},
        "weekly_trend": {"runs_total": 1, "downloaded_total": 0, "failed_downloads_total": 1, "days_with_data": 1, "window_days": 7},
    }
    rendered = render_status_text(snapshot)
    assert "attention" in rendered
    assert "Reels:" in rendered
    assert "Highlights:" in rendered
