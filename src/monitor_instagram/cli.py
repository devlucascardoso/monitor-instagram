"""CLI entry point for monitor-instagram."""

import argparse
import json
import sys

from .main import main
from .status import build_status_snapshot, render_status_text

__version__ = "0.1.0"


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="monitor-instagram",
        description="Automation focused on never missing stories from selected Instagram profiles.",
    )
    parser.add_argument(
        "--version", "-V",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser(
        "run",
        help="run the main stories download flow",
    )
    run_parser.add_argument(
        "--config", default="config.json",
        help="path to config file (default: config.json)",
    )

    status_parser = subparsers.add_parser(
        "status",
        help="show consolidated operational health",
    )
    status_parser.add_argument(
        "--config", default="config.json",
        help="path to config file (default: config.json)",
    )
    status_parser.add_argument(
        "--json", action="store_true",
        help="output as JSON",
    )

    preview_parser = subparsers.add_parser(
        "alert-preview",
        help="preview all alert message templates",
    )
    preview_parser.add_argument(
        "--lang", default="pt-BR", choices=["pt-BR", "en-US"],
        help="alert language (default: pt-BR)",
    )

    subparsers.add_parser(
        "test-notify",
        help="send a test notification via Telegram/SMTP (reads .env)",
    )

    digest_parser = subparsers.add_parser(
        "digest",
        help="show the last daily digest saved locally",
    )
    digest_parser.add_argument(
        "--config", default="config.json",
        help="path to config file (default: config.json)",
    )

    return parser


def cli(argv: list[str] | None = None) -> int:
    parser = _build_cli_parser()
    args = parser.parse_args(argv)

    if not args.command:
        print(
            f"monitor-instagram {__version__}\n"
            "No command specified. Use --help for usage.\n\n"
            "Quick start:\n"
            "  monitor-instagram run            Run the stories download flow\n"
            "  monitor-instagram status         Show operational health\n"
            "  monitor-instagram alert-preview  Preview alert templates\n"
            "  monitor-instagram test-notify    Send a test notification\n"
            "  monitor-instagram --help         Show all options",
            file=sys.stderr,
        )
        return 2

    if args.command == "run":
        return main()

    if args.command == "status":
        snapshot = build_status_snapshot(config_path=args.config)
        if args.json:
            print(json.dumps(snapshot, ensure_ascii=False, indent=2))
        else:
            print(render_status_text(snapshot))
        return 0

    if args.command == "alert-preview":
        from .alerts import render_alert_preview
        print(render_alert_preview(language=args.lang))
        return 0

    if args.command == "test-notify":
        from .alerts import send_test_notification
        from dotenv import load_dotenv
        try:
            load_dotenv()
        except ImportError:
            pass  # dotenv not installed; rely on actual env vars

        print("\U0001f4e1 Sending test notifications...\n")
        results = send_test_notification()
        for channel, status in results.items():
            icon = "\u2705" if status == "ok" else ("\u23ed\ufe0f" if "skipped" in status else "\u274c")
            print(f"  {icon} {channel}: {status}")
        print()
        return 0

    if args.command == "digest":
        from pathlib import Path
        from .config_runtime import load_config
        cfg = load_config(args.config)
        state_dir = Path(cfg.get("state_dir", "./state"))
        digest_path = state_dir / "last_daily_digest.txt"
        if digest_path.exists():
            print(digest_path.read_text(encoding="utf-8"))
        else:
            print(
                "\u2753 No local digest found.\n"
                f"   Expected at: {digest_path.resolve()}\n"
                "   The digest is saved automatically when the daily digest runs via the wrapper.\n"
                "   Make sure observability.daily_digest.enabled is true in your config.",
                file=sys.stderr,
            )
            return 1
        return 0

    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(cli(sys.argv[1:]))
