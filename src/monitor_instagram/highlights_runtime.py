"""Runtime pipeline for Instagram Highlights downloads grouped by album."""

import json
from pathlib import Path
from typing import Callable

from .download import (
    classify_provider_error,
    ensure_batch_free_space,
    guess_extension,
    has_complete_media_file,
    remove_incomplete_media_file,
)
from .extractors.anonyig import extract_items_anonyig_highlights_playwright_diagnostic
from .extractors.common import _dedupe_items, _sanitize_username, build_dedupe_key
from .highlights import (
    HIGHLIGHTS_CATEGORY,
    HighlightMediaItem,
    build_highlight_media_filename,
    build_highlight_metadata,
    sanitize_album_folder,
)
from .reporting import HighlightsProfileRunStats, LOGGER, utc_now_iso
from .state_store import load_seen_keys, save_seen_keys

DownloadCallable = Callable[[str, str, str, int, int], bool]


def extract_highlight_items(
    *, username: str, cfg: dict, timeout_ms: int
) -> tuple[list[HighlightMediaItem], dict[str, int], list[str], dict[str, str]]:
    """Extract downloadable highlight items for one profile via AnonyIG."""
    items, error = extract_items_anonyig_highlights_playwright_diagnostic(
        username=username,
        highlights_config=cfg["highlights"],
        headless=bool(cfg.get("headless", True)),
        timeout_ms=timeout_ms,
    )
    errors = [error] if error else []
    status = "ok" if items else ("no_highlights" if not error else classify_provider_error(error))
    return _dedupe_items(items), {"anonyig": len(items)}, errors, {"anonyig": status}


def process_highlights_profile(
    *,
    username: str,
    cfg: dict,
    state_dir: Path,
    output_dir: Path,
    timeout_ms: int,
    download_timeout_s: int,
    download_retries: int,
    download_file: DownloadCallable,
) -> HighlightsProfileRunStats:
    """Extract, deduplicate, download, and persist album metadata for profile highlights."""
    clean_username = _sanitize_username(username)
    stats = HighlightsProfileRunStats(username=clean_username, started_at=utc_now_iso())
    seen_path = state_dir / f"{clean_username}_{HIGHLIGHTS_CATEGORY}_seen.json"
    seen = load_seen_keys(seen_path)
    ensure_highlights_free_space(output_dir, cfg["highlights"])
    items, providers, errors, statuses = extract_highlight_items(username=clean_username, cfg=cfg, timeout_ms=timeout_ms)
    stats.providers = providers
    stats.provider_statuses = statuses
    stats.extractor_errors = errors
    stats.extracted = len(items)
    if items:
        stats.profile_status = "ok"
    elif errors:
        stats.profile_status = "not_found_confirmed" if statuses.get("anonyig") == "not_found" else "provider_issue"
    else:
        stats.profile_status = "no_highlights"
    albums: dict[str, list[HighlightMediaItem]] = {}
    for item in items:
        albums.setdefault(item["highlight_id"], []).append(item)
    for album_items in albums.values():
        _process_album(album_items, seen, output_dir, stats, download_file, download_timeout_s, download_retries)
    save_seen_keys(seen_path, seen)
    stats.finished_at = utc_now_iso()
    return stats


def ensure_highlights_free_space(output_dir: Path, highlights_config: dict[str, object]) -> None:
    """Fail early when the configured highlights batch may exceed available disk space."""
    ensure_batch_free_space(
        output_dir,
        highlights_config.get("max_items_per_profile", 1),
        setting_name="highlights.max_items_per_profile",
    )


def _process_album(
    album_items: list[HighlightMediaItem],
    seen: set[str],
    output_dir: Path,
    stats: HighlightsProfileRunStats,
    download_file: DownloadCallable,
    timeout_s: int,
    retries: int,
) -> None:
    first = album_items[0]
    folder_name = sanitize_album_folder(first["title"], first["highlight_id"])
    album_dir = output_dir / first["username"] / HIGHLIGHTS_CATEGORY / folder_name
    album_dir.mkdir(parents=True, exist_ok=True)
    statuses_by_item: dict[str, tuple[str, str]] = {}
    downloaded_in_album = False
    for item in album_items:
        dedupe_key = build_dedupe_key(
            category=HIGHLIGHTS_CATEGORY, username=item["username"], media_fingerprint=item["media_fingerprint"]
        )
        ext = guess_extension(item["download_url"], item["media_type"] or "image")
        filename = build_highlight_media_filename(item["username"], item["highlight_id"], item["item_id"], ext)
        target_path = album_dir / filename
        if dedupe_key in seen or has_complete_media_file(target_path):
            seen.add(dedupe_key)
            stats.skipped_seen += 1
            statuses_by_item[item["item_id"]] = (filename, "skipped_seen")
            continue
        ok = download_file(item["download_url"], str(album_dir), filename, timeout_s, retries)
        if ok:
            seen.add(dedupe_key)
            stats.downloaded_media += 1
            downloaded_in_album = True
            statuses_by_item[item["item_id"]] = (filename, "downloaded")
        else:
            remove_incomplete_media_file(target_path)
            stats.failed_downloads += 1
            statuses_by_item[item["item_id"]] = ("", "failed")
            LOGGER.warning("Falha ao baixar item %s do highlight %s de @%s", item["item_id"], item["highlight_id"], item["username"])
    if downloaded_in_album:
        stats.downloaded_albums += 1
    meta_path = album_dir / "highlight_metadata.json"
    meta_payload = build_highlight_metadata(album_items, statuses_by_item)
    meta_path.write_text(json.dumps(meta_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
