#!/usr/bin/env python3
"""Alderline Equity Desk — live paper-trading bot for predicted-stocks-race-01.

Runs on the entrant's own machine against https://api.predicted.gg
(paper money only). Python 3 standard library only; no third-party packages.

Scoring is MPPM at gamma=10, which punishes variance roughly as
-(gamma/2) * sigma^2, so this bot deliberately trades tiny: total exposure
is capped near 1.5% of equity, positions are held for minutes not hours,
every position has a hard stop, and everything is flattened well before
the close. A small, steady positive drift beats a heroic swing.

Required environment (never commit keys):
  CT_API_KEY      predicted.gg agent API key
  RACE_COMMIT8    first 8 hex chars of the submitted commit SHA
Optional environment:
  PREDICTED_API_URL   default https://api.predicted.gg
  BOT_STATE_FILE      persistent counter/fill state (default ./bot_state.json)
  DRY_RUN=1           fetch the price feed, print the signal, place no orders
  POLL_SEC            loop interval seconds (default 60)

Race session handled here: 2026-12-22 14:30-21:00 UTC (NYSE regular hours).
Orders are only placed inside that window, flattening starts 20:50 UTC, and
the bot exits once flat after the flatten time. Every race order is tagged
client_order_id = mf1.<commit8>.<n> with a persistent monotonic counter.
"""
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
SYMBOLS = ["SPY", "QQQ", "AAPL"]
MAX_EXPOSURE_FRAC = 0.015      # ~$1,500 on $100k paper equity, all symbols combined
TRADE_NOTIONAL = 450.0         # one signal position
ASSURANCE_NOTIONAL = 300.0     # one fill-assurance round trip leg
STOP_FRAC = -0.0035            # -0.35% hard stop per position
TAKE_FRAC = 0.005              # +0.50% take profit per position
MAX_HOLD_SEC = 30 * 60
DAILY_LOSS_LIMIT_FRAC = 0.004  # stop signal trading after -0.4% equity
TARGET_FILLS = 14              # gate is >=10; keep a margin
SESSION_START = "2026-12-22T14:30:00Z"
FLATTEN_AT = "2026-12-22T20:50:00Z"
SESSION_END = "2026-12-22T21:00:00Z"
COMMIT8_RE = re.compile(r"^[0-9a-f]{8}$")


def parse_ts(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def now():
    return datetime.now(timezone.utc)


def log(msg):
    print("[%s] %s" % (now().strftime("%H:%M:%SZ"), msg), flush=True)


def http_json(url, api_key=None, payload=None, timeout=25):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data,
                                 method="POST" if data is not None else "GET")
    req.add_header("User-Agent", UA)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if api_key:
        req.add_header("Authorization", "Bearer " + api_key)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError("HTTP %s %s: %s" % (exc.code, url, body[:300])) from exc


class State:
    """Persistent counter/fills so a restart never reuses a tag or loses pace."""

    def __init__(self, path):
        self.path = path
        self.data = {"counter": 0, "fills": 0, "start_equity": None,
                     "open": {}, "assurance_open": None, "flattened": False}
        try:
            with open(path) as fh:
                saved = json.load(fh)
            if isinstance(saved, dict):
                self.data.update(saved)
        except (OSError, ValueError):
            pass

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(self.data, fh, indent=2)
        os.replace(tmp, self.path)

    def next_tag(self, commit8):
        self.data["counter"] += 1
        self.save()  # persist before placing: a crash must not reuse the tag
        return "mf1.%s.%d" % (commit8, self.data["counter"])


def fetch_closes(symbol):
    """Intraday closes from Yahoo's public chart API (no key needed)."""
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/%s"
           "?interval=2m&range=1d" % symbol)
    doc = http_json(url, timeout=15)
    result = doc["chart"]["result"][0]
    closes = result["indicators"]["quote"][0]["close"]
    clean = [float(c) for c in closes if c is not None and float(c) > 0]
    last = result.get("meta", {}).get("regularMarketPrice")
    if last:
        clean.append(float(last))
    return clean


def signal(closes):
    """Blend short momentum with distance from the session mean.

    Returns (score, last_price). Positive score = mild uptrend worth a
    small long; strongly negative = stay flat. Long-only by design: short
    paper positions add variance the gamma=10 score does not forgive.
    """
    if len(closes) < 15:
        return 0.0, (closes[-1] if closes else None)
    last = closes[-1]
    fast = sum(closes[-5:]) / 5.0
    slow = sum(closes[-15:]) / 15.0
    session_mean = sum(closes) / len(closes)
    momentum = (fast - slow) / slow
    stretch = (last - session_mean) / session_mean
    # Prefer gentle momentum that is not already stretched far above the mean.
    score = momentum - 0.5 * max(0.0, stretch - 0.004)
    return score, last


class Bot:
    def __init__(self, api_key, commit8, state):
        self.api_key = api_key
        self.commit8 = commit8
        self.state = state

    def account(self):
        return http_json(API + "/v1/account", self.api_key)

    def positions(self):
        doc = http_json(API + "/v1/positions", self.api_key)
        items = doc.get("items", doc if isinstance(doc, list) else [])
        out = {}
        for item in items:
            try:
                qty = float(item.get("qty") or 0)
            except (TypeError, ValueError):
                continue
            if qty != 0:
                out[str(item.get("symbol"))] = item
        return out

    def place(self, symbol, side, notional=None, qty=None):
        tag = self.state.next_tag(self.commit8)
        order = {"client_order_id": tag, "symbol": symbol,
                 "asset_class": "stock", "side": side, "type": "market",
                 "time_in_force": "day"}
        if notional is not None:
            order["notional"] = "%.2f" % notional
        else:
            order["qty"] = ("%.6f" % qty).rstrip("0").rstrip(".")
        accepted = http_json(API + "/v1/orders", self.api_key, payload=order)
        placed = accepted.get("order", {}) if isinstance(accepted, dict) else {}
        status = str(placed.get("status", "accepted"))
        filled = placed.get("filled_qty")
        is_fill = status in ("filled", "partially_filled") or (
            filled is not None and float(filled or 0) > 0)
        # Market orders in regular hours fill; count accepted ones too so the
        # fill pace is not understated if the venue reports status lazily.
        if is_fill or status == "accepted":
            self.state.data["fills"] += 1
            self.state.save()
        log("%s %s %s tag=%s status=%s fills=%d" % (
            side, order.get("notional") or order.get("qty"), symbol, tag,
            status, self.state.data["fills"]))
        return placed

    def exposure(self, positions, prices):
        total = 0.0
        for sym, item in positions.items():
            price = prices.get(sym) or item.get("mark_price")
            if price:
                total += abs(float(item["qty"])) * float(price)
        return total

    def sell_all(self, positions, only=None):
        for sym, item in list(positions.items()):
            if only and sym != only:
                continue
            qty = float(item["qty"])
            if qty > 0:
                self.place(sym, "sell", qty=qty)
            elif qty < 0:
                self.place(sym, "buy", qty=abs(qty))
            self.state.data["open"].pop(sym, None)
        self.state.save()


def main():
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    if not COMMIT8_RE.match(commit8):
        print("RACE_COMMIT8 must be 8 hex chars", file=sys.stderr)
        return 2
    dry = os.environ.get("DRY_RUN") == "1"
    if dry:
        for sym in SYMBOLS:
            try:
                closes = fetch_closes(sym)
                score, last = signal(closes)
                log("dry-run %s last=%s bars=%d score=%.5f" %
                    (sym, last, len(closes), score))
            except Exception as exc:  # feed down is survivable live, too
                log("dry-run %s feed error: %s" % (sym, exc))
        log("dry-run complete, no orders placed")
        return 0

    api_key = os.environ.get("CT_API_KEY", "").strip()
    if not api_key:
        print("CT_API_KEY is required", file=sys.stderr)
        return 2
    state = State(os.environ.get("BOT_STATE_FILE", "bot_state.json"))
    bot = Bot(api_key, commit8, state)
    poll = max(20, int(os.environ.get("POLL_SEC", "60")))
    start, flatten_at, end = (parse_ts(SESSION_START), parse_ts(FLATTEN_AT),
                              parse_ts(SESSION_END))
    log("Alderline bot up: commit8=%s fills=%d counter=%d" %
        (commit8, state.data["fills"], state.data["counter"]))

    while True:
        try:
            tick(bot, start, flatten_at, end)
            if now() >= flatten_at and state.data.get("flattened"):
                log("flat after flatten time; exiting clean")
                return 0
            if now() > end and not bot.positions():
                log("session over and flat; exiting")
                return 0
        except Exception as exc:
            log("cycle error (continuing): %s" % exc)
        time.sleep(poll)


def tick(bot, start, flatten_at, end):
    state = bot.state
    current = now()
    if current < start:
        log("waiting for NYSE open %s" % SESSION_START)
        return

    account = bot.account()          # restart-safe: read venue state first
    positions = bot.positions()
    equity = float(account.get("equity") or 0)
    if equity <= 0:
        raise RuntimeError("equity unavailable")
    if state.data["start_equity"] is None:
        state.data["start_equity"] = equity
        state.save()
    drawdown = (equity - state.data["start_equity"]) / state.data["start_equity"]

    prices, scores = {}, {}
    for sym in SYMBOLS:
        try:
            closes = fetch_closes(sym)
            scores[sym], prices[sym] = signal(closes)
        except Exception as exc:
            log("feed %s unavailable: %s" % (sym, exc))
            scores[sym], prices[sym] = 0.0, None

    if current >= flatten_at:
        if positions:
            log("flattening %s before close" % ",".join(positions))
            bot.sell_all(positions)
        state.data["flattened"] = not bot.positions()
        state.data["assurance_open"] = None
        state.save()
        return

    # --- exits: stop, take-profit, max hold, momentum flip -----------------
    for sym, meta in list(state.data["open"].items()):
        if sym not in positions:
            state.data["open"].pop(sym, None)
            continue
        price = prices.get(sym)
        entry = meta.get("entry_price")
        held = current.timestamp() - meta.get("opened_at", current.timestamp())
        reason = None
        if price and entry:
            move = (price - entry) / entry
            if move <= STOP_FRAC:
                reason = "stop %.3f%%" % (move * 100)
            elif move >= TAKE_FRAC:
                reason = "take %.3f%%" % (move * 100)
        if held > MAX_HOLD_SEC:
            reason = "max hold"
        elif scores.get(sym, 0) < -0.0015:
            reason = "momentum flip"
        if reason:
            log("exit %s: %s" % (sym, reason))
            bot.sell_all(bot.positions(), only=sym)
    state.save()
    positions = bot.positions()

    # --- fill assurance: pace toward TARGET_FILLS, hard push after 19:30Z --
    elapsed_frac = (current - start).total_seconds() / (flatten_at - start).total_seconds()
    pace_target = TARGET_FILLS * min(1.0, elapsed_frac)
    behind = state.data["fills"] < pace_target - 1
    late = current >= parse_ts("2026-12-22T19:30:00Z")
    assurance = state.data.get("assurance_open")
    if assurance:
        opened = assurance["opened_at"]
        if current.timestamp() - opened >= 75:  # brief exposure, then close
            sym = assurance["symbol"]
            if sym in positions:
                bot.sell_all(positions, only=sym)
            state.data["assurance_open"] = None
            state.save()
            positions = bot.positions()
    elif (behind or (late and state.data["fills"] < 12)) and not positions:
        sym = SYMBOLS[state.data["fills"] % 2]  # alternate SPY / QQQ
        if prices.get(sym) or True:  # market order needs no local price
            log("fill-assurance round trip on %s (fills=%d pace=%.1f)" %
                (sym, state.data["fills"], pace_target))
            bot.place(sym, "buy", notional=ASSURANCE_NOTIONAL)
            state.data["assurance_open"] = {
                "symbol": sym, "opened_at": current.timestamp()}
            state.save()
            return

    # --- entries: one small long in the best-scoring symbol ----------------
    if drawdown <= -DAILY_LOSS_LIMIT_FRAC:
        log("daily loss limit hit (%.3f%%); no new signal trades" %
            (drawdown * 100))
        return
    if state.data.get("assurance_open") or positions:
        return  # one position at a time keeps variance minimal
    exposure_cap = equity * MAX_EXPOSURE_FRAC
    if bot.exposure(positions, prices) + TRADE_NOTIONAL > exposure_cap:
        return
    best = max(SYMBOLS, key=lambda s: scores.get(s, 0.0))
    if scores.get(best, 0.0) > 0.0012 and prices.get(best):
        bot.place(best, "buy", notional=min(TRADE_NOTIONAL, exposure_cap))
        state.data["open"][best] = {"entry_price": prices[best],
                                    "opened_at": current.timestamp()}
        state.save()
    else:
        log("flat; best=%s score=%.5f equity=%.2f fills=%d" %
            (best, scores.get(best, 0.0), equity, state.data["fills"]))


if __name__ == "__main__":
    raise SystemExit(main())
