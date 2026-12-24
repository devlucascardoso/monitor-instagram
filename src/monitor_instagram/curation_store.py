"""Operações de sistema de arquivos para triagem de mídia (pendentes, aprovados, descartados)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

MEDIA_EXTENSIONS = frozenset({".mp4", ".mov", ".webm", ".jpg", ".jpeg", ".png", ".webp"})
VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".webm"})
VALID_CATEGORIES = frozenset({"stories", "posts", "reels", "highlights"})
BUCKET_DIRS = {"pending": "downloads", "approved": "aprovados", "discarded": "descartados"}


@dataclass(frozen=True)
class MediaItem:
    bucket: str
    profile: str
    category: str
    date_folder: str
    filename: str
    relpath: str
    kind: str
    size_bytes: int
    mtime: float = 0.0

    def to_dict(self) -> dict[str, object]:
        return {
            "bucket": self.bucket,
            "profile": self.profile,
            "category": self.category,
            "date": self.date_folder,
            "filename": self.filename,
            "relpath": self.relpath,
            "kind": self.kind,
            "size_bytes": self.size_bytes,
        }


@dataclass(frozen=True)
class MoveRecord:
    source: Path
    destination: Path
    from_bucket: str
    to_bucket: str


class CurationStore:
    """Gerencia listagem, movimentação e desfazer entre downloads/, aprovados/ e descartados/."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir.resolve()
        self._lock = threading.RLock()
        self._history: list[MoveRecord] = []
        self._cache: dict[str, list[MediaItem]] = {}
        self._caption_cache: dict[tuple[str, str], str] = {}

    def invalidate_cache(self, bucket: str | None = None) -> None:
        """Limpa o cache em memória de um bucket específico ou de todos."""
        with self._lock:
            if bucket is None:
                self._cache.clear()
                self._caption_cache.clear()
            else:
                self._cache.pop(bucket, None)
                if bucket == "pending":
                    self._caption_cache.clear()

    def _get_bucket_items(self, bucket: str, *, refresh: bool = False) -> list[MediaItem]:
        with self._lock:
            if refresh or bucket not in self._cache:
                root = self.bucket_root(bucket)
                scanned = self._scan_bucket(root, bucket, category="all", profile=None) if root.exists() else []
                self._cache[bucket] = sorted(scanned, key=lambda it: (it.profile, it.date_folder, it.filename), reverse=True)
            return list(self._cache[bucket])

    def query_bucket(
        self,
        *,
        bucket: str = "pending",
        category: str = "all",
        profile: str | None = None,
        refresh: bool = False,
    ) -> tuple[list[dict[str, object]], list[MediaItem], int]:
        """Retorna (perfis_contagem, itens_filtrados, total_bytes) com 1 única varredura cacheada."""
        all_items = self._get_bucket_items(bucket, refresh=refresh)
        cat_items = all_items if category == "all" else [it for it in all_items if it.category == category]
        counts: dict[str, int] = {}
        total_bytes = 0
        for item in cat_items:
            counts[item.profile] = counts.get(item.profile, 0) + 1
            total_bytes += item.size_bytes
        profiles = [{"profile": name, "count": count} for name, count in sorted(counts.items())]
        filtered = cat_items if not profile else [it for it in cat_items if it.profile == profile]
        return profiles, filtered, total_bytes

    def bucket_root(self, bucket: str) -> Path:
        """Retorna o diretório raiz de um bucket válido. Exemplo: store.bucket_root('pending')."""
        if bucket not in BUCKET_DIRS:
            raise ValueError(f"Bucket inválido: {bucket!r}; esperado um de {sorted(BUCKET_DIRS)}")
        return (self.base_dir / BUCKET_DIRS[bucket]).resolve()

    def resolve_media_path(self, bucket: str, relpath: str) -> Path:
        """Resolve caminho relativo dentro do bucket bloqueando path traversal."""
        root = self.bucket_root(bucket)
        candidate = (root / relpath).resolve()
        if root not in candidate.parents:
            raise ValueError(f"Caminho fora do bucket {bucket!r}: {relpath!r}")
        if not candidate.is_file():
            raise FileNotFoundError(f"Arquivo não encontrado em {bucket!r}: {relpath!r}")
        return candidate

    def list_items(
        self,
        bucket: str = "pending",
        category: str = "all",
        profile: str | None = None,
    ) -> list[MediaItem]:
        """Lista arquivos de mídia filtrados por bucket, categoria e perfil."""
        _, filtered, _ = self.query_bucket(bucket=bucket, category=category, profile=profile)
        return filtered

    def summarize_profiles(self, bucket: str = "pending", category: str = "all") -> list[dict[str, object]]:
        """Retorna contagem de itens por perfil para a barra lateral."""
        profiles, _, _ = self.query_bucket(bucket=bucket, category=category)
        return profiles

    def move_item(self, from_bucket: str, relpath: str, to_bucket: str) -> MoveRecord:
        """Move mídia entre buckets e limpa pasta de data vazia ao sair de pending."""
        if from_bucket == to_bucket:
            raise ValueError(f"Origem e destino iguais: {from_bucket!r}")
        source = self.resolve_media_path(from_bucket, relpath)
        profile, category = self._extract_profile_category(from_bucket, source)
        destination = self._build_destination(to_bucket, profile, category, source.name)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(destination))
        if from_bucket == "pending":
            self._prune_empty_parents(source.parent, self.bucket_root("pending") / profile / category)
        with self._lock:
            record = MoveRecord(source=source, destination=destination, from_bucket=from_bucket, to_bucket=to_bucket)
            self._history.append(record)
            self._update_cache_after_move(from_bucket, relpath, to_bucket, destination)
        return record

    def _update_cache_after_move(self, from_bucket: str, relpath: str, to_bucket: str, destination: Path) -> None:
        if from_bucket in self._cache:
            self._cache[from_bucket] = [it for it in self._cache[from_bucket] if it.relpath != relpath]
        if to_bucket in self._cache:
            parsed = self._parse_item(self.bucket_root(to_bucket), to_bucket, destination)
            if parsed is not None:
                self._cache[to_bucket].insert(0, parsed)
                self._cache[to_bucket].sort(key=lambda it: (it.profile, it.date_folder, it.filename), reverse=True)

    def undo_last(self) -> MoveRecord | None:
        """Desfaz a última movimentação registrada na sessão atual."""
        with self._lock:
            if not self._history:
                return None
            last = self._history.pop()
            if not last.destination.is_file():
                return None
            last.source.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(last.destination), str(last.source))
            self.invalidate_cache(last.from_bucket)
            self.invalidate_cache(last.to_bucket)
            return last

    def bucket_size_bytes(self, bucket: str, category: str = "all") -> int:
        """Retorna a soma em bytes das mídias existentes no bucket/categoria."""
        _, _, total_bytes = self.query_bucket(bucket=bucket, category=category)
        return total_bytes

    def empty_discarded(self) -> tuple[int, int]:
        """Remove definitivamente as mídias em descartados/ e retorna (arquivos, bytes)."""
        root = self.bucket_root("discarded")
        if not root.exists():
            return 0, 0
        removed = 0
        freed = 0
        for path in list(root.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in MEDIA_EXTENSIONS:
                continue
            freed += path.stat().st_size
            path.unlink()
            removed += 1
            self._prune_empty_parents(path.parent, root)
        with self._lock:
            self._history = [rec for rec in self._history if rec.to_bucket != "discarded" and rec.from_bucket != "discarded"]
            self.invalidate_cache("discarded")
        return removed, freed

    def read_caption(self, bucket: str, relpath: str) -> str:
        """Lê a legenda (caption) do JSON de metadados de um post ou reel, ou '' se não existir."""
        media_path = self.resolve_media_path(bucket, relpath)
        profile, category = self._extract_profile_category(bucket, media_path)
        meta_names = self._metadata_filenames_for_media(category, media_path)
        if not meta_names:
            return ""
        cache_key = (profile, meta_names[0])
        with self._lock:
            if cache_key in self._caption_cache:
                return self._caption_cache[cache_key]
        caption = ""
        for meta_name in meta_names:
            for meta_path in self._candidate_metadata_paths(media_path.parent, profile, category, meta_name):
                caption = self._load_caption_from_json(meta_path)
                if caption:
                    break
            if caption:
                break
        with self._lock:
            self._caption_cache[cache_key] = caption
        return caption

    def _metadata_filenames_for_media(self, category: str, media_path: Path) -> list[str]:
        if category == "posts":
            match = re.match(r"^(.+_posts_[^_]+)_\d+(?:_\d+)?\.[^.]+$", media_path.name)
            return [f"{match.group(1)}.json"] if match else []
        if category == "reels":
            names = [f"{media_path.stem}.json"]
            stripped = re.sub(r"_\d+$", "", media_path.stem)
            if stripped != media_path.stem:
                names.append(f"{stripped}.json")
            return names
        return []

    def reveal_in_explorer(self, bucket: str, relpath: str) -> Path:
        """Abre o Windows Explorer destacando o arquivo solicitado dentro do bucket."""
        target = self.resolve_media_path(bucket, relpath)
        subprocess.Popen(["explorer.exe", f"/select,{target}"])
        return target

    def _candidate_metadata_paths(self, media_dir: Path, profile: str, category: str, meta_name: str) -> list[Path]:
        candidates = [media_dir / meta_name]
        pending_cat = self.bucket_root("pending") / profile / category
        if pending_cat.exists():
            candidates.extend(pending_cat.rglob(meta_name))
        return candidates

    def _load_caption_from_json(self, meta_path: Path) -> str:
        if not meta_path.is_file():
            return ""
        try:
            payload = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return ""
        caption = payload.get("caption") if isinstance(payload, dict) else ""
        return caption.strip() if isinstance(caption, str) else ""

    def _scan_bucket(
        self,
        root: Path,
        bucket: str,
        category: str,
        profile: str | None,
    ) -> list[MediaItem]:
        items: list[MediaItem] = []
        for path in root.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in MEDIA_EXTENSIONS:
                continue
            parsed = self._parse_item(root, bucket, path)
            if parsed is None:
                continue
            if category != "all" and parsed.category != category:
                continue
            if profile and parsed.profile != profile:
                continue
            items.append(parsed)
        return items

    def _parse_item(self, root: Path, bucket: str, path: Path) -> MediaItem | None:
        rel = path.relative_to(root)
        parts = rel.parts
        if len(parts) < 3 or parts[1] not in VALID_CATEGORIES:
            return None
        date_folder = parts[2] if len(parts) >= 4 else "sem-data"
        kind = "video" if path.suffix.lower() in VIDEO_EXTENSIONS else "image"
        stat = path.stat()
        return MediaItem(
            bucket=bucket,
            profile=parts[0],
            category=parts[1],
            date_folder=date_folder,
            filename=path.name,
            relpath=rel.as_posix(),
            kind=kind,
            size_bytes=stat.st_size,
            mtime=stat.st_mtime,
        )

    def _extract_profile_category(self, bucket: str, path: Path) -> tuple[str, str]:
        parts = path.relative_to(self.bucket_root(bucket)).parts
        if len(parts) < 3 or parts[1] not in VALID_CATEGORIES:
            raise ValueError(f"Estrutura inesperada para {path}; esperado <perfil>/<stories|posts|reels|highlights>/...")
        return parts[0], parts[1]

    def _build_destination(self, to_bucket: str, profile: str, category: str, filename: str) -> Path:
        target_dir = self.bucket_root(to_bucket) / profile / category
        candidate = target_dir / filename
        if not candidate.exists():
            return candidate
        stem, suffix = candidate.stem, candidate.suffix
        index = 1
        while (target_dir / f"{stem}_{index}{suffix}").exists():
            index += 1
        return target_dir / f"{stem}_{index}{suffix}"

    def _prune_empty_parents(self, current: Path, stop_at: Path) -> None:
        while current != stop_at and stop_at in current.parents:
            if any(current.iterdir()):
                break
            current.rmdir()
            current = current.parent
