"""CLI entry point for monitor-instagram."""

import argparse
import json
import sys
from pathlib import Path

from .main import main
from .status import build_status_snapshot, render_status_text

__version__ = "0.3.1"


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

    config_parser = subparsers.add_parser(
        "config",
        help="config file utilities",
    )
    config_subparsers = config_parser.add_subparsers(dest="config_command")
    migrate_parser = config_subparsers.add_parser(
        "migrate",
        help="migrate legacy config to v2 shape",
    )
    migrate_parser.add_argument("--input", default="config.json", help="source config path")
    migrate_parser.add_argument("--output", default="config.v2.json", help="target config path")
    migrate_parser.add_argument("--force", action="store_true", help="overwrite target file")

    ui_parser = subparsers.add_parser(
        "ui",
        help="open the local web UI (Home, Profile, Triage, Profiles, Diagnostics)",
    )
    ui_parser.add_argument("--port", type=int, default=8765, help="local port (default: 8765)")
    ui_parser.add_argument("--base-dir", default=".", help="project root directory (default: .)")
    ui_parser.add_argument("--no-browser", action="store_true", help="do not open browser automatically")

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
        return main(args.config)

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
        try:
            from dotenv import load_dotenv  # pyrefly: ignore[missing-import]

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

    if args.command == "config":
        if args.config_command == "migrate":
            return _migrate_config_command(args.input, args.output, args.force)
        print("No config command specified. Use 'monitor-instagram config --help'.", file=sys.stderr)
        return 2

    if args.command == "ui":
        return _run_ui_command(base_dir=Path(args.base_dir), port=args.port, open_browser=not args.no_browser)

    parser.print_help()
    return 2


def _run_ui_command(*, base_dir: Path, port: int, open_browser: bool) -> int:
    import webbrowser
    from .curation_server import create_curation_server

    server = create_curation_server(base_dir.resolve(), port=port)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Monitor Instagram UI ativa em {url} (Ctrl+C para encerrar)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nEncerrando UI local.")
    finally:
        server.server_close()
    return 0


def _migrate_config_command(input_path: str, output_path: str, force: bool) -> int:
    from .config_v2 import is_config_v2, migrate_config_v1_to_v2
    source = Path(input_path)
    target = Path(output_path)
    if target.exists() and not force:
        print(f"Target already exists: {target}. Use --force to overwrite.", file=sys.stderr)
        return 1
    raw = json.loads(source.read_text(encoding="utf-8"))
    migrated = raw if is_config_v2(raw) else migrate_config_v1_to_v2(raw)
    target.write_text(json.dumps(migrated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Config v2 written to {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(cli(sys.argv[1:]))
