from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Tuple

from config_runtime import (
    ALLOWED_STORY_PROVIDERS,
    MISSION_CATEGORY,
    ensure_project_dirs,
    load_config,
    normalize_provider_preference,
)
from download import download_file, guess_extension
from extractors.anonyig import extract_items_anonyig_playwright
from extractors.common import _build_candidate_fingerprints, _dedupe_items, _sanitize_username, build_dedupe_key
from extractors.instasaved import extract_items_instasaved_stories_api
from reporting import LOGGER, ProfileRunStats, configure_logging, utc_now_iso, write_run_report
from state_store import exclusive_lock, load_seen_keys, save_seen_keys


def extract_story_items(*, username: str, headless: bool, timeout_ms: int, providers: List[str], extract_retries: int) -> Tuple[List[dict], Dict[str, int], List[str]]:
    clean_username = _sanitize_username(username)
    timeout_s = max(5, int(timeout_ms / 1000))

    all_items: List[dict] = []
    provider_counts: Dict[str, int] = {}
    extractor_errors: List[str] = []

    for provider in providers:
        if provider == "instasaved":
            items, error = extract_items_instasaved_stories_api(
                username=clean_username,
                timeout_s=timeout_s,
                retries=max(1, int(extract_retries)),
            )
            provider_counts[provider] = len(items)
            if error:
                extractor_errors.append(error)
            all_items.extend(items)
            continue

        if provider == "anonyig":
            try:
                items = extract_items_anonyig_playwright(
                    username=clean_username,
                    category=MISSION_CATEGORY,
                    headless=headless,
                    timeout_ms=timeout_ms,
                )
                provider_counts[provider] = len(items)
                all_items.extend(items)
            except Exception as exc:
                provider_counts[provider] = 0
                extractor_errors.append(f"anonyig error: {exc}")

    return _dedupe_items(all_items), provider_counts, extractor_errors


def main() -> int:
    cfg = load_config("config.json")
    ensure_project_dirs(cfg)

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_file = configure_logging(Path(cfg["log_dir"]), run_id)

    configured_categories = cfg["categories"]
    categories = [MISSION_CATEGORY]
    if configured_categories != categories:
        LOGGER.warning("Modo missao principal ativo: somente '%s' sera processado.", MISSION_CATEGORY)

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

    LOGGER.info("Run iniciado. providers=%s log=%s", providers, log_file)

    try:
        with exclusive_lock(lock_path, lock_stale_minutes):
            for username in cfg["profiles"]:
                clean_username = _sanitize_username(username)
                if not clean_username:
                    LOGGER.error("Username invalido no config: %r", username)
                    continue

                stats = ProfileRunStats(username=clean_username, started_at=utc_now_iso())
                seen_path = state_dir / f"{clean_username}_{MISSION_CATEGORY}_seen.json"
                seen = load_seen_keys(seen_path)

                extracted_items, provider_counts, extractor_errors = extract_story_items(
                    username=clean_username,
                    headless=bool(cfg.get("headless", True)),
                    timeout_ms=timeout_ms,
                    providers=providers,
                    extract_retries=extract_retries,
                )

                stats.providers = provider_counts
                stats.extractor_errors = extractor_errors
                stats.extracted = len(extracted_items)
                stats.provider_outcomes = {}

                for item in extracted_items:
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
                        continue

                    fingerprints = _build_candidate_fingerprints(item, media_url)
                    if not fingerprints:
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
                    else:
                        stats.failed_downloads += 1
                        provider_metrics["failed_downloads"] += 1

                save_seen_keys(seen_path, seen)
                stats.finished_at = utc_now_iso()
                profile_stats.append(stats)

                LOGGER.info(
                    "%s | %s: extraidos=%s provedores=%s novos=%s skipped=%s falhas=%s",
                    clean_username,
                    MISSION_CATEGORY,
                    stats.extracted,
                    stats.providers,
                    stats.downloaded,
                    stats.skipped_seen,
                    stats.failed_downloads,
                )
    except RuntimeError as exc:
        LOGGER.error("Execucao abortada: %s", exc)
        return 2

    total_extracted = sum(item.extracted for item in profile_stats)
    total_downloaded = sum(item.downloaded for item in profile_stats)
    total_skipped = sum(item.skipped_seen for item in profile_stats)
    total_failed = sum(item.failed_downloads for item in profile_stats)

    run_finished = utc_now_iso()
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
        },
        "providers": providers,
        "log_file": str(log_file),
    }

    report_path = write_run_report(Path(cfg["log_dir"]), report)
    if total_extracted == 0 and cfg["profiles"]:
        LOGGER.warning("Nenhuma midia extraida nesta execucao. Verifique provedores/rede.")

    LOGGER.info(
        "Processo finalizado. extraidos=%s novos=%s skipped=%s falhas=%s report=%s",
        total_extracted,
        total_downloaded,
        total_skipped,
        total_failed,
        report_path,
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
