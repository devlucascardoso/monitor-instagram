# monitor-instagram (stories-only) 🖼️📱🔥 Never Miss Instagram Stories Again! 🔥📱🖼️

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)
[![Cross-platform Runtime](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-green.svg)](https://github.com/devlucascardoso/monitor-instagram)

> 🇧🇷 [Leia em Português](README.pt-BR.md)

**Automate your Instagram stories monitoring!** This tool downloads stories from your favorite profiles automatically, with deduplication, retries, and notifications. Never miss a story again!

⚠️ **Important Warning:** This tool uses third-party services (instasaved, anonyig) that are not official Instagram APIs. Use at your own risk. It may violate Instagram's Terms of Service. We are not responsible for any account bans or issues. Proceed with caution!

## Quick Start 🚀

### 1. Install

You need Python 3.12+ and PowerShell (Windows) or cron (Linux/macOS).

```bash
# Create virtual environment
git clone https://github.com/your-repo/monitor-instagram.git
cd monitor-instagram
python -m venv .venv
source .venv/bin/activate  # On Windows: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
playwright install chromium
```

### 2. Configure

Copy and edit the config file:

```bash
cp config.example.json config.json
# Edit config.json: add your favorite profiles in "profiles": ["username1", "username2"]
```

Optional: Set up alerts (Telegram, email) in `.env` file:

```bash
cp .env.example .env
# Fill in your tokens/emails
```

### 3. Run

Run once:

```bash
python instagram_downloader.py
```

Or schedule automatically:

```bash
# Windows PowerShell
powershell -ExecutionPolicy Bypass -File .\run_stories_job.ps1

# Linux/macOS: Use cron or run directly
python instagram_downloader.py
```

## Features ✨

- 📥 **Automatic Downloads**: Grabs new stories instantly.
- 🔄 **Deduplication**: No duplicates, ever.
- 📊 **Reports & Logs**: Detailed run summaries.
- 🔔 **Notifications**: Telegram/SMTP alerts.
- 🛡️ **Retries & Locks**: Handles failures gracefully.
- 📅 **Scheduling**: Set it and forget it.
- 🌐 **Cross-Platform**: Works on Windows, Linux, macOS.

## Advanced Docs 📖

For detailed setup, troubleshooting, and full configuration options, check [DOCS.md](DOCS.md).

## Contributing 🤝

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and guidelines.

## License 📄

[MIT](LICENSE)
