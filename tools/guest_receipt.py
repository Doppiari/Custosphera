#!/usr/bin/env python3
"""Read one Machine's state receipt as a single unambiguous record.

A start, a reset and a reconfiguration decide from this file: what the
Machine was given and whether that size was automatic. It is therefore read
without following a link and with a loader that refuses a repeated key, so a
receipt that says a fixed size and `auto` is a refusal, never the last of
the two. The digest of the bytes lets a caller tell that the receipt it
decided from is still the one on disk.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import sys
from typing import Any

import yaml

# One strict loader for every input that decides a size: the planner's.
from guest_plan import PlanError, UniqueLoader

# A receipt is a few kilobytes. Anything far larger is not one.
MAX_BYTES = 1024 * 1024


class ReceiptError(ValueError):
    """The receipt cannot be used to decide anything."""


def read_bytes(path: str) -> bytes | None:
    """The receipt's bytes, or None when no receipt exists at that path."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ReceiptError(f"cannot be opened as a regular file that is not a link ({exc.strerror})") from exc
    try:
        # A directory opens read-only too: look at what was opened first.
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ReceiptError("is not a regular file")
        with os.fdopen(descriptor, "rb", closefd=False) as source:
            data = source.read(MAX_BYTES + 1)
    except OSError as exc:
        raise ReceiptError(f"cannot be read ({exc.strerror})") from exc
    finally:
        os.close(descriptor)
    if len(data) > MAX_BYTES:
        raise ReceiptError("is larger than any receipt")
    return data


def parse(data: bytes) -> dict[str, Any]:
    try:
        receipt = yaml.load(data.decode("utf-8"), Loader=UniqueLoader)  # noqa: S506 - a SafeLoader subclass
    except PlanError as exc:
        raise ReceiptError(f"is ambiguous: {exc}") from exc
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ReceiptError(f"cannot be read as YAML: {exc}") from exc
    if not isinstance(receipt, dict):
        raise ReceiptError("must be a mapping")
    if "memory_request" in receipt:
        request = receipt["memory_request"]
        fixed = isinstance(request, int) and not isinstance(request, bool) and request > 0
        if request != "auto" and not fixed:
            raise ReceiptError("has a memory_request that is neither auto nor a positive number of MiB")
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--receipt", required=True)
    args = parser.parse_args()
    try:
        data = read_bytes(args.receipt)
        if data is None:
            answer: dict[str, Any] = {"exists": False, "sha256": "", "receipt": None}
        else:
            answer = {"exists": True, "sha256": hashlib.sha256(data).hexdigest(), "receipt": parse(data)}
        # A date, a set or a number JSON cannot carry is not a receipt value.
        # The keys keep the receipt's order: a rewrite of it changes no line
        # that the operation did not mean to change.
        text = json.dumps(answer, allow_nan=False)
    except (ReceiptError, TypeError, ValueError) as exc:
        reason = exc if isinstance(exc, ReceiptError) else f"holds a value a receipt cannot carry: {exc}"
        print(f"guest receipt refused: {args.receipt} {reason}", file=sys.stderr)
        return 2
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
