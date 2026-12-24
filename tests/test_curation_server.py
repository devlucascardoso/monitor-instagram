"""Testes de integração HTTP local para CurationHttpServer."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

from monitor_instagram.curation_server import create_curation_server


@pytest.fixture
def curation_url(tmp_path: Path) -> Iterator[tuple[str, Path]]:
    media = tmp_path / "downloads" / "dav1app" / "stories" / "2026-04-23" / "clip.mp4"
    media.parent.mkdir(parents=True, exist_ok=True)
    media.write_bytes(b"0123456789")
    server = create_curation_server(tmp_path, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", tmp_path
    finally:
        server.shutdown()
        server.server_close()


def test_get_ui_e_api_items(curation_url: tuple[str, Path]) -> None:
    base_url, _ = curation_url
    html = urllib.request.urlopen(f"{base_url}/").read().decode("utf-8")
    assert "Curadoria — MonitorInstagram" in html

    payload = json.loads(urllib.request.urlopen(f"{base_url}/api/items?bucket=pending").read().decode("utf-8"))
    assert payload["profiles"] == [{"profile": "dav1app", "count": 1}]
    assert payload["selected_profile"] == "dav1app"
    assert payload["items"][0]["filename"] == "clip.mp4"
    assert payload["bucket_bytes"] == 10


def test_media_range_e_protecao_404(curation_url: tuple[str, Path]) -> None:
    base_url, _ = curation_url
    req = urllib.request.Request(
        f"{base_url}/media/pending/dav1app/stories/2026-04-23/clip.mp4",
        headers={"Range": "bytes=2-5"},
    )
    with urllib.request.urlopen(req) as resp:
        assert resp.status == 206
        assert resp.headers["Content-Range"] == "bytes 2-5/10"
        assert resp.read() == b"2345"

    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(f"{base_url}/media/pending/../../config.json")
    assert exc.value.code == 404


def test_move_undo_e_json_invalido(curation_url: tuple[str, Path]) -> None:
    base_url, tmp_path = curation_url
    move_req = urllib.request.Request(
        f"{base_url}/api/move",
        data=json.dumps({
            "from_bucket": "pending",
            "relpath": "dav1app/stories/2026-04-23/clip.mp4",
            "to_bucket": "approved",
        }).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    moved = json.loads(urllib.request.urlopen(move_req).read().decode("utf-8"))
    assert moved == {"moved_to": "clip.mp4"}
    assert (tmp_path / "aprovados" / "dav1app" / "stories" / "clip.mp4").is_file()

    undo_req = urllib.request.Request(f"{base_url}/api/undo", method="POST")
    undone = json.loads(urllib.request.urlopen(undo_req).read().decode("utf-8"))
    assert undone == {"undone": True}
    assert (tmp_path / "downloads" / "dav1app" / "stories" / "2026-04-23" / "clip.mp4").is_file()

    bad_req = urllib.request.Request(f"{base_url}/api/move", data=b"{invalid", method="POST")
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(bad_req)
    assert exc.value.code == 400


def test_api_caption_e_empty_discarded(curation_url: tuple[str, Path]) -> None:
    base_url, tmp_path = curation_url
    post_dir = tmp_path / "downloads" / "alice" / "posts" / "2026-12-20"
    post_dir.mkdir(parents=True, exist_ok=True)
    (post_dir / "alice_posts_777_1.jpg").write_bytes(b"abc")
    (post_dir / "alice_posts_777.json").write_text('{"caption": "Oi mundo"}', encoding="utf-8")

    cap = json.loads(
        urllib.request.urlopen(f"{base_url}/api/caption?bucket=pending&relpath=alice/posts/2026-12-20/alice_posts_777_1.jpg")
        .read()
        .decode("utf-8")
    )
    assert cap == {"caption": "Oi mundo"}

    trash = tmp_path / "descartados" / "alice" / "stories" / "old.mp4"
    trash.parent.mkdir(parents=True, exist_ok=True)
    trash.write_bytes(b"12345")
    empty_req = urllib.request.Request(f"{base_url}/api/empty-discarded", method="POST")
    res = json.loads(urllib.request.urlopen(empty_req).read().decode("utf-8"))
    assert res == {"deleted": 1, "freed_bytes": 5}
    assert not trash.exists()


def test_api_reveal_usa_callback_injetado(tmp_path: Path) -> None:
    media = tmp_path / "downloads" / "alice" / "stories" / "2026-12-20" / "clip.mp4"
    media.parent.mkdir(parents=True, exist_ok=True)
    media.write_bytes(b"123")
    calls: list[tuple[str, str]] = []

    def fake_reveal(bucket: str, relpath: str) -> Path:
        calls.append((bucket, relpath))
        return media

    server = create_curation_server(tmp_path, port=0, reveal_fn=fake_reveal)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}/api/reveal",
            data=json.dumps({"bucket": "pending", "relpath": "alice/stories/2026-12-20/clip.mp4"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        res = json.loads(urllib.request.urlopen(req).read().decode("utf-8"))
        assert res == {"revealed": str(media)}
        assert calls == [("pending", "alice/stories/2026-12-20/clip.mp4")]
    finally:
        server.shutdown()
        server.server_close()


def test_post_bloqueia_origem_externa_e_aceita_local(curation_url: tuple[str, Path]) -> None:
    base_url, tmp_path = curation_url
    trash = tmp_path / "descartados" / "alice" / "stories" / "keep.mp4"
    trash.parent.mkdir(parents=True, exist_ok=True)
    trash.write_bytes(b"12345")

    evil_req = urllib.request.Request(
        f"{base_url}/api/empty-discarded",
        headers={"Origin": "https://evil.example"},
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(evil_req)
    assert exc.value.code == 403
    assert trash.exists()

    cross_site_req = urllib.request.Request(
        f"{base_url}/api/empty-discarded",
        headers={"Sec-Fetch-Site": "cross-site"},
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(cross_site_req)
    assert exc.value.code == 403
    assert trash.exists()

    local_req = urllib.request.Request(
        f"{base_url}/api/empty-discarded",
        headers={"Origin": base_url},
        method="POST",
    )
    res = json.loads(urllib.request.urlopen(local_req).read().decode("utf-8"))
    assert res == {"deleted": 1, "freed_bytes": 5}
    assert not trash.exists()


def test_api_diagnostics_e_config_v2(curation_url: tuple[str, Path]) -> None:
    base_url, tmp_path = curation_url
    diag_empty = json.loads(urllib.request.urlopen(f"{base_url}/api/diagnostics").read().decode("utf-8"))
    assert diag_empty["config_exists"] is False
    assert diag_empty["recent_errors"] == []

    cfg_empty = json.loads(urllib.request.urlopen(f"{base_url}/api/config").read().decode("utf-8"))
    assert cfg_empty["exists"] is False
    assert cfg_empty["config"]["version"] == 2

    log_dir = tmp_path / "runs" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "stories_run_20261220_100000.json").write_text(
        json.dumps(
            {
                "run_id": "r-diag",
                "profiles": [
                    {
                        "username": "alice",
                        "provider_statuses": {"anonyig": "ok", "instasaved": "timeout"},
                        "extractor_errors": ["instasaved: timeout"],
                    }
                ],
                "totals": {"extracted": 1, "downloaded": 1, "failed_downloads": 0},
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "config.json").write_text(
        json.dumps({"profiles": ["alice"], "categories": ["stories"], "log_dir": str(log_dir)}),
        encoding="utf-8",
    )

    cfg_migrated = json.loads(urllib.request.urlopen(f"{base_url}/api/config").read().decode("utf-8"))
    assert cfg_migrated["exists"] is True
    assert cfg_migrated["config"]["profiles"] == [{"username": "alice", "stories": True, "posts": False, "reels": False, "highlights": False}]

    diag_ok = json.loads(urllib.request.urlopen(f"{base_url}/api/diagnostics").read().decode("utf-8"))
    assert diag_ok["config_exists"] is True
    assert diag_ok["latest_run"]["run_id"] == "r-diag"
    assert diag_ok["provider_availability"]["anonyig"]["availability_pct"] == 100.0
    assert len(diag_ok["recent_errors"]) == 1

    save_req = urllib.request.Request(
        f"{base_url}/api/config",
        data=json.dumps(
            {
                "version": 2,
                "profiles": [{"username": "@bob", "stories": True, "posts": True}],
                "posts": {"lookback_days": 5, "max_pages": 2, "max_items_per_profile": 20},
            }
        ).encode("utf-8"),
        headers={"Content-Type": "application/json", "Origin": base_url},
        method="POST",
    )
    saved = json.loads(urllib.request.urlopen(save_req).read().decode("utf-8"))
    assert saved == {"saved": True, "profiles_count": 1}
    assert (tmp_path / "config.json.bak").is_file()
    persisted = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert persisted["profiles"] == [{"username": "bob", "stories": True, "posts": True, "reels": False, "highlights": False}]

    bad_req = urllib.request.Request(
        f"{base_url}/api/config",
        data=json.dumps({"profiles": "not-a-list"}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Origin": base_url},
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(bad_req)
    assert exc.value.code == 400

    evil_req = urllib.request.Request(
        f"{base_url}/api/config",
        data=json.dumps({"profiles": []}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(evil_req)
    assert exc.value.code == 403


def test_api_config_preserva_reels_highlights_e_valida(curation_url: tuple[str, Path]) -> None:
    base_url, tmp_path = curation_url
    log_dir = tmp_path / "runs" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    save_req = urllib.request.Request(
        f"{base_url}/api/config",
        data=json.dumps(
            {
                "version": 2,
                "app": {"log_dir": str(log_dir)},
                "profiles": [
                    {"username": "carol", "stories": True, "posts": False, "reels": True, "highlights": True}
                ],
                "reels": {"lookback_days": 5, "max_pages": 1, "max_items_per_profile": 10},
                "highlights": {"max_albums_per_profile": 5, "max_items_per_profile": 20},
            }
        ).encode("utf-8"),
        headers={"Content-Type": "application/json", "Origin": base_url},
        method="POST",
    )
    saved = json.loads(urllib.request.urlopen(save_req).read().decode("utf-8"))
    assert saved == {"saved": True, "profiles_count": 1}
    persisted = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert persisted["profiles"][0]["reels"] is True
    assert persisted["profiles"][0]["highlights"] is True

    bad_reels = urllib.request.Request(
        f"{base_url}/api/config",
        data=json.dumps(
            {
                "version": 2,
                "profiles": [{"username": "carol", "reels": True}],
                "reels": {"lookback_days": 99},
            }
        ).encode("utf-8"),
        headers={"Content-Type": "application/json", "Origin": base_url},
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(bad_reels)
    assert exc.value.code == 400
    assert not (tmp_path / "config.json.tmp").exists()

    (log_dir / "stories_run_20261221_120000.json").write_text(
        json.dumps(
            {
                "run_id": "r-multi",
                "profiles": [],
                "reels": {"profiles": [{"username": "carol", "extractor_errors": ["reels timeout"]}]},
                "highlights": {"profiles": [{"username": "carol", "extractor_errors": ["hl blocked"]}]},
                "totals": {"extracted": 0, "downloaded": 0, "failed_downloads": 0},
            }
        ),
        encoding="utf-8",
    )
    diag = json.loads(urllib.request.urlopen(f"{base_url}/api/diagnostics").read().decode("utf-8"))
    assert {e["category"] for e in diag["recent_errors"]} == {"reels", "highlights"}

    traversal_req = urllib.request.Request(
        f"{base_url}/api/config",
        data=json.dumps({"version": 2, "profiles": [{"username": "../../evil", "stories": True}]}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Origin": base_url},
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(traversal_req)
    assert exc.value.code == 400

    rel_req = urllib.request.Request(
        f"{base_url}/api/config",
        data=json.dumps(
            {"version": 2, "app": {"log_dir": "./runs/logs"}, "profiles": [{"username": "carol", "stories": True}]}
        ).encode("utf-8"),
        headers={"Content-Type": "application/json", "Origin": base_url},
        method="POST",
    )
    assert urllib.request.urlopen(rel_req).status == 200
    diag_rel = json.loads(urllib.request.urlopen(f"{base_url}/api/diagnostics").read().decode("utf-8"))
    assert diag_rel["latest_run"]["run_id"] == "r-multi"


def test_api_feed_e_filtros(curation_url: tuple[str, Path]) -> None:
    base_url, tmp_path = curation_url
    other = tmp_path / "downloads" / "alice" / "posts" / "2026-12-21" / "pic.jpg"
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_bytes(b"imgdata")

    all_feed = json.loads(urllib.request.urlopen(f"{base_url}/api/feed?bucket=pending").read().decode("utf-8"))
    assert all_feed["total_items"] == 2
    assert len(all_feed["profiles"]) == 2

    only_posts = json.loads(urllib.request.urlopen(f"{base_url}/api/feed?bucket=pending&category=posts").read().decode("utf-8"))
    assert only_posts["total_items"] == 1
    assert only_posts["items"][0]["profile"] == "alice"

    searched = json.loads(urllib.request.urlopen(f"{base_url}/api/feed?bucket=pending&q=dav1").read().decode("utf-8"))
    assert searched["total_items"] == 1
    assert searched["items"][0]["profile"] == "dav1app"

    # Ordenacao por mtime real: mesmo dia (nao Z->A por username) e highlights antigo nao fura fila
    import os

    older_hl = tmp_path / "downloads" / "mid_profile" / "highlights" / "viagem_2026_hl_1" / "h1.jpg"
    older_hl.parent.mkdir(parents=True, exist_ok=True)
    older_hl.write_bytes(b"hl")
    os.utime(older_hl, (1000.0, 1000.0))

    same_day_old = tmp_path / "downloads" / "zzz_profile" / "stories" / "2026-12-23" / "zzz_profile_s1.jpg"
    same_day_old.parent.mkdir(parents=True, exist_ok=True)
    same_day_old.write_bytes(b"old")
    os.utime(same_day_old, (2000.0, 2000.0))

    same_day_new = tmp_path / "downloads" / "aaa_profile" / "stories" / "2026-12-23" / "aaa_profile_s1.jpg"
    same_day_new.parent.mkdir(parents=True, exist_ok=True)
    same_day_new.write_bytes(b"new")
    os.utime(same_day_new, (3000.0, 3000.0))

    ordered = json.loads(urllib.request.urlopen(f"{base_url}/api/feed?bucket=pending&refresh=1&limit=5").read().decode("utf-8"))
    profiles_order = [it["profile"] for it in ordered["items"]]
    assert profiles_order.index("aaa_profile") < profiles_order.index("zzz_profile")
    assert profiles_order.index("zzz_profile") < profiles_order.index("mid_profile")


def test_api_run_background_e_protecao_csrf(tmp_path: Path) -> None:
    import time

    started = threading.Event()
    release = threading.Event()

    def fake_run(cfg_path: str) -> int:
        started.set()
        release.wait(timeout=2)
        return 0

    server = create_curation_server(tmp_path, port=0, run_fn=fake_run)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        # 400 sem config.json
        no_cfg = urllib.request.Request(f"{base_url}/api/run", headers={"Origin": base_url}, method="POST")
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(no_cfg)
        assert exc.value.code == 400

        (tmp_path / "config.json").write_text(json.dumps({"version": 2, "profiles": []}), encoding="utf-8")

        # 403 origem cruzada
        evil = urllib.request.Request(f"{base_url}/api/run", headers={"Origin": "https://evil.example"}, method="POST")
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(evil)
        assert exc.value.code == 403

        # 202 inicia em background
        start_req = urllib.request.Request(f"{base_url}/api/run", headers={"Origin": base_url}, method="POST")
        with urllib.request.urlopen(start_req) as resp:
            assert resp.status == 202
        assert started.wait(timeout=2)

        # 409 enquanto em execucao
        dup_req = urllib.request.Request(f"{base_url}/api/run", headers={"Origin": base_url}, method="POST")
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(dup_req)
        assert exc.value.code == 409

        release.set()
        for _ in range(40):
            st = json.loads(urllib.request.urlopen(f"{base_url}/api/run-status").read().decode("utf-8"))
            if not st["running"]:
                break
            time.sleep(0.05)
        assert st["running"] is False
        assert st["exit_code"] == 0
    finally:
        release.set()
        server.shutdown()
        server.server_close()


def test_api_feed_thumb_single_profile_run_e_schedule(tmp_path: Path) -> None:
    import time

    img = tmp_path / "downloads" / "alice" / "posts" / "2026-12-22" / "cover.jpg"
    img.parent.mkdir(parents=True, exist_ok=True)
    img.write_bytes(b"imgdata")
    (tmp_path / "config.json").write_text(
        json.dumps(
            {
                "version": 2,
                "profiles": [
                    {"username": "alice", "stories": True, "posts": True, "reels": False, "highlights": False},
                    {"username": "bob", "stories": True, "posts": False, "reels": False, "highlights": False},
                ],
            }
        ),
        encoding="utf-8",
    )
    captured_profiles: list[list[str]] = []
    captured_schedules: list[dict[str, object]] = []

    def fake_run(cfg_path: str) -> int:
        from monitor_instagram.reporting import LOGGER

        parsed = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        captured_profiles.append([p["username"] for p in parsed.get("profiles", [])])
        LOGGER.info("Processando @alice (1/1)")
        return 0

    def fake_schedule(opts: dict[str, object]) -> dict[str, object]:
        captured_schedules.append(opts)
        return {"applied": True, "platform": "windows", "cron_line": "0 */2 * * *"}

    server = create_curation_server(tmp_path, port=0, run_fn=fake_run, schedule_fn=fake_schedule)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        feed = json.loads(urllib.request.urlopen(f"{base_url}/api/feed?bucket=pending").read().decode("utf-8"))
        alice = next(p for p in feed["profiles"] if p["profile"] == "alice")
        assert alice["thumb_url"].endswith("/alice/posts/2026-12-22/cover.jpg")

        bad_prof = urllib.request.Request(
            f"{base_url}/api/run",
            data=json.dumps({"profile": "../../evil"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": base_url},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(bad_prof)
        assert exc.value.code == 400

        single_req = urllib.request.Request(
            f"{base_url}/api/run",
            data=json.dumps({"profile": "alice"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": base_url},
            method="POST",
        )
        assert urllib.request.urlopen(single_req).status == 202
        for _ in range(40):
            st = json.loads(urllib.request.urlopen(f"{base_url}/api/run-status").read().decode("utf-8"))
            if not st["running"]:
                break
            time.sleep(0.05)
        assert captured_profiles == [["alice"]]
        assert "Processando @alice (1/1)" in st["last_log"]
        assert not (tmp_path / ".single_run_config.tmp.json").exists()

        sched_req = urllib.request.Request(
            f"{base_url}/api/schedule",
            data=json.dumps({"mode": "hourly", "interval_hours": 2, "add_logon_trigger": False}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": base_url},
            method="POST",
        )
        sched_res = json.loads(urllib.request.urlopen(sched_req).read().decode("utf-8"))
        assert sched_res["applied"] is True
        assert captured_schedules[0]["interval_hours"] == 2

        bad_sched = urllib.request.Request(
            f"{base_url}/api/schedule",
            data=json.dumps({"mode": "hourly", "interval_hours": 99}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": base_url},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(bad_sched)
        assert exc.value.code == 400

        evil_sched = urllib.request.Request(
            f"{base_url}/api/schedule",
            data=json.dumps({"mode": "hourly", "interval_hours": 1}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(evil_sched)
        assert exc.value.code == 403
    finally:
        server.shutdown()
        server.server_close()


def test_regressao_configure_logging_feed_reels_e_cron_minutos(tmp_path: Path) -> None:
    import time
    from monitor_instagram.curation_jobs import build_cron_lines
    from monitor_instagram.reporting import configure_logging, LOGGER

    img = tmp_path / "downloads" / "alice" / "posts" / "2026-12-22" / "cover.jpg"
    img.parent.mkdir(parents=True, exist_ok=True)
    img.write_bytes(b"imgdata")
    (tmp_path / "config.json").write_text(
        json.dumps({"version": 2, "profiles": [{"username": "alice", "stories": True, "posts": True}]}),
        encoding="utf-8",
    )

    def real_log_run(cfg_path: str) -> int:
        configure_logging(tmp_path / "runs" / "logs", "r-live")
        LOGGER.info("Processando @alice apos configure_logging")
        return 0

    server = create_curation_server(tmp_path, port=0, run_fn=real_log_run)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        # #4: filtro category=reels deve preservar thumb_url e contagem das bolinhas
        reels_feed = json.loads(urllib.request.urlopen(f"{base_url}/api/feed?bucket=pending&category=reels").read().decode("utf-8"))
        assert reels_feed["items"] == []
        alice = next(p for p in reels_feed["profiles"] if p["profile"] == "alice")
        assert alice["count"] == 1
        assert alice["thumb_url"].endswith("/alice/posts/2026-12-22/cover.jpg")

        # #1: handler de progresso ao vivo sobrevive a configure_logging()
        req = urllib.request.Request(
            f"{base_url}/api/run",
            data=json.dumps({"profile": "alice"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": base_url},
            method="POST",
        )
        assert urllib.request.urlopen(req).status == 202
        for _ in range(40):
            st = json.loads(urllib.request.urlopen(f"{base_url}/api/run-status").read().decode("utf-8"))
            if not st["running"]:
                break
            time.sleep(0.05)
        assert "Processando @alice apos configure_logging" in st["last_log"]
        assert not list(tmp_path.glob(".single_run_*.tmp.json"))
    finally:
        server.shutdown()
        server.server_close()

    # #5: minutos diferentes geram 2 linhas cron separadas
    cron = build_cron_lines("twice_daily", 1, ["09:30", "21:00"], Path("/app"))
    lines = cron.splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("30 9 * * *")
    assert lines[1].startswith("0 21 * * *")


def test_review_fixes_v031_round2(tmp_path: Path) -> None:
    from monitor_instagram.config_runtime import load_config
    from monitor_instagram.config_v2 import migrate_config_v1_to_v2, normalize_config_v2_to_runtime
    from monitor_instagram.curation_jobs import build_cron_lines, build_single_profile_config
    from monitor_instagram.main import _profiles_for_category

    # #1: migração v1 -> v2 preserva usernames que só existem em category_profiles
    v1_readme = {
        "profiles": ["fallback_profile"],
        "categories": ["stories", "posts"],
        "category_profiles": {"stories": ["cristiano", "leomessi"], "posts": "all"},
        "posts": {"enabled": True},
    }
    migrated = migrate_config_v1_to_v2(v1_readme)
    assert [p["username"] for p in migrated["profiles"]] == ["fallback_profile", "cristiano", "leomessi"]

    # #2: desmarcar todas as categorias pausa o perfil (sem fallback para cfg["profiles"])
    paused_v2 = {
        "version": 2,
        "profiles": [{"username": "bob", "stories": False, "posts": False, "reels": False, "highlights": False}],
    }
    paused_runtime = normalize_config_v2_to_runtime(paused_v2)
    assert paused_runtime["category_profiles"]["stories"] == []
    assert _profiles_for_category(paused_runtime, "stories") == []

    # #3: build_single_profile_config em v1 não vaza posts para quem só monitora stories
    v1_cfg = tmp_path / "v1.json"
    v1_cfg.write_text(
        json.dumps(
            {
                "profiles": ["alice", "bob"],
                "categories": ["stories", "posts"],
                "category_profiles": {"stories": ["alice"], "posts": ["bob"]},
                "posts": {"enabled": True},
            }
        ),
        encoding="utf-8",
    )
    single_alice = build_single_profile_config(v1_cfg, "alice")
    alice_runtime = normalize_config_v2_to_runtime(single_alice)
    assert _profiles_for_category(alice_runtime, "stories") == ["alice"]
    assert _profiles_for_category(alice_runtime, "posts") == []

    # #4: load_config resolve output_dir/state_dir/log_dir relativos contra config_path.parent
    loaded = load_config(v1_cfg)
    assert Path(loaded["output_dir"]) == (tmp_path / "downloads").resolve()
    assert Path(loaded["state_dir"]) == (tmp_path / "state").resolve()
    assert Path(loaded["log_dir"]) == (tmp_path / "runs" / "logs").resolve()

    # #7: cron coloca aspas em diretórios com espaço
    cron_spaced = build_cron_lines("hourly", 2, ["10:00"], Path("/home/user/Meus Projetos"))
    assert "'/home/user/Meus Projetos'" in cron_spaced or '"\\home\\user\\Meus Projetos"' in cron_spaced or "'\\home\\user\\Meus Projetos'" in cron_spaced
