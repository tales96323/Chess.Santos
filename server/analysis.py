"""Analise de partidas com Stockfish.

Para cada posicao da partida o Stockfish calcula uma avaliacao. Comparando a
avaliacao antes e depois de cada lance (na perspectiva de quem jogou) medimos
quanto de "chance de vitoria" o lance perdeu e classificamos o lance.

As formulas de chance de vitoria e de precisao sao as mesmas que o Lichess
publica (https://lichess.org/page/accuracy).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

import chess
import chess.engine

MATE_CP = 10_000  # centipawns usados para representar um mate

RESULT_REASONS = {
    chess.Termination.CHECKMATE: "xeque-mate",
    chess.Termination.STALEMATE: "afogamento",
    chess.Termination.INSUFFICIENT_MATERIAL: "material insuficiente",
    chess.Termination.SEVENTYFIVE_MOVES: "regra dos 75 lances",
    chess.Termination.FIVEFOLD_REPETITION: "repeticao quintupla",
    chess.Termination.FIFTY_MOVES: "regra dos 50 lances",
    chess.Termination.THREEFOLD_REPETITION: "repeticao tripla",
}


# --------------------------------------------------------------------------- #
# Formulas
# --------------------------------------------------------------------------- #

def win_percent(cp: int) -> float:
    """Chance de vitoria (0-100) de quem tem `cp` centipawns de vantagem."""
    cp = max(-1000, min(1000, cp))
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1)


def move_accuracy(win_before: float, win_after: float) -> float:
    """Precisao (0-100) de um lance a partir da queda na chance de vitoria."""
    drop = max(0.0, win_before - win_after)
    acc = 103.1668 * math.exp(-0.04354 * drop) - 3.1669 + 1  # +1: margem de incerteza
    return max(0.0, min(100.0, acc))


# Classificacoes, da melhor para a pior.
#   chave       rotulo          simbolo  queda maxima de chance de vitoria (%)
CLASSES = [
    ("forcado",    "Forçado",     "[]"),
    ("melhor",     "Melhor",      "**"),
    ("excelente",  "Excelente",   "!"),
    ("bom",        "Bom",         "ok"),
    ("imprecisao", "Imprecisão",  "?!"),
    ("erro",       "Erro",        "?"),
    ("capivarada", "Capivarada",  "??"),
]
CLASS_INFO = {k: {"rotulo": r, "simbolo": s} for k, r, s in CLASSES}


def _rank(cls: str) -> int:
    return [k for k, _, _ in CLASSES].index(cls)


def _mate_for(e: "PositionEval", color: chess.Color) -> int | None:
    """Mate em N do ponto de vista de `color` (positivo = `color` da mate)."""
    if e.mate is None:
        return None
    if e.mate == 0:  # posicao de xeque-mate: o sinal de cp diz quem venceu
        venceu = (e.cp > 0) == (color == chess.WHITE)
        return 1 if venceu else 0  # 0 = levou mate
    return e.mate if color == chess.WHITE else -e.mate


def classify(loss: float, played_best: bool, only_move: bool) -> str:
    if only_move:
        return "forcado"
    if played_best or loss < 0.5:
        return "melhor"
    if loss < 2:
        return "excelente"
    if loss < 5:
        return "bom"
    if loss < 10:
        return "imprecisao"
    if loss < 15:
        return "erro"
    return "capivarada"


# --------------------------------------------------------------------------- #
# Avaliacao de posicoes
# --------------------------------------------------------------------------- #

@dataclass
class PositionEval:
    cp: int                 # avaliacao do ponto de vista das brancas
    mate: int | None        # mate em N (positivo = brancas dao mate)
    best: chess.Move | None
    pv: list[chess.Move]

    def for_color(self, color: chess.Color) -> int:
        return self.cp if color == chess.WHITE else -self.cp


def terminal_eval(board: chess.Board) -> PositionEval | None:
    """Avaliacao de posicoes que ja terminaram (sem chamar o motor)."""
    if board.is_checkmate():
        # Quem esta na vez levou mate.
        cp = -MATE_CP if board.turn == chess.WHITE else MATE_CP
        return PositionEval(cp=cp, mate=0, best=None, pv=[])
    if board.is_game_over(claim_draw=False):
        return PositionEval(cp=0, mate=None, best=None, pv=[])
    return None


def evaluate(engine: chess.engine.SimpleEngine, board: chess.Board, depth: int) -> PositionEval:
    done = terminal_eval(board)
    if done is not None:
        return done
    info = engine.analyse(board, chess.engine.Limit(depth=depth))
    score = info["score"].white()
    pv = info.get("pv", [])
    return PositionEval(
        cp=score.score(mate_score=MATE_CP),
        mate=score.mate(),
        best=pv[0] if pv else None,
        pv=pv,
    )


def eval_to_json(e: PositionEval) -> dict:
    return {"cp": e.cp, "mate": e.mate}


def pv_to_san(board: chess.Board, pv: list[chess.Move], limit: int = 6) -> list[str]:
    b = board.copy(stack=False)
    out = []
    for mv in pv[:limit]:
        if mv not in b.legal_moves:
            break
        out.append(b.san(mv))
        b.push(mv)
    return out


# --------------------------------------------------------------------------- #
# Analise completa
# --------------------------------------------------------------------------- #

def analyse_game(
    engine: chess.engine.SimpleEngine,
    start: chess.Board,
    moves: list[chess.Move],
    depth: int,
    progress: Callable[[int, int], None] | None = None,
) -> dict:
    positions = [start.copy(stack=False)]
    b = start.copy(stack=False)
    for mv in moves:
        b.push(mv)
        positions.append(b.copy(stack=False))

    total = len(positions)
    evals: list[PositionEval] = []
    for i, pos in enumerate(positions):
        evals.append(evaluate(engine, pos, depth))
        if progress:
            progress(i + 1, total)

    result_moves = []
    per_color: dict[bool, dict] = {
        chess.WHITE: {"acc": [], "cpl": [], "classes": {k: 0 for k, _, _ in CLASSES}},
        chess.BLACK: {"acc": [], "cpl": [], "classes": {k: 0 for k, _, _ in CLASSES}},
    }

    for i, mv in enumerate(moves):
        before_board = positions[i]
        mover = before_board.turn
        before, after = evals[i], evals[i + 1]

        cp_before = before.for_color(mover)
        cp_after = after.for_color(mover)
        wp_before = win_percent(cp_before)
        wp_after = win_percent(cp_after)
        loss = max(0.0, wp_before - wp_after)

        only_move = before_board.legal_moves.count() == 1
        played_best = before.best is not None and mv == before.best
        cls = classify(loss, played_best, only_move)

        # A chance de vitoria "satura" em posicoes ja decididas, entao tratamos
        # mates a parte: deixar levar mate ou deixar escapar um mate e no minimo erro.
        mate_before = _mate_for(before, mover)
        mate_after = _mate_for(after, mover)
        allowed_mate = (mate_before is None or mate_before > 0) and mate_after is not None and mate_after <= 0
        missed_mate = mate_before is not None and mate_before > 0 and mate_after is None
        if (allowed_mate or missed_mate) and not only_move and _rank(cls) < _rank("erro"):
            cls = "erro"
        acc = move_accuracy(wp_before, wp_after)
        cpl = max(0, max(-1000, min(1000, cp_before)) - max(-1000, min(1000, cp_after)))

        stats = per_color[mover]
        stats["acc"].append(acc)
        stats["cpl"].append(cpl)
        stats["classes"][cls] += 1

        result_moves.append({
            "ply": i + 1,
            "numero": before_board.fullmove_number,
            "cor": "brancas" if mover == chess.WHITE else "pretas",
            "san": before_board.san(mv),
            "uci": mv.uci(),
            "fen_antes": before_board.fen(),
            "fen_depois": positions[i + 1].fen(),
            "eval_antes": eval_to_json(before),
            "eval_depois": eval_to_json(after),
            "melhor_uci": before.best.uci() if before.best else None,
            "melhor_san": before_board.san(before.best) if before.best else None,
            "linha": pv_to_san(before_board, before.pv),
            "perda": round(loss, 1),
            "precisao": round(acc, 1),
            "classe": cls,
        })

    def summary(color: chess.Color) -> dict:
        s = per_color[color]
        n = len(s["acc"])
        return {
            "precisao": round(sum(s["acc"]) / n, 1) if n else None,
            "acpl": round(sum(s["cpl"]) / n) if n else None,
            "lances": n,
            "classes": s["classes"],
        }

    return {
        "fen_inicial": start.fen(),
        "profundidade": depth,
        "evals": [eval_to_json(e) for e in evals],
        "lances": result_moves,
        "resumo": {"brancas": summary(chess.WHITE), "pretas": summary(chess.BLACK)},
        "classes": CLASS_INFO,
    }
