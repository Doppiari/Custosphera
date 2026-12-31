#!/usr/bin/env python3
"""Every declared network isolates its guest ports, and drift there is seen.

Every declared network is rendered from the production template, which must
isolate the ports of the network. The render is then compared with copies
shaped like the output of `virsh net-dumpxml --inactive`, through the
comparator's real command line: the desired file, and the copy on stdin.

The role's own render and compare tasks also run, in check mode and not, on a
host that was applied before its networks were isolated: check mode compares
with the definition the last apply left, so it does not see that drift.
"""
from __future__ import annotations

import json
import os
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
ROLE_TASKS = ROOT / "roles/network_domains/tasks/main.yml"
RENDER_TASK = "Render the desired persistent network definitions"
COMPARE_TASK = "Compare current and desired network semantics"

# The identity libvirt adds to a network that was defined without one.
LIVE_UUID = "3e3fce45-4f53-4fa7-bb32-11f34168b82b"
LIVE_MAC = "52:54:00:12:34:56"


def regex_replace(value: object, pattern: str, replacement: str) -> str:
    """Mirror the Ansible filter used by the production network template."""
    return re.sub(pattern, replacement, str(value))


def declared_networks() -> list[dict[str, str]]:
    path = ROOT / "group_vars/all/networks.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["network_domains"]


def declared_leases() -> list[dict[str, str]]:
    path = ROOT / "group_vars/all/services.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["service_dhcp_leases"]


def render_network(network: dict[str, str]) -> str:
    """Render one declared network as the role does."""
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_ROOT)),
        undefined=StrictUndefined,
        autoescape=False,
        keep_trailing_newline=True,
    )
    env.filters["regex_replace"] = regex_replace
    return env.get_template("net.xml.j2").render(
        item=network,
        service_dhcp_leases=declared_leases(),
    )


def child(root: ET.Element, tag: str) -> ET.Element:
    found = root.find(tag)
    assert found is not None, f"the network has no <{tag}>"
    return found


def without_isolation(xml: str) -> str:
    """Take away every <port> that is a direct child of the network."""
    root = ET.fromstring(xml)
    for port in root.findall("port"):
        root.remove(port)
    return ET.tostring(root, encoding="unicode")


def with_isolation(xml: str, isolated: str, *, port_first: bool = False) -> str:
    """Give a network a <port isolated="..."/> as a direct child.

    It goes just before <ip>, or with port_first before <forward>, or before
    <bridge> in a network that has no <forward>.
    """
    root = ET.fromstring(xml)
    assert root.find("port") is None, "the network already sets its port isolation"
    first = "forward" if root.find("forward") is not None else "bridge"
    anchor = child(root, first if port_first else "ip")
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


def check_render(network: dict[str, str]) -> list[str]:
    """Return what is wrong with the isolation one declared network renders."""
    failures: list[str] = []
    name = network["name"]
    rendered = render_network(network)
    found = ET.fromstring(rendered).findall("port")
    ports = [port.attrib for port in found]
    if ports != [{"isolated": "yes"}]:
        failures.append(f"{name}: the rendered network has the direct <port> elements {ports}")
    # libvirt's schema allows nothing inside the element.
    if any(len(port) or (port.text or "").strip() for port in found):
        failures.append(f"{name}: the rendered <port> is not empty")

    # The shape of a network that was defined before the template isolated it.
    bare = libvirt_copy(without_isolation(rendered))
    drift = compare(rendered, bare)
    if drift.returncode != 1:
        failures.append(f"{name}: render against a live copy without isolation: "
                        f"exit {drift.returncode}, not 1")
    else:
        report = json.loads(drift.stdout)
        shown = {field: [report["desired"][field], report["current"][field]]
                 for field in report["desired"]
                 if report["desired"][field] != report["current"][field]}
        if shown != {"port_isolated": ["yes", None]}:
            failures.append(f"{name}: render against a live copy without isolation: "
                            f"the report shows {shown}")

    for where, port_first in (("before <ip>", False), ("first", True)):
        live = with_isolation(bare, "yes", port_first=port_first).replace('"', "'")
        assert "<port isolated='yes'" in live, f"{name}: the live copy is not isolated"
        result = compare(rendered, live)
        if result.returncode != 0:
            failures.append(f"{name}: render against an isolated live copy, the element "
                            f"{where}: exit {result.returncode}, not 0")
    return failures


def check_network(network: dict[str, str]) -> list[str]:
    """Return what the comparator got wrong for one declared network.

    Both sides start without the element, so that each case sets its own.
    """
    failures: list[str] = []
    name = network["name"]
    desired = without_isolation(render_network(network))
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
            with_isolation(current, "yes", port_first=True),
        )
    return failures


def run_role_tasks(state: Path, networks: list[dict[str, str]], *options: str) -> tuple[bool, dict[str, int]]:
    """Run the role's render and compare tasks against networks without isolation.

    Returns whether the render reported a change, and the comparator's exit
    status for each network. Only the owner of the files differs from the role,
    because the contract runs without privilege.
    """
    tasks = {task["name"]: task for task in yaml.safe_load(ROLE_TASKS.read_text(encoding="utf-8"))}
    render, comparison = tasks[RENDER_TASK], tasks[COMPARE_TASK]
    render["ansible.builtin.template"] |= {
        "src": str(TEMPLATE_ROOT / "net.xml.j2"), "owner": os.getuid(), "group": os.getgid(),
    }
    answer = state / "answer.json"
    play = [{
        "hosts": "localhost", "gather_facts": False,
        "tasks": [render | {"register": "contract_render"}, comparison, {
            "name": "Write what the two tasks answered",
            "ansible.builtin.copy": {
                "content": "{{ [contract_render.changed, network_domains_comparison.results"
                           " | map(attribute='rc') | list] | to_json }}",
                "dest": str(answer), "mode": "0600",
            },
            "check_mode": False,
        }],
    }]
    variables = {
        "network_domains": networks,
        "service_dhcp_leases": declared_leases(),
        "network_domains_describe_only": False,
        "network_domains_config_dir": str(state / "networks"),
        "network_domains_compare_tool": f"{sys.executable} {COMPARATOR}",
        "network_domains_current_xml": {"results": [
            {"item": network, "rc": 0, "stdout": libvirt_copy(without_isolation(render_network(network)))}
            for network in networks
        ]},
    }
    (state / "play.yml").write_text(yaml.safe_dump(play, sort_keys=False), encoding="utf-8")
    (state / "vars.json").write_text(json.dumps(variables), encoding="utf-8")
    answer.unlink(missing_ok=True)
    result = subprocess.run(
        ["ansible-playbook", "-i", "localhost,", "-c", "local", "-e", f"@{state / 'vars.json'}",
         "-e", f"ansible_python_interpreter={sys.executable}", *options, str(state / "play.yml")],
        env=os.environ | {"ANSIBLE_LOCAL_TEMP": str(state / "local"), "ANSIBLE_REMOTE_TEMP": str(state / "remote")},
        text=True, capture_output=True, check=False, timeout=300,
    )
    assert result.returncode == 0, f"the role's tasks failed: {result.stdout}{result.stderr}"
    changed, codes = json.loads(answer.read_text(encoding="utf-8"))
    return changed, dict(zip((network["name"] for network in networks), codes, strict=True))


def check_upgrade(networks: list[dict[str, str]]) -> list[str]:
    """Return what differs from the upgrade docs/network-flows.md describes."""
    failures: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        state = Path(td)
        (state / "networks").mkdir()
        for network in networks:
            (state / "networks" / f"{network['name']}.xml").write_text(
                without_isolation(render_network(network)), encoding="utf-8")
        for what, options, changed, code in (
            ("check mode before the apply", ["--check"], True, 0),
            ("the apply", [], True, 1),
            ("check mode after the refused apply", ["--check"], False, 1),
        ):
            answer = run_role_tasks(state, networks, *options)
            wanted = (changed, {network["name"]: code for network in networks})
            if answer != wanted:
                failures.append(f"{what}: the render and the comparisons answer {answer}, not {wanted}")
    return failures


def main() -> int:
    networks = declared_networks()
    forwards = {network["forward"] for network in networks}
    assert forwards >= {"nat", "isolated"}, f"a forward mode is not covered: {sorted(forwards)}"
    failures = [failure for network in networks
                for failure in check_render(network) + check_network(network)]
    failures += check_upgrade(networks)
    for failure in failures:
        print(failure, file=sys.stderr)
    if failures:
        return 1
    print("network port isolation contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
