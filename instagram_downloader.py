"""Backward-compatible script entrypoint.

This repository moved the implementation to the `src/monitor_instagram` package,
but the Windows wrapper scripts still invoke `python instagram_downloader.py`
from the project root. Keep this file to preserve that behavior.
"""

from __future__ import annotations

import sys
from argparse import ArgumentParser
from pathlib import Path


def _ensure_src_on_path() -> None:
    project_root = Path(__file__).resolve().parent
    src_dir = project_root / "src"
    if src_dir.is_dir():
        sys.path.insert(0, str(src_dir))


_ensure_src_on_path()

# Re-export public surface for legacy imports like `from instagram_downloader import load_config`.
from monitor_instagram.instagram_downloader import *  # noqa: F403
from monitor_instagram.instagram_downloader import main as _main  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = ArgumentParser(description="Run monitor-instagram download flow.")
    parser.add_argument("--config", default="config.json", help="Path to config JSON file.")
    args = parser.parse_args(argv)
    return int(_main(args.config))


if __name__ == "__main__":
    raise SystemExit(main())

