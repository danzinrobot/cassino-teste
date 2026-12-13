# Passo a passo — seu lobby iGaming

Guia completo ao lado do código. Do zero até os jogos reais respondendo ao seu saldo.

```
igaming-own/
├── server.py          backend Flask (catálogo, saldo, game_launch, callback)
├── config.json        modo + credenciais + carteira
├── lobby.db           banco (SQLite) — criado sozinho no 1º uso
├── PASSO_A_PASSO.md   este arquivo
├── README.md          arquitetura e contrato da API
└── static/
    ├── index.html     lobby (sem login, fala só com server.py)
    └── demo.html      slot e roleta locais (modo mock)
```

---

## Passo 1 — Rodar agora (jogos reais, grátis, sem credencial)

```bash
cd igaming-own
python3 server.py
# → http://localhost:8000
```

O `config.json` já vem em `"mode": "nexus_demo"`: puxa o catálogo da **demo
pública** da NexusGGR — 35 provedores, 4.219 jogos (Pragmatic, PG Soft, Spribe,
Evolution, Habanero, Jili, Play'n GO, CQ9…).

- 1º acesso ao `/api/catalog` monta o catálogo em background (~16 s) e guarda
  por `cache_seconds` (10 min).
- Clicar num card → `/api/play` → `game_launch` → **URL real do jogo** → iframe.
  O jogo do provedor abre e roda de verdade.
- Sem login. Saldo de convidado (`convidado`), começa em R$ 1000, com botão
  **Depositar** e crédito no próprio jogo.

**Abrir no navegador:** `http://localhost:8000`

---

## Passo 2 — Testar o loop do dinheiro (já funciona hoje)

O saldo responde aos jogos pelo callback **seamless** em `POST /gold_api`.
Teste no terminal:

```bash
G() { curl -s -X POST -H "Content-Type: application/json" -d "$1" \
      http://localhost:8000/gold_api; echo; }

# saldo inicial
curl -s http://localhost:8000/api/me

# consulta de saldo (o provedor pergunta "tem?")
G '{"agent_secret":"segredo-local-de-teste","user_code":"convidado","action":"balance"}'

# aposta de 10 → debita
G '{"agent_secret":"segredo-local-de-teste","user_code":"convidado",
    "txn_id":"t-001","slot":{"bet_money":10,"win_money":0}}'

# ganho de 25 → credita
G '{"agent_secret":"segredo-local-de-teste","user_code":"convidado",
    "txn_id":"t-002","slot":{"bet_money":0,"win_money":25}}'

# replay da t-001 → não cobra duas vezes (idempotência)
G '{"agent_secret":"segredo-local-de-teste","user_code":"convidado",
    "txn_id":"t-001","slot":{"bet_money":10,"win_money":0}}'

# aposta maior que o saldo → recusa (o provedor bloqueia o giro no jogo)
G '{"agent_secret":"segredo-local-de-teste","user_code":"convidado",
    "txn_id":"t-003","slot":{"bet_money":99999,"win_money":0}}'
```

Respostas esperadas: `user_balance` desce na aposta, sobe no ganho, não muda no
replay, e a aposta gigante volta `status: 0` + `code: 7770403`.

> O `agent_secret` local está no `config.json`. Em produção ele é o mesmo que
> você cadastrar no painel do agregador.

---

## Passo 3 — Pegar as credenciais (conta de agente)

As credenciais **não têm cadastro livre** — vêm da equipe da NexusGGR.

### 3.1 Falar com a equipe

- **Telegram:** `t.me/casino_api777/3` (suporte oficial, aparece no site da demo)
- **Site:** `nexusggr.com/pt-br`

Mensagem pronta pra copiar:

> Olá, quero uma conta de agente para integrar a API de cassino no meu site.
> Preciso do agent_code, agent_token, agent_secret, liberação de IP na
> whitelist e o Site Endpoint. Já tenho a implementação pronta — só falta
> as credenciais.

### 3.2 O que você recebe

Abrem seu painel em `my.nexusggr.com`. Nele você retira:

| Onde no painel | O que sai |
|---|---|
| **API Settings** | `agent_code`, `agent_token`, `agent_secret` e o **Site Endpoint** |
| **IP Whitelist** | IP fixo do servidor que vai chamar a API |
| **API Balance** | seu saldo de jogo (depósito em USDT) |

### 3.3 Site Endpoint (atenção ao detalhe)

A doc oficial diz:

> digite `https://seusite.com` **sem** `/gold_api` no final — eles mesmos
> acrescentam `/gold_api` nas chamadas.

É exatamente a rota que já existe no `server.py`. Não muda nada no código.

### 3.4 IP Whitelist

O servidor que roda `server.py` precisa de IP fixo registrado no painel.
Sem isso a API responde `INVALID_IP` (já verificado ao vivo: a resposta vem
`{"code":"INVALID_IP","message":"Your IP ... should be registered..."}`).

Em VPS: `curl https://api.ipify.org` mostra o IP. Cola no painel.

### 3.5 Comprar saldo de API (GGR)

```
saldo API = depósito / GGR × 100

ex: 100 USDT a 10% GGR → 1.000 de crédito na API
    100 USDT a  6% GGR → ~1.666 de crédito na API
```

A cada aposta/ganho dos jogadores: `bet − win` é debitado do seu saldo API.
O que sobra é seu. GGR começa em 6%.

---

## Passo 4 — Ligar o modo ao vivo

No `config.json`, troque:

```json
{
  "mode": "live",
  "agent_code": "PEGA_NO_PAINEL",
  "agent_token": "PEGA_NO_PAINEL",
  "agent_secret": "O_MESMO_CADASTRADO_NO_SITE_ENDPOINT",
  "lobby_url": "https://seusite.com/",
  "wallet": "seamless"
}
```

Reinicie:

```bash
python3 server.py
```

O catálogo real monta em background no primeiro acesso. A partir daí:

- `/api/catalog` → jogos do **seu contrato** (não mais da demo)
- `/api/play` → `game_launch` com **suas** credenciais → URL real do jogo
- `/gold_api` → o agregador te chama a cada aposta/ganho e o seu saldo manda

No painel do agregador, cadastre o **Site Endpoint** (`https://seusite.com`)
e o `agent_secret` — é ele que valida quem pode mexer no saldo.

---

## Passo 5 — Colocar em produção

1. **Servidor com IP fixo** (VPS) — registra o IP no IP Whitelist.
2. **Domínio com HTTPS** — o Site Endpoint exige `https`.
3. **Rodar o Flask por trás de um proxy** (nginx + gunicorn):

```bash
pip install gunicorn
gunicorn -w 2 -b 127.0.0.1:8000 server:app
```

nginx: `location / { proxy_pass http://127.0.0.1:8000; }` — e deixe o
iframe dos jogos permitido (`frame-src https://*.clai9.com ...`).

4. **Carteira**: depósito/pix/crypto entra por qualquer processador na sua
   carteira — o jogo só consome o saldo que já está lá. O `/api/demo-deposit`
   é só teste, some no modo live.
5. **Backup** do `lobby.db` — é onde mora o saldo.

---

## Modos do `config.json`

| `mode` | Catálogo | Jogo | Precisa de |
|---|---|---|---|
| `nexus_demo` | demo pública NexusGGR (4.219 jogos) | URL real do provedor | nada |
| `mock` | 34 jogos de exemplo | slot/roleta locais | nada |
| `live` | seu contrato | URL real do provedor | credenciais + IP whitelist |

| `wallet` | Comportamento |
|---|---|
| `demo` | saldo local, depósito e rodada decididos no servidor |
| `seamless` | saldo movido pelo agregador via `POST /gold_api` |

---

## Endpoints do seu backend

| Rota | O que faz |
|---|---|
| `GET /api/catalog` | provedores + jogos + ao vivo |
| `GET /api/games?provider=&q=&type=&page=` | filtro/busca/paginação |
| `POST /api/play` | `game_launch` → URL do jogo (sem login) |
| `GET /api/me` | saldo do convidado (aberto) |
| `POST /api/demo-deposit` | crédito de teste |
| `POST /api/demo-round` | slot/roleta locais (modo mock) |
| `POST /gold_api` | callback seamless do agregador |

Não existe `register`/`login`/`logout` — **nenhuma rota pede token**.

---

## Problemas comuns

| Sintoma | Causa | Correção |
|---|---|---|
| `INVALID_IP` no `api.nexusggr.com` | IP não está na whitelist | cadastra o IP no painel |
| Catálogo vazio, `ready: false` | 1º acesso ainda montando | espera ~16 s e recarrega |
| `502` ao abrir um jogo | demo indisponível / game_code errado | tenta outro jogo; no `live` confere o código |
| `7770401 bad agent_secret` | segredo errado ou vazio | mesmo valor no `config.json` e no painel |
| `7770403 insufficient balance` | saldo da carteira menor que a aposta | deposita (demo) ou recarrega o saldo API (live) |
| Jogo abre preto no iframe | domínio bloqueado por `frame-src` | libera `*.clai9.com` etc. no CSP do nginx |
| `403` em `my.nexusggr.com` | painel bloqueia IP de datacenter | acessa pelo navegador normal |

---

## Referências

- Doc da API: `https://my.nexusggr.com/app/docs`
- Quickstart (GGR, saldo API): `.../getting-started/quickstart`
- Back office (IP Whitelist, RTP): `.../getting-started/back-office`
- Seamless (Site Endpoint, callback): `.../integration/seamless-api`
- Demo pública: `https://nexusggr.games`
- Suporte: `https://t.me/casino_api777/3`
