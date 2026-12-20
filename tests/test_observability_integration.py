import json
import os
import shutil
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures" / "stories_runs"


def _write_fake_python(project_dir: Path) -> Path:
    if os.name == "nt":
        fake_python = project_dir / "fake_python.cmd"
        fake_python.write_text("@echo off\r\nexit /b 0\r\n", encoding="utf-8")
        return fake_python

    fake_python = project_dir / "fake_python.py"
    fake_python.write_text("#!/usr/bin/env python3\nimport sys\nsys.exit(0)\n", encoding="utf-8")
    fake_python.chmod(0o755)
    return fake_python


def _write_config(project_dir: Path, observability: dict, alerts: dict | None = None) -> None:
    alerts_cfg = alerts or {
        "language": "pt-BR",
        "include_debug": False,
        "quiet_hours": {
            "enabled": False,
            "start_hour": 23,
            "end_hour": 7,
            "silence_severities": ["warning", "info"],
        },
        "channels": {
            "telegram": {"min_severity": "warning"},
            "smtp": {"min_severity": "critical"},
        },
    }
    cfg = {
        "profiles": ["example_profile"],
        "output_dir": "./downloads",
        "state_dir": "./state",
        "log_dir": "./runs/logs",
        "categories": ["stories"],
        "provider_preference": ["instasaved", "anonyig"],
        "headless": True,
        "timeouts": {
            "page_load_ms": 30000,
            "download_ms": 30000,
            "download_retries": 4,
            "extract_retries": 2,
        },
        "operational": {
            "lock_file": ".stories_downloader.lock",
            "lock_stale_minutes": 180,
        },
        "observability": observability,
        "alerts": alerts_cfg,
    }
    (project_dir / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def _prepare_project(tmp_path: Path, observability: dict, alerts: dict | None = None) -> tuple[Path, Path]:
    project_dir = tmp_path / "proj"
    (project_dir / "runs" / "logs").mkdir(parents=True, exist_ok=True)
    (project_dir / "runs" / "job_logs").mkdir(parents=True, exist_ok=True)
    (project_dir / "state").mkdir(parents=True, exist_ok=True)
    (project_dir / "downloads").mkdir(parents=True, exist_ok=True)
    (project_dir / "scripts" / "windows").mkdir(parents=True, exist_ok=True)

    # The wrapper entrypoint is a root-level shim that delegates into scripts/windows/.
    shutil.copy2(REPO_ROOT / "run_stories_job.ps1", project_dir / "run_stories_job.ps1")
    shutil.copy2(REPO_ROOT / "scripts" / "windows" / "observability.ps1", project_dir / "observability.ps1")
    shutil.copy2(REPO_ROOT / "scripts" / "windows" / "run_stories_job_impl.ps1", project_dir / "scripts" / "windows" / "run_stories_job.ps1")
    shutil.copy2(REPO_ROOT / "scripts" / "windows" / "observability_impl.ps1", project_dir / "scripts" / "windows" / "observability.ps1")
    shutil.copy2(REPO_ROOT / "scripts" / "windows" / "register_stories_task_impl.ps1", project_dir / "scripts" / "windows" / "register_stories_task.ps1")
    shutil.copy2(REPO_ROOT / "scripts" / "windows" / "run_stories_job_loop_impl.ps1", project_dir / "scripts" / "windows" / "run_stories_job_loop.ps1")
    shutil.copy2(REPO_ROOT / "scripts" / "windows" / "common.ps1", project_dir / "scripts" / "windows" / "common.ps1")

    fake_python = _write_fake_python(project_dir)
    _write_config(project_dir, observability=observability, alerts=alerts)
    return project_dir, fake_python


def _load_fixture(name: str) -> dict:
    with (FIXTURES_DIR / name).open("r", encoding="utf-8") as file:
        return json.load(file)


def _write_report(project_dir: Path, fixture_name: str, day: date, time_hhmmss: str) -> Path:
    report = _load_fixture(fixture_name)
    day_compact = day.strftime("%Y%m%d")
    run_id = f"{day_compact}_{time_hhmmss}"
    report["run_id"] = run_id
    report["started_at"] = f"{day.isoformat()}T00:00:00+00:00"
    report["finished_at"] = f"{day.isoformat()}T00:00:20+00:00"
    report["log_file"] = f"runs\\logs\\stories_run_{run_id}.log"

    out_path = project_dir / "runs" / "logs" / f"stories_run_{run_id}.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path


def _run_wrapper(project_dir: Path, fake_python: Path) -> subprocess.CompletedProcess[str]:
    shell_exe = shutil.which("powershell") or shutil.which("pwsh")
    if not shell_exe:
        pytest.skip("PowerShell nao disponivel no ambiente de teste.")

    cmd = [
        shell_exe,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(project_dir / "run_stories_job.ps1"),
        "-ProjectRoot",
        str(project_dir),
        "-PythonExe",
        str(fake_python),
        "-MaxAttempts",
        "1",
    ]
    env = os.environ.copy()
    for key in (
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "SMTP_HOST",
        "SMTP_FROM",
        "SMTP_TO",
        "SMTP_PORT",
        "SMTP_USER",
        "SMTP_PASS",
        "SMTP_USE_SSL",
    ):
        env.pop(key, None)
    return subprocess.run(cmd, capture_output=True, text=True, check=False, cwd=str(project_dir), env=env)


def _read_daily_summary(project_dir: Path, day: date) -> dict:
    path = project_dir / "runs" / "daily" / f"stories_daily_{day.strftime('%Y-%m-%d')}.json"
    text = path.read_text(encoding="utf-8-sig")
    return json.loads(text)


def _read_latest_job_log_text(project_dir: Path) -> str:
    logs = sorted((project_dir / "runs" / "job_logs").glob("stories_job_*.log"))
    assert logs, "job log nao foi criado"
    return logs[-1].read_text(encoding="utf-8")


def test_daily_summary_aggregates_profile_and_provider(tmp_path: Path) -> None:
    observability = {
        "daily_summary": {
            "enabled": True,
            "output_dir": "./runs/daily",
            "formats": ["json", "csv"],
            "backfill_on_start": False,
            "backfill_days": 14,
            "only_if_runs_exist": True,
        },
        "daily_digest": {"enabled": False, "send_at_hour": 22, "send_channels": ["telegram", "smtp"]},
    }
    project_dir, fake_python = _prepare_project(tmp_path, observability=observability)
    today = date.today()
    _write_report(project_dir, "stories_run_fixture_a.json", today, "100000")
    _write_report(project_dir, "stories_run_fixture_b.json", today, "220000")

    result = _run_wrapper(project_dir, fake_python)
    assert result.returncode == 0, result.stderr

    summary = _read_daily_summary(project_dir, today)
    assert summary["runs"]["count"] == 2
    assert summary["totals"] == {
        "extracted": 10,
        "downloaded": 3,
        "skipped_seen": 7,
        "failed_downloads": 1,
        "posts_downloaded": 0,
        "posts_media_downloaded": 0,
        "posts_failed": 0,
    }

    profile_map = {item["username"]: item for item in summary["profiles"]}
    assert profile_map["alpha_profile"]["downloaded"] == 3
    assert profile_map["beta_profile"]["failed_downloads"] == 1

    provider_map = {item["provider"]: item for item in summary["providers"]}
    assert provider_map["instasaved"]["extracted"] == 7
    assert provider_map["anonyig"]["failed_downloads"] == 1


def test_backfill_generates_missing_previous_day_summary(tmp_path: Path) -> None:
    observability = {
        "daily_summary": {
            "enabled": True,
            "output_dir": "./runs/daily",
            "formats": ["json"],
            "backfill_on_start": True,
            "backfill_days": 14,
            "only_if_runs_exist": True,
        },
        "daily_digest": {"enabled": False, "send_at_hour": 22, "send_channels": ["telegram", "smtp"]},
    }
    project_dir, fake_python = _prepare_project(tmp_path, observability=observability)
    today = date.today()
    yesterday = today - timedelta(days=1)

    _write_report(project_dir, "stories_run_fixture_a.json", yesterday, "110000")
    _write_report(project_dir, "stories_run_fixture_c.json", today, "120000")

    result = _run_wrapper(project_dir, fake_python)
    assert result.returncode == 0, result.stderr

    backfilled = _read_daily_summary(project_dir, yesterday)
    assert backfilled["runs"]["count"] == 1
    assert backfilled["totals"]["extracted"] == 5


def test_daily_digest_enabled_without_channels_logs_warning(tmp_path: Path) -> None:
    observability = {
        "daily_summary": {
            "enabled": True,
            "output_dir": "./runs/daily",
            "formats": ["json"],
            "backfill_on_start": False,
            "backfill_days": 14,
            "only_if_runs_exist": True,
        },
        "daily_digest": {"enabled": True, "send_at_hour": 0, "send_channels": ["telegram", "smtp"]},
    }
    project_dir, fake_python = _prepare_project(tmp_path, observability=observability)
    today = date.today()
    _write_report(project_dir, "stories_run_fixture_c.json", today, "180000")

    result = _run_wrapper(project_dir, fake_python)
    assert result.returncode == 0, result.stderr

    log_text = _read_latest_job_log_text(project_dir)
    assert "Resumo diario NAO enviado (canais indisponiveis/falha)" in log_text
    assert not (project_dir / "state" / "stories_daily_digest_state.json").exists()


def test_alerts_respect_channel_min_severity_filter(tmp_path: Path) -> None:
    observability = {
        "daily_summary": {
            "enabled": True,
            "output_dir": "./runs/daily",
            "formats": ["json"],
            "backfill_on_start": False,
            "backfill_days": 14,
            "only_if_runs_exist": True,
        },
        "daily_digest": {"enabled": False, "send_at_hour": 22, "send_channels": ["telegram", "smtp"]},
    }
    alerts = {
        "language": "pt-BR",
        "include_debug": False,
        "quiet_hours": {"enabled": False, "start_hour": 23, "end_hour": 7, "silence_severities": ["warning", "info"]},
        "channels": {
            "telegram": {"min_severity": "critical"},
            "smtp": {"min_severity": "critical"},
        },
    }
    project_dir, fake_python = _prepare_project(tmp_path, observability=observability, alerts=alerts)
    today = date.today()
    _write_report(project_dir, "stories_run_fixture_b.json", today, "180000")

    result = _run_wrapper(project_dir, fake_python)
    assert result.returncode == 0, result.stderr

    log_text = _read_latest_job_log_text(project_dir)
    assert "filtrado por severidade de canal" in log_text


def test_alerts_quiet_hours_silence_non_critical(tmp_path: Path) -> None:
    observability = {
        "daily_summary": {
            "enabled": True,
            "output_dir": "./runs/daily",
            "formats": ["json"],
            "backfill_on_start": False,
            "backfill_days": 14,
            "only_if_runs_exist": True,
        },
        "daily_digest": {"enabled": False, "send_at_hour": 22, "send_channels": ["telegram", "smtp"]},
    }
    alerts = {
        "language": "pt-BR",
        "include_debug": False,
        "quiet_hours": {"enabled": True, "start_hour": 0, "end_hour": 23, "silence_severities": ["warning", "info"]},
        "channels": {
            "telegram": {"min_severity": "warning"},
            "smtp": {"min_severity": "critical"},
        },
    }
    project_dir, fake_python = _prepare_project(tmp_path, observability=observability, alerts=alerts)
    today = date.today()
    _write_report(project_dir, "stories_run_fixture_b.json", today, "183000")

    result = _run_wrapper(project_dir, fake_python)
    assert result.returncode == 0, result.stderr

    log_text = _read_latest_job_log_text(project_dir)
    assert (
        "Alerta agregado silenciado por quiet_hours" in log_text
        or "Alerta agregado NAO enviado" in log_text
    )


def test_weekly_digest_enabled_without_channels_logs_warning(tmp_path: Path) -> None:
    observability = {
        "daily_summary": {
            "enabled": True,
            "output_dir": "./runs/daily",
            "formats": ["json"],
            "backfill_on_start": False,
            "backfill_days": 14,
            "only_if_runs_exist": True,
        },
        "daily_digest": {"enabled": False, "send_at_hour": 22, "send_channels": ["telegram", "smtp"]},
        "weekly_digest": {
            "enabled": True,
            "send_weekday": date.today().weekday() + 1 if date.today().weekday() < 6 else 0,
            "send_at_hour": 0,
            "window_days": 7,
            "send_channels": ["telegram", "smtp"],
        },
    }
    project_dir, fake_python = _prepare_project(tmp_path, observability=observability)
    today = date.today()
    _write_report(project_dir, "stories_run_fixture_c.json", today, "190000")

    result = _run_wrapper(project_dir, fake_python)
    assert result.returncode == 0, result.stderr

    log_text = _read_latest_job_log_text(project_dir)
    assert "Resumo semanal NAO enviado (canais indisponiveis/falha)." in log_text
    assert not (project_dir / "state" / "stories_weekly_digest_state.json").exists()
