"""Status snapshot and rendering for monitor-instagram operational health."""

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .config_runtime import load_config


def _safe_read_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        with path.open("r", encoding="utf-8") as file:
            return json.load(file)
    except Exception:
        return None


def _format_size_human(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024**2:
        return f"{size_bytes / 1024:.1f} KB"
    if size_bytes < 1024**3:
        return f"{size_bytes / (1024**2):.1f} MB"
    return f"{size_bytes / (1024**3):.2f} GB"


def _directory_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for entry in path.rglob("*"):
        if not entry.is_file():
            continue
        try:
            total += entry.stat().st_size
        except OSError:
            continue
    return total


def _latest_run_report(log_dir: Path) -> tuple[Path | None, dict[str, Any] | None]:
    report_files = sorted(log_dir.glob("stories_run_*.json"), key=lambda item: item.stat().st_mtime, reverse=True)
    for report_file in report_files:
        report_obj = _safe_read_json(report_file)
        if report_obj is not None:
            return report_file, report_obj
    return None, None


def _daily_summary_path(base_daily_dir: Path, day_key: str) -> Path:
    return base_daily_dir / f"stories_daily_{day_key}.json"


def _build_weekly_trend(*, daily_dir: Path, window_days: int = 7) -> dict[str, Any]:
    days = max(1, min(28, int(window_days)))
    day_keys = [(date.today() - timedelta(days=offset)).isoformat() for offset in range(days)]
    summaries: list[dict[str, Any]] = []
    for day_key in day_keys:
        summary_obj = _safe_read_json(_daily_summary_path(daily_dir, day_key))
        if summary_obj:
            summaries.append(summary_obj)

    runs_total = 0
    extracted_total = 0
    downloaded_total = 0
    failed_total = 0
    for summary in summaries:
        runs_total += int(summary.get("runs", {}).get("count", 0) or 0)
        totals = summary.get("totals", {})
        extracted_total += int(totals.get("extracted", 0) or 0)
        downloaded_total += int(totals.get("downloaded", 0) or 0)
        failed_total += int(totals.get("failed_downloads", 0) or 0)

    return {
        "window_days": days,
        "days_with_data": len(summaries),
        "runs_total": runs_total,
        "extracted_total": extracted_total,
        "downloaded_total": downloaded_total,
        "failed_downloads_total": failed_total,
    }


def build_status_snapshot(config_path: str = "config.json") -> dict[str, Any]:
    cfg = load_config(config_path)

    output_dir = Path(cfg["output_dir"]).resolve()
    state_dir = Path(cfg["state_dir"]).resolve()
    log_dir = Path(cfg["log_dir"]).resolve()
    observability_cfg = cfg.get("observability", {}) if isinstance(cfg.get("observability"), dict) else {}
    daily_summary_cfg = observability_cfg.get("daily_summary", {}) if isinstance(observability_cfg.get("daily_summary"), dict) else {}
    daily_dir_setting = str(daily_summary_cfg.get("output_dir", "./runs/daily"))
    daily_dir = Path(daily_dir_setting).resolve() if Path(daily_dir_setting).is_absolute() else (Path.cwd() / daily_dir_setting).resolve()

    latest_report_path, latest_report_obj = _latest_run_report(log_dir)
    totals = latest_report_obj.get("totals", {}) if latest_report_obj else {}
    profile_status_counts = totals.get("profile_status_counts", {}) if isinstance(totals.get("profile_status_counts"), dict) else {}

    job_state_path = state_dir / "stories_job_state.json"
    job_state = _safe_read_json(job_state_path) or {}
    downloads_bytes = _directory_size_bytes(output_dir)

    weekly_cfg = observability_cfg.get("weekly_digest", {}) if isinstance(observability_cfg.get("weekly_digest"), dict) else {}
    weekly_window_days = int(weekly_cfg.get("window_days", 7) or 7)
    weekly_trend = _build_weekly_trend(daily_dir=daily_dir, window_days=weekly_window_days)

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "config_path": str(Path(config_path).resolve()),
        "profiles_count": len(cfg.get("profiles", [])),
        "profiles": list(cfg.get("profiles", [])),
        "paths": {
            "output_dir": str(output_dir),
            "state_dir": str(state_dir),
            "log_dir": str(log_dir),
            "daily_dir": str(daily_dir),
        },
        "latest_run": {
            "report_file": str(latest_report_path) if latest_report_path else "",
            "run_id": latest_report_obj.get("run_id", "") if latest_report_obj else "",
            "finished_at": latest_report_obj.get("finished_at", "") if latest_report_obj else "",
            "extracted": int(totals.get("extracted", 0) or 0),
            "downloaded": int(totals.get("downloaded", 0) or 0),
            "skipped_seen": int(totals.get("skipped_seen", 0) or 0),
            "failed_downloads": int(totals.get("failed_downloads", 0) or 0),
            "profile_status_counts": profile_status_counts,
        },
        "job_state": {
            "last_run_at": str(job_state.get("last_run_at", "")),
            "last_report_file": str(job_state.get("last_report_file", "")),
            "zero_extracted_streak": int(job_state.get("zero_extracted_streak", 0) or 0),
            "last_profile_status_counts": job_state.get("last_profile_status_counts", {}),
        },
        "storage": {
            "downloads_bytes": downloads_bytes,
            "downloads_human": _format_size_human(downloads_bytes),
        },
        "weekly_trend": weekly_trend,
    }


def render_status_text(snapshot: dict[str, Any]) -> str:
    latest = snapshot.get("latest_run", {})
    job_state = snapshot.get("job_state", {})
    storage = snapshot.get("storage", {})
    weekly = snapshot.get("weekly_trend", {})
    profiles = snapshot.get("profiles", [])

    failed = int(latest.get("failed_downloads", 0))
    streak = int(job_state.get("zero_extracted_streak", 0))

    # Health indicator
    if failed > 0 or streak >= 3:
        health = "\u26a0\ufe0f  attention"
    elif not latest.get("run_id"):
        health = "\u2753 no data"
    else:
        health = "\u2705 ok"

    sep = "\u2500" * 38

    lines: list[str] = []
    lines.append(f"\U0001f4ca monitor-instagram status")
    lines.append(sep)

    # Latest run
    run_id = latest.get("run_id", "")
    finished = latest.get("finished_at", "")
    extracted = int(latest.get("extracted", 0))
    downloaded = int(latest.get("downloaded", 0))

    lines.append(f"  Health:     {health}")
    lines.append(f"  Generated:  {snapshot.get('generated_at', '')}")
    lines.append(f"  Profiles:   {snapshot.get('profiles_count', 0)}")

    if run_id:
        lines.append("")
        lines.append(f"\U0001f504 Latest Run")
        lines.append(f"  ID:         {run_id}")
        lines.append(f"  Finished:   {finished}")
        lines.append(f"  Extracted:  {extracted}  New: {downloaded}  Failed: {failed}")
        if streak > 0:
            lines.append(f"  Zero-streak: {streak} consecutive runs")

    # Storage
    lines.append("")
    lines.append(f"\U0001f4e6 Storage")
    lines.append(f"  Downloads:  {storage.get('downloads_human', '0 B')}")

    # Weekly trend
    weekly_runs = int(weekly.get("runs_total", 0))
    weekly_new = int(weekly.get("downloaded_total", 0))
    weekly_failed = int(weekly.get("failed_downloads_total", 0))
    weekly_days_data = int(weekly.get("days_with_data", 0))
    weekly_window = int(weekly.get("window_days", 7))

    lines.append("")
    lines.append(f"\U0001f4c8 Weekly Trend ({weekly_window}d)")
    lines.append(f"  Runs: {weekly_runs}  New: {weekly_new}  Failed: {weekly_failed}")
    lines.append(f"  Coverage:   {weekly_days_data}/{weekly_window} days with data")

    # Profiles list
    if profiles:
        lines.append("")
        lines.append(f"\U0001f464 Profiles: {', '.join(profiles)}")

    lines.append(sep)
    return "\n".join(lines)

