# ✨Never Miss Instagram Stories Again!

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![Cross-platform Runtime](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-green.svg)](https://github.com/devlucascardoso/monitor-instagram)

> 🇧🇷 [Leia em Português](README.pt-BR.md)

**Never miss another story from your favorite influencer.** Automate anonymous and secure downloads directly to your computer — with deduplication, retries, reports, and optional Telegram/SMTP alerts.

⚠️ **Important Warning:** This tool uses third-party services (anonyig, storynavigation, sssinstagram, instasaved) that are not official Instagram APIs. Use at your own risk. It may violate Instagram's Terms of Service. We are not responsible for any account bans or issues. Proceed with caution!

✅ **Privacy & local-first:** No Instagram login required (anonymous download via third-party providers). We do not store personal data or credentials. Everything runs locally and downloaded media stays on your machine. **Public profiles only** (for now).

![Monitor Instagram Local Web UI](docs/assets/ui-home.png)

## Quick Start 🚀

### 1. Install

You need Python 3.11+ and PowerShell (Windows) or cron (Linux/macOS).

```bash
# Create virtual environment
git clone https://github.com/devlucascardoso/monitor-instagram.git
cd monitor-instagram
python -m venv .venv
source .venv/bin/activate  # On Windows: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
playwright install chromium
```

### 2. Configure

Copy and edit the config file:

```bash
cp examples/config.example.json config.json
# Edit config.json: add your favorite profiles in "profiles": ["username1", "username2"]
```

Example profiles:

```json
{
  "profiles": ["cristiano", "leomessi", "neymarjr", "k.mbappe"],
  "categories": ["stories"]
}
```

Optional recent posts MVP:

```json
{
  "profiles": ["fallback_profile"],
  "categories": ["stories", "posts"],
  "category_profiles": {
    "stories": ["cristiano", "leomessi"],
    "posts": "all"
  },
  "posts": {
    "enabled": true,
    "lookback_days": 3,
    "max_pages": 1,
    "max_items_per_profile": 30
  }
}
```

Recommended future-friendly config shape:

```json
{
  "version": 2,
  "profiles": [
    {"username": "cristiano", "stories": true, "posts": true},
    {"username": "leomessi", "stories": true, "posts": false}
  ],
  "posts": {
    "lookback_days": 3,
    "max_items_per_profile": 30
  }
}
```

Migrate an existing config with:

```bash
monitor-instagram config migrate --input config.json --output config.v2.json
```

Optional: Set up alerts (Telegram, email) in `.env` file:

Frequency is controlled by the scheduler. For different story/post frequencies, use separate config files and pass them with `-WrapperArgs @("-ConfigPath","config.posts.json")` when registering each Windows task.

```bash
cp examples/.env.example .env
# Fill in your tokens/emails
```

### 3. Run

Run once:

```bash
python -m monitor_instagram.cli run --config config.json
```

Or schedule automatically:

```bash
# Windows PowerShell
powershell -ExecutionPolicy Bypass -File .\run_stories_job.ps1

# Linux/macOS: Use cron or run directly
python -m monitor_instagram.cli run --config config.json
```

## Features ✨

- **Stories, Posts, Reels & Highlights**: Multi-provider fallback (`storynavigation`, `sssinstagram`, `anonyig`, `instasaved`) with isolated per-category state and JSON metadata.
- **Local Control Panel UI**: 3-tab web panel (`scripts/curar_midia.py`) with **Library** (Split-View curation), **Diagnostics** (provider availability & recent errors), and **Profiles / Config v2** editor.
- **Health & Provider Status**: `monitor-instagram status` shows latest `stories`, `posts`, `reels`, and `highlights` counts plus provider availability percentages.
- 📥 **Automatic Downloads**: Grabs new stories instantly.
- 🔄 **Deduplication**: No duplicates, ever.
- 📊 **Reports & Logs**: Detailed run summaries.
- 🔔 **Notifications**: Telegram/SMTP alerts.
- 🛡️ **Retries & Locks**: Handles failures gracefully.
- 📅 **Scheduling**: Set it and forget it.
- 🌐 **Cross-Platform**: Works on Windows, Linux, macOS.

## Popular setups (examples) ⚡

### 1) "Always on" loop (download ASAP)

Runs forever and checks every 60 seconds (use a larger interval if you want to be gentle):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\run_stories_job_loop.ps1 -IntervalSeconds 60 -WrapperArgs @("-EnvFile",".env")
```

### 2) Run every hour (simple and reliable)

Use Windows Task Scheduler (recommended) or run manually:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\register_stories_task.ps1 -Schedule Hourly -HourlyIntervalHours 1 -Force
```

### 3) Telegram alerts

Copy `.env` and fill Telegram variables. You can also enable **individual alerts for each new story successfully downloaded** (recommended if you run in a loop / near real-time).

```bash
cp examples/.env.example .env
```

### 4) Local Control Panel UI (1-Click Launch)

Open the friendly local web UI (Home with profile rings, Profile page, Triage Split-View, Profiles/Config v2 editor, and Diagnostics):

```bash
# Windows (1-click, sets up .venv on first run):
.\start.bat

# Linux / macOS:
./start.sh

# Or via CLI directly:
monitor-instagram ui
# Optional: --port 8765 --no-browser
```

## Advanced Docs 📖

For detailed setup, troubleshooting, and full configuration options, check [docs/DOCS.md](docs/DOCS.md).

## Contributing 🤝

See [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) for development setup and guidelines.

## License 📄

[MIT](LICENSE)
