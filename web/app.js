'use strict';
/* Chess.Santos — front-end. Sem dependencias: so HTML, CSS e JS. */

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const FILES = 'abcdefgh';
const LS = window.localStorage;
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

let senha = LS.getItem('cs-senha') || '';
let aba = 'jogar';

/* ------------------------------------------------------------------ API */

async function api(path, body) {
  const opts = { headers: {} };
  if (body !== undefined) {
    opts.method = 'POST';
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  if (senha) opts.headers['X-Senha'] = senha;
  let r;
  try {
    r = await fetch(path, opts);
  } catch {
    throw new Error('sem conexao com o servidor');
  }
  if (r.status === 401) {
    const msg = senha ? 'senha incorreta' : 'senha necessaria';
    pedirSenha(senha ? msg : '');
    throw new Error(msg);
  }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `erro ${r.status}`);
  return data;
}

function pedirSenha(msg) {
  $('#tela-senha').hidden = false;
  $('#erro-senha').textContent = msg || '';
  $('#senha').value = '';
  $('#senha').focus();
}

$('#form-senha').addEventListener('submit', async (e) => {
  e.preventDefault();
  senha = $('#senha').value;
  try {
    await api('/api/ping');
    LS.setItem('cs-senha', senha);
    $('#tela-senha').hidden = true;
    atualizarJogo();
  } catch (err) {
    $('#erro-senha').textContent = err.message;
  }
});

/* ------------------------------------------------------------ tabuleiro */

function parseFen(fen) {
  const pos = {};
  fen.split(' ')[0].split('/').forEach((row, i) => {
    let f = 0;
    for (const ch of row) {
      if (/\d/.test(ch)) f += Number(ch);
      else pos[FILES[f++] + (8 - i)] = ch;
    }
  });
  return pos;
}

function desenharTabuleiro({ fen, girado = false, sel = null, alvos = new Set(), ultimo = [], melhor = [], xeque = null }) {
  const pos = parseFen(fen);
  const files = girado ? [...FILES].reverse() : [...FILES];
  const ranks = girado ? [1, 2, 3, 4, 5, 6, 7, 8] : [8, 7, 6, 5, 4, 3, 2, 1];
  const sep = '   +' + '---+'.repeat(8) + '\n';
  const coords = `<span class="coord">     ${files.join('   ')}</span>\n`;
  const marca = (c) => `<span class="marca">${c}</span>`;

  let out = coords + sep;
  for (const r of ranks) {
    out += `<span class="coord"> ${r} </span>|`;
    for (const f of files) {
      const sq = f + r;
      const escura = (FILES.indexOf(f) + r) % 2 === 1;
      const p = pos[sq];
      const pad = escura ? ':' : ' ';
      let l = pad, d = pad;
      let m = p ? `<span class="${p === p.toUpperCase() ? 'pb' : 'pp'}">${p}</span>` : pad;
      const cls = ['sq'];
      if (sq === sel) { l = marca('['); d = marca(']'); }
      else if (alvos.has(sq)) {
        if (p) { l = marca('('); d = marca(')'); } else m = marca('*');
        cls.push('alvo');
      }
      if (ultimo.includes(sq)) cls.push('ultimo');
      if (melhor.includes(sq)) cls.push('melhor');
      if (xeque === sq) cls.push('xeque');
      out += `<span class="${cls.join(' ')}" data-sq="${sq}">${l}${m}${d}</span>|`;
    }
    out += `<span class="coord"> ${r}</span>\n` + sep;
  }
  out += coords;
  $('#tabuleiro').innerHTML = out;
}

$('#tabuleiro').addEventListener('click', (e) => {
  const el = e.target.closest('.sq');
  if (el && aba !== 'analisar') cliqueCasa(el.dataset.sq);
});

/* Material capturado, calculado a partir do FEN. */
function capturadas(fen) {
  const inicial = { p: 8, n: 2, b: 2, r: 2, q: 1 };
  const valor = { p: 1, n: 3, b: 3, r: 5, q: 9 };
  const cont = {};
  for (const p of Object.values(parseFen(fen))) cont[p] = (cont[p] || 0) + 1;
  let brancas = '', pretas = '', saldo = 0;
  for (const t of 'qrbnp') {
    const faltaB = Math.max(0, inicial[t] - (cont[t.toUpperCase()] || 0));
    const faltaP = Math.max(0, inicial[t] - (cont[t] || 0));
    pretas += t.toUpperCase().repeat(faltaB);   // pecas brancas que as pretas pegaram
    brancas += t.repeat(faltaP);                // pecas pretas que as brancas pegaram
    saldo += (faltaP - faltaB) * valor[t];
  }
  return { brancas, pretas, saldo };
}

function winPercent(cp) {
  cp = Math.max(-1000, Math.min(1000, cp));
  return 50 + 50 * (2 / (1 + Math.exp(-0.00368208 * cp)) - 1);
}

function fmtEval(e) {
  if (!e) return '';
  if (e.mate === 0) return e.cp > 0 ? '1-0 #' : '0-1 #';
  if (e.mate != null) return (e.mate > 0 ? '+M' : '-M') + Math.abs(e.mate);
  return (e.cp >= 0 ? '+' : '') + (e.cp / 100).toFixed(2);
}

function barraAvaliacao(e) {
  const W = 26;
  const n = Math.round((winPercent(e.cp) / 100) * W);
  return `brancas [<span class="b">${'#'.repeat(n)}</span><span class="p">${'.'.repeat(W - n)}</span>] pretas  ${fmtEval(e)}`;
}

/* ============================================================== JOGAR */

/* Partida local (contra o stockfish ou amigo no mesmo pc). */
const jogo = {
  lances: [],
  estado: null,
  oponente: 'stockfish',
  nivel: 5,
  cor: 'brancas',
  minhaCor: 'brancas',
  girado: false,
  sel: null,
  pensando: false,
  promo: null,
  id: 0,
  erro: '',
};

/* Partida online (contra um amigo pela rede). Vem de /api/rede. */
let jogoOnline = null;
const J = () => jogoOnline || jogo;
const VAZIO = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1';

function salvarJogo() {
  const { lances, oponente, nivel, cor, minhaCor, girado } = jogo;
  LS.setItem('cs-jogo', JSON.stringify({ lances, oponente, nivel, cor, minhaCor, girado }));
}

function carregarJogo() {
  try {
    Object.assign(jogo, JSON.parse(LS.getItem('cs-jogo') || '{}'));
  } catch { /* ignora */ }
}

const vezDe = () => (J().estado ? J().estado.vez : 'brancas');
const minhaVez = () => J().oponente === 'amigo' || vezDe() === J().minhaCor;
const fimDe = (g) => (g.partida && g.partida.fim) || (g.estado && g.estado.fim) || null;

async function atualizarJogo() {
  const g = J();
  const id = g.id;
  const n = g.lances.length;
  try {
    const estado = await api('/api/estado', { lances: g.lances });
    if (g !== J() || id !== g.id || n !== g.lances.length) return; // chegou algo mais novo
    g.estado = estado;
    g.erro = '';
  } catch (err) {
    g.erro = err.message;
  }
  if (g === jogo) salvarJogo();
  renderJogo();
  if (g === jogo) vezDoMotor();
}

async function vezDoMotor() {
  const est = jogo.estado;
  if (J() !== jogo || !est || est.fim || jogo.pensando || minhaVez()) return;
  const id = jogo.id;
  jogo.pensando = true;
  renderJogo();
  try {
    const r = await api('/api/motor', { lances: jogo.lances, nivel: jogo.nivel });
    if (id !== jogo.id) return;
    jogo.lances.push(r.lance);
  } catch (err) {
    if (id === jogo.id) jogo.erro = err.message;
  } finally {
    if (id === jogo.id) jogo.pensando = false;
  }
  if (id === jogo.id) atualizarJogo();
}

function cliqueCasa(sq) {
  const g = J();
  const est = g.estado;
  if (!est || fimDe(g) || g.pensando || g.enviando || !minhaVez()) return;
  if (g.sel) {
    const opcoes = est.legais.filter((m) => m.uci.slice(0, 2) === g.sel && m.uci.slice(2, 4) === sq);
    if (opcoes.length > 1) {
      g.promo = g.sel + sq;
      $('#promocao').hidden = false;
      return;
    }
    if (opcoes.length === 1) return fazerLance(opcoes[0].uci);
  }
  const temLance = est.legais.some((m) => m.uci.slice(0, 2) === sq);
  g.sel = temLance && g.sel !== sq ? sq : null;
  g.promo = null;
  $('#promocao').hidden = true;
  renderJogo();
}

$('#promocao').addEventListener('click', (e) => {
  const b = e.target.closest('button');
  if (!b || !J().promo) return;
  fazerLance(J().promo + b.dataset.p);
});

async function fazerLance(uci) {
  const g = J();
  g.sel = null;
  g.promo = null;
  $('#promocao').hidden = true;
  if (g === jogoOnline) {
    g.enviando = true;
    try {
      const r = await api('/api/rede/lance', { uci });
      aplicarRede(r);
    } catch (err) {
      g.erro = err.message;
      renderJogo();
    } finally {
      g.enviando = false;
    }
    return;
  }
  jogo.lances.push(uci);
  atualizarJogo();
}

function novaPartida() {
  jogo.id++;
  jogo.lances = [];
  jogo.estado = null;
  jogo.sel = null;
  jogo.promo = null;
  jogo.pensando = false;
  jogo.minhaCor = jogo.cor === 'sorteio' ? (Math.random() < 0.5 ? 'brancas' : 'pretas') : jogo.cor;
  jogo.girado = jogo.oponente === 'stockfish' && jogo.minhaCor === 'pretas';
  $('#promocao').hidden = true;
  atualizarJogo();
}

function desfazer() {
  if (J() !== jogo || !jogo.lances.length) return;
  jogo.id++;
  jogo.pensando = false;
  jogo.lances.pop();
  if (jogo.oponente === 'stockfish') {
    const vez = () => (jogo.lances.length % 2 === 0 ? 'brancas' : 'pretas');
    if (jogo.lances.length && vez() !== jogo.minhaCor) jogo.lances.pop();
  }
  jogo.sel = null;
  atualizarJogo();
}

function pgnDoJogo() {
  const g = J();
  if (!g.estado) return '';
  let pgn = g.estado.pgn;
  let w, b;
  if (g === jogoOnline) {
    const eu = rede ? rede.eu.nome : 'Voce';
    [w, b] = g.minhaCor === 'brancas' ? [eu, g.partida.oponente_nome] : [g.partida.oponente_nome, eu];
    const fim = g.partida.fim;
    if (fim && fim.resultado && fim.resultado !== '*') pgn = pgn.replace('[Result "*"]', `[Result "${fim.resultado}"]`);
  } else {
    const sf = `Stockfish (nivel ${jogo.nivel})`;
    [w, b] = jogo.oponente === 'amigo'
      ? ['Brancas', 'Pretas']
      : jogo.minhaCor === 'brancas' ? ['Voce', sf] : [sf, 'Voce'];
  }
  return pgn.replace('[White "?"]', `[White "${w.replace(/"/g, '')}"]`).replace('[Black "?"]', `[Black "${b.replace(/"/g, '')}"]`);
}

const SPIN = ['|', '/', '-', '\\'];
let spinI = 0;
setInterval(() => {
  if (jogo.pensando && J() === jogo && aba !== 'analisar') { spinI++; renderStatus(); }
}, 150);

function renderStatus() {
  const g = J();
  const est = g.estado;
  const s = $('#status');
  if (g.erro) { s.innerHTML = `<span class="alerta">! ${esc(g.erro)}</span>`; return; }
  if (!est) { s.textContent = 'carregando...'; return; }
  const fim = fimDe(g);
  if (fim) {
    s.innerHTML = `<span class="fim">fim de jogo: ${esc(fim.resultado)} (${esc(fim.motivo)})</span>`;
    return;
  }
  if (g.pensando) { s.textContent = `stockfish pensando ${SPIN[spinI % 4]}`; return; }
  let t = `vez das ${est.vez}`;
  if (g === jogoOnline) t += minhaVez() ? ' (sua vez)' : ` (vez de ${esc(g.partida.oponente_nome)})`;
  else if (jogo.oponente === 'stockfish') t += minhaVez() ? ' (sua vez)' : '';
  s.innerHTML = est.xeque ? `<span class="alerta">xeque!</span> ${t}` : t;
}

function renderJogo() {
  if (aba === 'analisar') return;
  const g = J();
  const online = g === jogoOnline;
  const est = g.estado;
  const fen = est ? est.fen : VAZIO;
  const ult = g.lances.at(-1);
  const alvos = new Set();
  if (g.sel && est) {
    for (const m of est.legais) if (m.uci.slice(0, 2) === g.sel) alvos.add(m.uci.slice(2, 4));
  }
  desenharTabuleiro({
    fen,
    girado: g.girado,
    sel: g.sel,
    alvos,
    ultimo: ult ? [ult.slice(0, 2), ult.slice(2, 4)] : [],
    xeque: est && est.xeque,
  });

  const c = capturadas(fen);
  const saldo = c.saldo ? ` (${c.saldo > 0 ? '+' : ''}${c.saldo})` : '';
  $('#barra').innerHTML = `brancas pegaram: <span class="p">${c.brancas || '-'}</span>\n` +
    `pretas  pegaram: <span class="b">${c.pretas || '-'}</span>${saldo}`;
  renderStatus();

  // lista de lances
  const sans = est ? est.sans : [];
  let txt = '';
  for (let i = 0; i < sans.length; i += 2) {
    txt += `<span class="n">${String(i / 2 + 1).padStart(3)}.</span> ${esc(sans[i]).padEnd(9)} ${esc(sans[i + 1] || '')}\n`;
  }
  const lista = $('#lista-jogo');
  lista.innerHTML = txt || '<span class="n">  (nenhum lance ainda)</span>';
  lista.scrollTop = lista.scrollHeight;

  // controles
  $('#caixa-nova').hidden = online;
  $('#caixa-online-jogo').hidden = !online;
  $('#btn-desfazer').hidden = online;
  $('#btn-analisar-jogo').disabled = !sans.length;
  $('#btn-desfazer').disabled = !sans.length;
  if (online) {
    const p = g.partida;
    const fim = fimDe(g);
    let info = `contra        <span class="destaque-txt">${esc(p.oponente_nome)}</span>\n`;
    info += `voce joga de  ${p.minha_cor}\n`;
    if (!p.confirmada && !fim) info += `<span class="dim">esperando ${esc(p.oponente_nome)} confirmar...</span>\n`;
    if (p.empate_dele && !fim) info += `<span class="alerta-txt">${esc(p.oponente_nome)} ofereceu empate!</span>\n`;
    if (p.empate && !fim) info += `<span class="dim">voce ofereceu empate</span>\n`;
    $('#online-info').innerHTML = info;
    $('#btn-empate').textContent = p.empate ? '[ retirar oferta de empate ]'
      : p.empate_dele ? '[ aceitar empate ]' : '[ oferecer empate ]';
    $('#btn-empate').hidden = !!fim;
    $('#btn-abandonar').hidden = !!fim;
    $('#btn-fechar').hidden = !fim;
  } else {
    const W = 20;
    $('#nivel-barra').textContent = `[${'#'.repeat(jogo.nivel)}${'.'.repeat(W - jogo.nivel)}] ${String(jogo.nivel).padStart(2)}/20`;
    $('#linha-nivel').style.display = jogo.oponente === 'stockfish' ? '' : 'none';
    $('#linha-cor').style.display = jogo.oponente === 'stockfish' ? '' : 'none';
    marcarOpcao('oponente', jogo.oponente);
    marcarOpcao('cor', jogo.cor);
  }
}

function marcarOpcao(grupo, valor) {
  $$(`[data-grupo="${grupo}"] button`).forEach((b) => b.classList.toggle('sel', b.dataset.v === String(valor)));
}

$$('.opcoes').forEach((g) => g.addEventListener('click', (e) => {
  const b = e.target.closest('button');
  if (!b) return;
  const grupo = g.dataset.grupo;
  if (grupo === 'oponente') jogo.oponente = b.dataset.v;
  if (grupo === 'cor') jogo.cor = b.dataset.v;
  if (grupo === 'prof') an.prof = Number(b.dataset.v);
  if (grupo === 'cor-convite') corConvite = b.dataset.v;
  marcarOpcao(grupo, b.dataset.v);
  salvarJogo();
  renderJogo();
}));

$('#nivel-menos').onclick = () => { jogo.nivel = Math.max(0, jogo.nivel - 1); salvarJogo(); renderJogo(); };
$('#nivel-mais').onclick = () => { jogo.nivel = Math.min(20, jogo.nivel + 1); salvarJogo(); renderJogo(); };
$('#btn-nova').onclick = novaPartida;
$('#btn-desfazer').onclick = desfazer;
$('#btn-girar').onclick = () => { J().girado = !J().girado; if (J() === jogo) salvarJogo(); renderJogo(); };
$('#btn-pgn').onclick = async () => {
  const pgn = pgnDoJogo();
  try {
    await navigator.clipboard.writeText(pgn);
    $('#status').textContent = 'pgn copiado!';
  } catch {
    window.prompt('copie o pgn:', pgn);
  }
};
$('#btn-analisar-jogo').onclick = () => {
  $('#pgn').value = pgnDoJogo();
  trocarAba('analisar');
  iniciarAnalise();
};

/* Prompt: digite lances em SAN/UCI ou comandos. */
function normSan(s) {
  return s.replace(/[+#!?=\s]/g, '').replace(/0/g, 'O');
}

$('#prompt').addEventListener('submit', (e) => {
  e.preventDefault();
  const inp = $('#entrada');
  const t = inp.value.trim();
  inp.value = '';
  if (!t) return;

  if (aba === 'analisar') {
    const n = parseInt(t, 10);
    if (an.res && !Number.isNaN(n)) irPara(Math.min(an.res.lances.length, Math.max(0, n * 2 - 1)));
    return;
  }

  const cmd = t.toLowerCase();
  if (cmd === 'nova' && J() === jogo) return novaPartida();
  if (cmd === 'desfazer') return desfazer();
  if (cmd === 'girar') return $('#btn-girar').click();

  const g = J();
  const est = g.estado;
  if (!est || fimDe(g) || g.pensando || g.enviando || !minhaVez()) return;
  const alvo = normSan(t);
  let m = est.legais.find((x) => x.uci === t.toLowerCase() || normSan(x.san) === alvo);
  if (!m) {
    const parecidos = est.legais.filter((x) => normSan(x.san).toLowerCase() === alvo.toLowerCase());
    if (parecidos.length === 1) m = parecidos[0];
  }
  if (m) fazerLance(m.uci);
  else $('#status').innerHTML = `<span class="alerta">lance invalido: ${esc(t)}</span>`;
});

/* ============================================================== ONLINE */

let rede = null;
let corConvite = 'sorteio';
let avisoVisto = 0;

async function acaoRede(path, body) {
  try {
    const r = await api(path, body || {});
    aplicarRede(r);
    return r;
  } catch (err) {
    mostrarAviso(err.message, true);
    return null;
  }
}

function mostrarAviso(msg, erro = false) {
  const el = $('#aviso-rede');
  el.innerHTML = `<span class="${erro ? 'alerta-txt' : 'destaque-txt'}">${erro ? '! ' : '>> '}${esc(msg)}</span>`;
  clearTimeout(mostrarAviso.t);
  mostrarAviso.t = setTimeout(() => { el.innerHTML = ''; }, 7000);
}

async function pollRede() {
  try {
    aplicarRede(await api('/api/rede'));
  } catch { /* servidor fora do ar: tenta de novo */ }
  setTimeout(pollRede, 1500);
}

function aplicarRede(r) {
  rede = r;
  // avisos novos
  for (const a of r.avisos) {
    if (a.t > avisoVisto) {
      avisoVisto = a.t;
      if (r.agora - a.t < 10) mostrarAviso(a.msg);
    }
  }
  sincronizarPartidaOnline();
  renderBarraRede();
  if (aba === 'online') renderOnline();
  atualizarTitulo();
}

function sincronizarPartidaOnline() {
  const p = rede.partida;
  if (!p) {
    if (jogoOnline) { jogoOnline = null; renderJogo(); }
    return;
  }
  if (!jogoOnline || jogoOnline.id !== p.id) {
    jogoOnline = {
      id: p.id, lances: [], estado: null, minhaCor: p.minha_cor, girado: p.minha_cor === 'pretas',
      sel: null, promo: null, oponente: 'online', pensando: false, enviando: false, erro: '', partida: p,
    };
    if (!p.fim) {
      trocarAba('jogar');
      mostrarAviso(`partida contra ${p.oponente_nome} comecou! voce joga de ${p.minha_cor}`);
    }
  }
  const mudouLances = p.lances.length !== jogoOnline.lances.length;
  const mudouOutro = JSON.stringify([p.fim, p.empate, p.empate_dele, p.confirmada]) !==
    JSON.stringify([jogoOnline.partida.fim, jogoOnline.partida.empate, jogoOnline.partida.empate_dele, jogoOnline.partida.confirmada]);
  jogoOnline.partida = p;
  if (mudouLances || !jogoOnline.estado) {
    jogoOnline.lances = [...p.lances];
    jogoOnline.erro = '';
    atualizarJogo();
  } else if (mudouOutro) {
    renderJogo();
  }
}

function atualizarTitulo() {
  let t = 'Chess.Santos';
  if (rede && rede.recebidos.length) t = '(!) convite - ' + t;
  else if (jogoOnline && !fimDe(jogoOnline) && jogoOnline.estado && minhaVez()) t = '(sua vez) ' + t;
  if (document.title !== t) document.title = t;
}

function haQuanto(ts) {
  if (!ts) return 'nunca';
  const s = Math.max(0, Math.round(rede.agora - ts));
  if (s < 60) return `ha ${s}s`;
  if (s < 3600) return `ha ${Math.round(s / 60)} min`;
  return `ha ${Math.round(s / 3600)} h`;
}

function renderBarraRede() {
  const t = rede.tunel;
  const icone = { ativo: '<span class="ok-txt">[*] online</span>', iniciando: '<span class="destaque-txt">[~] conectando</span>',
    baixando: '<span class="destaque-txt">[~] baixando</span>', erro: '<span class="alerta-txt">[!] erro</span>',
    desligado: '<span class="dim">[ ] offline</span>' }[t.estado] || t.estado;
  const on = rede.amigos.filter((a) => a.online);
  let h = `<button class="link" data-ir="online">${icone}</button>`;
  h += ` <button id="btn-disp-barra" class="${rede.eu.disponivel ? 'sel' : ''}">[${rede.eu.disponivel ? 'x' : ' '}] disponivel para jogo</button>`;
  h += ' <span class="dim">|</span> ';
  h += on.length
    ? on.map((a) => `<span class="ok-txt">*</span> ${esc(a.nome)}${a.em_partida ? ' <span class="dim">(jogando)</span>' : a.disponivel ? '' : ' <span class="dim">(ocupado)</span>'}`).join('  ')
    : '<span class="dim">nenhum amigo online</span>';
  for (const c of rede.recebidos) {
    h += `<div class="convite-barra">!! <b>${esc(c.nome)}</b> te convidou (voce de ${c.cor === 'brancas' ? 'pretas' : 'brancas'}) ` +
      `<button class="destaque" data-responder="${c.de}" data-aceitar="1">[ aceitar ]</button>` +
      `<button data-responder="${c.de}" data-aceitar="0">[ recusar ]</button></div>`;
  }
  if (rede.convite) {
    h += `<div class="dim">convite enviado para ${esc(rede.convite.nome)}, aguardando ${SPIN[Math.floor(Date.now() / 400) % 4]} ` +
      '<button data-cancelar-convite>[ cancelar ]</button></div>';
  }
  $('#barra-rede').innerHTML = h;
}

$('#barra-rede').addEventListener('click', (e) => {
  const b = e.target.closest('button');
  if (!b) return;
  if (b.id === 'btn-disp-barra') acaoRede('/api/rede/config', { disponivel: !rede.eu.disponivel });
  else if (b.dataset.ir) trocarAba(b.dataset.ir);
  else if (b.dataset.responder) acaoRede('/api/rede/convite/responder', { id: b.dataset.responder, aceitar: b.dataset.aceitar === '1' });
  else if ('cancelarConvite' in b.dataset) acaoRede('/api/rede/convite/cancelar');
});

function linhaCheck(ok, nome, detalhe, carregando = false) {
  const m = ok ? '<span class="ok-txt">[ok]</span>' : carregando ? '<span class="destaque-txt">[..]</span>' : '<span class="alerta-txt">[  ]</span>';
  return `${m} ${nome.padEnd(14)} ${detalhe}\n`;
}

function renderOnline() {
  const r = rede;
  const d = r.downloads || {};
  const pct = (n) => (d[n] && d[n].estado === 'baixando' ? `baixando ${d[n].pct}%` : d[n] && d[n].estado === 'erro' ? `erro: ${esc(d[n].erro)}` : null);
  let ck = '';
  ck += linhaCheck(r.stockfish, 'stockfish', r.stockfish ? 'pronto' : pct('stockfish') || 'nao encontrado', !!pct('stockfish'));
  ck += linhaCheck(r.cloudflared, 'cloudflared', r.cloudflared ? 'pronto' : pct('cloudflared') || 'sera baixado ao conectar', !!pct('cloudflared'));
  const t = r.tunel;
  const tdet = { ativo: esc(t.url || ''), iniciando: 'abrindo tunel...', baixando: 'baixando cloudflared...',
    erro: `erro: ${esc(t.erro || '')}`, desligado: 'desligado' }[t.estado];
  ck += linhaCheck(t.estado === 'ativo', 'tunel', tdet, ['iniciando', 'baixando'].includes(t.estado));
  const pub = r.publicado.erro ? `erro: ${esc(r.publicado.erro)}` : r.publicado.em ? `publicado ${haQuanto(r.publicado.em)}` : 'aguardando tunel';
  ck += linhaCheck(!!r.publicado.em && !r.publicado.erro, 'endereco', pub, t.estado === 'ativo' && !r.publicado.em);
  $('#checklist').innerHTML = ck;

  const ligado = ['ativo', 'iniciando', 'baixando'].includes(t.estado);
  $('#btn-conectar').hidden = ligado;
  $('#btn-desconectar').hidden = !ligado;
  $('#btn-baixar-sf').hidden = r.stockfish || !!pct('stockfish');
  const auto = $('#btn-auto');
  auto.textContent = `[${r.eu.auto_conectar ? 'x' : ' '}] conectar sozinho ao abrir o programa`;
  auto.classList.toggle('sel', r.eu.auto_conectar);
  const disp = $('#btn-disponivel');
  disp.textContent = `[${r.eu.disponivel ? 'x' : ' '}] disponivel para jogo`;
  disp.classList.toggle('sel', r.eu.disponivel);

  if (document.activeElement !== $('#nome')) $('#nome').value = r.eu.nome;
  $('#meu-codigo').textContent = r.eu.codigo;

  // amigos
  let h = '';
  for (const a of r.amigos) {
    let st;
    if (a.removeu_voce) st = '<span class="alerta-txt">te removeu</span>';
    else if (a.online) st = a.em_partida ? '<span class="destaque-txt">jogando</span>' : a.disponivel ? '<span class="ok-txt">online, disponivel</span>' : '<span class="destaque-txt">online, ocupado</span>';
    else st = `<span class="dim">offline${a.visto_em ? ` (visto ${haQuanto(a.visto_em)})` : a.procurando ? ' (procurando...)' : ''}</span>`;
    const pode = a.online && a.disponivel && !r.convite && !(r.partida && !r.partida.fim);
    h += `<div class="amigo"><span class="${a.online ? 'ok-txt' : 'dim'}">${a.online ? '*' : 'o'}</span> ` +
      `<span class="amigo-nome">${esc(a.nome)}</span> ${st} ` +
      `<span class="amigo-acoes"><button class="destaque" data-convidar="${a.id}" ${pode ? '' : 'disabled'}>[ convidar ]</button>` +
      `<button data-remover="${a.id}" title="remover">[ x ]</button></span></div>`;
  }
  $('#lista-amigos').innerHTML = h || '<span class="dim">nenhum amigo ainda. cole o codigo do seu primo acima,\nou mande o seu codigo para ele.</span>';
  marcarOpcao('cor-convite', corConvite);
}

$('#lista-amigos').addEventListener('click', (e) => {
  const b = e.target.closest('button');
  if (!b) return;
  if (b.dataset.convidar) acaoRede('/api/rede/convidar', { id: b.dataset.convidar, cor: corConvite });
  if (b.dataset.remover) {
    const a = rede.amigos.find((x) => x.id === b.dataset.remover);
    if (confirm(`remover ${a ? a.nome : 'amigo'}?`)) acaoRede('/api/rede/amigos/remover', { id: b.dataset.remover });
  }
});

$('#btn-conectar').onclick = () => acaoRede('/api/rede/conectar');
$('#btn-desconectar').onclick = () => acaoRede('/api/rede/desconectar');
$('#btn-baixar-sf').onclick = () => acaoRede('/api/rede/baixar-stockfish');
$('#btn-auto').onclick = () => acaoRede('/api/rede/config', { auto_conectar: !rede.eu.auto_conectar });
$('#btn-disponivel').onclick = () => acaoRede('/api/rede/config', { disponivel: !rede.eu.disponivel });
$('#form-nome').addEventListener('submit', async (e) => {
  e.preventDefault();
  if (await acaoRede('/api/rede/config', { nome: $('#nome').value })) { $('#nome').blur(); mostrarAviso('nome salvo'); }
});
$('#form-amigo').addEventListener('submit', async (e) => {
  e.preventDefault();
  if (await acaoRede('/api/rede/amigos', { codigo: $('#codigo-amigo').value })) {
    $('#codigo-amigo').value = '';
    mostrarAviso('amigo adicionado! procurando ele na rede...');
  }
});
$('#btn-copiar-codigo').onclick = async () => {
  try {
    await navigator.clipboard.writeText(rede.eu.codigo);
    mostrarAviso('codigo copiado! mande para o seu primo');
  } catch {
    window.prompt('copie o seu codigo:', rede.eu.codigo);
  }
};
$('#btn-empate').onclick = () => acaoRede('/api/rede/empate');
$('#btn-abandonar').onclick = () => { if (confirm('abandonar a partida?')) acaoRede('/api/rede/abandonar'); };
$('#btn-fechar').onclick = () => acaoRede('/api/rede/fechar');

/* ============================================================ ANALISAR */

const an = { res: null, ply: 0, girado: false, melhor: true, prof: 16, rodando: false };

async function iniciarAnalise() {
  if (an.rodando) return;
  const pgn = $('#pgn').value.trim();
  const prog = $('#progresso');
  prog.hidden = false;
  if (!pgn) { prog.textContent = '! cole um pgn primeiro'; return; }

  an.rodando = true;
  $('#btn-analisar').disabled = true;
  prog.textContent = 'enviando...';
  try {
    const { id } = await api('/api/analisar', { pgn, profundidade: an.prof });
    LS.setItem('cs-analise', id);
    await acompanhar(id);
  } catch (err) {
    prog.textContent = `! ${err.message}`;
  } finally {
    an.rodando = false;
    $('#btn-analisar').disabled = false;
  }
}

async function acompanhar(id) {
  const prog = $('#progresso');
  prog.hidden = false;
  for (let i = 0; ; i++) {
    const j = await api(`/api/analisar/${id}`);
    if (j.status === 'pronto') {
      prog.hidden = true;
      mostrarResultado(j.resultado);
      return;
    }
    if (j.status === 'erro') throw new Error(j.erro || 'falha na analise');
    if (j.status === 'na_fila') {
      prog.textContent = `na fila... ${j.fila} analise(s) na frente ${SPIN[i % 4]}`;
    } else {
      const W = 30;
      const n = Math.round((j.feito / j.total) * W);
      const pct = Math.round((j.feito / j.total) * 100);
      prog.textContent = `stockfish analisando ${SPIN[i % 4]}\n[${'#'.repeat(n)}${'.'.repeat(W - n)}] ${pct}%  (${j.feito}/${j.total} posicoes)`;
    }
    await new Promise((r) => setTimeout(r, 600));
  }
}

function mostrarResultado(res) {
  an.res = res;
  $('#resultado').hidden = false;
  renderResumo();
  renderListaAnalise();
  irPara(0);
}

function nomeClasse(k) {
  return an.res.classes[k];
}

function renderResumo() {
  const { resumo, cabecalho = {} } = an.res;
  const nb = (cabecalho.White && cabecalho.White !== '?' ? cabecalho.White : 'brancas').slice(0, 18);
  const np = (cabecalho.Black && cabecalho.Black !== '?' ? cabecalho.Black : 'pretas').slice(0, 18);
  const col = 20;
  const B = resumo.brancas, P = resumo.pretas;
  const fmt = (v, suf = '') => (v == null ? '-' : v + suf);
  let t = ''.padEnd(16) + `<span class="b">${esc(nb.padEnd(col))}</span><span class="p">${esc(np)}</span>\n`;
  t += 'precisao'.padEnd(16) + fmt(B.precisao, '%').padEnd(col) + fmt(P.precisao, '%') + '\n';
  t += 'perda media'.padEnd(16) + fmt(B.acpl, ' cp').padEnd(col) + fmt(P.acpl, ' cp') + '\n\n';
  for (const k of Object.keys(an.res.classes)) {
    const c = nomeClasse(k);
    t += `<span class="c-${k}">${(c.simbolo.padEnd(3) + c.rotulo.toLowerCase()).padEnd(16)}</span>` +
      String(B.classes[k]).padEnd(col) + P.classes[k] + '\n';
  }
  t += `\nprofundidade ${an.res.profundidade}`;
  if (cabecalho.Result && cabecalho.Result !== '*') t += `  ::  resultado ${esc(cabecalho.Result)}`;
  $('#resumo').innerHTML = t;
}

function renderGrafico() {
  const evals = an.res.evals;
  const N = evals.length;
  const cols = 64;
  const H = 5;
  const idx = (c) => (N === 1 ? 0 : Math.round((c * (N - 1)) / (cols - 1)));
  const alturas = [];
  for (let c = 0; c < cols; c++) {
    const v = (winPercent(evals[idx(c)].cp) - 50) / 50;
    alturas.push(Math.round(v * H));
  }
  // colunas que correspondem ao lance atual (ou a mais proxima dele)
  let atuais = new Set();
  for (let c = 0; c < cols; c++) if (idx(c) === an.ply) atuais.add(c);
  if (!atuais.size) {
    let perto = 0;
    for (let c = 0; c < cols; c++) if (Math.abs(idx(c) - an.ply) < Math.abs(idx(perto) - an.ply)) perto = c;
    atuais = new Set([perto]);
  }
  let out = '';
  for (let row = H; row >= -H; row--) {
    out += row === H ? 'B ' : row === -H ? 'P ' : '  ';
    for (let c = 0; c < cols; c++) {
      const h = alturas[c];
      let ch = ' ', cls = '';
      if (row === 0) { ch = h > 0 ? '#' : h < 0 ? '#' : '-'; cls = h > 0 ? 'gb' : h < 0 ? 'gp' : 'meio'; }
      else if (row > 0 && h >= row) { ch = '#'; cls = 'gb'; }
      else if (row < 0 && h <= row) { ch = '#'; cls = 'gp'; }
      if (atuais.has(c)) cls += ' gx';
      out += `<span data-p="${idx(c)}" class="${cls}">${ch}</span>`;
    }
    out += '\n';
  }
  $('#grafico').innerHTML = out;
}

$('#grafico').addEventListener('click', (e) => {
  const el = e.target.closest('[data-p]');
  if (el) irPara(Number(el.dataset.p));
});

function renderListaAnalise() {
  const lances = an.res.lances;
  let html = '';
  lances.forEach((m, i) => {
    const c = nomeClasse(m.classe);
    const cel = `<span class="lance c-${m.classe}" data-p="${m.ply}">${esc(m.san)} ${c.simbolo}</span>`;
    if (m.cor === 'brancas') {
      html += `${i ? '</div>' : ''}<div class="linha-lance"><span class="num">${m.numero}.</span>${cel}`;
    } else {
      html += i === 0 ? `<div class="linha-lance"><span class="num">${m.numero}.</span><span class="lance">...</span>${cel}` : cel;
    }
  });
  $('#lista-analise').innerHTML = html + '</div>';
}

$('#lista-analise').addEventListener('click', (e) => {
  const el = e.target.closest('[data-p]');
  if (el) irPara(Number(el.dataset.p));
});

function irPara(ply) {
  if (!an.res) return;
  an.ply = Math.max(0, Math.min(an.res.lances.length, ply));
  renderAnalise();
}

function renderAnalise() {
  if (aba !== 'analisar') return;
  const res = an.res;
  if (!res) {
    desenharTabuleiro({ fen: 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1', girado: an.girado });
    $('#barra').textContent = '';
    $('#status').textContent = 'cole um pgn ao lado e clique em analisar';
    return;
  }
  const m = an.ply > 0 ? res.lances[an.ply - 1] : null;
  const fen = m ? m.fen_depois : res.fen_inicial;
  const mostrarMelhor = an.melhor && m && m.melhor_uci && m.melhor_uci !== m.uci;
  desenharTabuleiro({
    fen,
    girado: an.girado,
    ultimo: m ? [m.uci.slice(0, 2), m.uci.slice(2, 4)] : [],
    melhor: mostrarMelhor ? [m.melhor_uci.slice(0, 2), m.melhor_uci.slice(2, 4)] : [],
  });
  $('#barra').innerHTML = barraAvaliacao(res.evals[an.ply]);

  let d;
  if (!m) {
    d = 'posicao inicial.\n<span class="dim">use as setas (&lt;- -&gt;) ou clique nos lances.</span>';
    $('#status').textContent = '';
  } else {
    const c = nomeClasse(m.classe);
    const num = `${m.numero}.${m.cor === 'pretas' ? '..' : ''}`;
    d = `${num} ${esc(m.san)}  <span class="c-${m.classe}">${c.simbolo} ${c.rotulo.toLowerCase()}</span>\n\n`;
    d += `avaliacao   ${fmtEval(m.eval_antes)} -> ${fmtEval(m.eval_depois)}\n`;
    d += `precisao    ${m.precisao}%   <span class="dim">(perdeu ${m.perda}% de chance de vitoria)</span>\n`;
    if (m.melhor_san && m.melhor_uci !== m.uci) {
      d += `melhor era  <span class="c-melhor">${esc(m.melhor_san)}</span>  <span class="dim">(em azul no tabuleiro)</span>\n`;
      d += `linha       <span class="dim">${esc(m.linha.join(' '))}</span>`;
    } else if (m.classe !== 'forcado') {
      d += `<span class="c-melhor">foi o lance do stockfish!</span>`;
    }
    $('#status').innerHTML = `${num} ${esc(m.san)} <span class="c-${m.classe}">${c.simbolo}</span>`;
  }
  $('#detalhe').innerHTML = d;

  $$('#lista-analise .lance').forEach((el) => el.classList.toggle('atual', Number(el.dataset.p) === an.ply));
  const atual = $('#lista-analise .lance.atual');
  if (atual) atual.scrollIntoView({ block: 'nearest' });
  renderGrafico();
}

$$('[data-nav]').forEach((b) => b.addEventListener('click', () => {
  const n = an.res ? an.res.lances.length : 0;
  irPara({ inicio: 0, voltar: an.ply - 1, avancar: an.ply + 1, fim: n }[b.dataset.nav]);
}));
$('#btn-girar-an').onclick = () => { an.girado = !an.girado; renderAnalise(); };
$('#btn-melhor').onclick = (e) => {
  an.melhor = !an.melhor;
  e.currentTarget.classList.toggle('sel', an.melhor);
  renderAnalise();
};
$('#btn-analisar').onclick = iniciarAnalise;
$('#btn-pgn-arquivo').onclick = () => $('#arquivo').click();
$('#arquivo').addEventListener('change', async (e) => {
  const f = e.target.files[0];
  if (f) $('#pgn').value = await f.text();
  e.target.value = '';
});

document.addEventListener('keydown', (e) => {
  if (aba !== 'analisar' || !an.res) return;
  if (['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;
  const n = an.res.lances.length;
  const mapa = { ArrowLeft: an.ply - 1, ArrowRight: an.ply + 1, Home: 0, End: n };
  if (e.key in mapa) { e.preventDefault(); irPara(mapa[e.key]); }
});

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && aba === 'jogar') {
    J().sel = null; J().promo = null; $('#promocao').hidden = true; renderJogo();
  }
});

/* =============================================================== abas */

function trocarAba(nova) {
  aba = nova;
  $$('.tab').forEach((t) => t.classList.toggle('ativo', t.dataset.aba === nova));
  for (const a of ['jogar', 'analisar', 'online', 'sobre']) $(`#aba-${a}`).hidden = a !== nova;
  $('#entrada').placeholder = nova === 'analisar'
    ? 'digite o numero do lance para ir ate ele'
    : 'digite um lance (e4, Nf3, e7e8q) ou clique no tabuleiro';
  if (nova === 'analisar') renderAnalise(); else renderJogo();
  if (nova === 'online' && rede) renderOnline();
}

$$('.tab').forEach((t) => t.addEventListener('click', () => trocarAba(t.dataset.aba)));
document.addEventListener('keydown', (e) => {
  if (['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;
  const abas = { 1: 'jogar', 2: 'analisar', 3: 'online', 4: 'sobre' };
  if (abas[e.key]) trocarAba(abas[e.key]);
});

/* ============================================================== inicio */

(async function iniciar() {
  carregarJogo();
  marcarOpcao('prof', an.prof);
  renderJogo();
  try {
    const info = await api('/api/info');
    $('#info-motor').textContent = info.motor_ok
      ? `\nmotor: ${info.motor}  ::  profundidade maxima ${info.profundidade_max}`
      : '\n! stockfish nao encontrado no servidor. veja o README.';
    if (info.senha && !senha) { pedirSenha(''); return; }
  } catch (err) {
    jogo.erro = err.message;
    renderJogo();
    return;
  }
  await atualizarJogo();
  pollRede();

  // Retoma uma analise recente, se ainda existir no servidor.
  const id = LS.getItem('cs-analise');
  if (id) {
    try {
      const j = await api(`/api/analisar/${id}`);
      if (j.status === 'pronto') mostrarResultado(j.resultado);
    } catch { LS.removeItem('cs-analise'); }
  }
})();
