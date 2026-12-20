"""Operações de sistema de arquivos para triagem de mídia (pendentes, aprovados, descartados)."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

MEDIA_EXTENSIONS = frozenset({".mp4", ".mov", ".webm", ".jpg", ".jpeg", ".png", ".webp"})
VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".webm"})
VALID_CATEGORIES = frozenset({"stories", "posts"})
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
        self._history: list[MoveRecord] = []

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
        root = self.bucket_root(bucket)
        if not root.exists():
            return []
        items = self._scan_bucket(root, bucket, category, profile)
        return sorted(items, key=lambda it: (it.profile, it.date_folder, it.filename), reverse=True)

    def summarize_profiles(self, bucket: str = "pending", category: str = "all") -> list[dict[str, object]]:
        """Retorna contagem de itens por perfil para a barra lateral."""
        counts: dict[str, int] = {}
        for item in self.list_items(bucket=bucket, category=category):
            counts[item.profile] = counts.get(item.profile, 0) + 1
        return [{"profile": name, "count": count} for name, count in sorted(counts.items())]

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
        record = MoveRecord(source=source, destination=destination, from_bucket=from_bucket, to_bucket=to_bucket)
        self._history.append(record)
        return record

    def undo_last(self) -> MoveRecord | None:
        """Desfaz a última movimentação registrada na sessão atual."""
        if not self._history:
            return None
        last = self._history.pop()
        if not last.destination.is_file():
            return None
        last.source.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(last.destination), str(last.source))
        return last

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
        return MediaItem(
            bucket=bucket,
            profile=parts[0],
            category=parts[1],
            date_folder=date_folder,
            filename=path.name,
            relpath=rel.as_posix(),
            kind=kind,
            size_bytes=path.stat().st_size,
        )

    def _extract_profile_category(self, bucket: str, path: Path) -> tuple[str, str]:
        parts = path.relative_to(self.bucket_root(bucket)).parts
        if len(parts) < 3 or parts[1] not in VALID_CATEGORIES:
            raise ValueError(f"Estrutura inesperada para {path}; esperado <perfil>/<stories|posts>/...")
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
