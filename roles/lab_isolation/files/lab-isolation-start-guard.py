#!/usr/bin/python3 -I
"""lab-isolation start guard - libvirt qemu hook. Managed by hyperlab-ansible.

The chains of `inet lab_isolation` accept by policy: they drop what a guest
may not reach. With no table in the kernel nothing is dropped, and every
guest reaches the host. So before a Machine starts, this hook asks the kernel
for the table and for its three base chains, and refuses the start unless each
of them is there exactly once and at work. It does not read the rules inside them.

libvirt passes four arguments (domain, phase, sub-phase, extra) and the domain
XML on stdin, which this hook does not need. A fifth argument names another
nft, for the tests; no environment variable is read. Nothing goes to stdout,
because libvirt would take it as the new domain XML.

libvirt also runs its hooks for the VMs of a user session, as that user, who
cannot ask the kernel for its rules. Those VMs are not Machines, and there
the hook does nothing.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

SYSTEM_UID = 0
NFT = "/usr/bin/nft"
NFT_TIMEOUT = 10
FAMILY, TABLE = "inet", "lab_isolation"
# Each base chain, and the netfilter hook it is attached to.
CHAINS = (("forward", "forward"), ("input", "input"), ("home_network", "forward"))


class Refused(Exception):
    """Why the start is refused, in words that fit one line."""


def listing(nft: str) -> list[dict]:
    """The objects of the table, as nft reads them from the kernel."""
    try:
        answer = subprocess.run([nft, "-j", "list", "table", FAMILY, TABLE], stdin=subprocess.DEVNULL,
                                capture_output=True, env={"LC_ALL": "C"}, timeout=NFT_TIMEOUT, check=False)
    except subprocess.TimeoutExpired:
        raise Refused(f"nft did not answer in {NFT_TIMEOUT} seconds") from None
    except OSError as exc:
        raise Refused(f"nft did not run ({exc.strerror})") from None
    if answer.returncode != 0:
        said = answer.stderr.decode(errors="replace").strip().splitlines()
        raise Refused(f"nft could not list the table (status {answer.returncode}{': ' + said[0] if said else ''})")
    try:
        items = json.loads(answer.stdout)["nftables"]
    except (ValueError, KeyError, TypeError):
        items = None
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise Refused("the answer of nft cannot be read")
    return items


def objects(items: list[dict], kind: str) -> list[dict]:
    return [item[kind] for item in items if isinstance(item.get(kind), dict)]


def check(nft: str) -> None:
    items = listing(nft)
    tables = [table for table in objects(items, "table")
              if table.get("family") == FAMILY and table.get("name") == TABLE]
    if len(tables) != 1:
        raise Refused("the table is not in the answer of nft")
    # A dormant table is listed with its chains, but none of them is attached.
    if "dormant" in (tables[0].get("flags") or ()):
        raise Refused("the table is dormant")
    for name, attached in CHAINS:
        found = [chain for chain in objects(items, "chain")
                 if chain.get("family") == FAMILY and chain.get("table") == TABLE and chain.get("name") == name]
        if not found:
            raise Refused(f"the base chain {name} is missing")
        # Two entries can contradict each other, so neither is believed.
        if len(found) > 1:
            raise Refused(f"the base chain {name} is listed {len(found)} times")
        if found[0].get("type") != "filter" or found[0].get("hook") != attached:
            raise Refused(f"the chain {name} is not a filter chain on the {attached} hook")


def main(argv: list[str]) -> int:
    domain = argv[1] if len(argv) > 1 else "-"
    phase = argv[2] if len(argv) > 2 else ""
    if phase != "prepare" or os.geteuid() != SYSTEM_UID:
        return 0
    try:
        check(argv[5] if len(argv) > 5 else NFT)
    except Refused as reason:
        print(f"lab-isolation: refusing to start {domain}: {FAMILY} {TABLE} does not protect the host: {reason}. "
              "Load it with: sudo nft -f /etc/nftables.conf", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
