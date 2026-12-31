#!/usr/bin/env python3
"""No Machine turns off the port isolation of its network.

libvirt keeps an isolated interface apart only from other isolated ones, and
an interface that sets its own value does not take the network's. One Machine
with <port isolated='no'/> would reach every neighbour, and be reached by it.
The domain XML guard (tools/guest_xml_contract.py) therefore:

  1. accepts the domains the template renders, which carry no <port>, and an
     interface that says isolated='yes';
  2. refuses a <port> with any other value, or with none, on any interface,
     in the expected as in the actual XML, before it compares the fields;
  3. reports it together with an exposed display server;
  4. refuses it with the --allow-legacy-* flags as well.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from graphics_exposure_contract import (  # noqa: E402
    GUARD,
    SPICE_LOOPBACK,
    guard,
    mutate,
    rendered_domains,
)

LEGACY_FLAGS = (
    "--allow-legacy-missing-dac-relabel",
    "--allow-legacy-missing-spice-sound",
    "--allow-legacy-duplex-codec",
    "--allow-legacy-shared-identity",
)
REFUSAL = "domain XML lets a Machine turn off its network's port isolation:"
EXPOSURE = "domain XML exposes a display server beyond loopback:"


def with_port(xml: str, port: str) -> str:
    """The rendered domain with a <port> element inside its only interface."""
    return mutate(xml, "</interface>", f"  {port}\n    </interface>")


def guard_with_flags(expected: str, actual: str) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "expected.xml").write_text(expected)
        (Path(td) / "actual.xml").write_text(actual)
        return subprocess.run(
            [sys.executable, str(GUARD), "--expected", f"{td}/expected.xml",
             "--actual", f"{td}/actual.xml", *LEGACY_FLAGS],
            capture_output=True, text=True, check=False)


def wrong(label: str, result: subprocess.CompletedProcess, code: int, stderr: list[str]) -> list[str]:
    """What differs from the exit code and the exact lines the guard must print."""
    problems = []
    if result.returncode != code:
        problems.append(f"{label}: exit {result.returncode}, not {code}")
    if result.stderr.splitlines() != stderr:
        problems.append(f"{label}: stderr {result.stderr.splitlines()}, not {stderr}")
    if code == 0 and result.stdout != "domain XML contract: OK\n":
        problems.append(f"{label}: stdout {result.stdout!r}")
    return problems


def main() -> int:
    domains = rendered_domains()
    xml = domains["standard"]
    off = with_port(xml, '<port isolated="no"/>')
    second = mutate(
        xml, "</devices>",
        '  <interface type="network">\n      <source network="dirty"/>\n'
        '      <port isolated="no"/>\n    </interface>\n  </devices>')
    exposed = mutate(
        off, SPICE_LOOPBACK,
        '<graphics type="spice" autoport="yes" listen="0.0.0.0">\n'
        '      <listen type="address" address="0.0.0.0"/>')

    problems = []
    for name, rendered in domains.items():
        problems += wrong(f"the rendered {name} domain", guard(rendered, rendered), 0, [])
    problems += wrong("isolated='yes'", guard(xml, with_port(xml, '<port isolated="yes"/>')), 0, [])
    problems += wrong(
        "isolated='no'", guard(xml, off), 1,
        [REFUSAL, "- actual: interface 1 sets its port isolation to 'no'"])
    problems += wrong(
        "isolated='no' on the expected side", guard(off, xml), 1,
        [REFUSAL, "- expected: interface 1 sets its port isolation to 'no'"])
    problems += wrong(
        "a <port> without the attribute", guard(xml, with_port(xml, "<port/>")), 1,
        [REFUSAL, "- actual: interface 1 sets its port isolation to None"])
    problems += wrong(
        "a second <port> that says no",
        guard(xml, with_port(xml, '<port isolated="yes"/><port isolated="no"/>')), 1,
        [REFUSAL, "- actual: interface 1 sets its port isolation to 'no'"])
    # Exact lines: interface 1 is not named and no field drift is reported.
    problems += wrong(
        "isolated='no' on a second interface", guard(xml, second), 1,
        [REFUSAL, "- actual: interface 2 sets its port isolation to 'no'"])
    problems += wrong(
        "isolated='no' and an exposed display", guard(xml, exposed), 1,
        [EXPOSURE, *["- actual: spice graphics listens on '0.0.0.0', not loopback"] * 2,
         REFUSAL, "- actual: interface 1 sets its port isolation to 'no'"])
    problems += wrong(
        "isolated='no' with every legacy flag", guard_with_flags(xml, off), 1,
        [REFUSAL, "- actual: interface 1 sets its port isolation to 'no'"])

    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return 1
    print("Interface port isolation contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
