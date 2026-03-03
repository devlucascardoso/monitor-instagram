import os
from types import SimpleNamespace

import monitor_instagram.download as download


class _Resp:
    def __init__(self, status_code=200, headers=None, text="", url="", content=b""):
        self.status_code = status_code
        self.headers = headers or {}
        self.text = text
        self.url = url or "https://example.com/file"
        self._content = content

    def iter_content(self, chunk_size):
        yield self._content

    def close(self):
        pass


class _SessionStub:
    def __init__(self, responses):
        self._responses = list(responses)

    def get(self, *args, **kwargs):
        if not self._responses:
            raise RuntimeError("no more stub responses")
        return self._responses.pop(0)

    def close(self):
        pass


def test_guess_extension_prefers_wrapped_url():
    wrapped = "https://cdn.example.com/media/video.mp4"
    url = f"https://redir.example.com/?u={wrapped}"
    assert download.guess_extension(url, media_type="") == ".mp4"


def test_download_file_html_fallback_extracts_media(tmp_path, monkeypatch):
    media_bytes = b"x" * 2048
    responses = [
        # First attempt (stream=True) -> HTML, will be rejected
        _Resp(status_code=200, headers={"content-type": "text/html"}, text="<html></html>"),
        # Second (stream=False) -> HTML with og:image pointing to media
        _Resp(
            status_code=200,
            headers={"content-type": "text/html"},
            text='<meta property="og:image" content="https://cdn.example.com/pic.jpg">',
            url="https://page.example.com/view",
        ),
        # Third (stream=True) -> actual media
        _Resp(status_code=200, headers={"content-type": "image/jpeg"}, content=media_bytes),
    ]
    monkeypatch.setattr(download.requests, "Session", lambda: _SessionStub(responses))

    target = tmp_path / "out"
    ok = download.download_file("https://page.example.com/view", str(target), "file.jpg", timeout_s=5, retries=1)
    assert ok is True
    saved = target / "file.jpg"
    assert saved.exists()
    assert saved.stat().st_size >= len(media_bytes)


def test_download_file_blocked_url_returns_false(tmp_path, monkeypatch):
    # ensure no network: stub Session to raise if called
    monkeypatch.setattr(download.requests, "Session", lambda: _SessionStub([]))
    target = tmp_path / "out"
    ok = download.download_file("javascript:void(0)", str(target), "file.jpg")
    assert ok is False
