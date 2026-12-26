"""Royal Blackjack Casino — playable web version.

Converted from the original terminal game (print/input menus) into a Flask
website so Render/gunicorn can actually serve it: ``gunicorn app:app`` now
finds a real WSGI callable named ``app``.

Storage
-------
The terminal version rewrote its own source file to save accounts. That does
not work on Render (ephemeral filesystem, concurrent web requests), so state
now lives in a database:

* ``DATABASE_URL`` set  -> Postgres (via psycopg). Use this on Render for
  accounts/balances that survive redeploys.
* ``DATABASE_URL`` unset -> local SQLite file (``casino.db``), fine for
  local development, but data resets when Render replaces the filesystem.

Security notes
--------------
* No account password hashes are committed in this file. The legacy ADMIN /
  JamesWW2 balances are seeded (see ``default_state``) but their old
  passwords are *not* carried over, because the old hashes were in a public
  repo and the old ADMIN password was guessable from the code.
* Set ``ADMIN_PASSWORD`` in the environment to enable the ADMIN login, then
  use the admin panel to set a new password for JamesWW2.
* Set ``SECRET_KEY`` in the environment on Render so sessions survive
  restarts.
"""

import hashlib
import json
import os
import random
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import date
from functools import wraps

from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from jinja2 import DictLoader

# =====================================================
# GAME SETTINGS (preserved from the terminal version)
# =====================================================
VIP_PRICE = 45000
VIP_PURCHASE_BONUS = 10000
VIP_DAILY_BONUS = 2500
VIP_SHOP_DISCOUNT = 0.75
VIP_DAILY_REFUND_CAP = 5000
VIP_EVENT_WEEKDAY = 5  # Saturday
VIP_EVENT_MULTIPLIER = 3

POWERUPS = {
    "double_profit": {
        "name": "Double Profit",
        "description": "Doubles your next winning hand's profit.",
        "price": 2500,
        "vip_only": False,
    },
    "lucky_save": {
        "name": "Lucky Save",
        "description": "Saves you from one bust.",
        "price": 3000,
        "vip_only": False,
    },
    "dealer_freeze": {
        "name": "Dealer Freeze",
        "description": "The dealer cannot draw cards this hand.",
        "price": 4000,
        "vip_only": False,
    },
    "extra_card": {
        "name": "Extra Card",
        "description": "Gives you one extra card if it does not bust you.",
        "price": 3500,
        "vip_only": False,
    },
    "royal_double": {
        "name": "Royal Double",
        "description": "Triples your profit on your next winning hand.",
        "price": 8000,
        "vip_only": True,
    },
    "royal_freeze": {
        "name": "Royal Freeze",
        "description": "Stops the dealer from drawing for one hand.",
        "price": 7000,
        "vip_only": True,
    },
    "royal_rescue": {
        "name": "Royal Rescue",
        "description": "Saves one bust and keeps your hand in play.",
        "price": 9000,
        "vip_only": True,
    },
}

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,24}$")

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE") == "1",
)

# =====================================================
# PASSWORDS (same hash format as the terminal version)
# =====================================================

def hash_password(password):
    salt = secrets.token_hex(16)
    hashed = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt.encode(), 100000
    ).hex()
    return salt + "$" + hashed


def verify_password(password, stored):
    if not stored or "$" not in stored:
        return False
    salt, hashed = stored.split("$", 1)
    check = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt.encode(), 100000
    ).hex()
    return secrets.compare_digest(check, hashed)


def locked_password_hash():
    """A hash of a random secret nobody knows: account cannot log in."""
    return hash_password(secrets.token_hex(32))


# =====================================================
# STATE / STORAGE
# =====================================================

def default_account(username, password_hash, admin=False, **overrides):
    account = {
        "username": username,
        "password": password_hash,
        "balance": 1000,
        "admin": admin,
        "banned": False,
        "vip": False,
        "last_bonus": "",
        "last_login": "",
        "inventory": {},
        "shop_purchases": {},
        "vip_revocation_notice": "",
        "vip_mystery_date": "",
        "vip_refund_date": "",
        "vip_refund_used": False,
        "vip_purchase_date": "",
        "vip_daily_save_date": "",
        "must_reset_password": False,
        "friend_code": "",
        "friends": [],
        "friend_requests": [],
        "last_seen": 0,
    }
    account.update(overrides)
    return account


def default_state():
    """First-run state.

    Legacy balances/usernames from the terminal game are preserved, but
    legacy password hashes deliberately are not (they were public).
    Set SEED_LEGACY=0 for a completely fresh casino.
    """
    state = {"accounts": {}, "messages": [], "games": {}, "tables": {}}
    admin_password = os.environ.get("ADMIN_PASSWORD", "")
    state["accounts"]["ADMIN"] = default_account(
        "ADMIN",
        hash_password(admin_password) if admin_password else locked_password_hash(),
        admin=True,
        must_reset_password=not bool(admin_password),
    )
    if os.environ.get("SEED_LEGACY", "1") != "0":
        state["accounts"]["ADMIN"].update(
            balance=1250, vip=True,
            last_bonus="2026-12-26", last_login="2026-12-26",
            vip_purchase_date="2026-12-26",
        )
        state["accounts"]["JamesWW2"] = default_account(
            "JamesWW2",
            locked_password_hash(),
            balance=1250,
            last_bonus="2026-12-26",
            last_login="2026-12-26",
            must_reset_password=True,
        )
        state["messages"].append({
            "sender": "JamesWW2",
            "recipient": "ADMIN",
            "message": "can i have vip since im the first player?!",
            "read": False,
            "date": "2026-12-26",
        })
    return state


def normalize_state(state):
    if not isinstance(state, dict):
        state = {}
    state.setdefault("accounts", {})
    state.setdefault("messages", [])
    state.setdefault("games", {})
    state.setdefault("tables", {})
    if not isinstance(state["tables"], dict):
        state["tables"] = {}
    if not isinstance(state["accounts"], dict):
        state["accounts"] = {}
    if not isinstance(state["messages"], list):
        state["messages"] = []
    if not isinstance(state["games"], dict):
        state["games"] = {}
    if "ADMIN" not in state["accounts"]:
        admin_password = os.environ.get("ADMIN_PASSWORD", "")
        state["accounts"]["ADMIN"] = default_account(
            "ADMIN",
            hash_password(admin_password) if admin_password else locked_password_hash(),
            admin=True,
            must_reset_password=not bool(admin_password),
        )
    for username, account in state["accounts"].items():
        base = default_account(username, account.get("password", ""))
        for key, value in base.items():
            account.setdefault(key, value)
        account["username"] = username
        account["admin"] = username == "ADMIN"
        if not isinstance(account.get("inventory"), dict):
            account["inventory"] = {}
        if not isinstance(account.get("shop_purchases"), dict):
            account["shop_purchases"] = {}
        for item_id in POWERUPS:
            account["inventory"].setdefault(item_id, 0)
        for field in ("friends", "friend_requests"):
            if not isinstance(account.get(field), list):
                account[field] = []
            account[field] = [
                name for name in account[field]
                if isinstance(name, str) and name in state["accounts"]
                and name != username
            ]
    assign_friend_codes(state)
    prune_tables(state)
    return state


_STATE_LOCK = threading.RLock()


def _database_url():
    url = os.environ.get("DATABASE_URL", "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    return url


@contextmanager
def state_transaction():
    """Load state, let the caller mutate it, then save it back atomically."""
    with _STATE_LOCK:
        url = _database_url()
        if url:
            import psycopg  # only needed when Postgres is configured

            with psycopg.connect(url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "CREATE TABLE IF NOT EXISTS casino_state "
                        "(id INTEGER PRIMARY KEY, data JSONB NOT NULL)"
                    )
                    cur.execute(
                        "INSERT INTO casino_state (id, data) VALUES (1, %s::jsonb) "
                        "ON CONFLICT (id) DO NOTHING",
                        (json.dumps(default_state()),),
                    )
                    cur.execute(
                        "SELECT data FROM casino_state WHERE id = 1 FOR UPDATE"
                    )
                    row = cur.fetchone()
                    state = normalize_state(row[0] if row else default_state())
                    yield state
                    cur.execute(
                        "UPDATE casino_state SET data = %s::jsonb WHERE id = 1",
                        (json.dumps(state),),
                    )
                conn.commit()
        else:
            db_path = os.environ.get(
                "CASINO_DB",
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "casino.db"),
            )
            conn = sqlite3.connect(db_path, timeout=30)
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS casino_state "
                    "(id INTEGER PRIMARY KEY, data TEXT NOT NULL)"
                )
                conn.execute(
                    "INSERT OR IGNORE INTO casino_state (id, data) VALUES (1, ?)",
                    (json.dumps(default_state()),),
                )
                row = conn.execute(
                    "SELECT data FROM casino_state WHERE id = 1"
                ).fetchone()
                state = normalize_state(
                    json.loads(row[0]) if row else default_state()
                )
                yield state
                conn.execute(
                    "UPDATE casino_state SET data = ? WHERE id = 1",
                    (json.dumps(state),),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()


def sync_admin_password_from_env():
    """If ADMIN_PASSWORD is set, make it the ADMIN password (recovery path)."""
    admin_password = os.environ.get("ADMIN_PASSWORD", "")
    if not admin_password:
        return
    with state_transaction() as state:
        admin = state["accounts"]["ADMIN"]
        if not verify_password(admin_password, admin.get("password", "")):
            admin["password"] = hash_password(admin_password)
        admin["must_reset_password"] = False
        admin["banned"] = False


# =====================================================
# HELPERS
# =====================================================

def money(amount):
    return f"${float(amount):,.2f}"


def find_username(state, username):
    for saved in state["accounts"]:
        if saved.lower() == (username or "").lower():
            return saved
    return None


def claim_login_rewards(account):
    """Returns a list of human-readable reward messages."""
    today = str(date.today())
    if account.get("last_bonus") == today:
        return []
    messages = []
    base_bonus = 250
    account["balance"] += base_bonus
    messages.append(f"Daily login bonus received: {money(base_bonus)}!")
    if account.get("vip"):
        vip_extra = VIP_DAILY_BONUS
        loyalty = base_bonus * 0.25
        account["balance"] += vip_extra + loyalty
        messages.append(f"VIP daily bonus: {money(vip_extra)}!")
        messages.append(f"VIP loyalty bonus (25%): {money(loyalty)}!")
    account["last_bonus"] = today
    return messages


def daily_shop_items(account):
    today = str(date.today())
    seed = int(today.replace("-", ""))
    eligible = [
        item_id for item_id, item in POWERUPS.items()
        if account.get("vip") or not item.get("vip_only")
    ]
    return random.Random(seed).sample(eligible, min(3, len(eligible)))


def shop_price(account, item_id):
    price = POWERUPS[item_id]["price"]
    if account.get("vip"):
        price = round(price * (1 - VIP_SHOP_DISCOUNT), 2)
    return price


# --- Blackjack primitives (preserved rules) ---

def create_deck():
    suits = ["Hearts", "Diamonds", "Clubs", "Spades"]
    ranks = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"]
    deck = [[rank, suit] for suit in suits for rank in ranks]
    random.shuffle(deck)
    return deck


def card_value(card):
    rank = card[0]
    if rank in ("J", "Q", "K"):
        return 10
    if rank == "A":
        return 11
    return int(rank)


def hand_value(hand):
    total = sum(card_value(card) for card in hand)
    aces = sum(1 for card in hand if card[0] == "A")
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def apply_vip_loss_refund(account, bet, notes):
    if not account.get("vip"):
        return
    today = str(date.today())
    if account.get("vip_refund_date") == today:
        return
    refund = min(float(bet), VIP_DAILY_REFUND_CAP)
    account["balance"] += refund
    account["vip_refund_date"] = today
    account["vip_refund_used"] = True
    notes.append(f"VIP loss protection: {money(refund)} refunded!")


def settle_game(state, username):
    """Dealer plays (unless frozen) and the hand is paid out."""
    account = state["accounts"][username]
    game = state["games"][username]
    notes = game.setdefault("notes", [])
    player_total = hand_value(game["player"])

    if player_total > 21:
        game["result"] = "You busted! You lose."
        apply_vip_loss_refund(account, game["bet"], notes)
    else:
        if game["flags"].get("dealer_freeze"):
            notes.append("Dealer Freeze activated — dealer stands.")
        else:
            while hand_value(game["dealer"]) < 17 and game["deck"]:
                game["dealer"].append(game["deck"].pop())
        dealer_total = hand_value(game["dealer"])
        bet = game["bet"]
        if dealer_total > 21 or player_total > dealer_total:
            multiplier = 1
            if account.get("vip"):
                multiplier *= 2
            if game["flags"].get("double_profit"):
                multiplier *= 2
            if game["flags"].get("royal_double"):
                multiplier *= 3
            if account.get("vip") and date.today().weekday() == VIP_EVENT_WEEKDAY:
                multiplier *= VIP_EVENT_MULTIPLIER
            is_blackjack = len(game["player"]) == 2 and player_total == 21
            profit = bet * (1.5 if is_blackjack else 1) * multiplier
            account["balance"] += bet + profit
            game["result"] = (
                f"{'BLACKJACK! ' if is_blackjack else ''}YOU WIN! "
                f"Profit: {money(profit)}"
                + (f" ({multiplier}x multiplier)" if multiplier > 1 else "")
            )
        elif player_total == dealer_total:
            account["balance"] += bet
            game["result"] = "PUSH! Your bet was returned."
        else:
            game["result"] = "Dealer wins!"
            apply_vip_loss_refund(account, bet, notes)

    game["phase"] = "done"
    game["player_total"] = hand_value(game["player"])
    game["dealer_total"] = hand_value(game["dealer"])


def try_bust_save(state, username):
    """Mirror the original bust-save order. Returns True if saved."""
    account = state["accounts"][username]
    game = state["games"][username]
    notes = game.setdefault("notes", [])
    if hand_value(game["player"]) <= 21:
        return False
    today = str(date.today())
    saved = False
    if account.get("vip") and account.get("vip_daily_save_date") != today:
        account["vip_daily_save_date"] = today
        saved = True
        notes.append("VIP daily Lucky Save activated!")
    elif game["flags"].get("royal_rescue") and account["inventory"].get("royal_rescue", 0) > 0:
        account["inventory"]["royal_rescue"] -= 1
        saved = True
        notes.append("Royal Rescue activated!")
    elif game["flags"].get("lucky_save") and account["inventory"].get("lucky_save", 0) > 0:
        account["inventory"]["lucky_save"] -= 1
        saved = True
        notes.append("Lucky Save power-up activated!")
    if saved and game["player"]:
        game["player"].pop()
        notes.append("Your last card was removed.")
    return saved



# =====================================================
# FRIENDS + 3 CARD POKER
# =====================================================

POKER_MAX_PLAYERS = 6
POKER_MIN_ANTE = 1
PAIR_PLUS_ODDS = {5: 40, 4: 30, 3: 6, 2: 3, 1: 1}  # by hand category
ANTE_BONUS_ODDS = {5: 5, 4: 4, 3: 1}


class PokerError(Exception):
    pass


def assign_friend_codes(state):
    """Every account gets a unique 4-digit friend code."""
    used = set()
    for account in state["accounts"].values():
        code = str(account.get("friend_code") or "")
        if len(code) == 4 and code.isdigit() and code not in used:
            used.add(code)
        else:
            account["friend_code"] = ""
    for account in state["accounts"].values():
        if not account["friend_code"]:
            for _ in range(200):
                code = f"{secrets.randbelow(10000):04d}"
                if code not in used:
                    break
            account["friend_code"] = code
            used.add(code)


def find_by_friend_code(state, code):
    code = (code or "").strip()
    for username, account in state["accounts"].items():
        if account.get("friend_code") == code:
            return username
    return None


def is_online(account):
    return time.time() - float(account.get("last_seen") or 0) < 90


def rank_value(rank):
    return {"J": 11, "Q": 12, "K": 13, "A": 14}.get(rank, None) or int(rank)


def rank_label(value):
    return {11: "Jack", 12: "Queen", 13: "King", 14: "Ace"}.get(value, str(value))


def evaluate_poker_hand(hand):
    """Returns (score_tuple, category, name). Higher score wins."""
    values = sorted((rank_value(card[0]) for card in hand), reverse=True)
    flush = len({card[1] for card in hand}) == 1
    unique = sorted(set(values), reverse=True)
    straight_high = None
    if len(unique) == 3:
        if unique[0] - unique[2] == 2:
            straight_high = unique[0]
        elif unique == [14, 3, 2]:
            straight_high = 3  # A-2-3 is the lowest straight
    counts = sorted(
        ((values.count(v), v) for v in unique), reverse=True
    )
    if straight_high and flush:
        category, tiebreak = 5, (straight_high,)
        name = "Straight flush"
    elif counts[0][0] == 3:
        category, tiebreak = 4, (counts[0][1],)
        name = f"Three {rank_label(counts[0][1])}s"
    elif straight_high:
        category, tiebreak = 3, (straight_high,)
        name = (
            "Straight, Ace-2-3"
            if straight_high == 3
            else f"Straight, {rank_label(straight_high)} high"
        )
    elif flush:
        category, tiebreak = 2, tuple(values)
        name = f"Flush, {rank_label(values[0])} high"
    elif counts[0][0] == 2:
        category = 1
        tiebreak = (counts[0][1], counts[1][1])
        name = f"Pair of {rank_label(counts[0][1])}s"
    else:
        category, tiebreak = 0, tuple(values)
        name = f"{rank_label(values[0])} high"
    return (category, tiebreak), category, name


def dealer_qualifies(hand):
    _score, category, _name = evaluate_poker_hand(hand)
    if category >= 1:
        return True
    return max(rank_value(card[0]) for card in hand) >= 12


def table_log(table, message):
    table.setdefault("log", []).append(message)
    table["log"] = table["log"][-25:]
    table["updated"] = time.time()


def table_pot(table):
    return round(
        sum(
            bet.get("ante", 0) + bet.get("play", 0)
            for bet in table.get("bets", {}).values()
        ),
        2,
    )


def refund_unsettled(state, table):
    """Return all escrowed bets (table closing / player cleanup)."""
    if table.get("phase") in ("betting", "deciding"):
        for username, bet in table.get("bets", {}).items():
            account = state["accounts"].get(username)
            if account:
                account["balance"] = round(
                    account["balance"]
                    + bet.get("ante", 0)
                    + bet.get("pair_plus", 0)
                    + bet.get("play", 0),
                    2,
                )


def deal_poker_round(state, table):
    deck = create_deck()
    for username in table["bets"]:
        table["bets"][username]["hand"] = [deck.pop(), deck.pop(), deck.pop()]
    table["dealer_hand"] = (
        [deck.pop(), deck.pop(), deck.pop()] if table["mode"] == "dealer" else []
    )
    table["phase"] = "deciding"
    table_log(table, "Cards dealt — Play or Fold!")


def maybe_deal(state, table):
    if table["phase"] != "betting" or not table["players"]:
        return
    if all(username in table["bets"] for username in table["players"]):
        if table["mode"] == "pot" and len(table["bets"]) < 2:
            return
        deal_poker_round(state, table)


def maybe_showdown(state, table):
    if table["phase"] != "deciding" or not table["bets"]:
        return
    if all(bet.get("decided") for bet in table["bets"].values()):
        settle_poker_table(state, table)


def settle_poker_table(state, table):
    bets = table["bets"]
    # Pair Plus side bet pays on the hand itself, even if the player folded.
    for username, bet in bets.items():
        account = state["accounts"].get(username)
        _score, category, name = evaluate_poker_hand(bet["hand"])
        bet["hand_name"] = name
        bet["payout"] = 0
        if account and bet.get("pair_plus", 0) > 0:
            odds = PAIR_PLUS_ODDS.get(category, 0)
            if odds:
                credit = round(bet["pair_plus"] * (1 + odds), 2)
                account["balance"] = round(account["balance"] + credit, 2)
                bet["payout"] = round(bet["payout"] + credit, 2)
                bet["pair_plus_result"] = f"Pair Plus won {money(credit)} ({odds}:1)"
            else:
                bet["pair_plus_result"] = "Pair Plus lost"

    if table["mode"] == "dealer":
        dealer_hand = table["dealer_hand"]
        dealer_score, _cat, dealer_name = evaluate_poker_hand(dealer_hand)
        table["dealer_hand_name"] = dealer_name
        qualifies = dealer_qualifies(dealer_hand)
        for username, bet in bets.items():
            account = state["accounts"].get(username)
            if not account:
                continue
            if bet.get("folded"):
                bet["result"] = f"Folded — lost ante {money(bet['ante'])}"
                continue
            score, category, _name = evaluate_poker_hand(bet["hand"])
            credit = 0
            notes = []
            bonus_odds = ANTE_BONUS_ODDS.get(category, 0)
            if bonus_odds:
                bonus = round(bet["ante"] * bonus_odds, 2)
                credit += bonus
                notes.append(f"Ante bonus {money(bonus)} ({bonus_odds}:1)")
            if not qualifies:
                credit += bet["ante"] * 2 + bet.get("play", 0)
                notes.append("Dealer didn't qualify — ante pays, play pushes")
            elif score > dealer_score:
                credit += (bet["ante"] + bet.get("play", 0)) * 2
                notes.append("Beat the dealer!")
            elif score == dealer_score:
                credit += bet["ante"] + bet.get("play", 0)
                notes.append("Tie — bets returned")
            else:
                notes.append("Dealer wins")
            credit = round(credit, 2)
            account["balance"] = round(account["balance"] + credit, 2)
            bet["payout"] = round(bet["payout"] + credit, 2)
            bet["result"] = "; ".join(notes)
        table_log(
            table,
            f"Showdown! Dealer: {dealer_name}"
            + ("" if qualifies else " (didn't qualify)"),
        )
    else:  # pot mode — best played hand wins the whole pot
        pot = table_pot(table)
        contenders = {
            username: bet
            for username, bet in bets.items()
            if not bet.get("folded") and username in state["accounts"]
        }
        if not contenders:
            for username, bet in bets.items():
                account = state["accounts"].get(username)
                if account:
                    account["balance"] = round(
                        account["balance"] + bet["ante"], 2
                    )
                    bet["payout"] = round(bet["payout"] + bet["ante"], 2)
                bet["result"] = "Everyone folded — ante returned"
            table_log(table, "Everyone folded — antes returned.")
        else:
            scored = {
                username: evaluate_poker_hand(bet["hand"])[0]
                for username, bet in contenders.items()
            }
            best = max(scored.values())
            winners = [u for u, s in scored.items() if s == best]
            share = round(pot / len(winners), 2)
            remainder = round(pot - share * len(winners), 2)
            for index, username in enumerate(winners):
                credit = share + (remainder if index == 0 else 0)
                account = state["accounts"][username]
                account["balance"] = round(account["balance"] + credit, 2)
                bets[username]["payout"] = round(
                    bets[username]["payout"] + credit, 2
                )
                bets[username]["result"] = (
                    f"🏆 Won the pot: {money(credit)} "
                    f"with {bets[username]['hand_name']}"
                )
            for username, bet in bets.items():
                if username not in winners:
                    bet["result"] = (
                        "Folded" if bet.get("folded") else "Lost to a better hand"
                    )
            table_log(
                table,
                "Showdown! "
                + ", ".join(winners)
                + f" won {money(pot)} with {bets[winners[0]]['hand_name']}",
            )
    table["phase"] = "showdown"
    table["updated"] = time.time()


def new_poker_table(state, host, mode, invited):
    table_id = secrets.token_hex(4)
    while table_id in state["tables"]:
        table_id = secrets.token_hex(4)
    table = {
        "id": table_id,
        "host": host,
        "mode": mode,
        "phase": "lobby",
        "players": [host],
        "invited": invited,
        "bets": {},
        "dealer_hand": [],
        "dealer_hand_name": "",
        "round": 0,
        "created": time.time(),
        "updated": time.time(),
        "log": [f"{host} created a "
                + ("vs Dealer" if mode == "dealer" else "winner-takes-the-pot")
                + " table"],
    }
    state["tables"][table_id] = table
    return table


def prune_tables(state):
    """Drop tables idle for over 6 hours, refunding unsettled bets."""
    cutoff = time.time() - 6 * 3600
    for table_id in list(state.get("tables", {})):
        table = state["tables"][table_id]
        if float(table.get("updated") or 0) < cutoff:
            refund_unsettled(state, table)
            del state["tables"][table_id]


def cleanup_user_references(state, username):
    """Remove a deleted account from friends lists and tables."""
    for account in state["accounts"].values():
        account["friends"] = [
            name for name in account.get("friends", []) if name != username
        ]
        account["friend_requests"] = [
            name for name in account.get("friend_requests", []) if name != username
        ]
    for table_id in list(state.get("tables", {})):
        table = state["tables"][table_id]
        if table.get("host") == username:
            refund_unsettled(state, table)
            del state["tables"][table_id]
            continue
        table["players"] = [p for p in table["players"] if p != username]
        table["invited"] = [p for p in table["invited"] if p != username]
        if username in table.get("bets", {}):
            bet = table["bets"][username]
            bet["folded"] = True
            bet["decided"] = True
            maybe_showdown(state, table)


def table_view(state, table, me):
    showdown = table["phase"] == "showdown"
    players = []
    seated = list(table["players"])
    for username in table.get("bets", {}):
        if username not in seated:
            seated.append(username)  # folded & left mid-round
    for username in seated:
        account = state["accounts"].get(username, {})
        bet = table.get("bets", {}).get(username)
        bet_view = None
        if bet:
            reveal = showdown or username == me
            bet_view = {
                "ante": bet.get("ante", 0),
                "pair_plus": bet.get("pair_plus", 0),
                "play": bet.get("play", 0),
                "folded": bool(bet.get("folded")),
                "decided": bool(bet.get("decided")),
                "hand": bet.get("hand") if reveal else None,
                "hand_name": bet.get("hand_name", "") if reveal else "",
                "result": bet.get("result", "") if showdown else "",
                "pair_plus_result": (
                    bet.get("pair_plus_result", "") if showdown else ""
                ),
                "payout": bet.get("payout", 0) if showdown else 0,
            }
        players.append({
            "username": username,
            "vip": bool(account.get("vip")),
            "online": is_online(account),
            "is_host": username == table["host"],
            "seated": username in table["players"],
            "bet": bet_view,
        })
    my_account = state["accounts"].get(me, {})
    host_account = state["accounts"].get(table["host"], {})
    inviteable = []
    if me == table["host"] and table["phase"] in ("lobby", "showdown"):
        inviteable = [
            name for name in my_account.get("friends", [])
            if name not in table["players"] and name not in table["invited"]
            and name in state["accounts"]
        ]
    return {
        "id": table["id"],
        "mode": table["mode"],
        "phase": table["phase"],
        "host": table["host"],
        "round": table.get("round", 0),
        "pot": table_pot(table),
        "players": players,
        "invited": table.get("invited", []),
        "dealer_hand": table.get("dealer_hand") if showdown else None,
        "dealer_hand_name": table.get("dealer_hand_name", "") if showdown else "",
        "log": table.get("log", [])[-12:],
        "me": me,
        "my_balance": my_account.get("balance", 0),
        "am_seated": me in table["players"],
        "am_invited": me in table.get("invited", []),
        "am_host": me == table["host"],
        "inviteable_friends": inviteable,
        "host_online": is_online(host_account),
    }


def read_state():
    """Read-only state load for polling endpoints (no write-back)."""
    url = _database_url()
    if url:
        import psycopg

        with psycopg.connect(url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "CREATE TABLE IF NOT EXISTS casino_state "
                    "(id INTEGER PRIMARY KEY, data JSONB NOT NULL)"
                )
                cur.execute("SELECT data FROM casino_state WHERE id = 1")
                row = cur.fetchone()
            conn.commit()
        return normalize_state(row[0] if row else default_state())
    db_path = os.environ.get(
        "CASINO_DB",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "casino.db"),
    )
    if not os.path.exists(db_path):
        return normalize_state(default_state())
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        row = conn.execute(
            "SELECT data FROM casino_state WHERE id = 1"
        ).fetchone()
    except sqlite3.Error:
        return normalize_state(default_state())
    finally:
        conn.close()
    return normalize_state(json.loads(row[0]) if row else default_state())


# =====================================================
# TEMPLATES
# =====================================================
BASE = """
<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{% block title %}Royal Blackjack Casino{% endblock %}</title>
<style>
 body{font-family:system-ui,-apple-system,Segoe UI,sans-serif;background:#0b3d2e;color:#f5f0dc;margin:0}
 header{background:#06231a;padding:14px 20px;display:flex;gap:16px;flex-wrap:wrap;align-items:center}
 header a{color:#ffd76a;text-decoration:none;font-weight:600}
 header .brand{font-size:20px;color:#fff}
 nav{display:flex;gap:14px;flex-wrap:wrap;margin-left:auto}
 main{max-width:980px;margin:24px auto;padding:0 16px 48px}
 .card{background:#fff;color:#17211c;border-radius:14px;padding:20px;margin:16px 0;box-shadow:0 8px 30px rgba(0,0,0,.35)}
 .flash{background:#fff3cd;color:#664d03;border-radius:10px;padding:12px 16px;margin:12px 0}
 .error{background:#f8d7da;color:#842029}
 input,select,textarea{padding:10px;border:1px solid #bbb;border-radius:8px;margin:4px 0 12px;width:100%;box-sizing:border-box}
 button,.btn{background:#b8860b;color:#fff;border:0;border-radius:9px;padding:11px 18px;font-weight:700;cursor:pointer;text-decoration:none;display:inline-block}
 button.secondary{background:#315c4d} button.danger{background:#a4262c}
 .row{display:flex;gap:12px;flex-wrap:wrap;align-items:center}
 .hand{display:flex;gap:10px;flex-wrap:wrap;margin:10px 0}
 .playing-card{background:#fff;color:#111;border:2px solid #222;border-radius:10px;width:64px;height:90px;display:flex;flex-direction:column;align-items:center;justify-content:center;font-size:22px;font-weight:800}
 .playing-card.red{color:#c1121f}.playing-card.back{background:#7f1d1d;color:#ffd76a}
 table{width:100%;border-collapse:collapse} th,td{padding:8px;border-bottom:1px solid #ddd;text-align:left;vertical-align:top}
 .vip{color:#c1121f;font-weight:800}.muted{color:#5b6b62}.big{font-size:28px;font-weight:800}
 label{font-weight:600} .check{width:auto;margin-right:8px}
</style></head><body>
<header><a class="brand" href="{{ url_for('index') }}">♠ Royal Blackjack Casino</a>
<nav>
{% if session.get('username') %}
 <a href="{{ url_for('index') }}">Dashboard</a>
 <a href="{{ url_for('blackjack') }}">Blackjack</a>
 <a href="{{ url_for('poker') }}">3 Card Poker</a>
 <a href="{{ url_for('friends') }}">Friends</a>
 <a href="{{ url_for('shop') }}">Shop</a>
 <a href="{{ url_for('messages') }}">Messages</a>
 {% if session.get('is_admin') %}<a href="{{ url_for('admin') }}">Admin</a>{% endif %}
 <form method="post" action="{{ url_for('logout') }}" style="display:inline">
  <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
  <button class="secondary" type="submit">Logout ({{ session['username'] }})</button>
 </form>
{% else %}
 <a href="{{ url_for('login') }}">Login</a><a href="{{ url_for('register') }}">Create account</a>
{% endif %}
</nav></header>
<main>
{% for category, message in get_flashed_messages(with_categories=true) %}
 <div class="flash {{ 'error' if category == 'error' else '' }}">{{ message }}</div>
{% endfor %}
{% block content %}{% endblock %}
</main></body></html>
"""

CARD_MACRO = """
{% macro playing_card(card) %}
 {% set symbols = {'Hearts':'♥','Diamonds':'♦','Clubs':'♣','Spades':'♠'} %}
 <div class="playing-card {{ 'red' if card[1] in ['Hearts','Diamonds'] else '' }}">
  <div>{{ card[0] }}</div><div>{{ symbols[card[1]] }}</div>
 </div>
{% endmacro %}
"""

TEMPLATES = {
    "base.html": BASE,
    "login.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>Login</h1>
<form method="post"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Username</label><input name="username" required autocomplete="username">
<label>Password</label><input name="password" type="password" required autocomplete="current-password">
<button type="submit">Login</button></form>
<p>No account? <a href="{{ url_for('register') }}">Create one</a> — starting balance $1,000.</p></div>
{% endblock %}""",
    "register.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>Create account</h1>
<form method="post"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Username</label><input name="username" required autocomplete="username">
<label>Password (at least 6 characters)</label>
<input name="password" type="password" required autocomplete="new-password">
<button type="submit">Create account</button></form></div>
{% endblock %}""",
    "dashboard.html": """{% extends "base.html" %}{% block content %}
<div class="card">
 <h1>{% if account.vip %}<span class="vip">👑 {{ account.username }}</span>{% else %}{{ account.username }}{% endif %}</h1>
 <p class="big">{{ money(account.balance) }}</p>
 <p>Membership: <strong>{{ '👑 VIP' if account.vip else 'Regular' }}</strong>
 {% if account.admin %} · Admin{% endif %}</p>
 <p>Your friend code: <strong style="letter-spacing:3px">{{ account.friend_code }}</strong>
 <span class="muted">(friends add you with this 4-digit code)</span></p>
 {% if account.vip_revocation_notice %}<div class="flash">{{ account.vip_revocation_notice }}</div>{% endif %}
 <div class="row">
  <a class="btn" href="{{ url_for('blackjack') }}">Play Blackjack</a>
  <a class="btn" href="{{ url_for('poker') }}">🃏 3 Card Poker</a>
  <a class="btn" href="{{ url_for('friends') }}">👥 Friends</a>
  <a class="btn" href="{{ url_for('shop') }}">Daily Power-Up Shop</a>
  <a class="btn" href="{{ url_for('messages') }}">Messages</a>
 </div>
</div>
<div class="card"><h2>Your power-ups</h2>
<table><tr><th>Power-up</th><th>Owned</th><th>What it does</th></tr>
{% for item_id, item in powerups.items() %}
<tr><td>{{ item.name }}{% if item.vip_only %} (VIP){% endif %}</td>
<td>{{ account.inventory.get(item_id, 0) }}</td><td>{{ item.description }}</td></tr>
{% endfor %}</table></div>
{% if not account.vip %}
<div class="card"><h2>👑 Royal VIP — {{ money(vip_price) }}</h2>
<ul><li>2x profit on winning blackjack hands (3x on Saturdays)</li>
<li>$2,500 VIP daily bonus + 25% login loyalty bonus</li>
<li>$10,000 one-time purchase bonus</li><li>75% daily shop discount</li>
<li>One losing-bet refund per day, up to $5,000</li>
<li>Daily mystery reward, Royal power-ups, VIP table (min bet $500)</li></ul>
<form method="post" action="{{ url_for('buy_vip') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<button type="submit">Buy VIP for {{ money(vip_price) }}</button></form></div>
{% else %}
<div class="card"><h2>👑 VIP</h2>
<form method="post" action="{{ url_for('vip_mystery') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<button type="submit">Claim today's VIP mystery reward</button></form></div>
{% endif %}
<div class="card"><h2>Leaderboard</h2>
<table><tr><th>#</th><th>Player</th><th>Balance</th></tr>
{% for name, other in leaderboard %}
<tr><td>{{ loop.index }}</td>
<td>{% if other.vip %}<span class="vip">👑 {{ name }}</span>{% else %}{{ name }}{% endif %}</td>
<td>{{ money(other.balance) }}</td></tr>{% endfor %}</table></div>
<div class="card"><h2>Change password</h2>
<form method="post" action="{{ url_for('change_password') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Current password</label><input name="current_password" type="password" required>
<label>New password (at least 6 characters)</label><input name="new_password" type="password" required>
<button type="submit">Change password</button></form></div>
{% endblock %}""",
    "blackjack.html": """{% extends "base.html" %}{% block content %}
""" + CARD_MACRO + """
<div class="card"><h1>{{ '👑 Royal VIP Blackjack' if vip_table else 'Royal Blackjack' }}</h1>
<p>Player: <strong>{{ account.username }}</strong> · Balance: <strong>{{ money(account.balance) }}</strong></p>
{% if account.vip and is_saturday %}<p class="vip">👑 Saturday VIP event: 3x blackjack profit!</p>{% endif %}
{% if game %}
 <h2>Dealer</h2><div class="hand">
 {% if game.phase == 'player' %}
  {{ playing_card(game.dealer[0]) }}<div class="playing-card back">🂠</div>
 {% else %}{% for card in game.dealer %}{{ playing_card(card) }}{% endfor %}{% endif %}
 </div>
 <p>{% if game.phase == 'player' %}Dealer shows {{ game.dealer[0][0] }} of {{ game.dealer[0][1] }}
 {% else %}Dealer value: {{ game.dealer_total }}{% endif %}</p>
 <h2>Your hand — {{ hand_value(game.player) }}</h2>
 <div class="hand">{% for card in game.player %}{{ playing_card(card) }}{% endfor %}</div>
 <p>Bet: <strong>{{ money(game.bet) }}</strong></p>
 {% for note in game.notes %}<p>{{ note }}</p>{% endfor %}
 {% if game.phase == 'player' %}
 <div class="row">
  {% for action, label in [('hit','Hit'),('stand','Stand'),('double','Double')] %}
  <form method="post" action="{{ url_for('blackjack_action') }}">
   <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
   <input type="hidden" name="action" value="{{ action }}">
   <button type="submit">{{ label }}</button></form>
  {% endfor %}
 </div>
 {% else %}
 <p class="big">{{ game.result }}</p>
 <p>New balance: <strong>{{ money(account.balance) }}</strong></p>
 <form method="post" action="{{ url_for('blackjack_clear') }}">
  <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
  <button type="submit">Play another hand</button></form>
 {% endif %}
{% else %}
 <form method="post" action="{{ url_for('blackjack_start') }}">
 <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
 <label>Bet ($){% if vip_table %} — VIP table minimum $500{% endif %}</label>
 <input name="bet" type="number" step="0.01" min="{{ '500' if vip_table else '0.01' }}" required>
 {% if account.vip %}
 <label><input class="check" type="checkbox" name="vip_table" value="1"
   {{ 'checked' if vip_table else '' }}> Royal VIP table (minimum bet $500)</label><br>
 {% endif %}
 <h3>Use power-ups this hand (optional)</h3>
 {% for item_id, item in powerups.items() %}
  {% if account.inventory.get(item_id, 0) > 0 and (account.vip or not item.vip_only) %}
  <label><input class="check" type="checkbox" name="powerups" value="{{ item_id }}">
   {{ item.name }} (owned: {{ account.inventory[item_id] }}) — {{ item.description }}</label><br>
  {% endif %}
 {% endfor %}
 <p class="muted">Unlike the terminal version, power-ups are only used when you tick them.
 Lucky Save / Royal Rescue are only consumed if they actually save a bust.</p>
 <button type="submit">Deal</button></form>
{% endif %}
</div>
{% endblock %}""",
    "shop.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>Daily Power-Up Shop</h1>
<p>Balance: <strong>{{ money(account.balance) }}</strong>
{% if account.vip %} · <span class="vip">👑 VIP discount: 75% OFF</span>{% endif %}</p>
{% for item_id in daily_items %}{% set item = powerups[item_id] %}
<div class="card" style="box-shadow:none;border:1px solid #ddd">
 <h3>{{ item.name }}{% if item.vip_only %} — VIP EXCLUSIVE{% endif %}</h3>
 <p>{{ item.description }}</p><p>Price: <strong>{{ money(price(account, item_id)) }}</strong>
 · Owned: {{ account.inventory.get(item_id, 0) }}</p>
 {% if item_id in purchased_today %}<p>Already purchased today.</p>
 {% else %}
 <form method="post" action="{{ url_for('shop_buy', item_id=item_id) }}">
 <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
 <button type="submit">Buy {{ item.name }}</button></form>{% endif %}
</div>{% endfor %}</div>
{% endblock %}""",
    "messages.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>Messages</h1>
{% for msg in messages %}
<p><strong>{{ msg.sender }}</strong> → {{ msg.recipient }}
<span class="muted">({{ msg.date }})</span><br>{{ msg.message }}</p><hr>
{% else %}<p>No messages yet.</p>{% endfor %}</div>
<div class="card"><h2>{{ 'Reply to a player' if account.admin else 'Message Admin' }}</h2>
<form method="post"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
{% if account.admin %}<label>Recipient username</label><input name="recipient" required>{% endif %}
<label>Message</label><textarea name="message" required rows="4"></textarea>
<button type="submit">Send</button></form></div>
{% endblock %}""",
    "admin.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>Admin Panel</h1>
<table><tr><th>Player</th><th>Balance</th><th>Status</th><th>Actions</th></tr>
{% for name, other in accounts %}
<tr><td>{% if other.vip %}<span class="vip">👑 {{ name }}</span>{% else %}{{ name }}{% endif %}</td>
<td>{{ money(other.balance) }}</td>
<td>{% if other.admin %}Admin {% endif %}{% if other.vip %}VIP {% endif %}
{% if other.banned %}Banned {% endif %}{% if other.must_reset_password %}Password locked{% endif %}</td>
<td>
<form method="post">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="username" value="{{ name }}">
<label>Amount</label><input name="amount" type="number" step="0.01" min="0">
<label>Power-up</label><select name="item_id">
{% for item_id, item in powerups.items() %}<option value="{{ item_id }}">{{ item.name }}</option>{% endfor %}
</select>
<label>New password (for reset)</label><input name="new_password" type="text">
<div class="row">
<button name="action" value="add_money" type="submit">Add money</button>
<button name="action" value="remove_money" type="submit">Remove money</button>
<button name="action" value="reset_balance" type="submit">Reset $1,000</button>
<button name="action" value="give_powerup" type="submit">Give power-up</button>
<button name="action" value="grant_vip" type="submit">Grant VIP</button>
<button name="action" value="revoke_vip" type="submit">Revoke VIP</button>
<button name="action" value="reset_password" type="submit">Reset password</button>
{% if name != 'ADMIN' %}
<button name="action" value="ban" class="danger" type="submit">Ban</button>
<button name="action" value="unban" class="secondary" type="submit">Unban</button>
<button name="action" value="delete" class="danger" type="submit">Delete</button>
{% endif %}
</div></form></td></tr>
{% endfor %}</table></div>
{% endblock %}""",
    "friends.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>👥 Friends</h1>
<p>Your friend code is</p>
<p class="big" style="letter-spacing:6px">{{ account.friend_code }}</p>
<p class="muted">Give this 4-digit code to a friend so they can add you.
You add them with their code:</p>
<form method="post" action="{{ url_for('friends_add') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Friend's 4-digit code</label>
<input name="code" inputmode="numeric" pattern="[0-9]{4}" maxlength="4" required
 placeholder="e.g. 1234">
<button type="submit">Send friend request</button></form></div>

{% if requests %}
<div class="card"><h2>Friend requests</h2>
{% for name in requests %}
<div class="row"><strong>{{ name }}</strong> wants to be your friend
<form method="post" action="{{ url_for('friends_respond') }}" style="display:inline">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="username" value="{{ name }}">
<button name="decision" value="accept" type="submit">Accept</button>
<button name="decision" value="decline" class="secondary" type="submit">Decline</button>
</form></div>
{% endfor %}</div>
{% endif %}

{% if invites %}
<div class="card"><h2>🃏 Table invites</h2>
{% for table in invites %}
<div class="row"><span><strong>{{ table.host }}</strong> invited you to a
{{ 'vs Dealer' if table.mode == 'dealer' else 'winner-takes-the-pot' }}
3 Card Poker table ({{ table.players|length }} seated)</span>
<form method="post" action="{{ url_for('poker_table_action', table_id=table.id) }}" style="display:inline">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="action" value="join">
<input type="hidden" name="redirect" value="1">
<button type="submit">Join table</button></form></div>
{% endfor %}</div>
{% endif %}

<div class="card"><h2>Your friends ({{ friends|length }})</h2>
{% for friend in friends %}
<div class="row"><span>{{ '🟢' if friend.online else '⚪' }}
{% if friend.vip %}<span class="vip">👑 {{ friend.username }}</span>{% else %}<strong>{{ friend.username }}</strong>{% endif %}
<span class="muted">{{ 'online now' if friend.online else 'offline' }}</span></span>
<form method="post" action="{{ url_for('friends_remove') }}" style="display:inline">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="username" value="{{ friend.username }}">
<button class="secondary" type="submit">Remove</button></form></div>
{% else %}<p>No friends yet — swap 4-digit codes and add each other!</p>{% endfor %}
<p><a class="btn" href="{{ url_for('poker') }}">🃏 Play 3 Card Poker with friends</a></p>
</div>
<script>
let known = {{ counts|tojson }};
setInterval(async () => {
  try {
    const r = await fetch("{{ url_for('friends_state') }}");
    if (!r.ok) return;
    const now = await r.json();
    if (now.requests !== known.requests || now.invites !== known.invites) location.reload();
    known = now;
  } catch (e) {}
}, 5000);
</script>
{% endblock %}""",
    "poker.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>🃏 3 Card Poker</h1>
<p>Balance: <strong>{{ money(account.balance) }}</strong> ·
Your friend code: <strong style="letter-spacing:3px">{{ account.friend_code }}</strong></p>
<h2>Create a table</h2>
<form method="post" action="{{ url_for('poker_create') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label><input class="check" type="radio" name="mode" value="dealer" checked>
<strong>Vs Dealer</strong> — everyone at the table plays against the dealer
(dealer needs Queen-high to qualify). Works solo too.</label><br>
<label><input class="check" type="radio" name="mode" value="pot">
<strong>Winner takes the pot</strong> — friends play against each other,
best hand wins everyone's bets. Needs at least 2 players.</label>
<h3>Invite friends</h3>
{% for friend in friends %}
<label><input class="check" type="checkbox" name="invite" value="{{ friend.username }}">
{{ '🟢' if friend.online else '⚪' }} {{ friend.username }}</label><br>
{% else %}<p class="muted">No friends yet — <a href="{{ url_for('friends') }}">add some with their 4-digit code</a>,
or create a vs Dealer table and play solo.</p>{% endfor %}
<br><button type="submit">Create table</button></form></div>

{% if invites %}
<div class="card"><h2>Invites for you</h2>
{% for table in invites %}
<div class="row"><span><strong>{{ table.host }}</strong>'s
{{ 'vs Dealer' if table.mode == 'dealer' else 'winner-takes-the-pot' }} table
({{ table.players|length }} seated: {{ table.players|join(', ') }})</span>
<form method="post" action="{{ url_for('poker_table_action', table_id=table.id) }}" style="display:inline">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="action" value="join">
<input type="hidden" name="redirect" value="1">
<button type="submit">Join</button></form></div>
{% endfor %}</div>
{% endif %}

{% if my_tables %}
<div class="card"><h2>Your tables</h2>
{% for table in my_tables %}
<p><a class="btn" href="{{ url_for('poker_table', table_id=table.id) }}">Open table</a>
{{ 'Vs Dealer' if table.mode == 'dealer' else 'Winner takes the pot' }} ·
host {{ table.host }} · {{ table.players|length }} seated · {{ table.phase }}</p>
{% endfor %}</div>
{% endif %}

<div class="card"><h2>How to play</h2>
<p>Place an <strong>ante</strong> (min $1), get 3 cards, then <strong>Play</strong>
(match your ante) or <strong>Fold</strong> (lose the ante). Keep enough balance
to match your ante if you want to play.</p>
<p>Hand rankings: straight flush &gt; three of a kind &gt; straight &gt; flush
&gt; pair &gt; high card. A-2-3 is the lowest straight.</p>
<p><strong>Pair Plus</strong> side bet pays on your hand alone, win or fold:
pair 1:1 · flush 3:1 · straight 6:1 · three of a kind 30:1 · straight flush 40:1.</p>
<p><strong>Vs Dealer:</strong> dealer needs Queen-high or better to qualify.
If they don't, your ante pays 1:1 and your play bet pushes. Straight or better
also wins an ante bonus (straight 1:1, trips 4:1, straight flush 5:1).</p>
<p><strong>Winner takes the pot:</strong> antes and play bets go in the pot,
best hand among players who played wins it all. Ties split.</p></div>
<script>
let knownInvites = {{ invites|length }};
setInterval(async () => {
  try {
    const r = await fetch("{{ url_for('friends_state') }}");
    if (!r.ok) return;
    const now = await r.json();
    if (now.invites !== knownInvites) location.reload();
  } catch (e) {}
}, 5000);
</script>
{% endblock %}""",
    "table.html": """{% extends "base.html" %}{% block content %}
<div class="card" id="table-app"><p>Loading table…</p></div>
<script>
const TABLE_ID = {{ table_id|tojson }};
const CSRF = {{ csrf_token()|tojson }};
const SUITS = {Hearts:'♥', Diamonds:'♦', Clubs:'♣', Spades:'♠'};
let lastJson = '';

function esc(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function fmt(n){return '$'+Number(n).toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2});}
function cardHtml(card){
  if(!card) return '<div class="playing-card back">🂠</div>';
  const red = (card[1]==='Hearts'||card[1]==='Diamonds') ? ' red' : '';
  return `<div class="playing-card${red}"><div>${esc(card[0])}</div><div>${SUITS[card[1]]}</div></div>`;
}
function backs(n){let h='';for(let i=0;i<n;i++)h+=cardHtml(null);return h;}

async function act(action, extra){
  const body = new FormData();
  body.append('csrf_token', CSRF);
  body.append('action', action);
  for (const k in (extra||{})) body.append(k, extra[k]);
  try {
    const r = await fetch(`/poker/table/${TABLE_ID}/action`, {method:'POST', body});
    const data = await r.json();
    if (!r.ok) { alert(data.error || 'Something went wrong'); return; }
    if (data.closed) { lastJson = ''; poll(); return; }
    lastJson = '';
    render(data);
  } catch(e) { alert('Connection problem — try again'); }
}

function render(t){
  const keep = {};
  for (const id of ['ante','pair-plus','invite-select']) {
    const el = document.getElementById(id);
    if (el) keep[id] = el.value;
  }
  const me = t.players.find(p => p.username === t.me);
  const myBet = me ? me.bet : null;
  let h = `<h1>🃏 3 Card Poker — ${t.mode==='dealer' ? 'Vs Dealer' : 'Winner Takes the Pot'}</h1>`;
  h += `<p>Host: <strong>${esc(t.host)}</strong> · Round ${t.round} · Phase: <strong>${esc(t.phase)}</strong>`;
  if (t.pot > 0) h += ` · Pot/bets: <strong>${fmt(t.pot)}</strong>`;
  h += `<br>Your balance: <strong>${fmt(t.my_balance)}</strong></p>`;

  if (t.mode === 'dealer') {
    h += '<h2>Dealer</h2><div class="hand">';
    if (t.dealer_hand) { for (const c of t.dealer_hand) h += cardHtml(c); }
    else if (t.phase === 'deciding') h += backs(3);
    else h += '<span class="muted">Waiting for the deal…</span>';
    h += '</div>';
    if (t.dealer_hand_name) h += `<p>Dealer: <strong>${esc(t.dealer_hand_name)}</strong></p>`;
  }

  for (const p of t.players) {
    const isMe = p.username === t.me;
    h += `<div class="card" style="box-shadow:none;border:1px solid #ddd">`;
    h += `<h3>${p.online ? '🟢' : '⚪'} ${p.vip ? '👑 ' : ''}${esc(p.username)}${isMe ? ' (you)' : ''}${p.is_host ? ' · host' : ''}${p.seated ? '' : ' · left'}</h3>`;
    if (p.bet) {
      h += '<div class="hand">';
      if (p.bet.hand) { for (const c of p.bet.hand) h += cardHtml(c); }
      else h += backs(3);
      h += '</div>';
      if (p.bet.hand_name) h += `<p><strong>${esc(p.bet.hand_name)}</strong></p>`;
      h += `<p>Ante ${fmt(p.bet.ante)}`;
      if (p.bet.pair_plus > 0) h += ` · Pair Plus ${fmt(p.bet.pair_plus)}`;
      if (p.bet.play > 0) h += ` · Play ${fmt(p.bet.play)}`;
      if (p.bet.folded) h += ' · <strong>Folded</strong>';
      else if (t.phase === 'deciding') h += p.bet.decided ? ' · <strong>Playing</strong>' : ' · deciding…';
      h += '</p>';
      if (p.bet.result) h += `<p><strong>${esc(p.bet.result)}</strong></p>`;
      if (p.bet.pair_plus_result) h += `<p>${esc(p.bet.pair_plus_result)}</p>`;
    } else if (t.phase === 'betting') {
      h += '<p class="muted">Placing bet…</p>';
    } else {
      h += '<p class="muted">Sitting out this round</p>';
    }
    if (t.am_host && !p.is_host && p.seated && (t.phase==='lobby'||t.phase==='showdown')) {
      h += `<button class="secondary" onclick="act('remove_player',{username:'${esc(p.username)}'})">Remove</button>`;
    }
    h += '</div>';
  }

  if (t.invited.length) h += `<p class="muted">Invited: ${t.invited.map(esc).join(', ')}</p>`;

  // --- controls ---
  h += '<div class="row">';
  if (!t.am_seated && t.am_invited) {
    h += `<button onclick="act('join')">Join this table</button>`;
  }
  if (t.am_host && (t.phase==='lobby'||t.phase==='showdown')) {
    const label = t.phase==='lobby' ? 'Start round' : 'Next round';
    h += `<button onclick="act('start_round')">${label}</button>`;
  }
  if (t.am_host && t.phase==='betting') {
    h += `<button class="secondary" onclick="act('deal_now')">Deal now (skip players who haven't bet)</button>`;
  }
  if (t.am_host && t.phase==='deciding') {
    h += `<button class="secondary" onclick="act('showdown_now')">Showdown now (undecided players fold)</button>`;
  }
  if (t.am_seated) {
    h += `<button class="secondary" onclick="if(confirm('Leave the table?'))act('leave')">Leave table</button>`;
  }
  if (t.am_host) {
    h += `<button class="danger" onclick="if(confirm('Close this table for everyone? Unsettled bets are refunded.'))act('close')">Close table</button>`;
  }
  h += '</div>';

  if (t.am_seated && t.phase==='betting' && !myBet) {
    h += `<form id="bet-form"><label>Ante ($) — keep enough to match it if you play</label>
      <input id="ante" type="number" step="0.01" min="1" value="10" required>
      <label>Pair Plus side bet ($) — optional, 0 for none</label>
      <input id="pair-plus" type="number" step="0.01" min="0" value="0">
      <button type="submit">Place bet</button></form>`;
  }
  if (t.am_seated && t.phase==='deciding' && myBet && !myBet.decided) {
    h += `<div class="row"><button onclick="act('play')">Play (match ${fmt(myBet.ante)})</button>
      <button class="danger" onclick="act('fold')">Fold (lose ante)</button></div>`;
  }
  if (t.am_host && t.inviteable_friends.length) {
    h += `<div class="row"><select id="invite-select" style="width:auto">`;
    for (const name of t.inviteable_friends) h += `<option value="${esc(name)}">${esc(name)}</option>`;
    h += `</select><button class="secondary" onclick="act('invite',{username:document.getElementById('invite-select').value})">Invite friend</button></div>`;
  }
  if (t.phase==='lobby') h += '<p class="muted">Waiting in the lobby. The host starts the round when everyone is in.</p>';
  if (t.phase==='betting' && myBet) h += '<p class="muted">Bet placed — waiting for the other players…</p>';
  if (t.phase==='deciding' && myBet && myBet.decided) h += '<p class="muted">Waiting for the other players to decide…</p>';

  if (t.log.length) {
    h += '<h3>Table log</h3>' + t.log.slice().reverse().map(m=>`<p class="muted">${esc(m)}</p>`).join('');
  }
  h += '<p><a href="/poker">← Back to poker lobby</a> · <a href="/friends">Friends</a></p>';

  document.getElementById('table-app').innerHTML = h;
  for (const id in keep) {
    const el = document.getElementById(id);
    if (el && keep[id] !== '') el.value = keep[id];
  }
  const form = document.getElementById('bet-form');
  if (form) form.addEventListener('submit', e => {
    e.preventDefault();
    act('bet', {
      ante: document.getElementById('ante').value,
      pair_plus: document.getElementById('pair-plus').value || '0'
    });
  });
}

async function poll(){
  try {
    const r = await fetch(`/poker/table/${TABLE_ID}/state`);
    if (r.status === 404) {
      document.getElementById('table-app').innerHTML =
        '<h1>Table closed</h1><p>This table no longer exists.</p><p><a class="btn" href="/poker">Back to poker lobby</a></p>';
      return;
    }
    if (!r.ok) return;
    const data = await r.json();
    const json = JSON.stringify(data);
    if (json !== lastJson) { lastJson = json; render(data); }
  } catch(e) {}
}
poll();
setInterval(poll, 2000);
</script>
{% endblock %}""",
}

app.jinja_loader = DictLoader(TEMPLATES)
app.jinja_env.globals.update(money=money, hand_value=hand_value)


@app.context_processor
def inject_csrf():
    return {"csrf_token": lambda: session.setdefault("csrf_token", secrets.token_hex(16))}


@app.before_request
def csrf_protect():
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        expected = session.get("csrf_token", "")
        if not expected or not secrets.compare_digest(sent, expected):
            abort(400, "Invalid CSRF token. Reload the page and try again.")


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("username"):
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def current_account(state):
    username = session.get("username")
    if not username:
        return None, None
    canonical = find_username(state, username)
    if canonical is None:
        return None, None
    return canonical, state["accounts"][canonical]


# =====================================================
# ROUTES: AUTH
# =====================================================

@app.get("/healthz")
def healthz():
    with state_transaction() as state:
        accounts = len(state["accounts"])
    return {"ok": True, "accounts": accounts}


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if not USERNAME_RE.match(username):
            flash("Username must be 3-24 characters: letters, numbers, _ . -", "error")
        elif username.lower() == "admin":
            flash("That username is reserved.", "error")
        elif len(password) < 6:
            flash("Password must be at least 6 characters.", "error")
        else:
            with state_transaction() as state:
                if find_username(state, username):
                    flash("That username already exists.", "error")
                else:
                    state["accounts"][username] = default_account(
                        username, hash_password(password)
                    )
                    session["username"] = username
                    session["is_admin"] = False
                    flash("Account created! Starting balance: $1,000")
                    return redirect(url_for("index"))
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        entered = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        with state_transaction() as state:
            username = find_username(state, entered)
            if username is None:
                flash("Account not found.", "error")
            else:
                account = state["accounts"][username]
                if account.get("banned"):
                    flash("This account is banned.", "error")
                elif account.get("must_reset_password"):
                    flash(
                        "This legacy account's password was locked for security "
                        "(its old hash was public). Log in as ADMIN with the "
                        "ADMIN_PASSWORD you set on Render, then reset this "
                        "account's password in the Admin Panel.",
                        "error",
                    )
                elif not verify_password(password, account.get("password", "")):
                    flash("Incorrect password.", "error")
                else:
                    notice = account.get("vip_revocation_notice", "")
                    if notice:
                        flash(notice)
                        account["vip_revocation_notice"] = ""
                    for reward in claim_login_rewards(account):
                        flash(reward)
                    account["last_login"] = str(date.today())
                    session["username"] = username
                    session["is_admin"] = username == "ADMIN"
                    flash(f"Welcome, {username}!")
                    return redirect(url_for("index"))
    return render_template("login.html")


@app.post("/logout")
def logout():
    session.pop("username", None)
    session.pop("is_admin", None)
    return redirect(url_for("login"))


@app.get("/")
@login_required
def index():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        leaderboard = sorted(
            state["accounts"].items(),
            key=lambda item: item[1].get("balance", 0),
            reverse=True,
        )[:10]
        return render_template(
            "dashboard.html",
            account=account,
            powerups=POWERUPS,
            vip_price=VIP_PRICE,
            leaderboard=leaderboard,
        )


@app.post("/change-password")
@login_required
def change_password():
    current = request.form.get("current_password", "")
    new = request.form.get("new_password", "")
    if len(new) < 6:
        flash("New password must be at least 6 characters.", "error")
        return redirect(url_for("index"))
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        if not verify_password(current, account.get("password", "")):
            flash("Current password is incorrect.", "error")
        else:
            account["password"] = hash_password(new)
            account["must_reset_password"] = False
            flash("Password changed.")
    return redirect(url_for("index"))


# =====================================================
# ROUTES: BLACKJACK
# =====================================================

@app.get("/blackjack")
@login_required
def blackjack():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        game = state["games"].get(username)
        return render_template(
            "blackjack.html",
            account=account,
            game=game,
            powerups=POWERUPS,
            vip_table=bool(game and game.get("vip_table")),
            is_saturday=date.today().weekday() == VIP_EVENT_WEEKDAY,
        )


@app.post("/blackjack/start")
@login_required
def blackjack_start():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        existing = state["games"].get(username)
        if existing and existing.get("phase") == "player":
            flash("Finish your current hand first.", "error")
            return redirect(url_for("blackjack"))

        vip_table = request.form.get("vip_table") == "1"
        if vip_table and not account.get("vip"):
            flash("The Royal VIP table is for VIP members only.", "error")
            return redirect(url_for("blackjack"))
        try:
            bet = float(request.form.get("bet", ""))
        except ValueError:
            flash("Invalid bet.", "error")
            return redirect(url_for("blackjack"))
        minimum = 500 if vip_table else 0.01
        if bet < minimum or bet > account["balance"]:
            flash("Invalid bet amount.", "error")
            return redirect(url_for("blackjack"))

        selected = [
            item_id for item_id in request.form.getlist("powerups")
            if item_id in POWERUPS
            and account["inventory"].get(item_id, 0) > 0
            and (account.get("vip") or not POWERUPS[item_id]["vip_only"])
        ]
        flags = {item_id: True for item_id in selected}
        if flags.get("royal_freeze"):
            flags["dealer_freeze"] = True

        account["balance"] -= bet
        deck = create_deck()
        player = [deck.pop(), deck.pop()]
        dealer = [deck.pop(), deck.pop()]
        notes = []

        # Consume start-of-hand power-ups (bust saves are consumed only if used).
        for item_id in ("double_profit", "dealer_freeze", "royal_double", "royal_freeze"):
            if item_id in selected:
                account["inventory"][item_id] -= 1
                notes.append(f"{POWERUPS[item_id]['name']} activated!")
        if flags.get("extra_card") and deck:
            extra = deck[-1]
            if hand_value(player + [extra]) <= 21:
                player.append(deck.pop())
                account["inventory"]["extra_card"] -= 1
                notes.append("Extra Card activated!")
            else:
                flags.pop("extra_card", None)
                notes.append("Extra Card not used — it would have busted you.")

        state["games"][username] = {
            "deck": deck,
            "player": player,
            "dealer": dealer,
            "bet": bet,
            "vip_table": vip_table,
            "flags": flags,
            "notes": notes,
            "phase": "player",
            "result": "",
            "actions": 0,
        }
        if hand_value(player) >= 21:
            settle_game(state, username)
    return redirect(url_for("blackjack"))


@app.post("/blackjack/action")
@login_required
def blackjack_action():
    action = request.form.get("action", "")
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        game = state["games"].get(username)
        if not game or game.get("phase") != "player":
            flash("No active hand. Place a bet to start.", "error")
            return redirect(url_for("blackjack"))

        if action == "hit":
            if game["deck"]:
                game["player"].append(game["deck"].pop())
            game["actions"] += 1
            if hand_value(game["player"]) > 21:
                try_bust_save(state, username)
                settle_game(state, username)
            elif hand_value(game["player"]) == 21:
                settle_game(state, username)
        elif action == "double":
            if game.get("actions", 0) != 0 or len(game["player"]) != 2:
                flash("You can only double on your first action.", "error")
            elif account["balance"] < game["bet"]:
                flash("Not enough money to double.", "error")
            else:
                account["balance"] -= game["bet"]
                game["bet"] *= 2
                if game["deck"]:
                    game["player"].append(game["deck"].pop())
                game["actions"] += 1
                if hand_value(game["player"]) > 21:
                    try_bust_save(state, username)
                settle_game(state, username)
        elif action == "stand":
            settle_game(state, username)
        else:
            flash("Invalid choice.", "error")
    return redirect(url_for("blackjack"))


@app.post("/blackjack/clear")
@login_required
def blackjack_clear():
    with state_transaction() as state:
        username, account = current_account(state)
        if username:
            game = state["games"].get(username)
            if game and game.get("phase") == "done":
                del state["games"][username]
    return redirect(url_for("blackjack"))


# =====================================================
# ROUTES: SHOP / VIP
# =====================================================

@app.get("/shop")
@login_required
def shop():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        today = str(date.today())
        purchased = account.get("shop_purchases", {}).get(today, [])
        return render_template(
            "shop.html",
            account=account,
            powerups=POWERUPS,
            daily_items=daily_shop_items(account),
            purchased_today=purchased,
            price=shop_price,
        )


@app.post("/shop/buy/<item_id>")
@login_required
def shop_buy(item_id):
    if item_id not in POWERUPS:
        abort(404)
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        today = str(date.today())
        if item_id not in daily_shop_items(account):
            flash("That item is not in today's shop.", "error")
        elif POWERUPS[item_id]["vip_only"] and not account.get("vip"):
            flash("This power-up is exclusive to VIP members.", "error")
        else:
            purchases = account.setdefault("shop_purchases", {}).setdefault(today, [])
            price = shop_price(account, item_id)
            if item_id in purchases:
                flash("You already purchased this today.", "error")
            elif account["balance"] < price:
                flash("You do not have enough money.", "error")
            else:
                account["balance"] -= price
                account["inventory"][item_id] = account["inventory"].get(item_id, 0) + 1
                purchases.append(item_id)
                flash(f"You purchased {POWERUPS[item_id]['name']} for {money(price)}!")
    return redirect(url_for("shop"))


@app.post("/vip/buy")
@login_required
def buy_vip():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        if account.get("vip"):
            flash("You already have VIP.")
        elif account["balance"] < VIP_PRICE:
            flash("You cannot afford VIP yet.", "error")
        else:
            account["balance"] -= VIP_PRICE
            account["balance"] += VIP_PURCHASE_BONUS
            account["vip"] = True
            account["vip_purchase_date"] = str(date.today())
            account["vip_refund_date"] = ""
            account["vip_refund_used"] = False
            flash(
                "👑 CONGRATULATIONS! YOU ARE NOW ROYAL VIP! "
                f"Purchase bonus added: {money(VIP_PURCHASE_BONUS)}"
            )
    return redirect(url_for("index"))


@app.post("/vip/mystery")
@login_required
def vip_mystery():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        today = str(date.today())
        if not account.get("vip"):
            flash("VIP members only.", "error")
        elif account.get("vip_mystery_date") == today:
            flash("You already claimed today's VIP mystery reward.", "error")
        else:
            account["vip_mystery_date"] = today
            if random.choice(["cash", "cash", "powerup"]) == "cash":
                reward = random.choice([500, 1000, 1500, 2500, 5000])
                account["balance"] += reward
                flash(f"👑 VIP MYSTERY REWARD: {money(reward)} added!")
            else:
                reward_id = random.choice(
                    ["royal_double", "royal_freeze", "royal_rescue"]
                )
                account["inventory"][reward_id] = (
                    account["inventory"].get(reward_id, 0) + 1
                )
                flash(f"👑 VIP MYSTERY REWARD: {POWERUPS[reward_id]['name']}!")
    return redirect(url_for("index"))



# =====================================================
# ROUTES: FRIENDS + 3 CARD POKER
# =====================================================

def _friends_view(state, username, account):
    friends = []
    for name in account.get("friends", []):
        other = state["accounts"].get(name)
        if other:
            friends.append({
                "username": name,
                "vip": bool(other.get("vip")),
                "online": is_online(other),
            })
    friends.sort(key=lambda f: (not f["online"], f["username"].lower()))
    invites = [
        table for table in state["tables"].values()
        if username in table.get("invited", [])
    ]
    my_tables = [
        table for table in state["tables"].values()
        if username in table.get("players", [])
    ]
    return friends, invites, my_tables


@app.get("/friends")
@login_required
def friends():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        account["last_seen"] = time.time()
        friend_list, invites, _my = _friends_view(state, username, account)
        requests = [
            name for name in account.get("friend_requests", [])
            if name in state["accounts"]
        ]
        return render_template(
            "friends.html",
            account=account,
            friends=friend_list,
            requests=requests,
            invites=invites,
            counts={"requests": len(requests), "invites": len(invites)},
        )


@app.get("/friends/state")
@login_required
def friends_state():
    state = read_state()
    username = find_username(state, session.get("username", ""))
    if username is None:
        abort(401)
    account = state["accounts"][username]
    _friends, invites, _my = _friends_view(state, username, account)
    return jsonify({
        "requests": len([
            name for name in account.get("friend_requests", [])
            if name in state["accounts"]
        ]),
        "invites": len(invites),
    })


@app.post("/friends/add")
@login_required
def friends_add():
    code = request.form.get("code", "").strip()
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        account["last_seen"] = time.time()
        target_name = find_by_friend_code(state, code)
        if not code.isdigit() or len(code) != 4:
            flash("Enter a 4-digit friend code.", "error")
        elif target_name is None:
            flash("No player has that friend code.", "error")
        elif target_name == username:
            flash("That's your own code!", "error")
        elif target_name in account.get("friends", []):
            flash(f"{target_name} is already your friend.")
        elif username in state["accounts"][target_name].get(
            "friend_requests", []
        ):
            flash(f"Request already sent to {target_name}.")
        elif target_name in account.get("friend_requests", []):
            # They already asked us — adding them back accepts.
            account["friend_requests"].remove(target_name)
            account.setdefault("friends", []).append(target_name)
            state["accounts"][target_name].setdefault("friends", []).append(
                username
            )
            flash(f"You and {target_name} are now friends! 🎉")
        else:
            state["accounts"][target_name].setdefault(
                "friend_requests", []
            ).append(username)
            flash(f"Friend request sent to {target_name}.")
    return redirect(url_for("friends"))


@app.post("/friends/respond")
@login_required
def friends_respond():
    target_name = request.form.get("username", "")
    decision = request.form.get("decision", "")
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        account["last_seen"] = time.time()
        canonical = find_username(state, target_name)
        if canonical and canonical in account.get("friend_requests", []):
            account["friend_requests"].remove(canonical)
            if decision == "accept":
                if canonical not in account.setdefault("friends", []):
                    account["friends"].append(canonical)
                other = state["accounts"][canonical]
                if username not in other.setdefault("friends", []):
                    other["friends"].append(username)
                flash(f"You and {canonical} are now friends! 🎉")
            else:
                flash(f"Declined {canonical}'s request.")
    return redirect(url_for("friends"))


@app.post("/friends/remove")
@login_required
def friends_remove():
    target_name = request.form.get("username", "")
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        canonical = find_username(state, target_name)
        if canonical:
            account["friends"] = [
                name for name in account.get("friends", [])
                if name != canonical
            ]
            other = state["accounts"].get(canonical)
            if other:
                other["friends"] = [
                    name for name in other.get("friends", [])
                    if name != username
                ]
            flash(f"Removed {canonical} from your friends.")
    return redirect(url_for("friends"))


@app.get("/poker")
@login_required
def poker():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        account["last_seen"] = time.time()
        friend_list, invites, my_tables = _friends_view(
            state, username, account
        )
        return render_template(
            "poker.html",
            account=account,
            friends=friend_list,
            invites=invites,
            my_tables=my_tables,
        )


@app.post("/poker/create")
@login_required
def poker_create():
    mode = request.form.get("mode", "dealer")
    if mode not in ("dealer", "pot"):
        mode = "dealer"
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        account["last_seen"] = time.time()
        invited = [
            name for name in request.form.getlist("invite")
            if name in account.get("friends", []) and name in state["accounts"]
        ]
        table = new_poker_table(state, username, mode, invited)
        table_id = table["id"]
    return redirect(url_for("poker_table", table_id=table_id))


@app.get("/poker/table/<table_id>")
@login_required
def poker_table(table_id):
    return render_template("table.html", table_id=table_id)


@app.get("/poker/table/<table_id>/state")
@login_required
def poker_table_state(table_id):
    state = read_state()
    username = find_username(state, session.get("username", ""))
    if username is None:
        abort(401)
    table = state["tables"].get(table_id)
    if table is None:
        abort(404)
    # Refresh presence at most every 20 seconds to avoid write spam.
    if time.time() - float(
        state["accounts"][username].get("last_seen") or 0
    ) > 20:
        with state_transaction() as write_state:
            account = write_state["accounts"].get(username)
            if account:
                account["last_seen"] = time.time()
            table = write_state["tables"].get(table_id)
            if table is None:
                abort(404)
            return jsonify(table_view(write_state, table, username))
    return jsonify(table_view(state, table, username))


def _poker_action(state, table, username, account, action):
    """Mutate state for one table action or raise PokerError."""
    players = table["players"]
    phase = table["phase"]

    def require_host():
        if table["host"] != username:
            raise PokerError("Only the host can do that.")

    def require_seated():
        if username not in players:
            raise PokerError("You're not seated at this table.")

    if action == "join":
        if username in players:
            return
        if username not in table.get("invited", []):
            raise PokerError("You weren't invited to this table.")
        if phase not in ("lobby", "showdown"):
            raise PokerError("Wait for the next round to join.")
        if len(players) >= POKER_MAX_PLAYERS:
            raise PokerError("This table is full.")
        table["invited"].remove(username)
        players.append(username)
        table_log(table, f"{username} joined the table")
    elif action == "invite":
        require_host()
        if phase not in ("lobby", "showdown"):
            raise PokerError("Invite friends between rounds.")
        target = find_username(state, request.form.get("username", ""))
        if target is None or target not in account.get("friends", []):
            raise PokerError("You can only invite your friends.")
        if target in players or target in table.get("invited", []):
            raise PokerError(f"{target} is already at or invited to this table.")
        table.setdefault("invited", []).append(target)
        table_log(table, f"{username} invited {target}")
    elif action == "remove_player":
        require_host()
        if phase not in ("lobby", "showdown"):
            raise PokerError("Remove players between rounds.")
        target = find_username(state, request.form.get("username", ""))
        if target and target in players and target != table["host"]:
            players.remove(target)
            table_log(table, f"{target} was removed by the host")
    elif action == "leave":
        require_seated()
        players.remove(username)
        if phase in ("betting", "deciding") and username in table["bets"]:
            bet = table["bets"][username]
            if not bet.get("decided"):
                bet["folded"] = True
                bet["decided"] = True
            table_log(table, f"{username} left mid-round (folded)")
        else:
            table_log(table, f"{username} left the table")
        if not players:
            refund_unsettled(state, table)
            del state["tables"][table["id"]]
            return "closed"
        if table["host"] == username:
            table["host"] = players[0]
            table_log(table, f"{players[0]} is now the host")
        maybe_deal(state, table)
        maybe_showdown(state, table)
    elif action == "close":
        require_host()
        refund_unsettled(state, table)
        del state["tables"][table["id"]]
        return "closed"
    elif action == "start_round":
        require_host()
        if phase not in ("lobby", "showdown"):
            raise PokerError("A round is already in progress.")
        if table["mode"] == "pot" and len(players) < 2:
            raise PokerError(
                "Winner-takes-the-pot needs at least 2 players. "
                "Invite a friend first."
            )
        table["bets"] = {}
        table["dealer_hand"] = []
        table["dealer_hand_name"] = ""
        table["round"] = table.get("round", 0) + 1
        table["phase"] = "betting"
        table_log(table, f"Round {table['round']} — place your antes!")
    elif action == "bet":
        require_seated()
        if phase != "betting":
            raise PokerError("Betting isn't open right now.")
        if username in table["bets"]:
            raise PokerError("You already bet this round.")
        try:
            ante = round(float(request.form.get("ante", "")), 2)
            pair_plus = round(float(request.form.get("pair_plus") or 0), 2)
        except ValueError:
            raise PokerError("Invalid bet amount.")
        if ante < POKER_MIN_ANTE:
            raise PokerError(f"Minimum ante is {money(POKER_MIN_ANTE)}.")
        if pair_plus < 0:
            raise PokerError("Pair Plus can't be negative.")
        if ante + pair_plus > account["balance"]:
            raise PokerError("You don't have enough money for that bet.")
        account["balance"] = round(account["balance"] - ante - pair_plus, 2)
        table["bets"][username] = {
            "ante": ante,
            "pair_plus": pair_plus,
            "play": 0,
            "folded": False,
            "decided": False,
            "hand": [],
            "hand_name": "",
            "result": "",
            "pair_plus_result": "",
            "payout": 0,
        }
        table_log(
            table,
            f"{username} anted {money(ante)}"
            + (f" + Pair Plus {money(pair_plus)}" if pair_plus else ""),
        )
        maybe_deal(state, table)
    elif action == "deal_now":
        require_host()
        if phase != "betting":
            raise PokerError("No betting round to deal.")
        if not table["bets"]:
            raise PokerError("Nobody has bet yet.")
        if table["mode"] == "pot" and len(table["bets"]) < 2:
            raise PokerError("Pot mode needs at least 2 bettors to deal.")
        deal_poker_round(state, table)
    elif action in ("play", "fold"):
        require_seated()
        bet = table["bets"].get(username)
        if phase != "deciding" or not bet or bet.get("decided"):
            raise PokerError("Nothing to decide right now.")
        if action == "play":
            if account["balance"] < bet["ante"]:
                raise PokerError(
                    "You don't have enough left to match your ante — "
                    "you'll have to fold."
                )
            account["balance"] = round(account["balance"] - bet["ante"], 2)
            bet["play"] = bet["ante"]
            table_log(table, f"{username} plays")
        else:
            bet["folded"] = True
            table_log(table, f"{username} folds")
        bet["decided"] = True
        maybe_showdown(state, table)
    elif action == "showdown_now":
        require_host()
        if phase != "deciding":
            raise PokerError("No hand in progress.")
        for name, bet in table["bets"].items():
            if not bet.get("decided"):
                bet["folded"] = True
                bet["decided"] = True
                table_log(table, f"{name} didn't decide — auto-folded")
        settle_poker_table(state, table)
    else:
        raise PokerError("Unknown action.")


@app.post("/poker/table/<table_id>/action")
@login_required
def poker_table_action(table_id):
    action = request.form.get("action", "")
    wants_redirect = request.form.get("redirect") == "1"
    try:
        with state_transaction() as state:
            username, account = current_account(state)
            if account is None:
                session.clear()
                return redirect(url_for("login"))
            account["last_seen"] = time.time()
            table = state["tables"].get(table_id)
            if table is None:
                raise PokerError("This table no longer exists.")
            result = _poker_action(state, table, username, account, action)
            view = (
                {"closed": True}
                if result == "closed"
                else table_view(state, table, username)
            )
    except PokerError as error:
        if wants_redirect:
            flash(str(error), "error")
            return redirect(url_for("poker"))
        return jsonify({"error": str(error)}), 400
    if wants_redirect:
        return redirect(url_for("poker_table", table_id=table_id))
    return jsonify(view)


# =====================================================
# ROUTES: MESSAGES / ADMIN
# =====================================================

@app.route("/messages", methods=["GET", "POST"])
@login_required
def messages():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        if request.method == "POST":
            text = request.form.get("message", "").strip()
            if account.get("admin"):
                recipient = find_username(
                    state, request.form.get("recipient", "").strip()
                )
            else:
                recipient = "ADMIN"
            if not text:
                flash("Message cannot be empty.", "error")
            elif recipient is None:
                flash("Recipient not found.", "error")
            else:
                state["messages"].append({
                    "sender": username,
                    "recipient": recipient,
                    "message": text,
                    "read": False,
                    "date": str(date.today()),
                })
                flash("Message sent.")
                return redirect(url_for("messages"))
        if account.get("admin"):
            visible = state["messages"]
        else:
            visible = [
                msg for msg in state["messages"]
                if msg["sender"].lower() == username.lower()
                or msg["recipient"].lower() == username.lower()
            ]
        for msg in visible:
            if msg["recipient"].lower() == username.lower():
                msg["read"] = True
        return render_template(
            "messages.html", account=account, messages=list(reversed(visible))
        )


@app.route("/admin", methods=["GET", "POST"])
@login_required
def admin():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        if not account.get("admin"):
            abort(403)
        if request.method == "POST":
            target_name = find_username(state, request.form.get("username", ""))
            action = request.form.get("action", "")
            if target_name is None:
                flash("Player not found.", "error")
                return redirect(url_for("admin"))
            target = state["accounts"][target_name]
            try:
                amount = float(request.form.get("amount") or 0)
            except ValueError:
                amount = 0

            if action == "add_money" and amount > 0:
                target["balance"] += amount
                flash(f"Added {money(amount)} to {target_name}.")
            elif action == "remove_money" and amount > 0:
                target["balance"] = max(0, target["balance"] - amount)
                flash(f"Removed {money(amount)} from {target_name}.")
            elif action == "reset_balance":
                target["balance"] = 1000
                flash(f"Reset {target_name}'s balance to $1,000.")
            elif action == "give_powerup":
                item_id = request.form.get("item_id", "")
                count = int(amount) if amount >= 1 else 1
                if item_id not in POWERUPS or count > 1000:
                    flash("Invalid power-up or amount.", "error")
                elif POWERUPS[item_id]["vip_only"] and not target.get("vip"):
                    flash("That power-up can only be used by VIP members.", "error")
                else:
                    target["inventory"][item_id] = (
                        target["inventory"].get(item_id, 0) + count
                    )
                    flash(f"Gave {count} {POWERUPS[item_id]['name']} to {target_name}.")
            elif action == "grant_vip":
                if target.get("vip"):
                    flash("Player already has VIP.")
                else:
                    target["vip"] = True
                    target["vip_purchase_date"] = str(date.today())
                    flash(f"VIP granted to {target_name}.")
            elif action == "revoke_vip":
                if not target.get("vip"):
                    flash("That player does not have VIP.", "error")
                else:
                    target["vip"] = False
                    target["balance"] += 25000
                    target["vip_revocation_notice"] = (
                        "Your VIP membership has been revoked by an admin. "
                        "You have received a $25,000 refund."
                    )
                    flash(f"VIP revoked for {target_name}; $25,000 refunded.")
            elif action == "reset_password":
                new_password = request.form.get("new_password", "")
                if len(new_password) < 6:
                    flash("New password must be at least 6 characters.", "error")
                else:
                    target["password"] = hash_password(new_password)
                    target["must_reset_password"] = False
                    flash(f"Password reset for {target_name}.")
            elif action == "ban" and target_name != "ADMIN":
                target["banned"] = True
                flash(f"{target_name} banned.")
            elif action == "unban":
                target["banned"] = False
                flash(f"{target_name} unbanned.")
            elif action == "delete" and target_name != "ADMIN":
                del state["accounts"][target_name]
                state["games"].pop(target_name, None)
                cleanup_user_references(state, target_name)
                state["messages"] = [
                    msg for msg in state["messages"]
                    if msg["sender"].lower() != target_name.lower()
                    and msg["recipient"].lower() != target_name.lower()
                ]
                flash(f"{target_name} deleted.")
            else:
                flash("Invalid admin action.", "error")
            return redirect(url_for("admin"))

        return render_template(
            "admin.html",
            account=account,
            accounts=sorted(state["accounts"].items()),
            powerups=POWERUPS,
        )


# Sync the ADMIN password from the environment once at startup (if set).
try:
    sync_admin_password_from_env()
except Exception:
    # Don't prevent the web service from booting if the DB is briefly
    # unavailable; /healthz and the first request will surface the error.
    app.logger.exception("Could not sync ADMIN_PASSWORD at startup")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))
