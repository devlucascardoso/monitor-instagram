# monitor-instagram (stories-only)

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

> 🇧🇷 [Leia em Português](README.pt-BR.md)

Automation focused on **never missing stories** from selected Instagram profiles, with deduplication, retry, execution lock, reports, and Windows scheduling.

## Current Scope

- Active mission: `stories` only.
- `posts/reels/highlights` workflows are isolated and disabled.
- Retention policy: **append-only** (`downloads` + `seen`).
  - Does not automatically delete local stories.
  - Does not sync deletions with Instagram.

## How It Works (Overview)

1. Extracts stories using configured providers (`instasaved`, `anonyig`).
2. Deduplicates via stable fingerprint + persisted state in `state/*_stories_seen.json`.
3. Downloads only new media.
4. Generates log (`runs/logs/stories_run_*.log`) and JSON report (`runs/logs/stories_run_*.json`).
5. Wrapper (`run_stories_job.ps1`) adds retry/backoff, alerts, and optional heartbeat.

## Requirements

- **Windows** + PowerShell (scheduling and operational wrapper)
- Python 3.12+ (recommended)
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
Copy-Item .\config.example.json .\config.json
```

Edit `config.json` with the profiles you want to monitor.

**Minimal config** (everything else has sensible defaults):

```json
{
  "$schema": "./config.schema.json",
  "profiles": ["some_username"],
  "categories": ["stories"]
}
```

> **Tip:** The `$schema` property enables auto-complete and validation in VS Code and other editors. See `config.example.json` for a full example with all options.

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

2. **Optional variables (`.env`):**

```powershell
Copy-Item .\.env.example .\.env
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
powershell -ExecutionPolicy Bypass -File .\run_stories_job.ps1
```

Run without showing a console window (background; logs still go to `runs/job_logs`):

```powershell
wscript .\run_stories_job_silent.vbs
```

Continuous loop (optional “ghosting” mode, runs repeatedly):

```powershell
powershell -ExecutionPolicy Bypass -File .\run_stories_job_loop.ps1 -IntervalSeconds 1800 -WrapperArgs @("-EnvFile",".env")
```

Quick status check (no need to open logs):

```powershell
python -m instagram_downloader status
python -m instagram_downloader status --json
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
powershell -ExecutionPolicy Bypass -File .\register_stories_task.ps1 -Force
```

Register hourly task (e.g. every 1h) + logon:

```powershell
powershell -ExecutionPolicy Bypass -File .\register_stories_task.ps1 -Schedule Hourly -HourlyIntervalHours 1 -Force
```

Register without logon trigger:

```powershell
powershell -ExecutionPolicy Bypass -File .\register_stories_task.ps1 -AddLogonTrigger:$false -Force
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
powershell -ExecutionPolicy Bypass -File .\run_stories_job.ps1 -MaxAttempts 4 -BackoffSeconds 20,60,120
```

## Project Structure

| File/Directory | Purpose |
|----------------|---------|
| `main.py` | Stories runtime orchestration |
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

Use `config.example.json` and `.env.example` as templates.

## License

[MIT](LICENSE)
