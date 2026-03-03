import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

LOGGER = logging.getLogger("instagram_downloader")


@dataclass
class ProfileRunStats:
    username: str
    extracted: int = 0
    downloaded: int = 0
    skipped_seen: int = 0
    failed_downloads: int = 0
    profile_status: str = "unknown"
    providers: Dict[str, int] = field(default_factory=dict)
    provider_statuses: Dict[str, str] = field(default_factory=dict)
    provider_outcomes: Dict[str, Dict[str, int]] = field(default_factory=dict)
    extractor_errors: List[str] = field(default_factory=list)
    started_at: str = ""
    finished_at: str = ""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def configure_logging(log_dir: Path, run_id: str) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / f"stories_run_{run_id}.log"

    LOGGER.handlers.clear()
    LOGGER.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    LOGGER.addHandler(stream_handler)

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(formatter)
    LOGGER.addHandler(file_handler)

    return log_file


def write_run_report(log_dir: Path, report: dict) -> Path:
    report_path = log_dir / f"stories_run_{report['run_id']}.json"
    temp_path = report_path.with_suffix(report_path.suffix + ".tmp")
    with temp_path.open("w", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    temp_path.replace(report_path)
    return report_path
