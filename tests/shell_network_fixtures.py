"""Network and Machine inventories for the checks that draw the shell.

The networks are the declared ones: each definition is rendered by the role's
own libvirt template and read back through the real `net list` formatter. The
Machines come from `fixtures/shell-inventories.json`. Nothing on the host is
read.
"""
from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace
from unittest.mock import patch

import jinja2
import yaml

import host_quickshell_runtime_contract as runtime

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))
from hyperlabctl.commands.net import NetCommand  # noqa: E402

INVENTORIES = ROOT / "tests/fixtures/shell-inventories.json"


def definitions() -> dict[str, str]:
    """Each declared network rendered by the role's own libvirt template."""
    config = yaml.safe_load((ROOT / "group_vars/all/networks.yml").read_text())
    leases = yaml.safe_load((ROOT / "group_vars/all/services.yml").read_text())["service_dhcp_leases"]
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.filters["regex_replace"] = lambda value, pattern, replacement: re.sub(pattern, replacement, value)
    template = environment.from_string((ROOT / "roles/network_domains/templates/net.xml.j2").read_text())
    return {entry["name"]: template.render(item=entry, service_dhcp_leases=leases)
            for entry in config["network_domains"]}


def network_rows() -> list[dict]:
    """The real net list formatter, with a declared and active network fixture."""
    config = yaml.safe_load((ROOT / "group_vars/all/networks.yml").read_text())
    xml = definitions()
    ctx = SimpleNamespace(config=SimpleNamespace(var=lambda key, default: config.get(key, default)),
                          virsh=lambda verb, name: SimpleNamespace(ok=verb == "net-dumpxml" and name in xml,
                                                                    stdout=xml.get(name, "")))
    with patch("hyperlabctl.commands.net.doc.build", return_value={
        "networks": {"missing": [], "inactive": []}
    }), redirect_stdout(io.StringIO()) as out:
        if NetCommand().run(SimpleNamespace(net_action="list", json=True), ctx) != 0:
            raise SystemExit("Shell network fixtures: the net list fixture failed")
    return json.loads(out.getvalue())


def cases() -> list[dict]:
    """The recorded inventories, each with its Machines and unmanaged domains."""
    return json.loads(INVENTORIES.read_text())["cases"]


def rows_for(case: dict) -> list[dict]:
    """A case's Machines as the inventory bridge lists them."""
    return [dict(runtime.MACHINE_TEMPLATE, name=row["name"], provenance=row["domain"],
                 state=row["state"], networks=row["networks"], network=(row["networks"] or [None])[0],
                 lifecycle="disposable" if row["disposable"] else "permanent",
                 gpu_relation="held" if row["name"] == case["gpu_owner"] else "none",
                 gpu="", vfio=False)
            for row in case["machines"]]
