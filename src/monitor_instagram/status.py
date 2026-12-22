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


_HEALTHY_PROVIDER_STATUSES = {"ok", "no_stories", "no_posts"}
_ERROR_PROVIDER_STATUSES = {"timeout", "blocked", "provider_error", "empty_unverified", "unknown"}


def _build_posts_summary(report_obj: dict[str, Any] | None) -> dict[str, Any] | None:
    if not report_obj or not isinstance(report_obj.get("posts"), dict):
        return None
    posts_block = report_obj["posts"]
    totals = posts_block.get("totals", {}) if isinstance(posts_block.get("totals"), dict) else {}
    return {
        "profiles_count": int(totals.get("profiles", 0) or 0),
        "extracted": int(totals.get("extracted", 0) or 0),
        "downloaded_posts": int(totals.get("downloaded_posts", 0) or 0),
        "downloaded_media": int(totals.get("downloaded_media", 0) or 0),
        "skipped_seen": int(totals.get("skipped_seen", 0) or 0),
        "failed_downloads": int(totals.get("failed_downloads", 0) or 0),
    }


def _build_reels_summary(report_obj: dict[str, Any] | None) -> dict[str, Any] | None:
    if not report_obj or not isinstance(report_obj.get("reels"), dict):
        return None
    block = report_obj["reels"]
    totals = block.get("totals", {}) if isinstance(block.get("totals"), dict) else {}
    return {
        "profiles_count": int(totals.get("profiles", 0) or 0),
        "extracted": int(totals.get("extracted", 0) or 0),
        "downloaded_reels": int(totals.get("downloaded_reels", 0) or 0),
        "skipped_seen": int(totals.get("skipped_seen", 0) or 0),
        "failed_downloads": int(totals.get("failed_downloads", 0) or 0),
    }


def _build_highlights_summary(report_obj: dict[str, Any] | None) -> dict[str, Any] | None:
    if not report_obj or not isinstance(report_obj.get("highlights"), dict):
        return None
    block = report_obj["highlights"]
    totals = block.get("totals", {}) if isinstance(block.get("totals"), dict) else {}
    return {
        "profiles_count": int(totals.get("profiles", 0) or 0),
        "extracted": int(totals.get("extracted", 0) or 0),
        "downloaded_albums": int(totals.get("downloaded_albums", 0) or 0),
        "downloaded_media": int(totals.get("downloaded_media", 0) or 0),
        "skipped_seen": int(totals.get("skipped_seen", 0) or 0),
        "failed_downloads": int(totals.get("failed_downloads", 0) or 0),
    }


def _record_provider_status(stats: dict[str, dict[str, Any]], provider: str, status: str) -> None:
    entry = stats.setdefault(provider, {"total": 0, "ok": 0, "empty": 0, "errors": 0, "skipped": 0})
    entry["total"] += 1
    normalized = str(status or "unknown").strip().lower()
    if normalized == "ok":
        entry["ok"] += 1
    elif normalized in {"no_stories", "no_posts", "no_reels", "no_highlights"}:
        entry["empty"] += 1
    elif normalized == "skipped_provider_unhealthy":
        entry["skipped"] += 1
    elif normalized in _ERROR_PROVIDER_STATUSES or normalized != "not_found":
        entry["errors"] += 1


def _sorted_run_reports(log_dir: Path) -> list[Path]:
    # Tie-break on filename (YYYYMMDD_HHMMSS) when two reports share the same filesystem mtime tick.
    return sorted(log_dir.glob("stories_run_*.json"), key=lambda item: (item.stat().st_mtime, item.name), reverse=True)


def _build_provider_availability(log_dir: Path, max_reports: int = 30) -> dict[str, dict[str, Any]]:
    if not log_dir.exists():
        return {}
    report_files = _sorted_run_reports(log_dir)
    raw_stats: dict[str, dict[str, Any]] = {}
    for report_file in report_files[:max(1, max_reports)]:
        report = _safe_read_json(report_file)
        if not report:
            continue
        for profile in report.get("profiles", []) if isinstance(report.get("profiles"), list) else []:
            statuses = profile.get("provider_statuses", {}) if isinstance(profile, dict) else {}
            if isinstance(statuses, dict):
                for provider, status in statuses.items():
                    _record_provider_status(raw_stats, str(provider), str(status))
        for block_key in ("posts", "reels", "highlights"):
            extra_block = report.get(block_key, {}) if isinstance(report.get(block_key), dict) else {}
            for profile in extra_block.get("profiles", []) if isinstance(extra_block.get("profiles"), list) else []:
                statuses = profile.get("provider_statuses", {}) if isinstance(profile, dict) else {}
                if isinstance(statuses, dict):
                    for provider, status in statuses.items():
                        _record_provider_status(raw_stats, str(provider), str(status))

    availability: dict[str, dict[str, Any]] = {}
    for provider in sorted(raw_stats):
        entry = raw_stats[provider]
        effective = entry["ok"] + entry["empty"] + entry["errors"]
        pct = round(((entry["ok"] + entry["empty"]) / effective) * 100.0, 1) if effective > 0 else 0.0
        availability[provider] = {**entry, "availability_pct": pct}
    return availability


def _latest_run_report(log_dir: Path) -> tuple[Path | None, dict[str, Any] | None]:
    report_files = _sorted_run_reports(log_dir)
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


def _resolve_config_dir(raw_path: str, config_dir: Path) -> Path:
    path = Path(raw_path)
    return path.resolve() if path.is_absolute() else (config_dir / path).resolve()


def build_status_snapshot(config_path: str = "config.json") -> dict[str, Any]:
    resolved_config_path = Path(config_path).resolve()
    config_dir = resolved_config_path.parent
    cfg = load_config(str(resolved_config_path))

    output_dir = _resolve_config_dir(str(cfg["output_dir"]), config_dir)
    state_dir = _resolve_config_dir(str(cfg["state_dir"]), config_dir)
    log_dir = _resolve_config_dir(str(cfg["log_dir"]), config_dir)
    observability_cfg = cfg.get("observability", {}) if isinstance(cfg.get("observability"), dict) else {}
    daily_summary_cfg = observability_cfg.get("daily_summary", {}) if isinstance(observability_cfg.get("daily_summary"), dict) else {}
    daily_dir_setting = str(daily_summary_cfg.get("output_dir", "./runs/daily"))
    daily_dir = _resolve_config_dir(daily_dir_setting, config_dir)

    latest_report_path, latest_report_obj = _latest_run_report(log_dir)
    totals = latest_report_obj.get("totals", {}) if latest_report_obj else {}
    profile_status_counts = totals.get("profile_status_counts", {}) if isinstance(totals.get("profile_status_counts"), dict) else {}
    posts_summary = _build_posts_summary(latest_report_obj)
    reels_summary = _build_reels_summary(latest_report_obj)
    highlights_summary = _build_highlights_summary(latest_report_obj)
    provider_availability = _build_provider_availability(log_dir)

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
            "posts": posts_summary,
            "reels": reels_summary,
            "highlights": highlights_summary,
        },
        "provider_availability": provider_availability,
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
    posts_failed = int((latest.get("posts") or {}).get("failed_downloads", 0)) if isinstance(latest.get("posts"), dict) else 0
    reels_failed = int((latest.get("reels") or {}).get("failed_downloads", 0)) if isinstance(latest.get("reels"), dict) else 0
    hl_failed = int((latest.get("highlights") or {}).get("failed_downloads", 0)) if isinstance(latest.get("highlights"), dict) else 0
    total_failed = failed + posts_failed + reels_failed + hl_failed
    streak = int(job_state.get("zero_extracted_streak", 0))

    # Health indicator
    if total_failed > 0 or streak >= 3:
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
        posts = latest.get("posts")
        if isinstance(posts, dict):
            lines.append(
                f"  Posts:      {posts.get('extracted', 0)} ext  "
                f"{posts.get('downloaded_posts', 0)} posts/{posts.get('downloaded_media', 0)} media  "
                f"Failed: {posts.get('failed_downloads', 0)}"
            )
        reels = latest.get("reels")
        if isinstance(reels, dict):
            lines.append(
                f"  Reels:      {reels.get('extracted', 0)} ext  "
                f"{reels.get('downloaded_reels', 0)} new  Failed: {reels.get('failed_downloads', 0)}"
            )
        highlights = latest.get("highlights")
        if isinstance(highlights, dict):
            lines.append(
                f"  Highlights: {highlights.get('extracted', 0)} ext  "
                f"{highlights.get('downloaded_albums', 0)} albums/{highlights.get('downloaded_media', 0)} media  "
                f"Failed: {highlights.get('failed_downloads', 0)}"
            )
        if streak > 0:
            lines.append(f"  Zero-streak: {streak} consecutive runs")

    providers = snapshot.get("provider_availability", {})
    if isinstance(providers, dict) and providers:
        lines.append("")
        lines.append("\U0001f50c Providers")
        for provider, stats in providers.items():
            lines.append(
                f"  {provider:<16} {stats.get('availability_pct', 0.0):5.1f}% ok  "
                f"(ok={stats.get('ok', 0)} empty={stats.get('empty', 0)} err={stats.get('errors', 0)})"
            )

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

