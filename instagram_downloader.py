import base64
import hashlib
import json
import logging
import os
import re
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import requests

try:
    from playwright.sync_api import sync_playwright
except Exception:
    sync_playwright = None


ALLOWED_CATEGORIES = {"posts", "stories", "highlights", "reels"}
MISSION_CATEGORY = "stories"
ALLOWED_STORY_PROVIDERS = ("instasaved", "anonyig")
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}

BLOCKED_DOWNLOAD_HOST_TOKENS = (
    "pinterest",
    "doubleclick.net",
    "googlesyndication.com",
    "analytics.google",
    "fundingchoicesmessages.google.com",
)
KNOWN_MEDIA_HOST_TOKENS = (
    "fbcdn.net",
    "instagram.",
    "cdninstagram",
    "anonyig.com",
    "media.anonyig.com",
    "instasaved.net",
    "storynavigation.com",
    "stories-cdn.fun",
)
MEDIA_EXTENSIONS = (".mp4", ".jpg", ".jpeg", ".png", ".webp", ".gif")
STABLE_MEDIA_QUERY_KEYS = ("uri", "filename", "id", "pk", "story_id", "media_id", "media_pk", "ig_cache_key")

LOGGER = logging.getLogger("instagram_downloader")


@dataclass
class ProfileRunStats:
    username: str
    extracted: int = 0
    downloaded: int = 0
    skipped_seen: int = 0
    failed_downloads: int = 0
    providers: Dict[str, int] = field(default_factory=dict)
    extractor_errors: List[str] = field(default_factory=list)
    started_at: str = ""
    finished_at: str = ""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _configure_logging(log_dir: Path, run_id: str) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / f"stories_run_{run_id}.log"

    LOGGER.handlers.clear()
    LOGGER.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    LOGGER.addHandler(stream_handler)

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(formatter)
    LOGGER.addHandler(file_handler)

    return log_file


def _is_absolute_http_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _is_blocked_download_url(url: str) -> bool:
    if not _is_absolute_http_url(url):
        return True
    host = urlparse(url).netloc.lower()
    return any(token in host for token in BLOCKED_DOWNLOAD_HOST_TOKENS)


def _is_likely_media_url(url: str) -> bool:
    if not _is_absolute_http_url(url) or _is_blocked_download_url(url):
        return False

    parsed = urlparse(url)
    host = parsed.netloc.lower()
    blob = f"{parsed.path}?{parsed.query}".lower()

    if any(ext in blob for ext in (".mp4", ".jpg", ".jpeg", ".png", ".webp", ".gif")):
        return True
    if "proxy?url=" in blob or "uri=" in parsed.query.lower() or "/get?" in blob:
        return True
    if any(token in host for token in KNOWN_MEDIA_HOST_TOKENS):
        return True
    return False


def _sanitize_username(raw: str) -> str:
    value = str(raw or "").strip().replace(" ", "")
    value = value.lstrip("@")
    if "instagram.com/" in value:
        parsed = urlparse(value if value.startswith("http") else f"https://{value}")
        parts = [part for part in parsed.path.split("/") if part]
        if parts:
            value = parts[-1]
    return value.strip("/")


def _extract_csrf_token(html: str) -> Optional[str]:
    match = re.search(r'<meta\s+name=["\']csrf-token["\']\s+content=["\']([^"\']+)["\']', html, flags=re.I)
    return match.group(1) if match else None


def _decode_urlsafe_b64(value: str) -> Optional[str]:
    decoded = _decode_b64_text(value)
    return decoded if decoded and decoded.startswith("http") else None


def _decode_b64_text(value: str) -> Optional[str]:
    if not value:
        return None
    raw = value.strip().replace("-", "+").replace("_", "/")
    if not raw:
        return None
    padding = "=" * (-len(raw) % 4)
    try:
        decoded = base64.b64decode(raw + padding)
        text = decoded.decode("utf-8", errors="ignore").strip()
    except Exception:
        return None
    return text or None


def _extract_wrapped_media_url(url: str) -> Optional[str]:
    if not _is_absolute_http_url(url):
        return None

    parsed = urlparse(url)
    host = parsed.netloc.lower()

    if "storynavigation.com" in host:
        token = parsed.query.split("&", 1)[0]
        return _decode_urlsafe_b64(token)
    if "stories-cdn.fun" in host:
        token = parsed.path.strip("/")
        return _decode_urlsafe_b64(token)
    return None


def _infer_media_type_from_url(url: str) -> str:
    candidates: List[str] = [url]

    try:
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        if "uri" in qs and qs["uri"]:
            candidates.append(unquote(qs["uri"][0]))
    except Exception:
        pass

    wrapped = _extract_wrapped_media_url(url)
    if wrapped:
        candidates.append(wrapped)

    for candidate in candidates:
        lc = candidate.lower()
        if ".mp4" in lc or "/o1/" in lc or "/v/t2/" in lc:
            return "video"
        if any(ext in lc for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif")):
            return "image"
    return ""


def _extract_story_pk_from_url(download_url: str, *, _depth: int = 0) -> Optional[str]:
    if _depth > 4:
        return None
    if not isinstance(download_url, str) or not download_url:
        return None

    wrapped = _extract_wrapped_media_url(download_url)
    if wrapped and wrapped != download_url:
        nested_wrapped = _extract_story_pk_from_url(wrapped, _depth=_depth + 1)
        if nested_wrapped:
            return nested_wrapped

    if not _is_absolute_http_url(download_url):
        return None

    try:
        parsed = urlparse(download_url)
        qs = parse_qs(parsed.query)
    except Exception:
        return None

    for key in ("pk", "id", "story_id", "media_id", "media_pk"):
        if key in qs and qs[key]:
            candidate = str(qs[key][0]).strip()
            if candidate:
                return candidate

    if "ig_cache_key" in qs and qs["ig_cache_key"]:
        raw_key = unquote(str(qs["ig_cache_key"][0])).strip()
        if raw_key:
            first_token = raw_key.split(".", 1)[0].strip()
            for candidate in (_decode_b64_text(first_token), _decode_b64_text(raw_key), first_token, raw_key):
                if candidate:
                    normalized = str(candidate).strip()
                    if normalized:
                        return normalized

    if "uri" in qs and qs["uri"]:
        raw_uri = unquote(str(qs["uri"][0])).strip()
        if _is_absolute_http_url(raw_uri):
            nested_uri = _extract_story_pk_from_url(raw_uri, _depth=_depth + 1)
            if nested_uri:
                return nested_uri

    return None


def _extract_media_basename_from_url(download_url: str) -> Optional[str]:
    if not _is_absolute_http_url(download_url):
        return None
    try:
        parsed = urlparse(download_url)
    except Exception:
        return None

    basename = os.path.basename(parsed.path).strip().lower()
    if not basename:
        return None
    if basename.endswith(".jpeg"):
        basename = basename[:-5] + ".jpg"
    if any(basename.endswith(ext) for ext in MEDIA_EXTENSIONS):
        return basename
    return None


def _extract_media_fingerprint_legacy(download_url: str) -> str:
    try:
        wrapped = _extract_wrapped_media_url(download_url)
        if wrapped:
            return f"wrapped:{_extract_media_fingerprint_legacy(wrapped)}"

        parsed = urlparse(download_url)
        qs = parse_qs(parsed.query)

        if "uri" in qs and qs["uri"]:
            raw_uri = unquote(qs["uri"][0])
            return f"uri:{raw_uri}"
        if "filename" in qs and qs["filename"]:
            return f"filename:{qs['filename'][0]}"
        if parsed.query:
            return f"urlq:{parsed.netloc.lower()}{parsed.path}?{parsed.query}"
        if parsed.scheme in {"http", "https"} and parsed.netloc and parsed.path:
            return f"hostpath:{parsed.netloc.lower()}{parsed.path}"
    except Exception:
        pass

    return f"url:{download_url}"


def _extract_media_fingerprint_from_url(download_url: str) -> str:
    try:
        wrapped = _extract_wrapped_media_url(download_url)
        if wrapped and wrapped != download_url:
            return _extract_media_fingerprint_from_url(wrapped)

        if not _is_absolute_http_url(download_url):
            return _extract_media_fingerprint_legacy(download_url)

        parsed = urlparse(download_url)
        qs = parse_qs(parsed.query)

        if "uri" in qs and qs["uri"]:
            raw_uri = unquote(str(qs["uri"][0])).strip()
            if _is_absolute_http_url(raw_uri):
                return _extract_media_fingerprint_from_url(raw_uri)

        story_pk = _extract_story_pk_from_url(download_url)
        if story_pk:
            return f"pk:{story_pk}"

        if "filename" in qs and qs["filename"]:
            filename = os.path.basename(str(qs["filename"][0])).strip().lower()
            if filename.endswith(".jpeg"):
                filename = filename[:-5] + ".jpg"
            if filename:
                return f"filename:{filename}"

        basename = _extract_media_basename_from_url(download_url)
        if basename:
            return f"basename:{basename}"

        if parsed.netloc and parsed.path:
            stable_parts: List[str] = []
            for key in STABLE_MEDIA_QUERY_KEYS:
                if key in qs and qs[key]:
                    stable_parts.append(f"{key}={qs[key][0]}")
            if stable_parts:
                stable_qs = "&".join(stable_parts)
                return f"hostpath+qs:{parsed.netloc.lower()}{parsed.path}?{stable_qs}"
            return f"hostpath:{parsed.netloc.lower()}{parsed.path}"
    except Exception:
        pass

    return _extract_media_fingerprint_legacy(download_url)


def _build_candidate_fingerprints(item: dict, media_url: str) -> List[str]:
    candidates: List[str] = []

    story_pk = str(item.get("story_pk", "")).strip() if isinstance(item, dict) else ""
    if story_pk:
        candidates.append(f"pk:{story_pk}")

    explicit = str(item.get("media_fingerprint", "")).strip() if isinstance(item, dict) else ""
    if explicit:
        candidates.append(explicit)

    if media_url:
        candidates.append(_extract_media_fingerprint_from_url(media_url))
        candidates.append(_extract_media_fingerprint_legacy(media_url))

    out: List[str] = []
    seen: Set[str] = set()
    for candidate in candidates:
        normalized = str(candidate).strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        out.append(normalized)
    return out


def build_dedupe_key(*, category: str, username: str, media_fingerprint: str) -> str:
    raw = f"{category}|{username}|{media_fingerprint}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def normalize_categories(categories: Iterable[str]) -> List[str]:
    normalized = [str(category).strip().lower() for category in categories if str(category).strip()]
    if not normalized:
        raise ValueError("categories nao pode ser vazio")

    invalid = [category for category in normalized if category not in ALLOWED_CATEGORIES]
    if invalid:
        raise ValueError(f"categories invalidas: {invalid}. Permitidas: {sorted(ALLOWED_CATEGORIES)}")

    seen: Set[str] = set()
    out: List[str] = []
    for category in normalized:
        if category in seen:
            continue
        seen.add(category)
        out.append(category)
    return out


def _normalize_provider_preference(value: object) -> List[str]:
    raw = value if isinstance(value, list) else []
    out: List[str] = []
    for provider in raw:
        item = str(provider).strip().lower()
        if item in ALLOWED_STORY_PROVIDERS and item not in out:
            out.append(item)

    if not out:
        out = list(ALLOWED_STORY_PROVIDERS)

    for provider in ALLOWED_STORY_PROVIDERS:
        if provider not in out:
            out.append(provider)

    return out


def load_config(path: str | os.PathLike = "config.json") -> dict:
    config_path = Path(path)
    with config_path.open("r", encoding="utf-8") as file:
        cfg = json.load(file)

    cfg.setdefault("profiles", [])
    cfg.setdefault("output_dir", "./downloads")
    cfg.setdefault("state_dir", "./state")
    cfg.setdefault("log_dir", "./runs/logs")
    cfg.setdefault("categories", [MISSION_CATEGORY])
    cfg.setdefault("provider_preference", ["instasaved", "anonyig"])
    cfg.setdefault("headless", True)
    cfg.setdefault(
        "timeouts",
        {
            "page_load_ms": 30000,
            "download_ms": 30000,
            "download_retries": 4,
            "extract_retries": 2,
        },
    )
    cfg.setdefault(
        "operational",
        {
            "lock_file": ".stories_downloader.lock",
            "lock_stale_minutes": 180,
        },
    )

    cfg["categories"] = normalize_categories(cfg["categories"])
    cfg["provider_preference"] = _normalize_provider_preference(cfg.get("provider_preference"))

    if not isinstance(cfg["profiles"], list) or not all(isinstance(item, str) and item.strip() for item in cfg["profiles"]):
        raise ValueError("profiles deve ser uma lista de strings (usernames)")

    if not isinstance(cfg.get("timeouts"), dict):
        raise ValueError("timeouts deve ser um objeto (dict) no config.json")
    cfg["timeouts"].setdefault("download_retries", 4)
    cfg["timeouts"].setdefault("extract_retries", 2)

    if not isinstance(cfg.get("operational"), dict):
        raise ValueError("operational deve ser um objeto (dict) no config.json")
    cfg["operational"].setdefault("lock_file", ".stories_downloader.lock")
    cfg["operational"].setdefault("lock_stale_minutes", 180)

    return cfg


def ensure_project_dirs(cfg: dict) -> None:
    Path(cfg["output_dir"]).mkdir(parents=True, exist_ok=True)
    Path(cfg["state_dir"]).mkdir(parents=True, exist_ok=True)
    Path(cfg["log_dir"]).mkdir(parents=True, exist_ok=True)


def load_seen_keys(path: Path) -> Set[str]:
    if not path.exists():
        return set()

    try:
        with path.open("r", encoding="utf-8") as file:
            data = json.load(file)
    except Exception as exc:
        backup = path.with_suffix(path.suffix + f".corrupt.{int(time.time())}")
        try:
            path.replace(backup)
        except OSError:
            pass
        LOGGER.error("Estado invalido em %s (%s). Arquivo foi resetado.", path, exc)
        return set()

    if not isinstance(data, list):
        LOGGER.error("Estado invalido em %s (esperado: lista JSON). Arquivo sera resetado.", path)
        return set()

    return {str(item) for item in data}


def save_seen_keys(path: Path, keys: Set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(path.suffix + ".tmp")
    with temp_path.open("w", encoding="utf-8") as file:
        json.dump(sorted(keys), file, ensure_ascii=False, indent=2)
    temp_path.replace(path)

def _guess_extension(download_url: str, media_type: str = "") -> str:
    parsed = urlparse(download_url)
    path = parsed.path.lower()

    for ext in (".mp4", ".jpg", ".jpeg", ".png", ".webp", ".gif"):
        if path.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext

    qs = parse_qs(parsed.query)
    if "filename" in qs and qs["filename"]:
        filename = qs["filename"][0].lower()
        for ext in (".mp4", ".jpg", ".jpeg", ".png", ".webp", ".gif"):
            if filename.endswith(ext):
                return ".jpg" if ext == ".jpeg" else ext

    wrapped = _extract_wrapped_media_url(download_url)
    if wrapped:
        wrapped_path = urlparse(wrapped).path.lower()
        for ext in (".mp4", ".jpg", ".jpeg", ".png", ".webp", ".gif"):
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


def _dedupe_items(items: List[dict]) -> List[dict]:
    out: List[dict] = []
    seen_fingerprints: Set[str] = set()
    for item in items:
        url = item.get("download_url")
        if not isinstance(url, str) or not url:
            continue

        fingerprints = _build_candidate_fingerprints(item, url)
        if not fingerprints:
            continue
        if any(fp in seen_fingerprints for fp in fingerprints):
            continue

        item["media_fingerprint"] = fingerprints[0]
        for fp in fingerprints:
            seen_fingerprints.add(fp)
        out.append(item)
    return out


def _extract_items_instasaved_stories_api(*, username: str, timeout_s: int, retries: int) -> Tuple[List[dict], Optional[str]]:
    clean_username = _sanitize_username(username)
    if not clean_username:
        return [], "username invalido"

    session = requests.Session()
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    landing_url = f"https://instasaved.net/en/save-stories/{clean_username}"

    last_error: Optional[str] = None
    for attempt in range(1, max(1, retries) + 1):
        try:
            landing = session.get(
                landing_url,
                headers={"User-Agent": ua, "Referer": "https://instasaved.net/en"},
                timeout=timeout_s,
            )
            if landing.status_code != 200:
                last_error = f"instasaved landing status={landing.status_code}"
                raise RuntimeError(last_error)

            csrf = _extract_csrf_token(landing.text)
            if not csrf:
                last_error = "instasaved csrf ausente"
                raise RuntimeError(last_error)

            response = session.post(
                "https://instasaved.net/en/ajax/saver",
                headers={
                    "User-Agent": ua,
                    "Referer": landing_url,
                    "Content-Type": "application/json;charset=UTF-8",
                    "X-CSRF-TOKEN": csrf,
                    "X-Requested-With": "XMLHttpRequest",
                    "Accept": "application/json, text/plain, */*",
                },
                json={"type": "story", "username": clean_username, "origin_value": clean_username},
                timeout=timeout_s,
            )
            if response.status_code != 200:
                last_error = f"instasaved ajax status={response.status_code}"
                raise RuntimeError(last_error)

            data = response.json()
            medias = data.get("medias") if isinstance(data, dict) else None
            if not isinstance(medias, list):
                return [], "instasaved payload invalido"

            out: List[dict] = []
            for media in medias:
                if not isinstance(media, dict):
                    continue
                media_type = str(media.get("type", "")).lower()
                media_url = media.get("url")
                if (not isinstance(media_url, str) or not media_url) and media_type == "image":
                    media_url = media.get("preview")
                if not isinstance(media_url, str) or not _is_likely_media_url(media_url):
                    continue
                if not media_type:
                    media_type = _infer_media_type_from_url(media_url)
                story_pk = str(media.get("id") or "").strip()
                if not story_pk:
                    maybe_pk = _extract_story_pk_from_url(media_url)
                    story_pk = maybe_pk.strip() if isinstance(maybe_pk, str) else ""

                media_fingerprint = f"pk:{story_pk}" if story_pk else _extract_media_fingerprint_from_url(media_url)
                out.append(
                    {
                        "provider": "instasaved",
                        "category": MISSION_CATEGORY,
                        "username": clean_username,
                        "instagram_url": "",
                        "download_url": media_url,
                        "media_type": media_type,
                        "story_pk": story_pk,
                        "media_fingerprint": media_fingerprint,
                    }
                )

            return _dedupe_items(out), None
        except requests.RequestException as exc:
            last_error = f"instasaved request error: {exc}"
        except Exception as exc:
            last_error = str(exc)

        if attempt < max(1, retries):
            wait_s = min(5, 2 ** (attempt - 1))
            LOGGER.warning("Instasaved tentativa %s/%s falhou para @%s: %s", attempt, retries, clean_username, last_error)
            time.sleep(wait_s)

    return [], last_error or "instasaved desconhecido"

def _extract_items_from_anonyig_story_payload(payload: dict, username: str) -> List[dict]:
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, list):
        return []

    out: List[dict] = []
    clean_username = _sanitize_username(username)

    for story in result:
        if not isinstance(story, dict):
            continue

        media_url: Optional[str] = None
        media_type = ""
        story_pk = str(story.get("pk") or story.get("id") or "").strip()

        video_versions = story.get("video_versions")
        if isinstance(video_versions, list) and video_versions:
            first_video = video_versions[0] if isinstance(video_versions[0], dict) else None
            if isinstance(first_video, dict):
                candidate = first_video.get("url")
                if isinstance(candidate, str) and candidate:
                    media_url = candidate
                    media_type = "video"

        if not media_url:
            image_versions = story.get("image_versions2")
            candidates = image_versions.get("candidates") if isinstance(image_versions, dict) else None
            if isinstance(candidates, list) and candidates:
                first_image = candidates[0] if isinstance(candidates[0], dict) else None
                if isinstance(first_image, dict):
                    candidate = first_image.get("url")
                    if isinstance(candidate, str) and candidate:
                        media_url = candidate
                        media_type = "image"

        if not media_url:
            continue
        if not _is_likely_media_url(media_url):
            continue

        out.append(
            {
                "provider": "anonyig",
                "category": MISSION_CATEGORY,
                "username": clean_username,
                "instagram_url": "",
                "download_url": media_url,
                "media_type": media_type,
                "story_pk": story_pk,
                "media_fingerprint": (f"pk:{story_pk}" if story_pk else _extract_media_fingerprint_from_url(media_url)),
            }
        )

    return _dedupe_items(out)


def extract_items_anonyig_playwright(*, username: str, category: str, headless: bool, timeout_ms: int) -> List[dict]:
    if category != MISSION_CATEGORY:
        return []
    if sync_playwright is None:
        raise RuntimeError("Playwright nao esta instalado. Instale playwright e rode a instalacao do browser.")

    clean_username = _sanitize_username(username)
    if not clean_username:
        return []

    payloads: List[dict] = []

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=headless)
            page = browser.new_page()

            def on_response(response):
                if "/api/v1/instagram/stories" not in response.url:
                    return
                if response.request.resource_type not in {"xhr", "fetch"}:
                    return
                if response.status != 200:
                    return
                try:
                    body = response.json()
                except Exception:
                    return
                if isinstance(body, dict):
                    payloads.append(body)

            page.on("response", on_response)

            try:
                page.goto("https://anonyig.com/en1/", timeout=timeout_ms)
                page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
                page.wait_for_timeout(1200)

                search = page.locator("input").first
                search.fill(clean_username)
                search.press("Enter")

                page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
                page.wait_for_timeout(3500)

                clicked = False
                stories_btn = page.locator("button.tabs-component__button:has-text('stories')")
                if stories_btn.count() > 0:
                    try:
                        stories_btn.first.click(timeout=3000, force=True)
                        clicked = True
                    except Exception:
                        clicked = False

                if not clicked:
                    clicked = bool(
                        page.evaluate(
                            """() => {
                                const btns = Array.from(document.querySelectorAll('button.tabs-component__button'));
                                const stories = btns.find(b => (b.textContent || '').trim().toLowerCase() === 'stories');
                                if (!stories) return false;
                                stories.click();
                                return true;
                            }"""
                        )
                    )

                page.wait_for_timeout(4500)

                api_items: List[dict] = []
                for payload in payloads:
                    api_items.extend(_extract_items_from_anonyig_story_payload(payload, clean_username))

                if api_items:
                    return _dedupe_items(api_items)

                links = page.locator("a[href*='media.anonyig.com/get']")
                dom_items: List[dict] = []
                for idx in range(links.count()):
                    href = links.nth(idx).get_attribute("href")
                    if not href:
                        continue
                    candidate = urljoin(page.url, href)
                    if not _is_likely_media_url(candidate):
                        continue
                    dom_items.append(
                        {
                            "provider": "anonyig",
                            "category": MISSION_CATEGORY,
                            "username": clean_username,
                            "instagram_url": "",
                            "download_url": candidate,
                            "media_type": _infer_media_type_from_url(candidate),
                            "media_fingerprint": _extract_media_fingerprint_from_url(candidate),
                        }
                    )

                return _dedupe_items(dom_items)
            finally:
                browser.close()
    except KeyboardInterrupt:
        return []
    except Exception:
        return []


def extract_story_items(*, username: str, headless: bool, timeout_ms: int, providers: List[str], extract_retries: int) -> Tuple[List[dict], Dict[str, int], List[str]]:
    clean_username = _sanitize_username(username)
    timeout_s = max(5, int(timeout_ms / 1000))

    all_items: List[dict] = []
    provider_counts: Dict[str, int] = {}
    extractor_errors: List[str] = []

    for provider in providers:
        if provider == "instasaved":
            items, error = _extract_items_instasaved_stories_api(
                username=clean_username,
                timeout_s=timeout_s,
                retries=max(1, int(extract_retries)),
            )
            provider_counts[provider] = len(items)
            if error:
                extractor_errors.append(error)
            all_items.extend(items)
            continue

        if provider == "anonyig":
            try:
                items = extract_items_anonyig_playwright(
                    username=clean_username,
                    category=MISSION_CATEGORY,
                    headless=headless,
                    timeout_ms=timeout_ms,
                )
                provider_counts[provider] = len(items)
                all_items.extend(items)
            except Exception as exc:
                provider_counts[provider] = 0
                extractor_errors.append(f"anonyig error: {exc}")

    return _dedupe_items(all_items), provider_counts, extractor_errors


# Compatibility wrappers kept for existing scripts/tests.
def extract_items_instasaved(*, username: str, category: str, timeout_s: int) -> List[dict]:
    if category != MISSION_CATEGORY:
        return []
    items, _ = _extract_items_instasaved_stories_api(username=username, timeout_s=timeout_s, retries=2)
    return items


def extract_items_with_fallback(*, username: str, category: str, headless: bool, timeout_ms: int) -> List[dict]:
    if category != MISSION_CATEGORY:
        return []
    items, _, _ = extract_story_items(
        username=username,
        headless=headless,
        timeout_ms=timeout_ms,
        providers=list(ALLOWED_STORY_PROVIDERS),
        extract_retries=2,
    )
    return items


def extract_items_with_fallback_and_links(
    *,
    username: str,
    category: str,
    headless: bool,
    timeout_ms: int,
    instasaved_fallback_links: Dict[str, Dict[str, str]],
) -> List[dict]:
    _ = instasaved_fallback_links
    return extract_items_with_fallback(username=username, category=category, headless=headless, timeout_ms=timeout_ms)


@contextmanager
def _exclusive_lock(lock_path: Path, stale_minutes: int):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    stale_seconds = max(60, int(stale_minutes) * 60)

    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                age = time.time() - lock_path.stat().st_mtime
            except OSError:
                age = 0

            if age > stale_seconds:
                LOGGER.warning("Lock antigo detectado (%s). Removendo lock stale.", lock_path)
                try:
                    lock_path.unlink()
                except OSError:
                    pass
                continue

            raise RuntimeError(f"Ja existe uma execucao em andamento (lock: {lock_path})")

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump({"pid": os.getpid(), "created_at": _utc_now_iso()}, file)
        yield
    finally:
        try:
            lock_path.unlink()
        except OSError:
            pass

def _write_run_report(log_dir: Path, report: dict) -> Path:
    report_path = log_dir / f"stories_run_{report['run_id']}.json"
    temp_path = report_path.with_suffix(report_path.suffix + ".tmp")
    with temp_path.open("w", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    temp_path.replace(report_path)
    return report_path


def main() -> int:
    cfg = load_config("config.json")
    ensure_project_dirs(cfg)

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_file = _configure_logging(Path(cfg["log_dir"]), run_id)

    configured_categories = cfg["categories"]
    categories = [MISSION_CATEGORY]
    if configured_categories != categories:
        LOGGER.warning("Modo missao principal ativo: somente '%s' sera processado.", MISSION_CATEGORY)

    timeout_ms = int(cfg["timeouts"].get("page_load_ms", 30000))
    download_timeout_s = max(5, int(cfg["timeouts"].get("download_ms", 30000) / 1000))
    download_retries = int(cfg["timeouts"].get("download_retries", 4))
    extract_retries = int(cfg["timeouts"].get("extract_retries", 2))

    providers = _normalize_provider_preference(cfg.get("provider_preference"))
    output_dir = Path(cfg["output_dir"]).resolve()
    state_dir = Path(cfg["state_dir"]).resolve()

    lock_file = str(cfg["operational"].get("lock_file", ".stories_downloader.lock"))
    lock_stale_minutes = int(cfg["operational"].get("lock_stale_minutes", 180))
    lock_path = state_dir / lock_file

    run_started = _utc_now_iso()
    profile_stats: List[ProfileRunStats] = []

    LOGGER.info("Run iniciado. providers=%s log=%s", providers, log_file)

    try:
        with _exclusive_lock(lock_path, lock_stale_minutes):
            for username in cfg["profiles"]:
                clean_username = _sanitize_username(username)
                if not clean_username:
                    LOGGER.error("Username invalido no config: %r", username)
                    continue

                stats = ProfileRunStats(username=clean_username, started_at=_utc_now_iso())
                seen_path = state_dir / f"{clean_username}_{MISSION_CATEGORY}_seen.json"
                seen = load_seen_keys(seen_path)

                extracted_items, provider_counts, extractor_errors = extract_story_items(
                    username=clean_username,
                    headless=bool(cfg.get("headless", True)),
                    timeout_ms=timeout_ms,
                    providers=providers,
                    extract_retries=extract_retries,
                )

                stats.providers = provider_counts
                stats.extractor_errors = extractor_errors
                stats.extracted = len(extracted_items)

                for item in extracted_items:
                    media_url = item.get("download_url")
                    if not isinstance(media_url, str) or not media_url:
                        continue

                    fingerprints = _build_candidate_fingerprints(item, media_url)
                    if not fingerprints:
                        continue
                    dedupe_keys = [
                        build_dedupe_key(
                            category=MISSION_CATEGORY,
                            username=clean_username,
                            media_fingerprint=fingerprint,
                        )
                        for fingerprint in fingerprints
                    ]
                    if any(key in seen for key in dedupe_keys):
                        stats.skipped_seen += 1
                        continue

                    now = datetime.now()
                    day_folder = output_dir / clean_username / MISSION_CATEGORY / now.strftime("%Y-%m-%d")
                    timestamp = now.strftime("%Y-%m-%d_%H-%M-%S-%f")
                    ext = _guess_extension(media_url, str(item.get("media_type", "")))
                    filename = f"{clean_username}_{MISSION_CATEGORY}_{timestamp}{ext}"

                    ok = download_file(
                        media_url,
                        str(day_folder),
                        filename,
                        timeout_s=download_timeout_s,
                        retries=download_retries,
                    )
                    if ok:
                        for key in dedupe_keys:
                            seen.add(key)
                        stats.downloaded += 1
                    else:
                        stats.failed_downloads += 1

                save_seen_keys(seen_path, seen)
                stats.finished_at = _utc_now_iso()
                profile_stats.append(stats)

                LOGGER.info(
                    "%s | %s: extraidos=%s provedores=%s novos=%s skipped=%s falhas=%s",
                    clean_username,
                    MISSION_CATEGORY,
                    stats.extracted,
                    stats.providers,
                    stats.downloaded,
                    stats.skipped_seen,
                    stats.failed_downloads,
                )
    except RuntimeError as exc:
        LOGGER.error("Execucao abortada: %s", exc)
        return 2

    total_extracted = sum(item.extracted for item in profile_stats)
    total_downloaded = sum(item.downloaded for item in profile_stats)
    total_skipped = sum(item.skipped_seen for item in profile_stats)
    total_failed = sum(item.failed_downloads for item in profile_stats)

    run_finished = _utc_now_iso()
    report = {
        "run_id": run_id,
        "started_at": run_started,
        "finished_at": run_finished,
        "mission_category": MISSION_CATEGORY,
        "profiles": [asdict(item) for item in profile_stats],
        "totals": {
            "profiles": len(profile_stats),
            "extracted": total_extracted,
            "downloaded": total_downloaded,
            "skipped_seen": total_skipped,
            "failed_downloads": total_failed,
        },
        "providers": providers,
        "log_file": str(log_file),
    }

    report_path = _write_run_report(Path(cfg["log_dir"]), report)
    if total_extracted == 0 and cfg["profiles"]:
        LOGGER.warning("Nenhuma midia extraida nesta execucao. Verifique provedores/rede.")

    LOGGER.info(
        "Processo finalizado. extraidos=%s novos=%s skipped=%s falhas=%s report=%s",
        total_extracted,
        total_downloaded,
        total_skipped,
        total_failed,
        report_path,
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
