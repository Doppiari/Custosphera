#!/usr/bin/env python3
"""The host does not suspend while a Machine holds a passed-through device.

  1. the libvirt hook starts the inhibitor unit for a domain with a PCI
     hostdev once it has started, starts nothing for any other domain, stops
     the unit when libvirt releases the domain, ignores other phases and
     names it does not accept, and reports unreadable XML at start;
  2. a release stops only a unit that is running, and the hook does nothing
     for an account other than root: libvirt runs it for the VMs of the user
     session too, where a stop asks for a password
     (problems/session-vm-asked-a-password-when-it-stopped.md);
  3. the unit holds a block inhibitor for sleep, idle, the suspend and
     hibernate keys and the lid (logind ignores sleep inhibitors for the lid
     by default), naming the domain;
  4. libvirt is restarted for the hook only with no domain running.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/host_sleep_guard"
HOOK = ROLE / "files/hyperlab-vfio-sleep-guard.py"
VFIO = ("<domain><name>dev-01</name><devices><hostdev mode='subsystem' type='pci' managed='yes'>"
        "<source><address domain='0x0000' bus='0x01' slot='0x00' function='0x0'/></source></hostdev>"
        "</devices></domain>")
PLAIN = "<domain><name>srv-01</name><devices><disk type='file' device='disk'/></devices></domain>"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


class Hook:
    """One run of the hook with a chosen account and a recorded systemctl."""

    def __init__(self, domain: str, phase: str, xml: str, *, state: str = "inactive", uid: int = 0,
                 dry_run: bool = True) -> None:
        self.calls: list[list[str]] = []
        self.state = state
        spec = importlib.util.spec_from_file_location("hyperlab_vfio_sleep_guard", HOOK)
        module = importlib.util.module_from_spec(spec)
        out, err = io.StringIO(), io.StringIO()
        with (mock.patch.dict(os.environ, {"HYPERLAB_SLEEP_GUARD_DRY_RUN": "1" if dry_run else "0"}),
              mock.patch.object(os, "geteuid", lambda: uid), mock.patch.object(os, "getuid", lambda: uid),
              mock.patch.object(subprocess, "run", self.systemctl),
              mock.patch.object(sys, "stdin", io.StringIO(xml)),
              contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
            spec.loader.exec_module(module)
            self.returncode = module.main(["qemu", domain, phase, "begin", "-"])
        self.stdout, self.stderr = out.getvalue(), err.getvalue()

    def systemctl(self, argv: list[str], **_options: object) -> subprocess.CompletedProcess:
        self.calls.append(argv)
        code = 0
        if argv[1] == "is-active":
            # What systemctl answers: 0 only for "active", and no word at
            # all when it cannot reach the manager.
            code = {"active": 0, "": 1}.get(self.state, 3)
        return subprocess.CompletedProcess(argv, code, stdout=f"{self.state}\n" if self.state else "", stderr="")


def unit(domain: str) -> str:
    return f"hyperlab-vfio-inhibit@{domain}.service"


def action(verb: str, domain: str) -> list[str]:
    return ["/usr/bin/systemctl", verb, "--no-block", unit(domain)]


def query(domain: str) -> list[str]:
    return ["/usr/bin/systemctl", "is-active", unit(domain)]


def check_hook() -> None:
    started = Hook("dev-01", "started", VFIO)
    require(started.returncode == 0 and started.stdout.strip() == "ACTION " + " ".join(action("start", "dev-01")),
            f"a VFIO Machine did not take the inhibitor: {started.stdout!r} {started.stderr!r}")
    plain = Hook("srv-01", "started", PLAIN)
    require(plain.returncode == 0 and plain.stdout == "", "a Machine without a passed-through device inhibited sleep")
    for domain, phase in (("dev-01", "prepare"), ("dev-01", "stopped"), ("../x", "started"), ("Dev_01", "started"),
                          ("../x", "release")):
        result = Hook(domain, phase, VFIO, state="active")
        require(result.returncode == 0 and result.stdout == "" and result.calls == [],
                f"the hook acted on {domain} {phase}")
    require(Hook("dev-01", "started", "not xml").returncode == 1, "unreadable XML at start was not reported")

    # An empty answer is a question that failed. Root is never asked for a
    # password, and an inhibitor left behind would keep the host awake.
    for state in ("active", "activating", ""):
        released = Hook("dev-01", "release", VFIO, state=state)
        require(released.returncode == 0
                and released.stdout.strip() == "ACTION " + " ".join(action("stop", "dev-01")),
                f"the inhibitor outlives the Machine (unit state {state!r}): {released.stdout!r}")
    for state in ("inactive", "failed", "unknown"):
        released = Hook("srv-01", "release", PLAIN, state=state)
        require(released.returncode == 0 and released.stdout == "",
                f"a release stopped a unit that was not running ({state}): {released.stdout!r}")

    for phase in ("started", "release"):
        result = Hook("dev-01", phase, VFIO, state="active", uid=1000)
        require(result.returncode == 0 and result.stdout == "" and result.calls == [],
                f"the hook acted for the user session on {phase}: {result.stdout!r} {result.calls}")

    # The commands themselves, outside the dry run.
    for phase, state, expected in (
        ("started", "inactive", [action("start", "dev-01")]),
        ("release", "active", [query("dev-01"), action("stop", "dev-01")]),
        ("release", "inactive", [query("dev-01")]),
    ):
        real = Hook("dev-01", phase, VFIO, state=state, dry_run=False)
        require(real.returncode == 0 and real.stdout == "" and real.calls == expected,
                f"{phase} with the unit {state} ran {real.calls}, not {expected}")


def check_hook_as_an_account() -> None:
    """The file itself, run as libvirt runs it, by an account that is not root."""
    account = {"user": 65534, "group": 65534, "extra_groups": []} if os.geteuid() == 0 else {}
    env = dict(os.environ, HYPERLAB_SLEEP_GUARD_DRY_RUN="1")
    for phase in ("started", "release"):
        # The source travels as an argument: the checkout may be closed to nobody.
        result = subprocess.run(["/usr/bin/python3", "-I", "-c", HOOK.read_text(), "dev-01", phase, "begin", "-"],
                                input=VFIO, capture_output=True, text=True, env=env, cwd="/", check=False, **account)
        require(result.returncode == 0 and result.stdout == "" and result.stderr == "",
                f"the hook acted for an ordinary account on {phase}: {result.stdout!r} {result.stderr!r}")


def main() -> int:
    check_hook()
    check_hook_as_an_account()

    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    service = jinja2.Template((ROLE / "templates/hyperlab-vfio-inhibit@.service.j2").read_text()).render(**defaults)
    require("--mode=block" in service and "systemd-inhibit" in service and "%i" in service, "the unit does not block sleep")
    what = defaults["host_sleep_guard_what"].split(":")
    for needed in ("sleep", "idle", "handle-suspend-key", "handle-hibernate-key", "handle-lid-switch"):
        require(needed in what, f"the inhibitor does not cover {needed}")

    handlers = (ROLE / "handlers/main.yml").read_text()
    require(handlers.index("Refuse a libvirt restart while any domain is active")
            < handlers.index("- name: Restart libvirt for the sleep guard hook\n  listen"),
            "libvirt could restart with Machines running")
    bricks = yaml.safe_load((ROOT / "group_vars/all/bricks.yml").read_text())
    require(bricks["brick_requires"]["host_sleep_guard"] == ["kvm_host"]
            and bricks["brick_playbooks"]["host_sleep_guard"] == "playbooks/host-sleep-guard.yml",
            "the sleep guard brick is not in the graph")
    print("Host sleep guard contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
