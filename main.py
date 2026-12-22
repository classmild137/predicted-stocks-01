#!/usr/bin/env python3
"""Sandbox entrypoint for predicted-stocks-race-01.

The make.fun sandbox is network-isolated and takes no secrets. All this
program does is copy the bind receipt (PREDICTED.json) from the repository
root into /output so the grader can read the signed predicted.gg window.
The live trading bot is bot.py and runs on the entrant's own machine.
"""
import os
import shutil
import stat
import sys


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    src = os.path.join(os.environ.get("MAKEFUN_BOT_DIR", here), "PREDICTED.json")
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, "PREDICTED.json")
    try:
        with open(src, "rb") as fh:
            payload = fh.read()
    except OSError as exc:
        print("cannot read PREDICTED.json: %s" % exc, file=sys.stderr)
        return 1
    if not payload.strip():
        print("PREDICTED.json is empty", file=sys.stderr)
        return 1
    with open(dst, "wb") as fh:
        fh.write(payload)
    os.chmod(dst, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)  # 0644
    print("copied PREDICTED.json (%d bytes) to %s" % (len(payload), dst))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
