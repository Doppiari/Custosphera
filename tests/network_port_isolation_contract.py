#!/usr/bin/env python3
"""Prove that a libvirt network's port isolation is compared as drift.

Every declared network is rendered from the production template and compared
with a copy shaped like the output of `virsh net-dumpxml --inactive`, through
the comparator's real command line: the desired file, and the copy on stdin.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_ROOT = ROOT / "roles/network_domains/templates"
COMPARATOR = ROOT / "roles/network_domains/files/network_xml_equivalent.py"

# The identity libvirt adds to a network that was defined without one.
LIVE_UUID = "3e3fce45-4f53-4fa7-bb32-11f34168b82b"
LIVE_MAC = "52:54:00:12:34:56"


def regex_replace(value: object, pattern: str, replacement: str) -> str:
    """Mirror the Ansible filter used by the production network template."""
    return re.sub(pattern, replacement, str(value))


def declared_networks() -> list[dict[str, str]]:
    path = ROOT / "group_vars/all/networks.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["network_domains"]


def render_network(network: dict[str, str]) -> str:
    """Render one declared network as the role does."""
    services = yaml.safe_load(
        (ROOT / "group_vars/all/services.yml").read_text(encoding="utf-8")
    )
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_ROOT)),
        undefined=StrictUndefined,
        autoescape=False,
        keep_trailing_newline=True,
    )
    env.filters["regex_replace"] = regex_replace
    return env.get_template("net.xml.j2").render(
        item=network,
        service_dhcp_leases=services["service_dhcp_leases"],
    )


def child(root: ET.Element, tag: str) -> ET.Element:
    found = root.find(tag)
    assert found is not None, f"the network has no <{tag}>"
    return found


def with_isolation(xml: str, isolated: str, *, before_forward: bool = False) -> str:
    """Give a network a <port isolated="..."/> as a direct child."""
    root = ET.fromstring(xml)
    assert root.find("port") is None, "the network already sets its port isolation"
    anchor = child(root, "forward" if before_forward else "ip")
    root.insert(list(root).index(anchor), ET.Element("port", {"isolated": isolated}))
    return ET.tostring(root, encoding="unicode")


def libvirt_copy(rendered: str) -> str:
    """Shape a rendered network like the XML libvirt reports for it.

    libvirt adds the UUID and the bridge MAC, puts <forward> before <bridge>,
    writes the default NAT port range and quotes attributes with apostrophes.
    """
    root = ET.fromstring(rendered)
    bridge = child(root, "bridge")
    uuid = ET.Element("uuid")
    uuid.text = LIVE_UUID
    root.insert(list(root).index(child(root, "name")) + 1, uuid)
    root.insert(list(root).index(bridge) + 1, ET.Element("mac", {"address": LIVE_MAC}))
    forward = root.find("forward")
    if forward is not None:
        root.remove(forward)
        root.insert(list(root).index(bridge), forward)
        if forward.get("mode") == "nat":
            nat = ET.SubElement(forward, "nat")
            ET.SubElement(nat, "port", {"start": "1024", "end": "65535"})
    text = ET.tostring(root, encoding="unicode")
    assert "'" not in text, "an apostrophe in the network would break the quoting"
    return text.replace('"', "'")


def compare(desired: str, current: str) -> subprocess.CompletedProcess[str]:
    """Run the comparator as the role does."""
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "desired.xml"
        path.write_text(desired, encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(COMPARATOR), str(path), "-"],
            input=current,
            text=True,
            capture_output=True,
            check=False,
        )


def check_network(network: dict[str, str]) -> list[str]:
    """Return what the comparator got wrong for one declared network."""
    failures: list[str] = []
    name = network["name"]
    desired = render_network(network)
    current = libvirt_copy(desired)

    def expect(what: str, want: int, left: str, right: str) -> subprocess.CompletedProcess[str]:
        result = compare(left, right)
        if result.returncode != want:
            failures.append(f"{name}: {what}: exit {result.returncode}, not {want}")
        return result

    nat = network["forward"] == "nat"
    if nat:
        ranges = ET.fromstring(current).findall("./forward/nat/port")
        assert len(ranges) == 1, f"{name}: the live copy has no NAT port range"
        expect("no isolation, only the live NAT port range", 0, desired, current)
    else:
        expect("no port element on either side", 0, desired, current)

    drift = expect("desired yes, current absent", 1, with_isolation(desired, "yes"), current)
    if drift.returncode == 1:
        report = json.loads(drift.stdout)
        shown = [report[side].get("port_isolated", "missing") for side in ("desired", "current")]
        if shown != ["yes", None]:
            failures.append(f"{name}: the drift report shows port_isolated as {shown}")

    expect(
        "desired yes, current no", 1,
        with_isolation(desired, "yes"), with_isolation(current, "no"),
    )
    expect("desired absent, current no", 1, desired, with_isolation(current, "no"))
    expect("desired absent, current yes", 1, desired, with_isolation(current, "yes"))
    # In a NAT copy the port range comes first here, as libvirt writes it.
    expect(
        "yes on both sides", 0,
        with_isolation(desired, "yes"), with_isolation(current, "yes"),
    )
    if nat:
        expect(
            "yes on both sides, the live isolation before the NAT port range", 0,
            with_isolation(desired, "yes"),
            with_isolation(current, "yes", before_forward=True),
        )
    return failures


def main() -> int:
    networks = declared_networks()
    forwards = {network["forward"] for network in networks}
    assert forwards >= {"nat", "isolated"}, f"a forward mode is not covered: {sorted(forwards)}"
    failures = [failure for network in networks for failure in check_network(network)]
    for failure in failures:
        print(failure, file=sys.stderr)
    if failures:
        return 1
    print("network port isolation contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
