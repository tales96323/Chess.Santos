"""Servidor do Chess.Santos.

Roda no seu PC: serve a pagina do tabuleiro, valida lances, joga contra voce
com o Stockfish e analisa partidas numa fila (uma por vez, para nao travar o PC).
"""

from __future__ import annotations

import hmac
import io
import queue
import threading
import time
import uuid
from pathlib import Path

import chess
import chess.engine
import chess.pgn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import baixar
from .analysis import RESULT_REASONS, analyse_game
from .rede import rede

from .config import (HASH_MB, MAX_DEPTH, MAX_PLIES, MAX_QUEUE, PORTA_P2P, SENHA, THREADS,
                     WEB_DIR, stockfish_path)

JOB_TTL = 60 * 60  # analises ficam guardadas por 1 hora


# --------------------------------------------------------------------------- #
# Motores
# --------------------------------------------------------------------------- #

def open_engine() -> chess.engine.SimpleEngine:
    path = stockfish_path()
    if not path:
        raise RuntimeError("Stockfish nao encontrado (ainda baixando?). Veja o README.")
    eng = chess.engine.SimpleEngine.popen_uci(path)
    opts = {}
    if "Threads" in eng.options:
        opts["Threads"] = THREADS
    if "Hash" in eng.options:
        opts["Hash"] = HASH_MB
    eng.configure(opts)
    return eng


class PlayEngine:
    """Motor usado para jogar contra o usuario (separado do motor de analise)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._engine: chess.engine.SimpleEngine | None = None

    def play(self, board: chess.Board, level: int) -> chess.Move:
        level = max(0, min(20, level))
        # Niveis baixos pensam menos: fica mais humano e mais rapido.
        limit = chess.engine.Limit(time=0.1 + level * 0.04, depth=max(1, 2 + level))
        with self._lock:
            for attempt in range(2):
                try:
                    if self._engine is None:
                        self._engine = open_engine()
                    res = self._engine.play(board, limit, options={"Skill Level": level})
                    return res.move
                except chess.engine.EngineError:
                    self._close()
                    if attempt:
                        raise
                except chess.engine.EngineTerminatedError:
                    self._close()
                    if attempt:
                        raise
        raise RuntimeError("motor indisponivel")

    def _close(self) -> None:
        if self._engine is not None:
            try:
                self._engine.quit()
            except Exception:
                pass
        self._engine = None

    def close(self) -> None:
        with self._lock:
            self._close()


class Job:
    def __init__(self, start: chess.Board, moves: list[chess.Move], depth: int, headers: dict):
        self.id = uuid.uuid4().hex[:12]
        self.start = start
        self.moves = moves
        self.depth = depth
        self.headers = headers
        self.status = "na_fila"  # na_fila | analisando | pronto | erro
        self.done = 0
        self.total = len(moves) + 1
        self.result: dict | None = None
        self.error: str | None = None
        self.created = time.time()


class Analyzer:
    """Fila de analises processada por uma unica thread com seu proprio Stockfish."""

    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}
        self.queue: queue.Queue[Job | None] = queue.Queue()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def submit(self, job: Job) -> Job:
        with self._lock:
            self._cleanup()
            waiting = sum(1 for j in self.jobs.values() if j.status in ("na_fila", "analisando"))
            if waiting >= MAX_QUEUE:
                raise HTTPException(429, "Fila de analise cheia. Tente de novo daqui a pouco.")
            self.jobs[job.id] = job
        self.queue.put(job)
        return job

    def position(self, job: Job) -> int:
        with self._lock:
            ahead = [j for j in self.jobs.values()
                     if j.status in ("na_fila", "analisando") and j.created < job.created]
        return len(ahead)

    def _cleanup(self) -> None:
        now = time.time()
        for jid in [j.id for j in self.jobs.values()
                    if j.status in ("pronto", "erro") and now - j.created > JOB_TTL]:
            del self.jobs[jid]

    def _run(self) -> None:
        engine: chess.engine.SimpleEngine | None = None
        while True:
            job = self.queue.get()
            if job is None:
                break
            job.status = "analisando"

            def progress(done: int, total: int, job: Job = job) -> None:
                job.done, job.total = done, total

            try:
                if engine is None:
                    engine = open_engine()
                job.result = analyse_game(engine, job.start, job.moves, job.depth, progress)
                job.result["cabecalho"] = job.headers
                job.status = "pronto"
            except Exception as exc:  # noqa: BLE001
                job.error = str(exc) or exc.__class__.__name__
                job.status = "erro"
                if engine is not None:
                    try:
                        engine.quit()
                    except Exception:
                        pass
                engine = None
        if engine is not None:
            engine.quit()


play_engine = PlayEngine()
analyzer = Analyzer()

# --------------------------------------------------------------------------- #
# Regras / estado do jogo
# --------------------------------------------------------------------------- #


def build_board(fen: str | None, moves: list[str]) -> tuple[chess.Board, list[chess.Move]]:
    try:
        board = chess.Board(fen) if fen else chess.Board()
    except ValueError:
        raise HTTPException(400, "FEN invalido")
    if len(moves) > MAX_PLIES:
        raise HTTPException(400, f"Partida longa demais (max {MAX_PLIES} meios-lances)")
    parsed = []
    for i, u in enumerate(moves):
        try:
            mv = chess.Move.from_uci(u)
        except ValueError:
            raise HTTPException(400, f"Lance invalido: {u}")
        if mv not in board.legal_moves:
            raise HTTPException(400, f"Lance ilegal no meio-lance {i + 1}: {u}")
        board.push(mv)
        parsed.append(mv)
    return board, parsed




def describe(board: chess.Board, start_fen: str | None) -> dict:
    outcome = board.outcome(claim_draw=True)
    legal = [] if outcome else [{"uci": m.uci(), "san": board.san(m)} for m in board.legal_moves]

    # Lista de lances em SAN e PGN
    replay = chess.Board(start_fen) if start_fen else chess.Board()
    sans = []
    for mv in board.move_stack:
        sans.append(replay.san(mv))
        replay.push(mv)

    game = chess.pgn.Game.from_board(board)
    game.headers["Event"] = "Chess.Santos"
    game.headers["Site"] = "Chess.Santos"
    game.headers["Date"] = time.strftime("%Y.%m.%d")
    if outcome:
        game.headers["Result"] = outcome.result()

    king = board.king(board.turn)
    return {
        "fen": board.fen(),
        "vez": "brancas" if board.turn == chess.WHITE else "pretas",
        "sans": sans,
        "legais": legal,
        "xeque": chess.square_name(king) if board.is_check() and king is not None else None,
        "fim": {
            "resultado": outcome.result(),
            "motivo": RESULT_REASONS.get(outcome.termination, outcome.termination.name.lower()),
        } if outcome else None,
        "pgn": str(game),
    }


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #

app = FastAPI(title="Chess.Santos", docs_url=None, redoc_url=None)


@app.middleware("http")
async def portas_e_senha(request: Request, call_next):
    path = request.url.path
    server = request.scope.get("server") or ("", 0)
    if server[1] == PORTA_P2P:
        # A porta P2P e a unica exposta pelo tunel: so as rotas /p2p/ existem nela.
        if not path.startswith("/p2p/"):
            return JSONResponse({"detail": "nao encontrado"}, status_code=404)
        return await call_next(request)
    if SENHA and path.startswith("/api/") and path != "/api/info":
        given = request.headers.get("x-senha", "")
        if not hmac.compare_digest(given.encode(), SENHA.encode()):
            return JSONResponse({"detail": "Senha incorreta"}, status_code=401)
    return await call_next(request)


@app.on_event("startup")
def _startup() -> None:
    rede.iniciar()


@app.on_event("shutdown")
def _shutdown() -> None:
    rede.encerrar()
    play_engine.close()
    analyzer.queue.put(None)


class GameIn(BaseModel):
    fen: str | None = None
    lances: list[str] = Field(default_factory=list)


class EngineMoveIn(GameIn):
    nivel: int = 10


class AnalyzeIn(BaseModel):
    pgn: str | None = Field(default=None, max_length=200_000)
    fen: str | None = None
    lances: list[str] | None = None
    profundidade: int = 16


@app.get("/api/info")
def info() -> dict:
    path = stockfish_path()
    return {
        "senha": bool(SENHA),
        "motor": Path(path).name if path else None,
        "motor_ok": bool(path),
        "profundidade_max": MAX_DEPTH,
    }


@app.get("/api/ping")
def ping() -> dict:
    return {"ok": True}


@app.post("/api/estado")
def estado(body: GameIn) -> dict:
    board, _ = build_board(body.fen, body.lances)
    return describe(board, body.fen)


@app.post("/api/motor")
def motor(body: EngineMoveIn) -> dict:
    board, _ = build_board(body.fen, body.lances)
    if board.is_game_over(claim_draw=True):
        raise HTTPException(400, "A partida ja terminou")
    try:
        mv = play_engine.play(board, body.nivel)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(503, f"Stockfish indisponivel: {exc}")
    return {"lance": mv.uci(), "san": board.san(mv)}


@app.post("/api/analisar")
def analisar(body: AnalyzeIn) -> dict:
    if not stockfish_path():
        raise HTTPException(503, "Stockfish nao esta instalado (veja a aba online)")
    depth = max(6, min(MAX_DEPTH, body.profundidade))
    headers: dict = {}

    if body.pgn:
        game = chess.pgn.read_game(io.StringIO(body.pgn))
        if game is None:
            raise HTTPException(400, "Nao consegui ler esse PGN")
        if game.errors:
            raise HTTPException(400, f"Erro no PGN: {game.errors[0]}")
        start = game.board()
        moves = list(game.mainline_moves())
        if len(moves) > MAX_PLIES:
            raise HTTPException(400, f"Partida longa demais (max {MAX_PLIES} meios-lances)")
        headers = {k: game.headers.get(k, "") for k in ("White", "Black", "Result", "Date", "Event")}
    elif body.lances is not None:
        _, moves = build_board(body.fen, body.lances)
        start = chess.Board(body.fen) if body.fen else chess.Board()
    else:
        raise HTTPException(400, "Envie um PGN ou uma lista de lances")

    if not moves:
        raise HTTPException(400, "A partida nao tem lances")

    job = analyzer.submit(Job(start, moves, depth, headers))
    return {"id": job.id, "fila": analyzer.position(job)}


@app.get("/api/analisar/{job_id}")
def analise(job_id: str) -> dict:
    job = analyzer.jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Analise nao encontrada (talvez tenha expirado)")
    out = {
        "id": job.id,
        "status": job.status,
        "feito": job.done,
        "total": job.total,
        "fila": analyzer.position(job) if job.status == "na_fila" else 0,
    }
    if job.status == "pronto":
        out["resultado"] = job.result
    if job.status == "erro":
        out["erro"] = job.error
    return out


# --------------------------------------------------------------------------- #
# Rede: API local (interface)
# --------------------------------------------------------------------------- #


def _rede(fn, *args):
    try:
        fn(*args)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return rede.estado()


class ConfigIn(BaseModel):
    nome: str | None = Field(default=None, max_length=40)
    disponivel: bool | None = None
    auto_conectar: bool | None = None


class AmigoIn(BaseModel):
    codigo: str | None = Field(default=None, max_length=100)
    id: str | None = Field(default=None, max_length=20)
    cor: str | None = None
    aceitar: bool | None = None


class LanceIn(BaseModel):
    uci: str = Field(max_length=5)


@app.get("/api/rede")
def rede_estado() -> dict:
    return rede.estado()


@app.post("/api/rede/config")
def rede_config(body: ConfigIn) -> dict:
    return _rede(rede.configurar, body.nome, body.disponivel, body.auto_conectar)


@app.post("/api/rede/conectar")
def rede_conectar() -> dict:
    return _rede(rede.conectar)


@app.post("/api/rede/desconectar")
def rede_desconectar() -> dict:
    return _rede(rede.desconectar)


@app.post("/api/rede/baixar-stockfish")
def rede_baixar_stockfish() -> dict:
    if not stockfish_path() and baixar.status.get("stockfish", {}).get("estado") != "baixando":
        threading.Thread(target=_baixar_silencioso, args=("stockfish",), daemon=True).start()
    return rede.estado()


def _baixar_silencioso(nome: str) -> None:
    try:
        baixar.baixar(nome)
    except Exception:  # noqa: BLE001  (o erro fica em baixar.status)
        pass


@app.post("/api/rede/amigos")
def rede_adicionar(body: AmigoIn) -> dict:
    return _rede(rede.adicionar, body.codigo or "")


@app.post("/api/rede/amigos/remover")
def rede_remover(body: AmigoIn) -> dict:
    return _rede(rede.remover, body.id or "")


@app.post("/api/rede/convidar")
def rede_convidar(body: AmigoIn) -> dict:
    return _rede(rede.convidar, body.id or "", body.cor or "sorteio")


@app.post("/api/rede/convite/cancelar")
def rede_cancelar() -> dict:
    return _rede(rede.cancelar_convite)


@app.post("/api/rede/convite/responder")
def rede_responder(body: AmigoIn) -> dict:
    return _rede(rede.responder, body.id or "", bool(body.aceitar))


@app.post("/api/rede/lance")
def rede_lance(body: LanceIn) -> dict:
    return _rede(rede.jogar, body.uci)


@app.post("/api/rede/empate")
def rede_empate() -> dict:
    return _rede(rede.empate)


@app.post("/api/rede/abandonar")
def rede_abandonar() -> dict:
    return _rede(rede.abandonar)


@app.post("/api/rede/fechar")
def rede_fechar() -> dict:
    return _rede(rede.fechar_partida)


# --------------------------------------------------------------------------- #
# Rede: API P2P (chamada pelo programa do amigo, atraves do tunel)
# --------------------------------------------------------------------------- #


class AmizadeIn(BaseModel):
    codigo: str = Field(max_length=100)
    nome: str = Field(default="", max_length=40)


@app.get("/p2p/ola")
def p2p_ola() -> dict:
    return {"app": "chess-santos"}


@app.get("/p2p/estado")
def p2p_estado(request: Request) -> dict:
    de = request.headers.get("x-cs-de", "")[:20]
    res = rede.p2p_autenticar(de, request.headers.get("x-cs-chave", ""))
    if res in ("desconhecido", "removido"):
        raise HTTPException(403, res)
    if res != "ok":
        raise HTTPException(401, "chave invalida")
    return rede.p2p_estado(de)


@app.post("/p2p/amizade")
def p2p_amizade(body: AmizadeIn, request: Request) -> dict:
    try:
        return rede.p2p_amizade(request.headers.get("x-cs-auth", ""), body.codigo, body.nome)
    except PermissionError as exc:
        raise HTTPException(403 if str(exc) == "removido" else 401, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


app.mount("/", StaticFiles(directory=WEB_DIR), name="web")
