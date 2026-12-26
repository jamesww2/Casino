
import os
import random
import hashlib
import hmac
import secrets
from datetime import date
from flask import Flask, request, session, redirect, url_for, render_template_string, jsonify
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-before-deployment")
DATABASE_URL = os.environ.get("DATABASE_URL")

VIP_PRICE = 50000
VIP_BONUS = 10000

POWERUPS = {
    "double_profit": {"name": "Double Profit", "price": 2500},
    "lucky_save": {"name": "Lucky Save", "price": 3000},
    "dealer_freeze": {"name": "Dealer Freeze", "price": 4000},
    "extra_card": {"name": "Extra Card", "price": 3500},
    "royal_double": {"name": "Royal Double", "price": 8000},
    "royal_freeze": {"name": "Royal Freeze", "price": 7000},
    "royal_rescue": {"name": "Royal Rescue", "price": 9000},
}

def db():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL has not been configured.")
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)

def current_user():
    username = session.get("username")
    if not username:
        return None
    with db() as conn:
        return conn.execute(
            "SELECT * FROM casino_accounts WHERE lower(username)=lower(%s)",
            (username,)
        ).fetchone()

def public_user(user):
    if not user:
        return None
    return {
        "username": user["username"],
        "balance": user["balance"],
        "is_admin": user["is_admin"],
        "is_vip": user["is_vip"],
        "is_banned": user["is_banned"],
    }

def password_hash(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt.encode(), 100000
    ).hex()
    return salt + "$" + digest

def password_matches(password, stored):
    try:
        salt, expected = stored.split("$", 1)
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), salt.encode(), 100000
        ).hex()
        if hmac.compare_digest(actual, expected):
            return True
        # Compatibility with the original ADMIN uppercase-password login.
        if password != password.upper():
            actual = hashlib.pbkdf2_hmac(
                "sha256", password.upper().encode(), salt.encode(), 100000
            ).hex()
            return hmac.compare_digest(actual, expected)
    except Exception:
        return False
    return False

def change_balance(conn, user, amount, kind, description):
    conn.execute(
        "UPDATE casino_accounts SET balance=balance+%s, updated_at=NOW() WHERE id=%s",
        (amount, user["id"])
    )
    conn.execute(
        """INSERT INTO casino_transactions
        (account_id, amount, transaction_type, description)
        VALUES (%s,%s,%s,%s)""",
        (user["id"], amount, kind, description)
    )

def fresh_deck():
    return [rank for rank in
            ["2","3","4","5","6","7","8","9","10","J","Q","K","A"]
            for _ in range(4)]

def card_value(card):
    return 10 if card in ("J", "Q", "K") else 11 if card == "A" else int(card)

def hand_total(hand):
    total = sum(card_value(c) for c in hand)
    aces = hand.count("A")
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total

def new_game(bet):
    deck = fresh_deck()
    random.shuffle(deck)
    return {
        "deck": deck,
        "player": [deck.pop(), deck.pop()],
        "dealer": [deck.pop(), deck.pop()],
        "bet": bet,
        "finished": False,
        "result": "",
    }

def finish_game(game, user, conn):
    player_total = hand_total(game["player"])
    dealer_total = hand_total(game["dealer"])
    bet = game["bet"]

    if player_total > 21:
        result, payout = "You busted. Dealer wins.", 0
    elif dealer_total > 21 or player_total > dealer_total:
        multiplier = 2
        if user["is_vip"]:
            multiplier *= 2
        if date.today().weekday() == 5:
            multiplier *= 1.5
        payout = int(bet * multiplier)
        result = "You won!"
    elif player_total == dealer_total:
        payout = bet
        result = "Push! Your bet was returned."
    else:
        payout = 0
        result = "Dealer wins."

    if payout:
        change_balance(conn, user, payout, "blackjack_payout", result)

    game["finished"] = True
    game["result"] = result
    game["payout"] = payout
    return game

PAGE = r"""
<!DOCTYPE html>
<html>
<head>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Royal Blackjack Casino</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#101014;color:#f8e7b0;font-family:Arial,sans-serif}
header{background:#17171d;padding:18px;text-align:center;border-bottom:2px solid #c9a64b}
h1{margin:0;color:#e7c56c}
main{max-width:850px;margin:auto;padding:16px}
.panel{background:#202027;border:1px solid #57482a;border-radius:13px;padding:17px;margin:14px 0}
input,button{padding:12px;border-radius:8px;border:0;margin:5px 0;font-size:16px}
input{width:100%;background:#eee;color:#111}
button{background:#c9a64b;color:#17130a;font-weight:bold;cursor:pointer}
button:disabled{opacity:.5}
.cards{font-size:24px;letter-spacing:5px;overflow-wrap:anywhere}
.muted{color:#aaa}
.error{color:#ff8585}
.success{color:#9ee5a3}
nav{display:flex;gap:7px;flex-wrap:wrap}
nav button{flex:1}
.hidden{display:none}
</style>
</head>
<body>
<header><h1>♛ ROYAL BLACKJACK ♛</h1><div>Premium Casino</div></header>
<main>
<div id="auth" class="panel">
<h2>Welcome</h2>
<input id="username" placeholder="Username" autocomplete="username">
<input id="password" type="password" placeholder="Password" autocomplete="current-password">
<button onclick="login()">Log In</button>
<button onclick="register()">Create Account</button>
<p id="authmsg"></p>
</div>

<div id="gamearea" class="hidden">
<div class="panel">
<h2 id="welcome"></h2>
<p>Balance: <strong id="balance">$0</strong></p>
<p id="vip"></p>
<nav>
<button onclick="show('table')">Blackjack</button>
<button onclick="show('shop')">Daily Shop</button>
<button onclick="show('leaderboard')">Leaderboard</button>
<button onclick="show('chat')">Messages</button>
<button onclick="logout()">Log Out</button>
</nav>
</div>

<section id="table" class="panel">
<h2>Blackjack Table</h2>
<input id="bet" type="number" min="1" placeholder="Your bet">
<button onclick="startGame()">Deal</button>
<h3>Dealer</h3><div id="dealer" class="cards">—</div>
<h3>You</h3><div id="player" class="cards">—</div>
<p id="result"></p>
<button id="hit" onclick="hit()">Hit</button>
<button id="stand" onclick="stand()">Stand</button>
</section>

<section id="shop" class="panel hidden">
<h2>Daily Shop</h2>
<div id="shopitems"></div>
<button onclick="buyVIP()">Purchase VIP — $50,000</button>
</section>

<section id="leaderboard" class="panel hidden">
<h2>Leaderboard</h2><div id="leaders"></div>
</section>

<section id="chat" class="panel hidden">
<h2>Messages</h2>
<input id="recipient" placeholder="Recipient username">
<input id="message" placeholder="Write a message">
<button onclick="sendMessage()">Send</button>
<div id="messages"></div>
</section>

<section id="admin" class="panel hidden">
<h2>Admin Account Options</h2>
<input id="target" placeholder="Player username">
<button onclick="adminAction('ban')">Ban / Unban</button>
<button onclick="adminAction('vip')">Give / Remove VIP</button>
<div id="adminmsg"></div>
</section>
</div>
</main>
<script>
let active=false;
async function api(path,data={}) {
 const r=await fetch('/api/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
 const j=await r.json();
 if(!r.ok) throw Error(j.error||'Something went wrong');
 return j;
}
function money(n){return '$'+Number(n).toLocaleString()}
function show(id){
 document.querySelectorAll('#gamearea section').forEach(x=>x.classList.add('hidden'));
 document.getElementById(id).classList.remove('hidden');
 if(id==='leaderboard') loadLeaderboard();
 if(id==='shop') loadShop();
 if(id==='chat') loadMessages();
}
async function login(){
 try{let j=await api('login',{username:username.value,password:password.value});enter(j.user)}
 catch(e){authmsg.textContent=e.message;authmsg.className='error'}
}
async function register(){
 try{let j=await api('register',{username:username.value,password:password.value});enter(j.user)}
 catch(e){authmsg.textContent=e.message;authmsg.className='error'}
}
function enter(u){
 auth.classList.add('hidden');gamearea.classList.remove('hidden');
 welcome.textContent='Welcome, '+u.username;
 balance.textContent=money(u.balance);
 vip.textContent=u.is_vip?'♛ VIP MEMBER':'';
 if(u.is_admin)admin.classList.remove('hidden');
 active=true;
}
async function refresh(){
 let j=await api('me');
 if(j.user){balance.textContent=money(j.user.balance)}
}
async function logout(){await api('logout');location.reload()}
async function startGame(){
 try{
 let j=await api('start',{bet:Number(bet.value)});
 renderGame(j.game);
 }catch(e){result.textContent=e.message}
}
async function hit(){
 try{renderGame((await api('hit')).game)}catch(e){result.textContent=e.message}
}
async function stand(){
 try{renderGame((await api('stand')).game)}catch(e){result.textContent=e.message}
}
function renderGame(g){
 player.textContent=g.player.join('  •  ')+'  ('+g.player_total+')';
 dealer.textContent=g.dealer.join('  •  ')+(g.finished?'  ('+g.dealer_total+')':'  •  ?');
 result.textContent=g.result||'Your move.';
 hit.disabled=stand.disabled=g.finished;
 refresh();
}
async function loadShop(){
 try{
 let j=await api('shop');
 shopitems.innerHTML=j.items.map(x=>'<div class="panel"><b>'+x.name+'</b> — '+money(x.price)+' <button onclick="buy(\''+x.id+'\')">Buy</button></div>').join('');
 }catch(e){shopitems.textContent=e.message}
}
async function buy(id){
 try{let j=await api('buy',{id});balance.textContent=money(j.balance);alert('Purchased!')}
 catch(e){alert(e.message)}
}
async function buyVIP(){
 try{let j=await api('vip');balance.textContent=money(j.balance);vip.textContent='♛ VIP MEMBER';alert('Welcome to VIP!')}
 catch(e){alert(e.message)}
}
async function loadLeaderboard(){
 try{let j=await api('leaderboard');leaders.innerHTML=j.players.map((p,i)=>(i+1)+'. '+p.username+' — '+money(p.balance)).join('<br>')}
 catch(e){leaders.textContent=e.message}
}
async function sendMessage(){
 try{await api('message',{recipient:recipient.value,message:message.value});message.value='';loadMessages()}
 catch(e){alert(e.message)}
}
async function loadMessages(){
 try{let j=await api('messages');messages.innerHTML=j.messages.map(m=>'<p><b>'+m.sender_username+'</b>: '+m.message+'</p>').join('')}
 catch(e){messages.textContent=e.message}
}
async function adminAction(action){
 try{let j=await api('admin',{action,target:target.value});adminmsg.textContent=j.message}
 catch(e){adminmsg.textContent=e.message}
}
</script>
</body>
</html>
"""

@app.get("/")
def home():
    return render_template_string(PAGE)

@app.post("/api/register")
def register():
    data = request.json or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    if len(username) < 3 or len(username) > 20:
        return jsonify(error="Username must be 3–20 characters."), 400
    if not username.replace("_", "").isalnum():
        return jsonify(error="Use only letters, numbers, and underscores."), 400
    if len(password) < 6:
        return jsonify(error="Password must be at least 6 characters."), 400
    with db() as conn:
        exists = conn.execute(
            "SELECT id FROM casino_accounts WHERE lower(username)=lower(%s)",
            (username,)
        ).fetchone()
        if exists:
            return jsonify(error="That username is already taken."), 400
        user = conn.execute(
            """INSERT INTO casino_accounts
            (username,password_hash,balance,is_admin,is_banned,is_vip,inventory,shop_purchases)
            VALUES (%s,%s,1000,FALSE,FALSE,FALSE,%s,%s) RETURNING *""",
            (username,password_hash(password),Jsonb({}),Jsonb({}))
        ).fetchone()
    session["username"] = user["username"]
    return jsonify(user=public_user(user))

@app.post("/api/login")
def login():
    data = request.json or {}
    with db() as conn:
        user = conn.execute(
            "SELECT * FROM casino_accounts WHERE lower(username)=lower(%s)",
            (str(data.get("username","")).strip(),)
        ).fetchone()
        if not user or not password_matches(str(data.get("password","")),user["password_hash"]):
            return jsonify(error="Incorrect username or password."), 401
        if user["is_banned"]:
            return jsonify(error="This account has been banned."), 403
        session["username"] = user["username"]
        today = date.today()
        if user["last_bonus"] != today:
            bonus = 2500 if user["is_vip"] else 500
            change_balance(conn,user,bonus,"daily_bonus","Daily login bonus")
            conn.execute(
                "UPDATE casino_accounts SET last_bonus=%s WHERE id=%s",
                (today,user["id"])
            )
        conn.execute(
            "UPDATE casino_accounts SET last_login=NOW() WHERE id=%s",
            (user["id"],)
        )
        user = conn.execute(
            "SELECT * FROM casino_accounts WHERE id=%s",(user["id"],)
        ).fetchone()
    return jsonify(user=public_user(user))

@app.post("/api/me")
def me():
    user = current_user()
    if not user:
        return jsonify(user=None)
    return jsonify(user=public_user(user))

@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)

@app.post("/api/start")
def start():
    user = current_user()
    if not user:
        return jsonify(error="Log in first."),401
    bet = (request.json or {}).get("bet",0)
    try:
        bet = int(bet)
    except Exception:
        return jsonify(error="Enter a valid bet."),400
    if bet < 1 or bet > user["balance"]:
        return jsonify(error="Your bet must be within your balance."),400
    game = new_game(bet)
    with db() as conn:
        change_balance(conn,user,-bet,"blackjack_bet","Blackjack bet")
        conn.execute(
            """INSERT INTO blackjack_games(account_id,status,bet,state)
            VALUES (%s,'active',%s,%s)""",
            (user["id"],bet,Jsonb(game))
        )
    session["game"] = game
    return jsonify(game=game_view(game))

def game_view(game):
    return {
        "player":game["player"],
        "dealer":game["dealer"] if game["finished"] else [game["dealer"][0],"?"],
        "player_total":hand_total(game["player"]),
        "dealer_total":hand_total(game["dealer"]) if game["finished"] else None,
        "finished":game["finished"],
        "result":game["result"],
    }

def save_game(game,user):
    with db() as conn:
        row=conn.execute(
            """SELECT id FROM blackjack_games
            WHERE account_id=%s AND status='active'
            ORDER BY created_at DESC LIMIT 1""",(user["id"],)
        ).fetchone()
        if row:
            conn.execute(
                "UPDATE blackjack_games SET status=%s,state=%s,payout=%s,updated_at=NOW() WHERE id=%s",
                ("finished" if game["finished"] else "active",Jsonb(game),game.get("payout",0),row["id"])
            )

@app.post("/api/hit")
def hit():
    user=current_user()
    game=session.get("game")
    if not user or not game or game["finished"]:
        return jsonify(error="No active game."),400
    game["player"].append(game["deck"].pop())
    if hand_total(game["player"])>21:
        with db() as conn:
            game=finish_game(game,user,conn)
        save_game(game,user)
    session["game"]=game
    return jsonify(game=game_view(game))

@app.post("/api/stand")
def stand():
    user=current_user()
    game=session.get("game")
    if not user or not game or game["finished"]:
        return jsonify(error="No active game."),400
    while hand_total(game["dealer"])<17:
        game["dealer"].append(game["deck"].pop())
    with db() as conn:
        game=finish_game(game,user,conn)
    save_game(game,user)
    session["game"]=game
    return jsonify(game=game_view(game))

@app.post("/api/shop")
def shop():
    user=current_user()
    if not user:
        return jsonify(error="Log in first."),401
    items=[]
    for key,value in POWERUPS.items():
        if key.startswith("royal_") and not user["is_vip"]:
            continue
        price=int(value["price"]*.7) if user["is_vip"] else value["price"]
        items.append({"id":key,"name":value["name"],"price":price})
    return jsonify(items=items)

@app.post("/api/buy")
def buy():
    user=current_user()
    if not user:
        return jsonify(error="Log in first."),401
    key=(request.json or {}).get("id")
    item=POWERUPS.get(key)
    if not item or (key.startswith("royal_") and not user["is_vip"]):
        return jsonify(error="That item is unavailable."),400
    price=int(item["price"]*.7) if user["is_vip"] else item["price"]
    inventory=user["inventory"] or {}
    if user["balance"]<price:
        return jsonify(error="Not enough money."),400
    inventory[key]=inventory.get(key,0)+1
    with db() as conn:
        change_balance(conn,user,-price,"shop_purchase",item["name"])
        conn.execute(
            "UPDATE casino_accounts SET inventory=%s WHERE id=%s",
            (Jsonb(inventory),user["id"])
        )
    return jsonify(balance=user["balance"]-price)

@app.post("/api/vip")
def vip():
    user=current_user()
    if not user:
        return jsonify(error="Log in first."),401
    if user["is_vip"]:
        return jsonify(error="You are already VIP."),400
    if user["balance"]<VIP_PRICE:
        return jsonify(error="You need $50,000 to purchase VIP."),400
    with db() as conn:
        change_balance(conn,user,-VIP_PRICE,"vip_purchase","VIP membership")
        change_balance(conn,user,VIP_BONUS,"vip_bonus","VIP purchase bonus")
        conn.execute(
            "UPDATE casino_accounts SET is_vip=TRUE,vip_purchase_date=NOW() WHERE id=%s",
            (user["id"],)
        )
    return jsonify(balance=user["balance"]-VIP_PRICE+VIP_BONUS)

@app.post("/api/leaderboard")
def leaderboard():
    if not current_user():
        return jsonify(error="Log in first."),401
    with db() as conn:
        players=conn.execute(
            """SELECT username,balance FROM casino_accounts
            WHERE is_banned=FALSE ORDER BY balance DESC LIMIT 20"""
        ).fetchall()
    return jsonify(players=players)

@app.post("/api/message")
def message():
    user=current_user()
    data=request.json or {}
    recipient=str(data.get("recipient","")).strip()
    content=str(data.get("message","")).strip()
    if not user:
        return jsonify(error="Log in first."),401
    if not recipient or not content or len(content)>500:
        return jsonify(error="Enter a recipient and a message under 500 characters."),400
    with db() as conn:
        target=conn.execute(
            "SELECT username FROM casino_accounts WHERE lower(username)=lower(%s)",
            (recipient,)
        ).fetchone()
        if not target:
            return jsonify(error="Player not found."),404
        conn.execute(
            """INSERT INTO casino_messages(sender_username,recipient_username,message)
            VALUES (%s,%s,%s)""",(user["username"],target["username"],content)
        )
    return jsonify(ok=True)

@app.post("/api/messages")
def messages():
    user=current_user()
    if not user:
        return jsonify(error="Log in first."),401
    with db() as conn:
        rows=conn.execute(
            """SELECT sender_username,recipient_username,message,created_at
            FROM casino_messages
            WHERE lower(sender_username)=lower(%s)
               OR lower(recipient_username)=lower(%s)
            ORDER BY created_at DESC LIMIT 50""",
            (user["username"],user["username"])
        ).fetchall()
    return jsonify(messages=[
        {**r,"created_at":r["created_at"].isoformat()} for r in rows
    ])

@app.post("/api/admin")
def admin():
    user=current_user()
    data=request.json or {}
    if not user or not user["is_admin"]:
        return jsonify(error="Admin access required."),403
    target_name=str(data.get("target","")).strip()
    action=data.get("action")
    if not target_name or action not in ("ban","vip"):
        return jsonify(error="Choose a player and valid action."),400
    with db() as conn:
        target=conn.execute(
            "SELECT * FROM casino_accounts WHERE lower(username)=lower(%s)",
            (target_name,)
        ).fetchone()
        if not target:
            return jsonify(error="Player not found."),404
        if target["id"]==user["id"]:
            return jsonify(error="You cannot change your own account here."),400
        if action=="ban":
            conn.execute(
                "UPDATE casino_accounts SET is_banned=NOT is_banned WHERE id=%s",
                (target["id"],)
            )
            return jsonify(message="Ban status changed.")
        conn.execute(
            "UPDATE casino_accounts SET is_vip=NOT is_vip WHERE id=%s",
            (target["id"],)
        )
    return jsonify(message="VIP status changed.")
@app.route("/setup-admin", methods=["GET", "POST"])
def setup_admin():
    setup_token = os.environ.get("ADMIN_SETUP_TOKEN")

    if not setup_token:
        return "Admin setup is not enabled. Add ADMIN_SETUP_TOKEN in Render first.", 503

    if request.method == "GET":
        return render_template_string("""
        <!doctype html>
        <html>
        <head>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>Royal Casino Admin Setup</title>
        <style>
        body{background:#101014;color:#f8e7b0;font-family:Arial;max-width:520px;margin:40px auto;padding:20px}
        input,button{box-sizing:border-box;width:100%;padding:13px;margin:8px 0;border-radius:8px}
        button{background:#c9a64b;font-weight:bold}
        </style>
        </head>
        <body>
        <h2>♛ One-time Admin Setup</h2>
        <p>Create your player account on the main website first. Then enter your username and private setup key here.</p>
        <form method="post">
        <input name="username" placeholder="Your registered username" required>
        <input name="token" type="password" placeholder="Private setup key" required>
        <button type="submit">Make This Account Admin</button>
        </form>
        </body>
        </html>
        """)

    supplied = request.form.get("token", "")
    username = request.form.get("username", "").strip()

    if not hmac.compare_digest(supplied, setup_token):
        return "Invalid setup key.", 403

    if not username:
        return "Enter your registered username.", 400

    with db() as conn:
        existing_admin = conn.execute(
            "SELECT id FROM casino_accounts WHERE is_admin=TRUE LIMIT 1"
        ).fetchone()

        if existing_admin:
            return "Admin setup has already been completed.", 409

        target = conn.execute(
            "SELECT id, username FROM casino_accounts WHERE lower(username)=lower(%s)",
            (username,)
        ).fetchone()

        if not target:
            return "That account does not exist. Create your account on the home page first.", 404

        conn.execute(
            "UPDATE casino_accounts SET is_admin=TRUE WHERE id=%s",
            (target["id"],)
        )

        conn.execute(
            """INSERT INTO casino_transactions
            (account_id, amount, transaction_type, description)
            VALUES (%s,0,'admin_setup','Initial administrator enabled')""",
            (target["id"],)
        )

    return "Admin setup complete. Return to the home page, log in again, and your admin menu will appear."
if __name__ == "__main__":
    app.run(host="0.0.0.0",port=int(os.environ.get("PORT",5000)))
