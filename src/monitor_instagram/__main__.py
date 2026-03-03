"""Allow running via `python -m instagram_downloader`."""

from .cli import cli

raise SystemExit(cli())
