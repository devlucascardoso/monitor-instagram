"""Testes unitários para CurationStore (triagem Split-View)."""

from __future__ import annotations

from pathlib import Path

import pytest

from monitor_instagram.curation_store import CurationStore


def _seed_media(base: Path, rel: str, content: bytes = b"fake") -> Path:
    target = base / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return target


def test_list_items_filtra_extensoes_e_categorias(tmp_path: Path) -> None:
    _seed_media(tmp_path, "downloads/dav1app/stories/2026-04-23/clip.mp4")
    _seed_media(tmp_path, "downloads/dav1app/posts/2026-07-31/post.jpg")
    _seed_media(tmp_path, "downloads/dav1app/posts/2026-07-31/post.json")
    store = CurationStore(tmp_path)

    all_items = store.list_items(bucket="pending", category="all")
    assert len(all_items) == 2
    assert {item.filename for item in all_items} == {"clip.mp4", "post.jpg"}
    assert len(store.list_items(bucket="pending", category="stories")) == 1
    assert store.summarize_profiles("pending", "all") == [{"profile": "dav1app", "count": 2}]


def test_move_aprovar_limpa_pasta_vazia_e_desfaz(tmp_path: Path) -> None:
    src = _seed_media(tmp_path, "downloads/dav1app/stories/2026-04-23/clip.mp4", b"video")
    store = CurationStore(tmp_path)

    record = store.move_item("pending", "dav1app/stories/2026-04-23/clip.mp4", "approved")
    assert record.destination == tmp_path / "aprovados" / "dav1app" / "stories" / "clip.mp4"
    assert record.destination.is_file()
    assert not src.exists()
    assert not src.parent.exists()

    undone = store.undo_last()
    assert undone is not None
    assert src.is_file()
    assert not record.destination.exists()


def test_move_descartar_e_bloqueio_path_traversal(tmp_path: Path) -> None:
    _seed_media(tmp_path, "downloads/curycomex/posts/2026-05-01/foto.jpg")
    store = CurationStore(tmp_path)

    record = store.move_item("pending", "curycomex/posts/2026-05-01/foto.jpg", "discarded")
    assert record.destination == tmp_path / "descartados" / "curycomex" / "posts" / "foto.jpg"

    with pytest.raises(ValueError, match="fora do bucket"):
        store.resolve_media_path("pending", "../../config.json")


def test_move_resolve_colisao_de_nome_no_destino(tmp_path: Path) -> None:
    _seed_media(tmp_path, "aprovados/dav1app/stories/clip.mp4", b"antigo")
    _seed_media(tmp_path, "downloads/dav1app/stories/2026-04-23/clip.mp4", b"novo")
    store = CurationStore(tmp_path)

    record = store.move_item("pending", "dav1app/stories/2026-04-23/clip.mp4", "approved")
    assert record.destination.name == "clip_1.mp4"
    assert record.destination.read_bytes() == b"novo"


def test_bucket_size_e_empty_discarded(tmp_path: Path) -> None:
    _seed_media(tmp_path, "descartados/alice/stories/a.mp4", b"123456")
    _seed_media(tmp_path, "descartados/bob/posts/b.jpg", b"1234")
    _seed_media(tmp_path, "aprovados/alice/stories/keep.mp4", b"keep")
    store = CurationStore(tmp_path)

    assert store.bucket_size_bytes("discarded") == 10
    deleted, freed = store.empty_discarded()
    assert (deleted, freed) == (2, 10)
    assert store.bucket_size_bytes("discarded") == 0
    assert (tmp_path / "aprovados" / "alice" / "stories" / "keep.mp4").is_file()


def test_read_caption_em_pending_e_apos_mover(tmp_path: Path) -> None:
    _seed_media(tmp_path, "downloads/alice/posts/2026-12-20/alice_posts_999_1.jpg", b"img")
    meta = tmp_path / "downloads" / "alice" / "posts" / "2026-12-20" / "alice_posts_999.json"
    meta.write_text('{"caption": "Legenda de teste"}', encoding="utf-8")
    store = CurationStore(tmp_path)

    assert store.read_caption("pending", "alice/posts/2026-12-20/alice_posts_999_1.jpg") == "Legenda de teste"
    store.move_item("pending", "alice/posts/2026-12-20/alice_posts_999_1.jpg", "approved")
    assert store.read_caption("approved", "alice/posts/alice_posts_999_1.jpg") == "Legenda de teste"


def test_query_bucket_usa_cache_ate_refresh(tmp_path: Path) -> None:
    _seed_media(tmp_path, "downloads/alice/stories/2026-12-20/s1.mp4", b"1111")
    store = CurationStore(tmp_path)

    profiles, items, total = store.query_bucket(bucket="pending")
    assert (profiles, len(items), total) == ([{"profile": "alice", "count": 1}], 1, 4)

    _seed_media(tmp_path, "downloads/alice/stories/2026-12-20/s2.mp4", b"22222")
    _, items_cached, total_cached = store.query_bucket(bucket="pending")
    assert (len(items_cached), total_cached) == (1, 4)

    profiles_ref, items_ref, total_ref = store.query_bucket(bucket="pending", refresh=True)
    assert (profiles_ref, len(items_ref), total_ref) == ([{"profile": "alice", "count": 2}], 2, 9)


def test_read_caption_cacheia_ate_invalidar(tmp_path: Path) -> None:
    _seed_media(tmp_path, "downloads/alice/posts/2026-12-20/alice_posts_555_1.jpg", b"img")
    meta = tmp_path / "downloads" / "alice" / "posts" / "2026-12-20" / "alice_posts_555.json"
    meta.write_text('{"caption": "Original"}', encoding="utf-8")
    store = CurationStore(tmp_path)

    assert store.read_caption("pending", "alice/posts/2026-12-20/alice_posts_555_1.jpg") == "Original"
    meta.write_text('{"caption": "Atualizada"}', encoding="utf-8")
    assert store.read_caption("pending", "alice/posts/2026-12-20/alice_posts_555_1.jpg") == "Original"
    store.invalidate_cache("pending")
    assert store.read_caption("pending", "alice/posts/2026-12-20/alice_posts_555_1.jpg") == "Atualizada"


def test_read_caption_suporta_reels(tmp_path: Path) -> None:
    _seed_media(tmp_path, "downloads/alice/reels/2026-12-20/alice_reels_r42.mp4", b"vid")
    meta = tmp_path / "downloads" / "alice" / "reels" / "2026-12-20" / "alice_reels_r42.json"
    meta.write_text('{"caption": "Legenda do reel"}', encoding="utf-8")
    _seed_media(tmp_path, "downloads/alice/reels/2026-12-20/alice_reels_reel_101.mp4", b"vid2")
    meta_id = tmp_path / "downloads" / "alice" / "reels" / "2026-12-20" / "alice_reels_reel_101.json"
    meta_id.write_text('{"caption": "Legenda com underscore"}', encoding="utf-8")
    store = CurationStore(tmp_path)

    assert store.read_caption("pending", "alice/reels/2026-12-20/alice_reels_r42.mp4") == "Legenda do reel"
    assert store.read_caption("pending", "alice/reels/2026-12-20/alice_reels_reel_101.mp4") == "Legenda com underscore"

