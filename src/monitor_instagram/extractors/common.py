import base64
import hashlib
import os
import re
from typing import List, Optional, Set
from urllib.parse import parse_qs, unquote, urlparse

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
    "sssinstagram.com",
    "media.sssinstagram.com",
    "stories-cdn.fun",
)

MEDIA_EXTENSIONS = (".mp4", ".jpg", ".jpeg", ".png", ".webp", ".gif")
STABLE_MEDIA_QUERY_KEYS = ("uri", "filename", "id", "pk", "story_id", "media_id", "media_pk", "ig_cache_key")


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

    if any(ext in blob for ext in MEDIA_EXTENSIONS):
        return True
    if "proxy?url=" in blob or "uri=" in parsed.query.lower() or "/get?" in blob:
        return True
    if any(token in host for token in KNOWN_MEDIA_HOST_TOKENS):
        return True
    return False


_VALID_USERNAME_RE = re.compile(r"^[A-Za-z0-9._]{1,30}$")


def is_valid_instagram_username(username: str) -> bool:
    """Return True when username matches Instagram handle rules without path traversal."""
    return bool(_VALID_USERNAME_RE.match(username)) and username not in {".", ".."} and ".." not in username


def _sanitize_username(raw: str) -> str:
    value = str(raw or "").strip().replace(" ", "")
    value = value.lstrip("@")
    if "instagram.com/" in value:
        parsed = urlparse(value if value.startswith("http") else f"https://{value}")
        parts = [part for part in parsed.path.split("/") if part]
        if parts:
            value = parts[-1]
    cleaned = value.strip("/")
    return cleaned if is_valid_instagram_username(cleaned) else ""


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
        if any(ext in lc for ext in MEDIA_EXTENSIONS):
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
