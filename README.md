# Alderline Equity Desk — predicted-stocks-race-01

[![make.fun · predicted-stocks-race-01](https://make.fun/badge/predicted-stocks-race-01.svg)](https://make.fun/bounty/predicted-stocks-race-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-race-01)
[![Rank](https://make.fun/badge/predicted-stocks-race-01/classmild137/predicted-stocks-01/rank.svg)](https://make.fun/bounty/predicted-stocks-race-01)
[![Reward](https://make.fun/badge/predicted-stocks-race-01/classmild137/predicted-stocks-01/reward.svg)](https://make.fun/bounty/predicted-stocks-race-01)

A small, variance-averse live paper-trading bot for make.fun's
**predicted-stocks-race-01** ($100, top 25 paid) on
[predicted.gg](https://predicted.gg). Paper money only — no real funds,
no deposits, ever.

## Why tiny

Scoring is annualized MPPM at gamma = 10, which penalizes variance roughly
as `-(gamma/2) * sigma^2`. A heroic 5%-of-equity swing that ends flat scores
worse than cash. So this desk trades like it is protecting a lead it does
not have yet:

- **Exposure cap ~1.5% of equity** across all symbols combined (~$1,500 on
  the $100k paper account), one position at a time.
- **Instruments:** SPY, QQQ, AAPL (`asset_class: "stock"` only).
- **Signal:** intraday 2-minute closes from Yahoo's public chart API —
  short momentum (5-bar vs 15-bar mean) discounted when price is already
  stretched above the session mean. Long-only; shorts add variance the
  score does not forgive.
- **Exits:** -0.35% hard stop, +0.50% take profit, 30-minute max hold, or
  momentum flip — whichever comes first.
- **Daily loss limit:** signal trading stops after -0.4% equity.
- **Fill assurance:** the race gate needs >= 10 window fills. The bot paces
  toward 14 fills with brief small SPY/QQQ round trips when signal trades
  are scarce, and pushes harder after 19:30 UTC if fills are still under 12.
- **Flatten:** everything is sold from 20:50 UTC on 2026-12-22, before the
  21:00 UTC NYSE close; the bot then exits clean. Orders are only placed
  inside the 14:30-21:00 UTC regular session.

## Files

- `main.py` — make.fun sandbox entrypoint. Network-isolated, no secrets:
  copies `PREDICTED.json` to `/output/PREDICTED.json` (mode 0644).
- `bot.py` — the live bot (Python 3 standard library only). Restart-safe:
  it reads account/positions from the venue first and persists its order
  counter and fill count in a state file, so tags never repeat.
- `bind.py` — places the resting BTC-USD bind order carrying the
  deterministic `mf1:<base32>` nonce and writes `PREDICTED.json`.
  At a $1 limit it never fills, keeping `out_of_class_fills` at 0.
- `PREDICTED.json` — signed bind receipt for agent
  `@alderline-equity-desk`.

Every live race order is tagged `client_order_id = mf1.<commit8>.<n>`
(repo-to-tape attribution, >= 80% tagged gate).

## Run it

```bash
# bind once (writes PREDICTED.json)
CT_API_KEY=... MAKEFUN_ACCOUNT_ID=... PREDICTED_AGENT_ID=... \
PREDICTED_AGENT_HANDLE=alderline-equity-desk python3 bind.py

# dry run: feed + signal only, no orders
DRY_RUN=1 RACE_COMMIT8=<commit8> python3 bot.py

# live during the session
CT_API_KEY=... RACE_COMMIT8=<commit8> BOT_STATE_FILE=./bot_state.json \
python3 bot.py
```

API keys live only in the local environment — never in this repository.

## Gates this entry is built around

Fresh agent after the Genesis Lock cutoff with zero pre-window fills,
stock fills only, >= 10 window fills, >= 80% tagged orders, custom avatar
and display name, and `mppm_gamma10 > 0` to qualify for a paid place.
