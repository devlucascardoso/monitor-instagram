import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .download import guess_extension
from .extractors.anonyig import extract_items_anonyig_posts_playwright_diagnostic
from .extractors.sssinstagram import extract_items_sssinstagram_posts_playwright
from .extractors.storynavigation import extract_items_storynavigation_posts_api
from .extractors.common import _build_candidate_fingerprints, _dedupe_items, _sanitize_username, build_dedupe_key
from .posts import (
    POSTS_CATEGORY,
    PostMediaItem,
    build_post_media_filename,
    build_post_metadata,
    build_post_metadata_filename,
    group_post_media_items_by_post,
)
from .reporting import LOGGER, PostsProfileRunStats, utc_now_iso
from .state_store import load_seen_keys, save_seen_keys

DownloadCallable = Callable[[str, str, str, int, int], bool]


def extract_post_items(
    *, username: str, cfg: dict, timeout_ms: int
) -> tuple[list[PostMediaItem], dict[str, int], list[str], dict[str, str]]:
    """Extract downloadable post media for one profile.

    Example: extract_post_items(username="alice", cfg=cfg, timeout_ms=30000)
    """
    providers = cfg.get("provider_preference")
    ordered = [
        p
        for p in (providers if isinstance(providers, list) else [])
        if p in {"storynavigation", "sssinstagram", "anonyig"}
    ]
    if ordered:
        return _extract_posts_with_fallback(username=username, cfg=cfg, timeout_ms=timeout_ms, providers=ordered)
    items, error = extract_items_anonyig_posts_playwright_diagnostic(
        username=username,
        posts_config=cfg["posts"],
        headless=bool(cfg.get("headless", True)),
        timeout_ms=timeout_ms,
    )
    errors = [error] if error else []
    status = _classify_posts_provider_status(item_count=len(items), error=error)
    return _dedupe_items(items), {"anonyig": len(items)}, errors, {"anonyig": status}


def process_posts_profile(
    *,
    username: str,
    cfg: dict,
    state_dir: Path,
    output_dir: Path,
    timeout_ms: int,
    download_timeout_s: int,
    download_retries: int,
    download_file: DownloadCallable,
) -> PostsProfileRunStats:
    """Extract, deduplicate, download, and describe posts for one profile.

    Example: process_posts_profile(username="alice", cfg=cfg, state_dir=state, output_dir=out, ...)
    """
    clean_username = _sanitize_username(username)
    stats = PostsProfileRunStats(username=clean_username, started_at=utc_now_iso())
    seen_path = state_dir / f"{clean_username}_{POSTS_CATEGORY}_seen.json"
    seen = load_seen_keys(seen_path)
    ensure_posts_free_space(output_dir, cfg["posts"])
    items, providers, errors, statuses = extract_post_items(username=clean_username, cfg=cfg, timeout_ms=timeout_ms)
    _attach_posts_extraction_stats(stats, items, providers, errors, statuses)
    for post_items in group_post_media_items_by_post(items).values():
        _process_post_group(post_items, seen, output_dir, stats, download_file, download_timeout_s, download_retries)
    save_seen_keys(seen_path, seen)
    stats.finished_at = utc_now_iso()
    return stats


def ensure_posts_free_space(output_dir: Path, posts_config: dict[str, object]) -> None:
    """Fail early when the configured posts batch may exceed available space.

    Example: ensure_posts_free_space(Path("downloads"), {"max_items_per_profile": 30})
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    required_bytes = _required_posts_free_bytes(posts_config)
    free_bytes = shutil.disk_usage(output_dir).free
    if free_bytes < required_bytes:
        raise RuntimeError(f"free disk space invalid: {free_bytes!r}. Expected at least {required_bytes} bytes")


def _required_posts_free_bytes(posts_config: dict[str, object]) -> int:
    max_items = posts_config.get("max_items_per_profile", 1)
    if isinstance(max_items, bool) or not isinstance(max_items, int):
        raise ValueError(f"posts.max_items_per_profile invalido: {max_items!r}. Esperado inteiro")
    return max(50 * 1024 * 1024, max_items * 5 * 1024 * 1024)


def _attach_posts_extraction_stats(
    stats: PostsProfileRunStats,
    items: list[PostMediaItem],
    providers: dict[str, int],
    errors: list[str],
    statuses: dict[str, str],
) -> None:
    stats.providers = providers
    stats.provider_statuses = statuses
    stats.extractor_errors = errors
    stats.extracted = len(items)
    stats.profile_status = "ok" if items else "no_posts"


def _process_post_group(
    items: list[PostMediaItem],
    seen: set[str],
    output_dir: Path,
    stats: PostsProfileRunStats,
    download_file: DownloadCallable,
    timeout_s: int,
    retries: int,
) -> None:
    filenames_by_index: dict[int, tuple[str, str]] = {}
    for item in sorted(items, key=lambda candidate: candidate["media_index"]):
        filename, status = _process_post_media_item(item, seen, output_dir, download_file, timeout_s, retries)
        filenames_by_index[item["media_index"]] = (filename, status)
        _update_posts_media_stats(stats, status)
    if any(status == "downloaded" for _filename, status in filenames_by_index.values()):
        stats.downloaded_posts += 1
    _write_post_metadata(items, output_dir, filenames_by_index)


def _process_post_media_item(
    item: PostMediaItem,
    seen: set[str],
    output_dir: Path,
    download_file: DownloadCallable,
    timeout_s: int,
    retries: int,
) -> tuple[str, str]:
    media_url = item["download_url"]
    dedupe_keys = _build_post_dedupe_keys(item, media_url)
    folder = _post_output_folder(output_dir, item)
    filename = build_post_media_filename(item["username"], item["post_id"], item["media_index"], _post_extension(item))
    target_path = folder / filename
    if _has_complete_post_media_file(target_path):
        seen.update(dedupe_keys)
        return filename, "skipped_seen"
    ok = download_file(media_url, str(folder), filename, timeout_s, retries)
    if not ok:
        _remove_incomplete_post_media_file(target_path)
        return filename, "failed"
    seen.update(dedupe_keys)
    return filename, "downloaded"


def _has_complete_post_media_file(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size >= 1024
    except OSError:
        return False


def _remove_incomplete_post_media_file(path: Path) -> None:
    try:
        if path.is_file() and path.stat().st_size < 1024:
            path.unlink()
    except OSError:
        return


def _write_post_metadata(
    items: list[PostMediaItem], output_dir: Path, filenames_by_index: dict[int, tuple[str, str]]
) -> None:
    metadata = build_post_metadata(items, filenames_by_index)
    folder = _post_output_folder(output_dir, items[0])
    folder.mkdir(parents=True, exist_ok=True)
    metadata_path = folder / build_post_metadata_filename(items[0]["username"], items[0]["post_id"])
    temp_path = metadata_path.with_suffix(metadata_path.suffix + ".tmp")
    with temp_path.open("w", encoding="utf-8") as file:
        json.dump(metadata, file, ensure_ascii=False, indent=2)
    temp_path.replace(metadata_path)


def _build_post_dedupe_keys(item: PostMediaItem, media_url: str) -> list[str]:
    return [
        build_dedupe_key(category=POSTS_CATEGORY, username=item["username"], media_fingerprint=fingerprint)
        for fingerprint in _build_candidate_fingerprints(item, media_url)
    ]


def _post_output_folder(output_dir: Path, item: PostMediaItem) -> Path:
    return output_dir / item["username"] / POSTS_CATEGORY / _post_day_key(item["taken_at"])


def _post_day_key(taken_at: str) -> str:
    parsed = _parse_post_datetime(taken_at)
    return parsed.strftime("%Y-%m-%d") if parsed else "unknown-date"


def _post_extension(item: PostMediaItem) -> str:
    return guess_extension(item["download_url"], item["media_type"])


def _parse_post_datetime(value: str) -> datetime | None:
    if not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _update_posts_media_stats(stats: PostsProfileRunStats, status: str) -> None:
    if status == "downloaded":
        stats.downloaded_media += 1
    elif status == "skipped_seen":
        stats.skipped_seen += 1
    elif status == "failed":
        stats.failed_downloads += 1


def _call_posts_provider(*, provider: str, username: str, cfg: dict, timeout_ms: int) -> tuple[list[PostMediaItem], str | None]:
    if provider == "storynavigation":
        timeouts = cfg.get("timeouts") if isinstance(cfg.get("timeouts"), dict) else {}
        return extract_items_storynavigation_posts_api(
            username=username,
            posts_config=cfg["posts"],
            timeout_s=max(5, int(timeout_ms / 1000)),
            retries=max(1, int(timeouts.get("extract_retries", 2))),
        )
    if provider == "anonyig":
        return extract_items_anonyig_posts_playwright_diagnostic(
            username=username,
            posts_config=cfg["posts"],
            headless=bool(cfg.get("headless", True)),
            timeout_ms=timeout_ms,
        )
    return extract_items_sssinstagram_posts_playwright(
        username=username,
        posts_config=cfg["posts"],
        headless=bool(cfg.get("headless", True)),
        timeout_ms=timeout_ms,
    )


def _extract_posts_with_fallback(
    *, username: str, cfg: dict, timeout_ms: int, providers: list[str]
) -> tuple[list[PostMediaItem], dict[str, int], list[str], dict[str, str]]:
    counts: dict[str, int] = {}
    statuses: dict[str, str] = {}
    errors: list[str] = []
    for provider in providers:
        items, error = _call_posts_provider(provider=provider, username=username, cfg=cfg, timeout_ms=timeout_ms)
        counts[provider] = len(items)
        statuses[provider] = _classify_posts_provider_status(item_count=len(items), error=error)
        if error:
            errors.append(error)
        if items or not error:
            return _dedupe_items(items), counts, errors, statuses
    return [], counts, errors, statuses


def _classify_posts_provider_status(*, item_count: int, error: str | None) -> str:
    if item_count > 0:
        return "ok"
    if not error:
        return "no_posts"
    if "not_found" in error or "not found" in error:
        return "not_found"
    if "timeout" in error:
        return "timeout"
    if "blocked" in error or "captcha" in error:
        return "blocked"
    return "provider_error"
