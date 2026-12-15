"""Rede entre amigos: presenca, convites e partidas online.

Como funciona
-------------
* Cada pessoa tem um CODIGO DE AMIGO (CS1-<id>-<segredo>) gerado na primeira vez.
* Ao conectar, o programa abre um tunel gratuito da Cloudflare (cloudflared) que
  aponta SO para a porta P2P (nunca para a interface local).
* O endereco do tunel muda a cada execucao, entao ele e publicado num topico
  secreto do ntfy.sh, derivado do seu segredo. Quem tem o seu codigo consegue
  achar o topico; mais ninguem.
* Presenca, convites e lances vao direto de um PC para o outro: cada programa
  le periodicamente o estado do amigo (GET /p2p/estado), autenticado com uma
  chave do par (hash dos dois segredos).
* So um dos dois precisa adicionar o codigo do outro: no primeiro contato o
  programa se apresenta (POST /p2p/amizade) e o amigo e adicionado dos dois lados.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import platform
import random
import re
import secrets
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import chess

from . import baixar, config
from .analysis import RESULT_REASONS

CODIGO_RE = re.compile(r"^CS1-([A-Z2-7]{8})-([A-Z2-7]{32})$")
URL_TUNEL_RE = re.compile(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com")
ONLINE_JANELA = 15  # segundos sem resposta ate considerar o amigo offline
REPUBLICAR = 5 * 3600  # o ntfy.sh guarda mensagens por 12h


def _b32(n: int) -> str:
    return base64.b32encode(secrets.token_bytes(n)).decode().rstrip("=")


def topico(segredo: str) -> str:
    return "cs-" + hashlib.sha256(f"topico:{segredo}".encode()).hexdigest()[:24]


def chave_par(s1: str, s2: str) -> str:
    a, b = sorted([s1, s2])
    return hashlib.sha256(f"par:{a}:{b}".encode()).hexdigest()


def http_json(method: str, url: str, headers: dict | None = None, body=None, timeout: float = 6):
    data = json.dumps(body).encode() if body is not None else None
    h = {"User-Agent": "chess-santos", **(headers or {})}
    if data is not None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except ValueError:
            return e.code, None


def url_valida(url) -> bool:
    if not isinstance(url, str) or len(url) > 300:
        return False
    p = urllib.parse.urlparse(url)
    if p.scheme == "https" and p.netloc:
        return True
    return config.PERMITIR_HTTP and p.scheme == "http" and bool(p.netloc)


def oposta(cor: str) -> str:
    return "pretas" if cor == "brancas" else "brancas"


# --------------------------------------------------------------------------- #
# Tunel (cloudflared)
# --------------------------------------------------------------------------- #

class Tunel:
    def __init__(self, porta: int, ao_ficar_pronto):
        self.porta = porta
        self.ao_ficar_pronto = ao_ficar_pronto
        self.estado = "desligado"  # desligado | baixando | iniciando | ativo | erro
        self.url: str | None = None
        self.erro: str | None = None
        self.proc: subprocess.Popen | None = None
        self._lock = threading.Lock()

    def iniciar(self) -> None:
        with self._lock:
            if self.estado in ("baixando", "iniciando", "ativo"):
                return
            self.estado, self.erro, self.url = "iniciando", None, None
        threading.Thread(target=self._rodar, daemon=True).start()

    def parar(self) -> None:
        with self._lock:
            self.estado, self.url = "desligado", None
            proc, self.proc = self.proc, None
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()

    def _rodar(self) -> None:
        try:
            if config.URL_PUBLICA:  # modo teste / rede local: sem tunel
                self.url, self.estado = config.URL_PUBLICA, "ativo"
                self.ao_ficar_pronto(self.url)
                return
            exe = config.cloudflared_path()
            if not exe:
                self.estado = "baixando"
                exe = baixar.baixar("cloudflared")
                if self.estado != "baixando":
                    return  # desligaram enquanto baixava
                self.estado = "iniciando"
            flags = 0x08000000 if platform.system() == "Windows" else 0  # CREATE_NO_WINDOW
            proc = subprocess.Popen(
                [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.porta}"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                text=True, errors="replace", creationflags=flags,
            )
            with self._lock:
                if self.estado == "desligado":
                    proc.terminate()
                    return
                self.proc = proc
            ultimas: list[str] = []
            for linha in proc.stderr:
                ultimas = (ultimas + [linha.strip()])[-5:]
                m = URL_TUNEL_RE.search(linha)
                if m and not self.url:
                    self.url = m.group(0)
                    threading.Thread(target=self._confirmar, args=(proc,), daemon=True).start()
            if self.proc is proc and self.estado != "desligado":
                self.estado, self.url = "erro", None
                self.erro = "cloudflared parou: " + (ultimas[-1] if ultimas else "sem detalhes")
        except Exception as exc:  # noqa: BLE001
            if self.estado != "desligado":
                self.estado, self.erro = "erro", str(exc)

    def _confirmar(self, proc: subprocess.Popen) -> None:
        """So declara o tunel ativo quando o DNS publico ja conhece o endereco.

        Consulta por DNS-over-HTTPS de proposito: perguntar ao resolvedor do
        sistema cedo demais faz ele guardar "nao existe" em cache por minutos.
        """
        host = urllib.parse.urlparse(self.url).hostname
        fim = time.time() + 90
        while time.time() < fim and self.proc is proc:
            if _dns_publico_resolve(host):
                self.estado = "ativo"
                self.ao_ficar_pronto(self.url)
                return
            time.sleep(4)
        if self.proc is proc:
            # A Cloudflare nao ativou este endereco: descarta e deixa o laco tentar outro.
            self.erro = "a Cloudflare nao ativou o tunel a tempo (tentando de novo)"
            self.estado, self.url, self.proc = "erro", None, None
            proc.terminate()


def _dns_publico_resolve(host: str) -> bool:
    for url in (f"https://cloudflare-dns.com/dns-query?name={host}&type=A",
                f"https://dns.google/resolve?name={host}&type=A"):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/dns-json", "User-Agent": "chess-santos"})
            with urllib.request.urlopen(req, timeout=5) as r:
                d = json.loads(r.read())
            if d.get("Status") == 0 and d.get("Answer"):
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


# --------------------------------------------------------------------------- #
# Rede
# --------------------------------------------------------------------------- #

class Rede:
    def __init__(self) -> None:
        self.arquivo = config.data_dir() / "rede.json"
        self.lock = threading.RLock()
        self.cfg = self._carregar()
        self.rt: dict[str, dict] = {}         # estado ao vivo de cada amigo
        self.convite: dict | None = None      # convite que EU enviei
        self.recebidos: dict[str, dict] = {}  # convites recebidos, por amigo
        self.respostas: dict[str, dict] = {}  # minhas respostas, por amigo
        self.avisos: list[dict] = []
        self.publicado_em = 0.0
        self.publicado_url: str | None = None
        self.publicar_erro: str | None = None
        self.tunel = Tunel(config.PORTA_P2P, self._tunel_pronto)
        self._acordar = threading.Event()
        self._parar = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    # ---------------- persistencia ----------------

    def _carregar(self) -> dict:
        cfg: dict = {}
        try:
            cfg = json.loads(self.arquivo.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        cfg.setdefault("id", _b32(5))
        cfg.setdefault("segredo", _b32(20))
        cfg.setdefault("nome", (os.environ.get("USER") or os.environ.get("USERNAME") or "jogador")[:20])
        cfg.setdefault("disponivel", True)
        cfg.setdefault("auto_conectar", True)
        cfg.setdefault("amigos", {})
        cfg.setdefault("removidos", [])
        cfg.setdefault("partida", None)
        return cfg

    def _salvar(self) -> None:
        tmp = self.arquivo.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.arquivo)
        try:
            os.chmod(self.arquivo, 0o600)
        except OSError:
            pass

    @property
    def codigo(self) -> str:
        return f"CS1-{self.cfg['id']}-{self.cfg['segredo']}"

    def _aviso(self, msg: str) -> None:
        self.avisos = (self.avisos + [{"t": time.time(), "msg": msg}])[-10:]

    def _nome(self, fid: str) -> str:
        a = self.cfg["amigos"].get(fid)
        return a["nome"] if a else fid

    # ---------------- ciclo de vida ----------------

    def iniciar(self) -> None:
        self._thread.start()
        if self.cfg.get("auto_conectar"):
            self.conectar()

    def encerrar(self) -> None:
        self._parar.set()
        if self.publicado_url:
            self._publicar(None)
        self.tunel.parar()

    def conectar(self) -> None:
        self.tunel.iniciar()

    def desconectar(self) -> None:
        self.tunel.parar()
        if self.publicado_url:
            threading.Thread(target=self._publicar, args=(None,), daemon=True).start()

    def _tunel_pronto(self, url: str) -> None:
        self._publicar(url)
        self._acordar.set()

    # ---------------- ntfy (descoberta de endereco) ----------------

    def _publicar(self, url: str | None) -> None:
        corpo = json.dumps({"url": url, "nome": self.cfg["nome"], "t": int(time.time())}).encode()
        req = urllib.request.Request(
            f"{config.NTFY}/{topico(self.cfg['segredo'])}", data=corpo, method="POST",
            headers={"User-Agent": "chess-santos"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10):
                pass
            self.publicado_em = time.time() if url else 0
            self.publicado_url = url
            self.publicar_erro = None
        except Exception as exc:  # noqa: BLE001
            self.publicar_erro = str(exc)

    def _procurar(self, segredo: str) -> str | None:
        url = f"{config.NTFY}/{topico(segredo)}/json?poll=1&since=12h"
        req = urllib.request.Request(url, headers={"User-Agent": "chess-santos"})
        with urllib.request.urlopen(req, timeout=8) as r:
            linhas = r.read().decode("utf-8", "replace").splitlines()
        for linha in reversed(linhas):
            try:
                ev = json.loads(linha)
                if ev.get("event") != "message":
                    continue
                msg = json.loads(ev.get("message", ""))
            except (ValueError, AttributeError):
                continue
            u = msg.get("url") if isinstance(msg, dict) else None
            return u if url_valida(u) else None
        return None

    # ---------------- laco de presenca ----------------

    def _loop(self) -> None:
        proximo: dict[str, float] = {}
        tentar_tunel_em = 0.0
        tentar_publicar_em = 0.0
        while not self._parar.is_set():
            agora = time.time()
            # reconecta sozinho se o tunel cair
            if self.cfg.get("auto_conectar") and self.tunel.estado == "erro" and agora > tentar_tunel_em:
                tentar_tunel_em = agora + 20
                self.tunel.iniciar()
            # republica antes do ntfy esquecer o endereco
            if self.tunel.estado == "ativo" and self.publicado_url == self.tunel.url \
                    and agora - self.publicado_em > REPUBLICAR:
                self._publicar(self.tunel.url)
            if self.tunel.estado == "ativo" and self.publicar_erro and agora - tentar_publicar_em > 60:
                tentar_publicar_em = agora  # o ntfy falhou: tenta de novo a cada minuto
                self._publicar(self.tunel.url)

            for fid in list(self.cfg["amigos"]):
                if agora >= proximo.get(fid, 0):
                    try:
                        self._consultar(fid)
                    except Exception as exc:  # noqa: BLE001
                        self.rt.setdefault(fid, {})["erro"] = str(exc)
                    proximo[fid] = time.time() + self._intervalo(fid)
            self._acordar.wait(0.5)
            if self._acordar.is_set():
                self._acordar.clear()
                proximo.clear()

    def _intervalo(self, fid: str) -> float:
        p = self.cfg["partida"]
        if p and p["oponente"] == fid and not p.get("fim"):
            return 1.2
        if (self.convite and self.convite["para"] == fid) or fid in self.recebidos:
            return 1.5
        rt = self.rt.get(fid, {})
        return 3 if time.time() - rt.get("visto_em", 0) < ONLINE_JANELA else 10

    def _consultar(self, fid: str, _repetindo: bool = False) -> None:
        amigo = self.cfg["amigos"].get(fid)
        if not amigo:
            return
        rt = self.rt.setdefault(fid, {"url": None, "falhas": 0, "procurado_em": 0, "visto_em": 0})
        agora = time.time()

        if not rt["url"] or (rt["falhas"] >= 2 and agora - rt["procurado_em"] > 20):
            rt["procurado_em"] = agora
            try:
                url = self._procurar(amigo["segredo"])
            except Exception as exc:  # noqa: BLE001
                rt["erro"] = f"ntfy: {exc}"
                return
            if url != rt["url"]:
                rt["url"], rt["falhas"] = url, 0
            if not url:
                return

        cab = {"X-CS-De": self.cfg["id"], "X-CS-Chave": chave_par(self.cfg["segredo"], amigo["segredo"])}
        try:
            st, data = http_json("GET", f"{rt['url']}/p2p/estado", headers=cab)
        except Exception as exc:  # noqa: BLE001
            rt["falhas"] += 1
            rt["erro"] = str(exc)
            return

        detalhe = (data or {}).get("detail") if isinstance(data, dict) else None
        if st == 403 and detalhe == "desconhecido":
            if self._apresentar(fid, rt["url"], amigo) and not _repetindo:
                self._consultar(fid, _repetindo=True)
            return
        if st == 403 and detalhe == "removido":
            rt["removeu_voce"] = True
            return
        if st != 200 or not isinstance(data, dict) or data.get("id") != fid:
            rt["falhas"] += 1
            rt["erro"] = f"resposta inesperada ({st})"
            return

        rt.update(falhas=0, erro=None, visto_em=time.time(), removeu_voce=False,
                  disponivel=bool(data.get("disponivel")), em_partida=bool(data.get("em_partida")))
        with self.lock:
            nome = str(data.get("nome") or "")[:20].strip()
            if nome and nome != amigo["nome"]:
                amigo["nome"] = nome
                self._salvar()
            self._processar(fid, data)

    def _apresentar(self, fid: str, url: str, amigo: dict) -> bool:
        corpo = {"codigo": self.codigo, "nome": self.cfg["nome"]}
        st, data = http_json("POST", f"{url}/p2p/amizade", headers={"X-CS-Auth": amigo["segredo"]}, body=corpo)
        if st == 403:
            self.rt[fid]["removeu_voce"] = True
        return st == 200

    # ---------------- processamento do estado do amigo ----------------

    def _processar(self, fid: str, d: dict) -> None:
        nome = self._nome(fid)
        agora = time.time()

        # convite recebido
        conv = d.get("convite")
        if isinstance(conv, dict) and isinstance(conv.get("id"), str) and conv.get("cor") in ("brancas", "pretas"):
            ja = self.recebidos.get(fid)
            resp = self.respostas.get(fid)
            if (not ja or ja["id"] != conv["id"]) and not (resp and resp["convite"] == conv["id"]):
                self.recebidos[fid] = {"id": conv["id"][:32], "cor": conv["cor"], "t": agora}
                self._aviso(f"{nome} te convidou para jogar!")
        elif fid in self.recebidos:
            del self.recebidos[fid]
            self._aviso(f"{nome} cancelou o convite")

        # resposta ao meu convite
        r = d.get("resposta")
        if self.convite and self.convite["para"] == fid and isinstance(r, dict) and r.get("convite") == self.convite["id"]:
            if r.get("aceito"):
                self._nova_partida(self.convite["id"], fid, self.convite["cor"], confirmada=True)
                self._aviso(f"{nome} aceitou! a partida comecou")
            else:
                self._aviso(f"{nome} recusou o convite")
            self.convite = None

        # partida em andamento
        p = self.cfg["partida"]
        if p and p["oponente"] == fid:
            dp = d.get("partida")
            if isinstance(dp, dict) and dp.get("id") == p["id"]:
                p["confirmada"] = True
                self._sincronizar(p, dp)
            elif not p.get("confirmada") and not p.get("fim") and agora - p["criada"] > 30:
                p["fim"] = {"resultado": "*", "motivo": "o convite expirou"}
                self._salvar()

    def _sincronizar(self, p: dict, dp: dict) -> None:
        mudou = False
        deles = dp.get("lances")
        meus = p["lances"]
        if isinstance(deles, list) and len(deles) > len(meus) and len(deles) <= config.MAX_PLIES \
                and deles[:len(meus)] == meus:
            board = self._tabuleiro(p)
            minha = chess.WHITE if p["minha_cor"] == "brancas" else chess.BLACK
            for u in deles[len(meus):]:
                if board.turn == minha or not isinstance(u, str):
                    break  # o amigo nao pode jogar por mim
                try:
                    mv = chess.Move.from_uci(u)
                except ValueError:
                    break
                if mv not in board.legal_moves:
                    break
                board.push(mv)
                meus.append(u)
                p["empate"] = False  # um lance novo cancela ofertas de empate
                mudou = True
            self._checar_fim(p, board)

        empate_dele = bool(dp.get("empate"))
        if empate_dele != p.get("empate_dele"):
            p["empate_dele"] = empate_dele
            mudou = True
            if empate_dele and not p.get("fim"):
                self._aviso(f"{self._nome(p['oponente'])} ofereceu empate")
        if p.get("empate") and empate_dele and not p.get("fim"):
            p["fim"] = {"resultado": "1/2-1/2", "motivo": "empate combinado"}
            mudou = True

        fim = dp.get("fim")
        if isinstance(fim, dict) and fim.get("motivo") == "abandono" and not p.get("fim"):
            p["fim"] = {"resultado": "1-0" if p["minha_cor"] == "brancas" else "0-1",
                        "motivo": f"{self._nome(p['oponente'])} abandonou"}
            mudou = True
        if mudou:
            self._salvar()

    @staticmethod
    def _tabuleiro(p: dict) -> chess.Board:
        b = chess.Board()
        for u in p["lances"]:
            b.push_uci(u)
        return b

    def _checar_fim(self, p: dict, board: chess.Board) -> None:
        out = board.outcome(claim_draw=True)
        if out and not p.get("fim"):
            p["fim"] = {"resultado": out.result(), "motivo": RESULT_REASONS.get(out.termination, "fim")}

    def _nova_partida(self, pid: str, fid: str, minha_cor: str, confirmada: bool) -> None:
        self.cfg["partida"] = {
            "id": pid, "oponente": fid, "minha_cor": minha_cor, "lances": [],
            "fim": None, "empate": False, "empate_dele": False,
            "criada": time.time(), "confirmada": confirmada, "fechada": False,
        }
        self._salvar()

    def _em_partida(self) -> bool:
        p = self.cfg["partida"]
        return bool(p and not p.get("fim") and not p.get("fechada"))

    # ---------------- API P2P (chamada pelos amigos) ----------------

    def p2p_autenticar(self, de: str, chave: str) -> str:
        """Devolve 'ok', 'desconhecido', 'removido' ou 'invalido'."""
        a = self.cfg["amigos"].get(de)
        if not a:
            return "removido" if de in self.cfg["removidos"] else "desconhecido"
        ok = hmac.compare_digest(chave.encode(), chave_par(self.cfg["segredo"], a["segredo"]).encode())
        return "ok" if ok else "invalido"

    def p2p_estado(self, de: str) -> dict:
        with self.lock:
            p = self.cfg["partida"]
            out = {
                "app": "chess-santos", "v": 1,
                "id": self.cfg["id"], "nome": self.cfg["nome"],
                "disponivel": bool(self.cfg["disponivel"]) and not self._em_partida(),
                "em_partida": self._em_partida(),
                "convite": None, "resposta": self.respostas.get(de), "partida": None,
            }
            if self.convite and self.convite["para"] == de:
                out["convite"] = {"id": self.convite["id"], "cor": self.convite["cor"]}
            if p and p["oponente"] == de:
                fim = p.get("fim")
                meu_abandono = fim and fim.get("motivo") == "abandono_meu"
                out["partida"] = {
                    "id": p["id"], "lances": p["lances"], "empate": bool(p.get("empate")),
                    "fim": {"motivo": "abandono"} if meu_abandono else None,
                }
            return out

    def p2p_amizade(self, auth: str, codigo: str, nome: str) -> dict:
        if not hmac.compare_digest(auth.encode(), self.cfg["segredo"].encode()):
            raise PermissionError("invalido")
        m = CODIGO_RE.match(codigo or "")
        if not m:
            raise ValueError("codigo invalido")
        fid, seg = m.groups()
        if fid == self.cfg["id"]:
            raise ValueError("codigo invalido")
        with self.lock:
            if fid in self.cfg["removidos"]:
                raise PermissionError("removido")
            novo = fid not in self.cfg["amigos"]
            self.cfg["amigos"][fid] = {"nome": (nome or "amigo")[:20], "segredo": seg}
            self._salvar()
            if novo:
                self._aviso(f"{nome or 'um amigo'} adicionou voce")
        self._acordar.set()
        return {"ok": True, "id": self.cfg["id"], "nome": self.cfg["nome"]}

    # ---------------- API local (interface) ----------------

    def estado(self) -> dict:
        with self.lock:
            agora = time.time()
            amigos = []
            for fid, a in self.cfg["amigos"].items():
                rt = self.rt.get(fid, {})
                online = agora - rt.get("visto_em", 0) < ONLINE_JANELA
                amigos.append({
                    "id": fid, "nome": a["nome"], "online": online,
                    "disponivel": online and rt.get("disponivel", False),
                    "em_partida": online and rt.get("em_partida", False),
                    "visto_em": rt.get("visto_em") or None,
                    "removeu_voce": rt.get("removeu_voce", False),
                    "procurando": not rt.get("url"),
                })
            amigos.sort(key=lambda x: (not x["online"], x["nome"].lower()))
            p = self.cfg["partida"]
            partida = None
            if p and not p.get("fechada"):
                partida = {**p, "oponente_nome": self._nome(p["oponente"])}
                if partida["fim"] and partida["fim"].get("motivo") == "abandono_meu":
                    partida["fim"] = {**partida["fim"], "motivo": "voce abandonou"}
            return {
                "eu": {"id": self.cfg["id"], "nome": self.cfg["nome"], "codigo": self.codigo,
                       "disponivel": self.cfg["disponivel"], "auto_conectar": self.cfg["auto_conectar"]},
                "tunel": {"estado": self.tunel.estado, "url": self.tunel.url, "erro": self.tunel.erro},
                "publicado": {"em": self.publicado_em or None, "erro": self.publicar_erro},
                "stockfish": bool(config.stockfish_path()),
                "cloudflared": bool(config.cloudflared_path()) or bool(config.URL_PUBLICA),
                "downloads": baixar.status,
                "amigos": amigos,
                "convite": {**self.convite, "nome": self._nome(self.convite["para"])} if self.convite else None,
                "recebidos": [{"de": f, "nome": self._nome(f), **c} for f, c in self.recebidos.items()],
                "partida": partida,
                "avisos": self.avisos,
                "agora": agora,
            }

    def configurar(self, nome: str | None, disponivel: bool | None, auto: bool | None) -> None:
        with self.lock:
            if nome is not None:
                nome = nome.strip()[:20]
                if not nome:
                    raise ValueError("nome vazio")
                mudou_nome = nome != self.cfg["nome"]
                self.cfg["nome"] = nome
                if mudou_nome and self.tunel.estado == "ativo":
                    threading.Thread(target=self._publicar, args=(self.tunel.url,), daemon=True).start()
            if disponivel is not None:
                self.cfg["disponivel"] = disponivel
            if auto is not None:
                self.cfg["auto_conectar"] = auto
            self._salvar()

    def adicionar(self, codigo: str) -> None:
        codigo = (codigo or "").strip().upper()
        m = CODIGO_RE.match(codigo)
        if not m:
            raise ValueError("codigo invalido. ele tem o formato CS1-XXXXXXXX-XXXX...")
        fid, seg = m.groups()
        if fid == self.cfg["id"]:
            raise ValueError("esse e o seu proprio codigo :)")
        with self.lock:
            if fid in self.cfg["removidos"]:
                self.cfg["removidos"].remove(fid)
            atual = self.cfg["amigos"].get(fid, {})
            self.cfg["amigos"][fid] = {"nome": atual.get("nome", "amigo"), "segredo": seg}
            self.rt.pop(fid, None)
            self._salvar()
        self._acordar.set()

    def remover(self, fid: str) -> None:
        with self.lock:
            if self.cfg["amigos"].pop(fid, None) is None:
                raise ValueError("amigo nao encontrado")
            if fid not in self.cfg["removidos"]:
                self.cfg["removidos"].append(fid)
            self.rt.pop(fid, None)
            self.recebidos.pop(fid, None)
            if self.convite and self.convite["para"] == fid:
                self.convite = None
            self._salvar()

    def convidar(self, fid: str, cor: str) -> None:
        with self.lock:
            if fid not in self.cfg["amigos"]:
                raise ValueError("amigo nao encontrado")
            if self._em_partida():
                raise ValueError("termine (ou abandone) a partida atual primeiro")
            rt = self.rt.get(fid, {})
            if time.time() - rt.get("visto_em", 0) > ONLINE_JANELA:
                raise ValueError(f"{self._nome(fid)} esta offline")
            if not rt.get("disponivel"):
                raise ValueError(f"{self._nome(fid)} nao esta disponivel agora")
            if cor not in ("brancas", "pretas"):
                cor = random.choice(["brancas", "pretas"])
            self.convite = {"id": _b32(10), "para": fid, "cor": cor, "t": time.time()}
        self._acordar.set()

    def cancelar_convite(self) -> None:
        with self.lock:
            self.convite = None

    def responder(self, fid: str, aceitar: bool) -> None:
        with self.lock:
            c = self.recebidos.pop(fid, None)
            if not c:
                raise ValueError("convite nao encontrado (talvez tenha sido cancelado)")
            if aceitar and self._em_partida():
                self.recebidos[fid] = c
                raise ValueError("termine (ou abandone) a partida atual primeiro")
            self.respostas[fid] = {"convite": c["id"], "aceito": aceitar}
            if aceitar:
                if self.convite:
                    self.convite = None
                self._nova_partida(c["id"], fid, oposta(c["cor"]), confirmada=False)
        self._acordar.set()

    def jogar(self, uci: str) -> None:
        with self.lock:
            p = self.cfg["partida"]
            if not p or p.get("fechada") or p.get("fim"):
                raise ValueError("nenhuma partida online em andamento")
            board = self._tabuleiro(p)
            minha = chess.WHITE if p["minha_cor"] == "brancas" else chess.BLACK
            if board.turn != minha:
                raise ValueError("nao e a sua vez")
            try:
                mv = chess.Move.from_uci(uci)
            except ValueError:
                raise ValueError("lance invalido")
            if mv not in board.legal_moves:
                raise ValueError("lance ilegal")
            board.push(mv)
            p["lances"].append(uci)
            p["empate"] = False
            self._checar_fim(p, board)
            self._salvar()
        self._acordar.set()

    def empate(self) -> None:
        with self.lock:
            p = self.cfg["partida"]
            if not self._em_partida():
                raise ValueError("nenhuma partida online em andamento")
            p["empate"] = not p.get("empate")
            if p["empate"] and p.get("empate_dele"):
                p["fim"] = {"resultado": "1/2-1/2", "motivo": "empate combinado"}
            self._salvar()
        self._acordar.set()

    def abandonar(self) -> None:
        with self.lock:
            p = self.cfg["partida"]
            if not self._em_partida():
                raise ValueError("nenhuma partida online em andamento")
            p["fim"] = {"resultado": "0-1" if p["minha_cor"] == "brancas" else "1-0", "motivo": "abandono_meu"}
            self._salvar()
        self._acordar.set()

    def fechar_partida(self) -> None:
        with self.lock:
            p = self.cfg["partida"]
            if p:
                if not p.get("fim"):
                    raise ValueError("a partida ainda esta em andamento")
                p["fechada"] = True
                self._salvar()


rede = Rede()
