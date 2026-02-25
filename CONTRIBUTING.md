# Contributing to monitor-instagram

Thank you for considering contributing! This document explains how to set up your development environment and submit changes.

## Development Setup

1. **Clone the repository:**

```bash
git clone https://github.com/devlucascardoso/monitor-instagram.git
cd monitor-instagram
```

2. **Create a virtual environment and install dependencies:**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
playwright install chromium
```

3. **Create local config:**

```powershell
Copy-Item .\config.example.json .\config.json
Copy-Item .\.env.example .\.env
```

## Running Tests

```powershell
python -m pytest -q
```

Provider smoke tests (require network):

```powershell
$env:RUN_SMOKE = "1"
python -m pytest tests/test_smoke_anonyig.py -v

$env:RUN_SMOKE_INSTASAVED = "1"
python -m pytest tests/test_smoke_instasaved.py -v
```

## Commit Convention

This project follows [Conventional Commits](https://www.conventionalcommits.org/):

| Prefix | Use |
|--------|-----|
| `feat:` | New feature |
| `fix:` | Bug fix |
| `refactor:` | Code restructuring (no behavior change) |
| `docs:` | Documentation only |
| `test:` | Adding or fixing tests |
| `chore:` | Maintenance (deps, CI, etc.) |

Example:

```
feat: add weekly digest output to CLI status
fix: handle BOM in config.json loading
```

## Opening Issues

- **Bug reports:** Include the command you ran, expected vs actual behavior, and relevant log snippets from `runs/job_logs/` or `runs/logs/`.
- **Feature requests:** Describe the use case and how you'd expect it to work.

## Pull Requests

1. Fork the repository and create a feature branch from `main`.
2. Make your changes with clear commit messages.
3. Ensure all tests pass (`python -m pytest -q`).
4. Submit the PR with a description of what changed and why.

## Project Structure

See the [README](README.md#project-structure) for an overview of key files and their purposes. Internal design decisions are documented in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
