# monitor-instagram - Full Documentation

This document contains detailed technical information, setup, and usage guides for the monitor-instagram project.

## How It Works (Overview)

1. Extracts stories using configured providers (`anonyig`, `storynavigation`, `sssinstagram`, `instasaved`).
2. Optionally extracts recent profile posts via AnonyIG when `posts.enabled=true`.
3. Deduplicates via stable fingerprint + persisted state in `state/*_stories_seen.json` and `state/*_posts_seen.json`.
4. Downloads only new media.
5. Generates log (`runs/logs/stories_run_*.log`) and JSON report (`runs/logs/stories_run_*.json`).
6. Wrapper (`run_stories_job.ps1`) adds retry/backoff, alerts, and optional heartbeat.

## Requirements

- **Windows** + PowerShell (scheduling and operational wrapper)
- Python 3.11+ (recommended)
- Dependencies in `requirements.txt`

> **Note:** The Python runtime (`main.py`, `cli.py`, `status.py`) is cross-platform. The PowerShell wrapper scripts (`run_stories_job.ps1`, `register_stories_task.ps1`) are Windows-only. On Linux/macOS, you can run the Python runtime directly or use cron for scheduling.

### Installation

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
playwright install chromium
```

Or without editable install:

```powershell
pip install -r requirements.txt
playwright install chromium
```

## Local Setup

1. **Runtime config:**

```powershell
Copy-Item .\examples\config.example.json .\config.json
```

Edit `config.json` with the profiles you want to monitor.

**Minimal config** (everything else has sensible defaults):

```json
{
  "$schema": "./examples/config.schema.json",
  "profiles": ["some_username"],
  "categories": ["stories"]
}
```

### Config v2 Preview

The runtime still accepts the legacy shape above, but the recommended shape for future desktop/executable UX is `config.v2`.
It keeps each profile and its download choices in one place:

```json
{
  "version": 2,
  "app": {
    "download_dir": "./downloads",
    "language": "pt-BR"
  },
  "profiles": [
    {"username": "example_user_1", "stories": true, "posts": false},
    {"username": "example_user_2", "stories": false, "posts": true}
  ],
  "schedule": {
    "stories": {"enabled": true, "frequency": "hourly", "interval_hours": 1},
    "posts": {"enabled": true, "frequency": "daily", "times": ["09:00", "21:00"]}
  },
  "posts": {
    "lookback_days": 3,
    "max_items_per_profile": 30
  }
}
```

Migrate an existing config:

```powershell
monitor-instagram config migrate --input config.json --output config.v2.json
```

Use `category_profiles` when each content type should monitor a different profile set:

```json
{
  "profiles": ["fallback_profile"],
  "categories": ["stories", "posts"],
  "category_profiles": {
    "stories": ["example_user_1", "example_user_2"],
    "posts": "all"
  },
  "posts": {
    "enabled": true
  }
}
```

Use `"all"` to monitor every username from top-level `profiles` for that category.
When a category is missing from `category_profiles`, the top-level `profiles` list is also used as fallback.

> **Tip:** The `$schema` property enables auto-complete and validation in VS Code and other editors. See `examples/config.example.json` for a full example with all options.

Key alert settings:

- `alerts.language`: `pt-BR` (default) or `en-US`
- `alerts.include_debug`: adds `reason/severity` to messages when `true`
- `alerts.quiet_hours`: silences non-critical severities during configured window
- `alerts.channels.telegram.min_severity`: minimum severity for Telegram (default `warning`)
- `alerts.channels.smtp.min_severity`: minimum severity for SMTP (default `critical`)
- `alerts.events.new_stories.enabled`: when `true`, sends an `info` alert per run that downloads new stories (details list profiles if `include_profiles=true`; threshold via `min_downloaded`)
- `observability.daily_digest.catchup_days`: resend missed daily digests for up to N previous days if the host was offline at the scheduled hour (default `2`)

Key observability settings:

- `observability.daily_digest`: daily summary
- `observability.weekly_digest`: weekly summary (trends + disk usage)

### Posts MVP

Posts are opt-in and currently use only AnonyIG. Enable them with a recurring lookback window:

```json
{
  "categories": ["stories", "posts"],
  "posts": {
    "enabled": true,
    "lookback_days": 3,
    "since": null,
    "until": null,
    "max_pages": 1,
    "max_items_per_profile": 30,
    "download_unknown_date": false
  }
}
```

Backfill with `since`/`until` is intentionally blocked in the MVP. Posts are saved under `downloads/<username>/posts/<YYYY-MM-DD>/` with one metadata file named `<username>_posts_<post_id>.json`.

Frequency is controlled by the scheduler, not by `config.json`. To use different frequencies for stories and posts, create two config files and register two scheduled tasks with different `-TaskName`, `-WrapperArgs`, and interval settings.

Example:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\register_stories_task.ps1 -TaskName MonitorInstagramStories -Schedule Hourly -HourlyIntervalHours 1 -WrapperArgs @("-ConfigPath","config.stories.json") -Force
powershell -ExecutionPolicy Bypass -File .\scripts\windows\register_stories_task.ps1 -TaskName MonitorInstagramPosts -Schedule TwiceDaily -AtTimes 09:00,21:00 -WrapperArgs @("-ConfigPath","config.posts.json") -Force
```

2. **Optional variables (`.env`):**

```powershell
Copy-Item .\examples\.env.example .\.env
```

Fill in only what you use:

- Heartbeat: `HEARTBEAT_URL` (+ `HEARTBEAT_SEND_START` optional)
- Telegram: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
- SMTP: `SMTP_HOST`, `SMTP_FROM`, `SMTP_TO`, etc.

## Usage

Direct Python execution:

```powershell
python instagram_downloader.py
```

Via wrapper (recommended for operations):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\run_stories_job.ps1
```

Run without showing a console window (background; logs still go to `runs/job_logs`):

```powershell
wscript .\scripts\windows\run_stories_job_silent.vbs
```

Continuous loop (optional "ghosting" mode, runs repeatedly):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\run_stories_job_loop.ps1 -IntervalSeconds 1800 -WrapperArgs @("-EnvFile",".env")
```

Quick status check (no need to open logs):

```powershell
python -m monitor_instagram status
python -m monitor_instagram status --json
```

### Key Parameters (`run_stories_job.ps1`)

| Parameter | Default | Description |
|-----------|---------|-------------|
| `-MaxAttempts` | `3` | Retry attempts for the Python run |
| `-BackoffSeconds` | `30,90` | Backoff between attempts |
| `-ZeroExtractedConsecutiveAlertThreshold` | `3` | Alert after N consecutive runs with `extracted=0` |
| `-MinFreeBytes` | `2GB` | Guard rail: aborts early with alert `DISCO_QUASE_CHEIO` if free space is below this |

## Scheduling (Task Scheduler)

Scheduled tasks created by the wrapper use `-WindowStyle Hidden`, so runs do not pop a console window when they fire.

Register task 2x/day (default: 10:00 and 22:00) + logon:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\register_stories_task.ps1 -Force
```

Register hourly task (e.g. every 1h) + logon:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\register_stories_task.ps1 -Schedule Hourly -HourlyIntervalHours 1 -Force
```

Register without logon trigger:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\register_stories_task.ps1 -AddLogonTrigger:$false -Force
```

### Key Parameters (`register_stories_task.ps1`)

| Parameter | Default | Description |
|-----------|---------|-------------|
| `-TaskName` | `MonitorInstagramStories` | Task name in Windows |
| `-Schedule` | `TwiceDaily` | `TwiceDaily` or `Hourly` |
| `-AtTimes` | `10:00,22:00` | Times for `TwiceDaily` |
| `-HourlyIntervalHours` | `1` | Interval (1-23) for `Hourly` |
| `-AddLogonTrigger` | `$true` | Run at logon |
| `-WakeToRun` | off | Wake computer to run |
| `-Force` | off | Overwrite existing task |

## Observability & Status

### Per-run report

File: `runs/logs/stories_run_YYYYMMDD_HHMMSS.json`

Includes totals (`extracted`, `downloaded`, `skipped_seen`, `failed_downloads`), `profile_status_counts`, and per-profile details with `provider_statuses`.

When posts are enabled, the same report includes a `posts` block with `downloaded_posts`, `downloaded_media`, post-specific skip counters, failures, and provider statuses.

### Provider status values

`ok` · `no_stories` · `not_found` · `timeout` · `blocked` · `provider_error` · `unknown`

### Profile status values

`ok` · `no_stories` · `not_found_confirmed` · `provider_issue` · `inconclusive` · `unknown`

## Operational Alerts (Wrapper)

`run_stories_job.ps1` aggregates alerts per run and sends a single message (Telegram/SMTP).

Monitored events:

| Event | Trigger | Severity |
|-------|---------|----------|
| `FALHA_EXECUCAO` | exit code ≠ 0 | critical |
| `RELATORIO_AUSENTE` | Missing report file | critical |
| `RELATORIO_INVALIDO` | Unreadable report | critical |
| `DOWNLOADS_COM_FALHA` | `failed_downloads > 0` | warning |
| `PROFILE_STATUS_CRITICO` | `not_found_confirmed` or `provider_issue` | warning |
| `ZERO_EXTRACTED_CONSECUTIVO` | Streak hit threshold | warning |

Delivery policies:

- `quiet_hours` to suppress configured severities during a time window
- Per-channel filter via `alerts.channels.<channel>.min_severity`

Digests:

- `daily_digest`: daily summary with per-profile ranking
- `weekly_digest`: weekly trend with new/failed counts and disk usage

## Troubleshooting

### 1) Many `502` on download

- The runtime already applies retry/backoff on downloads.
- The wrapper also retries the full execution.
- Check the job log: `runs/job_logs/stories_job_YYYYMMDD.log`
- If recurring, keep provider fallback active in `provider_preference`.

### 2) `extracted=0` with visible stories

- Check `profile_status` and `provider_statuses` in the run JSON.
- Quick interpretation:
  - `no_stories`: providers saw no stories
  - `provider_issue`: technical failure on all providers
  - `not_found_confirmed`: username likely incorrect/nonexistent
  - `inconclusive`: mixed results

### 3) Orphan lock

- The wrapper auto-cleans orphan locks before execution.
- Default lock file: `state/.stories_downloader.lock`

### 4) Job retries

- Wrapper defaults: `MaxAttempts=3`, `BackoffSeconds=30,90`
- Custom example:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\run_stories_job.ps1 -MaxAttempts 4 -BackoffSeconds 20,60,120
```

## Project Structure

| File/Directory | Purpose |
|----------------|---------|
| `main.py` | Runtime orchestration |
| `posts_runtime.py` | Posts extraction/download/metadata flow |
| `cli.py` | CLI entry point (`run`, `status`) |
| `status.py` | Operational health snapshot |
| `alerts.py` | Alert decision rules (severity, quiet hours, i18n) |
| `config_runtime.py` | Config loading and validation |
| `extractors/` | Providers + normalization |
| `download.py` | Download/retry/validation |
| `state_store.py` | Seen state + lock |
| `reporting.py` | Logs and reports |
| `scripts/windows/` | PowerShell operational scripts |
| `docs/ARCHITECTURE.md` | Internal design decisions and changelog |

## Development

Run tests:

```powershell
python -m pytest -q
```

Provider smoke tests are opt-in:

- `RUN_SMOKE=1` (anonyig)
- `RUN_SMOKE_INSTASAVED=1` (instasaved)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, testing, and contribution guidelines.

## Versioning Safety

Local/sensitive files must not be committed:

- `config.json`
- `.env`
- `downloads/`, `runs/`, `state/`

Use `examples/config.example.json` and `examples/.env.example` as templates.
