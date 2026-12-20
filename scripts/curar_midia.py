"""Abre o painel Split-View local para triagem de stories e posts."""

from __future__ import annotations

import argparse
import sys
import webbrowser
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "src"))

from monitor_instagram.curation_server import create_curation_server  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Servidor local Split-View para curadoria de mídia.")
    parser.add_argument("--port", type=int, default=8765, help="Porta local (padrão: 8765)")
    parser.add_argument("--no-browser", action="store_true", help="Não abrir o navegador automaticamente")
    args = parser.parse_args()

    server = create_curation_server(ROOT_DIR, port=args.port)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Curadoria Split-View ativa em {url} (Ctrl+C para encerrar)")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nEncerrando servidor de curadoria.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
