#!/usr/bin/env python3
"""A Machine on a NAT network reaches the internet, not the home network.

libvirt's NAT sends a guest wherever the host's uplink goes, so the home
router, phones and printers were as reachable as the internet. The
`home_network` chain of `inet lab_isolation` drops that. This contract renders
the shipped template with the declared networks and evaluates packets against
the chain with first-match semantics:

  1. from each NAT product network a new packet to a private, shared,
     link-local, multicast or broadcast address is dropped, in IPv4 and IPv6,
     and one to a public address is accepted;
  2. a reply passes, so a service published to the home network answers;
  3. the chain only adds drops: it accepts by policy and names neither the
     isolated lab, nor the nested lab host's network, nor a virbr* pattern;
  4. the two address sets hold exactly the reviewed ranges, and each is
     declared empty and flushed before it is filled, because flushing the
     table keeps the elements of its named sets across a reload.

The evaluator refuses every expression it does not know. `render` is public:
another test can load the same ruleset.
"""

from __future__ import annotations

import ipaddress
import re
import shlex
import sys
from pathlib import Path

import jinja2
import jinja2.nativetypes
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/lab_isolation"
TEMPLATE = ROLE / "templates/lab-isolation.nft.j2"
TABLE = "inet lab_isolation"
CHAIN = "home_network"
HOOK = "type filter hook forward priority -10; policy accept;"
NAT_DOMAINS = "{{ network_domains | selectattr('forward', 'equalto', 'nat') | list }}"
SETS = {
    "nonpublic_v4": ("ipv4_addr", {
        "10.0.0.0/8", "100.64.0.0/10", "169.254.0.0/16", "172.16.0.0/12",
        "192.168.0.0/16", "224.0.0.0/4", "255.255.255.255"}),
    "nonpublic_v6": ("ipv6_addr", {"fc00::/7", "fe80::/10", "ff00::/8"}),
}
DROPPED = (
    "192.168.1.1", "10.1.2.3", "172.16.0.1", "100.64.0.1", "169.254.169.254",
    "224.0.0.251", "255.255.255.255", "fd00::1", "fe80::1", "ff02::fb",
)
ACCEPTED = ("1.1.1.1", "198.51.100.7", "2606:4700:4700::1111")
FAMILY = {"ip": 4, "ip6": 6}
STATES = {"new", "established", "related"}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def nat_domains(network_domains: list[dict]) -> list[dict]:
    """What the role's own default selects from these networks."""
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    require(defaults.get("lab_isolation_nat_domains") == NAT_DOMAINS,
            "lab_isolation_nat_domains is not the product networks that go out through NAT")
    environment = jinja2.nativetypes.NativeEnvironment(undefined=jinja2.StrictUndefined)
    return environment.from_string(NAT_DOMAINS).render(network_domains=network_domains)


def render(network_domains: list[dict], lab_host_networks: list[dict]) -> str:
    """The shipped ruleset for these networks, with the block trimming Ansible uses."""
    environment = jinja2.Environment(
        undefined=jinja2.StrictUndefined, trim_blocks=True, keep_trailing_newline=True)
    lab = next(d for d in network_domains if d["forward"] == "isolated")["bridge"]
    return environment.from_string(TEMPLATE.read_text()).render(
        lab_isolation_table=TABLE,
        lab_isolation_lab_bridge=lab,
        lab_isolation_guest_networks=network_domains + lab_host_networks,
        lab_isolation_nat_domains=nat_domains(network_domains))


def statements(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines()
            if line.strip() and not line.strip().startswith("#")]


def block(ruleset: str, kind: str, name: str) -> list[str]:
    """The statements of one set or chain of the table block."""
    opening = f"\n    {kind} {name} {{\n"
    require(ruleset.count(opening) == 1, f"the ruleset does not have exactly one {kind} {name}")
    return statements(ruleset.split(opening, 1)[1].split("\n    }", 1)[0])


def address_set(ruleset: str, name: str) -> tuple[str, list[str]]:
    lines = block(ruleset, "set", name)
    require(len(lines) == 2, f"the set {name} is not a type line and an elements line: {lines}")
    kind = re.fullmatch(r"type (\w+); flags interval;", lines[0])
    elements = re.fullmatch(r"elements = \{ (.+) \}", lines[1])
    require(kind is not None and elements is not None, f"the set {name} is unreadable: {lines}")
    return kind[1], elements[1].split(", ")


def parse_rule(line: str, sets: dict) -> dict:
    """The rule's matches and verdict. An unknown word is an error, not a match."""
    words = shlex.split(line)
    rule: dict = {"line": line}
    while len(words) > 1:
        if words[0] == "iifname":
            field, value, used = "iif", words[1], 2
        elif words[:2] == ["ct", "state"] and len(words) > 2:
            field, value, used = "ct", words[2].split(","), 3
            require(set(value) <= STATES, f"the evaluator does not know the state {words[2]!r} in {line}")
        elif words[0] in FAMILY and words[1] == "daddr" and len(words) > 2 and words[2][:1] == "@":
            require(words[2][1:] in sets, f"{line} uses a set the ruleset does not define")
            field, value, used = "daddr", (FAMILY[words[0]], sets[words[2][1:]]), 3
        elif words[0] == "counter":
            words = words[1:]
            continue
        else:
            raise AssertionError(f"the evaluator does not know {words[0]!r} in {line}")
        require(field not in rule, f"{line} matches twice on the same field")
        rule[field] = value
        words = words[used:]
    require(words in (["accept"], ["drop"]), f"{line} has no verdict the evaluator knows")
    rule["verdict"] = words[0]
    return rule


def matches(rule: dict, iif: str, daddr: str, state: str) -> bool:
    if "iif" in rule:
        pattern = rule["iif"]
        if not (iif.startswith(pattern[:-1]) if pattern.endswith("*") else iif == pattern):
            return False
    if "ct" in rule and state not in rule["ct"]:
        return False
    if "daddr" in rule:
        version, elements = rule["daddr"]
        address = ipaddress.ip_address(daddr)
        # In an inet table `ip` never matches an IPv6 packet, nor `ip6` an IPv4 one.
        return address.version == version and any(
            address in ipaddress.ip_network(element) for element in elements)
    return True


class HomeNetwork:
    """The rendered chain, as a judge of single packets."""

    def __init__(self, ruleset: str) -> None:
        self.sets = {name: address_set(ruleset, name)[1] for name in SETS}
        lines = block(ruleset, "chain", CHAIN)
        hook = re.fullmatch(r"type filter hook forward priority -?\d+; policy (accept|drop);",
                            lines[0] if lines else "")
        require(hook is not None, f"the {CHAIN} chain does not open with a forward hook")
        self.hook, self.policy = lines[0], hook[1]
        self.rules = [parse_rule(line, self.sets) for line in lines[1:]]

    def verdict(self, iif: str, daddr: str, state: str = "new") -> str:
        for rule in self.rules:
            if matches(rule, iif, daddr, state):
                return rule["verdict"]
        return self.policy


def evaluator_self_test(ruleset: str) -> None:
    opening = f"    chain {CHAIN} {{\n        {HOOK}\n"
    require(ruleset.count(opening) == 1, f"the {CHAIN} chain's hook line is not exactly {HOOK!r}")

    def judge(rule: str) -> HomeNetwork:
        return HomeNetwork(ruleset.replace(opening, f"{opening}        {rule}\n"))

    for unreadable in ("ip saddr 10.10.3.0/24 accept", "ip daddr 192.168.1.1 accept",
                       'oifname "wlan0" accept', "ip daddr @unknown accept",
                       'iifname "virbr-dev" jump elsewhere', 'iifname "virbr-dev" counter',
                       "ct state unknown_state accept", "ct state established,unknown_state accept",
                       "accept\n        ct state unknown_state accept"):
        try:
            judge(unreadable)
        except AssertionError:
            continue
        raise AssertionError(f"the evaluator ignored a rule it cannot read: {unreadable}")
    require(judge('iifname "virbr*" accept').verdict("virbr-dev", "192.168.1.1") == "accept",
            "the evaluator does not apply the first match, or a trailing *")
    require(judge('iifname "virbr" accept').verdict("virbr-dev", "192.168.1.1") == "drop",
            "the evaluator reads a whole interface name as a prefix")


def check_sets(ruleset: str) -> None:
    lines = statements(ruleset)
    for name, (kind, expected) in SETS.items():
        found_kind, elements = address_set(ruleset, name)
        require(found_kind == kind, f"the set {name} holds {found_kind}")
        require(sorted(elements) == sorted(expected),
                f"the set {name} differs from the reviewed ranges: {sorted(set(elements) ^ expected)}")
        order = [f"flush table {TABLE}",
                 f"add set {TABLE} {name} {{ type {kind}; flags interval; }}",
                 f"flush set {TABLE} {name}",
                 f"table {TABLE} {{"]
        for line in order:
            require(lines.count(line) == 1, f"a reload can keep old elements of {name}: "
                                            f"the ruleset does not have exactly one {line!r}")
        places = [lines.index(line) for line in order]
        require(places == sorted(places), f"the set {name} is not declared, flushed and then filled")


def main() -> int:
    networks = yaml.safe_load((ROOT / "group_vars/all/networks.yml").read_text())
    domains, lab_nets = networks["network_domains"], networks["lab_host_networks"]
    require([d["name"] for d in nat_domains(domains)] == ["clean", "dirty", "dev", "services"],
            "the NAT product networks are not clean, dirty, dev and services")
    ruleset = render(domains, lab_nets)
    check_sets(ruleset)
    home = HomeNetwork(ruleset)
    require(home.hook == HOOK, f"the {CHAIN} chain's hook line is not exactly {HOOK!r}")
    require(re.findall(r"^    chain (\w+) \{$", ruleset, re.M)[-1] == CHAIN,
            f"{CHAIN} is not the last chain of the table")

    for domain in nat_domains(domains):
        name, bridge = domain["name"], domain["bridge"]
        for address in DROPPED:
            require(home.verdict(bridge, address) == "drop",
                    f"a Machine on {name} opened a connection to {address}")
        for address in ACCEPTED:
            require(home.verdict(bridge, address) == "accept",
                    f"a Machine on {name} cannot reach the public address {address}")
        for state in ("established", "related"):
            require(home.verdict(bridge, "192.168.1.30", state) == "accept",
                    f"a service published on {name} cannot answer the home network ({state})")

    named = {rule.get("iif") for rule in home.rules}
    require(named == {d["bridge"] for d in nat_domains(domains)},
            f"the {CHAIN} chain names other interfaces than the NAT product bridges: {named}")
    for bridge in [d["bridge"] for d in lab_nets] + ["wlan0"]:
        require(home.verdict(bridge, "192.168.1.1") == "accept",
                f"the {CHAIN} chain filters {bridge}")

    evaluator_self_test(ruleset)
    print("Home network isolation contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
