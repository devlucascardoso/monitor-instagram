#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x ".venv/bin/python" ]; then
  echo "[1/3] Criando ambiente virtual .venv..."
  python3 -m venv .venv
  echo "[2/3] Instalando dependencias..."
  .venv/bin/python -m pip install -e .
  echo "[3/3] Instalando Chromium do Playwright..."
  .venv/bin/python -m playwright install chromium
fi

echo "Abrindo Monitor Instagram UI..."
exec .venv/bin/python -m monitor_instagram ui
