from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from time import perf_counter
from typing import Dict, List, Tuple

from .config_runtime import (
    ALLOWED_STORY_PROVIDERS,
    MISSION_CATEGORY,
    ensure_project_dirs,
    load_config,
    normalize_provider_preference,
)
from .download import download_file, guess_extension
from .extractors.anonyig import extract_items_anonyig_playwright_diagnostic
from .extractors.common import _build_candidate_fingerprints, _dedupe_items, _sanitize_username, build_dedupe_key
from .extractors.diagnostics import format_provider_exception
from .extractors.instasaved import extract_items_instasaved_stories_api
from .extractors.sssinstagram import extract_items_sssinstagram_stories_playwright
from .extractors.storynavigation import extract_items_storynavigation_stories_api
from .highlights import HIGHLIGHTS_CATEGORY
from .highlights_runtime import process_highlights_profile
from .posts import POSTS_CATEGORY
from .posts_runtime import process_posts_profile
from .provider_circuit import ProviderCircuitState
from .reels import REELS_CATEGORY
from .reels_runtime import process_reels_profile
from .reporting import (
    HighlightsProfileRunStats,
    LOGGER,
    PostsProfileRunStats,
    ProfileRunStats,
    ReelsProfileRunStats,
    build_story_item_trace,
)
from .reporting import configure_logging, utc_now_iso, write_run_report
from .state_store import exclusive_lock, load_seen_keys, save_seen_keys
from .story_policy import classify_story_item_acceptance


PROVIDER_STATUS_VALUES = {
    "ok",
    "no_stories",
    "not_found",
    "timeout",
    "blocked",
    "provider_error",
    "empty_unverified",
    "skipped_provider_unhealthy",
    "unknown",
}
PROFILE_STATUS_VALUES = {"ok", "no_stories", "not_found_confirmed", "provider_issue", "inconclusive", "unknown"}
PROVIDER_ISSUE_STATUSES = {"timeout", "blocked", "provider_error", "skipped_provider_unhealthy", "unknown"}


def _classify_provider_status(*, item_count: int, error: str | None) -> str:
    if item_count > 0:
        return "ok"
    if not error:
        return "no_stories"

    error_lc = error.lower()
    if (
        "not_found" in error_lc
        or "not found" in error_lc
        or "doesn't exist" in error_lc
        or "does not exist" in error_lc
        or "username invalido" in error_lc
        or "status=404" in error_lc
    ):
        return "not_found"
    if "timeout" in error_lc or "timed out" in error_lc:
        return "timeout"
    if "error=empty_unverified" in error_lc:
        return "empty_unverified"
    if (
        "blocked" in error_lc
        or "captcha" in error_lc
        or "status=429" in error_lc
        or "status=403" in error_lc
        or "status=401" in error_lc
        or "csrf ausente" in error_lc
        or "access denied" in error_lc
        or "too many requests" in error_lc
    ):
        return "blocked"
    if (
        "provider error" in error_lc
        or "error=provider_error" in error_lc
        or "error=technical_failure" in error_lc
        or "request error" in error_lc
        or "status=" in error_lc
    ):
        return "provider_error"
    return "unknown"


def _resolve_profile_status(*, extracted_count: int, provider_statuses: Dict[str, str]) -> str:
    if extracted_count > 0:
        return "ok"
    if not provider_statuses:
        return "unknown"

    statuses = [status if status in PROVIDER_STATUS_VALUES else "unknown" for status in provider_statuses.values()]
    if statuses and all(status == "not_found" for status in statuses):
        return "not_found_confirmed"
    if statuses and all(status == "no_stories" for status in statuses):
        return "no_stories"
    if statuses and all(status in PROVIDER_ISSUE_STATUSES for status in statuses):
        return "provider_issue"
    return "inconclusive"


def _build_profile_status_counts(profile_stats: List[ProfileRunStats]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for item in profile_stats:
        status = item.profile_status if item.profile_status in PROFILE_STATUS_VALUES else "unknown"
        counts[status] = counts.get(status, 0) + 1
    return counts


def _should_process_posts(cfg: dict) -> bool:
    categories = cfg.get("categories", [])
    posts_cfg = cfg.get("posts", {})
    if POSTS_CATEGORY not in categories:
        return False
    if not bool(posts_cfg.get("enabled", False)):
        LOGGER.warning("Categoria '%s' configurada, mas posts.enabled=false; posts ignorados.", POSTS_CATEGORY)
        return False
    return True


def _should_process_reels(cfg: dict) -> bool:
    categories = cfg.get("categories", [])
    reels_cfg = cfg.get("reels", {})
    if REELS_CATEGORY not in categories:
        return False
    if not bool(reels_cfg.get("enabled", False)):
        LOGGER.warning("Categoria '%s' configurada, mas reels.enabled=false; reels ignorados.", REELS_CATEGORY)
        return False
    return True


def _should_process_highlights(cfg: dict) -> bool:
    categories = cfg.get("categories", [])
    highlights_cfg = cfg.get("highlights", {})
    if HIGHLIGHTS_CATEGORY not in categories:
        return False
    if not bool(highlights_cfg.get("enabled", False)):
        LOGGER.warning(
            "Categoria '%s' configurada, mas highlights.enabled=false; highlights ignorados.", HIGHLIGHTS_CATEGORY
        )
        return False
    return True


def _profiles_for_category(cfg: dict, category: str) -> List[str]:
    category_profiles = cfg.get("category_profiles", {})
    if isinstance(category_profiles, dict):
        profiles = category_profiles.get(category)
        if isinstance(profiles, str) and profiles.strip().lower() == "all":
            return list(cfg.get("profiles", []))
        if isinstance(profiles, list) and profiles:
            return [str(profile).strip() for profile in profiles if str(profile).strip()]
    return list(cfg.get("profiles", []))


def _build_provider_metric(
    *, elapsed_s: float, status: str, error: str | None, attempts: List[dict[str, object]] | None = None
) -> Dict[str, object]:
    metric: Dict[str, object] = {
        "duration_ms": int(round(elapsed_s * 1000)),
        "status": status,
        "error": error,
    }
    if attempts:
        metric["attempts"] = attempts
    return metric


def _extract_instasaved_story_items(
    *, username: str, timeout_s: int, extract_retries: int
) -> Tuple[List[dict], str | None]:
    return extract_items_instasaved_stories_api(
        username=username,
        timeout_s=timeout_s,
        retries=max(1, int(extract_retries)),
    )


def _is_anonyig_missing_api_response(error: str | None) -> bool:
    return bool(error and "stage=api_capture" in error and "error_type=MissingApiResponse" in error)


def _extract_anonyig_story_items(
    *, username: str, headless: bool, timeout_ms: int
) -> Tuple[List[dict], str | None, List[dict[str, object]]]:
    attempts: List[dict[str, object]] = []
    for attempt_number in (1, 2):
        started = perf_counter()
        try:
            items, error = extract_items_anonyig_playwright_diagnostic(
                username=username, category=MISSION_CATEGORY, headless=headless, timeout_ms=timeout_ms
            )
        except Exception as exc:
            items, error = [], format_provider_exception("anonyig", "extractor_boundary", exc)
        attempts.append(
            {"attempt": attempt_number, "duration_ms": int(round((perf_counter() - started) * 1000)), "error": error}
        )
        if attempt_number == 2 or not _is_anonyig_missing_api_response(error):
            return items, error, attempts
        LOGGER.warning("AnonyIG sem resposta da API para @%s; repetindo com nova sessao", username)
    raise RuntimeError(f"Tentativas AnonyIG invalidas para username={username!r}. Esperado retorno em ate 2 tentativas")


def _extract_items_from_story_provider(
    *, provider: str, username: str, headless: bool, timeout_ms: int, timeout_s: int, extract_retries: int
) -> Tuple[List[dict], str | None, List[dict[str, object]]]:
    if provider == "instasaved":
        items, error = _extract_instasaved_story_items(
            username=username,
            timeout_s=timeout_s,
            extract_retries=extract_retries,
        )
        return items, error, []
    if provider == "anonyig":
        return _extract_anonyig_story_items(username=username, headless=headless, timeout_ms=timeout_ms)
    if provider == "storynavigation":
        items, error = extract_items_storynavigation_stories_api(
            username=username,
            timeout_s=timeout_s,
            retries=max(1, int(extract_retries)),
        )
        return items, error, []
    if provider == "sssinstagram":
        items, error = extract_items_sssinstagram_stories_playwright(
            username=username,
            headless=headless,
            timeout_ms=timeout_ms,
        )
        return items, error, []
    return [], f"Provider invalido: {provider!r}. Esperado um de {ALLOWED_STORY_PROVIDERS!r}", []


def _format_provider_error(provider: str, error: str) -> str:
    prefix = "instasaved: " if provider == "instasaved" else ""
    return f"{prefix}{error}"


def extract_story_items(
    *,
    username: str,
    headless: bool,
    timeout_ms: int,
    providers: List[str],
    extract_retries: int,
    provider_circuit: ProviderCircuitState | None = None,
) -> Tuple[List[dict], Dict[str, int], List[str], Dict[str, str], Dict[str, Dict[str, object]]]:
    clean_username = _sanitize_username(username)
    timeout_s = max(5, int(timeout_ms / 1000))

    all_items: List[dict] = []
    provider_counts: Dict[str, int] = {}
    extractor_errors: List[str] = []
    provider_statuses: Dict[str, str] = {}
    provider_metrics: Dict[str, Dict[str, object]] = {}

    for provider in providers:
        if provider_circuit and provider_circuit.should_skip(provider):
            error = (
                f"provider={provider} stage=circuit_breaker error_type=CircuitOpen "
                "error=provider_unhealthy message=skipped after consecutive technical failures"
            )
            provider_counts[provider] = 0
            provider_statuses[provider] = "skipped_provider_unhealthy"
            provider_metrics[provider] = _build_provider_metric(elapsed_s=0, status="skipped_provider_unhealthy", error=error)
            extractor_errors.append(_format_provider_error(provider, error))
            continue
        started = perf_counter()
        items, error, attempts = _extract_items_from_story_provider(
            provider=provider,
            username=clean_username,
            headless=headless,
            timeout_ms=timeout_ms,
            timeout_s=timeout_s,
            extract_retries=extract_retries,
        )
        status = _classify_provider_status(item_count=len(items), error=error)
        provider_counts[provider] = len(items)
        provider_statuses[provider] = status
        provider_metrics[provider] = _build_provider_metric(
            elapsed_s=perf_counter() - started,
            status=status,
            error=error,
            attempts=attempts,
        )
        if error:
            extractor_errors.append(_format_provider_error(provider, error))
        all_items.extend(items)
        if provider_circuit and provider_circuit.record_status(provider, status):
            LOGGER.warning("Circuit breaker aberto para provider=%s apos status=%s", provider, status)

    return _dedupe_items(all_items), provider_counts, extractor_errors, provider_statuses, provider_metrics


def _process_profile(
    *,
    username: str,
    cfg: dict,
    providers: List[str],
    state_dir: Path,
    output_dir: Path,
    timeout_ms: int,
    download_timeout_s: int,
    download_retries: int,
    extract_retries: int,
    provider_circuit: ProviderCircuitState | None = None,
) -> ProfileRunStats:
    """Extract, deduplicate, and download stories for a single profile."""
    clean_username = _sanitize_username(username)
    stats = ProfileRunStats(username=clean_username, started_at=utc_now_iso())
    seen_path = state_dir / f"{clean_username}_{MISSION_CATEGORY}_seen.json"
    seen = load_seen_keys(seen_path)

    extracted_items, provider_counts, extractor_errors, provider_statuses, provider_metrics = extract_story_items(
        username=clean_username,
        headless=bool(cfg.get("headless", True)),
        timeout_ms=timeout_ms,
        providers=providers,
        extract_retries=extract_retries,
        provider_circuit=provider_circuit,
    )

    stats.providers = provider_counts
    stats.provider_statuses = provider_statuses
    stats.provider_metrics = provider_metrics
    stats.extractor_errors = extractor_errors
    stats.extracted = len(extracted_items)
    stats.profile_status = _resolve_profile_status(
        extracted_count=stats.extracted,
        provider_statuses=provider_statuses,
    )
    stats.provider_outcomes = {}

    for item in extracted_items:
        accepted, rejection_reason = classify_story_item_acceptance(item)
        if not accepted:
            stats.item_traces.append(build_story_item_trace(item, disposition=rejection_reason))
            continue

        provider_name = str(item.get("provider", "unknown")).strip().lower()
        if not provider_name:
            provider_name = "unknown"
        provider_metrics = stats.provider_outcomes.setdefault(
            provider_name,
            {
                "extracted": 0,
                "downloaded": 0,
                "skipped_seen": 0,
                "failed_downloads": 0,
            },
        )
        provider_metrics["extracted"] += 1

        media_url = item.get("download_url")
        if not isinstance(media_url, str) or not media_url:
            stats.item_traces.append(build_story_item_trace(item, disposition="ignored_missing_url"))
            continue

        fingerprints = _build_candidate_fingerprints(item, media_url)
        if not fingerprints:
            stats.item_traces.append(build_story_item_trace(item, disposition="ignored_missing_fingerprint"))
            continue
        dedupe_keys = [
            build_dedupe_key(
                category=MISSION_CATEGORY,
                username=clean_username,
                media_fingerprint=fingerprint,
            )
            for fingerprint in fingerprints
        ]
        if any(key in seen for key in dedupe_keys):
            stats.skipped_seen += 1
            provider_metrics["skipped_seen"] += 1
            stats.item_traces.append(build_story_item_trace(item, disposition="skipped_seen"))
            continue

        now = datetime.now()
        day_folder = output_dir / clean_username / MISSION_CATEGORY / now.strftime("%Y-%m-%d")
        timestamp = now.strftime("%Y-%m-%d_%H-%M-%S-%f")
        ext = guess_extension(media_url, str(item.get("media_type", "")))
        filename = f"{clean_username}_{MISSION_CATEGORY}_{timestamp}{ext}"

        ok = download_file(
            media_url,
            str(day_folder),
            filename,
            timeout_s=download_timeout_s,
            retries=download_retries,
        )
        if ok:
            for key in dedupe_keys:
                seen.add(key)
            stats.downloaded += 1
            provider_metrics["downloaded"] += 1
            stats.item_traces.append(build_story_item_trace(item, disposition="downloaded", filename=filename))
        else:
            stats.failed_downloads += 1
            provider_metrics["failed_downloads"] += 1
            stats.item_traces.append(build_story_item_trace(item, disposition="failed_download", filename=filename))

    save_seen_keys(seen_path, seen)
    stats.finished_at = utc_now_iso()
    return stats


def _build_run_report(
    *,
    run_id: str,
    run_started: str,
    run_finished: str,
    profile_stats: List[ProfileRunStats],
    posts_profile_stats: List[PostsProfileRunStats],
    providers: List[str],
    log_file: Path | str,
    reels_profile_stats: List[ReelsProfileRunStats] | None = None,
    highlights_profile_stats: List[HighlightsProfileRunStats] | None = None,
) -> dict:
    """Assemble the run report dict from aggregated profile stats."""
    total_extracted = sum(item.extracted for item in profile_stats)
    total_downloaded = sum(item.downloaded for item in profile_stats)
    total_skipped = sum(item.skipped_seen for item in profile_stats)
    total_failed = sum(item.failed_downloads for item in profile_stats)
    profile_status_counts = _build_profile_status_counts(profile_stats)

    report = {
        "run_id": run_id,
        "started_at": run_started,
        "finished_at": run_finished,
        "mission_category": MISSION_CATEGORY,
        "profiles": [asdict(item) for item in profile_stats],
        "totals": {
            "profiles": len(profile_stats),
            "extracted": total_extracted,
            "downloaded": total_downloaded,
            "skipped_seen": total_skipped,
            "failed_downloads": total_failed,
            "profile_status_counts": profile_status_counts,
        },
        "providers": providers,
        "log_file": str(log_file),
    }
    if posts_profile_stats:
        report["posts"] = _build_posts_report_block(posts_profile_stats)
    if reels_profile_stats:
        report["reels"] = _build_reels_report_block(reels_profile_stats)
    if highlights_profile_stats:
        report["highlights"] = _build_highlights_report_block(highlights_profile_stats)
    return report


def _build_highlights_report_block(profile_stats: List[HighlightsProfileRunStats]) -> dict:
    return {
        "profiles": [asdict(item) for item in profile_stats],
        "totals": {
            "profiles": len(profile_stats),
            "extracted": sum(item.extracted for item in profile_stats),
            "downloaded_albums": sum(item.downloaded_albums for item in profile_stats),
            "downloaded_media": sum(item.downloaded_media for item in profile_stats),
            "skipped_seen": sum(item.skipped_seen for item in profile_stats),
            "failed_downloads": sum(item.failed_downloads for item in profile_stats),
        },
        "provider_statuses": [item.provider_statuses for item in profile_stats],
    }


def _build_reels_report_block(profile_stats: List[ReelsProfileRunStats]) -> dict:
    return {
        "profiles": [asdict(item) for item in profile_stats],
        "totals": {
            "profiles": len(profile_stats),
            "extracted": sum(item.extracted for item in profile_stats),
            "downloaded_reels": sum(item.downloaded_reels for item in profile_stats),
            "skipped_seen": sum(item.skipped_seen for item in profile_stats),
            "failed_downloads": sum(item.failed_downloads for item in profile_stats),
        },
        "provider_statuses": [item.provider_statuses for item in profile_stats],
    }


def _build_posts_report_block(profile_stats: List[PostsProfileRunStats]) -> dict:
    return {
        "profiles": [asdict(item) for item in profile_stats],
        "totals": {
            "profiles": len(profile_stats),
            "extracted": sum(item.extracted for item in profile_stats),
            "downloaded_posts": sum(item.downloaded_posts for item in profile_stats),
            "downloaded_media": sum(item.downloaded_media for item in profile_stats),
            "skipped_seen": sum(item.skipped_seen for item in profile_stats),
            "skipped_older": sum(item.skipped_older for item in profile_stats),
            "skipped_pinned_older": sum(item.skipped_pinned_older for item in profile_stats),
            "skipped_newer": sum(item.skipped_newer for item in profile_stats),
            "skipped_unknown_date": sum(item.skipped_unknown_date for item in profile_stats),
            "failed_downloads": sum(item.failed_downloads for item in profile_stats),
        },
        "provider_statuses": [item.provider_statuses for item in profile_stats],
    }


def _log_story_profile_stats(stats: ProfileRunStats) -> None:
    LOGGER.info(
        "%s | %s: status=%s extraidos=%s provedores=%s provider_status=%s novos=%s skipped=%s falhas=%s",
        stats.username,
        MISSION_CATEGORY,
        stats.profile_status,
        stats.extracted,
        stats.providers,
        stats.provider_statuses,
        stats.downloaded,
        stats.skipped_seen,
        stats.failed_downloads,
    )


def _log_posts_profile_stats(stats: PostsProfileRunStats) -> None:
    LOGGER.info(
        "%s | %s: status=%s extraidos=%s posts=%s midias=%s skipped=%s falhas=%s provider_status=%s",
        stats.username,
        POSTS_CATEGORY,
        stats.profile_status,
        stats.extracted,
        stats.downloaded_posts,
        stats.downloaded_media,
        stats.skipped_seen,
        stats.failed_downloads,
        stats.provider_statuses,
    )


def main(config_path: str = "config.json") -> int:
    cfg = load_config(config_path)
    ensure_project_dirs(cfg)

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_file = configure_logging(Path(cfg["log_dir"]), run_id)

    configured_categories = cfg["categories"]
    process_stories = MISSION_CATEGORY in configured_categories
    process_posts = _should_process_posts(cfg)
    process_reels = _should_process_reels(cfg)
    process_highlights = _should_process_highlights(cfg)
    story_profiles = _profiles_for_category(cfg, MISSION_CATEGORY) if process_stories else []
    post_profiles = _profiles_for_category(cfg, POSTS_CATEGORY) if process_posts else []
    reel_profiles = _profiles_for_category(cfg, REELS_CATEGORY) if process_reels else []
    highlight_profiles = _profiles_for_category(cfg, HIGHLIGHTS_CATEGORY) if process_highlights else []

    timeout_ms = int(cfg["timeouts"].get("page_load_ms", 30000))
    download_timeout_s = max(5, int(cfg["timeouts"].get("download_ms", 30000) / 1000))
    download_retries = int(cfg["timeouts"].get("download_retries", 4))
    extract_retries = int(cfg["timeouts"].get("extract_retries", 2))

    providers = normalize_provider_preference(cfg.get("provider_preference"))
    output_dir = Path(cfg["output_dir"]).resolve()
    state_dir = Path(cfg["state_dir"]).resolve()

    lock_file = str(cfg["operational"].get("lock_file", ".stories_downloader.lock"))
    lock_stale_minutes = int(cfg["operational"].get("lock_stale_minutes", 180))
    lock_path = state_dir / lock_file

    run_started = utc_now_iso()
    profile_stats: List[ProfileRunStats] = []
    posts_profile_stats: List[PostsProfileRunStats] = []
    reels_profile_stats: List[ReelsProfileRunStats] = []
    highlights_profile_stats: List[HighlightsProfileRunStats] = []
    circuit_threshold = int(cfg["operational"].get("provider_circuit_failure_threshold", 3))
    provider_circuit = ProviderCircuitState(threshold=circuit_threshold, circuit_providers={"instasaved"})

    LOGGER.info("Run iniciado. providers=%s log=%s", providers, log_file)

    try:
        with exclusive_lock(lock_path, lock_stale_minutes):
            for username in story_profiles:
                clean_username = _sanitize_username(username)
                if not clean_username:
                    LOGGER.error("Username invalido no config: %r", username)
                    continue

                stats = _process_profile(
                    username=username,
                    cfg=cfg,
                    providers=providers,
                    state_dir=state_dir,
                    output_dir=output_dir,
                    timeout_ms=timeout_ms,
                    download_timeout_s=download_timeout_s,
                    download_retries=download_retries,
                    extract_retries=extract_retries,
                    provider_circuit=provider_circuit,
                )
                profile_stats.append(stats)
                _log_story_profile_stats(stats)
            for username in post_profiles:
                clean_username = _sanitize_username(username)
                if not clean_username:
                    LOGGER.error("Username invalido no config: %r", username)
                    continue

                post_stats = process_posts_profile(
                    username=username,
                    cfg=cfg,
                    state_dir=state_dir,
                    output_dir=output_dir,
                    timeout_ms=timeout_ms,
                    download_timeout_s=download_timeout_s,
                    download_retries=download_retries,
                    download_file=download_file,
                )
                posts_profile_stats.append(post_stats)
                _log_posts_profile_stats(post_stats)
            for username in reel_profiles:
                clean_username = _sanitize_username(username)
                if not clean_username:
                    LOGGER.error("Username invalido no config: %r", username)
                    continue
                reel_stats = process_reels_profile(
                    username=username,
                    cfg=cfg,
                    state_dir=state_dir,
                    output_dir=output_dir,
                    timeout_ms=timeout_ms,
                    download_timeout_s=download_timeout_s,
                    download_retries=download_retries,
                    download_file=download_file,
                )
                reels_profile_stats.append(reel_stats)
                LOGGER.info(
                    "%s | %s: status=%s extraidos=%s baixados=%s skipped=%s falhas=%s",
                    reel_stats.username,
                    REELS_CATEGORY,
                    reel_stats.profile_status,
                    reel_stats.extracted,
                    reel_stats.downloaded_reels,
                    reel_stats.skipped_seen,
                    reel_stats.failed_downloads,
                )
            for username in highlight_profiles:
                clean_username = _sanitize_username(username)
                if not clean_username:
                    LOGGER.error("Username invalido no config: %r", username)
                    continue
                hl_stats = process_highlights_profile(
                    username=username,
                    cfg=cfg,
                    state_dir=state_dir,
                    output_dir=output_dir,
                    timeout_ms=timeout_ms,
                    download_timeout_s=download_timeout_s,
                    download_retries=download_retries,
                    download_file=download_file,
                )
                highlights_profile_stats.append(hl_stats)
                LOGGER.info(
                    "%s | %s: status=%s extraidos=%s albuns=%s midias=%s skipped=%s falhas=%s",
                    hl_stats.username,
                    HIGHLIGHTS_CATEGORY,
                    hl_stats.profile_status,
                    hl_stats.extracted,
                    hl_stats.downloaded_albums,
                    hl_stats.downloaded_media,
                    hl_stats.skipped_seen,
                    hl_stats.failed_downloads,
                )
    except RuntimeError as exc:
        LOGGER.error("Execucao abortada: %s", exc)
        return 2

    run_finished = utc_now_iso()
    report = _build_run_report(
        run_id=run_id,
        run_started=run_started,
        run_finished=run_finished,
        profile_stats=profile_stats,
        posts_profile_stats=posts_profile_stats,
        reels_profile_stats=reels_profile_stats,
        highlights_profile_stats=highlights_profile_stats,
        providers=providers,
        log_file=log_file,
    )

    total_extracted = report["totals"]["extracted"]
    total_downloaded = report["totals"]["downloaded"]
    total_skipped = report["totals"]["skipped_seen"]
    total_failed = report["totals"]["failed_downloads"]
    posts_totals = report.get("posts", {}).get("totals", {})
    reels_totals = report.get("reels", {}).get("totals", {})
    highlights_totals = report.get("highlights", {}).get("totals", {})
    all_extracted = (
        total_extracted
        + int(posts_totals.get("extracted", 0) or 0)
        + int(reels_totals.get("extracted", 0) or 0)
        + int(highlights_totals.get("extracted", 0) or 0)
    )

    all_downloaded = (
        total_downloaded
        + int(posts_totals.get("downloaded_media", 0) or 0)
        + int(reels_totals.get("downloaded_reels", 0) or 0)
        + int(highlights_totals.get("downloaded_media", 0) or 0)
    )
    all_skipped = (
        total_skipped
        + int(posts_totals.get("skipped_seen", 0) or 0)
        + int(reels_totals.get("skipped_seen", 0) or 0)
        + int(highlights_totals.get("skipped_seen", 0) or 0)
    )
    all_failed = (
        total_failed
        + int(posts_totals.get("failed_downloads", 0) or 0)
        + int(reels_totals.get("failed_downloads", 0) or 0)
        + int(highlights_totals.get("failed_downloads", 0) or 0)
    )

    report_path = write_run_report(Path(cfg["log_dir"]), report)
    if all_extracted == 0 and cfg["profiles"]:
        LOGGER.warning("Nenhuma midia extraida nesta execucao. Verifique provedores/rede.")

    LOGGER.info(
        "Processo finalizado. extraidos=%s novos=%s skipped=%s falhas=%s (stories=%s/%s) report=%s",
        all_extracted,
        all_downloaded,
        all_skipped,
        all_failed,
        total_extracted,
        total_downloaded,
        report_path,
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

