# Casino

Royal Blackjack Casino as a playable website (Flask). Converted from the
original terminal game: accounts, daily bonuses, blackjack (hit / stand /
double), daily power-up shop, VIP membership + mystery reward + VIP table,
leaderboard, player↔admin messages, and an admin panel.

## Why the Render deploy failed

The old `Procfile` ran `gunicorn app:app`, but the old `app.py` was a
terminal program (`print`/`input`, `main()`) with no Flask app object named
`app` and nothing listening on a web port, so gunicorn could not boot a
worker. The start command also needs to bind `0.0.0.0:$PORT` on Render.

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
ADMIN_PASSWORD='choose-a-strong-password' SECRET_KEY='dev-secret' \
  .venv/bin/python app.py
# open http://127.0.0.1:5000
```

Without `DATABASE_URL`, data is stored in a local `casino.db` SQLite file.

## Deploy on Render

Build command: `pip install -r requirements.txt`

Start command:

```bash
gunicorn app:app  # gunicorn.conf.py binds 0.0.0.0:$PORT
```

Environment variables:

| Variable | Required | Notes |
| --- | --- | --- |
| `SECRET_KEY` | Yes | Long random value; keeps sessions valid across restarts. `render.yaml` can generate it. |
| `ADMIN_PASSWORD` | Yes, for admin | Enables the `ADMIN` login. Never commit it. |
| `DATABASE_URL` | Recommended | Render Postgres internal connection string. Without it, SQLite data resets on redeploy/filesystem replacement. |
| `SEED_LEGACY` | No | Set to `0` for a fresh casino with no legacy balances. |

## Legacy accounts / security

The terminal version embedded account password hashes in `app.py` in a
public repo, and the ADMIN password was guessable from the code. Those
hashes are **not** carried into the web version.

On first run the legacy balances are seeded (ADMIN $1,250 + VIP,
JamesWW2 $1,250), but both passwords start locked:

1. Set `ADMIN_PASSWORD` on Render and redeploy.
2. Log in as `ADMIN`.
3. Open **Admin**, reset JamesWW2's password, and give him the new one.
4. Change any password that was ever used with the old public hashes.

The old terminal cheat code was removed, and power-ups are now opt-in per
hand (tick them before dealing) instead of auto-consuming every power-up
you own. Lucky Save / Royal Rescue are only consumed if they save a bust.

## Friends + 3 Card Poker

Every account gets a unique **4-digit friend code** (shown on the dashboard
and Friends page). Add friends by entering their code; they accept the
request on their Friends page. Friends show online/offline status.

**3 Card Poker** (`/poker`) supports live multiplayer tables (the table page
polls every 2 seconds, so everyone's screen stays in sync):

- **Vs Dealer** — everyone at the table plays against the dealer (dealer
  needs Queen-high to qualify; ante bonus for straight or better). Solo play
  works too.
- **Winner takes the pot** — friends play against each other; antes and play
  bets go into the pot and the best hand among players who played wins it
  all (ties split, everyone folding refunds antes).

Both modes: min ante $1, optional Pair Plus side bet (pair 1:1, flush 3:1,
straight 6:1, three of a kind 30:1, straight flush 40:1 — pays even if you
fold), Play matches your ante or Fold. The host invites friends, starts
rounds, and can force-deal/showdown if someone goes AFK (undecided players
auto-fold). Tables idle for 6+ hours are cleaned up with unsettled bets
refunded. Hand rankings: straight flush > three of a kind > straight >
flush > pair > high card; A-2-3 is the lowest straight.

Tables have a live chat box so friends can talk while they play.

## Pirate Token

Winning a game (blackjack or a 3 Card Poker round you profit on) has a
**5% chance** to drop a 🏴‍☠️ **Pirate Token** (the Fortnite Pirate Shop
Token). Tokens are shown on your dashboard with the token picture. Cash one
in for **$50,000** for yourself, or give the $50,000 to a friend — they get
the money and a message telling them.

Friends list shows **last online** (online now / Xm / Xh / Xd ago).

**👑 Final Showdown** — a third table mode for VIP friends: 1v1, both
players must confirm the all-in warning, then *all* of both players' money
goes into the pot and the best 3-card hand takes everything (ties split the
pot). Declining moves no money. Challenge a VIP friend from the Friends
page or pick the mode when creating a table.

**Blackjack with friends** is a fourth table mode: everyone plays their own
hand against the dealer at one live table (hit/stand/double, chat included).

**🎁 Lootbox** (`/lootbox`): one spin costs $5,000,000 (or a free spin) and
can win 1,000 / 5,000 / 13,000 V-Bucks or a random power-up, with a spinning
reel animation. V-Bucks balance shows on the dashboard.

**🎟️ Promo codes**: redeem on the dashboard, once per account. The big
editable `PROMO_CODES` section near the top of `app.py` controls them —
first code is `LAUNCHDAY`, which gives a free lootbox spin. Lootbox cost /
prizes and the milestone goal are editable right below it.

**🔥 Win streaks** track consecutive wins (best streak saved), shown on the
dashboard, leaderboard, friends list, and at tables.

**👑 Admin Force Win**: toggle on the admin dashboard (or per-player in the
Admin Panel). While on, that player wins every game they play — solo
blackjack, table blackjack, 3 Card Poker, pot mode, and Final Showdown.
Folding still loses.

**🏆 Launch weekend milestone**: when the community reaches 100 total wins,
every account automatically gets a free lootbox spin. Progress bar on the
dashboard and lootbox page.

The Admin Panel is organized into stat cards (accounts, total money, VIPs,
community wins, open tables, Pirate Tokens) plus a searchable grid of
player cards with grouped actions: Money, Power-up, VIP & Force Win,
Password, and Danger zone.

Extra admin options: give Pirate Tokens / free lootboxes / V-Bucks, reset a
win streak, message a player directly, give everyone money or a free
lootbox, add a community win, reset the milestone, and close all tables
with refunds.

V-Bucks prizes are **Fortnite V-Bucks cards** (1,000 / 5,000 / 13,000), not
in-game currency. Cards collect on the 💠 V-Bucks Cards page (`/vbucks`);
tapping Open plays a card-flip + confetti opening animation and moves the
card to the opened collection. Any old V-Bucks balance was converted into
cards automatically.

**Account switching**: the site remembers usernames used on a device
(usernames only, never passwords). Use **⇄ Switch account** in the nav, then
tap a saved account on the login page and enter its password.

Lootbox V-Bucks Card chances are now rare: 1,000 = 3%, 5,000 = 1.5%,
13,000 = 0.5%, random power-up = 95%.

**🎸 Music player**: fixed player bar on every page with play/pause,
next/previous, progress, equalizer animation, and a playlist (Tool,
Metallica, Black Sabbath, Led Zeppelin, Pink Floyd, AC/DC). Silent for
now — add an audio URL to a track's `"src"` in the editable
`MUSIC_TRACKS` section of `app.py` to make it play.

More bands in the playlist (Rush, Iron Maiden, Judas Priest, Megadeth,
Pantera, Alice in Chains, Soundgarden, Rage Against the Machine, System of
a Down, Mastodon, Opeth, Dream Theater, Deep Purple, Dio, Ozzy, Guns N'
Roses) with **album artwork** shown in the player and playlist.

**🏦 Loans**: only when your balance is $0 — borrow $2,500, owe $2,750
(10% interest), repay any amount from the dashboard. Admins can clear a
player's loan debt.

**🤖 AI bots**: 8 bots (BotBandit, QueenOfCards, AllInAndy, …) hang out
online, play background games, and count for the leaderboard, win streaks,
Pirate Token drops, and the community milestone like everyone else. Add a
bot as a friend on the Friends page and invite them to any table — they'll
join, bet, play/fold, hit/stand/double, confirm Final Showdowns, and chat.
An **online player counter** in the header shows players + bots online.

**🖥️ Server settings** (Admin Panel → Global tools): turn the server OFF
and set the down message. Players can still log in, but then only see the
"Server is down" screen with 0 online and a Logout button. Admins bypass
the down screen so they can turn it back on.

The music player can be hidden with the **Hide ✕** button (remembered per
device); tap the floating 🎸 button to bring it back.

**🎟️ Tickets**: players can open support tickets; admins reply/close from
the Tickets page. Banning a bot makes it open a ban-appeal ticket and argue
back (sometimes mad, sometimes pleading) until unbanned or closed.

The bot crowd is now 64 AI players with **50+ online** at a time — the
online counter updates every 5 seconds and naturally dips and surges as
bots come and go.

Turning the server OFF is real-time: players in a game are moved to the
down screen within a few seconds, and everyone mid-game (tables and solo
blackjack) is automatically refunded their bets.

The UI was cleaned up: sticky grouped nav (main links + More menu), a
dashboard hero card with balance/stat chips and game tiles, two-column
dashboard cards, and a consistent design system across every page.

**Granting admin**: the main ADMIN account can Grant/Revoke Admin on any
player card in the Admin Panel. Granted admin persists across logins and
restarts until revoked; only the main ADMIN can grant or revoke it.

**🎡 Jackpot Wheel** (`/wheel`): $5,000 per spin, jackpot starts at
$10,000,000 and grows every second plus every spin cost. Extremely rigged
(0.001% jackpot chance, small consolation prizes) — but Force Win
guarantees the jackpot, which then clears to $0 and climbs again. Bots spin too, with a 0.0000001% jackpot chance per spin. Admins can
set the jackpot amount from Global tools.

**🧪 Server test**: Admin Panel → Server settings → Run server test.
Checks accounts, admins, friend codes, balances, bots, tables, shutdown
refunds, jackpot, tickets, promo/lootbox/music config, milestone, server
status and pages. Reports ✅ all OK or ❌ exactly what's off.

**💰 Community Money Pool**: admins add money to the pool from Global
tools; each player can take up to $50,000 total from a pool. When the
pool empties, claims reset for the next pool.

The casino now has 564 background players (500+ online, drifting in real
time), no player is labelled as anything but a player, and dashboard
stats (balance, pool, milestone, leaderboard, online count) update live
every 2 seconds via `/stats.json`.

Background players also take from the community pool (same $50,000 max
each), and when one needs a password reset they message JamesWW2 in
Messages — and thank him when it's reset.

If a background player sees "account locked", they message JamesWW2
asking for a password reset.

Account-locked players open a support ticket instead of messaging;
admins get a password-reset option inside the ticket (reset + close, or
reset only), and the player thanks them in the ticket.

Account-locked / password-reset help is support-ticket only — players
never message JamesWW2 about it.

Account locked / password locked tickets come in frequently (up to a
couple every minute or so, never duplicates from the same player).

Online count lowered back to around 50 players (dips and surges).

Navigation is no-reload: buttons and links swap page content in place
(music player keeps playing). Table pages preserve chat typing and
two-tap confirm buttons across live updates.

Performance: state is cached in memory and saved to the database in the
background every ~2 seconds; polling endpoints read from cache and big
pages are gzipped. Requests no longer reload/re-save the whole database.

**Black & gold theme** across the whole site, plus **custom profiles**
(`/profile`): display name, bio, favorite band, banner themes, and 42
profile pictures — emo/goth emoji pfps plus album-art pfps from the
music playlist (Tool, Metallica, Sabbath, etc). Pfps show on the
dashboard and leaderboard; tap a leaderboard name to view their profile.

**Payouts boosted**: normal wins pay 2x bet in profit, blackjack 3x
(VIP multipliers stack), poker Pair Plus up to 100:1, ante bonuses up
to 25:1, pot winners get a 50% house bonus, wheel consolation prizes
up to $25,000. Editable in the PAYOUTS section near the top of app.py.

Fixed iPhone form buttons losing their action value in no-reload
navigation (the "Invalid admin action" bug on panel resets).

**✨ GODLY rank**: costs $1,000,000,000, every win pays 50,000x
(blackjack, poker, Pair Plus). Admins can grant/revoke it in the panel.

**☠️ Hard wipe** (Admin Panel): erases all player data (accounts, money,
wins, friends, messages, tickets, tables, pool, jackpot), keeping one
chosen admin. Type WIPE to confirm. **Undo available for 1 hour** —
after that the backup is deleted and the wipe is permanent.

Background players cut to 10 total (BOT_COUNT in app.py); extras are
purged automatically, online count drifts around 6-10.

**Mega update**: Slots, Roulette, Crash, Scratch Cards, Global Chat,
Tournaments, Bet on Players, send money to friends, Levels/XP,
Achievements, Daily calendar, Prestige ($10B, +100% payouts each),
profile frames, card backs, confetti on big wins.

Scratch cards now have tiers (Bronze to Royal) plus the ☠️ ADMIN
TICKET ($50M, 0.000002% chance to become admin). Admins can plant a
secret guaranteed ADMIN ticket on any player from the panel — their
next scratch card surprises them with admin.

**Mega update 2**: Mines, Plinko, Coin Flip Duel, Dice, Heist + Boss
events, Golden Hour (random double payouts), Clans, Trading Market,
referrals ($100k both), Pets, Trophy Room, Season Pass. Background
players up to 320 with dips/spikes online; Admin Panel has a player
activity chart.

**😈 Admin Abuse menu** (Admin Panel): $1M one-time claim, 1,000+
player surge, 10x payouts, Golden Hour, free lootbox/token for
everyone, jackpot +$100M, EVERYTHING FREE + 50,000x profits for
2 minutes, and MEGA (all of it). Roster is 1,250 background players.
Presence status (online/idle/offline) picker in the header.
