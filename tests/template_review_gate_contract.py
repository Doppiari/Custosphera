#!/usr/bin/env python3
"""The Template review gate (ADR 0029).

A Template names its class, and the class bounds what it may offer: the
networks, the devices, the GPU handoff profiles, the lifecycles and Looking
Glass. One table in the Machine factory decides it; the factory's catalogue
and the repository's schema validator both apply it. This contract proves:

  1. every checked-in Template passes and its class matches its id;
  2. each class accepts and refuses what the table of ADR 0029 says;
  3. a Template cannot offer a GPU profile above every ranked network it
     offers, also when it offers services too; a profile under the highest
     of them passes, and so does the clean profile on clean next to
     services, while the GPU profiles of a Template that offers only
     services are its own review;
  4. a gaming Template has exactly one network, so store accounts never
     share one with modded or offline games;
  5. the factory's catalogue fails closed on a Template outside its class;
  6. the class table written in ADR 0029 names the networks the code allows,
     and says "exactly one of" where the code takes one, so neither can be
     widened without the other;
  7. the changelog calls no network closed to a class that the table opens
     to it: a merge of two entries about the same class has pasted such a
     sentence back more than once;
  8. only a workstation or a gaming Template may offer the GPU lease
     (ADR 0019), with the vfio device and with the one value; a class that
     does not say it may is refused. What the lease asks of the image, and
     what becomes of it in a Machine, is tests/gpu_lease_template_contract.py.
"""

from __future__ import annotations

import copy
import re
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))

from hyperlabctl.errors import ContractError  # noqa: E402
from hyperlabctl.machine_factory import (  # noqa: E402
    TEMPLATE_CLASSES,
    template_catalog,
    template_class_problems,
)

PREFIXES = {"server-": "server", "workstation-": "workstation", "gaming-": "gaming",
            "svc-": "services", "browser-": "disposable"}
WRITTEN_TABLE = ROOT / "docs/adr/0029-template-review-gate.md"
NETWORK = r"(?:clean|dev|dirty|lab|services)"
NETWORKS_CELL = re.compile(rf"(?P<single>exactly one of )?{NETWORK}(?:, {NETWORK})*")
CHANGELOG = ROOT / "CHANGELOG.md"
CLOSED = re.compile(rf"\b(?P<networks>{NETWORK}(?:(?:,| and|, and) {NETWORK})*) networks? stays? closed to (?P<kind>[a-z]+)")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def template(kind: str, networks: list[str], devices: dict, gpu: dict, lifecycles: dict,
             mode: str = "disabled") -> dict:
    return {
        "class": kind,
        "network_allowlist": networks,
        "device_capabilities": {"standard": True, "vfio": False, **devices},
        "gpu_handoff_profiles": {"clean": False, "dev": False, "dirty": False, "lab": False, **gpu},
        "lifecycles": {"permanent": False, "disposable": False, **lifecycles},
        "presentation": {"looking_glass_mode": mode},
    }


def refused(document: dict, expected: str) -> None:
    problems = template_class_problems(document)
    require(any(expected in problem for problem in problems),
            f"expected a refusal mentioning {expected!r}, got {problems!r}")


def check_repository() -> None:
    for path in sorted((ROOT / "templates").glob("*.yml")):
        data = yaml.safe_load(path.read_text())
        require(template_class_problems(data) == [], f"{path.name}: {template_class_problems(data)}")
        expected = next((kind for prefix, kind in PREFIXES.items() if data["id"].startswith(prefix)), None)
        require(expected == data["class"], f"{path.name}: class {data['class']} does not match its id")
    require(set(PREFIXES.values()) == set(TEMPLATE_CLASSES), "a class has no id prefix, or a prefix no class")


def check_classes() -> None:
    server = template("server", ["clean", "dev", "dirty", "services", "lab"], {}, {},
                      {"permanent": True, "disposable": True})
    require(template_class_problems(server) == [], "a valid server Template was refused")
    refused(template("server", ["dev"], {"vfio": True}, {"dev": True}, {"permanent": True}),
            "a server Template cannot offer the vfio device")
    refused(template("server", ["dev"], {}, {}, {"permanent": True}, mode="linux-experimental"),
            "cannot present through Looking Glass")

    workstation = template("workstation", ["dev"], {"vfio": True}, {"dev": True, "dirty": True, "lab": True},
                           {"permanent": True}, mode="linux-experimental")
    require(template_class_problems(workstation) == [], "a valid workstation Template was refused")
    standard = template("workstation", ["clean", "dev", "dirty", "services"], {}, {}, {"permanent": True})
    require(template_class_problems(standard) == [], "a valid standard workstation Template was refused")
    refused(template("workstation", ["dev", "lab"], {}, {}, {"permanent": True}),
            "a workstation Template cannot use the lab network")
    for networks in (["clean"], ["dev", "clean"]):
        personal = template("workstation", networks, {}, {}, {"permanent": True})
        require(template_class_problems(personal) == [],
                f"a workstation Template on {', '.join(networks)} was refused: "
                f"{template_class_problems(personal)}")
    refused(template("workstation", ["dev"], {"vfio": True}, {"clean": True}, {"permanent": True}),
            "GPU profile clean is above the class of every network")
    # A services network next to a ranked one does not lift the ceiling.
    refused(template("workstation", ["dev", "services"], {"vfio": True}, {"clean": True}, {"permanent": True}),
            "GPU profile clean is above the class of every network this Template offers")
    # The ceiling is the highest ranked network a Template offers, not the lowest.
    ranked = template("workstation", ["clean", "dev"], {"vfio": True}, {"clean": True, "dev": True},
                      {"permanent": True})
    require(template_class_problems(ranked) == [],
            "a VFIO workstation on clean and dev was refused a profile under its ceiling")
    # Accepted on purpose: services has no rung, so next to clean it leaves
    # the clean profile, also for a Machine on services, to the Template's
    # review (ADR 0022, and the 2026-12-19 amendment of ADR 0029).
    reviewed = template("workstation", ["clean", "services"], {"vfio": True}, {"clean": True},
                        {"permanent": True})
    require(template_class_problems(reviewed) == [],
            "a VFIO workstation on clean and services was refused the clean profile")

    clean = template("gaming", ["clean"], {"vfio": True}, {"clean": True}, {"permanent": True}, mode="windows")
    require(template_class_problems(clean) == [], "a valid gaming-clean Template was refused")
    refused(template("gaming", ["clean", "dirty"], {"vfio": True}, {"dirty": True}, {"permanent": True}),
            "exactly one network")
    refused(template("gaming", ["dirty"], {"vfio": True}, {"dev": True}, {"permanent": True}),
            "GPU profile dev is above the class of every network")
    refused(template("gaming", ["services"], {}, {}, {"permanent": True}),
            "a gaming Template cannot use the services network")

    services = template("services", ["services"], {"vfio": True}, {"clean": True, "dev": True},
                        {"permanent": True})
    require(template_class_problems(services) == [],
            "a services Template's GPU profiles are its own review, not a rung")
    refused(template("services", ["services", "dev"], {}, {}, {"permanent": True}),
            "a services Template cannot use the dev network")
    refused(template("services", ["services"], {"vfio": True}, {"dev": True}, {"permanent": True},
                     mode="linux-experimental"), "cannot present through Looking Glass")

    browser = template("disposable", ["clean", "dev", "dirty", "services", "lab"], {}, {}, {"disposable": True})
    require(template_class_problems(browser) == [], "a valid disposable Template was refused")
    refused(template("disposable", ["dirty"], {}, {}, {"permanent": True, "disposable": True}),
            "a disposable Template cannot be permanent")
    refused(template("disposable", ["dirty"], {"vfio": True}, {"dirty": True}, {"disposable": True}),
            "a disposable Template cannot offer the vfio device")

    for kind in (None, "Workstation", "lab", ["server"]):
        document = template("server", ["dev"], {}, {}, {"permanent": True})
        document["class"] = kind
        refused(document, "is not one of")


def check_lease() -> None:
    def leased(document: dict, value: object = "optional") -> dict:
        return {**document, "gpu_lease": value}

    workstation = template("workstation", ["dev"], {"vfio": True}, {"dev": True}, {"permanent": True},
                           mode="linux-experimental")
    gaming = template("gaming", ["clean"], {"vfio": True}, {"clean": True}, {"permanent": True})
    for document in (workstation, gaming):
        require(template_class_problems(leased(document)) == [],
                f"a {document['class']} Template was refused the GPU lease: "
                f"{template_class_problems(leased(document))}")

    # Each of these is a valid Template of its class until it offers the lease.
    closed = {
        "server": template("server", ["dev"], {}, {}, {"permanent": True}),
        "services": template("services", ["services"], {"vfio": True}, {"dev": True}, {"permanent": True}),
        "disposable": template("disposable", ["dirty"], {}, {}, {"disposable": True}),
    }
    require(set(closed) | {"workstation", "gaming"} == set(TEMPLATE_CLASSES),
            "a class has no answer here on whether it may offer the GPU lease")
    # The whole answer is compared, not a part of it: a class that offers no
    # vfio device is refused for that too, and the two reasons are not one.
    without_vfio = "a %s Template offers the GPU lease without the vfio device"
    for kind, document in closed.items():
        require(template_class_problems(document) == [], f"the {kind} fixture is not valid without the lease")
        expected = [f"a {kind} Template cannot offer the GPU lease"]
        expected += [] if document["device_capabilities"]["vfio"] else [without_vfio % kind]
        require(template_class_problems(leased(document)) == expected,
                f"the lease of a {kind} Template: {template_class_problems(leased(document))}, not {expected}")

    standard = template("workstation", ["dev"], {}, {}, {"permanent": True})
    require(template_class_problems(standard) == [], "the standard workstation fixture is not valid")
    require(template_class_problems(leased(standard)) == [without_vfio % "workstation"],
            f"the lease of a workstation without vfio: {template_class_problems(leased(standard))}")

    for value in ("required", "Optional", "", True, None, ["optional"]):
        require(template_class_problems(leased(workstation, value))
                == ["Template gpu_lease must be optional or absent"],
                f"the lease on the value {value!r}: {template_class_problems(leased(workstation, value))}")

    # A class whose row does not say that it may offer the lease may not.
    silent = {key: value for key, value in TEMPLATE_CLASSES["workstation"].items() if key != "gpu_lease"}
    TEMPLATE_CLASSES["silent"] = silent
    try:
        document = {**workstation, "class": "silent"}
        require(template_class_problems(document) == [], "the fixture of a class without the word is not valid")
        require(template_class_problems(leased(document)) == ["a silent Template cannot offer the GPU lease"],
                f"the lease of a class that does not say it may: {template_class_problems(leased(document))}")
    finally:
        del TEMPLATE_CLASSES["silent"]


def written_networks(text: str) -> dict[str, tuple[set[str], bool]]:
    """Class -> its networks and whether it takes exactly one, from the one
    class table; anything unclear is refused."""
    lines = text.splitlines()
    headers = [index for index, line in enumerate(lines) if line.startswith("| Class | Networks |")]
    require(len(headers) == 1, f"ADR 0029 has {len(headers)} class tables, not one")
    written: dict[str, tuple[set[str], bool]] = {}
    for line in lines[headers[0] + 2:]:
        if not line.startswith("|"):
            break
        kind, networks = [cell.strip() for cell in line.strip("|").split("|")][:2]
        require(kind not in written, f"ADR 0029 writes the {kind} class twice")
        cell = NETWORKS_CELL.fullmatch(networks)
        if cell is None:
            raise AssertionError(f"ADR 0029 names unknown networks for the {kind} class: {networks!r}")
        written[kind] = set(re.findall(NETWORK, networks)), cell["single"] is not None
    return written


def check_written_table() -> None:
    written = written_networks(WRITTEN_TABLE.read_text(encoding="utf-8"))
    require(set(written) == set(TEMPLATE_CLASSES),
            f"ADR 0029 writes the classes {sorted(written)}, the code has {sorted(TEMPLATE_CLASSES)}")
    for kind, rules in TEMPLATE_CLASSES.items():
        networks, single = written[kind]
        require(networks == rules["networks"],
                f"ADR 0029 allows a {kind} Template on {sorted(networks)}, "
                f"the code on {sorted(rules['networks'])}")
        require(single == rules.get("single_network", False),
                f"ADR 0029 and the code disagree on whether a {kind} Template has exactly one network")


def changelog_problems(page: str) -> list[str]:
    """Every "... network(s) stay(s) closed to <class>s" the page makes, against the table."""
    kinds = {name: name for name in TEMPLATE_CLASSES} | {f"{name}s": name for name in TEMPLATE_CLASSES}
    problems = []
    for claim in CLOSED.finditer(" ".join(page.split())):
        kind = kinds.get(claim["kind"])
        if kind is None:
            continue
        opened = set(re.findall(NETWORK, claim["networks"])) & set(TEMPLATE_CLASSES[kind]["networks"])
        problems += [f"the changelog says the {network} network is closed to a {kind} Template, the code allows it"
                     for network in sorted(opened)]
    return problems


def check_changelog() -> None:
    # The page's own words, wrapped as it wraps them, and the sentence an
    # earlier entry used before the gate opened dirty and services.
    true = "- **Changed:** some rules. The lab network stays\n  closed to workstations. More.\n"
    pasted = true + "  dirty, services and lab networks stay closed to workstations. The Templates\n"
    require(changelog_problems(true) == [], "a true sentence about a closed network was refused")
    require(changelog_problems(pasted) == [
        "the changelog says the dirty network is closed to a workstation Template, the code allows it",
        "the changelog says the services network is closed to a workstation Template, the code allows it",
    ], f"a false sentence about closed networks was not found: {changelog_problems(pasted)!r}")
    problems = changelog_problems(CHANGELOG.read_text(encoding="utf-8"))
    require(problems == [], "; ".join(problems))


def check_catalogue() -> None:
    with tempfile.TemporaryDirectory(prefix="hyperlab-template-gate-") as temporary:
        root = Path(temporary)
        for directory in ("images", "templates", "schemas"):
            (root / directory).mkdir()
        for path in (ROOT / "images").glob("*.yml"):
            (root / "images" / path.name).write_text(path.read_text())
        for path in (ROOT / "schemas").glob("*.yml"):
            (root / "schemas" / path.name).write_text(path.read_text())
        good = yaml.safe_load((ROOT / "templates/server-arch.yml").read_text())
        (root / "templates/server-arch.yml").write_text(yaml.safe_dump(good, sort_keys=False))
        bad = copy.deepcopy(good)
        bad["id"] = "server-wide"
        bad["device_capabilities"]["vfio"] = True
        (root / "templates/server-wide.yml").write_text(yaml.safe_dump(bad, sort_keys=False))
        # Like any invalid Template, one outside its class fails the whole
        # catalogue closed rather than being offered or quietly dropped.
        try:
            template_catalog(root)
            outcome = "accepted"
        except ContractError as error:
            outcome = str(error)
        require("a server Template cannot offer the vfio device" in outcome,
                "the catalogue accepted a Template outside its class: %r" % outcome)
        (root / "templates/server-wide.yml").unlink()
        entries = {entry["id"]: entry for entry in template_catalog(root)}
        require("server-arch" in entries, "a valid Template is not offered")


def main() -> int:
    check_repository()
    check_classes()
    check_lease()
    check_written_table()
    check_changelog()
    check_catalogue()
    print("Template review gate contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
