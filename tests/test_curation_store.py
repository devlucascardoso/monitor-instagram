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

