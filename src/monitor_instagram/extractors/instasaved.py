import time
from typing import List, Optional, Tuple

import requests

from ..config_runtime import MISSION_CATEGORY
from .common import (
    _dedupe_items,
    _extract_csrf_token,
    _extract_media_fingerprint_from_url,
    _extract_story_pk_from_url,
    _infer_media_type_from_url,
    _is_likely_media_url,
    _sanitize_username,
)
from .diagnostics import format_provider_exception, format_provider_failure, sanitize_provider_message
from ..reporting import LOGGER


def _extract_items_from_instasaved_story_payload(payload: object, username: str) -> Tuple[List[dict], Optional[str]]:
    clean_username = _sanitize_username(username)
    if not clean_username:
        return [], "username invalido"

    medias = payload.get("medias") if isinstance(payload, dict) else None
    if not isinstance(medias, list):
        return [], _classify_instasaved_payload_failure(payload)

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
                "source": "instasaved_api_stories",
                "username": clean_username,
                "instagram_url": "",
                "download_url": media_url,
                "media_type": media_type,
                "story_pk": story_pk,
                "media_fingerprint": media_fingerprint,
            }
        )

    return _dedupe_items(out), None


def _classify_instasaved_payload_failure(payload: object) -> str:
    message = _extract_instasaved_payload_message(payload)
    message_lc = message.lower()
    if any(marker in message_lc for marker in ("not found", "doesn't exist", "does not exist", "no user")):
        return format_provider_failure("instasaved", "payload", "ProfileNotFound", "not_found", message)
    return format_provider_failure("instasaved", "payload", "InvalidPayload", "provider_error", message)


def _extract_instasaved_payload_message(payload: object) -> str:
    if not isinstance(payload, dict):
        return f"invalid payload type={type(payload).__name__}; expected object with medias list"
    for key in ("error", "message", "detail"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return sanitize_provider_message(value)
    return f"invalid payload keys={sorted(str(key) for key in payload)}; expected medias list"


def extract_items_instasaved_stories_api(*, username: str, timeout_s: int, retries: int) -> Tuple[List[dict], Optional[str]]:
    clean_username = _sanitize_username(username)
    if not clean_username:
        return [], "username invalido"

    session = requests.Session()
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    landing_url = f"https://instasaved.net/en/save-stories/{clean_username}"

    last_error: Optional[str] = None
    for attempt in range(1, max(1, retries) + 1):
        stage = "landing_request"
        try:
            landing = session.get(
                landing_url,
                headers={"User-Agent": ua, "Referer": "https://instasaved.net/en"},
                timeout=timeout_s,
            )
            if landing.status_code != 200:
                last_error = format_provider_failure(
                    "instasaved", "landing_response", "HttpStatus", "provider_error", f"status={landing.status_code}"
                )
                raise RuntimeError(last_error)

            csrf = _extract_csrf_token(landing.text)
            if not csrf:
                last_error = format_provider_failure(
                    "instasaved", "landing_parse", "MissingCsrf", "blocked", "csrf token absent"
                )
                raise RuntimeError(last_error)

            stage = "ajax_request"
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
                last_error = format_provider_failure(
                    "instasaved", "ajax_response", "HttpStatus", "provider_error", f"status={response.status_code}"
                )
                raise RuntimeError(last_error)

            stage = "payload_parse"
            data = response.json()
            return _extract_items_from_instasaved_story_payload(data, clean_username)
        except requests.RequestException as exc:
            last_error = format_provider_exception("instasaved", stage, exc)
        except Exception as exc:
            if not last_error or str(exc) != last_error:
                last_error = format_provider_exception("instasaved", stage, exc)

        if attempt < max(1, retries):
            wait_s = min(5, 2 ** (attempt - 1))
            LOGGER.warning("Instasaved tentativa %s/%s falhou para @%s: %s", attempt, retries, clean_username, last_error)
            time.sleep(wait_s)

    return [], last_error or format_provider_failure(
        "instasaved", "unknown", "UnknownFailure", "provider_error", "provider returned no diagnostic"
    )
