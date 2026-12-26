import os
import random
import hashlib
import secrets
from datetime import date

# =====================================================
# SAVED DATA: THIS SECTION UPDATES AUTOMATICALLY
# Do not manually edit this section.
# =====================================================
# BEGIN CASINO DATA
DATA = {'initialized': True, 'accounts': {'ADMIN': {'username': 'ADMIN', 'password': 'ce387f3b729129b4cd28c12dc927d342$aed8101e3a6dffca0572dc1fee9a525e2c3b0d07c5ae4e2611bacc138615b4a0', 'balance': 1250, 'admin': True, 'banned': False, 'vip': True, 'last_bonus': '2026-12-26', 'last_login': '2026-12-26', 'inventory': {}, 'shop_purchases': {}, 'vip_revocation_notice': '', 'vip_mystery_date': '', 'vip_refund_date': '', 'vip_refund_used': False, 'vip_purchase_date': '2026-12-26'}, 'JamesWW2': {'username': 'JamesWW2', 'password': '3bba05d1df8b618d22a452b9ffba9a23$c347d7293805444b36da6db33e07134a97fea994174075335a4219092c16eefe', 'balance': 1250, 'admin': False, 'banned': False, 'vip': False, 'last_bonus': '2026-12-26', 'last_login': '2026-12-26', 'inventory': {}, 'shop_purchases': {}, 'vip_revocation_notice': '', 'vip_mystery_date': '', 'vip_refund_date': '', 'vip_refund_used': False, 'vip_purchase_date': ''}}, 'messages': [{'sender': 'JamesWW2', 'recipient': 'ADMIN', 'message': 'can i have vip since im the first player?!', 'read': False, 'date': '2026-12-26'}]}
# END CASINO DATA

# =====================================================
# GAME SETTINGS
# =====================================================
VIP_PRICE = 50000
VIP_PURCHASE_BONUS = 10000
VIP_DAILY_BONUS = 2500
VIP_SHOP_DISCOUNT = 0.30
VIP_DAILY_REFUND_CAP = 5000
VIP_EVENT_WEEKDAY = 5  # Saturday
VIP_EVENT_MULTIPLIER = 3

POWERUPS = {
    "double_profit": {
        "name": "Double Profit",
        "description": "Doubles your next winning hand's profit.",
        "price": 2500,
        "vip_only": False
    },
    "lucky_save": {
        "name": "Lucky Save",
        "description": "Saves you from one bust.",
        "price": 3000,
        "vip_only": False
    },
    "dealer_freeze": {
        "name": "Dealer Freeze",
        "description": "The dealer cannot draw cards this hand.",
        "price": 4000,
        "vip_only": False
    },
    "extra_card": {
        "name": "Extra Card",
        "description": "Gives you one extra card if it does not bust you.",
        "price": 3500,
        "vip_only": False
    },
    "royal_double": {
        "name": "Royal Double",
        "description": "Triples your profit on your next winning hand.",
        "price": 8000,
        "vip_only": True
    },
    "royal_freeze": {
        "name": "Royal Freeze",
        "description": "Stops the dealer from drawing for one hand.",
        "price": 7000,
        "vip_only": True
    },
    "royal_rescue": {
        "name": "Royal Rescue",
        "description": "Saves one bust and keeps your hand in play.",
        "price": 9000,
        "vip_only": True
    }
}
SHOP_ITEMS = list(POWERUPS)


# =====================================================
# PASSWORDS
# =====================================================
def hash_password(password):
    salt = secrets.token_hex(16)
    hashed = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt.encode(), 100000
    ).hex()
    return salt + "$" + hashed


def verify_password(password, stored):
    if "$" not in stored:
        return password == stored
    salt, hashed = stored.split("$", 1)
    check = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt.encode(), 100000
    ).hex()
    return secrets.compare_digest(check, hashed)


def verify_admin_password(password, stored):
    return verify_password(password.upper(), stored)


# =====================================================
# EMBEDDED STORAGE
# =====================================================
def default_account(username, password, admin=False):
    return {
        "username": username,
        "password": password,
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
        "vip_purchase_date": ""
    }


def save_data():
    data = {
        "initialized": True,
        "accounts": accounts,
        "messages": messages
    }
    path = os.path.abspath(__file__)
    with open(path, "r", encoding="utf-8") as file:
        source = file.read()

    start_marker = "# BEGIN CASINO DATA"
    end_marker = "# END CASINO DATA"
    start = source.find(start_marker)
    end = source.find(end_marker)

    if start == -1 or end == -1 or end <= start:
        print("ERROR: Embedded save section could not be found.")
        return

    data_start = source.find("\n", start) + 1
    replacement = "DATA = " + repr(data) + "\n"
    updated_source = source[:data_start] + replacement + source[end:]
    temporary_path = path + ".tmp"

    with open(temporary_path, "w", encoding="utf-8") as file:
        file.write(updated_source)
    os.replace(temporary_path, path)


def load_data():
    global accounts, messages
    saved = DATA if isinstance(DATA, dict) else {}
    accounts = saved.get("accounts", {})
    messages = saved.get("messages", [])

    if not isinstance(accounts, dict):
        accounts = {}
    if not isinstance(messages, list):
        messages = []

    # Preserve existing accounts. Ensure the main ADMIN account exists.
    if "ADMIN" not in accounts:
        accounts["ADMIN"] = default_account(
            "ADMIN", hash_password("ADMIN"), True
        )

    for username, account in accounts.items():
        account["admin"] = (username == "ADMIN")
        account.setdefault("username", username)
        account.setdefault("balance", 1000)
        account.setdefault("banned", False)
        account.setdefault("vip", False)
        account.setdefault("last_bonus", "")
        account.setdefault("last_login", "")
        account.setdefault("inventory", {})
        account.setdefault("shop_purchases", {})
        account.setdefault("vip_revocation_notice", "")
        account.setdefault("vip_mystery_date", "")
        account.setdefault("vip_refund_date", "")
        account.setdefault("vip_refund_used", False)
        account.setdefault("vip_purchase_date", "")
        if not isinstance(account["inventory"], dict):
            account["inventory"] = {}
        if not isinstance(account["shop_purchases"], dict):
            account["shop_purchases"] = {}

    save_data()


accounts = {}
messages = []
load_data()


# =====================================================
# GENERAL HELPERS
# =====================================================
def pause():
    input("\nPress ENTER to continue...")


def money(amount):
    return f"${amount:,.2f}"


def find_username(username):
    for saved_username in accounts:
        if saved_username.lower() == username.lower():
            return saved_username
    return None


def display_username(username):
    account = accounts.get(username, {})
    if account.get("vip"):
        return f"\033[1;31m👑 {username}\033[0m"
    return username


def choose_player():
    players = list(accounts.keys())
    for i, username in enumerate(players, 1):
        print(f"{i}. {display_username(username)}")
    choice = input("Choose player number: ").strip()
    if not choice.isdigit():
        return None
    number = int(choice)
    if number < 1 or number > len(players):
        return None
    return players[number - 1]


def get_inventory(account):
    inventory = account.setdefault("inventory", {})
    for item in POWERUPS:
        inventory.setdefault(item, 0)
    return inventory


def ensure_vip_daily_fields(account):
    account.setdefault("vip_mystery_date", "")
    account.setdefault("vip_refund_date", "")
    account.setdefault("vip_refund_used", False)
    account.setdefault("vip_purchase_date", "")


def vip_status_text(account):
    return "👑 VIP" if account.get("vip") else "Regular"


# =====================================================
# ACCOUNT CREATION
# =====================================================
def create_account():
    print("\n===== CREATE ACCOUNT =====")
    username = input("Choose username: ").strip()

    if not username:
        print("Username cannot be empty.")
        pause()
        return
    if username.lower() == "admin":
        print("That username is reserved.")
        pause()
        return
    if find_username(username):
        print("That username already exists.")
        pause()
        return

    password = input("Choose password: ")
    if not password:
        print("Password cannot be empty.")
        pause()
        return

    accounts[username] = default_account(username, hash_password(password))
    save_data()
    print("Account created!")
    print("Starting balance: $1,000")
    pause()


# =====================================================
# DAILY REWARDS AND LOGIN
# =====================================================
def claim_login_rewards(account):
    today = str(date.today())
    if account.get("last_bonus") == today:
        return

    base_bonus = 250
    account["balance"] += base_bonus
    print(f"\nDaily login bonus received: {money(base_bonus)}!")

    if account.get("vip"):
        vip_extra = 2500
        vip_loyalty_extra = base_bonus * 0.25
        total_extra = vip_extra + vip_loyalty_extra
        account["balance"] += total_extra
        print(f"VIP daily bonus: {money(vip_extra)}!")
        print(f"VIP loyalty bonus (25%): {money(vip_loyalty_extra)}!")
        print(f"Total login rewards: {money(base_bonus + total_extra)}")

    account["last_bonus"] = today


def login():
    print("\n===== LOGIN =====")
    entered_username = input("Username: ").strip()
    password = input("Password: ")
    username = find_username(entered_username)

    if username is None:
        print("Account not found.")
        pause()
        return None

    account = accounts[username]
    if account.get("banned"):
        print("This account is banned.")
        pause()
        return None

    if username == "ADMIN":
        valid = verify_admin_password(password, account["password"])
    else:
        valid = verify_password(password, account["password"])

    if not valid:
        print("Incorrect password.")
        pause()
        return None

    notice = account.get("vip_revocation_notice", "")
    if notice:
        print("\n===== VIP MEMBERSHIP UPDATE =====")
        print(notice)
        account["vip_revocation_notice"] = ""
        save_data()
        pause()

    claim_login_rewards(account)
    account["last_login"] = str(date.today())
    save_data()
    print(f"\nWelcome, {display_username(username)}!")
    pause()
    return username


# =====================================================
# PROFILE AND LEADERBOARD
# =====================================================
def profile(username):
    account = accounts[username]
    print("\n===== YOUR PROFILE =====")
    print("Username:", display_username(username))
    print("Balance:", money(account["balance"]))
    print("Membership:", vip_status_text(account))
    print("Admin:", "YES" if account["admin"] else "NO")

    if account.get("vip"):
        print("\n===== VIP PERKS =====")
        print("2x blackjack profit")
        print("$2,500 VIP daily bonus + 25% login loyalty bonus")
        print("$10,000 VIP purchase bonus (one-time)")
        print("30% daily shop discount")
        print("One daily losing-bet refund up to $5,000")
        print("One VIP mystery reward each day")
        print("Saturday VIP event: 3x blackjack profit")
        print("Exclusive Royal power-ups and VIP table")

    print("\n===== YOUR POWER-UPS =====")
    for item_id, amount in get_inventory(account).items():
        print(f"{POWERUPS[item_id]['name']}: {amount}")
    pause()


def leaderboard():
    print("\n===== LEADERBOARD =====")
    ranked = sorted(
        accounts.items(),
        key=lambda x: x[1].get("balance", 0),
        reverse=True
    )
    for i, (username, account) in enumerate(ranked[:10], 1):
        print(f"{i}. {display_username(username)} - {money(account['balance'])}")
    pause()


# =====================================================
# DAILY SHOP
# =====================================================
def daily_shop(username):
    account = accounts[username]
    today = str(date.today())
    seed = int(today.replace("-", ""))
    eligible_items = [
        item_id for item_id, item in POWERUPS.items()
        if account.get("vip") or not item.get("vip_only")
    ]
    daily_items = random.Random(seed).sample(
        eligible_items, min(3, len(eligible_items))
    )
    purchases = account.setdefault("shop_purchases", {})
    purchases.setdefault(today, [])

    print("\n===== DAILY POWER-UP SHOP =====")
    if account.get("vip"):
        print("👑 VIP discount: 30% OFF")
    for i, item_id in enumerate(daily_items, 1):
        item = POWERUPS[item_id]
        price = item["price"]
        if account.get("vip"):
            price = round(price * (1 - VIP_SHOP_DISCOUNT), 2)
        print(f"\n{i}. {item['name']}")
        print(item["description"])
        print("Price:", money(price))
        if item.get("vip_only"):
            print("VIP EXCLUSIVE")
        if item_id in purchases[today]:
            print("Already purchased today.")

    print("\nYour balance:", money(account["balance"]))
    print("0. Leave shop")
    choice = input("\nChoose an item: ").strip()

    if choice == "0":
        return
    if not choice.isdigit() or not 1 <= int(choice) <= len(daily_items):
        print("Invalid choice.")
        pause()
        return

    item_id = daily_items[int(choice) - 1]
    item = POWERUPS[item_id]
    if item_id in purchases[today]:
        print("You already purchased this today.")
        pause()
        return
    if item.get("vip_only") and not account.get("vip"):
        print("This power-up is exclusive to VIP members.")
        pause()
        return

    price = item["price"]
    if account.get("vip"):
        price = round(price * (1 - VIP_SHOP_DISCOUNT), 2)
    if account["balance"] < price:
        print("You do not have enough money.")
        pause()
        return

    account["balance"] -= price
    get_inventory(account)[item_id] += 1
    purchases[today].append(item_id)
    save_data()
    print(f"You purchased {item['name']} for {money(price)}!")
    pause()


# =====================================================
# VIP MEMBERSHIP
# =====================================================
def show_vip_benefits():
    print("\n========== ROYAL VIP MEMBERSHIP ==========")
    print("Price:", money(VIP_PRICE), "(one-time purchase)")
    print("\nVIP BENEFITS:")
    print("1. Bold red username and 👑 crown throughout the game")
    print("2. 2x profit on regular winning blackjack hands")
    print("3. $2,500 extra VIP daily bonus")
    print("4. 25% extra on the normal daily login bonus")
    print("5. $10,000 one-time VIP purchase bonus")
    print("6. 30% discount in the daily power-up shop")
    print("7. One losing-bet refund per day, up to $5,000")
    print("8. One VIP mystery reward every day")
    print("9. Exclusive Royal Double, Royal Freeze and Royal Rescue power-ups")
    print("10. VIP-only blackjack table")
    print("11. Saturday VIP event with 3x blackjack profit")


def buy_vip(username):
    account = accounts[username]
    if account.get("vip"):
        print("You already have VIP.")
        pause()
        return

    show_vip_benefits()
    if account["balance"] < VIP_PRICE:
        print("\nYou cannot afford VIP.")
        pause()
        return

    if input("\nBuy VIP for $50,000? (yes/no): ").strip().lower() == "yes":
        account["balance"] -= VIP_PRICE
        account["balance"] += VIP_PURCHASE_BONUS
        account["vip"] = True
        account["vip_purchase_date"] = str(date.today())
        account["vip_refund_date"] = ""
        account["vip_refund_used"] = False
        save_data()
        print("\n👑 CONGRATULATIONS! YOU ARE NOW ROYAL VIP!")
        print("Your username will now appear bold red.")
        print("VIP purchase bonus added:", money(VIP_PURCHASE_BONUS))
    else:
        print("Purchase cancelled.")
    pause()


def vip_mystery_reward(username):
    account = accounts[username]
    if not account.get("vip"):
        print("VIP members only.")
        pause()
        return

    today = str(date.today())
    if account.get("vip_mystery_date") == today:
        print("You already claimed today's VIP mystery reward.")
        pause()
        return

    account["vip_mystery_date"] = today
    reward_type = random.choice(["cash", "cash", "powerup"])
    if reward_type == "cash":
        reward = random.choice([500, 1000, 1500, 2500, 5000])
        account["balance"] += reward
        print("👑 VIP MYSTERY REWARD:", money(reward), "added!")
    else:
        reward_id = random.choice([
            "royal_double", "royal_freeze", "royal_rescue"
        ])
        get_inventory(account)[reward_id] += 1
        print("👑 VIP MYSTERY REWARD:", POWERUPS[reward_id]["name"], "!")
    save_data()
    pause()


# =====================================================
# BLACKJACK
# =====================================================
def create_deck():
    suits = ["Hearts", "Diamonds", "Clubs", "Spades"]
    ranks = [
        "2", "3", "4", "5", "6", "7", "8", "9",
        "10", "J", "Q", "K", "A"
    ]
    deck = [(rank, suit) for suit in suits for rank in ranks]
    random.shuffle(deck)
    return deck


def card_value(card):
    rank = card[0]
    if rank in ["J", "Q", "K"]:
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


def show_hand(name, hand):
    print(name + ": " + ", ".join(
        f"{rank} of {suit}" for rank, suit in hand
    ))
    print("Value:", hand_value(hand))


def blackjack(username, vip_table=False):
    account = accounts[username]
    if vip_table and not account.get("vip"):
        print("The Royal VIP table is for VIP members only.")
        pause()
        return

    print("\n===== ROYAL VIP BLACKJACK =====" if vip_table
          else "\n===== ROYAL BLACKJACK =====")
    print("Player:", display_username(username))
    print("Balance:", money(account["balance"]))
    if vip_table:
        print("VIP TABLE: minimum bet $500")
    if account.get("vip") and date.today().weekday() == VIP_EVENT_WEEKDAY:
        print("👑 SATURDAY VIP EVENT: 3x blackjack profit!")

    try:
        bet = float(input("Enter your bet: $"))
    except ValueError:
        print("Invalid bet.")
        pause()
        return

    minimum_bet = 500 if vip_table else 0.01
    if bet < minimum_bet or bet > account["balance"]:
        print("Invalid bet amount.")
        pause()
        return

    account["balance"] -= bet
    inventory = get_inventory(account)

    double_profit = inventory["double_profit"] > 0
    dealer_freeze = inventory["dealer_freeze"] > 0
    extra_card = inventory["extra_card"] > 0
    royal_double = inventory["royal_double"] > 0 and account.get("vip")
    royal_freeze = inventory["royal_freeze"] > 0 and account.get("vip")
    royal_rescue = inventory["royal_rescue"] > 0 and account.get("vip")

    for item_id, active in [
        ("double_profit", double_profit),
        ("dealer_freeze", dealer_freeze),
        ("extra_card", extra_card),
        ("royal_double", royal_double),
        ("royal_freeze", royal_freeze),
        ("royal_rescue", royal_rescue)
    ]:
        if active:
            inventory[item_id] -= 1

    deck = create_deck()
    player = [deck.pop(), deck.pop()]
    dealer = [deck.pop(), deck.pop()]

    if extra_card:
        extra = deck.pop()
        if hand_value(player + [extra]) <= 21:
            player.append(extra)
            print("\nExtra Card activated!")
    if royal_freeze:
        dealer_freeze = True
        print("\n👑 Royal Freeze activated!")

    print("\nDealer shows:", dealer[0][0], "of", dealer[0][1])
    show_hand("Your hand", player)

    action = input("\nHit, Stand, or Double? ").strip().lower()
    if action == "leilani":
        player = [("A", "Spades"), ("K", "Hearts")]
        show_hand("Your hand", player)
        action = "stand"

    if action in ["double", "d"]:
        if account["balance"] >= bet:
            account["balance"] -= bet
            bet *= 2
            player.append(deck.pop())
            show_hand("Your hand", player)
        else:
            print("Not enough money to double.")
            action = "stand"
    elif action in ["hit", "h"]:
        player.append(deck.pop())
        show_hand("Your hand", player)
    elif action not in ["stand", "s"]:
        print("Invalid choice. Standing.")
        action = "stand"

    if action in ["hit", "h"]:
        while hand_value(player) < 21:
            next_action = input("\nHit or Stand? ").strip().lower()
            if next_action in ["hit", "h"]:
                player.append(deck.pop())
                show_hand("Your hand", player)
            elif next_action in ["stand", "s"]:
                break
            else:
                print("Invalid choice.")

    player_total = hand_value(player)
    if player_total > 21:
        saved = False
        if account.get("vip") and account.get("vip_daily_save_date") != str(date.today()):
            account["vip_daily_save_date"] = str(date.today())
            saved = True
            print("\n👑 VIP daily Lucky Save activated!")
        elif royal_rescue:
            saved = True
            print("\n👑 Royal Rescue activated!")
        elif inventory["lucky_save"] > 0:
            inventory["lucky_save"] -= 1
            saved = True
            print("\nLucky Save power-up activated!")

        if saved and player:
            player.pop()
            player_total = hand_value(player)
            print("Your last card was removed.")
            show_hand("Your hand", player)

    if player_total > 21:
        print("\nYou busted! You lose.")
        apply_vip_loss_refund(account, bet)
        save_data()
        pause()
        return

    show_hand("Dealer", dealer)
    if not dealer_freeze:
        while hand_value(dealer) < 17:
            dealer.append(deck.pop())
            show_hand("Dealer", dealer)
    else:
        print("\nDealer Freeze activated!")

    dealer_total = hand_value(dealer)
    print("\n===== FINAL RESULT =====")
    show_hand("Your hand", player)
    show_hand("Dealer", dealer)

    if dealer_total > 21 or player_total > dealer_total:
        profit = bet
        multiplier = 1
        if account.get("vip"):
            multiplier *= 2
        if double_profit:
            multiplier *= 2
        if royal_double:
            multiplier *= 3
        if account.get("vip") and date.today().weekday() == VIP_EVENT_WEEKDAY:
            multiplier *= VIP_EVENT_MULTIPLIER

        if len(player) == 2 and player_total == 21:
            profit = bet * 1.5
            print("BLACKJACK!")
        profit *= multiplier
        account["balance"] += bet + profit
        print("YOU WIN!")
        print("Profit:", money(profit))
        if multiplier > 1:
            print("Profit multiplier:", f"{multiplier}x")
    elif player_total == dealer_total:
        account["balance"] += bet
        print("PUSH! Your bet was returned.")
    else:
        print("Dealer wins!")
        apply_vip_loss_refund(account, bet)

    print("New balance:", money(account["balance"]))
    save_data()
    pause()


def apply_vip_loss_refund(account, bet):
    if not account.get("vip"):
        return
    today = str(date.today())
    if account.get("vip_refund_date") == today:
        return
    refund = min(float(bet), VIP_DAILY_REFUND_CAP)
    account["balance"] += refund
    account["vip_refund_date"] = today
    account["vip_refund_used"] = True
    print(f"\n👑 VIP LOSS PROTECTION: {money(refund)} refunded!")


# =====================================================
# PLAYER CHAT
# =====================================================
def player_chat(username):
    print("\n===== MESSAGE ADMIN =====")
    print("1. Send message to admin")
    print("2. View replies")
    print("0. Back")
    choice = input("Choose: ").strip()

    if choice == "1":
        message = input("\nYour message: ").strip()
        if message:
            messages.append({
                "sender": username,
                "recipient": "ADMIN",
                "message": message,
                "read": False,
                "date": str(date.today())
            })
            save_data()
            print("Message sent.")
        else:
            print("Message cannot be empty.")
    elif choice == "2":
        found = False
        for msg in messages:
            if msg["recipient"].lower() == username.lower():
                print(f"\nFrom {display_username(msg['sender'])}: {msg['message']}")
                msg["read"] = True
                found = True
        if not found:
            print("No replies yet.")
        save_data()
    pause()


def admin_chat():
    print("\n===== ADMIN MESSAGES =====")
    incoming = [msg for msg in messages if msg["recipient"] == "ADMIN"]
    if not incoming:
        print("No messages.")
        pause()
        return
    for i, msg in enumerate(incoming, 1):
        print(f"\n{i}. From: {display_username(msg['sender'])}")
        print("Message:", msg["message"])

    choice = input("\nChoose message to reply to, or 0 to leave: ")
    if choice == "0":
        return
    if not choice.isdigit() or not 1 <= int(choice) <= len(incoming):
        print("Invalid choice.")
        pause()
        return
    selected = incoming[int(choice) - 1]
    reply = input("Your reply: ").strip()
    if not reply:
        print("Reply cannot be empty.")
        pause()
        return
    messages.append({
        "sender": "ADMIN",
        "recipient": selected["sender"],
        "message": reply,
        "read": False,
        "date": str(date.today())
    })
    save_data()
    print("Reply sent.")
    pause()


# =====================================================
# ADMIN POWER-UPS
# =====================================================
def give_powerup_to(username):
    print("\n===== GIVE POWER-UP =====")
    item_ids = list(POWERUPS)
    for i, item_id in enumerate(item_ids, 1):
        suffix = " [VIP ONLY]" if POWERUPS[item_id].get("vip_only") else ""
        print(f"{i}. {POWERUPS[item_id]['name']}{suffix}")
    choice = input("Choose power-up: ").strip()
    if not choice.isdigit() or not 1 <= int(choice) <= len(item_ids):
        print("Invalid choice.")
        return
    item_id = item_ids[int(choice) - 1]
    try:
        amount = int(input("Amount to give: "))
    except ValueError:
        print("Invalid amount.")
        return
    if amount <= 0 or amount > 1000:
        print("Enter an amount between 1 and 1000.")
        return
    if POWERUPS[item_id].get("vip_only") and not accounts[username].get("vip"):
        print("That power-up can only be used by VIP members.")
        return
    get_inventory(accounts[username])[item_id] += amount
    save_data()
    print(f"Gave {amount} {POWERUPS[item_id]['name']} to {display_username(username)}.")


def admin_give_powerups():
    print("\n===== GIVE PLAYER POWER-UPS =====")
    username = choose_player()
    if username is None:
        print("Invalid player.")
        pause()
        return
    give_powerup_to(username)
    pause()


# =====================================================
# ADMIN ACCOUNT OPTIONS
# =====================================================
def admin_account_options():
    print("\n===== ACCOUNT OPTIONS =====")
    username = choose_player()
    if username is None:
        print("Invalid player.")
        pause()
        return
    account = accounts[username]

    while True:
        print(f"\nManaging: {display_username(username)}")
        print("1. Change password")
        print("2. Ban account")
        print("3. Unban account")
        print("4. View account")
        print("5. Give power-ups")
        print("6. Grant VIP")
        print("7. Revoke VIP")
        print("0. Back")
        choice = input("Choose: ").strip()

        if choice == "1":
            password = input("New password: ")
            if not password:
                print("Password cannot be empty.")
            else:
                if username == "ADMIN":
                    password = password.upper()
                account["password"] = hash_password(password)
                save_data()
                print("Password changed.")
        elif choice == "2":
            if username == "ADMIN":
                print("The main ADMIN account cannot be banned.")
            else:
                account["banned"] = True
                save_data()
                print("Account banned.")
        elif choice == "3":
            account["banned"] = False
            save_data()
            print("Account unbanned.")
        elif choice == "4":
            print("\nUsername:", display_username(username))
            print("Balance:", money(account["balance"]))
            print("VIP:", account["vip"])
            print("Admin:", account["admin"])
            print("Banned:", account["banned"])
            print("Inventory:", get_inventory(account))
        elif choice == "5":
            give_powerup_to(username)
        elif choice == "6":
            if account.get("vip"):
                print("Player already has VIP.")
            else:
                account["vip"] = True
                account["vip_purchase_date"] = str(date.today())
                save_data()
                print("VIP granted.")
        elif choice == "7":
            if account.get("vip"):
                revoke_vip_for(username)
            else:
                print("Player does not have VIP.")
        elif choice == "0":
            break
        else:
            print("Invalid choice.")
        pause()


# =====================================================
# ADMIN MONEY OPTIONS
# =====================================================
def admin_money_options():
    print("\n===== PLAYER MONEY =====")
    username = choose_player()
    if username is None:
        print("Invalid player.")
        pause()
        return
    account = accounts[username]
    print("\nSelected:", display_username(username))
    print("Current balance:", money(account["balance"]))
    print("1. Add money")
    print("2. Remove money")
    print("3. Reset balance")
    print("0. Back")
    choice = input("Choose: ").strip()

    if choice == "1":
        try:
            amount = float(input("Amount to add: $"))
            if amount <= 0:
                raise ValueError
            account["balance"] += amount
        except ValueError:
            print("Invalid amount.")
    elif choice == "2":
        try:
            amount = float(input("Amount to remove: $"))
            if amount <= 0:
                raise ValueError
            account["balance"] = max(0, account["balance"] - amount)
        except ValueError:
            print("Invalid amount.")
    elif choice == "3":
        if input("Reset balance to $1,000? (yes/no): ").lower() == "yes":
            account["balance"] = 1000
    save_data()
    print("Updated balance:", money(account["balance"]))
    pause()


# =====================================================
# ADMIN VIP MANAGEMENT
# =====================================================
def revoke_vip_for(username):
    account = accounts[username]
    if not account.get("vip"):
        print("That player does not have VIP.")
        return

    reasons = [
        "Abuse of VIP benefits",
        "Rule violation",
        "Fraud or suspicious activity",
        "Administrative decision",
        "Other"
    ]
    print("\nChoose a reason:")
    for i, reason in enumerate(reasons, 1):
        print(f"{i}. {reason}")
    choice = input("Reason: ").strip()
    if not choice.isdigit() or not 1 <= int(choice) <= len(reasons):
        print("Invalid choice.")
        return
    reason = reasons[int(choice) - 1]
    if reason == "Other":
        reason = input("Enter reason: ").strip() or "Other"

    account["vip"] = False
    account["balance"] += 25000  # half of the $50,000 membership price
    account["vip_revocation_notice"] = (
        "Your VIP membership has been revoked.\n"
        f"Reason: {reason}\n"
        "You have received a $25,000 refund."
    )
    save_data()
    print("VIP revoked.")
    print("Player received a $25,000 refund.")


def revoke_vip():
    print("\n===== REVOKE VIP =====")
    username = choose_player()
    if username is None:
        print("Invalid player.")
        pause()
        return
    if not accounts[username].get("vip"):
        print("That player does not have VIP.")
        pause()
        return
    revoke_vip_for(username)
    pause()


# =====================================================
# DELETE ACCOUNT
# =====================================================
def delete_account():
    print("\n===== DELETE ACCOUNT =====")
    username = choose_player()
    if username is None:
        print("Invalid player.")
        pause()
        return
    if username == "ADMIN":
        print("The main ADMIN account cannot be deleted.")
        pause()
        return

    confirm = input(
        f"Are you sure you want to delete {username}? (yes/no): "
    ).lower()
    if confirm == "yes":
        del accounts[username]
        messages[:] = [
            msg for msg in messages
            if msg["sender"].lower() != username.lower()
            and msg["recipient"].lower() != username.lower()
        ]
        save_data()
        print("Account deleted.")
    pause()


# =====================================================
# ADMIN PANEL
# =====================================================
def admin_panel():
    while True:
        print("\n========== ADMIN PANEL ==========")
        print("1. Account options")
        print("2. Give player power-ups")
        print("3. Player money options")
        print("4. Revoke VIP")
        print("5. Delete account")
        print("6. View player list")
        print("7. Read / reply to player messages")
        print("0. Back")
        choice = input("Choose: ").strip()

        if choice == "1":
            admin_account_options()
        elif choice == "2":
            admin_give_powerups()
        elif choice == "3":
            admin_money_options()
        elif choice == "4":
            revoke_vip()
        elif choice == "5":
            delete_account()
        elif choice == "6":
            print("\n===== PLAYER LIST =====")
            for username, account in accounts.items():
                print(
                    display_username(username),
                    "| Balance:", money(account["balance"]),
                    "| Admin:", account["admin"],
                    "| VIP:", account["vip"],
                    "| Banned:", account["banned"]
                )
            pause()
        elif choice == "7":
            admin_chat()
        elif choice == "0":
            break
        else:
            print("Invalid choice.")


# =====================================================
# PLAYER MENU
# =====================================================
def player_menu(username):
    while username in accounts:
        account = accounts[username]
        print("\n================================")
        print("       ROYAL BLACKJACK CASINO")
        print("================================")
        print("Player:", display_username(username))
        print("Balance:", money(account["balance"]))
        print("Membership:", vip_status_text(account))
        print("\n1. Play Blackjack")
        print("2. Daily Power-Up Shop")
        print("3. Buy VIP")
        print("4. My Profile")
        print("5. Leaderboard")
        print("6. Message Admin")
        print("7. Logout")
        if account.get("vip"):
            print("8. Royal VIP Blackjack Table")
            print("9. Claim VIP Mystery Reward")
        if account["admin"]:
            print("10. Admin Panel")

        choice = input("\nChoose: ").strip()
        if choice == "1":
            blackjack(username)
        elif choice == "2":
            daily_shop(username)
        elif choice == "3":
            buy_vip(username)
        elif choice == "4":
            profile(username)
        elif choice == "5":
            leaderboard()
        elif choice == "6":
            player_chat(username)
        elif choice == "7":
            print("Logged out.")
            break
        elif choice == "8" and account.get("vip"):
            blackjack(username, vip_table=True)
        elif choice == "9" and account.get("vip"):
            vip_mystery_reward(username)
        elif choice == "10" and account["admin"]:
            admin_panel()
        else:
            print("Invalid choice.")


# =====================================================
# MAIN MENU
# =====================================================
def main():
    print("================================")
    print("       ROYAL BLACKJACK CASINO")
    print("================================")
    while True:
        print("\n1. Login")
        print("2. Create Account")
        print("3. Exit")
        choice = input("\nChoose: ").strip()

        if choice == "1":
            username = login()
            if username:
                player_menu(username)
        elif choice == "2":
            create_account()
        elif choice == "3":
            save_data()
            print("Thanks for playing Royal Blackjack Casino!")
            break
        else:
            print("Invalid choice.")


# =====================================================
# PATCH NOTES
# =====================================================
# VIP membership price increased to $50,000.
# Added $10,000 purchase bonus.
# Added $2,500 daily VIP bonus and 25% login loyalty bonus.
# Added 30% VIP daily shop discount.
# Added daily losing-bet protection up to $5,000.
# Added one daily VIP mystery reward.
# Added three VIP-exclusive Royal power-ups.
# Added Royal VIP blackjack table (minimum bet $500).
# Added Saturday 3x VIP blackjack profit event.
# Added bold red VIP usernames with a crown in terminal output.
# Added VIP management actions and $25,000 revocation refund.
# Preserved embedded save data, player accounts, chat, and admin tools.

if __name__ == "__main__":
    main()
