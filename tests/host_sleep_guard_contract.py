#!/usr/bin/env python3
"""The host does not suspend while a Machine holds a passed-through device.

  1. the libvirt hook starts the inhibitor unit for a domain with a PCI
     hostdev once it has started, starts nothing for any other domain,
     ignores unrelated phases and invalid names, and reports unreadable
     XML at start;
  2. a release stops the domain's unit only if systemd confirms it is active.
     The hook does nothing for an account other than root. A stop in the
     user session would ask for a password
     (problems/session-vm-asked-a-password-when-it-stopped.md);
  3. the unit holds a block inhibitor for sleep, idle, the suspend and
     hibernate keys and the lid (logind ignores sleep inhibitors for the lid
     by default), naming the domain;
  4. libvirt is restarted for the hook only with no domain running.
"""

from __future__ import annotations

import contextlib
import io
import os
import runpy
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
ACTIVE = (0, "active\n")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


class Hook:
    """One run of the hook with a chosen account and a recorded systemctl."""

    def __init__(self, domain: str, phase: str, xml: str, *, reply: tuple[int, str] = (3, "inactive\n"),
                 uid: int = 0, dry_run: bool = True) -> None:
        self.calls: list[list[str]] = []
        self.reply = reply
        out, err = io.StringIO(), io.StringIO()
        with (mock.patch.dict(os.environ),
              mock.patch.object(os, "geteuid", lambda: uid), mock.patch.object(os, "getuid", lambda: uid),
              mock.patch.object(subprocess, "run", self.systemctl),
              mock.patch.object(sys, "argv", [str(HOOK), domain, phase, "begin", "-"]),
              mock.patch.object(sys, "stdin", io.StringIO(xml)),
              contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
            if dry_run:
                os.environ["HYPERLAB_SLEEP_GUARD_DRY_RUN"] = "1"
            else:
                os.environ.pop("HYPERLAB_SLEEP_GUARD_DRY_RUN", None)
            try:
                runpy.run_path(str(HOOK), run_name="__main__")
            except SystemExit as exc:
                self.returncode = exc.code
            else:
                self.returncode = 0
        self.stdout, self.stderr = out.getvalue(), err.getvalue()

    def systemctl(self, argv: list[str], **options: object) -> subprocess.CompletedProcess:
        self.calls.append(argv)
        if argv[1] == "is-active":
            require(options.get("capture_output") is True and options.get("text") is True,
                    f"is-active did not capture text: {options}")
            code, output = self.reply
            return subprocess.CompletedProcess(argv, code, stdout=output, stderr="")
        return subprocess.CompletedProcess(argv, 0)


def unit(domain: str) -> str:
    return f"hyperlab-vfio-inhibit@{domain}.service"


def action(verb: str, domain: str) -> list[str]:
    return ["/usr/bin/systemctl", verb, "--no-block", unit(domain)]


def query(domain: str) -> list[str]:
    return ["/usr/bin/systemctl", "is-active", unit(domain)]


def check_hook() -> None:
    started = Hook("dev-01", "started", VFIO)
    require(started.returncode == 0 and started.calls == []
            and started.stdout.strip() == "ACTION " + " ".join(action("start", "dev-01")),
            f"a VFIO Machine did not take the inhibitor: {started.stdout!r} {started.stderr!r}")
    plain = Hook("srv-01", "started", PLAIN)
    require(plain.returncode == 0 and plain.stdout == "" and plain.calls == [],
            "a Machine without a passed-through device inhibited sleep")
    for domain, phase in (("dev-01", "prepare"), ("dev-01", "stopped"), ("../x", "started"), ("Dev_01", "started"),
                          ("../x", "release")):
        result = Hook(domain, phase, VFIO, reply=ACTIVE)
        require(result.returncode == 0 and result.stdout == "" and result.calls == [],
                f"the hook acted on {domain} {phase}")
    require(Hook("dev-01", "started", "not xml").returncode == 1, "unreadable XML at start was not reported")

    for dry_run in (True, False):
        failures = []
        for phase in ("started", "release"):
            result = Hook("dev-01", phase, VFIO, reply=ACTIVE, uid=1000, dry_run=dry_run)
            if result.returncode != 0 or result.stdout or result.stderr or result.calls:
                failures.append((phase, result.returncode, result.stdout, result.stderr, result.calls))
        require(not failures, f"the hook acted for the user session ({dry_run=}): {failures}")


def check_release() -> None:
    # Neither a successful exit nor the word "active" suffices on its own.
    for reply in (
        (3, "inactive\n"), (3, "failed\n"), (3, "unknown\n"), (3, "activating\n"),
        (1, ""), (1, "active\n"), (0, ""), (0, "inactive\n"), (0, "activating\n"), (0, "invalid\n"),
        (0, "active\nactive\n"), (0, "active\n\n"), (0, "active \n"),
    ):
        for domain, xml, dry_run in (("srv-01", PLAIN, True), ("dev-01", VFIO, False)):
            result = Hook(domain, "release", xml, reply=reply, dry_run=dry_run)
            require(result.returncode == 0 and result.stdout == "" and result.calls == [query(domain)],
                    f"release without confirmed activity ({reply!r}, {dry_run=}) ran {result.calls} {result.stdout!r}")

    for reply in (ACTIVE, (0, "active")):
        released = Hook("dev-01", "release", VFIO, reply=reply)
        require(released.returncode == 0 and released.calls == [query("dev-01")]
                and released.stdout.strip() == "ACTION " + " ".join(action("stop", "dev-01")),
                f"active inhibitor was not released for {reply!r}: {released.calls} {released.stdout!r}")


def check_domain_commands() -> None:
    for domain in ("dev-01", "dev-02"):
        xml = VFIO.replace("dev-01", domain)
        for phase, expected in (("started", [action("start", domain)]),
                                ("release", [query(domain), action("stop", domain)])):
            result = Hook(domain, phase, xml, reply=ACTIVE, dry_run=False)
            require(result.returncode == 0 and result.stdout == "" and result.calls == expected,
                    f"{domain} {phase} ran {result.calls}, expected {expected}")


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
    check_release()
    check_domain_commands()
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
