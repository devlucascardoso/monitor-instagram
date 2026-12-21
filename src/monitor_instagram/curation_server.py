"""Servidor HTTP local sob demanda para triagem visual Split-View."""

from __future__ import annotations

import json
import mimetypes
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from .curation_store import CurationStore

UI_HTML_PATH = Path(__file__).with_name("curation_ui.html")
RevealCallable = Callable[[str, str], Path]


class CurationHttpServer(ThreadingHTTPServer):
    """ThreadingHTTPServer com instância injetada de CurationStore."""

    def __init__(
        self,
        server_address: tuple[str, int],
        store: CurationStore,
        reveal_fn: RevealCallable | None = None,
    ) -> None:
        self.store = store
        self.reveal_fn = reveal_fn or store.reveal_in_explorer
        super().__init__(server_address, CurationRouteResponder)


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
        if parsed.path == "/api/caption":
            self._handle_caption(parsed.query)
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
        self.send_error(HTTPStatus.NOT_FOUND)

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

    def _read_json(self) -> dict[str, object]:
        length = int(self.headers.get("Content-Length", "0"))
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
) -> CurationHttpServer:
    """Cria o servidor HTTP local de curadoria apontando para base_dir."""
    return CurationHttpServer((host, port), CurationStore(base_dir), reveal_fn=reveal_fn)
