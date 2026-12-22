import os
import re
import shutil
import time
from pathlib import Path
from typing import List, Optional
from urllib.parse import parse_qs, urljoin, urlparse

import requests

from .extractors.common import (
    MEDIA_EXTENSIONS,
    _extract_wrapped_media_url,
    _is_absolute_http_url,
    _is_blocked_download_url,
    _is_likely_media_url,
)
from .reporting import LOGGER

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


def guess_extension(download_url: str, media_type: str = "") -> str:
    parsed = urlparse(download_url)
    path = parsed.path.lower()

    for ext in MEDIA_EXTENSIONS:
        if path.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext

    qs = parse_qs(parsed.query)
    if "filename" in qs and qs["filename"]:
        filename = qs["filename"][0].lower()
        for ext in MEDIA_EXTENSIONS:
            if filename.endswith(ext):
                return ".jpg" if ext == ".jpeg" else ext

    wrapped = _extract_wrapped_media_url(download_url)
    if wrapped:
        wrapped_path = urlparse(wrapped).path.lower()
        for ext in MEDIA_EXTENSIONS:
            if wrapped_path.endswith(ext):
                return ".jpg" if ext == ".jpeg" else ext

    if "video" in media_type.lower() or ".mp4" in download_url.lower():
        return ".mp4"
    return ".jpg"


def download_file(url: str, folder: str, filename: str, timeout_s: int = 30, retries: int = 4) -> bool:
    if not _is_absolute_http_url(url) or _is_blocked_download_url(url):
        LOGGER.warning("URL invalida/bloqueada para %s: %s", filename, url)
        return False

    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, filename)
    max_retries = max(1, int(retries))
    session = requests.Session()

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://instasaved.net/en",
    }

    def _request_with_retries(target_url: str, *, stream: bool) -> requests.Response:
        last_error: Optional[Exception] = None
        for attempt in range(1, max_retries + 1):
            try:
                response = session.get(
                    target_url,
                    headers=headers,
                    stream=stream,
                    timeout=(10, timeout_s),
                    allow_redirects=True,
                )
            except requests.RequestException as exc:
                last_error = exc
                if attempt < max_retries:
                    wait_s = min(8, 2 ** (attempt - 1))
                    LOGGER.warning("Tentativa %s/%s falhou para %s (%s); retry em %ss", attempt, max_retries, filename, exc, wait_s)
                    time.sleep(wait_s)
                    continue
                raise

            if response.status_code in RETRYABLE_STATUS_CODES and attempt < max_retries:
                wait_s = min(8, 2 ** (attempt - 1))
                LOGGER.warning(
                    "Tentativa %s/%s retornou %s para %s; retry em %ss",
                    attempt,
                    max_retries,
                    response.status_code,
                    filename,
                    wait_s,
                )
                response.close()
                time.sleep(wait_s)
                continue

            return response

        if last_error is not None:
            raise last_error
        raise RuntimeError("falha inesperada no download")

    def _extract_media_url_from_html(html: str, base_url: str) -> Optional[str]:
        candidates: List[str] = []
        regexes = [
            r'property=["\']og:video["\']\s+content=["\']([^"\']+)["\']',
            r'property=["\']og:image["\']\s+content=["\']([^"\']+)["\']',
            r'"(https?://[^"\s]+\.(?:mp4|jpg|jpeg|png|webp)(?:\?[^"\s]*)?)"',
        ]
        for pattern in regexes:
            match = re.search(pattern, html, flags=re.I)
            if match:
                candidates.append(match.group(1))

        for candidate in candidates:
            media_url = urljoin(base_url, candidate.strip())
            if _is_likely_media_url(media_url):
                return media_url
        return None

    def _download_binary(target_url: str) -> bool:
        if not _is_absolute_http_url(target_url) or _is_blocked_download_url(target_url):
            return False

        response = _request_with_retries(target_url, stream=True)
        try:
            if response.status_code != 200:
                LOGGER.warning("Erro ao baixar %s: HTTP %s", filename, response.status_code)
                return False

            content_type = response.headers.get("content-type", "")
            if "text/html" in content_type.lower():
                return False

            with open(path, "wb") as file:
                for chunk in response.iter_content(65536):
                    if chunk:
                        file.write(chunk)
        finally:
            response.close()

        try:
            if os.path.getsize(path) < 1024:
                os.remove(path)
                LOGGER.warning("Arquivo pequeno descartado: %s", filename)
                return False
        except OSError:
            return False

        LOGGER.info("Baixado: %s", filename)
        return True

    try:
        if _download_binary(url):
            return True

        response = _request_with_retries(url, stream=False)
        try:
            content_type = response.headers.get("content-type", "")
            if response.status_code == 200 and "text/html" in content_type.lower():
                media_url = _extract_media_url_from_html(response.text, response.url)
                if media_url and _download_binary(media_url):
                    return True
                LOGGER.warning("HTML sem midia valida para %s", filename)
                return False

            LOGGER.warning("Erro ao baixar %s: HTTP %s", filename, response.status_code)
            return False
        finally:
            response.close()
    except requests.RequestException as exc:
        LOGGER.error("Erro de rede ao baixar %s: %s", filename, exc)
        return False
    except Exception as exc:
        LOGGER.error("Erro ao baixar %s: %s", filename, exc)
        return False
    finally:
        session.close()


def ensure_batch_free_space(output_dir: Path, max_items: object, *, setting_name: str) -> None:
    """Fail early when the configured batch may exceed available disk space."""
    output_dir.mkdir(parents=True, exist_ok=True)
    if isinstance(max_items, bool) or not isinstance(max_items, int):
        raise ValueError(f"{setting_name} invalido: {max_items!r}. Esperado inteiro")
    required_bytes = max(50 * 1024 * 1024, max_items * 5 * 1024 * 1024)
    free_bytes = shutil.disk_usage(output_dir).free
    if free_bytes < required_bytes:
        raise RuntimeError(f"free disk space invalid: {free_bytes!r}. Expected at least {required_bytes} bytes")


def has_complete_media_file(path: Path, min_bytes: int = 1024) -> bool:
    """Return True when path exists and meets the minimum valid media size."""
    try:
        return path.is_file() and path.stat().st_size >= min_bytes
    except OSError:
        return False


def remove_incomplete_media_file(path: Path, min_bytes: int = 1024) -> None:
    """Remove a partial download smaller than min_bytes if present."""
    try:
        if path.is_file() and path.stat().st_size < min_bytes:
            path.unlink()
    except OSError:
        return


def classify_provider_error(error: str) -> str:
    """Map a provider error string to a normalized status token."""
    err_lc = error.lower()
    if "not_found" in err_lc or "not found" in err_lc:
        return "not_found"
    if "timeout" in err_lc or "timed out" in err_lc:
        return "timeout"
    if "empty_unverified" in err_lc:
        return "empty_unverified"
    if "blocked" in err_lc or "captcha" in err_lc or "422" in err_lc or "429" in err_lc or "403" in err_lc:
        return "blocked"
    return "provider_error"
