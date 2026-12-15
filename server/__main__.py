"""Inicia o Chess.Santos:  uv run python -m server

Abre duas portas no mesmo processo:
  * CHESS_PORTA (8000)      interface local (so neste PC, a menos que CHESS_HOST mude)
  * CHESS_PORTA_P2P (8001)  so as rotas /p2p/, e a unica exposta pelo tunel
"""

import os
import socket
import threading
import time
import webbrowser

import uvicorn

from . import baixar, config


def _socket(host: str, porta: int) -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind((host, porta))
    except OSError:
        raise SystemExit(
            f"\n  A porta {porta} ja esta em uso. O Chess.Santos ja esta aberto?\n"
            f"  Para usar outra: CHESS_PORTA=9000 (a P2P sera a seguinte)\n"
        )
    s.listen(128)
    s.set_inheritable(True)
    return s


def main() -> None:
    local = _socket(config.HOST, config.PORTA)
    p2p = _socket(config.HOST_P2P, config.PORTA_P2P)

    if not config.stockfish_path():
        def _baixar() -> None:
            print("  Stockfish nao encontrado: baixando a versao oficial...", flush=True)
            try:
                print("  Stockfish pronto:", baixar.baixar("stockfish"), flush=True)
            except Exception as exc:  # noqa: BLE001
                print("  Falha ao baixar o Stockfish:", exc, flush=True)
        threading.Thread(target=_baixar, daemon=True).start()

    url = f"http://localhost:{config.PORTA}"
    print(f"\n  Chess.Santos rodando em {url}\n  (feche esta janela ou aperte Ctrl+C para sair)\n", flush=True)
    if os.environ.get("CHESS_SEM_NAVEGADOR") != "1":
        threading.Thread(target=lambda: (time.sleep(1.2), webbrowser.open(url)), daemon=True).start()

    cfg = uvicorn.Config("server.app:app", log_level="warning")
    uvicorn.Server(cfg).run(sockets=[local, p2p])


if __name__ == "__main__":
    main()
