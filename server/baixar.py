"""Baixa o Stockfish e o cloudflared oficiais para ./bin.

Uso pela linha de comando:  uv run python -m server.baixar [stockfish|cloudflared]
"""

from __future__ import annotations

import os
import platform
import shutil
import stat
import sys
import tarfile
import tempfile
import threading
import urllib.request
import zipfile
from pathlib import Path

from .config import BIN_DIR, EXE

GH = "https://github.com/{repo}/releases/latest/download/{asset}"

# progresso visivel na interface: {"stockfish": {"estado": ..., "pct": ..., "erro": ...}}
status: dict[str, dict] = {}
_locks = {"stockfish": threading.Lock(), "cloudflared": threading.Lock()}


def _plataforma() -> tuple[str, str]:
    so = platform.system()
    maq = platform.machine().lower()
    arq = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64",
           "riscv64": "riscv64", "i386": "x86", "i686": "x86"}.get(maq, maq)
    return so, arq


def _asset(nome: str) -> tuple[str, str]:
    so, arq = _plataforma()
    if nome == "stockfish":
        tabela = {
            ("Linux", "x64"): "stockfish-linux-x86-64-universal.tar.gz",
            ("Linux", "arm64"): "stockfish-linux-arm64-universal.tar.gz",
            ("Linux", "riscv64"): "stockfish-linux-riscv64-universal.tar.gz",
            ("Windows", "x64"): "stockfish-windows-x86-64-universal.zip",
            ("Windows", "arm64"): "stockfish-windows-arm64-universal.zip",
            ("Darwin", "x64"): "stockfish-macos-universal.tar.gz",
            ("Darwin", "arm64"): "stockfish-macos-universal.tar.gz",
        }
        repo = "official-stockfish/Stockfish"
    else:
        tabela = {
            ("Linux", "x64"): "cloudflared-linux-amd64",
            ("Linux", "arm64"): "cloudflared-linux-arm64",
            ("Linux", "x86"): "cloudflared-linux-386",
            ("Windows", "x64"): "cloudflared-windows-amd64.exe",
            ("Windows", "x86"): "cloudflared-windows-386.exe",
            ("Darwin", "x64"): "cloudflared-darwin-amd64.tgz",
            ("Darwin", "arm64"): "cloudflared-darwin-arm64.tgz",
        }
        repo = "cloudflare/cloudflared"
    asset = tabela.get((so, arq))
    if not asset:
        raise RuntimeError(f"Sem download automatico de {nome} para {so}/{arq}. Instale manualmente.")
    return GH.format(repo=repo, asset=asset), asset


def _download(url: str, destino: Path, nome: str) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "chess-santos"})
    with urllib.request.urlopen(req, timeout=60) as r, open(destino, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        feito = 0
        while chunk := r.read(256 * 1024):
            f.write(chunk)
            feito += len(chunk)
            if total:
                status[nome]["pct"] = round(feito * 100 / total)


def _extrair(arquivo: Path, pasta: Path) -> None:
    if arquivo.name.endswith(".zip"):
        with zipfile.ZipFile(arquivo) as z:
            z.extractall(pasta)
    else:
        with tarfile.open(arquivo) as t:
            t.extractall(pasta, filter="data")


def _executavel(pasta: Path, prefixo: str) -> Path:
    candidatos = [p for p in pasta.rglob(f"{prefixo}*")
                  if p.is_file() and not p.name.endswith((".tar.gz", ".zip", ".tgz", ".txt", ".md"))]
    if not candidatos:
        raise RuntimeError("executavel nao encontrado no pacote")
    return max(candidatos, key=lambda p: p.stat().st_size)  # o binario e o maior arquivo


def baixar(nome: str) -> str:
    """Baixa `nome` ("stockfish" ou "cloudflared") e devolve o caminho do executavel."""
    with _locks[nome]:
        destino = BIN_DIR / (nome + EXE)
        status[nome] = {"estado": "baixando", "pct": 0, "erro": None}
        try:
            url, asset = _asset(nome)
            BIN_DIR.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory() as tmp:
                tmp = Path(tmp)
                arq = tmp / asset
                _download(url, arq, nome)
                if asset.endswith((".zip", ".tar.gz", ".tgz")):
                    (tmp / "x").mkdir()
                    _extrair(arq, tmp / "x")
                    exe = _executavel(tmp / "x", nome)
                else:
                    exe = arq
                # grava ao lado e troca de uma vez: nunca fica um executavel pela metade
                parcial = destino.with_name(f".{destino.name}.{os.getpid()}.parcial")
                shutil.copyfile(exe, parcial)
                parcial.chmod(parcial.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                try:
                    os.replace(parcial, destino)
                except OSError:
                    parcial.unlink(missing_ok=True)
                    if not destino.exists():
                        raise
            status[nome] = {"estado": "pronto", "pct": 100, "erro": None}
            return str(destino)
        except Exception as exc:  # noqa: BLE001
            status[nome] = {"estado": "erro", "pct": 0, "erro": str(exc)}
            raise


if __name__ == "__main__":
    alvos = sys.argv[1:] or ["stockfish", "cloudflared"]
    for alvo in alvos:
        print(f"Baixando {alvo}...", flush=True)
        print("  ->", baixar(alvo))
    os._exit(0)
