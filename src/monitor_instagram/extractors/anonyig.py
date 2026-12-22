import sys
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple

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

def _extract_error_message_from_anonyig_payload(payload: object) -> Optional[str]:
    if not isinstance(payload, dict):
        return None
    for key in ("error", "message", "detail", "msg"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _extract_anonyig_v2_media_url(item: dict) -> Tuple[Optional[str], str]:
    raw_type = str(item.get("type") or "").strip().lower()
    for key in ("url", "urlDownloadable", "urlWrapped"):
        candidate = item.get(key)
        if isinstance(candidate, str) and candidate and _is_likely_media_url(candidate):
            media_type = raw_type if raw_type in {"image", "video"} else _infer_media_type_from_url(candidate)
            return candidate, media_type
    return None, ""


def _extract_items_from_anonyig_story_payload(payload: dict, username: str) -> List[dict]:
    result = payload.get("result") if isinstance(payload, dict) else None
    if isinstance(result, dict) and isinstance(result.get("items"), list):
        result = result["items"]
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
            media_url, media_type = _extract_anonyig_v2_media_url(story)
        if not media_url:
            continue
        if not _is_likely_media_url(media_url):
            continue

        out.append(
            {
                "provider": "anonyig",
                "category": MISSION_CATEGORY,
                "source": "anonyig_api_stories",
                "username": clean_username,
                "instagram_url": "",
                "download_url": media_url,
                "media_type": media_type,
                "story_pk": story_pk,
                "media_fingerprint": (f"pk:{story_pk}" if story_pk else _extract_media_fingerprint_from_url(media_url)),
            }
        )

    return _dedupe_items(out)


def _classify_anonyig_empty_payloads(payloads: List[dict]) -> str:
    if not payloads:
        return format_provider_failure(
            "anonyig", "api_capture", "MissingApiResponse", "empty_unverified", "stories API response not captured"
        )
    result_lists = [
        payload["result"]["items"]
        if isinstance(payload.get("result"), dict) and isinstance(payload["result"].get("items"), list)
        else payload.get("result")
        for payload in payloads
        if isinstance(payload.get("result"), list)
        or (isinstance(payload.get("result"), dict) and isinstance(payload["result"].get("items"), list))
    ]
    if not result_lists:
        return format_provider_failure(
            "anonyig", "api_payload", "InvalidPayload", "provider_error", "expected result list in API payload"
        )
    if any(result for result in result_lists):
        return format_provider_failure(
            "anonyig", "api_payload", "InvalidStoryItems", "provider_error", "non-empty result had no valid media"
        )
    return format_provider_failure(
        "anonyig", "api_payload", "EmptyResult", "empty_unverified", "empty result without profile existence signal"
    )

def _extract_caption_from_anonyig_post_node(node: dict) -> str:
    direct = node.get("caption") or node.get("edge_media_to_caption")
    if isinstance(direct, str):
        return direct.strip()
    edges = direct.get("edges") if isinstance(direct, dict) else None
    if not isinstance(edges, list) or not edges:
        return ""
    first_node = edges[0].get("node") if isinstance(edges[0], dict) else None
    text = first_node.get("text") if isinstance(first_node, dict) else None
    return text.strip() if isinstance(text, str) else ""


def _extract_taken_at_from_anonyig_post_node(node: dict) -> str:
    raw = node.get("taken_at_timestamp") or node.get("taken_at")
    if isinstance(raw, bool) or raw in (None, ""):
        return ""
    if isinstance(raw, (int, float)):
        return datetime.fromtimestamp(raw, tz=timezone.utc).isoformat().replace("+00:00", "Z")
    return raw.strip() if isinstance(raw, str) else ""


def _is_anonyig_post_pinned(node: dict) -> bool:
    for key in ("is_pinned", "is_profile_grid_pinned"):
        if isinstance(node.get(key), bool) and node[key]:
            return True
    for key in ("timeline_pinned_user_ids", "pinned_for_users"):
        value = node.get(key)
        if isinstance(value, list) and value:
            return True
    return False


def _extract_anonyig_post_owner(node: dict) -> str:
    owner = node.get("owner")
    if not isinstance(owner, dict):
        return ""
    username = owner.get("username")
    return username.strip() if isinstance(username, str) else ""


def _extract_anonyig_post_coauthors(node: dict) -> List[str]:
    producers = node.get("coauthor_producers")
    if not isinstance(producers, list):
        return []
    usernames: List[str] = []
    for producer in producers:
        username = _extract_anonyig_username_from_object(producer)
        if username and username not in usernames:
            usernames.append(username)
    return usernames


def _extract_anonyig_username_from_object(value: object) -> str:
    if not isinstance(value, dict):
        return ""
    username = value.get("username")
    return username.strip() if isinstance(username, str) else ""


def _build_anonyig_post_authors(owner: str, coauthors: List[str], fallback_username: str) -> List[str]:
    out: List[str] = []
    for username in [owner, *coauthors, fallback_username]:
        if username and username not in out:
            out.append(username)
    return out


def _pick_anonyig_resource_url(resource: object) -> Optional[str]:
    if not isinstance(resource, dict):
        return None
    for key in ("url_downloadable", "url_wrapped", "src", "url"):
        candidate = resource.get(key)
        if isinstance(candidate, str) and _is_likely_media_url(candidate):
            return candidate
    return None


def _select_anonyig_post_media(node: dict) -> Tuple[Optional[str], str]:
    is_video = bool(node.get("is_video")) or node.get("__typename") == "GraphVideo"
    for key in ("video_url_downloadable", "video_url", "url_downloadable", "url_wrapped"):
        candidate = node.get(key)
        if isinstance(candidate, str) and _is_likely_media_url(candidate):
            return candidate, "video" if is_video else _infer_media_type_from_url(candidate)
    resources = node.get("display_resources")
    if isinstance(resources, list):
        for resource in reversed(resources):
            candidate = _pick_anonyig_resource_url(resource)
            if candidate:
                return candidate, "video" if is_video else _infer_media_type_from_url(candidate)
    fallback = node.get("display_url")
    if isinstance(fallback, str) and _is_likely_media_url(fallback):
        return fallback, "video" if is_video else _infer_media_type_from_url(fallback)
    return None, "video" if is_video else ""


def _extract_anonyig_sidecar_children(node: dict) -> List[dict]:
    children = node.get("edge_sidecar_to_children")
    edges = children.get("edges") if isinstance(children, dict) else None
    if not isinstance(edges, list):
        return []
    out: List[dict] = []
    for edge in edges:
        child = edge.get("node") if isinstance(edge, dict) else None
        if isinstance(child, dict):
            out.append(child)
    return out


def _iter_anonyig_post_media_nodes(node: dict) -> List[Tuple[dict, int]]:
    if node.get("__typename") != "GraphSidecar":
        return [(node, 1)]
    children = _extract_anonyig_sidecar_children(node)
    return [(child, index) for index, child in enumerate(children, start=1)]


def _build_anonyig_post_media_item(
    *, node: dict, username: str, media_url: str, media_type: str, media_index: int
) -> PostMediaItem:
    post_id = str(node.get("id") or node.get("pk") or "").strip()
    shortcode = str(node.get("shortcode") or node.get("code") or "").strip()
    media_fingerprint = f"post:{post_id}:{media_index}" if post_id else _extract_media_fingerprint_from_url(media_url)
    owner = _extract_anonyig_post_owner(node)
    coauthors = _extract_anonyig_post_coauthors(node)
    return {
        "provider": "anonyig",
        "category": POSTS_CATEGORY,
        "username": username,
        "post_id": post_id,
        "media_index": media_index,
        "taken_at": _extract_taken_at_from_anonyig_post_node(node),
        "instagram_url": f"https://www.instagram.com/p/{shortcode}/" if shortcode else "",
        "download_url": media_url,
        "media_type": media_type,
        "media_fingerprint": media_fingerprint,
        "caption": _extract_caption_from_anonyig_post_node(node),
        "shortcode": shortcode,
        "owner": owner,
        "coauthors": coauthors,
        "authors": _build_anonyig_post_authors(owner, coauthors, username),
        "is_pinned": _is_anonyig_post_pinned(node),
    }


def _extract_items_from_anonyig_post_node(node: dict, username: str, *, download_unknown_date: bool = False) -> List[dict]:
    clean_username = _sanitize_username(username)
    taken_at = _extract_taken_at_from_anonyig_post_node(node)
    if not taken_at and not download_unknown_date:
        return []

    out: List[dict] = []
    for media_node, media_index in _iter_anonyig_post_media_nodes(node):
        media_url, media_type = _select_anonyig_post_media(media_node)
        if not media_url:
            continue
        out.append(
            _build_anonyig_post_media_item(
                node=node,
                username=clean_username,
                media_url=media_url,
                media_type=media_type,
                media_index=media_index,
            )
        )
    return _dedupe_items(out)


def _extract_items_from_anonyig_v2_post_item(item: dict, username: str, *, download_unknown_date: bool = False) -> List[dict]:
    post_id = str(item.get("id") or "").strip()
    if not post_id:
        return []
    taken_at = _extract_taken_at_from_anonyig_post_node(
        {"taken_at": item.get("takenAt") or item.get("createdAt") or item.get("taken_at") or item.get("timestamp")}
    )
    if not taken_at and not download_unknown_date:
        return []
    caption = str(item.get("caption") or "").strip()
    shortcode = str(item.get("shortcode") or item.get("code") or "").strip()
    raw_media = item.get("media")
    media_entries = raw_media if isinstance(raw_media, list) else [item]
    out: List[dict] = []
    for idx, entry in enumerate(media_entries, start=1):
        if not isinstance(entry, dict):
            continue
        media_url, media_type = _extract_anonyig_v2_media_url(entry)
        if not media_url:
            continue
        out.append(
            {
                "provider": "anonyig",
                "category": POSTS_CATEGORY,
                "username": _sanitize_username(username),
                "post_id": post_id,
                "media_index": idx,
                "taken_at": taken_at,
                "instagram_url": f"https://www.instagram.com/p/{shortcode}/" if shortcode else "",
                "download_url": media_url,
                "media_type": media_type,
                "media_fingerprint": f"post:{post_id}:{idx}",
                "caption": caption,
                "shortcode": shortcode,
                "is_pinned": _is_anonyig_post_pinned(item),
            }
        )
    return out


def _extract_items_from_anonyig_posts_payload(payload: dict, username: str, *, download_unknown_date: bool = False) -> List[dict]:
    result = payload.get("result") if isinstance(payload, dict) else None
    if isinstance(result, dict) and isinstance(result.get("items"), list):
        out_v2: List[dict] = []
        for item in result["items"]:
            if isinstance(item, dict):
                out_v2.extend(_extract_items_from_anonyig_v2_post_item(item, username, download_unknown_date=download_unknown_date))
        return _dedupe_items(out_v2)
    edges = result.get("edges") if isinstance(result, dict) else None
    if not isinstance(edges, list):
        return []
    out: List[dict] = []
    for edge in edges:
        node = edge.get("node") if isinstance(edge, dict) else None
        if isinstance(node, dict):
            out.extend(
                _extract_items_from_anonyig_post_node(
                    node,
                    username,
                    download_unknown_date=download_unknown_date,
                )
            )
    return _dedupe_items(out)
def _parse_anonyig_post_taken_at(value: object) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    normalized = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)

def _build_anonyig_posts_since(posts_config: dict[str, object]) -> datetime:
    lookback_days = posts_config.get("lookback_days", 1)
    if isinstance(lookback_days, bool) or not isinstance(lookback_days, int):
        raise ValueError(f"posts.lookback_days invalido: {lookback_days!r}. Esperado inteiro")
    return datetime.now(timezone.utc) - timedelta(days=max(1, lookback_days))
def _filter_anonyig_post_items_by_since(items: List[dict], since: datetime, keep_unknown: bool) -> List[dict]:
    out: List[dict] = []
    for item in items:
        taken_at = _parse_anonyig_post_taken_at(item.get("taken_at"))
        if taken_at is None:
            if keep_unknown:
                out.append(item)
            continue
        if taken_at >= since:
            out.append(item)
    return out
def _is_anonyig_posts_response_url(url: str) -> bool:
    lowered = url.lower()
    return "postsv2" in lowered or "/posts" in lowered or "instagram/posts" in lowered
def _click_anonyig_tab(page: object, tab_label: str) -> bool:
    label_lc = tab_label.strip().lower()
    tab_btn = page.locator(f"button.tabs-component__button:has-text('{label_lc}')")
    if tab_btn.count() > 0:
        try:
            tab_btn.first.click(timeout=3000, force=True)
            return True
        except Exception:
            return False
    return bool(
        page.evaluate(
            """(target) => {
                const btns = Array.from(document.querySelectorAll('button.tabs-component__button'));
                const btn = btns.find(b => (b.textContent || '').trim().toLowerCase() === target);
                if (!btn) return false;
                btn.click();
                return true;
            }""",
            label_lc,
        )
    )


def _click_anonyig_posts_tab(page: object) -> bool:
    return _click_anonyig_tab(page, "posts")


def _click_anonyig_posts_next_page(page: object) -> bool:
    return bool(
        page.evaluate(
            """() => {
                const tokens = ['load more', 'show more', 'more', 'next'];
                const buttons = Array.from(document.querySelectorAll('button,a'));
                const target = buttons.find(b => tokens.includes((b.textContent || '').trim().toLowerCase()));
                if (!target) return false;
                target.click();
                return true;
            }"""
        )
    )
def extract_items_anonyig_posts_playwright_diagnostic(
    *, username: str, posts_config: dict[str, object], headless: bool, timeout_ms: int
) -> Tuple[List[dict], Optional[str]]:
    if sync_playwright is None:
        return [], "playwright nao esta instalado"
    clean_username = _sanitize_username(username)
    if not clean_username:
        return [], "username invalido"
    payloads: List[dict] = []
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=headless)
            page = browser.new_page()
            def on_response(response):
                if not _is_anonyig_posts_response_url(response.url):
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
                return _run_anonyig_posts_page_flow(page, clean_username, posts_config, payloads, timeout_ms)
            finally:
                browser.close()
    except KeyboardInterrupt:
        return [], "anonyig interrupted"
    except TimeoutError:
        return [], "anonyig timeout"
    except Exception:
        return [], "anonyig provider error"

def _run_anonyig_posts_page_flow(
    page: object, username: str, posts_config: dict[str, object], payloads: List[dict], timeout_ms: int
) -> Tuple[List[dict], Optional[str]]:
    page.goto("https://anonyig.com/en1/", timeout=timeout_ms)
    page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
    page.wait_for_timeout(1200)
    page.locator("input").first.fill(username)
    page.locator("input").first.press("Enter")
    page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
    page.wait_for_timeout(3500)
    markers = _read_anonyig_page_markers(page)
    if bool(markers.get("blocked")):
        return [], "anonyig blocked/captcha"
    if bool(markers.get("notFound")):
        return [], "anonyig not_found"
    _click_anonyig_posts_tab(page)
    _collect_anonyig_posts_pages(page, posts_config, payloads, username)
    return _extract_anonyig_posts_from_payloads(payloads, username, posts_config)


def _read_anonyig_page_markers(page: object) -> dict:
    markers = page.evaluate(
        """() => {
            const text = (document.body && document.body.innerText ? document.body.innerText : "").toLowerCase();
            return {
                notFound: ["user not found", "profile not found", "doesn't exist", "does not exist", "not found"].some(p => text.includes(p)),
                blocked: ["captcha", "verify you are human", "access denied", "too many requests", "temporarily blocked"].some(p => text.includes(p))
            };
        }"""
    )
    return markers if isinstance(markers, dict) else {}


def _collect_anonyig_posts_pages(
    page: object, posts_config: dict[str, object], payloads: List[dict], username: str
) -> None:
    max_pages = int(posts_config.get("max_pages", 1))
    page.wait_for_timeout(4500)
    for _page_index in range(1, max_pages):
        if _should_stop_anonyig_posts_pagination(payloads, username, posts_config):
            return
        if not _click_anonyig_posts_next_page(page):
            return
        page.wait_for_timeout(2500)


def _extract_anonyig_posts_from_payloads(
    payloads: List[dict], username: str, posts_config: dict[str, object]
) -> Tuple[List[dict], Optional[str]]:
    since = _build_anonyig_posts_since(posts_config)
    keep_unknown = bool(posts_config.get("download_unknown_date", False))
    max_items = int(posts_config.get("max_items_per_profile", 30))
    items: List[dict] = []
    for payload in payloads:
        items.extend(_extract_items_from_anonyig_posts_payload(payload, username, download_unknown_date=keep_unknown))
    filtered = _filter_anonyig_post_items_by_since(_dedupe_items(items), since, keep_unknown)
    if filtered:
        return filtered[:max_items], None
    for payload in payloads:
        msg = _extract_error_message_from_anonyig_payload(payload)
        if msg:
            return [], f"anonyig provider error: {msg}"
    return [], None


def _should_stop_anonyig_posts_pagination(payloads: List[dict], username: str, posts_config: dict[str, object]) -> bool:
    items = _ordered_posts_for_stop_check(payloads, username, posts_config)
    non_pinned = [item for item in items if not bool(item.get("is_pinned", False))]
    if non_pinned and all(_is_anonyig_post_item_older(item, posts_config) for item in non_pinned):
        return True
    return _old_non_pinned_posts_streak(non_pinned, posts_config) >= int(
        posts_config.get("old_non_pinned_streak_limit", 12)
    )


def _ordered_posts_for_stop_check(payloads: List[dict], username: str, posts_config: dict[str, object]) -> List[dict]:
    keep_unknown = bool(posts_config.get("download_unknown_date", False))
    items: List[dict] = []
    for payload in payloads:
        items.extend(_extract_items_from_anonyig_posts_payload(payload, username, download_unknown_date=keep_unknown))
    return _dedupe_items(items)


def _is_anonyig_post_item_older(item: dict, posts_config: dict[str, object]) -> bool:
    taken_at = _parse_anonyig_post_taken_at(item.get("taken_at"))
    return taken_at is not None and taken_at < _build_anonyig_posts_since(posts_config)


def _old_non_pinned_posts_streak(items: List[dict], posts_config: dict[str, object]) -> int:
    streak = 0
    for item in items:
        if not _is_anonyig_post_item_older(item, posts_config):
            return streak
        streak += 1
    return streak


def extract_items_anonyig_playwright_diagnostic(
    *, username: str, category: str, headless: bool, timeout_ms: int
) -> Tuple[List[dict], Optional[str]]:
    if category != MISSION_CATEGORY:
        return [], "categoria nao suportada"
    if sync_playwright is None:
        return [], "playwright nao esta instalado"

    clean_username = _sanitize_username(username)
    if not clean_username:
        return [], "username invalido"

    payloads: List[dict] = []
    response_errors: List[str] = []
    stage = "playwright_start"

    try:
        with sync_playwright() as playwright:
            stage = "browser_launch"
            browser = playwright.chromium.launch(headless=headless)
            stage = "page_create"
            page = browser.new_page()

            def on_response(response):
                if "/api/v1/instagram/stories" not in response.url and "/api/v2/instagram/stories" not in response.url:
                    return
                if response.request.resource_type not in {"xhr", "fetch"}:
                    return
                if response.status != 200:
                    if response.status in {401, 403, 422, 429}:
                        error = "blocked"
                    else:
                        error = "provider_error"
                    response_errors.append(
                        format_provider_failure("anonyig", "api_response", "HttpStatus", error, f"status={response.status}")
                    )
                    return
                try:
                    body = response.json()
                except Exception as exc:
                    response_errors.append(format_provider_exception("anonyig", "api_payload_parse", exc))
                    return
                if isinstance(body, dict):
                    payloads.append(body)

            page.on("response", on_response)

            try:
                stage = "landing_navigation"
                page.goto("https://anonyig.com/en1/", timeout=timeout_ms)
                page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
                page.wait_for_timeout(1200)

                stage = "profile_search"
                search = page.locator("input").first
                search.fill(clean_username)
                search.press("Enter")

                page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
                page.wait_for_timeout(3500)

                page_markers = page.evaluate(
                    """() => {
                        const text = (document.body && document.body.innerText ? document.body.innerText : "").toLowerCase();
                        return {
                            notFound: ["user not found", "profile not found", "doesn't exist", "does not exist", "not found"].some(p => text.includes(p)),
                            blocked: ["captcha", "verify you are human", "access denied", "too many requests", "temporarily blocked"].some(p => text.includes(p))
                        };
                    }"""
                )
                if isinstance(page_markers, dict):
                    if bool(page_markers.get("blocked")):
                        return [], format_provider_failure(
                            "anonyig", "profile_lookup", "ProviderBlocked", "blocked", "blocked or captcha marker"
                        )
                    if bool(page_markers.get("notFound")):
                        return [], format_provider_failure(
                            "anonyig", "profile_lookup", "ProfileNotFound", "not_found", "profile unavailable"
                        )

                stage = "stories_tab"
                clicked = False
                stories_btn = page.locator("button.tabs-component__button:has-text('stories'), button:has-text('STORIES')")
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

                stage = "payload_extract"
                api_items: List[dict] = []
                for payload in payloads:
                    api_items.extend(_extract_items_from_anonyig_story_payload(payload, clean_username))

                if api_items:
                    return _dedupe_items(api_items), None

                for payload in payloads:
                    msg = _extract_error_message_from_anonyig_payload(payload)
                    if not msg:
                        continue
                    message_lc = msg.lower()
                    if "not found" in message_lc or "doesn't exist" in message_lc or "does not exist" in message_lc:
                        return [], format_provider_failure(
                            "anonyig", "api_payload", "ProfileNotFound", "not_found", msg
                        )
                    if "captcha" in message_lc or "blocked" in message_lc or "too many requests" in message_lc:
                        return [], format_provider_failure(
                            "anonyig", "api_payload", "ProviderBlocked", "blocked", msg
                        )
                    return [], format_provider_failure(
                        "anonyig", "api_payload", "ProviderPayloadError", "provider_error", msg
                    )

                if response_errors:
                    return [], response_errors[0]
                return [], _classify_anonyig_empty_payloads(payloads)
            finally:
                if sys.exc_info()[0] is None:
                    stage = "browser_close"
                browser.close()
    except KeyboardInterrupt:
        return [], "anonyig interrupted"
    except Exception as exc:
        return [], format_provider_exception("anonyig", stage, exc)


def extract_items_anonyig_playwright(*, username: str, category: str, headless: bool, timeout_ms: int) -> List[dict]:
    items, _ = extract_items_anonyig_playwright_diagnostic(
        username=username,
        category=category,
        headless=headless,
        timeout_ms=timeout_ms,
    )
    return items


def parse_anonyig_reels_payload(
    payload: dict, username: str, *, download_unknown_date: bool = False
) -> List[ReelMediaItem]:
    """Parse AnonyIG reels payload (API v2 items with productType=='clips' or GraphQL edges).

    Example: parse_anonyig_reels_payload(payload, "alice")
    """
    result = payload.get("result") if isinstance(payload, dict) else None
    edges = result.get("edges") if isinstance(result, dict) else None
    if not isinstance(edges, list):
        raw_items = result.get("items") if isinstance(result, dict) else result
        edges = [{"node": item} for item in raw_items] if isinstance(raw_items, list) else []

    clean_username = _sanitize_username(username)
    items: List[ReelMediaItem] = []
    for edge in edges:
        node = edge.get("node") if isinstance(edge, dict) else None
        if not isinstance(node, dict):
            continue
        product_type = str(node.get("productType") or "").strip().lower()
        permalink = str(node.get("permalink") or "").strip()
        if product_type and product_type != "clips" and "/reel/" not in permalink.lower():
            continue
        taken_at = _extract_taken_at_from_anonyig_post_node(node) or _extract_taken_at_from_anonyig_post_node(
            {"taken_at": node.get("takenAt")}
        )
        if not taken_at and not download_unknown_date:
            continue
        media_url, _ = _select_anonyig_post_media(node)
        if not media_url:
            media_list = node.get("media") if isinstance(node.get("media"), list) else []
            if media_list and isinstance(media_list[0], dict):
                media_url, _ = _extract_anonyig_v2_media_url(media_list[0])
            else:
                media_url, _ = _extract_anonyig_v2_media_url(node)
        if not media_url:
            continue
        reel_id = str(node.get("id") or node.get("pk") or "").strip()
        shortcode = str(node.get("shortcode") or node.get("code") or "").strip()
        if not reel_id and not shortcode:
            continue
        owner = _extract_anonyig_post_owner(node)
        coauthors = _extract_anonyig_post_coauthors(node)
        items.append(
            {
                "provider": "anonyig",
                "category": REELS_CATEGORY,
                "username": clean_username,
                "reel_id": reel_id or shortcode,
                "taken_at": taken_at,
                "instagram_url": permalink or (f"https://www.instagram.com/reel/{shortcode}/" if shortcode else ""),
                "download_url": media_url,
                "media_type": "video",
                "media_fingerprint": (
                    f"reel:{reel_id or shortcode}" if (reel_id or shortcode) else _extract_media_fingerprint_from_url(media_url)
                ),
                "caption": _extract_caption_from_anonyig_post_node(node),
                "shortcode": shortcode,
                "owner": owner,
                "coauthors": coauthors,
                "authors": _build_anonyig_post_authors(owner, coauthors, clean_username),
            }
        )
    return _dedupe_items(items)


def filter_anonyig_reel_items_by_config(
    items: List[ReelMediaItem], reels_config: dict[str, object]
) -> List[ReelMediaItem]:
    """Filter parsed reel items by lookback_days, download_unknown_date, and max_items_per_profile."""
    keep_unknown = bool(reels_config.get("download_unknown_date", False))
    max_items = int(reels_config.get("max_items_per_profile", 30))
    since = _build_anonyig_posts_since(reels_config)
    return _filter_anonyig_post_items_by_since(_dedupe_items(items), since, keep_unknown)[:max_items]


def extract_items_anonyig_reels_playwright_diagnostic(
    *, username: str, reels_config: dict[str, object], headless: bool, timeout_ms: int
) -> Tuple[List[ReelMediaItem], Optional[str]]:
    if sync_playwright is None:
        return [], "playwright nao esta instalado"
    clean_username = _sanitize_username(username)
    if not clean_username:
        return [], "username invalido"
    payloads: List[dict] = []
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=headless)
            page = browser.new_page()

            def on_response(response):
                url_lc = response.url.lower()
                if "/api/" not in url_lc or ("reel" not in url_lc and "/posts" not in url_lc):
                    return
                if response.request.resource_type not in {"xhr", "fetch"} or response.status != 200:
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
                page.locator("input").first.fill(clean_username)
                page.locator("input").first.press("Enter")
                page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
                page.wait_for_timeout(3500)
                markers = _read_anonyig_page_markers(page)
                if bool(markers.get("blocked")):
                    return [], "anonyig blocked/captcha"
                if bool(markers.get("notFound")):
                    return [], "anonyig not_found"
                _click_anonyig_tab(page, "reels")
                page.wait_for_timeout(3500)
                if not payloads:
                    return [], format_provider_failure(
                        "anonyig", "api_capture", "MissingApiResponse", "empty_unverified", "reels API response not captured"
                    )
                keep_unknown = bool(reels_config.get("download_unknown_date", False))
                items: List[ReelMediaItem] = []
                for payload in payloads:
                    items.extend(parse_anonyig_reels_payload(payload, clean_username, download_unknown_date=keep_unknown))
                return filter_anonyig_reel_items_by_config(items, reels_config), None
            finally:
                browser.close()
    except KeyboardInterrupt:
        return [], "anonyig interrupted"
    except TimeoutError:
        return [], "anonyig timeout"
    except Exception:
        return [], "anonyig provider error"


def parse_anonyig_highlights_payload(
    payload: dict, username: str, *, max_albums: int = 10, max_items: int = 50
) -> List[HighlightMediaItem]:
    """Parse AnonyIG highlights albums and media items (supports API v2 items and albums shapes).

    Example: parse_anonyig_highlights_payload(payload, "alice")
    """
    result = payload.get("result") if isinstance(payload, dict) else None
    if isinstance(result, dict):
        albums = result.get("albums") if isinstance(result.get("albums"), list) else result.get("items")
    else:
        albums = result
    if not isinstance(albums, list):
        return []

    clean_username = _sanitize_username(username)
    items: List[HighlightMediaItem] = []
    for album in albums[:max(1, max_albums)]:
        if not isinstance(album, dict):
            continue
        highlight_id = str(album.get("id") or album.get("highlight_id") or "").strip()
        if not highlight_id:
            continue
        title = str(album.get("title") or "").strip()
        cover_url = str(album.get("coverImageUrl") or album.get("cover_url") or "").strip()
        owner = _extract_anonyig_post_owner(album) or clean_username
        raw_items = album.get("items") if isinstance(album.get("items"), list) else []
        for raw_item in raw_items:
            if not isinstance(raw_item, dict):
                continue
            media_url, media_type = _select_anonyig_post_media(raw_item)
            if not media_url:
                media_url, media_type = _extract_anonyig_v2_media_url(raw_item)
            if not media_url:
                continue
            item_id = str(raw_item.get("id") or raw_item.get("pk") or "").strip()
            if not item_id:
                continue
            taken_at = _extract_taken_at_from_anonyig_post_node(raw_item) or _extract_taken_at_from_anonyig_post_node(
                {"taken_at": raw_item.get("takenAt")}
            )
            items.append(
                {
                    "provider": "anonyig",
                    "category": HIGHLIGHTS_CATEGORY,
                    "username": clean_username,
                    "highlight_id": highlight_id,
                    "title": title,
                    "cover_url": cover_url,
                    "owner": owner,
                    "item_id": item_id,
                    "taken_at": taken_at,
                    "download_url": media_url,
                    "media_type": media_type or "image",
                    "media_fingerprint": f"highlight:{highlight_id}:{item_id}",
                }
            )
            if len(items) >= max_items:
                return _dedupe_items(items)
    return _dedupe_items(items)


def extract_items_anonyig_highlights_playwright_diagnostic(
    *, username: str, highlights_config: dict[str, object], headless: bool, timeout_ms: int
) -> Tuple[List[HighlightMediaItem], Optional[str]]:
    if sync_playwright is None:
        return [], "playwright nao esta instalado"
    clean_username = _sanitize_username(username)
    if not clean_username:
        return [], "username invalido"
    payloads: List[dict] = []
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=headless)
            page = browser.new_page()

            def on_response(response):
                url_lc = response.url.lower()
                if "/api/" not in url_lc or "highlight" not in url_lc:
                    return
                if response.request.resource_type not in {"xhr", "fetch"} or response.status != 200:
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
                page.locator("input").first.fill(clean_username)
                page.locator("input").first.press("Enter")
                page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
                page.wait_for_timeout(3500)
                markers = _read_anonyig_page_markers(page)
                if bool(markers.get("blocked")):
                    return [], "anonyig blocked/captcha"
                if bool(markers.get("notFound")):
                    return [], "anonyig not_found"
                _click_anonyig_tab(page, "highlights")
                page.wait_for_timeout(3500)
                if not payloads:
                    return [], format_provider_failure(
                        "anonyig",
                        "api_capture",
                        "MissingApiResponse",
                        "empty_unverified",
                        "highlights API response not captured",
                    )
                max_albums = int(highlights_config.get("max_albums_per_profile", 10))
                max_items = int(highlights_config.get("max_items_per_profile", 50))
                items: List[HighlightMediaItem] = []
                for payload in payloads:
                    items.extend(
                        parse_anonyig_highlights_payload(
                            payload, clean_username, max_albums=max_albums, max_items=max_items
                        )
                    )
                return _dedupe_items(items)[:max_items], None
            finally:
                browser.close()
    except KeyboardInterrupt:
        return [], "anonyig interrupted"
    except TimeoutError:
        return [], "anonyig timeout"
    except Exception:
        return [], "anonyig provider error"
