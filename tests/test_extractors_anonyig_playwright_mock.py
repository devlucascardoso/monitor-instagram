from datetime import datetime, timezone

import monitor_instagram.extractors.anonyig as anonyig


class _Locator:
    def __init__(self, *, count: int = 0, hrefs=None):
        self._count = count
        self._hrefs = list(hrefs or [])
        self.first = self

    def count(self):
        return self._count

    def click(self, *args, **kwargs):
        return None

    def fill(self, *args, **kwargs):
        return None

    def press(self, *args, **kwargs):
        return None

    def nth(self, idx: int):
        return _Locator(count=1, hrefs=[self._hrefs[idx]])

    def get_attribute(self, name: str):
        if name != "href":
            return None
        return self._hrefs[0] if self._hrefs else None


class _DummyRequest:
    resource_type = "xhr"


class _DummyResponse:
    def __init__(self, *, url: str, status: int, payload=None, resource_type: str = "xhr"):
        self.url = url
        self.status = status
        self._payload = payload
        self.request = _DummyRequest()
        self.request.resource_type = resource_type

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _DummyPage:
    def __init__(
        self,
        *,
        markers=None,
        hrefs=None,
        payloads=None,
        stories_btn_count: int = 1,
        response_url: str = "https://anonyig.com/api/v1/instagram/stories",
        response_status: int = 200,
        goto_error: Exception | None = None,
    ):
        self._response_handler = None
        self._markers = markers or {}
        self._hrefs = list(hrefs or [])
        self._payloads = list(payloads or [])
        self._stories_btn_count = stories_btn_count
        self._response_url = response_url
        self._response_status = response_status
        self._goto_error = goto_error
        self.url = "https://anonyig.com/en1/"

    def on(self, event: str, handler):
        assert event == "response"
        self._response_handler = handler

    def goto(self, *args, **kwargs):
        if self._goto_error:
            raise self._goto_error
        for payload in self._payloads:
            resp = _DummyResponse(
                url=self._response_url, status=self._response_status, payload=payload, resource_type="xhr"
            )
            self._response_handler(resp)
        return None

    def wait_for_load_state(self, *args, **kwargs):
        return None

    def wait_for_timeout(self, *args, **kwargs):
        return None

    def locator(self, selector: str):
        if selector == "input":
            return _Locator(count=1)
        if selector.startswith("button.tabs-component__button"):
            return _Locator(count=self._stories_btn_count)
        if selector.startswith("a[href*='media.anonyig.com/get']"):
            return _Locator(count=len(self._hrefs), hrefs=self._hrefs)
        return _Locator(count=0)

    def evaluate(self, script: str):
        if "page_markers" or "notFound" or "blocked":
            return dict(self._markers)
        return False


class _DummyBrowser:
    def __init__(self, page: _DummyPage):
        self._page = page

    def new_page(self):
        return self._page

    def close(self):
        return None


class _DummyChromium:
    def __init__(self, page: _DummyPage):
        self._page = page

    def launch(self, *args, **kwargs):
        return _DummyBrowser(self._page)


class _DummyPlaywright:
    def __init__(self, page: _DummyPage):
        self.chromium = _DummyChromium(page)


class _SyncPlaywrightCtx:
    def __init__(self, page: _DummyPage):
        self._page = page

    def __enter__(self):
        return _DummyPlaywright(self._page)

    def __exit__(self, exc_type, exc, tb):
        return False


def test_anonyig_diagnostic_rejects_non_stories_category():
    items, err = anonyig.extract_items_anonyig_playwright_diagnostic(
        username="u", category="posts", headless=True, timeout_ms=1000
    )
    assert items == []
    assert err


def test_anonyig_diagnostic_requires_playwright(monkeypatch):
    monkeypatch.setattr(anonyig, "sync_playwright", None)
    items, err = anonyig.extract_items_anonyig_playwright_diagnostic(
        username="u", category="stories", headless=True, timeout_ms=1000
    )
    assert items == []
    assert "playwright" in (err or "")


def test_anonyig_diagnostic_rejects_invalid_username(monkeypatch):
    monkeypatch.setattr(anonyig, "sync_playwright", lambda: _SyncPlaywrightCtx(_DummyPage()))
    items, err = anonyig.extract_items_anonyig_playwright_diagnostic(
        username="   ", category="stories", headless=True, timeout_ms=1000
    )
    assert items == []
    assert "username" in (err or "")


def test_anonyig_diagnostic_marks_blocked(monkeypatch):
    page = _DummyPage(markers={"blocked": True, "notFound": False})
    monkeypatch.setattr(anonyig, "sync_playwright", lambda: _SyncPlaywrightCtx(page))
    items, err = anonyig.extract_items_anonyig_playwright_diagnostic(
        username="u", category="stories", headless=True, timeout_ms=1000
    )
    assert items == []
    assert "blocked" in (err or "")


def test_anonyig_diagnostic_marks_not_found(monkeypatch):
    page = _DummyPage(markers={"blocked": False, "notFound": True})
    monkeypatch.setattr(anonyig, "sync_playwright", lambda: _SyncPlaywrightCtx(page))
    items, err = anonyig.extract_items_anonyig_playwright_diagnostic(
        username="u", category="stories", headless=True, timeout_ms=1000
    )
    assert items == []
    assert "not_found" in (err or "")


def test_anonyig_diagnostic_returns_api_items_when_payloads_present(monkeypatch):
    payload = {
        "result": [
            {"pk": "1", "video_versions": [{"url": "https://cdn.example.com/v.mp4"}]},
            {"pk": "2", "image_versions2": {"candidates": [{"url": "https://cdn.example.com/i.jpg"}]}},
        ]
    }
    page = _DummyPage(markers={"blocked": False, "notFound": False}, payloads=[payload])
    monkeypatch.setattr(anonyig, "sync_playwright", lambda: _SyncPlaywrightCtx(page))

    items, err = anonyig.extract_items_anonyig_playwright_diagnostic(
        username="u", category="stories", headless=True, timeout_ms=1000
    )
    assert err is None
    assert len(items) == 2


def test_anonyig_diagnostic_ignores_dom_links_when_no_api_items(monkeypatch):
    page = _DummyPage(
        markers={"blocked": False, "notFound": False},
        payloads=[{"message": ""}],
        hrefs=["/get?filename=a.jpg", "/get?filename=b.mp4"],
    )
    monkeypatch.setattr(anonyig, "sync_playwright", lambda: _SyncPlaywrightCtx(page))

    items, err = anonyig.extract_items_anonyig_playwright_diagnostic(
        username="u", category="stories", headless=True, timeout_ms=1000
    )
    assert "error=provider_error" in (err or "")
    assert items == []


def test_anonyig_diagnostic_provider_error_from_payload_message(monkeypatch):
    page = _DummyPage(markers={"blocked": False, "notFound": False}, payloads=[{"error": "boom"}])
    monkeypatch.setattr(anonyig, "sync_playwright", lambda: _SyncPlaywrightCtx(page))

    items, err = anonyig.extract_items_anonyig_playwright_diagnostic(
        username="u", category="stories", headless=True, timeout_ms=1000
    )
    assert items == []
    assert "stage=api_payload" in (err or "")
    assert "error_type=ProviderPayloadError" in (err or "")
    assert "error=provider_error" in (err or "")


def test_anonyig_diagnostic_preserves_navigation_exception(monkeypatch):
    page = _DummyPage(goto_error=TimeoutError("navigation timeout token=secret"))
    monkeypatch.setattr(anonyig, "sync_playwright", lambda: _SyncPlaywrightCtx(page))

    items, error = anonyig.extract_items_anonyig_playwright_diagnostic(
        username="u", category="stories", headless=True, timeout_ms=1000
    )

    assert items == []
    assert "stage=landing_navigation" in (error or "")
    assert "error_type=TimeoutError" in (error or "")
    assert "secret" not in (error or "")


def test_anonyig_diagnostic_does_not_treat_endpoint_404_as_removed_profile(monkeypatch):
    page = _DummyPage(payloads=[{}], response_status=404)
    monkeypatch.setattr(anonyig, "sync_playwright", lambda: _SyncPlaywrightCtx(page))

    items, error = anonyig.extract_items_anonyig_playwright_diagnostic(
        username="removed", category="stories", headless=True, timeout_ms=1000
    )

    assert items == []
    assert "stage=api_response" in (error or "")
    assert "error=provider_error" in (error or "")


def test_anonyig_diagnostic_reports_api_json_parse_error(monkeypatch):
    page = _DummyPage(payloads=[ValueError("invalid json")])
    monkeypatch.setattr(anonyig, "sync_playwright", lambda: _SyncPlaywrightCtx(page))

    items, error = anonyig.extract_items_anonyig_playwright_diagnostic(
        username="u", category="stories", headless=True, timeout_ms=1000
    )

    assert items == []
    assert "stage=api_payload_parse" in (error or "")
    assert "error_type=ValueError" in (error or "")


def test_anonyig_posts_diagnostic_returns_filtered_api_items(monkeypatch):
    payload = {
        "result": {
            "edges": [
                {
                    "node": {
                        "__typename": "GraphImage",
                        "id": "recent",
                        "shortcode": "RECENT",
                        "taken_at_timestamp": int(datetime.now(timezone.utc).timestamp()),
                        "display_url": "https://cdn.example.com/recent.jpg",
                    }
                },
                {
                    "node": {
                        "__typename": "GraphImage",
                        "id": "old",
                        "shortcode": "OLD",
                        "taken_at_timestamp": 946684800,
                        "display_url": "https://cdn.example.com/old.jpg",
                    }
                },
            ]
        }
    }
    page = _DummyPage(
        markers={"blocked": False, "notFound": False},
        payloads=[payload],
        response_url="https://anonyig.com/api/v1/instagram/postsV2",
    )
    monkeypatch.setattr(anonyig, "sync_playwright", lambda: _SyncPlaywrightCtx(page))

    items, err = anonyig.extract_items_anonyig_posts_playwright_diagnostic(
        username="u",
        posts_config={"lookback_days": 1, "max_pages": 1, "max_items_per_profile": 10},
        headless=True,
        timeout_ms=1000,
    )

    assert err is None
    assert [item["post_id"] for item in items] == ["recent"]


def test_anonyig_posts_diagnostic_respects_max_items(monkeypatch):
    now = int(datetime.now(timezone.utc).timestamp())
    edges = [
        {
            "node": {
                "__typename": "GraphImage",
                "id": str(index),
                "shortcode": str(index),
                "taken_at_timestamp": now,
                "display_url": f"https://cdn.example.com/{index}.jpg",
            }
        }
        for index in range(3)
    ]
    page = _DummyPage(
        markers={"blocked": False, "notFound": False},
        payloads=[{"result": {"edges": edges}}],
        response_url="https://anonyig.com/api/v1/instagram/postsV2",
    )
    monkeypatch.setattr(anonyig, "sync_playwright", lambda: _SyncPlaywrightCtx(page))

    items, err = anonyig.extract_items_anonyig_posts_playwright_diagnostic(
        username="u",
        posts_config={"lookback_days": 1, "max_pages": 1, "max_items_per_profile": 2},
        headless=True,
        timeout_ms=1000,
    )

    assert err is None
    assert len(items) == 2
