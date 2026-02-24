import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Tuple

from config_runtime import (
    ALLOWED_CATEGORIES,
    ALLOWED_STORY_PROVIDERS,
    MISSION_CATEGORY,
    ensure_project_dirs,
    load_config,
    normalize_categories,
    normalize_provider_preference as _normalize_provider_preference,
)
from download import download_file, guess_extension as _guess_extension
from extractors.anonyig import (
    _extract_items_from_anonyig_story_payload,
    extract_items_anonyig_playwright,
)
from extractors.common import (
    BLOCKED_DOWNLOAD_HOST_TOKENS,
    KNOWN_MEDIA_HOST_TOKENS,
    MEDIA_EXTENSIONS,
    STABLE_MEDIA_QUERY_KEYS,
    _build_candidate_fingerprints,
    _decode_b64_text,
    _decode_urlsafe_b64,
    _dedupe_items,
    _extract_csrf_token,
    _extract_media_basename_from_url,
    _extract_media_fingerprint_from_url,
    _extract_media_fingerprint_legacy,
    _extract_story_pk_from_url,
    _extract_wrapped_media_url,
    _infer_media_type_from_url,
    _is_absolute_http_url,
    _is_blocked_download_url,
    _is_likely_media_url,
    _sanitize_username,
    build_dedupe_key,
)
from extractors.instasaved import extract_items_instasaved_stories_api
from main import extract_story_items, main
from reporting import (
    LOGGER,
    ProfileRunStats,
    configure_logging as _configure_logging,
    utc_now_iso as _utc_now_iso,
    write_run_report as _write_run_report,
)
from state_store import exclusive_lock as _exclusive_lock
from state_store import load_seen_keys, save_seen_keys


def _extract_items_instasaved_stories_api(*, username: str, timeout_s: int, retries: int) -> Tuple[List[dict], str | None]:
    return extract_items_instasaved_stories_api(username=username, timeout_s=timeout_s, retries=retries)


def extract_items_instasaved(*, username: str, category: str, timeout_s: int) -> List[dict]:
    if category != MISSION_CATEGORY:
        return []
    items, _ = extract_items_instasaved_stories_api(username=username, timeout_s=timeout_s, retries=2)
    return items


def extract_items_with_fallback(*, username: str, category: str, headless: bool, timeout_ms: int) -> List[dict]:
    if category != MISSION_CATEGORY:
        return []
    items, _, _, _ = extract_story_items(
        username=username,
        headless=headless,
        timeout_ms=timeout_ms,
        providers=list(ALLOWED_STORY_PROVIDERS),
        extract_retries=2,
    )
    return items


def extract_items_with_fallback_and_links(
    *,
    username: str,
    category: str,
    headless: bool,
    timeout_ms: int,
    instasaved_fallback_links: Dict[str, Dict[str, str]],
) -> List[dict]:
    _ = instasaved_fallback_links
    return extract_items_with_fallback(username=username, category=category, headless=headless, timeout_ms=timeout_ms)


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

    lines = []
    lines.append("[stories-job] status")
    lines.append(f"gerado_em={snapshot.get('generated_at', '')}")
    lines.append(f"profiles={snapshot.get('profiles_count', 0)}")
    lines.append(
        "ultima_run="
        f"id={latest.get('run_id', '')} "
        f"finished_at={latest.get('finished_at', '')} "
        f"extracted={latest.get('extracted', 0)} "
        f"downloaded={latest.get('downloaded', 0)} "
        f"failed={latest.get('failed_downloads', 0)}"
    )
    lines.append(
        "job_state="
        f"zero_extracted_streak={job_state.get('zero_extracted_streak', 0)} "
        f"last_run_at={job_state.get('last_run_at', '')}"
    )
    lines.append(f"storage=downloads:{storage.get('downloads_human', '0 B')}")
    lines.append(
        "weekly="
        f"window_days={weekly.get('window_days', 7)} "
        f"days_with_data={weekly.get('days_with_data', 0)} "
        f"runs={weekly.get('runs_total', 0)} "
        f"new={weekly.get('downloaded_total', 0)} "
        f"failed={weekly.get('failed_downloads_total', 0)}"
    )
    return "\n".join(lines)


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="instagram_downloader.py")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("run", help="executa o fluxo principal de download de stories")
    status_parser = subparsers.add_parser("status", help="mostra saude operacional consolidada")
    status_parser.add_argument("--config", default="config.json", help="caminho do arquivo de configuracao")
    status_parser.add_argument("--json", action="store_true", help="saida JSON")
    return parser


def cli(argv: list[str] | None = None) -> int:
    parser = _build_cli_parser()
    args = parser.parse_args(argv)
    command = args.command or "run"

    if command == "run":
        return main()

    if command == "status":
        snapshot = build_status_snapshot(config_path=args.config)
        if args.json:
            print(json.dumps(snapshot, ensure_ascii=False, indent=2))
        else:
            print(render_status_text(snapshot))
        return 0

    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(cli(sys.argv[1:]))
