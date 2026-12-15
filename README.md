# Chess.Santos

```
+================================================+
|   C H E S S . S A N T O S                      |
|   xadrez em ascii  ::  analise com stockfish   |
+================================================+
```

Xadrez com visual de terminal, **analisador de partidas gratuito** e **partidas online entre amigos**.
Tudo roda no seu próprio PC com o [Stockfish](https://stockfishchess.org/), o motor de xadrez
open source mais forte do mundo. Sem conta, sem anúncio, sem assinatura.

## O que tem

- **[1] jogar**: contra o Stockfish (níveis 0 a 20), contra um amigo no mesmo PC ou **online**.
  Mova clicando no tabuleiro ou digitando o lance (`e4`, `Nf3`, `O-O`, `e7e8q`).
- **[2] analisar**: cole um PGN (do Lichess, do Chess.com ou de uma partida jogada aqui) e o
  Stockfish avalia cada lance:
  - precisão de cada jogador (%) e perda média em centipawns
  - classificação de cada lance: `**` melhor, `!` excelente, `ok` bom, `?!` imprecisão, `?` erro, `??` capivarada
  - o melhor lance em cada posição e a linha que o Stockfish recomenda
  - gráfico de avaliação em ASCII, onde é possível clicar para ir a qualquer lance
- **[3] online**: conexão automática, código de amigo, quem está online, botão
  **disponível para jogo** e **convites**.

```
     a   b   c   d   e   f   g   h
   +---+---+---+---+---+---+---+---+
 8 | r |:n:| b |:q:| k |:b:| n |:r:| 8
   +---+---+---+---+---+---+---+---+
 7 |:p:| p |:p:| p |:p:| p |:p:| p | 7
   ...
```

## Instalação (cada pessoa no seu PC)

1. Instale o [uv](https://docs.astral.sh/uv/) (ele cuida do Python sozinho):
   - **Linux / macOS**: `curl -LsSf https://astral.sh/uv/install.sh | sh`
   - **Windows** (PowerShell): `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
2. Baixe este projeto (`git clone` ou o botão **Code → Download ZIP** no GitHub).
3. Rode:
   - **Linux / macOS**: `./iniciar.sh`
   - **Windows**: dê dois cliques em `iniciar.bat`

O navegador abre sozinho em **http://localhost:8000**. Na primeira vez o programa baixa o
Stockfish oficial (e, quando você conectar, o `cloudflared`) para a pasta `bin/`.

## Jogando online com um amigo

1. Os dois abrem o Chess.Santos e vão na aba **[3] online**. A conexão é feita sozinha:
   a lista de checagem mostra `[ok]` em cada etapa.
2. Um de vocês clica em **copiar código** e manda o código para o outro (por WhatsApp, por exemplo).
3. O outro cola o código em **amigos** e clica em **adicionar**. Pronto: os dois passam a se ver
   (`* Primo  online, disponivel`). **Só um precisa adicionar o outro.**
4. Clique em **convidar**. O convite aparece piscando no topo da tela do amigo, com **aceitar** ou **recusar**.
5. Quem não quiser ser convidado desmarca **[x] disponível para jogo** (no topo de qualquer aba).

Durante a partida dá para oferecer empate ou abandonar. No fim, use **analisar esta partida**.
Se alguém fechar o programa no meio da partida, ela continua de onde parou quando reabrir.

### Como a conexão funciona

- Ao conectar, o programa abre um **túnel gratuito da Cloudflare** (`cloudflared`, sem conta).
  O túnel expõe **só** a porta de comunicação entre amigos (8001), nunca a interface (8000).
- O endereço do túnel muda a cada execução. Por isso ele é publicado num canal **secreto** do
  [ntfy.sh](https://ntfy.sh) (serviço gratuito e open source). O nome do canal é derivado do
  seu código de amigo: só quem tem o código consegue encontrá-lo.
- Presença, convites e lances vão **direto de um PC para o outro** pelo túnel, autenticados com
  uma chave que só os dois amigos conhecem.
- Seu código e sua lista de amigos ficam **fora do repositório**, em `~/.config/chess-santos/`
  (Linux), `%APPDATA%\chess-santos\` (Windows) ou `~/Library/Application Support/chess-santos/` (macOS).
  **Não poste o seu código em público**: ele é a sua chave.

### Se o túnel da Cloudflare não funcionar: Tailscale

Os túneis rápidos da Cloudflare não têm garantia de funcionamento: às vezes o endereço demora
ou nem chega a ser ativado. O programa tenta de novo sozinho. Se continuar falhando, use o
[Tailscale](https://tailscale.com/download), que é gratuito e cria uma rede privada entre os dois PCs:

1. Instale o Tailscale nos dois PCs e entre na mesma conta (ou compartilhe a máquina com o amigo).
2. Descubra o seu IP do Tailscale: `tailscale ip -4` (algo como `100.101.102.103`).
3. Inicie assim, cada um com o **próprio** IP:
   ```bash
   CHESS_HOST_P2P=0.0.0.0 CHESS_URL_PUBLICA=http://100.101.102.103:8001 ./iniciar.sh
   ```
   No Windows: `set CHESS_HOST_P2P=0.0.0.0` e `set CHESS_URL_PUBLICA=http://...:8001` antes de rodar `iniciar.bat`.

O resto (código de amigo, convites, presença) funciona igual.

## Configuração

Todas as opções são variáveis de ambiente. Nenhuma é obrigatória.

| Variável            | Padrão             | O que faz                                                  |
|---------------------|--------------------|------------------------------------------------------------|
| `CHESS_PORTA`       | `8000`             | Porta da interface                                         |
| `CHESS_PORTA_P2P`   | porta + 1          | Porta de comunicação entre amigos (a exposta pelo túnel)   |
| `CHESS_HOST`        | `127.0.0.1`        | Use `0.0.0.0` para abrir a interface na rede local         |
| `CHESS_HOST_P2P`    | `127.0.0.1`        | Use `0.0.0.0` com Tailscale ou rede local                  |
| `CHESS_URL_PUBLICA` | (vazio)            | Endereço P2P fixo em vez do túnel da Cloudflare            |
| `CHESS_SENHA`       | (vazio)            | Pede senha na interface (útil com `CHESS_HOST=0.0.0.0`)    |
| `CHESS_NTFY`        | `https://ntfy.sh`  | Servidor ntfy (dá para usar um próprio)                    |
| `CHESS_DADOS`       | pasta do sistema   | Onde guardar código, amigos e partida                      |
| `CHESS_THREADS`     | metade dos núcleos | Threads do Stockfish                                       |
| `CHESS_HASH_MB`     | `256`              | Memória (MB) do Stockfish                                  |
| `CHESS_MAX_DEPTH`   | `22`               | Profundidade máxima de análise                             |
| `CHESS_SEM_NAVEGADOR` | (vazio)          | `1` para não abrir o navegador ao iniciar                  |
| `STOCKFISH_PATH`    | automático         | Caminho de um Stockfish já instalado                       |
| `CLOUDFLARED_PATH`  | automático         | Caminho de um cloudflared já instalado                     |

## Como a análise funciona

Para cada posição, o Stockfish calcula uma avaliação até a profundidade escolhida. Ela vira
**chance de vitória** (0–100%), e cada lance é medido pelo quanto de chance de vitória perdeu:

| Símbolo | Classe      | Chance de vitória perdida             |
|---------|-------------|---------------------------------------|
| `[]`    | forçado     | era o único lance legal               |
| `**`    | melhor      | o lance do Stockfish (ou < 0,5%)      |
| `!`     | excelente   | < 2%                                  |
| `ok`    | bom         | < 5%                                  |
| `?!`    | imprecisão  | 5–10%                                 |
| `?`     | erro        | 10–15% (ou permitir/perder um mate)   |
| `??`    | capivarada  | 15% ou mais                           |

As fórmulas de chance de vitória e de precisão são as que o
[Lichess publica](https://lichess.org/page/accuracy).

## Estrutura

```
server/app.py        API (FastAPI): regras, motor, fila de análises, rotas da rede
server/analysis.py   análise da partida e classificação dos lances
server/rede.py       túnel, código de amigo, presença, convites, partidas online
server/baixar.py     download do Stockfish e do cloudflared (Linux, Windows, macOS)
server/config.py     configuração e caminhos
web/                 interface (HTML + CSS + JS puro, sem dependências)
iniciar.sh / .bat    iniciam o programa
```

## Licença

MIT. Use, modifique e distribua à vontade. O Stockfish (GPLv3) e o cloudflared (Apache 2.0)
são baixados dos sites oficiais na primeira execução e não fazem parte deste repositório.
