"""Backward-compatible facade for monitor-instagram.

This module re-exports the public API from internal modules so that existing
imports like ``from instagram_downloader import load_config`` keep working.
New code should import directly from the defining module instead.
"""

import sys

# -- config_runtime ----------------------------------------------------------
from .config_runtime import (
    ALLOWED_CATEGORIES,
    ALLOWED_STORY_PROVIDERS,
    MISSION_CATEGORY,
    ensure_project_dirs,
    load_config,
    normalize_categories,
    normalize_provider_preference,
)

# -- download ----------------------------------------------------------------
from .download import download_file, guess_extension as _guess_extension

# -- extractors --------------------------------------------------------------
from .extractors.anonyig import (
    _extract_items_from_anonyig_story_payload,
    extract_items_anonyig_playwright,
)
from .extractors.common import (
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
from .extractors.instasaved import extract_items_instasaved_stories_api

# -- main --------------------------------------------------------------------
from .main import extract_story_items, main

# -- reporting ---------------------------------------------------------------
from .reporting import (
    LOGGER,
    ProfileRunStats,
    configure_logging as _configure_logging,
    utc_now_iso as _utc_now_iso,
    write_run_report as _write_run_report,
)

# -- state -------------------------------------------------------------------
from .state_store import exclusive_lock as _exclusive_lock
from .state_store import load_seen_keys, save_seen_keys

# -- status ------------------------------------------------------------------
from .status import build_status_snapshot, render_status_text

# -- cli (delegated) ---------------------------------------------------------
from .cli import cli


# Legacy wrapper functions kept for backward compat ----------------------------

def _extract_items_instasaved_stories_api(*, username: str, timeout_s: int, retries: int):
    return extract_items_instasaved_stories_api(username=username, timeout_s=timeout_s, retries=retries)


def extract_items_instasaved(*, username: str, category: str, timeout_s: int):
    if category != MISSION_CATEGORY:
        return []
    items, _ = extract_items_instasaved_stories_api(username=username, timeout_s=timeout_s, retries=2)
    return items


def extract_items_with_fallback(*, username: str, category: str, headless: bool, timeout_ms: int):
    if category != MISSION_CATEGORY:
        return []
    items, _, _, _, _ = extract_story_items(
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
    instasaved_fallback_links,
):
    _ = instasaved_fallback_links
    return extract_items_with_fallback(username=username, category=category, headless=headless, timeout_ms=timeout_ms)


if __name__ == "__main__":
    # When invoked directly (e.g. by run_stories_job.ps1), execute the
    # stories download flow.  The CLI subcommand interface is available
    # via `python -m instagram_downloader`.
    raise SystemExit(main())

