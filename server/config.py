"""Configuracao e caminhos (funciona em Linux, Windows e macOS)."""

from __future__ import annotations

import os
import platform
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"
BIN_DIR = ROOT / "bin"
EXE = ".exe" if platform.system() == "Windows" else ""


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def data_dir() -> Path:
    """Pasta onde ficam seu codigo de amigo, amigos e partida em andamento.

    Fica FORA do repositorio de proposito: nada disso deve ir para o git.
    """
    env = os.environ.get("CHESS_DADOS")
    if env:
        p = Path(env)
    elif platform.system() == "Windows":
        p = Path(os.environ.get("APPDATA", Path.home())) / "chess-santos"
    elif platform.system() == "Darwin":
        p = Path.home() / "Library" / "Application Support" / "chess-santos"
    else:
        p = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "chess-santos"
    p.mkdir(parents=True, exist_ok=True)
    return p


HOST = os.environ.get("CHESS_HOST", "127.0.0.1")
PORTA = _int("CHESS_PORTA", 8000)
PORTA_P2P = _int("CHESS_PORTA_P2P", PORTA + 1)
# Interface da porta P2P. Use 0.0.0.0 com Tailscale/rede local (CHESS_URL_PUBLICA).
HOST_P2P = os.environ.get("CHESS_HOST_P2P", "127.0.0.1")
SENHA = os.environ.get("CHESS_SENHA", "")
THREADS = _int("CHESS_THREADS", max(1, (os.cpu_count() or 2) // 2))
HASH_MB = _int("CHESS_HASH_MB", 256)
MAX_DEPTH = _int("CHESS_MAX_DEPTH", 22)
MAX_PLIES = _int("CHESS_MAX_PLIES", 400)
MAX_QUEUE = _int("CHESS_MAX_FILA", 10)

# Servidor ntfy usado so para publicar o endereco atual do seu tunel.
NTFY = os.environ.get("CHESS_NTFY", "https://ntfy.sh").rstrip("/")
# Para testes / rede local: usa este endereco em vez de abrir um tunel.
URL_PUBLICA = os.environ.get("CHESS_URL_PUBLICA", "").rstrip("/")
PERMITIR_HTTP = os.environ.get("CHESS_PERMITIR_HTTP", "") == "1" or bool(URL_PUBLICA.startswith("http://"))


def _local_bin(name: str) -> str | None:
    p = BIN_DIR / (name + EXE)
    if p.is_file() and os.access(p, os.X_OK):
        return str(p)
    return None


def stockfish_path() -> str | None:
    return os.environ.get("STOCKFISH_PATH") or _local_bin("stockfish") or shutil.which("stockfish")


def cloudflared_path() -> str | None:
    return os.environ.get("CLOUDFLARED_PATH") or _local_bin("cloudflared") or shutil.which("cloudflared")
