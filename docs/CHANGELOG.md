# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Conventional Commits](https://www.conventionalcommits.org/).

## [Unreleased]

### Added
- `status` snapshot and CLI output now include the `posts` block from the latest run report.
- `status` snapshot and CLI output now include per-provider availability/error summary aggregated from recent `stories_run_*.json` reports.

### Changed
- `docs/ARCHITECTURE.md` updated to reflect multi-provider fallback, circuit breaker, parallel `posts` pipeline, config v2, and local curation UI.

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
