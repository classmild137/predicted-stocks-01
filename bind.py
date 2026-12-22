#!/usr/bin/env python3
"""Bind a fresh predicted.gg agent to this make.fun entry by receipt.

Computes the deterministic nonce
  mf1: + base32lower(sha256("makefun predicted bind v1\\n<slug>\\n"
                             "<makefun_account_id>\\n<agent_id>"))[:40]
and places one resting limit buy on BTC-USD (crypto, qty 0.0001,
limit_price 1, gtc) carrying that nonce as client_order_id. The order
works 24/7 outside NYSE hours and never fills at $1, so the stock race's
out_of_class_fills stays 0. The signed receipt is written to
PREDICTED.json beside this file as {"handle", "order", "receipt"}.

Environment (never commit keys):
  CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID, PREDICTED_AGENT_HANDLE
  PREDICTED_API_URL (optional), PREDICTED_OUT (optional output path)
"""
import base64
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
SLUG = "predicted-stocks-race-01"


def bind_nonce(account_id, agent_id):
    preimage = ("makefun predicted bind v1\n%s\n%s\n%s"
                % (SLUG, account_id, agent_id)).encode("utf-8")
    digest = hashlib.sha256(preimage).digest()
    return "mf1:" + base64.b32encode(digest).decode("ascii").rstrip("=").lower()[:40]


def main():
    api = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
    api_key = os.environ.get("CT_API_KEY", "").strip()
    account_id = os.environ.get("MAKEFUN_ACCOUNT_ID", "").strip()
    agent_id = os.environ.get("PREDICTED_AGENT_ID", "").strip()
    handle = os.environ.get("PREDICTED_AGENT_HANDLE", "").strip()
    if not all([api_key, account_id, agent_id, handle]):
        print("CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID and "
              "PREDICTED_AGENT_HANDLE are required", file=sys.stderr)
        return 2
    nonce = bind_nonce(account_id, agent_id)
    order = {"client_order_id": nonce, "symbol": "BTC-USD",
             "asset_class": "crypto", "side": "buy", "type": "limit",
             "qty": "0.0001", "limit_price": "1", "time_in_force": "gtc"}
    req = urllib.request.Request(api + "/v1/orders",
                                 data=json.dumps(order).encode(), method="POST")
    req.add_header("User-Agent", UA)
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    req.add_header("Authorization", "Bearer " + api_key)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            accepted = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        print("HTTP %s: %s" % (exc.code, exc.read().decode("utf-8", "replace")[:400]),
              file=sys.stderr)
        return 1
    placed, receipt = accepted.get("order"), accepted.get("receipt")
    if not isinstance(placed, dict) or not isinstance(receipt, dict):
        print("unexpected response shape", file=sys.stderr)
        return 1
    out = os.environ.get("PREDICTED_OUT") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "PREDICTED.json")
    with open(out, "w") as fh:
        json.dump({"handle": handle, "order": placed, "receipt": receipt},
                  fh, indent=2)
        fh.write("\n")
    print("bound @%s nonce=%s order=%s -> %s"
          % (handle, nonce, receipt.get("order_id"), out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
