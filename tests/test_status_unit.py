import json
from datetime import date, timedelta
from pathlib import Path

from monitor_instagram.status import _build_weekly_trend, build_status_snapshot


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
