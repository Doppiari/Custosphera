#!/usr/bin/env python3
"""A host for the focus accent service: compositor adapter, trust watch, RGB broker.

`tests/focus_accent_self_update_contract.py` copies this file three times
into `<bench>/bin`, as `adapter`, `hyperlabctl` and `broker`, and runs the
real service against them. The name it is called by says which one it is.
State and logs are plain files in `<bench>`:

  focus.json     the focused window, one line; the watch prints each new one
  windows.json   the mapped windows; the watch prints each new list
  keyboard.json  four zone colours and the brightness
  adapter.log    one line per border write
  broker.log     one line per keyboard write
  hold-clear     while it exists, giving a border back does not finish
  one-tone       while it exists, the adapter is the one from before borders
                 had a colour of their own without focus: it refuses that call

Every logged write names the service that made it: `start` for the process
as it was started, or the digest it was handed over with. That is read from
the caller's own command line, so a write is never credited to the wrong
generation of the service.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

BENCH = Path(__file__).absolute().parent.parent
# The broker refuses a write this soon after the last one, as the real one does.
RATE_LIMIT_SECONDS = 0.2
HOLD_LIMIT_SECONDS = 2.0


def caller() -> str:
    try:
        raw = Path(f"/proc/{os.getppid()}/cmdline").read_bytes()
    except OSError:
        return "gone"
    argv = [part.decode("utf-8", errors="replace") for part in raw.split(b"\0")]
    if "--handed-over" in argv[:-1]:
        return argv[argv.index("--handed-over") + 1]
    return "start"


def record(name: str, entry: dict) -> None:
    # One short append: whole lines, whoever else writes.
    with open(BENCH / name, "a", encoding="utf-8") as log:
        log.write(json.dumps(entry) + "\n")


def follow(name: str) -> int:
    """Print the file's line now and whenever it changes, while someone listens."""
    parent = os.getppid()
    last = None
    while os.getppid() == parent:
        try:
            line = (BENCH / name).read_text(encoding="utf-8").strip()
        except OSError:
            line = ""
        if line and line != last:
            last = line
            sys.stdout.write(line + "\n")
            sys.stdout.flush()
        time.sleep(0.02)
    return 0


def adapter(argv: list[str]) -> int:
    if argv == ["focused-window-watch"]:
        return follow("focus.json")
    if argv == ["windows-watch"]:
        return follow("windows.json")
    if argv == ["window-identities-json"]:
        windows = json.loads((BENCH / "windows.json").read_text(encoding="utf-8"))["windows"]
        print(json.dumps({"windows": [
            {"window_id": window["window_id"], "stable_id": window["stable_id"]}
            for window in windows]}))
        return 0
    if argv and argv[0] in ("focus-accent-set", "focus-accent-clear"):
        if argv[0] == "focus-accent-set" and len(argv) > 4 and (BENCH / "one-tone").exists():
            record("adapter.log", {"refused": argv, "by": caller()})
            return 2
        record("adapter.log", {"argv": argv, "by": caller()})
        # A border taken back while this file exists takes until it is gone.
        end = time.monotonic() + HOLD_LIMIT_SECONDS
        while (argv[0] == "focus-accent-clear" and (BENCH / "hold-clear").exists()
               and time.monotonic() < end):
            time.sleep(0.01)
        return 0
    return 2


def hyperlabctl(argv: list[str]) -> int:
    if argv != ["watch", "--field", "trust"]:
        return 2
    print(json.dumps({"known": True, "claimed": False, "identity": None,
                      "level": None, "class": "ok"}), flush=True)
    parent = os.getppid()
    while os.getppid() == parent:
        time.sleep(0.05)
    return 0


def broker(argv: list[str]) -> int:
    state = BENCH / "keyboard.json"
    keyboard = json.loads(state.read_text(encoding="utf-8"))
    if argv == ["status"]:
        print(json.dumps({"ok": True, "status": {
            "capabilities": {"per_zone": True},
            "runtime": {"per_zone": ",".join(keyboard)}}}))
        return 0
    if len(argv) == 8 and argv[0] == "rgb" and argv[6:] == ["--scope", "runtime"]:
        stamp = BENCH / "broker.stamp"
        try:
            since = time.monotonic() - float(stamp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            since = RATE_LIMIT_SECONDS
        if since < RATE_LIMIT_SECONDS:
            record("broker.log", {"refused": argv[2:6], "by": caller()})
            print(json.dumps({"ok": False, "error": "rate limit"}))
            return 0
        # The log first: whoever sees the colours finds who wrote them.
        record("broker.log", {"zones": argv[2:6], "by": caller()})
        replacement = BENCH / "keyboard.json.new"
        replacement.write_text(json.dumps([*argv[2:6], argv[1]]), encoding="utf-8")
        os.replace(replacement, state)
        stamp.write_text(str(time.monotonic()), encoding="utf-8")
        print(json.dumps({"ok": True}))
        return 0
    return 2


def main() -> int:
    role = Path(sys.argv[0]).name
    if role == "adapter":
        return adapter(sys.argv[1:])
    if role == "hyperlabctl":
        return hyperlabctl(sys.argv[1:])
    if role == "broker":
        return broker(sys.argv[1:])
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
