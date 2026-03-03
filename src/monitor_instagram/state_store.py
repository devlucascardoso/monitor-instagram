import json
import os
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Set

from .reporting import LOGGER


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_seen_keys(path: Path) -> Set[str]:
    if not path.exists():
        return set()

    try:
        with path.open("r", encoding="utf-8") as file:
            data = json.load(file)
    except Exception as exc:
        backup = path.with_suffix(path.suffix + f".corrupt.{int(time.time())}")
        try:
            path.replace(backup)
        except OSError:
            pass
        LOGGER.error("Estado invalido em %s (%s). Arquivo foi resetado.", path, exc)
        return set()

    if not isinstance(data, list):
        LOGGER.error("Estado invalido em %s (esperado: lista JSON). Arquivo sera resetado.", path)
        return set()

    return {str(item) for item in data}


def save_seen_keys(path: Path, keys: Set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(path.suffix + ".tmp")
    with temp_path.open("w", encoding="utf-8") as file:
        json.dump(sorted(keys), file, ensure_ascii=False, indent=2)
    temp_path.replace(path)


@contextmanager
def exclusive_lock(lock_path: Path, stale_minutes: int):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    stale_seconds = max(60, int(stale_minutes) * 60)

    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                age = time.time() - lock_path.stat().st_mtime
            except OSError:
                age = 0

            if age > stale_seconds:
                LOGGER.warning("Lock antigo detectado (%s). Removendo lock stale.", lock_path)
                try:
                    lock_path.unlink()
                except OSError:
                    pass
                continue

            raise RuntimeError(f"Ja existe uma execucao em andamento (lock: {lock_path})")

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump({"pid": os.getpid(), "created_at": _utc_now_iso()}, file)
        yield
    finally:
        try:
            lock_path.unlink()
        except OSError:
            pass
