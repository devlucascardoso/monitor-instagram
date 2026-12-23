"""Servidor HTTP local sob demanda para triagem visual Split-View."""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import re
import shutil
import subprocess
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from .config_runtime import normalize_highlights_config, normalize_posts_config, normalize_reels_config
from .config_v2 import is_config_v2, migrate_config_v1_to_v2, normalize_config_v2_to_runtime
from .curation_store import CurationStore
from .extractors.common import is_valid_instagram_username
from .reporting import LOGGER as RUNTIME_LOGGER
from .status import _build_provider_availability, _latest_run_report, build_status_snapshot

UI_HTML_PATH = Path(__file__).with_name("curation_ui.html")
RevealCallable = Callable[[str, str], Path]
RunCallable = Callable[[str], int]
ScheduleCallable = Callable[[dict[str, object]], dict[str, object]]
_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def _default_run_collector(config_path: str) -> int:
    from .main import main

    return main(config_path)


class _RunProgressLogHandler(logging.Handler):
    """Captures runtime log messages into CurationHttpServer live progress state."""

    def __init__(self, on_message: Callable[[str], None]) -> None:
        super().__init__(level=logging.INFO)
        self._on_message = on_message

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._on_message(record.getMessage())
        except Exception:
            return


def _default_apply_schedule(options: dict[str, object], base_dir: Path) -> dict[str, object]:
    mode = str(options["mode"])
    interval = int(options["interval_hours"])
    times = [str(t) for t in options["at_times"]]  # type: ignore[union-attr]
    add_logon = bool(options["add_logon_trigger"])
    dry_run = bool(options["dry_run"])

    if mode == "hourly":
        cron_line = f"0 */{interval} * * * cd {base_dir} && .venv/bin/python -m monitor_instagram run --config config.json"
    else:
        hours = ",".join(str(int(t.split(":")[0])) for t in times)
        minute = int(times[0].split(":")[1]) if times else 0
        cron_line = f"{minute} {hours} * * * cd {base_dir} && .venv/bin/python -m monitor_instagram run --config config.json"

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


class CurationHttpServer(ThreadingHTTPServer):
    """ThreadingHTTPServer com instância injetada de CurationStore e runner em background."""

    def __init__(
        self,
        server_address: tuple[str, int],
        store: CurationStore,
        reveal_fn: RevealCallable | None = None,
        base_dir: Path | None = None,
        run_fn: RunCallable | None = None,
        schedule_fn: ScheduleCallable | None = None,
    ) -> None:
        self.store = store
        self.base_dir = Path(base_dir).resolve() if base_dir is not None else store.base_dir
        self.reveal_fn = reveal_fn or store.reveal_in_explorer
        self.run_fn = run_fn or _default_run_collector
        self.schedule_fn = schedule_fn or (lambda opts: _default_apply_schedule(opts, self.base_dir))
        self._run_lock = threading.Lock()
        self._run_state: dict[str, object] = {
            "running": False,
            "profile": "",
            "started_at": "",
            "finished_at": "",
            "exit_code": None,
            "error": "",
            "last_log": "",
            "recent_logs": [],
        }
        super().__init__(server_address, CurationRouteResponder)

    def get_run_status(self) -> dict[str, object]:
        with self._run_lock:
            state = dict(self._run_state)
            state["recent_logs"] = list(self._run_state["recent_logs"])  # type: ignore[arg-type]
            return state

    def _append_run_log(self, msg: str) -> None:
        clean = str(msg).strip()
        if not clean:
            return
        with self._run_lock:
            self._run_state["last_log"] = clean[:220]
            logs = self._run_state["recent_logs"]
            if isinstance(logs, list):
                logs.append(clean[:220])
                if len(logs) > 15:
                    del logs[:-15]

    def start_background_run(self, config_path: Path, *, profile: str = "", cleanup_path: Path | None = None) -> bool:
        with self._run_lock:
            if bool(self._run_state["running"]):
                if cleanup_path and cleanup_path.exists():
                    cleanup_path.unlink(missing_ok=True)
                return False
            self._run_state = {
                "running": True,
                "profile": profile,
                "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "finished_at": "",
                "exit_code": None,
                "error": "",
                "last_log": f"Iniciando coleta{' @' + profile if profile else ''}...",
                "recent_logs": [],
            }

        def _worker() -> None:
            exit_code: int | None = None
            error = ""
            handler = _RunProgressLogHandler(self._append_run_log)
            prev_level = RUNTIME_LOGGER.level
            if prev_level == logging.NOTSET or prev_level > logging.INFO:
                RUNTIME_LOGGER.setLevel(logging.INFO)
            RUNTIME_LOGGER.addHandler(handler)
            try:
                exit_code = int(self.run_fn(str(config_path)))
            except Exception as exc:
                error = str(exc)
            finally:
                RUNTIME_LOGGER.removeHandler(handler)
                RUNTIME_LOGGER.setLevel(prev_level)
                if cleanup_path and cleanup_path.exists():
                    cleanup_path.unlink(missing_ok=True)
                self.store.invalidate_cache()
                with self._run_lock:
                    self._run_state["running"] = False
                    self._run_state["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                    self._run_state["exit_code"] = exit_code
                    self._run_state["error"] = error

        threading.Thread(target=_worker, daemon=True).start()
        return True


class CurationRouteResponder(BaseHTTPRequestHandler):
    """Serve a tela Split-View, mídia com suporte a Range e ações de mover/desfazer."""

    server: CurationHttpServer

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self._send_bytes(UI_HTML_PATH.read_bytes(), "text/html; charset=utf-8")
            return
        if parsed.path == "/api/items":
            self._handle_list_items(parsed.query)
            return
        if parsed.path == "/api/feed":
            self._handle_feed(parsed.query)
            return
        if parsed.path == "/api/run-status":
            self._send_json(self.server.get_run_status())
            return
        if parsed.path == "/api/caption":
            self._handle_caption(parsed.query)
            return
        if parsed.path == "/api/diagnostics":
            self._handle_diagnostics()
            return
        if parsed.path == "/api/config":
            self._handle_get_config()
            return
        if parsed.path.startswith("/media/"):
            self._handle_media(parsed.path)
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def _is_same_origin_post(self) -> bool:
        if self.headers.get("Sec-Fetch-Site", "").strip().lower() == "cross-site":
            return False
        origin = self.headers.get("Origin", "").strip().rstrip("/").lower()
        if not origin:
            return True
        port = self.server.server_port
        return origin in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

    def do_POST(self) -> None:
        if not self._is_same_origin_post():
            self._send_json({"error": "forbidden origin"}, HTTPStatus.FORBIDDEN)
            return
        parsed = urlparse(self.path)
        if parsed.path == "/api/move":
            self._handle_move()
            return
        if parsed.path == "/api/undo":
            self._handle_undo()
            return
        if parsed.path == "/api/empty-discarded":
            self._handle_empty_discarded()
            return
        if parsed.path == "/api/reveal":
            self._handle_reveal()
            return
        if parsed.path == "/api/config":
            self._handle_save_config()
            return
        if parsed.path == "/api/run":
            self._handle_run()
            return
        if parsed.path == "/api/schedule":
            self._handle_schedule()
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def _handle_feed(self, query: str) -> None:
        params = parse_qs(query)
        bucket = params.get("bucket", ["pending"])[0]
        category = params.get("category", ["all"])[0]
        profile = params.get("profile", [""])[0] or None
        search = params.get("q", [""])[0].strip().lower()
        refresh = params.get("refresh", ["0"])[0] == "1"
        try:
            limit = max(1, min(200, int(params.get("limit", ["60"])[0])))
        except ValueError:
            limit = 60
        try:
            profiles, raw_items, bucket_bytes = self.server.store.query_bucket(
                bucket=bucket, category=category, profile=profile, refresh=refresh
            )
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        thumbs: dict[str, str] = {}
        for it in raw_items:
            if it.kind == "image" and it.profile not in thumbs:
                encoded_rel = "/".join(quote(part, safe="") for part in it.relpath.split("/"))
                thumbs[it.profile] = f"/media/{quote(it.bucket, safe='')}/{encoded_rel}"
        enriched_profiles = [
            {**p, "thumb_url": thumbs.get(str(p.get("profile", "")), "")} for p in profiles
        ]
        filtered = raw_items
        if search:
            filtered = [
                it for it in raw_items if search in it.profile.lower() or search in it.filename.lower() or search in it.date_folder.lower()
            ]
        self._send_json(
            {
                "profiles": enriched_profiles,
                "items": [it.to_dict() for it in filtered[:limit]],
                "total_items": len(filtered),
                "bucket_bytes": bucket_bytes,
            }
        )

    def _handle_run(self) -> None:
        config_path = self.server.base_dir / "config.json"
        if not config_path.is_file():
            self._send_json({"error": "config.json nao encontrado. Adicione ao menos um perfil primeiro."}, HTTPStatus.BAD_REQUEST)
            return
        try:
            payload = self._read_json()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        raw_profile = str(payload.get("profile", "")).strip().lstrip("@")
        target_cfg_path = config_path
        cleanup_path: Path | None = None
        if raw_profile:
            if not is_valid_instagram_username(raw_profile):
                self._send_json({"error": f"profile username invalid: {raw_profile!r}"}, HTTPStatus.BAD_REQUEST)
                return
            try:
                single_cfg = _build_single_profile_config(config_path, raw_profile)
            except (ValueError, OSError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            cleanup_path = self.server.base_dir / ".single_run_config.tmp.json"
            cleanup_path.write_text(json.dumps(single_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            target_cfg_path = cleanup_path
        if not self.server.start_background_run(target_cfg_path, profile=raw_profile, cleanup_path=cleanup_path):
            self._send_json({"error": "coleta ja esta em andamento", "status": self.server.get_run_status()}, HTTPStatus.CONFLICT)
            return
        self._send_json({"started": True, "status": self.server.get_run_status()}, HTTPStatus.ACCEPTED)

    def _handle_schedule(self) -> None:
        try:
            payload = self._read_json()
            options = _validate_schedule_payload(payload)
            result = self.server.schedule_fn(options)
        except (ValueError, json.JSONDecodeError, OSError, subprocess.SubprocessError) as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        self._send_json(result)

    def _handle_list_items(self, query: str) -> None:
        params = parse_qs(query)
        bucket = params.get("bucket", ["pending"])[0]
        category = params.get("category", ["all"])[0]
        profile = params.get("profile", [""])[0] or None
        refresh = params.get("refresh", ["0"])[0] == "1"
        try:
            profiles, _, bucket_bytes = self.server.store.query_bucket(
                bucket=bucket, category=category, profile=None, refresh=refresh
            )
            valid_names = {str(p["profile"]) for p in profiles}
            selected_profile = profile if (profile and profile in valid_names) else (str(profiles[0]["profile"]) if profiles else "")
            _, raw_items, _ = self.server.store.query_bucket(
                bucket=bucket, category=category, profile=selected_profile or None, refresh=False
            )
            items = [it.to_dict() for it in raw_items] if selected_profile else []
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        self._send_json(
            {"profiles": profiles, "items": items, "bucket_bytes": bucket_bytes, "selected_profile": selected_profile}
        )

    def _handle_caption(self, query: str) -> None:
        params = parse_qs(query)
        bucket = params.get("bucket", [""])[0]
        relpath = params.get("relpath", [""])[0]
        try:
            caption = self.server.store.read_caption(bucket, relpath)
        except (ValueError, FileNotFoundError) as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        self._send_json({"caption": caption})

    def _handle_media(self, raw_path: str) -> None:
        parts = raw_path[len("/media/") :].split("/", 1)
        if len(parts) != 2:
            self.send_error(HTTPStatus.BAD_REQUEST)
            return
        bucket, relpath = unquote(parts[0]), unquote(parts[1])
        try:
            media_path = self.server.store.resolve_media_path(bucket, relpath)
        except (ValueError, FileNotFoundError):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        self._stream_file(media_path)

    def _stream_file(self, media_path: Path) -> None:
        content_type = mimetypes.guess_type(media_path.name)[0] or "application/octet-stream"
        total = media_path.stat().st_size
        start, end, status = self._parse_range(self.headers.get("Range"), total)
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        self.end_headers()
        with media_path.open("rb") as fh:
            fh.seek(start)
            self.wfile.write(fh.read(length))

    def _parse_range(self, header: str | None, total: int) -> tuple[int, int, HTTPStatus]:
        if not header or not header.startswith("bytes=") or total == 0:
            return 0, max(0, total - 1), HTTPStatus.OK
        raw_start, _, raw_end = header[len("bytes=") :].split(",", 1)[0].partition("-")
        try:
            start = int(raw_start) if raw_start else 0
            end = int(raw_end) if raw_end else total - 1
        except ValueError:
            return 0, total - 1, HTTPStatus.OK
        clamped_start = min(max(0, start), total - 1)
        clamped_end = min(max(clamped_start, end), total - 1)
        return clamped_start, clamped_end, HTTPStatus.PARTIAL_CONTENT

    def _handle_move(self) -> None:
        try:
            payload = self._read_json()
            record = self.server.store.move_item(
                str(payload["from_bucket"]),
                str(payload["relpath"]),
                str(payload["to_bucket"]),
            )
        except (KeyError, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        self._send_json({"moved_to": record.destination.name})

    def _handle_undo(self) -> None:
        record = self.server.store.undo_last()
        self._send_json({"undone": record is not None})

    def _handle_empty_discarded(self) -> None:
        deleted, freed_bytes = self.server.store.empty_discarded()
        self._send_json({"deleted": deleted, "freed_bytes": freed_bytes})

    def _handle_reveal(self) -> None:
        try:
            payload = self._read_json()
            target = self.server.reveal_fn(str(payload["bucket"]), str(payload["relpath"]))
        except (KeyError, ValueError, FileNotFoundError, json.JSONDecodeError, OSError) as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        self._send_json({"revealed": str(target)})

    def _handle_diagnostics(self) -> None:
        config_path = self.server.base_dir / "config.json"
        if config_path.is_file():
            try:
                snapshot = build_status_snapshot(config_path=str(config_path))
                log_dir = Path(snapshot["paths"]["log_dir"])
                _, latest_report = _latest_run_report(log_dir)
                snapshot["recent_errors"] = _collect_recent_errors(latest_report)
                snapshot["config_exists"] = True
                self._send_json(snapshot)
                return
            except Exception as exc:
                self._send_json({"error": f"failed to load diagnostics: {exc}", "config_exists": True}, HTTPStatus.BAD_REQUEST)
                return
        log_dir = self.server.base_dir / "runs" / "logs"
        _, latest_report = _latest_run_report(log_dir)
        self._send_json(
            {
                "config_exists": False,
                "profiles_count": 0,
                "latest_run": {"run_id": "", "extracted": 0, "downloaded": 0, "failed_downloads": 0, "posts": None},
                "storage": {"downloads_bytes": 0, "downloads_human": "0 B"},
                "weekly_trend": {"window_days": 7, "days_with_data": 0, "runs_total": 0, "downloaded_total": 0, "failed_downloads_total": 0},
                "provider_availability": _build_provider_availability(log_dir),
                "recent_errors": _collect_recent_errors(latest_report),
            }
        )

    def _handle_get_config(self) -> None:
        config_path = self.server.base_dir / "config.json"
        if not config_path.is_file():
            self._send_json({"exists": False, "config": _empty_v2_config()})
            return
        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("config.json must be a JSON object")
            cfg_v2 = raw if is_config_v2(raw) else migrate_config_v1_to_v2(raw)
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        self._send_json({"exists": True, "config": cfg_v2})

    def _handle_save_config(self) -> None:
        tmp_path = self.server.base_dir / "config.json.tmp"
        try:
            payload = self._read_json()
            validated = _validate_v2_config_payload(payload)
            config_path = self.server.base_dir / "config.json"
            if config_path.is_file():
                shutil.copy2(config_path, self.server.base_dir / "config.json.bak")
            tmp_path.write_text(json.dumps(validated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp_path, config_path)
        except (ValueError, KeyError, json.JSONDecodeError, OSError) as exc:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        self._send_json({"saved": True, "profiles_count": len(validated["profiles"])})

    def _read_json(self) -> dict[str, object]:
        raw_len = self.headers.get("Content-Length", "0").strip()
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError(f"Content-Length invalido: {raw_len!r}. Esperado inteiro >= 0") from exc
        if length < 0:
            raise ValueError(f"Content-Length invalido: {length!r}. Esperado inteiro >= 0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {}

    def _send_json(self, payload: dict[str, object], status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", status)

    def _send_bytes(self, body: bytes, content_type: str, status: HTTPStatus = HTTPStatus.OK) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _empty_v2_config() -> dict[str, object]:
    return {
        "version": 2,
        "app": {"download_dir": "./downloads", "state_dir": "./state", "log_dir": "./runs/logs", "language": "pt-BR"},
        "profiles": [],
        "posts": {"lookback_days": 3, "max_pages": 1, "max_items_per_profile": 30, "download_unknown_date": False},
    }


def _collect_recent_errors(report: dict[str, object] | None, limit: int = 12) -> list[dict[str, str]]:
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


def _validate_v2_config_payload(payload: dict[str, object]) -> dict[str, object]:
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


def _build_single_profile_config(config_path: Path, profile: str) -> dict[str, object]:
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


def _validate_schedule_payload(payload: dict[str, object]) -> dict[str, object]:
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


def create_curation_server(
    base_dir: Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    reveal_fn: RevealCallable | None = None,
    run_fn: RunCallable | None = None,
    schedule_fn: ScheduleCallable | None = None,
) -> CurationHttpServer:
    """Cria o servidor HTTP local de curadoria apontando para base_dir."""
    return CurationHttpServer(
        (host, port),
        CurationStore(base_dir),
        reveal_fn=reveal_fn,
        base_dir=base_dir,
        run_fn=run_fn,
        schedule_fn=schedule_fn,
    )
