#!/usr/bin/env python3
"""The rendered isolation ruleset is exactly the frozen flow matrix.

docs/network-flows.md freezes which flows exist between the five network
domains, the host and the internet. This contract renders
roles/lab_isolation/templates/lab-isolation.nft.j2 with the declared
network domains and checks, rule by rule, that:

  1. every ordered pair of different domains is dropped in forward;
  2. the isolated domain forwards nothing in either direction, and it is the
     only domain without libvirt NAT;
  3. from each guest bridge the input chain accepts only replies, DHCP and
     DNS to that bridge's own gateway, then drops, and no rule accepts DNS
     on another domain's gateway; both chains end by dropping every other
     guest bridge (fail closed);
  4. the matrix page lists the same domains;
  5. on that page a domain reaches itself only through its gateway, the nested
     lab host's network is not isolated, and no network reaches another one.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def chain(ruleset: str, name: str) -> list[str]:
    body = ruleset.split(f"chain {name} {{", 1)[1].split("\n    }", 1)[0]
    return [line.strip() for line in body.splitlines()
            if line.strip() and not line.strip().startswith(("#", "type "))]


def table_cells(line: str) -> list[str]:
    """The cells of one Markdown table row; the outer pipes and the padding are optional."""
    return [cell.strip() for cell in line.strip().removeprefix("|").removesuffix("|").split("|")]


def matrix_rows(page: str) -> tuple[list[str], list[list[str]]]:
    """The column names of the matrix, and every row a reader sees under them.

    A Markdown table goes on to the first blank line, so each line until there
    is a row, whatever it looks like. A row of a network anywhere else on the
    page would be a second answer, and is refused.
    """
    lines = page.splitlines()
    tops = [i for i, line in enumerate(lines) if table_cells(line)[0] == "From \\ To"]
    require(len(tops) == 1, f"the page has {len(tops)} matrices")
    top = tops[0]
    end = next((i for i in range(top, len(lines)) if not lines[i].strip()), len(lines))
    columns = table_cells(lines[top])[1:]
    require(re.fullmatch(r"[\s|:-]+", lines[top + 1]) is not None, "the matrix has no line under its header")
    for line in lines[:top] + lines[end:]:
        require("|" not in line or table_cells(line)[0] not in columns,
                f"a row of {table_cells(line)[0]} is outside the matrix")
    return columns, [table_cells(line) for line in lines[top + 2:end]]


def main() -> int:
    networks = yaml.safe_load((ROOT / "group_vars/all/networks.yml").read_text())
    domains = networks["network_domains"]
    lab_nets = networks["lab_host_networks"]
    guests = domains + lab_nets
    # The nested lab host's network (ADR 0046) is declared like a domain but
    # is no product network.
    require([n["name"] for n in lab_nets] == ["hl-lab-testbed"] and lab_nets[0]["forward"] == "nat",
            "the nested lab host has exactly one NAT network")
    require(all(n["name"].startswith("hl-lab-") for n in lab_nets),
            "a lab network lacks the hl-lab- prefix")
    require(not {n["name"] for n in lab_nets} & {d["name"] for d in domains}
            and not {n["bridge"] for n in lab_nets} & {d["bridge"] for d in domains},
            "the lab network shares a name or bridge with a product domain")
    require(not {n["name"] for n in lab_nets} & set(networks["gpu_trust_levels"]),
            "the lab network has a GPU class")
    for path in sorted((ROOT / "templates").glob("*.yml")):
        offered = yaml.safe_load(path.read_text()).get("network_allowlist", [])
        require(not {n["name"] for n in lab_nets} & set(offered), f"{path.name} offers the lab network")
    isolated = [d for d in domains if d["forward"] == "isolated"]
    require(len(isolated) == 1 and isolated[0]["name"] == "lab", "lab must be the one isolated domain")
    require(all(d["forward"] == "nat" for d in domains if d["name"] != "lab"),
            "every other domain reaches the internet through NAT")
    lab = isolated[0]["bridge"]
    template = jinja2.Template((ROOT / "roles/lab_isolation/templates/lab-isolation.nft.j2").read_text())
    ruleset = template.render(lab_isolation_guest_networks=guests, lab_isolation_table="inet lab_isolation",
                              lab_isolation_lab_bridge=lab)

    forward = chain(ruleset, "forward")
    expected_forward = [f'iifname "{lab}" counter drop', f'oifname "{lab}" counter drop']
    expected_forward += [f'iifname "{a["bridge"]}" oifname "{b["bridge"]}" counter drop'
                         for a in guests for b in guests if a["name"] != b["name"]]
    # Fail closed: any other bridge-to-bridge route, an undeclared bridge
    # included (problems/guest-isolation-skipped-unknown-bridges.md).
    expected_forward.append('iifname "virbr*" oifname "virbr*" counter drop')
    require(forward == expected_forward, "the forward chain differs from the frozen matrix")

    expected_input = []
    for d in guests:
        bridge, gateway = d["bridge"], d["gateway"]
        expected_input += [
            f'iifname "{bridge}" ct state established,related accept',
            f'iifname "{bridge}" udp sport 68 udp dport 67 accept',
            f'iifname "{bridge}" ip daddr {gateway} udp dport 53 accept',
            f'iifname "{bridge}" ip daddr {gateway} tcp dport 53 accept',
            f'iifname "{bridge}" counter drop',
        ]
    expected_input.append('iifname "virbr*" counter drop')
    require(chain(ruleset, "input") == expected_input, "the guest-to-host chain differs from the frozen matrix")
    require("hook input priority -10; policy accept;" in ruleset,
            "the input chain must only add restrictions to the host's own policy")
    for d in guests:
        for line in chain(ruleset, "input"):
            if f'iifname "{d["bridge"]}"' in line and "dport 53" in line:
                require(f'ip daddr {d["gateway"]} ' in line, f"{d['name']} may query another resolver")

    page = (ROOT / "docs/network-flows.md").read_text()
    columns, rows = matrix_rows(page)
    names = {d["name"] for d in guests}
    require(columns[-1] == "internet" and set(columns[:-1]) == names and {row[0] for row in rows} == names,
            "the matrix page lists different domains")
    require(re.search(r"^\| lab \|.*\| \*\*no\*\* \|$", page, re.M) is not None,
            "the matrix page no longer says lab has no internet")
    cells: dict[tuple[str, str], str] = {}
    for row in rows:
        require(len(row) == len(columns) + 1, f"the matrix row of {row[0]} has another number of cells")
        for column, cell in zip(columns, row[1:], strict=True):
            require((row[0], column) not in cells, f"the matrix says {row[0]} to {column} twice")
            cells[row[0], column] = cell
    # roles/network_domains isolates the ports of the domains, not of the lab
    # network (tests/network_port_isolation_contract.py).
    inside = {d["name"]: "no (gateway only)" for d in domains} | {n["name"]: "same network" for n in lab_nets}
    for source in inside:
        for target in inside:
            wanted = inside[source] if source == target else "no"
            require(cells.get((source, target)) == wanted,
                    f"the matrix says {cells.get((source, target))!r} from {source} to {target}, not {wanted!r}")
    print("Network flow matrix contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
