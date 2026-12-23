# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Conventional Commits](https://www.conventionalcommits.org/).

## [Unreleased]

## [0.3.1] - 2026-12-22

### Fixed
- Live progress handler now survives `configure_logging()` and non-preserved log `FileHandler`s are closed on run completion (prevents Windows `WinError 32` file locks).
- Windows `TwiceDaily` scheduling via UI now splits comma-separated `-AtTimes` properly.
- Replaced fixed `.single_run_config.tmp.json` with `tempfile.mkstemp` to prevent race conditions during concurrent requests.
- Home profile rings keep avatars and counts when filtering by category (e.g., `Reels`).
- POSIX `cron` line generation now emits one line per schedule when minutes differ and quotes directories containing spaces with `shlex.quote`.
- Extracted UI runner, scheduling, and config validation into `curation_jobs.py` and guarded `CurationStore` (`_cache`, `_history`, `_caption_cache`) with `threading.RLock`.
- Preserved `category_profiles`-only usernames during v1→v2 migration and respected empty category lists so profiles can be paused cleanly.
- Unified `build_single_profile_config` via v1→v2 migration to prevent leaking unintended categories on single-profile v1 runs.
- Resolved relative `output_dir`, `state_dir`, and `log_dir` against `config_path.parent` in `load_config()`.
- Added `Enter` key submission to onboarding (`#onb-username`) and config (`#cfg-new-username`) inputs.

## [0.3.0] - 2026-12-22

### Added
- Consumer-friendly local Web UI (`monitor-instagram ui`): Home (`Novidades`) with profile rings, automatic thumbnails, first-run onboarding card, and 4-column visual grid.
- Profile page view with inline category toggles (`Stories`, `Posts`, `Reels`, `Destaques`) and one-click `Atualizar @perfil` background collection.
- Background collector runner (`POST /api/run`, `GET /api/run-status`) with live log progress, anti-double-click lock, single-profile runs, and CSRF protection.
- Automatic scheduling panel (`POST /api/schedule`) supporting Windows Task Scheduler registration and POSIX cron output.
- Light/dark theme toggle persisted in `localStorage`, plus 1-click launchers (`start.bat` and `start.sh`).
- Demo screenshot in `docs/assets/ui-home.png` embedded in READMEs.

## [0.2.0] - 2026-12-22

### Added
- `reels` category MVP (`reels.py`, `reels_runtime.py`) with multi-provider fallback (`storynavigation`, `sssinstagram`, `anonyig`), `lookback_days` filtering, isolated state (`state/*_reels_seen.json`), and per-reel JSON metadata.
- `highlights` category MVP (`highlights.py`, `highlights_runtime.py`) with multi-provider fallback (`storynavigation`, `sssinstagram`, `anonyig`), album-grouped storage, Windows NTFS-safe filenames, and `highlight_metadata.json`.
- Local web control panel (`scripts/curar_midia.py`) expanded with **Diagnostics** (health, provider availability bars, recent errors) and **Profiles / Config v2** (add/remove profiles, Stories/Posts/Reels/Highlights toggles, backup to `config.json.bak`, atomic writes).
- `monitor-instagram status` now shows `posts`, `reels`, and `highlights` summaries alongside per-provider availability percentages aggregated from recent run reports.
- Reels caption loading in `CurationStore` (`read_caption`) using stem-first metadata resolution.
- Shared batch/media helpers (`ensure_batch_free_space`, `has_complete_media_file`, `remove_incomplete_media_file`, `classify_provider_error`) extracted to `download.py`.

### Fixed
- Path traversal protection via `is_valid_instagram_username()` across `config_runtime.py`, `curation_server.py`, and `_sanitize_username()`.
- Deterministic `(st_mtime, name)` tie-breaking when sorting `stories_run_*.json` reports in `status.py`.
- Relative config paths (`output_dir`, `state_dir`, `log_dir`, `daily_dir`) resolved against `config_path.parent` in `status.py`.
- Guarded `saveConfig()` in `curation_ui.html` against overwriting `config.json` before load completes.
- Consolidated multi-category totals (`all_extracted`, `all_downloaded`, `all_skipped`, `all_failed`) in `main.py` final log and multi-category failure checks in `status.py` health indicator.
- `docs/ARCHITECTURE.md` updated for multi-provider fallback, circuit breaker, `posts`/`reels`/`highlights`, config v2, and local control panel.

## [0.1.0] - 2026-12-21

### Added
- Public open-source release under MIT License (`SECURITY.md`, GitHub Issue/PR templates, `.gitattributes`).
- Multi-provider stories fallback (`anonyig` v2, `storynavigation`, `sssinstagram`, `instasaved`) with circuit breaker and redacted diagnostics.
- Parallel `posts` MVP pipeline (`posts.py`, `posts_runtime.py`) with `lookback_days`, per-post JSON metadata, and isolated state.
- User-friendly `config v2` format (`config_v2.py`) and `monitor-instagram config migrate` CLI command.
- Local Split-View media curation UI (`scripts/curar_midia.py`, `curation_server.py`, `curation_store.py`, `curation_ui.html`) with same-origin CSRF protection.
- CI matrix testing Python 3.11 and 3.12 on Ubuntu and Windows with Node 24 actions and coverage gate.
- `CONTRIBUTING.md` with development setup and guidelines.
- `CHANGELOG.md` following Keep a Changelog format.
- English `README.md` (Portuguese version preserved as `README.pt-BR.md`).
- `pyproject.toml` making the project installable via `pip install -e .`.
- `cli.py` — dedicated CLI module with `run` and `status` commands.
- `status.py` — operational health snapshot and rendering.
- `alerts.py` — alert decision rules in Python (severity, quiet hours, channel filtering, i18n templates).
- `__main__.py` — enables `python -m instagram_downloader`.
- `scripts/windows/common.ps1` — shared PowerShell helpers extracted from `run_stories_job.ps1`.
- `config.schema.json` — JSON Schema for config validation and editor auto-complete.
- `docs/ARCHITECTURE.md` — internal design decisions (moved from `NOTES.md`).
- `docs/telegram-setup.md` — step-by-step Telegram bot setup guide.
- `tests/test_config_deep_merge.py` — tests for partial config merging.
- `tests/test_alerts.py` — tests for alert decision logic.
- CLI `--version` flag (`monitor-instagram --version`).
- CLI `alert-preview` command — preview all alert templates.
- CLI `test-notify` command — send test notification via Telegram/SMTP.
- CLI `digest` command — view last daily digest locally.
- `-DryRun` flag for `run_stories_job.ps1` — simulate execution without running Python.
- Local digest save to `state/last_daily_digest.txt` for offline viewing.
- Weekly digest with trend analysis and disk usage.
- Daily digest with per-profile ranking and emojis.
- CLI `status` command with `--json` output and visual dashboard.
- Quiet hours for non-critical alert suppression.
- Per-channel severity filter (`alerts.channels.<channel>.min_severity`).
- Aggregated alerts (one message per run).
- i18n support (`pt-BR`/`en-US`) for alert messages.
- Profile and provider status classification in run reports.
- Cross-provider deduplication (instasaved + anonyig).
- Lock file management with orphan lock cleanup.

### Changed
- `instagram_downloader.py` slimmed to backward-compatible facade (~110 lines, was ~296).
- `config_runtime.py` now uses deep merge for defaults (fixes partial config sub-object bug).
- `main.py` refactored: `_process_profile()` and `_build_run_report()` extracted.
- `run_stories_job.ps1` reduced by ~170 lines (helpers moved to `common.ps1`).
- `requirements.txt` now contains only runtime deps (dev deps in `pyproject.toml`).
- `NOTES.md` moved to `docs/ARCHITECTURE.md`.
- `pytest.ini` removed (config migrated to `pyproject.toml`).
- Root PowerShell wrappers documented as backward-compatibility shims.
- `status` output redesigned with emojis, health indicator, and visual separators.
- CLI requires explicit subcommand (no silent default to `run`).
- README updated with Windows-only note and cross-platform guidance.

### Fixed
- BOM (byte order mark) removed from `README.md`.
- Partial config objects (e.g. `"alerts": {"language": "en-US"}`) now correctly inherit all nested defaults.
