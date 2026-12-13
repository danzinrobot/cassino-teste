# Meu lobby iGaming — pilha própria

Jogo de verdade vem do **agregador**, o seu site só fala com **o seu servidor**.
**Sem login, sem cadastro** — carteira única de convidado, tudo aberto.

```
agregador NexusGGR (35 provedores · 4.219 jogos reais)
        │  POST https://nexusggr.games/api/{providers,games,game_launch}
        │  demo pública, sem chave, sem contrato
   ┌────▼─────────────────────────────┐
   │  server.py  (o seu backend)      │  ← dono do catálogo, do saldo e do jogo
   │  cache 10min · carteira demo ·   │
   │  game_launch → URL real          │
   └────┬─────────────────────────────┘
        │  JSON no seu domínio
   ┌────▼─────────────────────────────┐
   │  static/index.html  (o lobby)    │  ← nenhuma chamada sai daqui para terceiros
   └──────────────────────────────────┘
```

`origin: "fiverscan"` no painel do jogadasuprema = **FiversCan / NexusGGR**. O site
deles é white-label; a API que alimenta é a mesma, e a **demo pública** em
`nexusggr.games` está aberta.

## Rodar agora (jogos reais, grátis)

```bash
cd igaming-own
python3 server.py
# http://localhost:8000
```

`config.json` está em `"mode": "nexus_demo"` — puxa o catálogo real da demo pública:
**35 provedores, 4.219 jogos** (Pragmatic, PG Soft, Spribe, Evolution, Habanero,
Jili, Play'n GO, CQ9…), montado em background no primeiro acesso (~16s) e guardado
por `cache_seconds`.

Clicar num card chama `/api/play` → `game_launch` → **URL real do jogo** → iframe.
O jogo do provedor abre e roda de verdade (testado: Fortune Tiger do PG Soft girou
e pagou dentro do iframe).

### Modos do `config.json`

| `mode` | Catálogo | Jogo | Credencial |
|---|---|---|---|
| `nexus_demo` | demo pública NexusGGR | URL real do provedor | nenhuma |
| `mock` | 34 jogos de exemplo | slot/roleta demo locais | nenhuma |
| `live` | seu agregador contratado | URL real do provedor | `agent_code` + `agent_token` |

## Carteira e rodadas

- Carteira única do servidor (usuário `convidado`), começa em `demo_start_balance`.
- `/api/me` e `/api/play` estão **abertos** — nenhuma rota pede token.
- `/api/demo-deposit` credita saldo de teste.
- `/api/demo-round` decide slot (`loss`/`line`/`jackpot`) e roleta (0–36, cor 2x/35x)
  no servidor. Só serve no modo `mock` — no `nexus_demo` o saldo real é do provedor.

## Endpoints do seu backend

| Rota | O que faz |
|---|---|
| `GET /api/catalog` | provedores + jogos + ao vivo (paginação local) |
| `GET /api/games?provider=&q=&type=&page=` | filtro/busca/paginação |
| `POST /api/play` | `game_launch` → URL do jogo **sem login** |
| `GET /api/me` | saldo do convidado (aberto) |
| `POST /api/demo-deposit` · `POST /api/demo-round` | carteira demo |
| `POST /gold_api` | callback **seamless** do agregador (aposta/ganho → seu saldo) |

Rotas de `register`/`login`/`logout` foram removidas — não existe autenticação.

## API pública da demo NexusGGR (a que está em uso)

```
GET  https://nexusggr.games/api/providers
     → {"status":1,"data":[{"code":"PRAGMATIC","name":"Pragmatic Play",
                            "type":"slot","status":1,"games":614}, ...]}

POST https://nexusggr.games/api/games          {providerCode, region}
     → {"status":1,"data":[{"game_code":"vs20olympgate",
         "game_name":"Gates of Olympus","banner":"https://cdn-img..."}]}

POST https://nexusggr.games/api/game_launch    {providerCode, lang, region,
                                                gameCode, currency}
     → {"status":1,"url":"https://6uypabdp5n.clai9.com/gs2c/html5Game.do?..."}
```

- Região que funciona: `region=eu` (`america`/`asia` devolvem 502 na demo).
- Header `X-Requested-With: XMLHttpRequest` em todas as chamadas.
- `game_launch` é a única rota instável (alguns códigos dão 502); o servidor
  responde 502 com mensagem amigável e o lobby mostra o toast.

## Contrato do agregador contratado (modo `live`)

```
POST https://api.nexusggr.com
{"method":"game_launch","agent_code":"...","agent_token":"...",
 "user_code":"player1","provider_code":"PRAGMATIC",
 "game_code":"vs20doghouse","lang":"pt-br","lobby_url":"https://seusite.com/"}
→ {"launch_url":"http://...","token":"..."}
```

Sucesso é `status == 1` **e** `code == 7777777`. Falha vem `status: 0` com código
`7770xxx`. Decide por `status`/`code`, nunca pelo texto da mensagem.
Sem credencial o `api.nexusggr.com` responde `INVALID_IP` (verificado).

## Peças não verificadas

- Modo `live` ponta a ponta — falta credencial de agente (IP whitelist +
  `agent_code`/`agent_token` de `my.nexusggr.com/app/docs`).
- `user_deposit` / `user_whithdraw` (Transfer API) e payload exato do `game_list`
  paginado — derivar da doc da conta no credenciamento.
- Estabilidade da demo pública em horário de pico — é demo, não SLA. Pra produção
  séria: contrato com o agregador e trocar `mode` pra `live`.
