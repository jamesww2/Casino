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
