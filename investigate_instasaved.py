import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import urljoin

import requests

try:
    from playwright.sync_api import sync_playwright
except Exception:
    sync_playwright = None


@dataclass(frozen=True)
class PageFetchResult:
    url: str
    status_code: int
    content_type: str
    csrf_token: Optional[str]
    script_srcs: list[str]
    inline_script_snippets: list[str]
    candidate_endpoints: list[str]


def _extract_endpoints_from_js(js_text: str) -> list[str]:
    patterns = [
        r"/api/[a-zA-Z0-9_\-/]+",
        r"/ajax/[a-zA-Z0-9_\-/]+",
        r"/output/[a-zA-Z0-9_\-/]+",
        r"/en/[a-zA-Z0-9_\-/]+",
    ]
    found: set[str] = set()
    for pat in patterns:
        for m in re.findall(pat, js_text):
            found.add(m)
    return sorted(found)


def _extract_interesting_strings(js_text: str) -> list[str]:
    # Captura strings curtas que podem indicar rotas/parâmetros.
    raw = re.findall(r"['\"]([a-zA-Z0-9_\-/]{3,80})['\"]", js_text)
    keywords = ("story", "stories", "reel", "reels", "video", "image", "post", "posts", "highlight", "highlights", "username")
    keep: set[str] = set()
    for s in raw:
        sl = s.lower()
        if any(k in sl for k in keywords):
            keep.add(s)
    return sorted(keep)


def _extract_csrf_token(html: str) -> Optional[str]:
    m = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', html, flags=re.I)
    return m.group(1) if m else None


def _extract_script_srcs(html: str) -> list[str]:
    # Keep it simple to avoid PowerShell quoting issues.
    return re.findall(r'<script[^>]+src="([^"]+)"', html, flags=re.I)


def _extract_inline_script_snippets(html: str, limit: int = 8) -> list[str]:
    # Grab a few short inline scripts (often contain API routes)
    blocks = re.findall(r"<script>(.*?)</script>", html, flags=re.I | re.S)
    snippets: list[str] = []
    for b in blocks:
        s = re.sub(r"\s+", " ", b).strip()
        if not s:
            continue
        snippets.append(s[:400])
        if len(snippets) >= limit:
            break
    return snippets


def _extract_candidate_endpoints(text: str) -> list[str]:
    # Heuristics: look for relative URLs, common API paths, and POST targets.
    patterns = [
        r"/api/[a-zA-Z0-9_\-/]+",
        r"/en/[a-zA-Z0-9_\-/]+",
        r"/ajax/[a-zA-Z0-9_\-/]+",
        r"/wp-json/[a-zA-Z0-9_\-/]+",
        r"https?://instasaved\.net/[a-zA-Z0-9_\-/]+",
    ]
    found: set[str] = set()
    for pat in patterns:
        for m in re.findall(pat, text):
            found.add(m)

    # Also capture fetch("/something") like strings
    for m in re.findall(r"fetch\(\s*['\"]([^'\"]+)['\"]", text):
        found.add(m)
    for m in re.findall(r"axios\.[a-z]+\(\s*['\"]([^'\"]+)['\"]", text, flags=re.I):
        found.add(m)

    # Normalize and keep a deterministic order
    return sorted(found)


def fetch_page(url: str, *, timeout_s: int = 25) -> PageFetchResult:
    r = requests.get(
        url,
        timeout=timeout_s,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Referer": "https://instasaved.net/en",
        },
    )
    html = r.text if isinstance(r.text, str) else ""
    content_type = r.headers.get("content-type", "")

    csrf = _extract_csrf_token(html)
    script_srcs = _extract_script_srcs(html)
    inline_snips = _extract_inline_script_snippets(html)

    corpus = "\n".join([html] + inline_snips)
    endpoints = _extract_candidate_endpoints(corpus)

    return PageFetchResult(
        url=url,
        status_code=r.status_code,
        content_type=content_type,
        csrf_token=csrf,
        script_srcs=script_srcs,
        inline_script_snippets=inline_snips,
        candidate_endpoints=endpoints,
    )


def _preview_text(body: str, limit: int = 500) -> str:
    body = re.sub(r"\s+", " ", body).strip()
    return body[:limit]


def _try_request(
    session: requests.Session,
    method: str,
    url: str,
    *,
    headers: dict,
    data: Optional[dict] = None,
    timeout_s: int = 20,
) -> dict:
    try:
        if method.upper() == "GET":
            r = session.get(url, headers=headers, timeout=timeout_s)
        else:
            r = session.post(url, headers=headers, data=data or {}, timeout=timeout_s)
        ct = r.headers.get("content-type", "")
        text_preview = ""
        if "text" in ct or "json" in ct or ct.startswith("text/"):
            text_preview = _preview_text(r.text)
        return {
            "method": method.upper(),
            "url": url,
            "status": r.status_code,
            "content_type": ct,
            "len": len(r.content or b""),
            "text_preview": text_preview,
        }
    except Exception as e:
        return {
            "method": method.upper(),
            "url": url,
            "error": str(e),
        }


def _resolve_urls(base: str, rels: Iterable[str]) -> list[str]:
    out: list[str] = []
    for r in rels:
        out.append(urljoin(base, r))
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--username", default="example_profile")
    parser.add_argument(
        "--test-url",
        action="append",
        default=[],
        help="Instagram URL para testar o endpoint single-post (pode repetir)",
    )
    parser.add_argument(
        "--headed",
        action="store_true",
        help="Executa Playwright com navegador visível para capturar requests reais do Instasaved",
    )
    parser.add_argument(
        "--pause",
        action="store_true",
        help="Pausa o browser após o submit para permitir interação manual (útil se aparecer captcha)",
    )
    parser.add_argument("--out", default="runs/instasaved_investigation.json")
    args = parser.parse_args()

    targets = [
        f"https://instasaved.net/en/save-stories/{args.username}",
        "https://instasaved.net/en/save-stories",
        "https://instasaved.net/en/save-reels",
        "https://instasaved.net/en/save-video",
        "https://instasaved.net/en/save-image",
    ]

    results: dict[str, dict] = {}

    app_js_url = "https://instasaved.net/js/app.js?id=23199a80311e695fc324"
    js_text = requests.get(app_js_url, timeout=25).text
    results[app_js_url] = {
        "status_code": 200,
        "content_type": "application/javascript",
        "endpoints": _extract_endpoints_from_js(js_text)[:400],
        "interesting_strings": _extract_interesting_strings(js_text)[:400],
    }

    for url in targets:
        res = fetch_page(url)
        results[url] = {
            "status_code": res.status_code,
            "content_type": res.content_type,
            "csrf_token_present": bool(res.csrf_token),
            "script_srcs": _resolve_urls(url, res.script_srcs)[:30],
            "inline_script_snippets": res.inline_script_snippets,
            "candidate_endpoints": res.candidate_endpoints[:200],
        }

    # Tentativas ativas (descoberta de endpoints internos)
    # Nota: isto não garante que o Instasaved tenha listagem por username para posts/reels/highlights.
    sess = requests.Session()
    landing = fetch_page(f"https://instasaved.net/en/save-stories/{args.username}")
    # Busca csrf token novamente via session (para cookies)
    landing_resp = sess.get(landing.url, timeout=25, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://instasaved.net/en"})
    csrf = _extract_csrf_token(landing_resp.text)

    base_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": landing.url,
    }
    if csrf:
        base_headers["X-CSRF-TOKEN"] = csrf

    endpoint_variants = [
        "https://instasaved.net/output/stories",
        "https://instasaved.net/ajax/output/stories",
        "https://instasaved.net/en/ajax/output/stories",
        "https://instasaved.net/output/single-post",
        "https://instasaved.net/ajax/output/single-post",
        "https://instasaved.net/en/ajax/output/single-post",
        "https://instasaved.net/output/is-private-account",
        "https://instasaved.net/ajax/output/is-private-account",
        "https://instasaved.net/en/ajax/output/is-private-account",
    ]

    attempts: list[dict] = []
    payloads = [
        {"username": args.username},
        {"query": args.username},
        {"user": args.username},
        {"text": args.username},
    ]
    for ep in endpoint_variants:
        for data in payloads:
            attempts.append(_try_request(sess, "POST", ep, headers=base_headers, data=data))

    for test_url in args.test_url:
        for ep in [
            "https://instasaved.net/output/single-post",
            "https://instasaved.net/ajax/output/single-post",
            "https://instasaved.net/en/ajax/output/single-post",
        ]:
            for data in [
                {"url": test_url},
                {"link": test_url},
                {"query": test_url},
                {"text": test_url},
            ]:
                attempts.append(_try_request(sess, "POST", ep, headers=base_headers, data=data))

    results["instasaved_active_attempts"] = {
        "csrf_token_present": bool(csrf),
        "attempts": attempts,
    }

    # Captura de rede real via Playwright (mais robusto que guessing)
    if args.test_url and sync_playwright is not None:
        pw_logs: list[dict] = []
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=not args.headed)
            page = browser.new_page()

            out_dir = Path("runs") / "instasaved_playwright"
            out_dir.mkdir(parents=True, exist_ok=True)

            def on_request(req):
                try:
                    if "instasaved.net" not in req.url:
                        return
                    if req.resource_type not in {"xhr", "fetch"}:
                        return
                    post_data = req.post_data or ""
                    post_ct = req.headers.get("content-type", "")
                    if post_data:
                        pw_logs.append(
                            {
                                "type": "request",
                                "method": req.method,
                                "url": req.url,
                                "resource_type": req.resource_type,
                                "content_type": post_ct,
                                "post_data_preview": _preview_text(post_data, 1200),
                            }
                        )
                except Exception:
                    return

            def on_response(resp):
                try:
                    url = resp.url
                    if "instasaved.net" not in url:
                        return
                    if resp.request.resource_type not in {"xhr", "fetch"}:
                        return
                    ct = resp.headers.get("content-type", "")
                    text_preview = ""
                    if "json" in ct or "text" in ct:
                        try:
                            text_preview = _preview_text(resp.text(), 1200)
                        except Exception:
                            text_preview = ""
                    pw_logs.append(
                        {
                            "type": "response",
                            "url": url,
                            "status": resp.status,
                            "content_type": ct,
                            "text_preview": text_preview,
                        }
                    )
                except Exception:
                    return

            page.on("request", on_request)
            page.on("response", on_response)

            # Vamos tentar submeter cada link em páginas plausíveis
            tool_pages = [
                "https://instasaved.net/en/save-video",
                "https://instasaved.net/en/save-reels",
                "https://instasaved.net/en/save-image",
                "https://instasaved.net/en/save-stories",
            ]
            for tool in tool_pages:
                page.goto(tool, timeout=30000)
                page.wait_for_timeout(1200)
                for test_url in args.test_url:
                    # heurísticas para pegar o input correto
                    candidates = [
                        "form input[type='text']",
                        "input[type='text']",
                        "form input",
                        "input",
                    ]
                    locator = None
                    for sel in candidates:
                        loc = page.locator(sel).first
                        if loc.count() > 0:
                            locator = loc
                            break
                    if locator is None:
                        continue

                    locator.fill(test_url)
                    page.wait_for_timeout(200)

                    # heurísticas para o botão de submit
                    btn_candidates = [
                        "#form-button",
                        "form button[type='submit']",
                        "form button",
                        "button[type='submit']",
                    ]
                    btn = None
                    for sel in btn_candidates:
                        b = page.locator(sel).first
                        if b.count() > 0:
                            btn = b
                            break
                    if btn is None:
                        btn = page.get_by_role("button").first

                    try:
                        btn.click(timeout=5000)
                    except Exception:
                        pass

                    page.wait_for_timeout(5000)

                    # Evidências visuais + HTML
                    safe_name = re.sub(r"[^a-zA-Z0-9]+", "_", tool.split("/")[-1] + "_" + test_url[-12:])[:80]
                    try:
                        page.screenshot(path=str(out_dir / f"{safe_name}.png"), full_page=True)
                    except Exception:
                        pass
                    try:
                        (out_dir / f"{safe_name}.html").write_text(page.content(), encoding="utf-8")
                    except Exception:
                        pass

                    if args.pause:
                        page.pause()

            browser.close()

        results["instasaved_playwright_capture"] = {
            "headed": bool(args.headed),
            "events": pw_logs[:1200],
            "artifacts_dir": str(out_dir),
        }

    out_path = args.out
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    print(f"Wrote investigation report to: {out_path}")
    for url, data in results.items():
        if url == "instasaved_active_attempts":
            print(f"- {url} -> attempts={len(data.get('attempts', []))} csrf={data.get('csrf_token_present', False)}")
        elif "csrf_token_present" in data:
            print(
                f"- {url} -> {data.get('status_code', '?')} (csrf={data.get('csrf_token_present', False)}) scripts={len(data.get('script_srcs', []))} endpoints={len(data.get('candidate_endpoints', []))}"
            )
        else:
            print(f"- {url} -> {data.get('status_code', '?')} (js) endpoints={len(data.get('endpoints', []))}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
