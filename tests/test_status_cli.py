import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

from monitor_instagram.instagram_downloader import build_status_snapshot


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _base_config(tmp_path: Path) -> Path:
    output_dir = tmp_path / "downloads"
    state_dir = tmp_path / "state"
    log_dir = tmp_path / "runs" / "logs"
    daily_dir = tmp_path / "runs" / "daily"

    cfg = {
        "profiles": ["alpha_profile", "beta_profile"],
        "output_dir": str(output_dir),
        "state_dir": str(state_dir),
        "log_dir": str(log_dir),
        "categories": ["stories"],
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
                "output_dir": str(daily_dir),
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
        "alerts": {
            "language": "pt-BR",
            "include_debug": False,
        },
    }

    config_path = tmp_path / "config.json"
    _write_json(config_path, cfg)
    return config_path


def test_build_status_snapshot_aggregates_latest_run_and_weekly(tmp_path: Path) -> None:
    config_path = _base_config(tmp_path)
    config_obj = json.loads(config_path.read_text(encoding="utf-8"))
    log_dir = Path(config_obj["log_dir"])
    state_dir = Path(config_obj["state_dir"])
    daily_dir = Path(config_obj["observability"]["daily_summary"]["output_dir"])
    output_dir = Path(config_obj["output_dir"])

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "sample.bin").write_bytes(b"x" * 2048)

    _write_json(
        log_dir / "stories_run_20260224_100000.json",
        {
            "run_id": "20260224_100000",
            "finished_at": "2026-02-24T10:00:00+00:00",
            "totals": {
                "extracted": 15,
                "downloaded": 3,
                "skipped_seen": 12,
                "failed_downloads": 1,
                "profile_status_counts": {"ok": 1, "provider_issue": 1},
            },
        },
    )
    _write_json(
        state_dir / "stories_job_state.json",
        {
            "last_run_at": "2026-02-24T10:00:00+00:00",
            "last_report_file": "stories_run_20260224_100000.json",
            "zero_extracted_streak": 2,
        },
    )

    for offset in range(2):
        day_key = (date.today() - timedelta(days=offset)).isoformat()
        _write_json(
            daily_dir / f"stories_daily_{day_key}.json",
            {
                "date": day_key,
                "runs": {"count": 2},
                "totals": {
                    "extracted": 10 + offset,
                    "downloaded": 4 + offset,
                    "skipped_seen": 6,
                    "failed_downloads": offset,
                },
            },
        )

    snapshot = build_status_snapshot(str(config_path))
    assert snapshot["latest_run"]["run_id"] == "20260224_100000"
    assert snapshot["latest_run"]["downloaded"] == 3
    assert snapshot["job_state"]["zero_extracted_streak"] == 2
    assert snapshot["storage"]["downloads_bytes"] >= 2048
    assert snapshot["weekly_trend"]["days_with_data"] == 2
    assert snapshot["weekly_trend"]["downloaded_total"] >= 9


def test_status_cli_json_output(tmp_path: Path) -> None:
    config_path = _base_config(tmp_path)
    result = subprocess.run(
        [sys.executable, "-m", "monitor_instagram.cli", "status", "--config", str(config_path), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    payload = json.loads(result.stdout)
    assert "latest_run" in payload
    assert "weekly_trend" in payload
