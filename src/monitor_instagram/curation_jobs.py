"""Background runner helpers, scheduling, and config v2 validation for the local Web UI."""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

from .config_runtime import normalize_highlights_config, normalize_posts_config, normalize_reels_config
from .config_v2 import is_config_v2, normalize_config_v2_to_runtime
from .extractors.common import is_valid_instagram_username

_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


class RunProgressLogHandler(logging.Handler):
    """Captures runtime log messages into CurationHttpServer live progress state."""

    preserve_across_runs = True

    def __init__(self, on_message: Callable[[str], None]) -> None:
        super().__init__(level=logging.INFO)
        self._on_message = on_message

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._on_message(record.getMessage())
        except Exception:
            return


def build_cron_lines(mode: str, interval: int, times: list[str], base_dir: Path) -> str:
    """Build POSIX cron schedule lines, emitting one line per time when minutes differ."""
    cmd = f"cd {base_dir} && .venv/bin/python -m monitor_instagram run --config config.json"
    if mode == "hourly":
        return f"0 */{interval} * * * {cmd}"
    parsed = [(int(t.split(":")[0]), int(t.split(":")[1])) for t in times]
    minutes = {m for _, m in parsed}
    if len(minutes) == 1:
        minute = next(iter(minutes))
        hours = ",".join(str(h) for h, _ in parsed)
        return f"{minute} {hours} * * * {cmd}"
    return "\n".join(f"{m} {h} * * * {cmd}" for h, m in parsed)


def default_apply_schedule(options: dict[str, object], base_dir: Path) -> dict[str, object]:
    """Register a Windows Scheduled Task or return ready-to-paste POSIX cron lines."""
    mode = str(options["mode"])
    interval = int(options["interval_hours"])
    times = [str(t) for t in options["at_times"]]  # type: ignore[union-attr]
    add_logon = bool(options["add_logon_trigger"])
    dry_run = bool(options["dry_run"])
    cron_line = build_cron_lines(mode, interval, times, base_dir)

    if os.name == "nt" and not dry_run:
        script_path = base_dir / "scripts" / "windows" / "register_stories_task.ps1"
        if not script_path.is_file():
            raise ValueError(f"Script nao encontrado: {script_path}")
        cmd = ["powershell", "-ExecutionPolicy", "Bypass", "-File", str(script_path), "-Force"]
        if mode == "hourly":
            cmd.extend(["-Schedule", "Hourly", "-HourlyIntervalHours", str(interval)])
        else:
            cmd.extend(["-Schedule", "TwiceDaily", "-AtTimes", ",".join(times)])
        if not add_logon:
            cmd.append("-AddLogonTrigger:$false")
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
        if proc.returncode != 0:
            raise ValueError((proc.stderr or proc.stdout or "Falha ao registrar tarefa no Windows").strip())
        return {"applied": True, "platform": "windows", "cron_line": cron_line, "output": (proc.stdout or "").strip()}

    return {"applied": False, "platform": "windows" if os.name == "nt" else "posix", "cron_line": cron_line, "output": ""}


def empty_v2_config() -> dict[str, object]:
    return {
        "version": 2,
        "app": {"download_dir": "./downloads", "state_dir": "./state", "log_dir": "./runs/logs", "language": "pt-BR"},
        "profiles": [],
        "posts": {"lookback_days": 3, "max_pages": 1, "max_items_per_profile": 30, "download_unknown_date": False},
    }


def collect_recent_errors(report: dict[str, object] | None, limit: int = 12) -> list[dict[str, str]]:
    if not report:
        return []
    errors: list[dict[str, str]] = []
    for category, block in [
        ("stories", report),
        ("posts", report.get("posts")),
        ("reels", report.get("reels")),
        ("highlights", report.get("highlights")),
    ]:
        if not isinstance(block, dict):
            continue
        profiles = block.get("profiles")
        if not isinstance(profiles, list):
            continue
        for profile in profiles:
            if not isinstance(profile, dict):
                continue
            username = str(profile.get("username", ""))
            for err in profile.get("extractor_errors", []) if isinstance(profile.get("extractor_errors"), list) else []:
                errors.append({"category": category, "username": username, "error": str(err)})
                if len(errors) >= limit:
                    return errors
    return errors


def validate_v2_config_payload(payload: dict[str, object]) -> dict[str, object]:
    if not isinstance(payload, dict):
        raise ValueError("config payload must be a JSON object")
    raw_profiles = payload.get("profiles")
    if not isinstance(raw_profiles, list):
        raise ValueError("profiles must be a list")
    cleaned_profiles: list[dict[str, object]] = []
    seen: set[str] = set()
    for entry in raw_profiles:
        if not isinstance(entry, dict):
            raise ValueError(f"profile entry invalid: {entry!r}. Expected object")
        username = str(entry.get("username", "")).strip().lstrip("@")
        if not is_valid_instagram_username(username):
            raise ValueError(
                f"profile username invalid: {username!r}. Expected Instagram handle (A-Z, a-z, 0-9, '.', '_', 1-30 chars)"
            )
        if username.lower() in seen:
            continue
        seen.add(username.lower())
        cleaned_profiles.append(
            {
                "username": username,
                "stories": bool(entry.get("stories", True)),
                "posts": bool(entry.get("posts", False)),
                "reels": bool(entry.get("reels", False)),
                "highlights": bool(entry.get("highlights", False)),
            }
        )
    candidate = dict(payload)
    candidate["version"] = 2
    candidate["profiles"] = cleaned_profiles
    runtime = normalize_config_v2_to_runtime(candidate)
    runtime["posts"] = normalize_posts_config(runtime.get("posts"))
    runtime["reels"] = normalize_reels_config(runtime.get("reels"))
    runtime["highlights"] = normalize_highlights_config(runtime.get("highlights"))
    return candidate


def build_single_profile_config(config_path: Path, profile: str) -> dict[str, object]:
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("config.json must be a JSON object")
    cfg = dict(raw)
    raw_profiles = cfg.get("profiles", [])
    if is_config_v2(cfg):
        matched = [
            p for p in raw_profiles if isinstance(p, dict) and str(p.get("username", "")).strip().lower() == profile.lower()
        ]
        cfg["profiles"] = matched or [{"username": profile, "stories": True, "posts": False, "reels": False, "highlights": False}]
    else:
        cfg["profiles"] = [profile]
        if isinstance(cfg.get("category_profiles"), dict):
            cfg["category_profiles"] = {}
    return cfg


def validate_schedule_payload(payload: dict[str, object]) -> dict[str, object]:
    mode = str(payload.get("mode", "hourly")).strip().lower()
    if mode not in {"hourly", "twice_daily"}:
        raise ValueError(f"schedule.mode invalid: {mode!r}. Expected 'hourly' or 'twice_daily'")
    interval = payload.get("interval_hours", 1)
    if isinstance(interval, bool) or not isinstance(interval, int) or interval < 1 or interval > 23:
        raise ValueError(f"schedule.interval_hours invalid: {interval!r}. Expected int 1..23")
    raw_times = payload.get("at_times", ["10:00", "22:00"])
    if isinstance(raw_times, str):
        raw_times = [item.strip() for item in raw_times.split(",") if item.strip()]
    if not isinstance(raw_times, list) or not raw_times or not all(isinstance(t, str) and _HHMM_RE.match(t.strip()) for t in raw_times):
        raise ValueError(f"schedule.at_times invalid: {raw_times!r}. Expected HH:MM list")
    return {
        "mode": mode,
        "interval_hours": interval,
        "at_times": [str(t).strip() for t in raw_times],
        "add_logon_trigger": bool(payload.get("add_logon_trigger", True)),
        "dry_run": bool(payload.get("dry_run", False)),
    }
