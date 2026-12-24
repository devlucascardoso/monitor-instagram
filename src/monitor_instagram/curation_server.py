"""Servidor HTTP local sob demanda para Home, Perfil, Triagem Split-View, Config e Diagnóstico."""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from .config_v2 import is_config_v2, migrate_config_v1_to_v2
from .curation_jobs import (
    RunProgressLogHandler,
    build_single_profile_config,
    collect_recent_errors,
    default_apply_schedule,
    empty_v2_config,
    validate_schedule_payload,
    validate_v2_config_payload,
)
from .curation_store import CurationStore
from .extractors.common import is_valid_instagram_username
from .reporting import LOGGER as RUNTIME_LOGGER
from .status import _build_provider_availability, _latest_run_report, build_status_snapshot

UI_HTML_PATH = Path(__file__).with_name("curation_ui.html")
RevealCallable = Callable[[str, str], Path]
RunCallable = Callable[[str], int]
ScheduleCallable = Callable[[dict[str, object]], dict[str, object]]


def _default_run_collector(config_path: str) -> int:
    from .main import main

    return main(config_path)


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
        self.schedule_fn = schedule_fn or (lambda opts: default_apply_schedule(opts, self.base_dir))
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
            handler = RunProgressLogHandler(self._append_run_log)
            prev_level = RUNTIME_LOGGER.level
            if prev_level == logging.NOTSET or prev_level > logging.INFO:
                RUNTIME_LOGGER.setLevel(logging.INFO)
            RUNTIME_LOGGER.addHandler(handler)
            try:
                exit_code = int(self.run_fn(str(config_path)))
            except Exception as exc:
                error = str(exc)
            finally:
                for active_handler in list(RUNTIME_LOGGER.handlers):
                    if active_handler is handler or not getattr(active_handler, "preserve_across_runs", False):
                        RUNTIME_LOGGER.removeHandler(active_handler)
                        if active_handler is not handler:
                            try:
                                active_handler.close()
                            except Exception:
                                pass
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
    """Serve a UI local, mídia com suporte a Range e ações de mover/desfazer/executar."""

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
        routes = {
            "/api/move": self._handle_move,
            "/api/undo": self._handle_undo,
            "/api/empty-discarded": self._handle_empty_discarded,
            "/api/reveal": self._handle_reveal,
            "/api/config": self._handle_save_config,
            "/api/run": self._handle_run,
            "/api/schedule": self._handle_schedule,
        }
        handler = routes.get(parsed.path)
        if handler is None:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        handler()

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
            all_profiles, all_items, bucket_bytes = self.server.store.query_bucket(
                bucket=bucket, category="all", profile=None, refresh=refresh
            )
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        thumbs: dict[str, str] = {}
        for it in all_items:
            if it.kind == "image" and it.profile not in thumbs:
                encoded_rel = "/".join(quote(part, safe="") for part in it.relpath.split("/"))
                thumbs[it.profile] = f"/media/{quote(it.bucket, safe='')}/{encoded_rel}"
        enriched_profiles = [{**p, "thumb_url": thumbs.get(str(p.get("profile", "")), "")} for p in all_profiles]

        filtered = all_items if category == "all" else [it for it in all_items if it.category == category]
        if profile:
            filtered = [it for it in filtered if it.profile == profile]
        if search:
            filtered = [
                it for it in filtered
                if search in it.profile.lower() or search in it.filename.lower() or search in it.date_folder.lower()
            ]
        # Sort by real file mtime so same-day items and non-date folders (highlights/"sem-data") stay chronological.
        filtered = sorted(filtered, key=lambda it: (it.mtime, it.filename), reverse=True)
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
                single_cfg = build_single_profile_config(config_path, raw_profile)
                fd, tmp_name = tempfile.mkstemp(
                    dir=self.server.base_dir, prefix=".single_run_", suffix=".tmp.json", text=True
                )
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(json.dumps(single_cfg, ensure_ascii=False, indent=2) + "\n")
                cleanup_path = Path(tmp_name)
            except (ValueError, OSError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            target_cfg_path = cleanup_path
        if not self.server.start_background_run(target_cfg_path, profile=raw_profile, cleanup_path=cleanup_path):
            self._send_json({"error": "coleta ja esta em andamento", "status": self.server.get_run_status()}, HTTPStatus.CONFLICT)
            return
        self._send_json({"started": True, "status": self.server.get_run_status()}, HTTPStatus.ACCEPTED)

    def _handle_schedule(self) -> None:
        try:
            payload = self._read_json()
            options = validate_schedule_payload(payload)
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
                str(payload["from_bucket"]), str(payload["relpath"]), str(payload["to_bucket"])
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
                snapshot["recent_errors"] = collect_recent_errors(latest_report)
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
                "recent_errors": collect_recent_errors(latest_report),
            }
        )

    def _handle_get_config(self) -> None:
        config_path = self.server.base_dir / "config.json"
        if not config_path.is_file():
            self._send_json({"exists": False, "config": empty_v2_config()})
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
            validated = validate_v2_config_payload(payload)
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
