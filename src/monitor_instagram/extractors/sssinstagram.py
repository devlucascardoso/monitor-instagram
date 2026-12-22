from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from ..config_runtime import MISSION_CATEGORY
from ..highlights import HIGHLIGHTS_CATEGORY, HighlightMediaItem
from ..posts import POSTS_CATEGORY, PostMediaItem
from ..reels import REELS_CATEGORY, ReelMediaItem
from .common import (
    _dedupe_items,
    _extract_media_fingerprint_from_url,
    _infer_media_type_from_url,
    _is_likely_media_url,
    _sanitize_username,
)
from .diagnostics import format_provider_exception, format_provider_failure

try:
    from playwright.sync_api import sync_playwright
except Exception:
    sync_playwright = None

SSSINSTAGRAM_URL = "https://sssinstagram.com/story-saver"
SSSINSTAGRAM_API_HOST = "api-wh.sssinstagram.com"
SSSINSTAGRAM_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def _pick_sssinstagram_url(item: dict) -> str:
    for key in ("url", "urlDownloadable", "urlWrapped", "thumbnailUrl", "thumbnailUrlDownloadable"):
        candidate = item.get(key)
        if isinstance(candidate, str) and candidate.strip() and _is_likely_media_url(candidate.strip()):
            return candidate.strip()
    return ""


def _parse_sssinstagram_taken_at(raw: object) -> Optional[datetime]:
    if isinstance(raw, bool) or raw in (None, ""):
        return None
    if isinstance(raw, (int, float)):
        return datetime.fromtimestamp(raw, tz=timezone.utc)
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _is_within_lookback(taken_at: Optional[datetime], posts_config: dict, now_utc: datetime) -> bool:
    if taken_at is None:
        return bool(posts_config.get("download_unknown_date", False))
    lookback_days = int(posts_config.get("lookback_days", 3))
    return taken_at >= now_utc - timedelta(days=lookback_days)


def _build_sssinstagram_story_item(raw: object, username: str) -> Optional[dict]:
    if not isinstance(raw, dict):
        return None
    media_url = _pick_sssinstagram_url(raw)
    if not media_url:
        return None
    raw_type = str(raw.get("type") or "").strip().lower()
    media_type = raw_type if raw_type in {"image", "video"} else _infer_media_type_from_url(media_url)
    story_pk = str(raw.get("id") or "").strip()
    fingerprint = f"pk:{story_pk}" if story_pk else _extract_media_fingerprint_from_url(media_url)
    return {
        "provider": "sssinstagram",
        "category": MISSION_CATEGORY,
        "source": "sssinstagram_api_stories",
        "username": username,
        "instagram_url": "",
        "download_url": media_url,
        "media_type": media_type,
        "story_pk": story_pk,
        "media_fingerprint": fingerprint,
    }


def _parse_sssinstagram_stories(payload: object, username: str) -> Tuple[List[dict], Optional[str]]:
    clean_username = _sanitize_username(username)
    if not isinstance(payload, dict) or not isinstance(payload.get("result"), dict):
        return [], format_provider_failure(
            "sssinstagram", "stories_payload", "InvalidPayload", "provider_error", "expected result object"
        )
    raw_items = payload["result"].get("items")
    if raw_items is None:
        return [], None
    if not isinstance(raw_items, list):
        return [], format_provider_failure(
            "sssinstagram", "stories_payload", "InvalidPayload", "provider_error", "expected items list"
        )
    out = [item for raw in raw_items if (item := _build_sssinstagram_story_item(raw, clean_username)) is not None]
    return _dedupe_items(out), None


def _extract_sssinstagram_usernames(values: object) -> List[str]:
    if not isinstance(values, list):
        return []
    out: List[str] = []
    for entry in values:
        name = entry.get("username") if isinstance(entry, dict) else entry
        if isinstance(name, str) and name.strip() and name.strip() not in out:
            out.append(name.strip())
    return out


def _expand_sssinstagram_post(node: dict, username: str, taken_at_iso: str) -> List[PostMediaItem]:
    post_id = str(node.get("id") or "").strip()
    if not post_id:
        return []
    media_list = node.get("media")
    if not isinstance(media_list, list) or not media_list:
        media_list = [node]
    owner_obj = node.get("owner") if isinstance(node.get("owner"), dict) else {}
    owner = str(owner_obj.get("username") or "").strip()
    coauthors = _extract_sssinstagram_usernames(node.get("coauthors"))
    shortcode = str(node.get("shortcode") or "").strip()
    permalink = str(node.get("permalink") or "").strip()
    caption = str(node.get("caption") or "").strip()
    out: List[PostMediaItem] = []
    for idx, media in enumerate(media_list, start=1):
        if not isinstance(media, dict):
            continue
        url = _pick_sssinstagram_url(media)
        if not url:
            continue
        raw_type = str(media.get("type") or "").strip().lower()
        media_type = raw_type if raw_type in {"image", "video"} else _infer_media_type_from_url(url)
        item: PostMediaItem = {
            "provider": "sssinstagram",
            "category": POSTS_CATEGORY,
            "username": username,
            "post_id": post_id,
            "media_index": idx,
            "taken_at": taken_at_iso,
            "instagram_url": permalink,
            "download_url": url,
            "media_type": media_type,
            "media_fingerprint": f"post:{post_id}:{idx}",
            "caption": caption,
            "shortcode": shortcode,
        }
        if owner:
            item["owner"] = owner
        if coauthors:
            item["coauthors"] = coauthors
        out.append(item)
    return out


def _parse_sssinstagram_posts(
    payload: object,
    username: str,
    posts_config: dict,
    reference_now: Optional[datetime] = None,
) -> Tuple[List[PostMediaItem], Optional[str]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("result"), dict):
        return [], format_provider_failure(
            "sssinstagram", "posts_payload", "InvalidPayload", "provider_error", "expected result object"
        )
    raw_items = payload["result"].get("items")
    if not isinstance(raw_items, list):
        return [], format_provider_failure(
            "sssinstagram", "posts_payload", "InvalidPayload", "provider_error", "expected items list"
        )
    now_utc = reference_now or datetime.now(timezone.utc)
    max_items = max(1, int(posts_config.get("max_items_per_profile", 30)))
    clean_username = _sanitize_username(username)
    out: List[PostMediaItem] = []
    for node in raw_items:
        if not isinstance(node, dict):
            continue
        taken_at = _parse_sssinstagram_taken_at(node.get("takenAt"))
        if not _is_within_lookback(taken_at, posts_config, now_utc):
            continue
        taken_at_iso = taken_at.isoformat().replace("+00:00", "Z") if taken_at else ""
        out.extend(_expand_sssinstagram_post(node, clean_username, taken_at_iso))
        if len(out) >= max_items:
            return out[:max_items], None
    return out, None


def _click_stories_tab(page: object, timeout_ms: int) -> None:
    btn = page.locator("button").filter(has_text="STORIES").first
    btn.wait_for(state="visible", timeout=min(15000, max(5000, timeout_ms)))
    btn.click(timeout=5000)
    page.wait_for_timeout(6000)


def _capture_sssinstagram_payloads(
    *, username: str, headless: bool, timeout_ms: int, click_stories: bool
) -> Tuple[Dict[str, object], Optional[str]]:
    if sync_playwright is None:
        return {}, format_provider_failure(
            "sssinstagram", "dependency", "PlaywrightMissing", "provider_error", "playwright not installed"
        )
    captured: Dict[str, object] = {}
    stage = "browser_launch"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=headless)
            context = browser.new_context(user_agent=SSSINSTAGRAM_UA)
            page = context.new_page()

            def _on_response(resp: object) -> None:
                if SSSINSTAGRAM_API_HOST not in resp.url:
                    return
                key = resp.url.rsplit("/", 1)[-1].split("?", 1)[0]
                if resp.status == 200:
                    try:
                        captured[key] = resp.json()
                    except Exception:
                        pass

            page.on("response", _on_response)
            stage = "navigate"
            page.goto(SSSINSTAGRAM_URL, timeout=timeout_ms, wait_until="domcontentloaded")
            page.wait_for_timeout(2000)
            stage = "search"
            inp = page.locator('input[type="text"], input[type="search"], input[type="url"], input:not([type])').first
            inp.fill(username, timeout=min(10000, timeout_ms))
            page.keyboard.press("Enter")
            page.wait_for_timeout(7000)
            if click_stories and "stories" not in captured:
                stage = "stories_tab"
                _click_stories_tab(page, timeout_ms)
            browser.close()
        return captured, None
    except Exception as exc:
        return captured, format_provider_exception("sssinstagram", stage, exc)


def _check_sssinstagram_user_info(captured: Dict[str, object], username: str) -> Optional[str]:
    user_info = captured.get("userInfo")
    if not isinstance(user_info, dict):
        return None
    result = user_info.get("result")
    if result is None:
        return format_provider_failure(
            "sssinstagram", "profile_lookup", "ProfileNotFound", "not_found", f"profile @{username} not found"
        )
    if isinstance(result, dict) and result.get("isPrivate"):
        return format_provider_failure(
            "sssinstagram", "profile_lookup", "PrivateProfile", "private", f"profile @{username} is private"
        )
    return None


def extract_items_sssinstagram_stories_playwright(
    *, username: str, headless: bool, timeout_ms: int
) -> Tuple[List[dict], Optional[str]]:
    """Extract active stories for a public profile using sssinstagram.com.

    Example: items, err = extract_items_sssinstagram_stories_playwright(username="alice", headless=True, timeout_ms=30000)
    """
    clean_username = _sanitize_username(username)
    if not clean_username:
        return [], "username invalido"
    captured, err = _capture_sssinstagram_payloads(
        username=clean_username, headless=headless, timeout_ms=timeout_ms, click_stories=True
    )
    if err and "stories" not in captured:
        return [], err
    profile_err = _check_sssinstagram_user_info(captured, clean_username)
    if profile_err:
        return [], profile_err
    if "stories" not in captured:
        return [], format_provider_failure(
            "sssinstagram", "api_capture", "MissingApiResponse", "empty_unverified", "stories response not captured"
        )
    return _parse_sssinstagram_stories(captured["stories"], clean_username)


def extract_items_sssinstagram_posts_playwright(
    *,
    username: str,
    posts_config: dict,
    headless: bool,
    timeout_ms: int,
    reference_now: Optional[datetime] = None,
) -> Tuple[List[PostMediaItem], Optional[str]]:
    """Extract recent posts for a public profile using sssinstagram.com.

    Example: items, err = extract_items_sssinstagram_posts_playwright(username="alice", posts_config={"lookback_days": 3}, headless=True, timeout_ms=30000)
    """
    clean_username = _sanitize_username(username)
    if not clean_username:
        return [], "username invalido"
    captured, err = _capture_sssinstagram_payloads(
        username=clean_username, headless=headless, timeout_ms=timeout_ms, click_stories=False
    )
    if err and "posts" not in captured:
        return [], err
    profile_err = _check_sssinstagram_user_info(captured, clean_username)
    if profile_err:
        return [], profile_err
    if "posts" not in captured:
        return [], format_provider_failure(
            "sssinstagram", "api_capture", "MissingApiResponse", "empty_unverified", "posts response not captured"
        )
    return _parse_sssinstagram_posts(captured["posts"], clean_username, posts_config, reference_now=reference_now)


def _parse_sssinstagram_reels(
    payload: object,
    username: str,
    reels_config: dict,
    reference_now: Optional[datetime] = None,
) -> Tuple[List[ReelMediaItem], Optional[str]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("result"), dict):
        return [], format_provider_failure(
            "sssinstagram", "reels_payload", "InvalidPayload", "provider_error", "expected result object"
        )
    raw_items = payload["result"].get("items")
    if not isinstance(raw_items, list):
        return [], format_provider_failure(
            "sssinstagram", "reels_payload", "InvalidPayload", "provider_error", "expected items list"
        )
    now_utc = reference_now or datetime.now(timezone.utc)
    max_items = max(1, int(reels_config.get("max_items_per_profile", 30)))
    clean_username = _sanitize_username(username)
    out: List[ReelMediaItem] = []
    for node in raw_items:
        if not isinstance(node, dict):
            continue
        product_type = str(node.get("productType") or "").strip().lower()
        permalink = str(node.get("permalink") or "").strip()
        is_clip = product_type == "clips" or "/reel/" in permalink.lower()
        if not is_clip:
            continue
        taken_at = _parse_sssinstagram_taken_at(node.get("takenAt"))
        if not _is_within_lookback(taken_at, reels_config, now_utc):
            continue
        media_list = node.get("media") if isinstance(node.get("media"), list) and node.get("media") else [node]
        video_url = _pick_sssinstagram_url(media_list[0]) if isinstance(media_list[0], dict) else ""
        reel_id = str(node.get("id") or "").strip()
        if not video_url or not reel_id:
            continue
        owner_obj = node.get("owner") if isinstance(node.get("owner"), dict) else {}
        owner = str(owner_obj.get("username") or clean_username).strip() or clean_username
        coauthors = _extract_sssinstagram_usernames(node.get("coauthors"))
        authors = list(dict.fromkeys([owner, *coauthors, clean_username]))
        out.append(
            {
                "provider": "sssinstagram",
                "category": REELS_CATEGORY,
                "username": clean_username,
                "reel_id": reel_id,
                "taken_at": taken_at.isoformat().replace("+00:00", "Z") if taken_at else "",
                "instagram_url": permalink,
                "download_url": video_url,
                "media_type": "video",
                "media_fingerprint": f"reel:{reel_id}",
                "caption": str(node.get("caption") or "").strip(),
                "shortcode": str(node.get("shortcode") or "").strip(),
                "owner": owner,
                "coauthors": coauthors,
                "authors": authors,
            }
        )
        if len(out) >= max_items:
            return _dedupe_items(out)[:max_items], None
    return _dedupe_items(out), None


def _parse_sssinstagram_highlights(
    albums_payload: object,
    stories_by_album_id: Dict[str, object],
    username: str,
    *,
    max_albums: int = 10,
    max_items: int = 50,
) -> List[HighlightMediaItem]:
    if not isinstance(albums_payload, dict) or not isinstance(albums_payload.get("result"), dict):
        return []
    raw_albums = albums_payload["result"].get("items")
    if not isinstance(raw_albums, list):
        return []
    clean_username = _sanitize_username(username)
    out: List[HighlightMediaItem] = []
    for album in raw_albums[: max(1, max_albums)]:
        if not isinstance(album, dict):
            continue
        highlight_id = str(album.get("id") or "").strip()
        if not highlight_id:
            continue
        title = str(album.get("title") or "").strip()
        cover_url = _pick_sssinstagram_url({"url": album.get("coverImageUrlDownloadable") or album.get("coverImageUrl")})
        owner_obj = album.get("owner") if isinstance(album.get("owner"), dict) else {}
        owner = str(owner_obj.get("username") or clean_username).strip() or clean_username
        st_payload = stories_by_album_id.get(highlight_id)
        raw_items = (
            st_payload["result"].get("items")
            if isinstance(st_payload, dict) and isinstance(st_payload.get("result"), dict)
            else None
        )
        if not isinstance(raw_items, list):
            continue
        for raw_item in raw_items:
            if not isinstance(raw_item, dict):
                continue
            media_url = _pick_sssinstagram_url(raw_item)
            item_id = str(raw_item.get("id") or "").strip()
            if not media_url or not item_id:
                continue
            raw_type = str(raw_item.get("type") or "").strip().lower()
            media_type = raw_type if raw_type in {"image", "video"} else _infer_media_type_from_url(media_url)
            taken_at = _parse_sssinstagram_taken_at(raw_item.get("takenAt"))
            out.append(
                {
                    "provider": "sssinstagram",
                    "category": HIGHLIGHTS_CATEGORY,
                    "username": clean_username,
                    "highlight_id": highlight_id,
                    "title": title,
                    "cover_url": cover_url,
                    "owner": owner,
                    "item_id": item_id,
                    "taken_at": taken_at.isoformat().replace("+00:00", "Z") if taken_at else "",
                    "download_url": media_url,
                    "media_type": media_type or "image",
                    "media_fingerprint": f"highlight:{highlight_id}:{item_id}",
                }
            )
            if len(out) >= max_items:
                return _dedupe_items(out)[:max_items]
    return _dedupe_items(out)


def _capture_sssinstagram_highlights(
    *, username: str, headless: bool, timeout_ms: int, max_albums: int
) -> Tuple[Dict[str, object], Dict[str, object], Optional[str]]:
    if sync_playwright is None:
        return {}, {}, format_provider_failure(
            "sssinstagram", "dependency", "PlaywrightMissing", "provider_error", "playwright not installed"
        )
    captured: Dict[str, object] = {}
    stories_by_album: Dict[str, object] = {}
    last_album_stories: List[object] = []
    stage = "browser_launch"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=headless)
            context = browser.new_context(user_agent=SSSINSTAGRAM_UA)
            page = context.new_page()

            def _on_response(resp: object) -> None:
                if SSSINSTAGRAM_API_HOST not in resp.url or resp.status != 200:
                    return
                key = resp.url.rsplit("/", 1)[-1].split("?", 1)[0]
                try:
                    body = resp.json()
                except Exception:
                    return
                if key == "highlightStories":
                    last_album_stories.append(body)
                else:
                    captured[key] = body

            page.on("response", _on_response)
            stage = "navigate"
            page.goto(SSSINSTAGRAM_URL, timeout=timeout_ms, wait_until="domcontentloaded")
            page.wait_for_timeout(2000)
            stage = "search"
            inp = page.locator('input[type="text"], input[type="search"], input[type="url"], input:not([type])').first
            inp.fill(username, timeout=min(10000, timeout_ms))
            page.keyboard.press("Enter")
            page.wait_for_timeout(7000)
            stage = "highlights_tab"
            hl_btn = page.locator("button").filter(has_text="HIGHLIGHTS").first
            hl_btn.wait_for(state="visible", timeout=min(15000, max(5000, timeout_ms)))
            hl_btn.click(timeout=5000)
            page.wait_for_timeout(5000)
            hl_payload = captured.get("highlights")
            raw_albums = (
                hl_payload["result"].get("items")
                if isinstance(hl_payload, dict) and isinstance(hl_payload.get("result"), dict)
                else []
            )
            stage = "highlight_stories"
            cards = page.locator("li.highlights-component__highlight")
            count = min(max(1, max_albums), len(raw_albums) if isinstance(raw_albums, list) else 0, cards.count())
            for idx in range(count):
                album = raw_albums[idx]
                hid = str(album.get("id") or "").strip() if isinstance(album, dict) else ""
                if not hid:
                    continue
                before = len(last_album_stories)
                cards.nth(idx).click(timeout=5000)
                page.wait_for_timeout(4500)
                if len(last_album_stories) > before:
                    stories_by_album[hid] = last_album_stories[-1]
            browser.close()
        return captured, stories_by_album, None
    except Exception as exc:
        return captured, stories_by_album, format_provider_exception("sssinstagram", stage, exc)


def extract_items_sssinstagram_reels_playwright(
    *,
    username: str,
    reels_config: dict,
    headless: bool,
    timeout_ms: int,
    reference_now: Optional[datetime] = None,
) -> Tuple[List[ReelMediaItem], Optional[str]]:
    """Extract recent reels (productType=='clips') from sssinstagram.com posts v2 API."""
    clean_username = _sanitize_username(username)
    if not clean_username:
        return [], "username invalido"
    captured, err = _capture_sssinstagram_payloads(
        username=clean_username, headless=headless, timeout_ms=timeout_ms, click_stories=False
    )
    if err and "posts" not in captured:
        return [], err
    profile_err = _check_sssinstagram_user_info(captured, clean_username)
    if profile_err:
        return [], profile_err
    if "posts" not in captured:
        return [], format_provider_failure(
            "sssinstagram", "api_capture", "MissingApiResponse", "empty_unverified", "posts response not captured for reels"
        )
    return _parse_sssinstagram_reels(captured["posts"], clean_username, reels_config, reference_now=reference_now)


def extract_items_sssinstagram_highlights_playwright(
    *, username: str, highlights_config: dict, headless: bool, timeout_ms: int
) -> Tuple[List[HighlightMediaItem], Optional[str]]:
    """Extract public highlight albums and stories using sssinstagram.com."""
    clean_username = _sanitize_username(username)
    if not clean_username:
        return [], "username invalido"
    max_albums = max(1, int(highlights_config.get("max_albums_per_profile", 10)))
    max_items = max(1, int(highlights_config.get("max_items_per_profile", 50)))
    captured, stories_by_album, err = _capture_sssinstagram_highlights(
        username=clean_username, headless=headless, timeout_ms=timeout_ms, max_albums=max_albums
    )
    if err and "highlights" not in captured:
        return [], err
    profile_err = _check_sssinstagram_user_info(captured, clean_username)
    if profile_err:
        return [], profile_err
    if "highlights" not in captured:
        return [], format_provider_failure(
            "sssinstagram", "api_capture", "MissingApiResponse", "empty_unverified", "highlights response not captured"
        )
    return _parse_sssinstagram_highlights(
        captured["highlights"], stories_by_album, clean_username, max_albums=max_albums, max_items=max_items
    ), None
