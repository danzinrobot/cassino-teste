#!/usr/bin/env python3
# language: Python 3.11+ / Flask, file: server.py, target: backend proprio do lobby iGaming
# *o catalogo vem do agregador (NexusGGR/FiversCan) pela SUA credencial — a chave nunca sai do servidor*
# *modo "mock" roda sem contrato, com o mesmo formato de resposta do modo "live"*
import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time

import requests
from flask import Flask, g, jsonify, request, send_from_directory

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
DB_PATH = os.path.join(BASE_DIR, "lobby.db")
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")

with open(CONFIG_PATH, encoding="utf-8") as fh:
    CFG = json.load(fh)

PAGE_SIZE = int(CFG.get("page_size", 60))
MODE = str(CFG.get("mode", "mock")).lower()
WALLET = str(CFG.get("wallet", "demo")).lower()

# modo "nexus_demo": API publica e gratuita da demo da NexusGGR — sem chave, sem cadastro
ND_BASE = str(CFG.get("nexus_base", "https://nexusggr.games")).rstrip("/")
ND_REGION = str(CFG.get("nexus_region", "eu"))
ND_LANG = str(CFG.get("nexus_lang", "pt"))
ND_CURRENCY = str(CFG.get("nexus_currency", "USD"))

app = Flask(__name__, static_folder=None)


# ---------------------------------------------------------------- database
def db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    with db() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                pass_hash TEXT NOT NULL,
                salt TEXT NOT NULL,
                balance REAL NOT NULL DEFAULT 0,
                token TEXT UNIQUE NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS txns (
                txn_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                kind TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE INDEX IF NOT EXISTS idx_users_token ON users(token);
            """
        )


def hash_password(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000).hex()


def public_user(row):
    return {"username": row["username"], "balance": round(float(row["balance"]), 2)}


_guest_cache = None


def ensure_guest():
    """Modo demo: conta 'convidado' compartilhada, criada sozinha. Ninguém precisa logar."""
    global _guest_cache
    if _guest_cache:
        with db() as c:
            row = c.execute("SELECT * FROM users WHERE id = ?", (_guest_cache,)).fetchone()
        if row:
            return row
    with db() as c:
        c.execute(
            "INSERT OR IGNORE INTO users (username, pass_hash, salt, balance, token) "
            "VALUES (?,?,?,?,?)",
            ("convidado", hash_password(secrets.token_hex(16), "guest"),
             "guest", float(CFG.get("demo_start_balance", 1000)), secrets.token_hex(32)),
        )
        row = c.execute("SELECT * FROM users WHERE username = 'convidado'").fetchone()
    _guest_cache = row["id"]
    return row


def current_user():
    """Sem autenticação nenhuma: uma carteira demo única, sempre disponível."""
    return ensure_guest()


def require_user():
    return current_user(), None


# ---------------------------------------------------------------- upstream
class UpstreamError(Exception):
    def __init__(self, code, msg):
        super().__init__(f"{code}: {msg}")
        self.code = code
        self.msg = msg


def fc_call(method, **extra):
    """POST unico no agregador. Checa status/code — nunca a mensagem."""
    body = {
        "method": method,
        "agent_code": CFG.get("agent_code", ""),
        "agent_token": CFG.get("agent_token", ""),
    }
    body.update(extra)
    try:
        resp = requests.post(
            CFG.get("api_server", "https://api.nexusggr.com"),
            json=body,
            timeout=25,
            headers={"Content-Type": "application/json"},
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:  # rede / JSON quebrado
        raise UpstreamError(0, f"Falha de rede no agregador: {exc}") from exc

    if data.get("status") != 1:
        raise UpstreamError(data.get("code", 0), data.get("msg", "erro sem mensagem"))
    return data


# ------------------------------------------------- nexus demo (gratuita, sem chave)
def nd_get(path, timeout=30):
    try:
        resp = requests.get(ND_BASE + path, timeout=timeout,
                            headers={"X-Requested-With": "XMLHttpRequest"})
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        raise UpstreamError(0, f"Demo NexusGGR indisponível: {exc}") from exc
    if not data.get("status"):
        raise UpstreamError(0, data.get("msg") or "resposta negada")
    return data


def nd_post(path, form, timeout=30):
    try:
        resp = requests.post(ND_BASE + path, data=form, timeout=timeout,
                             headers={"X-Requested-With": "XMLHttpRequest"})
        if resp.status_code >= 400:
            raise UpstreamError(resp.status_code, "a demo não abriu esse jogo agora")
        data = resp.json()
    except UpstreamError:
        raise
    except Exception as exc:
        raise UpstreamError(0, f"Demo NexusGGR indisponível: {exc}") from exc
    if not data.get("status"):
        raise UpstreamError(0, data.get("msg") or "a demo recusou a chamada")
    return data


def build_nexus_catalog():
    """provider_list + game_list da demo publica. 35 provedores, ~4.2k jogos."""
    global _builder_running
    try:
        providers_raw = nd_get("/api/providers").get("data", [])
        providers, games = [], []
        for i, p in enumerate(providers_raw, start=1):
            code = p.get("code", "")
            ptype = p.get("type", "slot")
            providers.append({"id": i, "code": code, "name": p.get("name", code),
                              "type": ptype, "status": p.get("status", 1)})
            if p.get("status") != 1 or not p.get("games"):
                continue  # sportsbook e loteria nao tem lista de jogos
            time.sleep(0.15)
            try:
                payload = nd_post("/api/games", {"providerCode": code, "region": ND_REGION})
            except UpstreamError:
                continue
            for g in payload.get("data", []):
                if g.get("status") != 1:
                    continue
                banners = g.get("banners") or {}
                games.append(
                    {
                        "id": i * 100000 + int(g.get("id") or 0),
                        "game_code": g.get("game_code", ""),
                        "game_name": g.get("game_name", ""),
                        "game_type": ptype,
                        "banner": banners.get("portrait") or g.get("banner", ""),
                        "banner_landscape": banners.get("landscape", ""),
                        "status": 1,
                        "provider": {"id": i, "code": code, "name": providers[-1]["name"],
                                     "type": ptype},
                    }
                )
        with _catalog_lock:
            _catalog.update(providers=providers, games=games,
                            built_at=time.time(), ready=True, error=None)
    except UpstreamError as exc:
        with _catalog_lock:
            _catalog.update(ready=False, error=f"{exc.code} {exc.msg}")
    finally:
        _builder_running = False


# ---------------------------------------------------------------- mock catalog
MOCK_PROVIDERS = [
    ("PRAGMATIC", "Pragmatic Play", "slot"),
    ("PGSOFT", "PG Soft", "slot"),
    ("SPRIBE", "SPRIBE", "MN"),
    ("HABANERO", "Habanero", "slot"),
    ("CQ9", "CQ9", "slot"),
    ("EVOLUTION", "Evolution", "live"),
    ("EVOLIVE", "Ezugi", "live"),
    ("JILI", "JILI", "slot"),
]

MOCK_GAMES = {
    "PRAGMATIC": ["vs20olympgate", "vs20fruitsw", "vs25goldparty", "vs20doghouse", "vs15godsofwar"],
    "PGSOFT": ["fortune-tiger", "fortune-mouse", "dragon-tiger-luck", "candy-bonanza", "wild-bandito"],
    "SPRIBE": ["aviator", "mines", "plinko", "crash", "rocket"],
    "HABANERO": ["hot-hot-fruit", "koi-gate", "wild-wild-chance", "fa-cai-shen"],
    "CQ9": ["thunder-gods", "hot-spin", "wheel-money", "dragon-queen"],
    "EVOLUTION": ["auto-roulette", "lightning-roulette", "speed-baccarat", "infinite-blackjack"],
    "EVOLIVE": ["auto-mega-roulette", "vip-baccarat", "casino-holdem"],
    "JILI": ["super-ace", "golden-empire", "money-coming", "boxing-king"],
}

MOCK_NAMES = {
    "fortune-tiger": "Fortune Tiger", "fortune-mouse": "Fortune Mouse",
    "dragon-tiger-luck": "Dragon Tiger Luck", "candy-bonanza": "Candy Bonanza",
    "wild-bandito": "Wild Bandito", "aviator": "Aviator", "mines": "Mines",
    "plinko": "Plinko", "crash": "Crash", "rocket": "Rocket",
    "vs20olympgate": "Gates of Olympus", "vs20fruitsw": "Sweet Bonanza",
    "vs25goldparty": "Gold Party", "vs20doghouse": "The Dog House",
    "vs15godsofwar": "War of Gods", "hot-hot-fruit": "Hot Hot Fruit",
    "koi-gate": "Koi Gate", "wild-wild-chance": "Wild Wild Chance",
    "fa-cai-shen": "Fa Cai Shen", "thunder-gods": "Thunder Gods",
    "hot-spin": "Hot Spin", "wheel-money": "Wheel Money", "dragon-queen": "Dragon Queen",
    "auto-roulette": "Auto Roulette", "lightning-roulette": "Lightning Roulette",
    "speed-baccarat": "Speed Baccarat", "infinite-blackjack": "Infinite Blackjack",
    "auto-mega-roulette": "Auto Mega Roulette", "vip-baccarat": "VIP Baccarat",
    "casino-holdem": "Casino Hold'em", "super-ace": "Super Ace",
    "golden-empire": "Golden Empire", "money-coming": "Money Coming",
    "boxing-king": "Boxing King",
}


def mock_banner(code, provider):
    return f"/banner/{provider}/{code}.svg"


def build_mock_catalog():
    providers, games = [], []
    for i, (code, name, ptype) in enumerate(MOCK_PROVIDERS, start=1):
        providers.append({"id": i, "code": code, "name": name, "type": ptype, "status": 1})
        for j, gcode in enumerate(MOCK_GAMES.get(code, []), start=1):
            gname = MOCK_NAMES.get(gcode, gcode.replace("-", " ").title())
            games.append(
                {
                    "id": i * 1000 + j,
                    "game_code": gcode,
                    "game_name": gname,
                    "game_type": ptype,
                    "banner": mock_banner(gcode, code),
                    "status": 1,
                    "provider": {"id": i, "code": code, "name": name, "type": ptype},
                }
            )
    return providers, games


# ---------------------------------------------------------------- live catalog
_catalog = {"providers": [], "games": [], "built_at": 0.0, "ready": False, "error": None}
_catalog_lock = threading.Lock()
_builder_running = False


def build_live_catalog():
    """provider_list + game_list por provedor. Rate limit do agregador: 1 chamada por segundo."""
    global _builder_running
    try:
        providers_raw = fc_call("provider_list").get("providers", [])
        providers, games = [], []
        for i, p in enumerate(providers_raw, start=1):
            code = p.get("code", "")
            providers.append(
                {"id": i, "code": code, "name": p.get("name", code),
                 "type": p.get("type", "slot"), "status": p.get("status", 1)}
            )
            if p.get("status") != 1:
                continue
            time.sleep(1.05)  # janela de 1s entre chamadas de game_list
            try:
                payload = fc_call("game_list", provider_code=code)
            except UpstreamError:
                continue  # provedor sem catalogo acessivel — segue o resto
            for j, g in enumerate(payload.get("games", []), start=1):
                if g.get("status") != 1:
                    continue
                name = g.get("game_name", "")
                if isinstance(name, dict):  # game_list_v2 devolve por idioma
                    name = name.get("en") or next(iter(name.values()), "")
                banners = g.get("banners") or {}
                games.append(
                    {
                        "id": int(g.get("id") or (i * 1000 + j)),
                        "game_code": g.get("game_code", ""),
                        "game_name": name,
                        "game_type": providers[-1]["type"],
                        "banner": banners.get("portrait") or g.get("banner", ""),
                        "banner_landscape": banners.get("landscape", ""),
                        "status": g.get("status", 1),
                        "provider": {"id": i, "code": code,
                                     "name": providers[-1]["name"], "type": providers[-1]["type"]},
                    }
                )
        with _catalog_lock:
            _catalog.update(providers=providers, games=games,
                            built_at=time.time(), ready=True, error=None)
    except UpstreamError as exc:
        with _catalog_lock:
            _catalog.update(ready=False, error=f"{exc.code} {exc.msg}")
    finally:
        _builder_running = False


def ensure_catalog():
    """Catalogo em cache; reconstrói em thread de fundo quando expira."""
    global _builder_running
    if MODE not in ("live", "nexus_demo"):
        return
    stale = time.time() - _catalog["built_at"] > float(CFG.get("cache_seconds", 600))
    if (_catalog["ready"] or _catalog["error"]) and not stale:
        return
    with _catalog_lock:
        if _builder_running:
            return
        _builder_running = True
    target = build_live_catalog if MODE == "live" else build_nexus_catalog
    threading.Thread(target=target, daemon=True).start()


def catalog_data():
    if MODE in ("live", "nexus_demo"):
        ensure_catalog()
        providers, games = _catalog["providers"], _catalog["games"]
        ready, error = _catalog["ready"], _catalog["error"]
    else:
        providers, games = build_mock_catalog()
        ready, error = True, None
    return providers, games, ready, error


def to_wire(g):
    """Game -> payload do lobby (mesmo shape do frontend)."""
    prov = g["provider"]
    return {
        "id": g["id"],
        "game_name": g["game_name"],
        "game_code": g["game_code"],
        "game_type": g["game_type"],
        "banner_url": g["banner"],
        "provider_id": prov["id"],
        "game_provider": {
            "provider_name": prov["name"],
            "provider_code": prov["code"],
            "provider_type": prov["type"],
        },
    }


def paginate(items, page):
    page = max(1, int(page or 1))
    total = len(items)
    last = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    start = (page - 1) * PAGE_SIZE
    return {
        "data": [to_wire(x) for x in items[start:start + PAGE_SIZE]],
        "current_page": page,
        "last_page": last,
        "total": total,
    }


# ---------------------------------------------------------------- routes: static
@app.get("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


@app.get("/demo.html")
def demo_page():
    return send_from_directory(STATIC_DIR, "demo.html")


@app.get("/banner/<provider>/<code>.svg")
def banner(provider, code):
    clean = code.replace("-", "").replace("_", "")
    if not provider.isalnum() or not clean.isalnum():
        return ("", 404)
    hues = {"PRAGMATIC": 28, "PGSOFT": 150, "SPRIBE": 12, "HABANERO": 45,
            "CQ9": 330, "EVOLUTION": 265, "EVOLIVE": 210, "JILI": 190}
    hue = hues.get(provider, 210)
    label = (MOCK_NAMES.get(code) or code.replace("-", " ").title())[:18].upper()
    initials = " ".join(w[0] for w in label.split()[:2])
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="600" height="800" viewBox="0 0 600 800">
<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
<stop offset="0" stop-color="hsl({hue},62%,34%)"/><stop offset="1" stop-color="hsl({hue},70%,14%)"/>
</linearGradient></defs>
<rect width="600" height="800" fill="url(#g)"/>
<circle cx="300" cy="300" r="150" fill="none" stroke="hsla({hue},80%,70%,.35)" stroke-width="14"/>
<text x="300" y="330" font-family="Arial,Helvetica,sans-serif" font-size="96" font-weight="700"
 fill="rgba(255,255,255,.92)" text-anchor="middle">{initials}</text>
<text x="300" y="700" font-family="Arial,Helvetica,sans-serif" font-size="40" font-weight="700"
 fill="rgba(255,255,255,.85)" text-anchor="middle">{label}</text>
<text x="300" y="750" font-family="Arial,Helvetica,sans-serif" font-size="26"
 fill="rgba(255,255,255,.55)" text-anchor="middle">{provider}</text>
</svg>"""
    return svg, 200, {"Content-Type": "image/svg+xml", "Cache-Control": "public, max-age=86400"}


# ---------------------------------------------------------------- routes: catalog
@app.get("/api/catalog")
def api_catalog():
    providers, games, ready, error = catalog_data()
    live = [g for g in games if g["game_type"] == "live"]
    page = request.args.get("page", 1)
    return jsonify(
        {
            "ready": ready,
            "error": error,
            "providers": [
                {"id": p["id"], "provider_name": p["name"], "provider_code": p["code"],
                 "provider_type": p["type"]}
                for p in providers
            ],
            "games": paginate(games, page),
            "live_games": paginate(live, page),
            "favorites_games": [],
        }
    )


@app.get("/api/games")
def api_games():
    _, games, _, _ = catalog_data()
    provider = (request.args.get("provider") or "").strip().upper()
    q = (request.args.get("q") or "").strip().lower()
    gtype = (request.args.get("type") or "").strip().lower()
    page = request.args.get("page", 1)

    out = games
    if provider:
        out = [g for g in out if g["provider"]["code"] == provider]
    if gtype:
        out = [g for g in out if g["game_type"] == gtype]
    if q:
        out = [g for g in out if q in g["game_name"].lower() or q in g["game_code"].lower()]
    return jsonify(paginate(out, page))


# ---------------------------------------------------------------- routes: sessão
@app.get("/api/me")
def api_me():
    """Sem login: devolve a carteira demo única do servidor."""
    return jsonify({"status": 1, "user": public_user(current_user())})


# ---------------------------------------------------------------- routes: wallet
@app.post("/api/demo-deposit")
def api_demo_deposit():
    user, err = require_user()
    if err:
        return err
    if WALLET != "demo":
        return jsonify({"status": 0, "message": "Depósito demo desativado no modo live."}), 400
    amount = round(float((request.get_json(silent=True) or {}).get("amount", 0)), 2)
    if amount <= 0 or amount > 10000:
        return jsonify({"status": 0, "message": "Valor entre 0.01 e 10000."}), 400
    with db() as c:
        c.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (amount, user["id"]))
        row = c.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
    return jsonify({"status": 1, "user": public_user(row)})


RED_NUMBERS = {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}


@app.post("/api/demo-round")
def api_demo_round():
    """
    Carteira demo: o servidor decide o resultado e o saldo — o front só anima o que veio.
      kind=slot     -> loss (60%) | line x1.5 (30%) | jackpot x5 (10%)   RTP 95%
      kind=roulette -> roleta real 0-36, aposta em cor: verde x35, cor x2
    """
    user, err = require_user()
    if err:
        return err
    if WALLET != "demo":
        return jsonify({"status": 0, "message": "Só no modo demo."}), 400

    data = request.get_json(silent=True) or {}
    bet = round(float(data.get("bet", 0)), 2)
    kind = str(data.get("kind", "slot")).lower()
    pick = str(data.get("pick", "")).lower()
    if bet <= 0 or bet > 1_000_000:
        return jsonify({"status": 0, "message": "Aposta inválida."}), 400

    with db() as c:
        row = c.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
        if float(row["balance"]) < bet:
            return jsonify({"status": 0, "message": "Saldo insuficiente."}), 400

        if kind == "roulette":
            roll = secrets.randbelow(37)
            if pick == "green" and roll == 0:
                win = round(bet * 35, 2)
            elif pick == "red" and roll in RED_NUMBERS:
                win = round(bet * 2, 2)
            elif pick == "black" and roll and roll not in RED_NUMBERS:
                win = round(bet * 2, 2)
            else:
                win = 0.0
            outcome = roll
        else:
            roll = None
            r = secrets.randbelow(100)
            if r < 10:
                outcome, win = "jackpot", round(bet * 5, 2)
            elif r < 40:
                outcome, win = "line", round(bet * 1.5, 2)
            else:
                outcome, win = "loss", 0.0

        new_balance = round(float(row["balance"]) - bet + win, 2)
        c.execute("UPDATE users SET balance = ? WHERE id = ?", (new_balance, user["id"]))
        row = c.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()

    return jsonify({"status": 1, "win": win, "outcome": outcome, "roll": roll,
                    "bet": bet, "user": public_user(row)})


@app.post("/gold_api")
def gold_api():
    """Callback seamless: o agregador avisa aposta/ganho aqui e recebe o saldo novo.

    Contrato:
      {agent_secret, user_code, txn_id, action?, slot:{bet_money, win_money}}
      action "balance" → só consulta, não movimenta.
      aposta maior que o saldo → status 0 (o provedor recusa o giro no jogo).
    """
    data = request.get_json(silent=True) or {}
    secret = CFG.get("agent_secret", "")
    if not secret or data.get("agent_secret") != secret:
        return jsonify({"status": 0, "code": 7770401, "msg": "bad agent_secret"}), 401

    user_code = str(data.get("user_code", ""))
    action = str(data.get("action", "")).strip().lower()
    slot = data.get("slot") or data.get("sport") or {}
    txn_id = str(data.get("txn_id") or "")
    bet = float(slot.get("bet_money", 0) or 0)
    win = float(slot.get("win_money", 0) or 0)
    amount = win - bet

    with db() as c:
        row = c.execute("SELECT * FROM users WHERE username = ?", (user_code,)).fetchone()
        if not row:
            return jsonify({"status": 0, "code": 7770402, "msg": "user not found"}), 404
        balance = round(float(row["balance"]), 2)

        if action == "balance" or not (bet or win):
            return jsonify({"status": 1, "user_balance": balance})

        if amount < 0 and balance < -amount:
            # sem saldo: o provedor bloqueia a aposta dentro do jogo
            return jsonify({"status": 0, "code": 7770403,
                            "msg": "insufficient balance", "user_balance": balance}), 402

        if txn_id:
            seen = c.execute("SELECT 1 FROM txns WHERE txn_id = ?", (txn_id,)).fetchone()
            if seen:  # idempotente: repost não cobra duas vezes
                return jsonify({"status": 1, "user_balance": balance})
            c.execute("INSERT INTO txns (txn_id, user_id, amount, kind) VALUES (?,?,?,?)",
                      (txn_id, row["id"], amount, "seamless"))
        new_balance = max(0.0, round(balance + amount, 2))
        c.execute("UPDATE users SET balance = ? WHERE id = ?", (new_balance, row["id"]))
    return jsonify({"status": 1, "user_balance": new_balance})


# ---------------------------------------------------------------- routes: launch
@app.post("/api/play")
def api_play():
    """Abre o jogo. No modo live: game_launch no agregador com a credencial do servidor."""
    user = current_user()
    data = request.get_json(silent=True) or {}
    provider_code = str(data.get("provider_code", "")).strip().upper()
    game_code = str(data.get("game_code", "")).strip()
    game_name = str(data.get("game_name", game_code))
    game_type = str(data.get("game_type", "slot")).strip().lower() or "slot"
    if not provider_code:
        return jsonify({"status": 0, "message": "provider_code ausente."}), 400

    if MODE == "nexus_demo":
        try:
            payload = nd_post(
                "/api/game_launch",
                {"providerCode": provider_code, "lang": ND_LANG, "region": ND_REGION,
                 "gameCode": game_code, "currency": ND_CURRENCY},
            )
        except UpstreamError as exc:
            return jsonify({"status": 0, "code": exc.code,
                            "message": "A demo não abriu esse jogo agora."}), 502
        url = str(payload.get("url", ""))
        if not url:
            return jsonify({"status": 0, "message": "A demo não devolveu URL."}), 502
        return jsonify(
            {
                "status": 1,
                "url": url,
                "game_data": {"game_name": game_name,
                              "game_provider": {"provider_name": provider_code}},
            }
        )

    if MODE == "live":
        try:
            payload = fc_call(
                "game_launch",
                user_code=CFG.get("player_code") or user["username"],
                provider_code=provider_code,
                game_code=game_code,
                lang=CFG.get("lang", "pt-br"),
                lobby_url=CFG.get("lobby_url", ""),
            )
        except UpstreamError as exc:
            return jsonify({"status": 0, "message": exc.msg, "code": exc.code}), 502
        return jsonify(
            {
                "status": 1,
                "url": payload.get("launch_url", ""),
                "game_data": {"game_name": game_name,
                              "game_provider": {"provider_name": provider_code}},
            }
        )

    if not game_code:
        return jsonify({"status": 0, "message": "game_code ausente."}), 400
    base = request.host_url.rstrip("/")
    demo_url = (f"{base}/demo.html?provider={provider_code}&game={game_code}"
                f"&type={game_type}&name={requests.utils.quote(game_name)}")
    return jsonify(
        {
            "status": 1,
            "url": demo_url,
            "game_data": {"game_name": game_name,
                          "game_provider": {"provider_name": provider_code}},
        }
    )


# ---------------------------------------------------------------- main
init_db()
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    print(f"[lobby] modo={MODE} wallet={WALLET} porta=http://localhost:{port}")
    if MODE in ("live", "nexus_demo"):
        print("[lobby] catálogo carrega em background no primeiro acesso")
    app.run(host="0.0.0.0", port=port, threaded=True)
