"""Runtime pipeline for recurring Instagram Reels downloads."""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .download import (
    classify_provider_error,
    ensure_batch_free_space,
    guess_extension,
    has_complete_media_file,
    remove_incomplete_media_file,
)
from .extractors.anonyig import extract_items_anonyig_reels_playwright_diagnostic
from .extractors.common import _dedupe_items, _sanitize_username, build_dedupe_key
from .extractors.sssinstagram import extract_items_sssinstagram_reels_playwright
from .extractors.storynavigation import extract_items_storynavigation_reels_api
from .reels import (
    REELS_CATEGORY,
    ReelMediaItem,
    build_reel_media_filename,
    build_reel_metadata,
    build_reel_metadata_filename,
)
from .reporting import LOGGER, ReelsProfileRunStats, utc_now_iso
from .state_store import load_seen_keys, save_seen_keys

DownloadCallable = Callable[[str, str, str, int, int], bool]


def _call_reels_provider(*, provider: str, username: str, cfg: dict, timeout_ms: int) -> tuple[list[ReelMediaItem], str | None]:
    if provider == "storynavigation":
        timeouts = cfg.get("timeouts") if isinstance(cfg.get("timeouts"), dict) else {}
        return extract_items_storynavigation_reels_api(
            username=username,
            reels_config=cfg["reels"],
            timeout_s=max(5, int(timeout_ms / 1000)),
            retries=max(1, int(timeouts.get("extract_retries", 2))),
        )
    if provider == "sssinstagram":
        return extract_items_sssinstagram_reels_playwright(
            username=username,
            reels_config=cfg["reels"],
            headless=bool(cfg.get("headless", True)),
            timeout_ms=timeout_ms,
        )
    return extract_items_anonyig_reels_playwright_diagnostic(
        username=username,
        reels_config=cfg["reels"],
        headless=bool(cfg.get("headless", True)),
        timeout_ms=timeout_ms,
    )


def extract_reel_items(
    *, username: str, cfg: dict, timeout_ms: int
) -> tuple[list[ReelMediaItem], dict[str, int], list[str], dict[str, str]]:
    """Extract downloadable reels for one profile with multi-provider fallback.

    Example: extract_reel_items(username="alice", cfg=cfg, timeout_ms=30000)
    """
    raw_providers = cfg.get("provider_preference")
    ordered = [
        p
        for p in (raw_providers if isinstance(raw_providers, list) else [])
        if p in {"storynavigation", "sssinstagram", "anonyig"}
    ]
    if not ordered:
        ordered = ["storynavigation", "sssinstagram", "anonyig"]
    counts: dict[str, int] = {}
    statuses: dict[str, str] = {}
    errors: list[str] = []
    for provider in ordered:
        items, error = _call_reels_provider(provider=provider, username=username, cfg=cfg, timeout_ms=timeout_ms)
        counts[provider] = len(items)
        statuses[provider] = "ok" if items else ("no_reels" if not error else classify_provider_error(error))
        if error:
            errors.append(error)
        if items or not error:
            return _dedupe_items(items), counts, errors, statuses
    return [], counts, errors, statuses


def process_reels_profile(
    *,
    username: str,
    cfg: dict,
    state_dir: Path,
    output_dir: Path,
    timeout_ms: int,
    download_timeout_s: int,
    download_retries: int,
    download_file: DownloadCallable,
) -> ReelsProfileRunStats:
    """Extract, deduplicate, download, and persist metadata for reels of one profile.

    Example: process_reels_profile(username="alice", cfg=cfg, state_dir=state, output_dir=out, ...)
    """
    clean_username = _sanitize_username(username)
    stats = ReelsProfileRunStats(username=clean_username, started_at=utc_now_iso())
    seen_path = state_dir / f"{clean_username}_{REELS_CATEGORY}_seen.json"
    seen = load_seen_keys(seen_path)
    ensure_reels_free_space(output_dir, cfg["reels"])
    items, providers, errors, statuses = extract_reel_items(username=clean_username, cfg=cfg, timeout_ms=timeout_ms)
    stats.providers = providers
    stats.provider_statuses = statuses
    stats.extractor_errors = errors
    stats.extracted = len(items)
    if items:
        stats.profile_status = "ok"
    elif errors:
        stats.profile_status = "not_found_confirmed" if statuses.get("anonyig") == "not_found" else "provider_issue"
    else:
        stats.profile_status = "no_reels"
    for item in items:
        _process_single_reel(item, seen, output_dir, stats, download_file, download_timeout_s, download_retries)
    save_seen_keys(seen_path, seen)
    stats.finished_at = utc_now_iso()
    return stats


def ensure_reels_free_space(output_dir: Path, reels_config: dict[str, object]) -> None:
    """Fail early when the configured reels batch may exceed available disk space."""
    ensure_batch_free_space(
        output_dir, reels_config.get("max_items_per_profile", 1), setting_name="reels.max_items_per_profile"
    )


def _process_single_reel(
    item: ReelMediaItem,
    seen: set[str],
    output_dir: Path,
    stats: ReelsProfileRunStats,
    download_file: DownloadCallable,
    timeout_s: int,
    retries: int,
) -> None:
    dedupe_key = build_dedupe_key(
        category=REELS_CATEGORY, username=item["username"], media_fingerprint=item["media_fingerprint"]
    )
    if dedupe_key in seen:
        stats.skipped_seen += 1
        return
    date_folder = _reel_date_folder(item.get("taken_at", ""))
    target_dir = output_dir / item["username"] / REELS_CATEGORY / date_folder
    target_dir.mkdir(parents=True, exist_ok=True)
    ext = guess_extension(item["download_url"], item["media_type"] or "video")
    filename = build_reel_media_filename(item["username"], item["reel_id"], ext)
    target_path = target_dir / filename
    if has_complete_media_file(target_path):
        seen.add(dedupe_key)
        stats.skipped_seen += 1
        return
    ok = download_file(item["download_url"], str(target_dir), filename, timeout_s, retries)
    status = "downloaded" if ok else "failed"
    if ok:
        seen.add(dedupe_key)
        stats.downloaded_reels += 1
    else:
        remove_incomplete_media_file(target_path)
        stats.failed_downloads += 1
        LOGGER.warning("Falha ao baixar reel %s de @%s", item["reel_id"], item["username"])
    meta_path = target_dir / build_reel_metadata_filename(item["username"], item["reel_id"])
    meta_payload = build_reel_metadata(item, filename=filename if ok else "", status=status)
    meta_path.write_text(json.dumps(meta_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _reel_date_folder(taken_at: str) -> str:
    if taken_at:
        try:
            return datetime.fromisoformat(taken_at.replace("Z", "+00:00")).date().isoformat()
        except ValueError:
            pass
    return datetime.now(timezone.utc).date().isoformat()
