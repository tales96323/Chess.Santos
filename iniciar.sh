#!/usr/bin/env bash
# Inicia o Chess.Santos (Linux / macOS). Abre o navegador sozinho.
set -euo pipefail
cd "$(dirname "$0")"
if ! command -v uv >/dev/null; then
  echo "Precisa do uv (gerenciador de Python). Instale com:"
  echo "  curl -LsSf https://astral.sh/uv/install.sh | sh"
  exit 1
fi
exec uv run python -m server
