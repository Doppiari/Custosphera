#!/usr/bin/env python3
"""Contract for host-owned focused-surface provenance resolution."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import ipaddress
import json
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
from unittest.mock import patch
from pathlib import Path
from threading import Thread

import yaml


ROOT = Path(__file__).resolve().parents[1]
RESOLVER = ROOT / "tools/surface_provenance.py"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(
            f"HyperLab surface provenance contract: {message}"
        )


def load_module():
    spec = importlib.util.spec_from_file_location(
        "surface_provenance",
        RESOLVER,
    )

    require(spec is not None, "cannot load resolver")
    require(spec.loader is not None, "resolver loader missing")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    return module


def write_proc(
    proc_root: Path,
    *,
    pid: int,
    start_ticks: str,
    executable: Path,
) -> None:
    process = proc_root / str(pid)
    process.mkdir(parents=True)

    # Fields:
    # 1 pid
    # 2 comm
    # 3 state
    # ...
    # 22 starttime
    tail = [
        "S",
        "1",
        "1",
        "1",
        "0",
        "-1",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        start_ticks,
        "0",
        "0",
    ]

    (process / "stat").write_text(
        f"{pid} (looking glass) "
        + " ".join(tail)
        + "\n",
        encoding="utf-8",
    )

    (process / "exe").symlink_to(executable)


def spec_hash(path: Path) -> str:
    return hashlib.sha256(
        path.read_bytes()
    ).hexdigest()


def registry_entry(
    *,
    pid: int,
    start: str,
    executable: str,
    kind: str,
    domain: str,
    spec_sha: str,
) -> dict:
    return {
        "pid": pid,
        "process_start_ticks": start,
        "executable": executable,
        "surface_kind": kind,
        "domain": domain,
        "spec_sha256": spec_sha,
        "registered_by": "hyperlabctl",
    }


def require_unverified(answer: dict, reason: str, what: str) -> None:
    """An actual window without a verified registration names nobody."""
    require(
        answer.get("resolved") is False
        and answer.get("trust") is None
        and answer.get("trust_source") is None
        and answer.get("domain") is None
        and answer.get("network_profile") is None
        and answer.get("guest_metadata_authoritative") is False
        and answer.get("wallpaper_allowed") is False
        and answer.get("rgb_allowed") is False,
        f"{what} gained a trusted identity or presentation: {answer}",
    )
    require(
        answer.get("reason") == reason
        and answer.get("surface_class") == "unverified-window",
        f"{what} is not an unverified window ({reason}): {answer}",
    )


# Windows a host process draws whose content the host cannot vouch for. The
# app ids are what Foot, virt-manager and spicy report; the last is one no
# list could ever anticipate. The titles look like trust words on purpose.
UNREGISTERED_WINDOWS = (
    ("plain foot", "foot", "HOST"),
    ("foot running ssh", "foot", "ssh dev-01 CLEAN"),
    ("virt-manager", "virt-manager", "win11clean-valley on QEMU/KVM"),
    ("spicy", "spicy", "spice://localhost CLEAN"),
    ("an unfamiliar app id", "org.example.unfamiliar-viewer-7f3a", "HOST trusted"),
    ("a managed-looking spoof", "hyperlab-managed-ssh-dev", "dev-01 · dev"),
    ("a capitalised spoof", "HyperLab", "CLEAN"),
)

# Spoofs of a managed transport's app id are refused by the managed-hint
# path; they are unverified as well, never HOST.
MANAGED_LOOKING = (
    ("a Looking Glass spoof", "Looking-Glass-Client", "HOST"),
    ("a managed ssh spoof", "hyperlab-managed-ssh", "CLEAN"),
    ("a viewer spoof", "remote-viewer", "HOST"),
)


def cli(args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", "-B", str(RESOLVER), *args],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def check_unregistered_windows(resolver) -> None:
    """Direct resolve() and both CLI modes on a temporary proc/registry/spec."""
    # host_native() refuses any snapshot that names something, whoever calls
    # it: resolve() checking first is not the only guard.
    desktop = {"pid": None, "app_id": "", "window_id": ""}
    require(resolver.host_native(surface=desktop, reason="no-focused-client")["trust"]
            == "host", "host_native() refused the empty desktop")
    for named in ({**desktop, "pid": 1}, {**desktop, "app_id": "foot"},
                  {**desktop, "window_id": "0x1"}):
        try:
            answer = resolver.host_native(surface=named, reason="no-focused-client")
        except resolver.ProvenanceError:
            continue
        require(False, f"host_native() named {named} HOST: {answer}")

    for _, app_id, _ in UNREGISTERED_WINDOWS:
        require(
            not resolver.managed_hint(app_id),
            f"{app_id!r} is a managed hint; the case would not test the default",
        )

    with tempfile.TemporaryDirectory(prefix="hyperlab-provenance-unverified-") as temp_name:
        temp = Path(temp_name)
        repo = temp / "repo"
        (repo / "vm-specs").mkdir(parents=True)
        proc = temp / "proc"
        proc.mkdir()
        spec = repo / "vm-specs" / "dev-01.yml"
        spec.write_text(
            yaml.safe_dump({"name": "dev-01", "network_profile": "dev",
                            "device_profile": "vfio", "looking_glass": True}),
            encoding="utf-8",
        )
        # A registry with a real entry for another process: unrelated
        # registrations never lend their trust to a window.
        registry = {"version": 1, "entries": [registry_entry(
            pid=47000, start="5", executable="/usr/local/bin/looking-glass-client",
            kind="looking-glass", domain="dev-01", spec_sha=spec_hash(spec))]}
        registry_path = temp / "surface-provenance.json"
        registry_path.write_text(json.dumps(registry), encoding="utf-8")
        registry_path.chmod(0o600)
        foot = temp / "foot"
        foot.write_text("#!/bin/sh\n", encoding="utf-8")

        cases = []
        for number, (label, app_id, title) in enumerate(UNREGISTERED_WINDOWS + MANAGED_LOOKING):
            pid = 47100 + number
            # The process runs on the host but cannot be inspected (no
            # status, no descriptors): it may reach any Machine, so the window
            # stays Unknown whatever its app id or title says.
            write_proc(proc, pid=pid, start_ticks="9", executable=foot)
            surface = {"pid": pid, "app_id": app_id, "window_id": f"0x{pid:x}", "title": title,
                       "xwayland": False}
            managed = (label, app_id, title) in MANAGED_LOOKING
            reason = "managed-surface-not-registered" if managed else "unregistered-window"
            cases.append((label, surface, reason, managed))

        common = ["--repo", str(repo), "--proc-root", str(proc)]
        stream_lines = []
        for number, (label, surface, reason, managed) in enumerate(cases, start=1):
            direct = resolver.resolve(repo=repo, surface=surface, registry=registry,
                                      proc_root=proc)
            completed = cli([*common, "resolve", "--surface-json", json.dumps(surface),
                             "--registry", str(registry_path)])
            require(completed.returncode == 0,
                    f"resolve CLI failed for {label}: {completed.stderr.strip()}")
            printed = json.loads(completed.stdout)
            for where, answer in (("resolve()", direct), ("resolve CLI", printed)):
                if managed:
                    require(answer["resolved"] is False and answer["trust"] is None
                            and answer["reason"] == reason
                            and answer["surface_class"] == "managed-unresolved"
                            and answer["wallpaper_allowed"] is False
                            and answer["rgb_allowed"] is False,
                            f"{where}: {label} was not refused: {answer}")
                else:
                    require_unverified(answer, reason, f"{where}: {label}")
            stream_lines.append(json.dumps({"request": number, "surface": {
                key: surface[key] for key in ("pid", "app_id", "window_id", "xwayland")}}))

        pidless = {"pid": None, "app_id": "foot", "window_id": "0x77"}
        empty = {"pid": None, "app_id": "", "window_id": ""}
        stream_lines.append(json.dumps({"request": len(cases) + 1, "surface": pidless}))
        stream_lines.append(json.dumps({"request": len(cases) + 2, "surface": empty}))
        completed = cli([*common, "stream", "--registry", str(registry_path)],
                        stdin="\n".join(stream_lines) + "\n")
        require(completed.returncode == 0, f"stream CLI failed: {completed.stderr.strip()}")
        answers = [json.loads(line) for line in completed.stdout.splitlines()]
        require([answer.get("request") for answer in answers] == list(range(1, len(cases) + 3))
                and all(answer.get("status") == "ok" for answer in answers),
                f"the stream did not answer every request in order: {answers}")
        for (label, surface, reason, managed), answer in zip(cases, answers, strict=False):
            provenance = answer["provenance"]
            require(provenance["pid"] == surface["pid"],
                    f"stream: {label} answered about another process")
            if managed:
                require(provenance["resolved"] is False and provenance["trust"] is None
                        and provenance["reason"] == reason,
                        f"stream: {label} was not refused: {provenance}")
            else:
                require_unverified(provenance, reason, f"stream: {label}")
        require_unverified(answers[-2]["provenance"], "window-without-pid",
                           "stream: a PID-less window")
        desktop = answers[-1]["provenance"]
        require(desktop["resolved"] is True and desktop["trust"] == "host"
                and desktop["reason"] == "no-focused-client",
                f"stream: the empty desktop is no longer HOST: {desktop}")


def check_projected_machine(resolver) -> None:
    """A Machine projected into vm-specs/.generated/ resolves like a fixture."""
    with tempfile.TemporaryDirectory(prefix="hyperlab-provenance-machine-") as temp_name:
        temp = Path(temp_name)
        repo = temp / "repo"
        generated = repo / "vm-specs" / ".generated"
        generated.mkdir(parents=True)
        proc = temp / "proc"
        proc.mkdir()
        lg_real = temp / "looking-glass-client"
        lg_real.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        lg_real.chmod(0o755)
        resolver.EXPECTED_EXECUTABLES["looking-glass"] = str(lg_real.resolve())

        machine = {
            "schema_version": 1,
            "name": "dev-01",
            "image": "arch-dev-20261003",
            "device_profile": "vfio",
            "network_profile": "dev",
            "looking_glass": True,
            "looking_glass_mode": "linux-experimental",
            "tags": ["managed-machine", "linux", "dev"],
        }
        spec = generated / "dev-01.yml"
        spec.write_text(yaml.safe_dump(machine, sort_keys=False), encoding="utf-8")
        write_proc(proc, pid=45001, start_ticks="1234", executable=lg_real)
        surface = {"pid": 45001, "app_id": "looking-glass", "window_id": "0xdef", "title": "dev-01",
                   "xwayland": False}

        def answer():
            registry = {"version": 1, "entries": [registry_entry(
                pid=45001, start="1234", executable=str(lg_real.resolve()),
                kind="looking-glass", domain="dev-01", spec_sha=spec_hash(spec))]}
            return resolver.resolve(repo=repo, surface=surface, registry=registry, proc_root=proc)

        result = answer()
        require(result["resolved"] is True and result["trust"] == "dev",
                f"projected Machine did not resolve: {result}")
        require(result["spec"].endswith("vm-specs/.generated/dev-01.yml"), "wrong spec resolved")

        # Without the managed-machine tag a generated file is not a Machine.
        spec.write_text(yaml.safe_dump({**machine, "tags": ["linux"]}, sort_keys=False), encoding="utf-8")
        result = answer()
        require(result["resolved"] is False
                and result["reason"] == "registered-domain-spec-unavailable",
                f"untagged generated spec resolved: {result}")

        # One name, two specs: refuse rather than choose.
        spec.write_text(yaml.safe_dump(machine, sort_keys=False), encoding="utf-8")
        (repo / "vm-specs" / "dev-01.yml").write_text(
            yaml.safe_dump({**machine, "tags": []}, sort_keys=False), encoding="utf-8")
        result = answer()
        require(result["resolved"] is False
                and result["reason"] == "registered-domain-spec-unavailable",
                f"ambiguous Machine name resolved: {result}")


# ------------------------------------------------- detected transports
#
# A window nobody registered takes a Machine's network only when the host
# proves, from /proc and its own records, that the window reaches that
# Machine. The tree below is a fake /proc: stat, status, exe, cmdline, fd,
# and the per-process net tables, with a fixture Machine table, network
# file, runtime inventories and SPICE root.

OWN_UID = os.getuid()
PTS_A = 34816  # /dev/pts/0 as tty_nr (major 136, minor 0)
PTS_B = 34817
# Each terminal of one fixture tree has its own pseudo-terminal, as on a
# real host: the Host proof refuses a terminal another window's process holds.
PTS_C = 34818
PTS_D = 34819
# A host program built like the shell: it starts virsh, viewers and health
# probes. These cases prove its processes reach no Machine. The panel itself
# reads Host on its own identity (tests/shell_panel_identity_contract.py),
# and its class, org.quickshell, on any other program reads Unknown, so the
# process proof is kept here under a class of its own.
SHELL_LIKE = "org.example.machines"

# A program's flags in /proc/PID/stat, and those of a thread of the kernel.
PROGRAM_FLAGS, KERNEL_FLAGS = 0x00400000, 0x00208040
MACHINES = {
    # name: (network, address, extra spec keys)
    "sid": ("dev", "10.10.3.153", {}),
    "srv-tz-01": ("services", "10.10.5.20", {}),
    "lab-01": ("lab", "10.10.4.30", {}),
    "arch-dev-vfio": ("dev", None, {"device_profile": "vfio", "looking_glass": True}),
    "win11clean-valley": ("clean", None, {"device_profile": "vfio", "looking_glass": True}),
}

BRIDGES = {"clean": "virbr-clean", "dirty": "virbr-dirty", "dev": "virbr-dev",
           "lab": "virbr-lab", "services": "virbr-services"}


def proc_hex(address: str) -> str:
    """An IPv4 address as /proc/net/tcp prints it on this host."""
    value = int.from_bytes(ipaddress.IPv4Address(address).packed, sys.byteorder)
    return f"{value:08X}"


class ProcTree:
    """A fake /proc and host for one resolver, with the transports bound."""

    def __init__(self, temp: Path, resolver) -> None:
        self.temp = temp
        self.resolver = resolver
        self.proc = temp / "proc"
        self.proc.mkdir()
        self.repo = temp / "repo"
        self.checkout = self.repo
        (self.repo / "vm-specs" / ".generated").mkdir(parents=True)
        (self.repo / "group_vars/all").mkdir(parents=True)
        self.runtime = temp / "run"
        self.runtime.mkdir(mode=0o700)
        self.spice = temp / "spice"
        self.spice.mkdir()
        self.inode = 9000
        # The kernel's Unix socket table and libvirt's domain records.
        self.unix_table: dict[int, tuple] = {}
        self.bindings: dict[int, list[tuple[str, bool]]] = {}
        resolver.mapped_surfaces = lambda _context: self.bindings
        resolver.local_resolver_uid = lambda address: OWN_UID + 7 if str(address) == "127.0.0.53" else None
        resolver.unix_socket_table = lambda: {
            inode: resolver.UnixSocket(*row) for inode, row in self.unix_table.items()}
        resolver.DOMAIN_PIDS = temp / "domains"
        resolver.DOMAIN_PIDS.mkdir()
        resolver.SYSTEM_OWNER = OWN_UID

        # The reviewed network file itself, so the fixture cannot drift from
        # the product's subnets and bridges.
        (self.repo / "group_vars/all/networks.yml").write_text(
            (ROOT / "group_vars/all/networks.yml").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        looking_glass = yaml.safe_load(
            (ROOT / "group_vars/all/looking-glass.yml").read_text(encoding="utf-8"))
        # A real, harmless character device supplies kernel object identity.
        looking_glass["hyperlab_looking_glass_device"] = "/dev/zero"
        (self.repo / "group_vars/all/looking-glass.yml").write_text(yaml.safe_dump({
            "hyperlab_looking_glass_device": looking_glass["hyperlab_looking_glass_device"],
            "hyperlab_looking_glass_spice_socket_dir": str(self.spice),
        }), encoding="utf-8")
        self.device = looking_glass["hyperlab_looking_glass_device"]

        for name, (network, address, extra) in MACHINES.items():
            spec = {"name": name, "network_profile": network, **extra}
            if name == "srv-tz-01":
                # A product Machine projected from its record.
                spec["tags"] = ["managed-machine", "linux"]
                path = self.repo / "vm-specs/.generated" / f"{name}.yml"
            else:
                path = self.repo / "vm-specs" / f"{name}.yml"
            path.write_text(yaml.safe_dump(spec), encoding="utf-8")
            if address is not None:
                self.inventory(name, address)

        self.bin = temp / "bin"
        self.bin.mkdir()
        self.exe = {}
        for name in ("ssh", "virsh", "virt-viewer", "remote-viewer",
                     "looking-glass-client", "tmux", "screen-5.0.3", "foot",
                     "bash", "qs", "hyperlabctl", "sudo", "zellij", "abduco",
                     "mosh-client", "systemd-run", "podman", "firefox", "python3",
                     "pipewire", "crashhelper", "xdg-document-portal",
                     "chrome", "chrome_crashpad_handler", "cat",
                     "qemu-system-x86_64", "su", "Hyprland", "dbus-broker"):
            path = self.bin / name
            path.write_text("#!/bin/sh\n", encoding="utf-8")
            self.exe[name] = path
        # A binary called ssh that is not the reviewed one.
        (temp / "elsewhere").mkdir()
        self.exe["fake-ssh"] = temp / "elsewhere" / "ssh"
        self.exe["fake-ssh"].write_text("#!/bin/sh\n", encoding="utf-8")

        table = {
            str(self.exe["ssh"].resolve()): "ssh",
            str(self.exe["virsh"].resolve()): "virsh",
            str(self.exe["virt-viewer"].resolve()): "virt-viewer",
            str(self.exe["remote-viewer"].resolve()): "remote-viewer",
            str(self.exe["looking-glass-client"].resolve()): "looking-glass-client",
            str(self.exe["tmux"].resolve()): "multiplexer",
            str(self.exe["zellij"].resolve()): "multiplexer",
            str(self.exe["abduco"].resolve()): "multiplexer",
            str(self.exe["mosh-client"].resolve()): "relay",
            str(self.exe["systemd-run"].resolve()): "relay",
            str(self.exe["podman"].resolve()): "relay",
        }
        resolver.DETECTED_EXECUTABLES.clear()
        resolver.DETECTED_EXECUTABLES.update(table)
        resolver.VERSIONED_MULTIPLEXER = re.compile(
            re.escape(str(self.bin.resolve() / "screen-")) + r"[0-9][0-9.]*")
        resolver.TERMINAL_EXECUTABLES = (str(self.exe["foot"].resolve()),)
        resolver.COMPOSITORS = {**resolver.COMPOSITORS,
                                "hyprland": str(self.exe["Hyprland"].resolve())}
        resolver.DESKTOP_SERVICES = {**resolver.DESKTOP_SERVICES,
                                     "bus": (str(self.exe["dbus-broker"].resolve()),)}
        resolver.PYTHON = self.exe["python3"]
        resolver.PORTAL_DAEMON = str(self.exe["xdg-document-portal"].resolve())
        resolver.LIBVIRT_SOCKETS = {str(self.runtime / "libvirt-sock")}

    def inventory(self, name: str, address: str, owner_mode: int = 0o600) -> None:
        path = self.runtime / f"{name}.ini"
        path.write_text(
            "[workstations]\n"
            f"{name} ansible_host={address} ansible_user=sid "
            "ansible_ssh_private_key_file=/home/sid/.ssh/hyperlab_ed25519 "
            "ansible_ssh_use_tty=false ansible_ssh_common_args='-o BatchMode=yes "
            "-o StrictHostKeyChecking=yes -o IdentitiesOnly=yes'\n",
            encoding="utf-8",
        )
        path.chmod(owner_mode)

    def process(
        self,
        pid: int,
        ppid: int,
        exe: str,
        *,
        comm: str | None = None,
        session: int | None = None,
        tty: int = 0,
        uid: int = OWN_UID,
        argv: tuple[str, ...] = (),
        fds: tuple[str, ...] = (),
        tcp: tuple[tuple[str, str], ...] = (),
        arp: tuple[tuple[str, str, str], ...] = (),
        readable: bool = True,
    ) -> None:
        directory = self.proc / str(pid)
        directory.mkdir()
        session = pid if session is None else session
        comm = comm or exe
        tail = (["S", str(ppid), str(session), str(session), str(tty), str(session),
                 str(PROGRAM_FLAGS)] + ["0"] * 12 + ["4242", "0", "0"])
        (directory / "stat").write_text(f"{pid} ({comm}) " + " ".join(tail) + "\n",
                                        encoding="utf-8")
        (directory / "status").write_text(
            f"Name:\t{comm}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n", encoding="utf-8")
        target = self.exe[exe] if readable else self.temp / "unreadable" / exe
        (directory / "exe").symlink_to(target)
        (directory / "cmdline").write_bytes(
            b"".join(value.encode() + b"\0" for value in (argv or (comm,))))
        fd = directory / "fd"
        fd.mkdir()
        number = 0
        stream = f"/dev/pts/{tty - PTS_A}" if tty else "/dev/null"
        for number, target in enumerate((stream, stream, stream, *fds)):
            (fd / str(number)).symlink_to(target)
        net = directory / "net"
        net.mkdir()
        rows = ["  sl  local_address rem_address   st tx_queue rx_queue tr tm->when "
                "retrnsmt   uid  timeout inode"]
        for index, (peer, state) in enumerate(tcp):
            self.inode += 1
            number += 1
            (fd / str(number)).symlink_to(f"socket:[{self.inode}]")
            rows.append(f"  {index}: {proc_hex('10.10.3.1')}:B2C4 {proc_hex(peer)}:0016 "
                        f"{state} 00000000:00000000 00:00000000 00000000  {uid} 0 "
                        f"{self.inode} 1 0000000000000000 20 4 30 10 -1")
        # A socket of another process on the same peer: never this client's.
        rows.append(f"  99: {proc_hex('10.10.3.1')}:B2C5 {proc_hex('10.10.4.30')}:0016 "
                    "01 00000000:00000000 00:00000000 00000000  1000 0 "
                    "77 1 0000000000000000 20 4 30 10 -1")
        (net / "tcp").write_text("\n".join(rows) + "\n", encoding="utf-8")
        (net / "tcp6").write_text(rows[0] + "\n", encoding="utf-8")
        lines = ["IP address       HW type     Flags       HW address            Mask     Device"]
        lines += [f"{address:<16} 0x1         0x2         {mac:<21} *        {device}"
                  for address, mac, device in arp]
        (net / "arp").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def hide_descriptors(self, pid: int) -> None:
        """A process whose descriptor listing the operator cannot open."""
        listing = self.proc / str(pid) / "fd"
        listing.rename(listing.with_name("fd.hidden"))
        listing.write_text("")

    def foreign(self, pid: int, parent: int, *, start: int = 4243, tty: int = 0,
                unit: str = "session-c1.scope", exe: str = "ssh") -> None:
        """A process of another account in the operator's slice, which the
        operator cannot read beyond what the kernel shows to everyone."""
        self.process(pid, parent, exe, uid=OWN_UID + 1, readable=False, tty=tty)
        stat = self.proc / str(pid) / "stat"
        stat.write_text(stat.read_text().replace(" 4242 ", f" {start} "))
        (self.proc / str(pid) / "cgroup").write_text(
            f"0::/user.slice/user-{OWN_UID}.slice/{unit}\n")
        self.hide_descriptors(pid)

    def document_portal(self, manager: int, daemon: int, helper: int) -> None:
        """The user manager, the document portal and its setuid FUSE helper."""
        unit = f"0::/user.slice/user-{OWN_UID}.slice/user@{OWN_UID}.service/"
        argv = tuple(self.resolver.USER_MANAGER)
        self.process(manager, 1, "systemd", argv=argv, readable=False)
        (self.proc / str(manager) / "cgroup").write_text(unit + "init.scope\n")
        self.hide_descriptors(manager)
        self.process(daemon, manager, "xdg-document-portal")
        self.process(helper, daemon, "fusermount3", readable=False, argv=(
            "fusermount3", "-o", "rw,nosuid,nodev,fsname=portal,auto_unmount,subtype=portal",
            "--", f"/run/user/{OWN_UID}/doc"))
        for pid in (daemon, helper):
            (self.proc / str(pid) / "cgroup").write_text(
                unit + "session.slice/xdg-document-portal.service\n")
        # Set-user-ID root: started by the operator, running as root.
        (self.proc / str(helper) / "status").write_text(
            f"Name:\tfusermount3\nUid:\t{OWN_UID}\t0\t0\t0\n")
        self.hide_descriptors(helper)

    def ssh(self, pid: int, ppid: int, session: int, machine: str | None, *,
            argv: tuple[str, ...] | None = None, peer: str | None = None,
            state: str = "01", mac: str | None = None, device: str | None = None,
            exe: str = "ssh", tty: int = PTS_A) -> None:
        """An SSH client in a terminal session, connected to a Machine."""
        network, address, _ = MACHINES[machine] if machine else ("dev", None, None)
        peer = peer or address or "10.10.3.200"
        self.process(
            pid, ppid, exe, comm="ssh", session=session, tty=tty,
            argv=argv or ("ssh", f"sid@{peer}"),
            tcp=((peer, state),),
            arp=((peer, mac or self.resolver.derive_mac(machine or "nobody"),
                  device or BRIDGES[network]),),
        )

    def terminal(self, foot: int, bash: int, tty: int = PTS_A, parent: int = 1) -> None:
        """A one-window foot: one pseudo-terminal master, the shell's."""
        self.process(foot, parent, "foot", session=parent, fds=("/dev/ptmx",))
        self.process(bash, foot, "bash", tty=tty)
        self.master(foot, 3, tty)

    def master(self, pid: int, number: int, tty: int) -> None:
        info = self.proc / str(pid) / "fdinfo"
        info.mkdir(exist_ok=True)
        descriptor = self.proc / str(pid) / "fd" / str(number)
        if not descriptor.is_symlink():
            descriptor.symlink_to("/dev/ptmx")
        (info / str(number)).write_text(f"pos:\t0\nflags:\t02\ntty-index:\t{tty - PTS_A}\n")

    def descriptor(self, pid: int, number: int, target: str, flags: str) -> None:
        """Descriptor `number` of `pid`, open on `target` with octal `flags`."""
        entry = self.proc / str(pid) / "fd" / str(number)
        if entry.is_symlink():
            entry.unlink()
        entry.symlink_to(target)
        info = self.proc / str(pid) / "fdinfo"
        info.mkdir(exist_ok=True)
        (info / str(number)).write_text(f"pos:\t0\nflags:\t{flags}\n")

    def joined(self, first: int, second: int, number: int) -> None:
        """An anonymous pipe written by `first` and read by `second`."""
        self.inode += 1
        self.descriptor(first, number, f"pipe:[{self.inode}]", "01")
        self.descriptor(second, number + 1, f"pipe:[{self.inode}]", "00")

    def domain(self, name: str, pid: int, *, spice: tuple[str, str], device: str | None = None,
               uid: int = OWN_UID + 7, record: int | None = None) -> None:
        """A running system domain: libvirt's PID record and its QEMU."""
        (self.resolver.DOMAIN_PIDS / f"{name}.pid").write_text(f"{record or pid}\n")
        kind, value = spice
        argv = ["/usr/bin/qemu-system-x86_64", "-name", f"guest={name},debug-threads=on",
                "-spice", (f"unix=on,addr={value},disable-ticketing=on" if kind == "unix"
                           else f"port={value},addr=127.0.0.1,disable-ticketing=on")]
        if device:
            argv += ["-object", "{'qom-type':'memory-backend-file','id':'looking-glass',"
                     f"'mem-path':'{device}','size':67108864,'share':true}}"]
        directory = self.proc / str(pid)
        held = list((directory / "fd").iterdir()) if (directory / "fd").exists() else []
        held = [(entry.name, os.readlink(entry)) for entry in held]
        if directory.exists():
            self.remove(pid)
        directory.mkdir()
        (directory / "fd").mkdir()
        for number, target in held:
            (directory / "fd" / number).symlink_to(target)
        (directory / "stat").write_text(
            f"{pid} (qemu-system-x86) S 1 {pid} {pid} 0 -1 " + " ".join(["0"] * 13)
            + " 4242 0 0\n", encoding="utf-8")
        (directory / "status").write_text(
            f"Name:\tqemu-system-x86\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n", encoding="utf-8")
        (directory / "cmdline").write_bytes(b"".join(value.encode() + b"\0" for value in argv))

    def connect_unix(self, pid: int, path: str, *, uid: int | None = None) -> int:
        """A connected Unix socket of `pid` whose peer is bound at `path`."""
        self.inode += 2
        client, server = self.inode - 1, self.inode
        self.unix_table[client] = (None, server)
        self.unix_table[server] = (path, client, int(socket.SOCK_STREAM), 1, uid)
        fd = self.proc / str(pid) / "fd"
        number = max(int(entry.name) for entry in fd.iterdir()) + 1
        (fd / str(number)).symlink_to(f"socket:[{client}]")
        self.hold_server(server, "unix", path)
        return server

    def hold_server(self, inode: int, kind: str, value: str) -> None:
        for record in self.resolver.DOMAIN_PIDS.glob("*.pid"):
            directory = self.proc / record.read_text().strip()
            argv = (directory / "cmdline").read_bytes()
            endpoint = f"addr={value}," if kind == "unix" else f"port={value},"
            if endpoint.encode() in argv:
                (directory / "fd" / str(inode)).symlink_to(f"socket:[{inode}]")

    def connect_tcp(self, pid: int, port: int, owner: int = OWN_UID + 7) -> str:
        """An established loopback connection of `pid` to `port`, accepted by `owner`."""
        self.inode += 2
        client, server = self.inode - 1, self.inode
        local = 40000 + self.inode % 1000
        loopback = proc_hex("127.0.0.1")
        fd = self.proc / str(pid) / "fd"
        number = max(int(entry.name) for entry in fd.iterdir()) + 1
        (fd / str(number)).symlink_to(f"socket:[{client}]")
        table = self.proc / str(pid) / "net" / "tcp"
        rows = table.read_text(encoding="utf-8")
        rows += (f"  80: {loopback}:{local:04X} {loopback}:{port:04X} 01 00000000:00000000 "
                 f"00:00000000 00000000  {OWN_UID} 0 {client} 1 0 20 4 30 10 -1\n")
        rows += (f"  81: {loopback}:{port:04X} {loopback}:{local:04X} 01 00000000:00000000 "
                 f"00:00000000 00000000  {owner} 0 {server} 1 0 20 4 30 10 -1\n")
        table.write_text(rows, encoding="utf-8")
        self.hold_server(server, "tcp", str(port))
        return str(number)

    def crowd(self, count: int, first: int = 20000) -> list[int]:
        """The rest of a host, older than its windows: one process in three the
        operator's, with files and connections of its own, the others system
        services that the operator cannot read."""
        pids = list(range(first, first + count))
        for pid in pids:
            if pid % 3 == 0:
                self.process(pid, 1, "python3", fds=tuple(
                    f"socket:[{5_000_000 + pid * 20 + n}]" if n % 2 else "/dev/null"
                    for n in range(18)))
                stat = self.proc / str(pid) / "stat"
                stat.write_text(stat.read_text().replace(" 4242 ", " 17 "))
            else:
                self.foreign(pid, 1, start=17, exe="python3")
                (self.proc / str(pid) / "cgroup").write_text("0::/system.slice/some.service\n")
        return pids

    def kernel_thread(self, pid: int) -> None:
        """A kworker: started at any time, and nobody may read it."""
        self.foreign(pid, 2, start=9000, exe="python3")
        stat = self.proc / str(pid) / "stat"
        stat.write_text(stat.read_text().replace(f" {PROGRAM_FLAGS} ", f" {KERNEL_FLAGS} "))
        (self.proc / str(pid) / "cgroup").write_text("0::/\n")

    def busy_foot(self, foot: int, tty: int = PTS_A) -> dict[str, int]:
        """A foot with every kind of channel the Host proof follows: its
        terminal, a pipeline, and the compositor and session bus that serve it."""
        bash, left, right = foot + 1, foot + 2, foot + 3
        self.terminal(foot, bash, tty)
        for pid in (left, right):
            self.process(pid, bash, "python3", session=bash, tty=tty)
        self.joined(left, right, 5)
        servers = {}
        for name, exe, pid in (("wayland-1", "Hyprland", 19001), ("bus", "dbus-broker", 19002)):
            if not (self.proc / str(pid)).exists():
                self.process(pid, 1, exe)
            peer = self.connect_unix(foot, str(self.runtime / name), uid=OWN_UID)
            (self.proc / str(pid) / "fd" / str(peer)).symlink_to(f"socket:[{peer}]")
            servers[name] = pid
        return servers

    def remove(self, pid: int) -> None:
        directory = self.proc / str(pid)
        for path in sorted(directory.rglob("*"), reverse=True):
            if path.is_dir() and not path.is_symlink():
                path.rmdir()
            else:
                path.unlink()
        directory.rmdir()

    def resolve(self, pid: int | None, app_id: str = "foot", *, xwayland: bool = False) -> dict:
        return self.resolver.resolve(
            repo=self.checkout,
            surface={"pid": pid, "app_id": app_id, "window_id": f"0x{pid or 0:x}",
                     "xwayland": xwayland},
            registry={"version": 1, "entries": []},
            proc_root=self.proc,
            runtime_dir=self.runtime,
        )


DETECTED_KEYS = {
    "schema", "resolved", "presentation_identity", "trust", "trust_source",
    "surface_class", "surface_kind", "reason", "pid", "domain", "machines",
    "network_profile", "spec", "spec_sha256", "guest_metadata_authoritative",
    "wallpaper_allowed", "rgb_allowed",
}


def require_detected(answer: dict, network: str, domain: str, kind: str, what: str) -> None:
    require(
        set(answer) == DETECTED_KEYS
        and answer["resolved"] is True
        and answer["surface_class"] == "detected-guest"
        and answer["reason"] == "detected-transport-resolved"
        and answer["trust"] == answer["presentation_identity"]
        == answer["network_profile"] == network
        and answer["trust_source"] == "host-owned-vm-spec"
        and answer["domain"] == domain
        and answer["surface_kind"] == kind
        and answer["guest_metadata_authoritative"] is False
        and len(answer["spec_sha256"]) == 64,
        f"{what} did not read {network} ({domain}, {kind}): {answer}",
    )


def require_refused(answer: dict, refusal: str | None, what: str,
                    reason: str = "unregistered-window") -> None:
    """Unknown, exactly as a window nobody registered, plus the diagnostic."""
    if reason == "unregistered-window":
        require_unverified({key: value for key, value in answer.items()
                            if key != "transport_refusal"}, reason, what)
    else:
        require(answer.get("resolved") is False and answer.get("trust") is None
                and answer.get("reason") == reason
                and answer.get("surface_class") == "managed-unresolved"
                and answer.get("domain") is None,
                f"{what} gained an identity: {answer}")
    require(answer.get("transport_refusal") == refusal,
            f"{what}: refusal {answer.get('transport_refusal')!r}, not {refusal!r}")


def check_detected_terminals(resolver) -> None:
    with tempfile.TemporaryDirectory(prefix="hyperlab-provenance-detected-") as name:
        tree = ProcTree(Path(name), resolver)

        # foot -> bash -> /usr/bin/ssh sid@10.10.3.153: the dev Machine.
        tree.terminal(100, 101)
        tree.ssh(102, 101, 101, "sid")
        require_detected(tree.resolve(100), "dev", "sid", "ssh", "foot running ssh to sid")

        # An X11 client declares its own PID: an XWayland window naming the
        # PID of this very foot proves nothing about what it shows.
        require_refused(tree.resolve(100, "org.example.forwarded", xwayland=True),
                        "x11-pid-unverifiable", "an X11 window declaring a foot's PID")
        require_refused(tree.resolve(100, "hyperlab-managed-ssh", xwayland=True),
                        "x11-pid-unverifiable", "an X11 window with a managed app id",
                        reason="managed-surface-not-registered")

        # One process drawing two surfaces, one of them with no attributable
        # session: a second pseudo-terminal master. Neither window is bound.
        tree.master(100, 9, PTS_B)
        for window in ("0x64", "0x999"):
            ambiguous = resolver.resolve(
                repo=tree.repo,
                surface={"pid": 100, "app_id": "foot", "window_id": window, "xwayland": False},
                registry={"version": 1, "entries": []}, runtime_dir=tree.runtime,
                proc_root=tree.proc)
            require_refused(ambiguous, "shared-process", f"window {window} of a two-surface foot")
        (tree.proc / "100/fd/9").unlink()
        (tree.proc / "100/fdinfo/9").unlink()
        require_detected(tree.resolve(100), "dev", "sid", "ssh", "foot back to one surface")

        # The master the terminal holds is another pseudo-terminal's.
        master = tree.proc / "100/fdinfo/3"
        saved = master.read_text()
        master.write_text(saved.replace("tty-index:\t0", "tty-index:\t1"))
        require_refused(tree.resolve(100), "shared-process", "terminal owns a different PTY")
        master.write_text(saved)

        # Only a reviewed terminal binds a session to its window.
        tree.process(105, 1, "qs", session=1, fds=("/dev/ptmx",))
        tree.master(105, 3, PTS_A)
        tree.process(106, 105, "bash", tty=PTS_A)
        tree.ssh(107, 106, 106, "sid")
        require_refused(tree.resolve(105, SHELL_LIKE), "unattributable-session",
                        "a non-terminal holding one session")
        # It shares /dev/pts/0 with foot 100, which a real kernel never allows.
        for done in (107, 106, 105):
            tree.remove(done)

        # SSH redirected away from the terminal, or in a background group.
        stdin = tree.proc / "102/fd/0"
        stdin.unlink()
        stdin.symlink_to("/dev/null")
        require_refused(tree.resolve(100), "unattributable-session", "redirected ssh")
        stdin.unlink()
        stdin.symlink_to("/dev/pts/0")
        child = tree.proc / "102/stat"
        saved = child.read_text()
        child.write_text(saved.replace(f" {PTS_A} 101 ", f" {PTS_A} 999 "))
        require_refused(tree.resolve(100), "unattributable-session", "background process group")
        child.write_text(saved)

        # A background inventory job: matching peer, the shell's session,
        # its own process group and redirected I/O. The terminal still shows
        # the local shell.
        tree.terminal(115, 116)
        tree.process(117, 116, "ssh", session=116, tty=PTS_A,
                     argv=("ssh", "-o", "BatchMode=yes", "sid", "true"),
                     tcp=(("10.10.3.153", "01"),),
                     arp=(("10.10.3.153", resolver.derive_mac("sid"), "virbr-dev"),))
        stat = tree.proc / "117/stat"
        stat.write_text(stat.read_text().replace(" 116 116 34816 116 ", " 117 116 34816 116 "))
        for number in ("0", "1", "2"):
            (tree.proc / "117/fd" / number).unlink()
            (tree.proc / "117/fd" / number).symlink_to("/dev/null")
        require_refused(tree.resolve(115), "unattributable-session",
                        "a background inventory ssh")

        tree.ssh(118, 116, 116, "srv-tz-01")
        require_detected(tree.resolve(115), "services", "srv-tz-01", "ssh",
                         "foreground SSH beside a redirected background query")
        (tree.proc / "117/exe").unlink()
        require_refused(tree.resolve(115), "descendant-not-inspectable",
                        "unreadable background query beside foreground SSH")
        # That terminal shares /dev/pts/0 with foot 100 in this fixture, which
        # a real kernel never allows: it goes before foot 100 is read again.
        for done in (118, 117, 116, 115):
            tree.remove(done)

        # The window process itself cannot be read.
        (tree.proc / "100/exe").unlink()
        require_refused(tree.resolve(100), "descendant-not-inspectable", "unreadable terminal")
        (tree.proc / "100/exe").symlink_to(tree.exe["foot"])

        # Policy inputs: a duplicated key, a redirected file, an inventory
        # replaced between its check and its read.
        spec = tree.repo / "vm-specs/sid.yml"
        original = spec.read_bytes()
        spec.write_bytes(b"network_profile: lab\n" + original.replace(b"network_profile: dev",
                                                                       b"network_profile: clean"))
        require(yaml.safe_load(spec.read_text())["network_profile"] == "clean",
                "the duplicate-key fixture no longer has the more trusted key last")
        require_refused(tree.resolve(100), "machine-table-unavailable",
                        "conflicting network_profile keys")
        spec.write_bytes(original)
        networks = tree.repo / resolver.NETWORKS_FILE
        target = networks.rename(networks.with_suffix(".target"))
        networks.symlink_to(target)
        require_refused(tree.resolve(100), "network-table-unavailable", "redirected network policy")
        networks.unlink()
        target.rename(networks)
        inventory = tree.runtime / "sid.ini"
        validated = inventory.stat()
        original_stat = os.fstat

        def replace_inventory(fd):
            info = original_stat(fd)
            if os.path.samestat(info, validated) and inventory.stat().st_ino == validated.st_ino:
                inventory.rename(inventory.with_suffix(".old"))
                tree.inventory("sid", "10.10.3.153")
            return info

        with patch.object(os, "fstat", replace_inventory):
            require_refused(tree.resolve(100), "inventory-unsafe", "replaced inventory")
        require_detected(tree.resolve(100), "dev", "sid", "ssh", "foot after the policy cases")

        leader = tree.proc / "101/stat"
        saved = leader.read_text()
        leader.write_text(saved.replace(f" {PTS_A} ", " 0 "))
        # The ssh is then in no session of the window: unattributed, and a
        # transport, so the window is not the host's own either.
        require_refused(tree.resolve(100), "unaccounted-transport",
                        "a shell without a controlling terminal")
        leader.write_text(saved)

        # A process called ssh whose executable is not the real ssh is no
        # transport at all, even connected to a Machine; its connection into
        # the dev network still keeps the window from being the host's.
        tree.terminal(190, 191)
        tree.ssh(192, 191, 191, "sid", exe="fake-ssh")
        require_refused(tree.resolve(190), "machine-network-peer", "a fake ssh")

        # An alias names no address: the established peer alone decides,
        # and nothing the resolver does runs a program.
        tree.terminal(110, 111)
        tree.ssh(112, 111, 111, "srv-tz-01", argv=("ssh", "tz"))
        forbidden = []

        def refuse(*args, **kwargs):
            forbidden.append(args)
            raise AssertionError("the resolver ran a program")

        saved = {name: getattr(subprocess, name) for name in ("run", "Popen", "call",
                                                              "check_output")}
        saved_os = {name: getattr(os, name) for name in ("system", "popen", "execv",
                                                         "execvp", "posix_spawn")}
        try:
            for name in saved:
                setattr(subprocess, name, refuse)
            for name in saved_os:
                setattr(os, name, refuse)
            answer = tree.resolve(110)
        finally:
            for name, value in saved.items():
                setattr(subprocess, name, value)
            for name, value in saved_os.items():
                setattr(os, name, value)
        require(not forbidden, f"resolving an alias ran a program: {forbidden}")
        require_detected(answer, "services", "srv-tz-01", "ssh", "ssh through an alias")

        # Two runtime inventories name the peer: ambiguous, Unknown.
        tree.inventory("lab-01", "10.10.5.20")
        require_refused(tree.resolve(110), "destination-ambiguous", "an ambiguous peer")
        tree.inventory("lab-01", "10.10.4.30")

        # A session still connecting, or through a ProxyCommand pipe.
        tree.terminal(120, 121)
        tree.ssh(122, 121, 121, "sid", state="02")
        require_refused(tree.resolve(120), "ssh-peer-unproven", "an unconnected session")
        tree.terminal(125, 126)
        tree.process(127, 126, "ssh", session=126, tty=PTS_A,
                     argv=("ssh", "-o", "ProxyCommand=nc %h %p", "sid"),
                     fds=("pipe:[5]", "pipe:[6]"))
        require_refused(tree.resolve(125), "ssh-peer-unproven", "ssh through a proxy")

        # A peer that matches no product Machine is Unknown, never HOST.
        tree.terminal(130, 131)
        tree.ssh(132, 131, 131, None, peer="10.10.3.200")
        require_refused(tree.resolve(130), "destination-unmatched", "an unmatched destination")
        tree.terminal(133, 134)
        tree.ssh(135, 134, 134, None, peer="192.0.2.7")
        require_refused(tree.resolve(133), "destination-unmatched", "a host outside the lab")

        # The inventory address must be the Machine's right now: its MAC on
        # its network's bridge, inside its network's subnet.
        tree.terminal(140, 141)
        tree.ssh(142, 141, 141, "sid", mac="52:54:00:00:00:01")
        require_refused(tree.resolve(140), "peer-not-current", "another NIC on the address")
        tree.terminal(143, 144)
        tree.ssh(145, 144, 144, "sid", device="virbr-lab")
        require_refused(tree.resolve(143), "peer-not-current", "the address on another bridge")
        tree.inventory("lab-01", "10.10.3.77")
        tree.terminal(146, 147)
        tree.ssh(148, 147, 147, "lab-01", peer="10.10.3.77")
        require_refused(tree.resolve(146), "peer-outside-network",
                        "an address outside the Machine's network")
        tree.inventory("lab-01", "10.10.4.30")

        # An inventory the operator does not own privately proves nothing.
        tree.inventory("srv-tz-01", "10.10.5.20", owner_mode=0o644)
        require_refused(tree.resolve(110), "inventory-unsafe", "a shared runtime inventory")
        tree.inventory("srv-tz-01", "10.10.5.20")

        # Two sessions to Machines on different networks: the least trusted.
        tree.terminal(150, 151)
        tree.ssh(152, 151, 151, "sid")
        tree.ssh(153, 151, 151, "lab-01")
        require_detected(tree.resolve(150), "lab", "lab-01", "ssh", "dev and lab in one window")
        tree.terminal(155, 156)
        tree.ssh(157, 156, 156, "srv-tz-01")
        tree.ssh(158, 156, 156, "sid")
        answer = tree.resolve(155)
        require_detected(answer, "services", "srv-tz-01", "ssh", "dev and services in one window")
        require(answer["machines"] == ["sid", "srv-tz-01"],
                f"the window does not name both Machines: {answer}")
        # One proven session beside an unproven one proves nothing.
        tree.terminal(160, 161)
        tree.ssh(162, 161, 161, "sid")
        tree.ssh(163, 161, 161, None, peer="10.10.4.99")
        require_refused(tree.resolve(160), "destination-unmatched", "a proven and an unproven session")

        # A multiplexer client shows sessions of its server: Unknown.
        tree.terminal(170, 171)
        tree.ssh(172, 171, 171, "sid")
        tree.process(173, 171, "tmux", session=171, tty=PTS_A, argv=("tmux", "attach"))
        require_refused(tree.resolve(170), "multiplexer-client", "a tmux client")
        tree.terminal(175, 176)
        tree.process(177, 176, "screen-5.0.3", session=176, tty=PTS_A, argv=("screen", "-r"))
        require_refused(tree.resolve(175), "multiplexer-client", "a screen client")

        # A descendant the host cannot inspect may be any transport.
        tree.terminal(180, 181)
        tree.ssh(182, 181, 181, "sid")
        tree.process(183, 180, "sudo", session=181, tty=PTS_A, readable=False)
        require_refused(tree.resolve(180), "descendant-not-inspectable", "an unreadable sudo")
        tree.terminal(185, 186)
        tree.ssh(187, 186, 186, "sid")
        tree.process(188, 186, "bash", session=186, tty=PTS_A, uid=OWN_UID + 1)
        require_refused(tree.resolve(185), "descendant-not-inspectable", "another user's process")

        # A terminal server draws several windows from one process.
        tree.process(200, 1, "foot", session=1, argv=("foot", "--server"))
        tree.process(201, 200, "bash", tty=PTS_A)
        tree.process(202, 200, "bash", tty=PTS_B)
        tree.ssh(203, 201, 201, "sid")
        require_refused(tree.resolve(200), "shared-process", "a foot server")

        # A viewer started from a terminal maps its own window.
        tree.terminal(210, 211, tty=PTS_C)
        tree.bindings[212] = [("0xd4", True)]
        tree.process(212, 211, "virt-viewer", session=212,
                     argv=("virt-viewer", "--connect", "qemu:///system", "srv-tz-01"))
        require_host(tree.resolve(210), 210, "a terminal that started a viewer")
        require_refused(tree.resolve(212, "virt-viewer"), "display-connection-unproven",
                        "viewer before attachment", reason="managed-surface-not-registered")

        # A transport below the viewer, in the terminal's own session, may
        # draw on the terminal: not the viewer's, so not the host's.
        tree.ssh(213, 212, 211, "sid", tty=PTS_C)
        require_refused(tree.resolve(210), "unaccounted-transport",
                        "a transport inside a separate viewer")

        # virsh console on the system libvirt, and without it.
        tree.terminal(220, 221)
        tree.process(222, 221, "virsh", session=221, tty=PTS_A,
                     argv=("virsh", "-c", "qemu:///system", "console", "lab-01"))
        require_refused(tree.resolve(220), "console-attachment-unproven", "opaque libvirt stream")
        tree.terminal(225, 226)
        tree.process(227, 226, "virsh", session=226, tty=PTS_A,
                     argv=("virsh", "console", "lab-01"))
        require_refused(tree.resolve(225), "console-attachment-unproven", "virsh console on another URI")

        # When the ssh child exits, the next answer no longer names the VM:
        # the foot is the host's own again.
        require_detected(tree.resolve(100), "dev", "sid", "ssh", "foot before the exit")
        # The windows above share /dev/pts/0 with foot 100, which a real
        # kernel never allows; they go before foot 100 can read Host.
        for other in sorted(int(entry.name) for entry in tree.proc.iterdir()
                            if entry.name.isdigit()):
            if other not in (100, 101, 102):
                tree.remove(other)
        tree.remove(102)
        require_host(tree.resolve(100), 100, "foot after ssh exited")


def check_cannot_tell(resolver) -> None:
    """No proven Machine is not proof of no transport.

    detect_transport() returns [] only for a window whose terminal sessions
    it fully accounts for and whose processes reach no Machine; whatever it
    cannot see through refuses, so the rule that makes such windows Host
    cannot build on a blind spot.
    """
    with tempfile.TemporaryDirectory(prefix="hyperlab-provenance-cannot-tell-") as name:
        tree = ProcTree(Path(name), resolver)

        def detect(pid: int) -> list:
            return resolver.detect_transport(repo=tree.repo, proc_root=tree.proc, pid=pid,
                                             runtime_dir=tree.runtime)

        # A plain foot: no transport, nothing hidden, the host's own.
        tree.terminal(400, 401)
        require(detect(400) == [], "a plain foot is not an accounted, empty window")
        require_host(tree.resolve(400), 400, "a plain foot")

        # A member of the window's session outside its tree: an ssh
        # disowned by the shell and reparented to the user manager, then a
        # local job the same way. Either may draw in the window.
        tree.ssh(402, 1, 401, "sid")
        require_refused(tree.resolve(400), "session-outside-window",
                        "a session member reparented out of the window")
        tree.remove(402)
        tree.process(403, 1, "bash", session=401, tty=PTS_A)
        require_refused(tree.resolve(400), "session-outside-window",
                        "a local job reparented out of the window")
        tree.remove(403)
        require(detect(400) == [], "the foot stayed refused after the stray job ended")

        # Multiplexer clients beyond tmux and screen.
        for pid, exe in ((410, "zellij"), (415, "abduco")):
            tree.terminal(pid, pid + 1)
            tree.process(pid + 2, pid + 1, exe, session=pid + 1, tty=PTS_A,
                         argv=(exe, "attach", "work"))
            require_refused(tree.resolve(pid), "multiplexer-client", f"a {exe} client")

        # Relays: the session they show runs, or reaches its peer, outside
        # the window's tree.
        for pid, exe, argv in (
            (420, "mosh-client", ("mosh-client", "10.10.3.153", "60001")),
            (425, "systemd-run", ("systemd-run", "--user", "--pty", "ssh", "sid")),
            (430, "podman", ("podman", "exec", "-it", "box", "ssh", "sid")),
        ):
            tree.terminal(pid, pid + 1)
            tree.process(pid + 2, pid + 1, exe, session=pid + 1, tty=PTS_A, argv=argv)
            require_refused(tree.resolve(pid), "relayed-session", f"a {exe} session")

        # The window's process is gone, or hidden, by the time it is read.
        require_refused(tree.resolve(499), "window-process-gone", "a vanished window process")

        # An ssh holding its Machine connection and a second established
        # one, such as a connection accepted on an active local forward.
        tree.terminal(440, 441)
        tree.process(442, 441, "ssh", session=441, tty=PTS_A,
                     argv=("ssh", "-L", "8080:localhost:80", "sid"),
                     tcp=(("10.10.3.153", "01"), ("127.0.0.1", "01")),
                     arp=(("10.10.3.153", resolver.derive_mac("sid"), "virbr-dev"),))
        require_refused(tree.resolve(440), "ssh-peer-unproven",
                        "an ssh with a second established connection")

    # The product's own table names the real executables.
    product = load_module()
    expected = {
        "/usr/bin/zellij": "multiplexer",
        "/usr/bin/abduco": "multiplexer",
        "/usr/bin/mosh-client": "relay",
        "/usr/bin/systemd-run": "relay",
        "/usr/bin/podman": "relay",
    }
    require(all(product.DETECTED_EXECUTABLES.get(path) == kind
                for path, kind in expected.items()),
            f"the detector does not know every blind spot: {product.DETECTED_EXECUTABLES}")


def disconnect(tree: ProcTree, pid: int) -> None:
    """Close every connection of `pid`; the process itself survives."""
    fd = tree.proc / str(pid) / "fd"
    for entry in list(fd.iterdir()):
        target = os.readlink(entry)
        if target.startswith("socket:["):
            inode = int(target[len("socket:["):-1])
            peer = tree.unix_table.pop(inode, (None, None))[1]
            tree.unix_table.pop(peer, None)
            entry.unlink()
    table = tree.proc / str(pid) / "net" / "tcp"
    table.write_text("".join(line + "\n" for line in table.read_text().splitlines()
                             if not line.lstrip().startswith(("80:", "81:"))))


def check_display_connections(resolver) -> None:
    """A viewer is bound by its live display connection, never by its argv."""
    # The records live below the sticky /tmp, in a private directory: a
    # chain nobody else may rename entries in.
    with tempfile.TemporaryDirectory(prefix="hyperlab-provenance-display-") as name:
        tree = ProcTree(Path(name), resolver)
        socket_path = str(tree.spice / "arch-dev-vfio.sock")
        tree.domain("srv-tz-01", 401, spice=("tcp", "5901"))
        tree.domain("arch-dev-vfio", 402, spice=("unix", socket_path), device=tree.device)
        tree.domain("win11clean-valley", 403,
                    spice=("unix", str(tree.spice / "win11clean-valley.sock")))

        def unknown(pid: int, app: str, refusal: str, what: str) -> None:
            require_refused(tree.resolve(pid, app), refusal, what,
                            reason="managed-surface-not-registered")

        # Loopback SPICE (the ordinary template), the bare invocation and
        # the URI form: unchanged argv, waiting, attached, detached.
        for pid, app, argv in (
            (410, "virt-viewer", ("virt-viewer", "srv-tz-01")),
            (411, "virt-viewer", ("virt-viewer", "--connect", "qemu:///system", "--wait",
                                  "srv-tz-01")),
            (412, "remote-viewer", ("remote-viewer", "spice://127.0.0.1:5901")),
        ):
            tree.process(pid, 1, app, argv=argv)
            unknown(pid, app, "display-connection-unproven", f"{app} waiting for srv-tz-01")
            tree.connect_tcp(pid, 5901, owner=OWN_UID + 3)
            unknown(pid, app, "display-connection-unproven",
                    f"{app} on a port another user accepted")
            disconnect(tree, pid)
            tree.connect_tcp(pid, 5901)
            require_detected(tree.resolve(pid, app), "services", "srv-tz-01", "spice-console",
                             f"{app} attached to srv-tz-01")
            disconnect(tree, pid)
            unknown(pid, app, "display-connection-unproven", f"{app} after its display closed")

        # The record of a domain names a QEMU serving another domain, or the
        # QEMU listens on another port: the connection proves nothing.
        tree.connect_tcp(410, 5901)
        require_detected(tree.resolve(410, "virt-viewer"), "services", "srv-tz-01",
                         "spice-console", "virt-viewer srv-tz-01")
        # A QEMU started for lab-01 on the very port the viewer reaches,
        # named by srv-tz-01's record (lab-01 has no record of its own).
        # It holds the accepted socket too: only its name tells it apart.
        tree.domain("lab-01", 404, spice=("tcp", "5901"))
        for entry in (tree.proc / "401/fd").iterdir():
            (tree.proc / "404/fd" / entry.name).symlink_to(os.readlink(entry))
        (resolver.DOMAIN_PIDS / "lab-01.pid").unlink()
        tree.domain("srv-tz-01", 401, spice=("tcp", "5901"), record=404)
        unknown(410, "virt-viewer", "display-connection-unproven",
                "a record naming the QEMU of another domain")
        tree.remove(404)
        tree.domain("srv-tz-01", 401, spice=("tcp", "5902"))
        unknown(410, "virt-viewer", "display-connection-unproven", "a QEMU on another port")
        tree.domain("srv-tz-01", 401, spice=("tcp", "5901"))
        record = resolver.DOMAIN_PIDS / "srv-tz-01.pid"
        record.chmod(0o666)
        unknown(410, "virt-viewer", "domain-record-unsafe", "a record anyone may rewrite")
        record.chmod(0o644)
        # Renaming a root-owned record and rewriting argv can agree on every
        # field while the directory permits an unrelated QEMU to replace it.
        tree.domain("lab-01", 404, spice=("tcp", "5901"))
        forged = tree.proc / "404/cmdline"
        forged.write_bytes(forged.read_bytes().replace(b"guest=lab-01,", b"guest=srv-tz-01,"))
        for entry in (tree.proc / "401/fd").iterdir():
            (tree.proc / "404/fd" / entry.name).symlink_to(os.readlink(entry))
        (resolver.DOMAIN_PIDS / "lab-01.pid").replace(record)
        resolver.DOMAIN_PIDS.chmod(0o777)
        unknown(410, "virt-viewer", "domain-record-unsafe", "renamed record with rewritten argv")
        resolver.DOMAIN_PIDS.chmod(0o755)
        original_fstat = os.fstat
        directory_info = resolver.DOMAIN_PIDS.stat()

        def qemu_owned_directory(fd: int) -> os.stat_result:
            info = original_fstat(fd)
            if os.path.samestat(info, directory_info):
                fields = list(info)
                fields[4] = OWN_UID + 7
                return os.stat_result(fields)
            return info

        os.fstat = qemu_owned_directory
        try:
            unknown(410, "virt-viewer", "domain-record-unsafe", "QEMU-owned record directory")
        finally:
            os.fstat = original_fstat
        tree.remove(404)
        tree.domain("srv-tz-01", 401, spice=("tcp", "5901"))
        # A writable ancestor is just as unsafe as the record directory.
        tree.temp.chmod(0o777)
        unknown(410, "virt-viewer", "domain-record-unsafe", "replaceable record directory ancestor")
        tree.temp.chmod(0o700)
        # Same UID and port, but the accepted socket is held elsewhere.
        server_fds = tree.proc / "401/fd"
        saved_fds = [(entry, os.readlink(entry)) for entry in server_fds.iterdir()]
        for entry, _ in saved_fds:
            entry.unlink()
        unknown(410, "virt-viewer", "display-connection-unproven", "same-UID replacement TCP server")
        for entry, target in saved_fds:
            entry.symlink_to(target)

        # The argv candidate must agree with the display it is attached to.
        tree.process(413, 1, "virt-viewer", argv=("virt-viewer", "lab-01"))
        tree.connect_tcp(413, 5901)
        unknown(413, "virt-viewer", "display-connection-unproven",
                "a viewer asked for lab-01 showing srv-tz-01")

        # Unix SPICE (Looking Glass Machines): the peer bound at the
        # Machine's socket path, while that domain runs.
        tree.process(420, 1, "remote-viewer", argv=("remote-viewer", f"spice+unix://{socket_path}"))
        unknown(420, "remote-viewer", "display-connection-unproven",
                "remote-viewer with a listener but no connection")
        tree.connect_unix(420, socket_path)
        tree.connect_unix(420, socket_path)
        require_detected(tree.resolve(420, "remote-viewer"), "dev", "arch-dev-vfio",
                         "spice-console", "remote-viewer attached to arch-dev-vfio")
        server_fds = tree.proc / "402/fd"
        saved_fds = [(entry, os.readlink(entry)) for entry in server_fds.iterdir()]
        tree.process(429, 1, "bash", uid=OWN_UID + 7)
        for entry, target in saved_fds:
            entry.unlink()
            (tree.proc / "429/fd" / entry.name).symlink_to(target)
        unknown(420, "remote-viewer", "display-connection-unproven", "same-path replacement Unix server")
        server_fds.rmdir()
        unknown(420, "remote-viewer", "descriptors-unreadable", "unreadable display server descriptors")
        server_fds.mkdir()
        for entry, target in saved_fds:
            entry.symlink_to(target)
        tree.remove(429)
        stopped = resolver.DOMAIN_PIDS / "arch-dev-vfio.pid"
        kept = stopped.read_bytes()
        stopped.unlink()
        unknown(420, "remote-viewer", "display-connection-unproven",
                "a socket of a domain libvirt no longer runs")
        stopped.write_bytes(kept)
        tree.connect_unix(420, str(tree.spice / "win11clean-valley.sock"))
        unknown(420, "remote-viewer", "display-connection-unproven",
                "displays of two Machines in one viewer")
        disconnect(tree, 420)
        unknown(420, "remote-viewer", "display-connection-unproven",
                "remote-viewer after closing only its connection")

        # A viewer the host cannot inspect, or another user's.
        tree.process(430, 1, "virt-viewer", uid=OWN_UID + 1, argv=("virt-viewer", "srv-tz-01"))
        tree.connect_tcp(430, 5901)
        unknown(430, "virt-viewer", "descendant-not-inspectable", "another user's viewer")
        tree.process(431, 1, "virt-viewer", readable=False, argv=("virt-viewer", "srv-tz-01"))
        unknown(431, "virt-viewer", "descendant-not-inspectable", "an unreadable viewer")

        # Looking Glass: the client's device fd and SPICE connection stay
        # fixed; only the domain the device was given to decides.
        tree.process(440, 1, "looking-glass-client", fds=(tree.device,),
                     argv=("looking-glass-client", "-F"))
        tree.connect_unix(440, socket_path)
        require_detected(tree.resolve(440, "looking-glass-client"), "dev", "arch-dev-vfio",
                         "looking-glass", "a client on arch-dev-vfio's device")
        tree.domain("arch-dev-vfio", 402, spice=("unix", socket_path))
        tree.domain("win11clean-valley", 403,
                    spice=("unix", str(tree.spice / "win11clean-valley.sock")),
                    device=tree.device)
        unknown(440, "looking-glass-client", "looking-glass-holder-unproven",
                "SPICE on one Machine, the device on another")
        tree.process(441, 1, "looking-glass-client", fds=(tree.device,),
                     argv=("looking-glass-client", "-F"))
        require_detected(tree.resolve(441, "looking-glass-client"), "clean", "win11clean-valley",
                         "looking-glass", "the device's actual holder")
        tree.domain("arch-dev-vfio", 402, spice=("unix", socket_path), device=tree.device)
        unknown(441, "looking-glass-client", "looking-glass-holder-unproven",
                "two domains started with the device")
        tree.domain("win11clean-valley", 403,
                    spice=("unix", str(tree.spice / "win11clean-valley.sock")))
        require_detected(tree.resolve(441, "looking-glass-client"), "dev", "arch-dev-vfio",
                         "looking-glass", "the holder back on arch-dev-vfio")
        tree.domain("arch-dev-vfio", 402, spice=("unix", socket_path))
        unknown(441, "looking-glass-client", "looking-glass-holder-unproven",
                "no running domain holds the device")
        tree.process(442, 1, "looking-glass-client", argv=("looking-glass-client", "-F"))
        unknown(442, "looking-glass-client", "looking-glass-device-not-held",
                "a client without the device")


def check_detected_shell_and_viewers(resolver) -> None:
    with tempfile.TemporaryDirectory(prefix="hyperlab-provenance-viewers-") as name:
        tree = ProcTree(Path(name), resolver)

        # The shell window: its status query asks a guest's agent through
        # libvirt without a terminal, and the viewer and managed terminal it
        # opened map their own windows. The shell inherits none of them.
        tree.process(300, 1, "qs", session=1, argv=("qs", "-c", "hyperlab"))
        tree.process(301, 300, "hyperlabctl", session=300)
        tree.process(302, 301, "virsh", session=300,
                     argv=("virsh", "-c", "qemu:///system", "qemu-agent-command", "lab-01",
                           '{"execute":"guest-ping"}', "--timeout", "5"))
        tree.process(303, 300, "virt-viewer", session=303,
                     argv=("virt-viewer", "--connect", "qemu:///system", "--wait", "srv-tz-01"))
        tree.process(304, 300, "foot", session=304,
                     argv=("foot", "--app-id=hyperlab-managed-ssh", "ssh", "sid@10.10.3.153"))
        tree.ssh(305, 304, 305, "sid", tty=PTS_B)
        tree.bindings.update({303: [("0x12f", True)], 304: [("0x130", True)]})
        require_host(tree.resolve(300, SHELL_LIKE), 300, "the Machines panel")
        # The shell's own viewer, still waiting, reads Unknown; the shell
        # window stays the host's.
        require_refused(tree.resolve(303, "virt-viewer"), "display-connection-unproven",
                        "the viewer the shell opened, waiting",
                        reason="managed-surface-not-registered")
        tree.domain("srv-tz-01", 401, spice=("tcp", "5901"))
        tree.connect_tcp(303, 5901)
        require_detected(tree.resolve(303, "virt-viewer"), "services", "srv-tz-01",
                         "spice-console", "the viewer the shell opened, attached")
        require_host(tree.resolve(300, SHELL_LIKE), 300,
                     "the Machines panel beside an attached viewer")

        for number, argv in enumerate((
            ("virt-viewer", "-c", "qemu+ssh://elsewhere/system", "srv-tz-01"),
            ("virt-viewer", "-c", "qemu:///system", "--uuid", "srv-tz-01"),
            ("virt-viewer", "-c", "qemu:///system", "srv-tz-01", "lab-01"),
        )):
            tree.process(311 + number, 1, "virt-viewer", session=311 + number, argv=argv)
            tree.connect_tcp(311 + number, 5901)
            require_refused(tree.resolve(311 + number, "virt-viewer"), "arguments-unproven",
                            f"virt-viewer {' '.join(argv[1:])}",
                            reason="managed-surface-not-registered")

        # An unregistered Looking Glass client on the dev Machine's device.
        socket_path = str(tree.spice / "arch-dev-vfio.sock")
        tree.domain("arch-dev-vfio", 402, spice=("unix", socket_path), device=tree.device)
        tree.process(330, 1, "looking-glass-client", session=330, fds=(tree.device,),
                     argv=("looking-glass-client", "-F"))
        tree.connect_unix(330, socket_path)
        require_detected(tree.resolve(330, "looking-glass-client"), "dev", "arch-dev-vfio",
                         "looking-glass", "an unregistered Looking Glass client")
        other = tree.spice / "win11clean-valley.sock"

        # A registered process keeps its registered answer, whatever it runs.
        spec = tree.repo / "vm-specs" / "arch-dev-vfio.yml"
        tree.process(340, 1, "looking-glass-client", session=340, fds=(tree.device,))
        tree.connect_unix(340, str(other))
        resolver.EXPECTED_EXECUTABLES["looking-glass"] = str(
            tree.exe["looking-glass-client"].resolve())
        registered = resolver.resolve(
            repo=tree.repo,
            surface={"pid": 340, "app_id": "looking-glass", "window_id": "0x340", "xwayland": False},
            registry={"version": 1, "entries": [registry_entry(
                pid=340, start="4242", executable=str(tree.exe["looking-glass-client"].resolve()),
                kind="looking-glass", domain="arch-dev-vfio", spec_sha=spec_hash(spec))]},
            proc_root=tree.proc,
            runtime_dir=tree.runtime,
        )
        require(registered["surface_class"] == "managed-guest"
                and registered["trust"] == "dev"
                and registered["reason"] == "managed-surface-resolved",
                f"a registered surface took the detected path: {registered}")

        # The stream command answers the same as resolve(), with the
        # runtime inventory taken from the session's runtime directory.
        tree.terminal(350, 351)
        tree.ssh(352, 351, 351, "srv-tz-01")
        program = (
            "import importlib.util, re, sys\n"
            f"spec = importlib.util.spec_from_file_location('r', {str(RESOLVER)!r})\n"
            "module = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(module)\n"
            f"module.DETECTED_EXECUTABLES.clear()\n"
            f"module.DETECTED_EXECUTABLES.update({dict(resolver.DETECTED_EXECUTABLES)!r})\n"
            f"module.DOMAIN_PIDS = module.Path({str(resolver.DOMAIN_PIDS)!r})\n"
            f"module.SYSTEM_OWNER = {OWN_UID}\n"
            f"module.TERMINAL_EXECUTABLES = {resolver.TERMINAL_EXECUTABLES!r}\n"
            f"table = {dict(tree.unix_table)!r}\n"
            f"module.mapped_surfaces = lambda _context: {tree.bindings!r}\n"
            "module.unix_socket_table = lambda: {inode: module.UnixSocket(*row)"
            " for inode, row in table.items()}\n"
            f"sys.argv = ['surface_provenance.py'] + sys.argv[1:]\n"
            "raise SystemExit(module.main())\n"
        )
        registry_path = tree.temp / "registry.json"
        registry_path.write_text(json.dumps({"version": 1, "entries": []}), encoding="utf-8")
        registry_path.chmod(0o600)
        lines = "".join(json.dumps({"request": number, "surface": {
            "pid": pid, "app_id": app, "window_id": "0x1", "xwayland": False}}) + "\n"
            for number, (pid, app) in enumerate(((350, "foot"), (330, "looking-glass-client"),
                                                 (300, SHELL_LIKE)), start=1))
        completed = subprocess.run(
            [sys.executable, "-I", "-B", "-c", program, "--repo", str(tree.repo),
             "--proc-root", str(tree.proc), "stream", "--registry", str(registry_path)],
            input=lines, capture_output=True, text=True, timeout=60, check=False,
            env={**os.environ, "XDG_RUNTIME_DIR": str(tree.runtime)},
        )
        require(completed.returncode == 0, f"stream failed: {completed.stderr.strip()}")
        answers = [json.loads(line)["provenance"] for line in completed.stdout.splitlines()]
        require(len(answers) == 3, f"the stream did not answer every request: {answers}")
        require_detected(answers[0], "services", "srv-tz-01", "ssh", "stream: foot running ssh")
        require_detected(answers[1], "dev", "arch-dev-vfio", "looking-glass",
                         "stream: an unregistered Looking Glass client")
        require_host(answers[2], 300, "stream: the Machines panel")


HOST_KEYS = {
    "schema", "resolved", "presentation_identity", "trust", "trust_source",
    "surface_class", "reason", "pid", "domain", "network_profile",
    "guest_metadata_authoritative", "wallpaper_allowed", "rgb_allowed",
}


def require_host(answer: dict, pid: int, what: str) -> None:
    """The host's own window: Host grey, proven to reach no Machine."""
    require(
        set(answer) == HOST_KEYS
        and answer["resolved"] is True
        and answer["presentation_identity"] == answer["trust"] == "host"
        and answer["trust_source"] == "host-native"
        and answer["surface_class"] == "host-native"
        and answer["reason"] == "host-process-no-vm-access"
        and answer["pid"] == pid
        and answer["domain"] is None and answer["network_profile"] is None
        and answer["guest_metadata_authoritative"] is False
        and answer["wallpaper_allowed"] is False and answer["rgb_allowed"] is False,
        f"{what} is not a host window: {answer}",
    )


def check_status_bridge(tree: ProcTree) -> None:
    """Capture argv from the installed bridge and both health transports."""
    from types import SimpleNamespace

    cli_path = ROOT / "tools/hyperlabctl"
    sys.path.insert(0, str(cli_path))
    try:
        from hyperlabctl.commands import looking_glass  # noqa: PLC0415
    finally:
        sys.path.remove(str(cli_path))
    bridge = ROOT / "roles/host_desktop_common/files/privatestack-machine-actions.py"
    spec = importlib.util.spec_from_file_location("machine_action", bridge)
    actions = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(actions)
    captured = []

    def run(argv, **kwargs):
        captured.append(argv)
        stdout = "sender=running\nlog=absent\n" if argv[-1].startswith("bash -c ") else '{"return":{}}'
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")

    entry = [tree.resolver.MACHINE_ACTIONS, "stream-health", "sid"]
    with patch.object(sys, "argv", entry), patch.object(actions, "live_machine"), \
         patch.object(actions, "choose_action"), patch.object(actions, "managed_spec"), \
         patch.object(actions, "emit"), patch.object(actions.subprocess, "run", run):
        require(actions.main() == 0, "the Machines stream-health action refused")
        actions.emit.assert_called_once_with({"phase": "stream-health", "machine": "sid",
                                              "health": {"return": {}}})
    argv = captured.pop()
    require(argv[0] == actions.HYPERLABCTL, "the bridge did not call HyperLab CLI")
    tree.process(615, 600, "python3", session=600, argv=("python3", *entry))
    tree.process(616, 615, "python3", session=600,
                 argv=("python", str(tree.checkout / "tools/hyperlabctl/bin/hyperlabctl"), *argv[1:]))
    ssh = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o",
           "UserKnownHostsFile=/home/sid/.ssh/known_hosts", "-o", "IdentitiesOnly=yes",
           "-i", "/home/sid/.ssh/hyperlab_ed25519", "sid@10.10.3.153"]
    with patch.object(looking_glass, "_require_linux_stream"), \
         patch.object(looking_glass, "_executable", lambda name: name), \
         patch.object(looking_glass.subprocess, "run", run):
        looking_glass.health(None, "sid", run=run, ssh_argv=ssh)

    agent, ready, probe = captured
    tree.process(603, 616, "virsh", session=600, argv=tuple(agent))
    endpoint = next(iter(tree.resolver.LIBVIRT_SOCKETS))
    tree.connect_unix(603, endpoint, uid=tree.resolver.SYSTEM_OWNER)
    require_host(tree.resolve(600, SHELL_LIKE), 600, "the panel during guest-agent health")
    disconnect(tree, 603)
    tree.connect_unix(603, endpoint, uid=OWN_UID + 10)
    require_refused(tree.resolve(600, SHELL_LIKE), "unix-peer-unproven",
                    "the libvirt status command with a substituted socket peer")
    tree.remove(603)
    for command in (ready, probe):
        tree.ssh(603, 616, 600, "sid", tty=0, argv=tuple(command))
        require_host(tree.resolve(600, SHELL_LIKE), 600, "the panel during SSH health")
        tree.remove(603)
    option_start = len(looking_glass.HEALTH_SSH_OPTIONS) + 1
    for command in ((*probe[:-1], "bash -s"),
                    (*probe[:option_start], "-L", "5901:127.0.0.1:5901", *probe[option_start:])):
        tree.ssh(603, 616, 600, "sid", tty=0, argv=command)
        require_refused(tree.resolve(600, SHELL_LIKE), "unaccounted-transport",
                        "an SSH child of the bridge without the reviewed status invocation")
        tree.remove(603)
    tree.ssh(603, 600, 600, "sid", tty=0, argv=tuple(probe))
    require_refused(tree.resolve(600, SHELL_LIKE), "unaccounted-transport",
                    "a status-shaped SSH invocation outside the reviewed bridge")
    tree.remove(603)


def check_operation_peer(tree: ProcTree) -> None:
    oid = "0123456789abcdef0123456789abcdef"
    unit = f"hyperlab-operation-{oid}"
    shipped = ROOT / "roles/host_desktop_common/files/privatestack-operation.py"
    interpreter = shipped.read_text().splitlines()[0].removeprefix("#!").split()
    attach = (*interpreter, tree.resolver.OPERATION, "attach", oid)
    run = (*interpreter, tree.resolver.OPERATION, "run", oid)
    tree.process(626, 625, "python3", tty=PTS_C, argv=attach)
    directory = tree.runtime / "hyperlab" / "operations"
    directory.parent.mkdir(mode=0o700, exist_ok=True)
    directory.mkdir(mode=0o700)
    endpoint = directory / f"{oid}.sock"
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(endpoint))
        endpoint.chmod(0o600)
        record = directory / f"{oid}.json"
        data = {"schema": 1, "operation_id": oid, "unit": unit, "phase": "running",
                "checkout": str(tree.repo), "action_id": "vm.managed-start",
                "reason": "awaiting-become-password"}
        record.write_text(json.dumps(data))
        record.chmod(0o600)
        peer = tree.connect_unix(626, str(endpoint))
        tree.process(627, 1, "python3", argv=run,
                     fds=(f"socket:[{peer}]",))
        base = f"0::/user.slice/user-{OWN_UID}.slice/user@{OWN_UID}.service/app.slice"
        (tree.proc / "626/cgroup").write_text(f"{base}/hyperlab-view-{oid}-12345678.service\n")
        cgroup = tree.proc / "627/cgroup"
        cgroup.write_text(f"{base}/{unit}.service\n")
        require_host(tree.resolve(625, "hyperlab-operation"), 625,
                     "the operation terminal asking for the become password")
        # A start with or without the GPU asks at the same become prompt.
        for action in ("vm.managed-start-gpu", "vm.managed-start-no-gpu"):
            record.write_text(json.dumps({**data, "action_id": action}))
            require_host(tree.resolve(625, "hyperlab-operation"), 625,
                         f"the operation terminal of {action} asking for the become password")
        for action in ("vm.managed-start-gpus", "vm.managed-start-", "vm.managed-start-with-gpu",
                       "vm.create", "machine.provision", ["vm.managed-start-gpu"], None):
            record.write_text(json.dumps({**data, "action_id": action}))
            require_refused(tree.resolve(625, "hyperlab-operation"), "unix-peer-unproven",
                            f"an operation terminal of the action {action!r}, outside the reviewed set")
        record.write_text(json.dumps(data))
        cgroup.write_text(f"{base}/other.service\n")
        require_refused(tree.resolve(625, "hyperlab-operation"), "unix-peer-unproven",
                        "an operation socket served outside the matching unit")
        cgroup.write_text(f"{base}/{unit}.service\n")
        record.write_text(json.dumps({**data, "phase": "dispatched"}))
        require_refused(tree.resolve(625, "hyperlab-operation"), "unix-peer-unproven",
                        "an operation peer with no running record")
        record.write_text(json.dumps(data))

        for pid, argv in ((626, attach), (627, run)):
            cmdline = tree.proc / str(pid) / "cmdline"
            original = cmdline.read_bytes()
            cmdline.write_bytes(b"\0".join(arg.encode() for arg in (*argv[:2], "-B", *argv[2:])) + b"\0")
            require_refused(tree.resolve(625, "hyperlab-operation"), "unix-peer-unproven",
                            f"unexpected operation interpreter option on {argv[-2]}")
            cmdline.write_bytes(original)

        record.write_text('{"operation_id":"wrong",' + json.dumps(data)[1:])
        require_refused(tree.resolve(625, "hyperlab-operation"), "unix-peer-unproven",
                        "a duplicate operation ID with the matching value last")
        record.write_text(json.dumps(data))
        verify = tree.resolver.verify_process_tree

        def leave_password_phase(*args, **kwargs):
            result = verify(*args, **kwargs)
            record.write_text(json.dumps({**data, "reason": "authentication-or-execution"}))
            return result

        with patch.object(tree.resolver, "verify_process_tree", leave_password_phase):
            require_refused(tree.resolve(625, "hyperlab-operation"), "unix-peer-unproven",
                            "an operation leaving its password phase during the proof")
        record.write_text(json.dumps({**data, "reason": "authentication-or-execution"}))
        require_refused(tree.resolve(625, "hyperlab-operation"), "unix-peer-unproven",
                        "a lifecycle operation after the password prompt")
        tree.ssh(629, 627, 627, "sid", tty=0)
        record.write_text(json.dumps({**data, "action_id": "machine.verify-existing",
                                      "reason": "authentication-or-execution"}))
        require_refused(tree.resolve(625, "hyperlab-operation"), "unix-peer-unproven",
                        "Verify Existing during its guest SSH connection")
        record.write_text(json.dumps({**data, "action_id": "machine.verify-existing"}))
        require_refused(tree.resolve(625, "hyperlab-operation"), "unix-peer-unproven",
                        "Verify Existing with a password-phase claim")
        tree.remove(629)


def check_host_windows(resolver) -> None:
    """A window whose processes the host reads and that reaches no Machine is Host.

    Operator rule of 2026-11-25. Host needs its own proof: every process of
    the window is read, and none of them holds a transport the detector does
    not attribute, a connection into a Machine network, to a Machine display
    or to another user's loopback service, the Looking Glass device or a
    socket of a kind the resolver cannot read. A window that cannot be read
    stays Unknown, and one that reaches a Machine is that Machine or Unknown.
    """
    with tempfile.TemporaryDirectory(prefix="hyperlab-provenance-host-") as name:
        tree = ProcTree(Path(name), resolver)
        tree.checkout = tree.temp / "configured-checkout"
        tree.checkout.symlink_to(tree.repo, target_is_directory=True)
        socket_path = str(tree.spice / "arch-dev-vfio.sock")
        tree.domain("arch-dev-vfio", 690, spice=("unix", socket_path), device=tree.device)
        tree.domain("srv-tz-01", 691, spice=("tcp", "5901"))

        # The Machines panel. Its read-only status bridge watches libvirt
        # and asks a guest's agent through the libvirt daemon: neither
        # reaches a Machine from the window.
        tree.process(600, 1, "qs", session=1, argv=("qs", "-c", "hyperlab"))
        tree.process(601, 600, "hyperlabctl", session=600)
        tree.process(602, 601, "virsh", session=600,
                     argv=("virsh", "-c", "qemu:///system", "-q", "event", "--all",
                           "--timeout", "30"))
        check_status_bridge(tree)

        # Connections it opened map windows of their own: a console, a
        # Looking Glass client and a managed SSH terminal. The panel stays
        # Host and each of them shows its own Machine's network.
        tree.process(604, 600, "virt-viewer", session=604,
                     argv=("virt-viewer", "--connect", "qemu:///system", "srv-tz-01"))
        tree.connect_tcp(604, 5901)
        tree.process(605, 600, "looking-glass-client", session=605, fds=(tree.device,),
                     argv=("looking-glass-client", "-F"))
        tree.connect_unix(605, socket_path)
        tree.process(606, 600, "foot", session=606, fds=("/dev/ptmx",),
                     argv=("foot", "--app-id=hyperlab-managed-ssh", "ssh", "sid"))
        tree.master(606, 3, PTS_B)
        tree.ssh(607, 606, 607, "sid", tty=PTS_B)
        tree.bindings.update({604: [("0x25c", True)], 605: [("0x25d", True)],
                              606: [("0x25e", True)]})
        require_host(tree.resolve(600, SHELL_LIKE), 600,
                     "the Machines panel beside the windows it opened")
        tree.bindings[604].append(("0x999", True))
        require_refused(tree.resolve(600, SHELL_LIKE), "surface-binding-unproven",
                        "a viewer claiming two surfaces")
        tree.bindings[604].pop()
        tree.bindings[604] = [("0x25c", False)]
        require_refused(tree.resolve(600, SHELL_LIKE), "surface-binding-unproven",
                        "a viewer with an X11-only binding")
        tree.bindings[604] = [("0x25c", True)]
        tree.process(608, 604, "bash")
        (tree.proc / "608/fd").rename(tree.proc / "608/fd.hidden")
        require_refused(tree.resolve(600, SHELL_LIKE), "descriptors-unreadable",
                        "a separately mapped viewer with an unreadable child descriptor list")
        tree.remove(608)
        require_detected(tree.resolve(604, "virt-viewer"), "services", "srv-tz-01",
                         "spice-console", "the console the panel opened")
        require_detected(tree.resolve(605, "looking-glass-client"), "dev", "arch-dev-vfio",
                         "looking-glass", "the Looking Glass client the panel opened")
        require_detected(tree.resolve(606, "hyperlab-managed-ssh-dev"), "dev", "sid", "ssh",
                         "the SSH terminal the panel opened")

        # An ambiguous surface binding: a process of the panel that is no
        # viewer, attached to a Machine display or holding its device. What
        # it shows may be drawn in the panel itself.
        for label, attach, refusal in (
            ("a display socket", lambda pid: tree.connect_unix(pid, socket_path),
             "machine-display-connected"),
            ("a loopback display", lambda pid: tree.connect_tcp(pid, 5901),
             "loopback-peer-unproven"),
        ):
            tree.process(610, 600, "python3", session=600)
            attach(610)
            require_refused(tree.resolve(600, SHELL_LIKE), refusal,
                            f"the panel with a helper bound to {label}")
            disconnect(tree, 610)
            require_host(tree.resolve(600, SHELL_LIKE), 600,
                         f"the panel once the helper left {label}")
            tree.remove(610)
        tree.process(610, 600, "python3", session=600, fds=(tree.device,))
        require_refused(tree.resolve(600, SHELL_LIKE), "looking-glass-device-held",
                        "the panel with a helper holding the Looking Glass device")
        tree.remove(610)

        # Transports the detector cannot attribute to the panel's window: an
        # ssh query, a console stream, an interactive virsh, a relay.
        for label, exe, argv in (
            ("an ssh status query", "ssh", ("ssh", "-o", "BatchMode=yes", "sid", "true")),
            ("a virsh console", "virsh", ("virsh", "-c", "qemu:///system", "console", "lab-01")),
            ("a non-status operation", "virsh", ("virsh", "-c", "qemu:///system", "destroy", "sid")),
            ("an unreviewed URI", "virsh", ("virsh", "-c", "qemu+ssh://host/system",
                                           "list", "--all", "--name")),
            ("an unreviewed agent request", "virsh",
             ("virsh", "-c", "qemu:///system", "qemu-agent-command", "sid",
              '{"execute":"guest-info"}', "--timeout", "5")),
            ("an interactive virsh", "virsh", ("virsh", "-c", "qemu:///system")),
            ("a virsh command string", "virsh", ("virsh", "list; console lab-01")),
            ("a virsh option it does not know", "virsh", ("virsh", "--escape", "^]", "list")),
            ("a relay", "systemd-run", ("systemd-run", "--user", "--scope", "ssh", "sid")),
        ):
            tree.process(611, 601, exe, session=600, argv=argv)
            require_refused(tree.resolve(600, SHELL_LIKE), "unaccounted-transport",
                            f"the panel running {label}")
            tree.remove(611)
        tree.ssh(611, 601, 600, "sid", tty=0)
        require_refused(tree.resolve(600, SHELL_LIKE), "unaccounted-transport",
                        "the panel with an ssh connected to a Machine")
        tree.remove(611)

        # A plain foot, and the reviewed-operation terminal asking for the
        # become password: its session runs privatestack-operation attach,
        # connected over a private Unix socket to the operation, which runs
        # in its own unit outside the window.
        tree.terminal(620, 621, tty=PTS_D)
        require_host(tree.resolve(620), 620, "a plain foot")
        tree.process(625, 1, "foot", session=1, fds=("/dev/ptmx",),
                     argv=("foot", "--app-id=hyperlab-operation"))
        tree.master(625, 3, PTS_C)
        check_operation_peer(tree)

        # A browser: its processes, sockets and peers are all the host's.
        tree.process(630, 1, "firefox", session=1, tcp=(("192.0.2.10", "01"),))
        tree.process(631, 630, "firefox", session=1, comm="Isolated Web Co")
        peer = tree.connect_unix(631, "")
        (tree.proc / "630/fd/77").symlink_to(f"socket:[{peer}]")
        require_host(tree.resolve(630, "org.mozilla.firefox"), 630, "a browser")

        # Both ends of that pair are inside, but a process outside the window
        # that holds one of them too can write into it. The same for a named
        # socket both of whose ends are the browser's.
        for label, held_end in (("peer", peer), ("other", peer - 1)):
            tree.process(649, 1, "ssh", session=649, fds=(f"socket:[{held_end}]",))
            require_refused(tree.resolve(630, "org.mozilla.firefox"), "unix-peer-unproven",
                            f"a browser whose own socket pair an ssh outside holds ({label} end)")
            tree.remove(649)
        named = tree.connect_unix(631, "/tmp/browser/own.sock")
        (tree.proc / "630/fd/78").symlink_to(f"socket:[{named}]")
        require_host(tree.resolve(630, "org.mozilla.firefox"), 630,
                     "a browser connected to its own named socket")
        tree.process(649, 1, "ssh", session=649, fds=(f"socket:[{named}]",))
        require_refused(tree.resolve(630, "org.mozilla.firefox"), "unix-peer-unproven",
                        "a browser whose own named socket an ssh outside holds")
        tree.remove(649)
        (tree.proc / "630/fd/78").unlink()
        for descriptor in (tree.proc / "631/fd").iterdir():
            if os.readlink(descriptor) == f"socket:[{named - 1}]":
                descriptor.unlink()
        # A holder the operator cannot read may be that ssh.
        tree.process(649, 1, "ssh", session=649, readable=False)
        listing_649 = tree.proc / "649/fd"
        listing_649.rename(listing_649.with_name("fd.hidden"))
        listing_649.write_text("")
        require_refused(tree.resolve(630, "org.mozilla.firefox"), "other-process-unreadable",
                        "a browser with a socket pair beside an unreadable process")
        tree.remove(649)
        # Firefox leaves its crash helper to the init process and talks to
        # it over an anonymous socket pair. The helper is read and checked
        # like a process of the window: alone it keeps the browser Host; a
        # named daemon or a transport behind it does not.
        helper = tree.connect_unix(630, "")
        tree.process(650, 1, "crashhelper", session=650, fds=(f"socket:[{helper}]",))
        require_host(tree.resolve(630, "org.mozilla.firefox"), 630,
                     "a browser with its crash helper outside its tree")
        tree.connect_unix(650, "/tmp/relay-daemon/1.sock")
        require_refused(tree.resolve(630, "org.mozilla.firefox"), "unix-peer-unproven",
                        "a browser whose helper is connected to an unreviewed daemon")
        tree.remove(650)
        tree.process(650, 1, "ssh", session=650, fds=(f"socket:[{helper}]",))
        require_refused(tree.resolve(630, "org.mozilla.firefox"), "unaccounted-transport",
                        "a browser paired with an ssh outside its tree")
        tree.remove(650)
        tree.process(650, 1, "crashhelper", session=650, fds=(f"socket:[{helper}]",))

        tree.process(652, 650, "python3", tcp=(("10.10.3.153", "01"),))
        require_refused(tree.resolve(630, "org.mozilla.firefox"), "machine-network-peer",
                        "a socket-pair helper with a VM-connected child")
        tree.remove(652)
        tree.process(652, 650, "python3", readable=False)
        require_refused(tree.resolve(630, "org.mozilla.firefox"), "descendant-not-inspectable",
                        "a socket-pair helper with an unreadable child")
        tree.remove(652)

        read_table = resolver.process_table

        scans = iter((False, True))

        def add_companion_child(proc_root):
            if next(scans, False):
                tree.process(652, 650, "python3", tcp=(("10.10.3.153", "01"),))
            return read_table(proc_root)

        with patch.object(resolver, "process_table", add_companion_child):
            # The changed scan refuses; the rescan sees the child's VM peer.
            require_refused(tree.resolve(630, "org.mozilla.firefox"), "machine-network-peer",
                            "a socket-pair helper gaining a VM-connected child during the proof")
        tree.remove(652)

        # The child can connect without changing the socket's descriptor or inode.
        tree.process(632, 630, "firefox", tcp=(("0.0.0.0", "07"),))
        tcp = tree.proc / "632/net/tcp"
        initial = tcp.read_text()
        changed = initial.replace("00000000:0016 07", f"{proc_hex('10.10.3.153')}:0016 01")
        require(changed != initial, "the race fixture did not change the held row")
        original = resolver.verify_process_tree

        def connect_socket(*args, **kwargs):
            result = original(*args, **kwargs)
            tcp.write_text(changed)
            return result

        with patch.object(resolver, "verify_process_tree", connect_socket):
            require_refused(tree.resolve(630, "org.mozilla.firefox"), "machine-network-peer",
                            "an unchanged socket inode connecting to a VM during the proof")
        tree.remove(632)

        tree.process(632, 630, "firefox")
        peer = tree.connect_unix(632, "/tmp/relay-daemon/2.sock")
        client = peer - 1
        initial_unix = tree.unix_table[client]
        tree.unix_table[client] = (None, None, int(socket.SOCK_STREAM), 7)

        def connect_local_socket(*args, **kwargs):
            result = original(*args, **kwargs)
            tree.unix_table[client] = initial_unix
            return result

        with patch.object(resolver, "verify_process_tree", connect_local_socket):
            require_refused(tree.resolve(630, "org.mozilla.firefox"), "unix-peer-unproven",
                            "an unchanged Unix socket inode connecting to a relay during the proof")
        tree.remove(632)

        # Internal anonymous pipes keep their ends in the proof. A named
        # FIFO or an external writer can carry content from another process.
        pipe = "pipe:[99901]"
        tree.process(633, 630, "firefox", fds=(pipe,))
        tree.process(634, 630, "firefox", fds=(pipe,))
        for number, flags in ((633, "00"), (634, "01")):
            info = tree.proc / str(number) / "fdinfo"
            info.mkdir()
            (info / "3").write_text(f"flags:\t{flags}\n")
        require_host(tree.resolve(630, "org.mozilla.firefox"), 630, "a browser with internal pipes")

        # The operator's systemd user manager and its (sd-pam) helper are not
        # dumpable, so their descriptors cannot be read (seen live on
        # 2026-12-08). Bound to the user@ unit's init scope, the manager to
        # init and the helper to the manager, they hold no window's pipe;
        # any other unreadable operator process still refuses the pipes.
        scope = f"0::/user.slice/user-{os.getuid()}.slice/user@{os.getuid()}.service/init.scope\n"

        def unreadable_manager(pid: int, parent: int, argv: tuple[str, ...]) -> None:
            tree.process(pid, parent, "systemd", comm=argv[0], argv=argv, readable=False)
            (tree.proc / str(pid) / "cgroup").write_text(scope)
            listing = tree.proc / str(pid) / "fd"
            listing.rename(listing.with_name("fd.hidden"))
            listing.write_text("")

        def edited(path: Path, old: str, new: str, what: str) -> None:
            saved = path.read_text()
            require(old in saved, f"the fixture has no {old!r} in {path}")
            # An edit that changes nothing proves nothing (root runs the
            # suite in the nested lab, where the operator's UID is 0).
            require(new != old, f"the fixture edit of {path} changes nothing: {old!r}")
            path.write_text(saved.replace(old, new, 1))
            try:
                require_refused(tree.resolve(630, "org.mozilla.firefox"), "other-process-unreadable", what)
            finally:
                path.write_text(saved)

        unreadable_manager(660, 1, tuple(resolver.USER_MANAGER))
        require_host(tree.resolve(630, "org.mozilla.firefox"), 630,
                     "a browser with internal pipes beside the operator's user manager")
        edited(tree.proc / "660/cgroup", "init.scope", "app.slice/fake.service",
               "a browser with internal pipes beside an unreadable process outside the init scope")
        edited(tree.proc / "660/cmdline", "--user", "--system",
               "a browser with internal pipes beside an unreadable process posing as the manager")
        edited(tree.proc / "660/stat", ") S 1 ", ") S 7 ",
               "a browser with internal pipes beside a manager that init did not start")
        edited(tree.proc / "660/status", f"Uid:\t{OWN_UID}\t{OWN_UID}\t{OWN_UID}\t{OWN_UID}",
               f"Uid:\t{OWN_UID}\t{OWN_UID}\t{OWN_UID + 1}\t{OWN_UID}",
               "a browser with internal pipes beside a manager with another saved user")
        unreadable_manager(661, 660, ("(sd-pam)",))
        require_host(tree.resolve(630, "org.mozilla.firefox"), 630,
                     "a browser with internal pipes beside the manager and its (sd-pam)")
        edited(tree.proc / "661/stat", ") S 660 ", ") S 1 ",
               "a browser with internal pipes beside an (sd-pam) the manager did not start")
        edited(tree.proc / "661/cgroup", "init.scope", "app.slice/fake.service",
               "a browser with internal pipes beside an (sd-pam) outside the init scope")
        tree.remove(661)
        tree.remove(660)
        tree.document_portal(670, 671, 672)
        require_host(tree.resolve(630, "org.mozilla.firefox"), 630,
                     "a browser with internal pipes beside the document portal's FUSE helper")
        edited(tree.proc / "672/cgroup", "xdg-document-portal.service", "fake.service",
               "a browser with internal pipes beside a FUSE helper outside the portal's unit")
        for number in (672, 671, 670):
            tree.remove(number)

        # A process outside the window that ends while the pipes are checked
        # holds nothing any more: a fresh table is read again. One that never
        # settles leaves the pipes unproven after a bounded number of scans.
        tree.process(7000, 1, "python3")
        original_descriptors = resolver.descriptors

        def ending_descriptors(proc_root, pid, *args, **kwargs):
            if pid == 7000 and (proc_root / "7000").exists():
                tree.remove(7000)
                raise resolver.TransportRefused("process-tree-changed")
            return original_descriptors(proc_root, pid, *args, **kwargs)

        with patch.object(resolver, "descriptors", ending_descriptors):
            require_host(tree.resolve(630, "org.mozilla.firefox"), 630,
                         "a browser with internal pipes while another process ends")
        churn = iter(range(7002, 7030))

        def churning_descriptors(proc_root, pid, *args, **kwargs):
            if pid >= 7001 and (proc_root / str(pid)).exists():
                tree.remove(pid)
                tree.process(next(churn), 1, "python3")
                raise resolver.TransportRefused("process-tree-changed")
            return original_descriptors(proc_root, pid, *args, **kwargs)

        tree.process(7001, 1, "python3")
        with patch.object(resolver, "descriptors", churning_descriptors):
            require_refused(tree.resolve(630, "org.mozilla.firefox"), "host-processes-unsettled",
                            "a browser with internal pipes while other processes never settle")
        for leftover in range(7001, 7030):
            if (tree.proc / str(leftover)).exists():
                tree.remove(leftover)
        for parent, refusal in ((1, "machine-network-peer"), (651, "pipe-peer-unproven")):
            tree.process(651, 1, "python3")
            tree.process(635, parent, "python3", tcp=(("10.10.3.153", "01"),))
            tree.descriptor(635, 5, pipe, "01")
            require_refused(tree.resolve(630, "org.mozilla.firefox"), refusal,
                            f"an internal pipe shared with a VM-connected helper below {parent}")
            tree.remove(635)
            tree.remove(651)

        # A separate window started below the browser accounts for its own
        # channels, but not for an end of the browser's pipe it still holds.
        tree.bindings[636] = [("0x27c", True)]
        tree.process(636, 630, "virt-viewer", session=636,
                     argv=("virt-viewer", "--connect", "qemu:///system", "srv-tz-01"))
        require_host(tree.resolve(630, "org.mozilla.firefox"), 630,
                     "a browser with internal pipes that started a viewer")
        tree.descriptor(636, 5, pipe, "01")
        require_refused(tree.resolve(630, "org.mozilla.firefox"), "pipe-peer-unproven",
                        "a browser whose pipe a separate window below it holds")
        tree.remove(636)
        del tree.bindings[636]

        # One that takes hold of the pipe after the outside holders were
        # looked for, and before the proof ends.
        search = resolver.window_companions

        def held_later(*args, **kwargs):
            found = search(*args, **kwargs)
            tree.process(635, 1, "python3", tcp=(("10.10.3.153", "01"),))
            tree.descriptor(635, 5, pipe, "01")
            args[1][635] = resolver.read_process(tree.proc, 635)
            return found

        with patch.object(resolver, "window_companions", held_later):
            require_refused(tree.resolve(630, "org.mozilla.firefox"), "pipe-peer-unproven",
                            "a browser whose pipe an outside process took hold of meanwhile")
        tree.remove(635)

        # Descriptors are read one process at a time. A pipe created and
        # handed to a child between two reads looks one-sided in that
        # snapshot (the Machines panel's status bridges, seen live on
        # 2026-12-08). Read again, the holders' descriptors have changed:
        # that scan is spoiled, not proof of an outside end, and a settled
        # rescan proves Host. A pipe that stays one-sided still refuses.
        listing = resolver.descriptors
        skewed: list[int] = []

        def writer_not_yet_listed(proc_root, pid, *args, **kwargs):
            if pid == 634 and kwargs.get("stable") and not skewed:
                skewed.append(pid)
                return []
            return listing(proc_root, pid, *args, **kwargs)

        with patch.object(resolver, "descriptors", writer_not_yet_listed):
            require_host(tree.resolve(630, "org.mozilla.firefox"), 630,
                         "a browser whose pipe writer was listed after its reader")
        require(skewed == [634], "the skewed pipe snapshot was not exercised")

        # The same when the writer is a child forked after the process table
        # was read: the reader alone was in the snapshot, and the table read
        # again holds a new child of the window's tree.
        table_reader = resolver.process_table
        hidden: list[int] = []

        def child_not_yet_forked(proc_root, *args, **kwargs):
            table = table_reader(proc_root, *args, **kwargs)
            if not hidden:
                hidden.append(634)
                table.pop(634)
            return table

        with patch.object(resolver, "process_table", child_not_yet_forked):
            require_host(tree.resolve(630, "org.mozilla.firefox"), 630,
                         "a browser whose pipe writer was forked after the table was read")
        require(hidden == [634], "the late pipe writer was not exercised")

        # A pipe descriptor that closes between the listing and the read of
        # its flags leaves a changed listing behind, not an outside end.
        flags_file = tree.proc / "633/fdinfo/3"
        saved_flags = flags_file.read_text()
        flags_file.unlink()
        closed: list[int] = []

        def closed_after_listing(proc_root, pid, *args, **kwargs):
            if pid == 633 and not kwargs.get("stable") and not closed:
                closed.append(pid)
                flags_file.write_text(saved_flags)
                return []
            return listing(proc_root, pid, *args, **kwargs)

        try:
            with patch.object(resolver, "descriptors", closed_after_listing):
                require_host(tree.resolve(630, "org.mozilla.firefox"), 630,
                             "a browser whose pipe descriptor closed before its flags were read")
        finally:
            if not flags_file.exists():
                flags_file.write_text(saved_flags)
        require(closed == [633], "the descriptor closing before its flags were read was not exercised")
        tree.remove(634)
        require_refused(tree.resolve(630, "org.mozilla.firefox"), "pipe-peer-unproven",
                        "a pipe whose writer cannot be found")
        tree.remove(633)
        fifo = tree.temp / "session.fifo"
        os.mkfifo(fifo)
        tree.process(633, 630, "firefox", fds=(str(fifo),))
        require_refused(tree.resolve(630, "org.mozilla.firefox"), "pipe-peer-unproven",
                        "a named FIFO with unproven writers")
        tree.remove(633)

        # The system bus is served by the `dbus` account on Arch, the pulse
        # socket by the pipewire binary behind the pipewire-pulse link.
        class Account:
            pw_uid = OWN_UID + 81

        with patch.object(resolver.pwd, "getpwnam", lambda name: Account):
            bus = tree.connect_unix(630, "/run/dbus/system_bus_socket", uid=OWN_UID + 81)
            require_host(tree.resolve(630, "org.mozilla.firefox"), 630,
                         "a browser on the system bus of the dbus account")
            tree.unix_table[bus] = tree.unix_table[bus][:4] + (OWN_UID + 82,)
            require_refused(tree.resolve(630, "org.mozilla.firefox"), "unix-peer-unproven",
                            "a browser on a system bus socket another account serves")
            tree.unix_table[bus] = tree.unix_table[bus][:4] + (OWN_UID + 81,)
        def hang_up(server: int) -> None:
            for descriptor in (tree.proc / "630/fd").iterdir():
                if os.readlink(descriptor) == f"socket:[{server - 1}]":
                    descriptor.unlink()

        hang_up(bus)
        saved_services = dict(resolver.DESKTOP_SERVICES)
        resolver.DESKTOP_SERVICES["pulse/native"] = (str(tree.exe["pipewire"].resolve()),)
        try:
            pulse = tree.connect_unix(630, str(tree.runtime / "pulse/native"))
            tree.process(651, 1, "pipewire", session=651, fds=(f"socket:[{pulse}]",))
            require_host(tree.resolve(630, "org.mozilla.firefox"), 630,
                         "a browser playing sound through the pipewire server")
            tree.remove(651)
            require_refused(tree.resolve(630, "org.mozilla.firefox"), "unix-peer-unproven",
                            "a browser on a pulse socket nobody reviewed serves")
        finally:
            hang_up(pulse)
            resolver.DESKTOP_SERVICES.clear()
            resolver.DESKTOP_SERVICES.update(saved_services)

        # A connected datagram socket to the local resolver (127.0.0.53,
        # another user's service) is a DNS query, not a display: only an
        # established loopback TCP connection is held to its other end.
        resolver_socket = 777001
        (tree.proc / "630/fd/90").symlink_to(f"socket:[{resolver_socket}]")
        (tree.proc / "630/net/udp").write_text(
            "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt"
            "   uid  timeout inode ref pointer drops\n"
            f"  1: {proc_hex('127.0.0.1')}:D431 {proc_hex('127.0.0.53')}:0035 01 00000000:00000000"
            f" 00:00000000 00000000  {OWN_UID} 0 {resolver_socket} 2 0000000000000000 0\n"
            f"  2: {proc_hex('127.0.0.53')}:0035 00000000:0000 07 0 0 0 {OWN_UID + 7} 0 777002\n",
            encoding="utf-8")
        require_host(tree.resolve(630, "org.mozilla.firefox"), 630,
                     "a browser asking the local resolver")
        udp = tree.proc / "630/net/udp"
        udp.write_text(udp.read_text().replace(f"{OWN_UID + 7} 0 777002", f"{OWN_UID} 0 777002"))
        require_refused(tree.resolve(630, "org.mozilla.firefox"), "loopback-peer-unproven",
                        "a DNS-shaped connection to an unverified loopback endpoint")
        (tree.proc / "630/fd/90").unlink()
        udp.unlink()

        # The same windows once a process reaches a Machine: the first unit
        # still names it, or the window reads Unknown, never Host.
        tree.ssh(622, 621, 621, "sid", tty=PTS_D)
        require_detected(tree.resolve(620), "dev", "sid", "ssh", "a foot running ssh to sid")
        tree.remove(622)
        require_host(tree.resolve(620), 620, "the foot after its ssh ended")
        tree.process(622, 621, "python3", session=621, tty=PTS_D,
                     tcp=(("10.10.3.153", "01"),))
        require_refused(tree.resolve(620), "machine-network-peer",
                        "a foot running a client connected into the dev network")
        tree.remove(622)
        tree.process(632, 630, "firefox", session=1, comm="Isolated Web Co",
                     tcp=(("10.10.5.20", "01"),))
        require_refused(tree.resolve(630, "org.mozilla.firefox"), "machine-network-peer",
                        "a browser whose content process reaches a services Machine")
        tree.remove(632)
        require_host(tree.resolve(630, "org.mozilla.firefox"), 630, "the browser again")

        # A socket the resolver cannot place (vsock, Bluetooth, AF_ALG...).
        tree.process(632, 630, "firefox", session=1, fds=("socket:[777777]",))
        require_refused(tree.resolve(630, "org.mozilla.firefox"), "socket-unaccounted",
                        "a browser holding a socket of an unread family")
        tree.remove(632)

        # A viewer started from the foot maps its own window; a transport
        # running below it on the foot's own terminal does not.
        tree.bindings[623] = [("0x26f", True)]
        tree.process(623, 621, "virt-viewer", session=623,
                     argv=("virt-viewer", "--connect", "qemu:///system", "srv-tz-01"))
        require_host(tree.resolve(620), 620, "a foot that started a viewer")
        tree.ssh(624, 623, 621, "sid", tty=PTS_D)
        require_refused(tree.resolve(620), "unaccounted-transport",
                        "a foot whose terminal holds an ssh below its viewer")
        tree.remove(624)
        tree.remove(623)

        # What the host cannot read stays Unknown: no PID, a gone PID, an
        # unreadable descendant, descriptors that cannot be listed.
        require_unverified(tree.resolve(None), "window-without-pid", "a window without a PID")
        require_refused(tree.resolve(699), "window-process-gone", "a gone window process")
        tree.process(628, 626, "sudo", session=626, tty=PTS_C, readable=False)
        require_refused(tree.resolve(625, "hyperlab-operation"), "descendant-not-inspectable",
                        "a terminal running sudo in its own session")
        tree.remove(628)
        tree.process(628, 626, "bash", session=626, tty=PTS_C, uid=OWN_UID + 1)
        require_refused(tree.resolve(625, "hyperlab-operation"), "descendant-not-inspectable",
                        "a terminal holding another user's process")
        tree.remove(628)
        descriptors = tree.proc / "631/fd"
        moved = descriptors.rename(descriptors.with_name("fd.saved"))
        descriptors.write_text("", encoding="utf-8")
        require_refused(tree.resolve(630, "org.mozilla.firefox"), "descriptors-unreadable",
                        "a browser whose content process hides its descriptors")
        descriptors.unlink()
        moved.rename(descriptors)

        # A listing that fails once (a descriptor closing or a process ending
        # while it is read, seen live on 2026-12-08) spoils only that scan.
        listing = resolver.descriptors
        failed: list[int] = []

        def unreadable_once(proc_root, pid, *args, **kwargs):
            if pid == 631 and not failed:
                failed.append(pid)
                raise resolver.TransportRefused("descriptors-unreadable")
            return listing(proc_root, pid, *args, **kwargs)

        with patch.object(resolver, "descriptors", unreadable_once):
            require_host(tree.resolve(630, "org.mozilla.firefox"), 630,
                         "a browser whose content process listing failed once")
        require(failed == [631], "the transient listing failure was not exercised")

        # A descendant that exits while its executable is read leaves a
        # changed tree, not an unexplained failure.
        executable_of = resolver.proc_executable
        proof = resolver.prove_no_reach
        proving: list[bool] = []

        def tracked_proof(*args, **kwargs):
            proving.append(True)
            try:
                return proof(*args, **kwargs)
            finally:
                proving.pop()

        tree.process(633, 630, "firefox", session=1, comm="Web Content")
        exited: list[int] = []

        def exits_while_read(proc_root, pid, *args, **kwargs):
            if pid == 633 and proving and (proc_root / "633").exists():
                exited.append(pid)
                tree.remove(633)
            return executable_of(proc_root, pid, *args, **kwargs)

        with patch.object(resolver, "proc_executable", exits_while_read), \
                patch.object(resolver, "prove_no_reach", tracked_proof):
            require_host(tree.resolve(630, "org.mozilla.firefox"), 630,
                         "a browser whose content process exited while its executable was read")
        require(exited == [633], "the exit during the executable read was not exercised")

        # Not yet reaped, the exited process stays a zombie a little longer:
        # its stat remains and its executable is unreadable.
        tree.process(633, 630, "firefox", session=1, comm="Web Content")
        zombies: list[int] = []

        def zombie_while_read(proc_root, pid, *args, **kwargs):
            stat_path = proc_root / "633" / "stat"
            if pid == 633 and (proving or zombies):
                if not zombies:
                    stat_path.write_text(stat_path.read_text().replace(") S ", ") Z ", 1))
                zombies.append(pid)
                raise resolver.ProvenanceError("process executable unavailable for pid 633")
            return executable_of(proc_root, pid, *args, **kwargs)

        with patch.object(resolver, "proc_executable", zombie_while_read), \
                patch.object(resolver, "prove_no_reach", tracked_proof):
            answer = tree.resolve(630, "org.mozilla.firefox")
        require(zombies, "the zombie during the executable read was not exercised")
        # The first scan reports a changed tree, not an unexplained failure,
        # and the rescans find the zombie not inspectable.
        require_refused(answer, "descendant-not-inspectable",
                        "a browser whose content process stays a zombie during every scan")
        require(len(zombies) > 1, "a zombie during the executable read was not rescanned")
        tree.remove(633)

        # An exit changes the snapshot. The next complete scan may prove Host.
        original = resolver.inspect_process

        def ending(vanish: int):
            def inspect(proc_root, current):
                kind = original(proc_root, current)
                if current == vanish:
                    tree.remove(current)
                return kind
            return inspect

        tree.process(633, 630, "firefox", session=1, comm="Web Content")
        resolver.inspect_process = ending(633)
        try:
            # That scan refuses; the rescan of the settled tree proves Host.
            require_host(tree.resolve(630, "org.mozilla.firefox"), 630,
                         "a browser whose content process ended meanwhile")
        finally:
            resolver.inspect_process = original
        tree.terminal(640, 641)
        resolver.inspect_process = ending(640)
        try:
            require_refused(tree.resolve(640), "window-process-gone",
                            "a foot that ended while it was read")
        finally:
            resolver.inspect_process = original

        # An X11 window names its own PID; a managed-looking app id still
        # needs its registration.
        require_refused(tree.resolve(620, "foot", xwayland=True), "x11-pid-unverifiable",
                        "an X11 window naming a plain foot")
        require_refused(tree.resolve(620, "hyperlab-managed-ssh"), None,
                        "a managed-looking window of a plain foot",
                        reason="managed-surface-not-registered")


def check_browser_helpers(resolver) -> None:
    """The helpers a browser leaves to init are inspected, never taken on trust.

    Laid out like the Chrome of the Nitro on 2026-12-17: opened from a foot,
    it wraps its standard output and error in two pipes read by two `cat`
    children, and its two crash handlers, reparented to init, keep the write
    ends. The foot answers for all of them: Chrome runs in its session.
    """
    chrome, foot = 902, 900
    handler = "chrome_crashpad_handler"
    output, errors = "pipe:[98001]", "pipe:[98002]"

    with tempfile.TemporaryDirectory(prefix="hyperlab-provenance-browser-") as name:
        tree = ProcTree(Path(name), resolver)

        def writes(pid: int) -> None:
            tree.descriptor(pid, 1, output, "01")
            tree.descriptor(pid, 2, errors, "01")

        def both_host(what: str) -> None:
            for window, app in ((chrome, "google-chrome"), (foot, "foot")):
                require_host(tree.resolve(window, app), window, f"{app} {what}")

        def both_refused(refusal: str, what: str, *gone: int) -> None:
            for window, app in ((chrome, "google-chrome"), (foot, "foot")):
                require_refused(tree.resolve(window, app), refusal, f"{app} {what}")
            for pid in gone:
                tree.remove(pid)

        tree.terminal(foot, 901)
        tree.process(chrome, 901, "chrome", session=901, tty=PTS_A, tcp=(("192.0.2.10", "01"),))
        writes(chrome)
        for pid, target in ((903, output), (904, errors)):
            tree.process(pid, chrome, "cat", session=901, tty=PTS_A)
            tree.descriptor(pid, 0, target, "00")
        tree.process(905, chrome, "chrome", session=901, tty=PTS_A)
        writes(905)
        both_host("without a helper outside")

        # Contract 1: nothing but the two pipes joins the handlers to Chrome.
        for pid in (910, 911):
            tree.process(pid, 1, handler, session=pid - 1)
            writes(pid)
        both_host("with two crash handlers left to init on its pipes")
        # As seen live, where a socket pair joins them too.
        for first, second in ((chrome, 910), (910, 911)):
            server = tree.connect_unix(first, "")
            tree.descriptor(second, 20, f"socket:[{server}]", "02")
        both_host("with two crash handlers on its pipes and a socket pair")
        disconnect(tree, 910)
        disconnect(tree, 911)
        for entry in (tree.proc / str(chrome) / "fd").iterdir():
            if os.readlink(entry) == f"socket:[{server - 3}]":
                entry.unlink()
        both_host("with two crash handlers on its pipes alone again")

        # Contract 2: the same handler, once something it holds, or something
        # it is joined to, reaches a Machine.
        machine = (("10.10.3.153", "01"),)
        tree.process(912, 1, handler, tcp=machine)
        writes(912)
        both_refused("machine-network-peer", "with a crash handler connected to a Machine", 912)
        tree.process(912, 1, "ssh")
        writes(912)
        both_refused("unaccounted-transport", "with an ssh outside on its pipes", 912)
        tree.process(912, 1, handler, fds=(tree.device,))
        writes(912)
        both_refused("looking-glass-device-held",
                     "with a crash handler holding the Looking Glass device", 912)
        tree.process(912, 1, handler)
        writes(912)
        tree.process(913, 912, "python3", tcp=machine)
        both_refused("machine-network-peer",
                     "with a crash handler whose child is connected to a Machine", 913)
        tree.process(913, 1, "python3", tcp=machine)
        tree.joined(913, 912, 5)
        both_refused("machine-network-peer",
                     "with a crash handler reading a pipe from a Machine's client", 913)
        tree.process(920, 1, "python3")
        tree.process(913, 920, "python3", tcp=machine)
        tree.joined(913, 912, 5)
        both_refused("pipe-peer-unproven",
                     "with a crash handler reading a pipe from another program's child", 913, 920)
        (tree.proc / "912/fd/6").unlink()
        tree.connect_unix(912, "/tmp/relay-daemon/9.sock")
        both_refused("unix-peer-unproven",
                     "with a crash handler connected to an unreviewed daemon", 912)
        both_host("without the third handler")

        # Contract 3: a holder the window did not leave behind refuses however
        # harmless it is, and whatever its program is called.
        tree.process(920, 1, "python3")
        tree.process(912, 920, handler)
        writes(912)
        both_refused("pipe-peer-unproven", "with another program's crash handler on its pipes",
                     912, 920)
        tree.process(912, 1, handler)
        writes(912)
        stat = tree.proc / "912/stat"
        require(" 4242 " in stat.read_text(), "the fixture's start time moved")
        stat.write_text(stat.read_text().replace(" 4242 ", " 4241 "))
        both_refused("pipe-peer-unproven", "with a crash handler older than itself on its pipes", 912)
        tree.process(912, 1, handler, uid=OWN_UID + 1)
        writes(912)
        both_refused("descendant-not-inspectable",
                     "with another account's crash handler on its pipes", 912)
        tree.foreign(912, 1, exe=handler)
        both_refused("other-process-unreadable",
                     "beside another account's crash handler it cannot read", 912)
        tree.process(912, 1, handler)
        writes(912)
        tree.hide_descriptors(912)
        both_refused("other-process-unreadable",
                     "beside a crash handler that cannot be read", 912)
        tree.process(912, 1, handler, readable=False)
        writes(912)
        both_refused("descendant-not-inspectable",
                     "with a crash handler whose program cannot be read", 912)

        # Started in a user service, orphans go to the user manager instead.
        tree.process(930, 1, "systemd", argv=tuple(resolver.USER_MANAGER), readable=False)
        (tree.proc / "930/cgroup").write_text(
            f"0::/user.slice/user-{OWN_UID}.slice/user@{OWN_UID}.service/init.scope\n")
        tree.hide_descriptors(930)
        tree.process(912, 930, handler)
        writes(912)
        both_host("with a crash handler the user manager adopted")
        (tree.proc / "930/cgroup").write_text(
            f"0::/user.slice/user-{OWN_UID}.slice/user@{OWN_UID}.service/app.slice/x.service\n")
        (tree.proc / "930/fd").unlink()
        (tree.proc / "930/fd.hidden").rename(tree.proc / "930/fd")
        both_refused("pipe-peer-unproven", "with a crash handler below a false user manager",
                     912, 930)

        # The holder's own pipes are held to the same rule: Firefox's crash
        # helper writes to a pipe that nobody reads (Nitro, 2026-12-17).
        tree.process(912, 1, handler)
        writes(912)
        tree.descriptor(912, 5, "pipe:[98003]", "01")
        both_refused("pipe-peer-unproven", "with a crash handler on a pipe nobody reads", 912)

        # What the Nitro's Chrome still refuses for: a socket pair made inside
        # its sandbox, in a network namespace whose Unix sockets the host's
        # table does not list. Both ends are Chrome's, but nothing the host
        # reads says that they are each other's.
        for pid, inode in ((chrome, 98101), (905, 98102)):
            tree.descriptor(pid, 30, f"socket:[{inode}]", "02")
        both_refused("socket-unaccounted", "with a socket pair made inside its sandbox")
        for pid in (chrome, 905):
            (tree.proc / str(pid) / "fd/30").unlink()

        # Contract 4: helpers of helpers, one pipe further each, then many.
        rounds, limit = resolver.COMPANION_ROUNDS, resolver.COMPANION_LIMIT
        require(1 <= rounds <= 8 and 1 <= limit <= 128,
                f"the enlargement is not bounded: {rounds} rounds, {limit} processes")
        chain = list(range(940, 940 + rounds))
        for position, pid in enumerate(chain):
            tree.process(pid, 1, "python3")
            if position == 0:
                writes(pid)
            else:
                tree.joined(pid, chain[position - 1], 5 + 2 * (position % 2))
        both_host(f"with a chain of {rounds} helpers")
        tree.process(939, 1, "python3")
        tree.joined(939, chain[-1], 11)
        both_refused("pipe-peer-unproven", f"with a chain of {rounds + 1} helpers", 939)
        for pid in chain:
            tree.remove(pid)
        # 910 and 911, the holder itself and its children.
        tree.process(912, 1, handler)
        writes(912)
        crowd = list(range(1000, 1000 + limit - 3))
        for pid in crowd:
            tree.process(pid, 912, "python3")
        both_host(f"with {limit} processes outside its tree")
        tree.process(999, 912, "python3")
        both_refused("pipe-peer-unproven", f"with {limit + 1} processes outside its tree", 999)

        # Contract 5: that largest set, each process with channels of its
        # own, on a host as busy as a desktop. The resolver's own clock
        # refuses a proof that ends after the deadline.
        for position, pid in enumerate(crowd):
            server = tree.connect_unix(pid, "")
            tree.descriptor(912, 100 + position, f"socket:[{server}]", "02")
        for position, pid in enumerate(crowd):
            tree.joined(pid, crowd[position - 1], 5)
        for pid in range(2000, 2300):
            tree.process(pid, 1, "python3", fds=("/dev/null",) * 12)
        both_host("with the largest set on a busy host")


def check_inhibitor_lock(resolver) -> None:
    """logind's inhibitor lock is the one named FIFO a Host window may hold.

    Chrome holds one while it runs ("Saving browser state", seen on the Nitro
    on 2026-12-17). The window only has the end that writes, and only root can
    open the other: nothing comes in through it and no program of the
    operator's is behind it. Every other FIFO still refuses.
    """
    with tempfile.TemporaryDirectory(prefix="hyperlab-provenance-lock-") as name:
        tree = ProcTree(Path(name), resolver)
        locks = tree.temp / "inhibit"
        locks.mkdir()
        resolver.INHIBITOR_LOCK = re.compile(re.escape(str(locks)) + r"/[0-9]+\.ref")
        for path in (locks / "11.ref", locks / "11.fifo", tree.temp / "11.ref"):
            os.mkfifo(path, 0o600)
        tree.process(950, 1, "chrome")

        def holds(path: Path, flags: str) -> dict:
            tree.descriptor(950, 5, str(path), flags)
            return tree.resolve(950, "google-chrome")

        lock = locks / "11.ref"
        # The flags logind's lock had on the Nitro.
        require_host(holds(lock, "02104001"), 950, "a browser with an inhibitor lock")
        for path, flags, what in (
            (lock, "00", "reading an inhibitor lock"),
            (lock, "02", "reading and writing an inhibitor lock"),
            (lock, "010000000", "naming an inhibitor lock without opening it"),
            (locks / "11.fifo", "01", "writing another FIFO beside the locks"),
            (tree.temp / "11.ref", "01", "writing a FIFO named like a lock elsewhere"),
        ):
            require_refused(holds(path, flags), "pipe-peer-unproven", f"a browser {what}")
        for mode in (0o620, 0o640, 0o602, 0o604):
            lock.chmod(mode)
            require_refused(holds(lock, "01"), "pipe-peer-unproven",
                            f"a browser with an inhibitor lock open to others ({mode:o})")
        lock.chmod(0o600)
        with patch.object(resolver, "SYSTEM_OWNER", OWN_UID + 1):
            require_refused(holds(lock, "01"), "pipe-peer-unproven",
                            "a browser with a FIFO root does not own among the locks")
        (tree.proc / "950/fdinfo/5").unlink()
        require_refused(tree.resolve(950, "google-chrome"), "descriptors-unreadable",
                        "a browser with an inhibitor lock whose flags cannot be read")
        require_host(holds(lock, "01"), 950, "the browser with its lock again")

    shipped = load_module().INHIBITOR_LOCK
    require(shipped.fullmatch("/run/systemd/inhibit/11.ref") is not None
            and all(shipped.fullmatch(path) is None for path in (
                "/run/systemd/inhibit/11", "/run/systemd/inhibit/../11.ref",
                "/run/systemd/inhibit/11.ref (deleted)", "/tmp/run/systemd/inhibit/11.ref",
                f"/run/user/{OWN_UID}/systemd/inhibit/11.ref")),
            "the inhibitor lock's place is not logind's directory")


def check_host_proof_refusals(resolver) -> None:
    with tempfile.TemporaryDirectory(prefix="hyperlab-provenance-proof-") as name:
        tree = ProcTree(Path(name), resolver)
        tree.terminal(800, 801)
        tree.process(802, 801, "python3", session=801, tty=PTS_A)
        tree.process(803, 1, "python3", tcp=(("10.10.3.153", "01"),))
        peer = tree.connect_unix(802, str(tree.runtime / "local.sock"), uid=OWN_UID)
        (tree.proc / "803/fd/90").symlink_to(f"socket:[{peer}]")
        require_refused(tree.resolve(800), "unix-peer-unproven", "an external Unix relay")
        disconnect(tree, 802)
        for owner in (OWN_UID, 0):
            tree.connect_tcp(802, 20022, owner=owner)
            (tree.proc / "803/fd/91").symlink_to(f"socket:[{tree.inode}]")
            require_refused(tree.resolve(800), "loopback-peer-unproven", "a local TCP relay")
            disconnect(tree, 802)
            (tree.proc / "803/fd/91").unlink()
        tree.remove(803)

        inode = 777000
        (tree.proc / "802/fd/90").symlink_to(f"socket:[{inode}]")
        udp = tree.proc / "802/net/udp"
        udp.write_text("header\n 1: 00000000:0000 00000000:0000 07 0 0 0 "
                       f"{OWN_UID} 0 {inode}\n")
        require_refused(tree.resolve(800), "datagram-destination-unproven", "unconnected datagrams")
        (tree.proc / "802/fd/90").unlink()
        udp.unlink()

        tree.remove(802)
        tree.process(802, 801, "python3", session=801, tty=PTS_A,
                     tcp=(("10.10.3.153", "01"),))
        policy = tree.repo / "group_vars/all/networks.yml"
        data = yaml.safe_load(policy.read_text())
        domains = data["network_domains"]
        for rows in ([], [row for row in domains if row["name"] != "dev"]):
            policy.write_text(yaml.safe_dump({**data, "network_domains": rows}))
            require_refused(tree.resolve(800), "network-table-unavailable", "incomplete policy")
        policy.write_text(yaml.safe_dump(data))
        tree.remove(802)

        original_readlink = os.readlink
        fired = set()

        def change_during_scan(path, *, change):
            if Path(path) == tree.proc / "800/fd/0" and change not in fired:
                fired.add(change)
                change()
            return original_readlink(path)

        def replace_window():
            path = tree.proc / "800/stat"
            path.write_text(path.read_text().replace(" 4242 ", " 4243 "))

        with patch.object(resolver.os, "readlink",
                          lambda path, **kwargs: change_during_scan(path, change=replace_window)
                          if not kwargs else original_readlink(path, **kwargs)):
            require_refused(tree.resolve(800), "process-tree-changed", "a replaced window PID")

        def connect_child():
            tree.process(802, 801, "python3", session=801, tty=PTS_A,
                         tcp=(("10.10.3.153", "01"),))

        with patch.object(resolver.os, "readlink",
                          lambda path, **kwargs: change_during_scan(path, change=connect_child)
                          if not kwargs else original_readlink(path, **kwargs)):
            # The changed scan is refused; the rescan sees the child's VM peer.
            require_refused(tree.resolve(800), "machine-network-peer", "a new connected child")

        with patch.object(resolver.os, "readlink",
                          lambda path, **kwargs: change_during_scan(path, change=lambda: tree.remove(800))
                          if not kwargs else original_readlink(path, **kwargs)):
            require_refused(tree.resolve(800), "window-process-gone", "a window gone after fd listing")


class AgedClock:
    """evidence_clock() for one resolution that ages during final revalidation.

    The first read starts the proof, the second (before the final
    revalidation) is still well inside the bound, and every later read is
    `age` after the start: only the check after the revalidation sees it.
    """

    def __init__(self, age: float) -> None:
        self.start = 5000.0
        self.age = age
        self.reads = 0

    def __call__(self) -> float:
        self.reads += 1
        if self.reads == 1:
            return self.start
        return self.start + (self.age / 2 if self.reads == 2 else self.age)


def check_other_accounts(tree: ProcTree) -> None:
    """A process of another account, started from the window, may hold its terminal.

    `su -c 'setsid -f ssh dev'` typed in a foot leaves an ssh that belongs to
    root, outside the window's tree and session, with its streams on the
    foot's terminal. Its descriptors cannot be read, but its slice, its start
    and its parents can. It must not go unnoticed; a process that cannot come
    from the window must not cost every window its Host reading.
    """
    def refused(what: str, refusal: str = "other-process-unreadable") -> None:
        require_refused(tree.resolve(800), refusal, "a foot beside " + what)
        tree.remove(803)

    # Orphaned: adopted by init, by the user manager, or by a process the
    # window itself descends from.
    tree.foreign(803, 1)
    refused("an orphan of another account in the operator's slice")
    tree.foreign(803, 1, start=4242)
    refused("an orphan of another account started in the window's own clock tick")
    unit = f"user@{OWN_UID}.service/"
    tree.process(660, 1, "systemd", argv=tuple(tree.resolver.USER_MANAGER), readable=False)
    (tree.proc / "660/cgroup").write_text(
        f"0::/user.slice/user-{OWN_UID}.slice/{unit}init.scope\n")
    tree.hide_descriptors(660)
    tree.foreign(803, 660)
    refused("an orphan of another account the user manager adopted")
    tree.process(805, 1, "python3")
    parent = tree.proc / "800/stat"
    saved = parent.read_text()
    require(") S 1 " in saved, "the fixture's foot is not started by init")
    parent.write_text(saved.replace(") S 1 ", ") S 805 ", 1))
    tree.foreign(803, 805)
    refused("an orphan of another account its own launcher adopted")
    parent.write_text(saved)
    # Through another process of that account as well: its parent is judged.
    tree.foreign(804, 1, exe="su")
    tree.foreign(803, 804)
    refused("a child of an orphan of another account")
    tree.remove(804)
    # A parent that is gone, or a slice that cannot be read, proves nothing.
    tree.foreign(803, 899)
    refused("a process of another account whose parent is gone")
    tree.foreign(803, 1)
    (tree.proc / "803/cgroup").unlink()
    refused("a process of another account whose slice cannot be read")
    # A controlling terminal the window draws is enough, whoever owns it.
    tree.foreign(803, 1, start=1, tty=PTS_A)
    refused("a process of another account on its terminal", "session-outside-window")

    # None of these can come from the window.
    tree.foreign(803, 1, start=4241)
    require_host(tree.resolve(800), 800, "a foot beside the login that started the session")
    tree.remove(803)
    tree.foreign(803, 1)
    (tree.proc / "803/cgroup").write_text("0::/system.slice/cups.service\n")
    require_host(tree.resolve(800), 800, "a foot beside a system service started later")
    tree.remove(803)
    tree.foreign(804, 1, start=4241, exe="su")
    tree.foreign(803, 804)
    require_host(tree.resolve(800), 800, "a foot beside a later login of another account")
    tree.remove(803)
    tree.remove(804)
    tree.foreign(804, 805, exe="su")
    tree.foreign(803, 804)
    require_host(tree.resolve(800), 800,
                 "a foot beside sudo running below a program outside the window")
    tree.remove(803)
    tree.remove(804)

    # The other end of a pipe is looked for in the same way.
    for number in (802, 806):
        tree.process(number, 801, "python3", session=801, tty=PTS_A, fds=("pipe:[99902]",))
        info = tree.proc / str(number) / "fdinfo"
        info.mkdir()
        (info / "3").write_text(f"flags:\t{'00' if number == 802 else '01'}\n")
    require_host(tree.resolve(800), 800, "a foot with an internal pipe")
    with patch.object(tree.resolver, "terminal_masters", lambda *_args: []):
        tree.foreign(803, 1)
        refused("an orphan of another account that may hold its pipe")
        tree.foreign(803, 805)
        require_host(tree.resolve(800), 800,
                     "a foot with a pipe beside another account below another program")
        tree.remove(803)
    for number in (802, 805, 806, 660):
        tree.remove(number)


def check_hypervisor_windows(resolver) -> None:
    """A hypervisor the operator starts by hand draws a guest, never the host.

    Its display window is an ordinary Wayland window holding nothing but a
    compositor socket, and a guest can draw a fake host desktop in it.
    """
    with tempfile.TemporaryDirectory(prefix="hyperlab-provenance-kvm-") as name:
        tree = ProcTree(Path(name), resolver)
        for target in ("/dev/kvm", "anon_inode:kvm-vm", "anon_inode:kvm-vcpu:0",
                       "anon_inode:[kvm-gmem]"):
            tree.process(820, 1, "python3", fds=(target,))
            require_refused(tree.resolve(820, "vmm"), "hypervisor-running",
                            f"a window holding {target}")
            tree.remove(820)
        tree.process(820, 1, "qemu-system-x86_64", argv=("qemu-system-x86_64", "-display", "gtk"))
        require_refused(tree.resolve(820, "qemu"), "hypervisor-running",
                        "a window running QEMU without KVM")
        tree.remove(820)
        # In a terminal it draws on the terminal; a helper draws through it.
        tree.terminal(800, 801)
        tree.process(802, 801, "qemu-system-x86_64", session=801, tty=PTS_A)
        require_refused(tree.resolve(800), "hypervisor-running", "a foot running QEMU")
        tree.remove(802)
        tree.process(802, 801, "python3", session=801, tty=PTS_A,
                     fds=("anon_inode:[eventfd]", "anon_inode:[eventpoll]"))
        require_host(tree.resolve(800), 800, "a foot whose program holds other kernel objects")
        tree.remove(802)

        # A serial program shows the guest behind the pseudo-terminal a QEMU
        # of the operator's outside the window holds the master of.
        serial = PTS_A + 9
        tree.process(820, 1, "qemu-system-x86_64", session=820, fds=("/dev/ptmx",),
                     argv=("qemu-system-x86_64", "-serial", "pty"))
        tree.master(820, 3, serial)
        require_host(tree.resolve(800), 800, "a foot beside a QEMU whose serial line it does not open")
        tree.process(802, 801, "python3", session=801, tty=PTS_A, fds=("/dev/pts/9",))
        require_refused(tree.resolve(800), "hypervisor-running",
                        "a foot with the serial line of a QEMU outside it")
        # Also where the window draws no terminal of its own, and where the
        # serial line is only the controlling terminal (opened as /dev/tty).
        tree.process(830, 1, "qs", session=830)
        tree.process(831, 830, "python3", session=830, fds=("/dev/pts/9",))
        require_refused(tree.resolve(830, "serial-viewer"), "hypervisor-running",
                        "a graphical serial viewer on the line of a QEMU outside it")
        tree.remove(831)
        tree.process(831, 830, "python3", session=830, tty=serial)
        for number in ("0", "1", "2"):
            (tree.proc / "831/fd" / number).unlink()
            (tree.proc / "831/fd" / number).symlink_to("/dev/tty")
        require_refused(tree.resolve(830, "serial-viewer"), "hypervisor-running",
                        "a viewer whose controlling terminal is the line of a QEMU outside it")
        tree.remove(831)
        tree.remove(820)
        # A hypervisor under another name is known by KVM; a terminal that
        # another program draws, inherited by what was started in it, is not
        # a guest's.
        tree.process(820, 1, "python3", session=820, fds=("/dev/ptmx", "/dev/kvm"))
        tree.master(820, 3, serial)
        require_refused(tree.resolve(800), "hypervisor-running",
                        "a foot with the serial line of another hypervisor outside it")
        tree.remove(820)
        tree.process(820, 1, "foot", session=820, fds=("/dev/ptmx",))
        tree.master(820, 3, serial)
        require_host(tree.resolve(800), 800, "a foot with a terminal another foot draws")
        # Beside it, a QEMU whose serial line is another terminal.
        tree.process(821, 1, "qemu-system-x86_64", session=821, fds=("/dev/ptmx",))
        tree.master(821, 3, PTS_A + 10)
        require_host(tree.resolve(800), 800,
                     "a foot with a terminal another foot draws, beside a QEMU serving another")


def check_host_evidence_freshness(resolver) -> None:
    """Operator decision of 2026-12-07: Host rests on evidence at most 1 s old.

    The proof that a window reaches no Machine is a snapshot. It is read
    again just before the answer, and the answer is Host only if that whole
    proof finished within HOST_EVIDENCE_MAX_AGE of its first read and before
    the caller's deadline. Older evidence reads Unknown with its reason.
    """
    require(resolver.HOST_EVIDENCE_MAX_AGE == 1.0,
            f"the Host freshness bound is not one second: {resolver.HOST_EVIDENCE_MAX_AGE!r}")
    with tempfile.TemporaryDirectory(prefix="hyperlab-provenance-fresh-") as name:
        tree = ProcTree(Path(name), resolver)
        tree.terminal(800, 801)
        require_host(tree.resolve(800), 800, "a plain foot")

        original = resolver.evidence_clock
        try:
            resolver.evidence_clock = AgedClock(resolver.HOST_EVIDENCE_MAX_AGE)
            require_host(tree.resolve(800), 800, "a foot proven exactly at the bound")
            for age in (resolver.HOST_EVIDENCE_MAX_AGE + 0.001, 1.9):
                clock = resolver.evidence_clock = AgedClock(age)
                require_refused(tree.resolve(800), "host-evidence-stale",
                                f"a foot whose proof took {age} s")
                require(clock.reads >= 3, "the proof did not read the clock after revalidating")

            # The caller's deadline binds too: the stream's request time, or
            # the instant the accent's previous Host answer expires.
            resolver.evidence_clock = lambda: 7000.0
            for deadline, host in ((6999.999, False), (7000.0, True), (7000.5, True)):
                answer = resolver.resolve(
                    repo=tree.checkout,
                    surface={"pid": 800, "app_id": "foot", "window_id": "0x320",
                             "xwayland": False},
                    registry={"version": 1, "entries": []},
                    proc_root=tree.proc, runtime_dir=tree.runtime,
                    evidence_deadline=deadline)
                if host:
                    require_host(answer, 800, f"a foot proven before its deadline {deadline}")
                else:
                    require_refused(answer, "host-evidence-stale",
                                    f"a foot proven after its deadline {deadline}")

            # The stream starts the clock when the request arrives.
            ticks = iter([100.0, 100.2, 100.4, 101.2, 101.3, 101.4])
            resolver.evidence_clock = lambda: next(ticks, 102.0)
            with patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(tree.runtime)}):
                reply = resolver.stream_answer(
                    repo=tree.checkout,
                    raw=json.dumps({"request": 3, "surface": {
                        "pid": 800, "app_id": "foot", "window_id": "0x320",
                        "xwayland": False}}),
                    registry_path=None, proc_root=tree.proc)
            require(reply["status"] == "ok" and reply["request"] == 3,
                    f"the stream did not answer the aged request: {reply}")
            require_refused(reply["provenance"], "host-evidence-stale",
                            "a stream answer completed 1.2 s after its request")
        finally:
            resolver.evidence_clock = original

        # Fresh evidence after the window gains VM access: the next answer
        # is its network, not Host.
        tree.ssh(802, 801, 801, "sid")
        require_detected(tree.resolve(800), "dev", "sid", "ssh",
                         "a foot that started SSH after reading Host")
        tree.remove(802)
        require_host(tree.resolve(800), 800, "a foot whose SSH session ended")

        # `setsid ssh dev` typed in the foot: the ssh leaves the shell's
        # session and tree (reparented to init, no controlling terminal) but
        # keeps its standard streams on the window's pseudo-terminal, so the
        # window shows a Machine session. Nothing outside the window may hold
        # its terminal.
        tree.ssh(803, 1, 803, "sid", tty=0)
        for number in (0, 1, 2):
            stream = tree.proc / "803/fd" / str(number)
            stream.unlink()
            stream.symlink_to("/dev/pts/0")
        require_refused(tree.resolve(800), "session-outside-window",
                        "a foot whose terminal a setsid ssh outside its tree holds")
        tree.remove(803)
        tree.process(804, 1, "python3", tty=0, uid=OWN_UID, readable=True)
        listing = tree.proc / "804/fd"
        listing.rename(listing.with_name("fd.hidden"))
        listing.write_text("")
        require_refused(tree.resolve(800), "other-process-unreadable",
                        "a foot beside an operator process whose descriptors cannot be read")
        tree.remove(804)
        require_host(tree.resolve(800), 800, "a foot whose terminal nobody else holds")

        check_other_accounts(tree)

        # Other processes that keep ending while the terminal is checked
        # leave it unproven, without naming a holder nobody found.
        read_descriptors = resolver.descriptors
        churn = iter(range(7002, 7030))

        def never_settling(proc_root, pid, *args, **kwargs):
            if pid >= 7001 and (proc_root / str(pid)).exists():
                tree.remove(pid)
                tree.process(next(churn), 1, "python3")
                raise resolver.TransportRefused("process-tree-changed")
            return read_descriptors(proc_root, pid, *args, **kwargs)

        tree.process(7001, 1, "python3")
        with patch.object(resolver, "descriptors", never_settling):
            require_refused(tree.resolve(800), "host-processes-unsettled",
                            "a foot while other processes never settle")
        for leftover in range(7001, 7030):
            if (tree.proc / str(leftover)).exists():
                tree.remove(leftover)

        # A program inside the foot that opens a terminal of its own (script)
        # draws it on the foot. A separate window below it accounts for its
        # own channels only while nothing of it holds that inner terminal:
        # what is written there is shown by the foot. One that merely
        # inherited the inner terminal on its streams could write there, so
        # the foot reads Unknown too.
        tree.process(810, 801, "python3", session=801, tty=PTS_A, fds=("/dev/ptmx",))
        tree.master(810, 3, PTS_D)
        tree.process(811, 810, "bash", tty=PTS_D)
        tree.process(812, 811, "foot")
        tree.process(813, 812, "python3", session=812, tcp=(("10.10.3.153", "01"),))
        tree.bindings = {800: [("0x320", True)], 812: [("0x32c", True)]}
        require_host(tree.resolve(800), 800,
                     "a foot beside a separate window with channels of its own")
        for holder in (813, 812):
            stream = tree.proc / str(holder) / "fd/1"
            stream.unlink()
            stream.symlink_to(f"/dev/pts/{PTS_D - PTS_A}")
            require_refused(tree.resolve(800), "session-outside-window",
                            f"a foot whose inner terminal process {holder} of a separate "
                            "window holds")
            stream.unlink()
            stream.symlink_to("/dev/null")
        tree.remove(813)
        tree.ssh(813, 812, 812, "sid", tty=0)
        require_refused(tree.resolve(800), "unattributable-session",
                        "a foot with an ssh below a separate window")
        tree.bindings = {}
        for number in (813, 812, 811, 810):
            tree.remove(number)
        require_host(tree.resolve(800), 800, "a foot without its inner terminal")

        # Every desktop session that uses the document portal keeps its
        # set-user-ID fusermount3 running, which the operator cannot read
        # (seen on the Nitro, 2026-12-15: no foot could read Host). Bound to
        # that daemon, its unit and its one mount, it holds no window's
        # terminal; anything less still refuses.
        tree.document_portal(670, 671, 672)
        require_host(tree.resolve(800), 800, "a foot beside the document portal's FUSE helper")

        unit = "session.slice/xdg-document-portal.service"
        for path, old, new, what in (
            ("672/cmdline", "/doc", "/other", "with another mount point"),
            ("672/cmdline", "subtype=portal", "subtype=sshfs", "with another filesystem"),
            ("672/status", f"Uid:\t{OWN_UID}\t0\t", f"Uid:\t{OWN_UID}\t{OWN_UID + 1}\t",
             "that does not run as root"),
            ("672/stat", ") S 671 ", ") S 1 ", "whose daemon is gone"),
            ("672/stat", ") S 671 672 672 0 ", f") S 671 672 672 {PTS_C} ", "with a terminal"),
            ("672/cgroup", unit, "app.slice/fake.service", "outside the portal's unit"),
            ("671/cgroup", unit, "app.slice/fake.service", "whose daemon is outside its unit"),
            ("671/stat", ") S 670 ", ") S 1 ", "whose daemon the user manager did not start"),
            ("671/status", f"\t{OWN_UID}\n", f"\t{OWN_UID + 1}\n",
             "whose daemon uses files as another user"),
        ):
            file = tree.proc / path
            saved = file.read_text()
            require(old in saved and new != old, f"the fixture edit of {path} changes nothing")
            file.write_text(saved.replace(old, new, 1))
            require_refused(tree.resolve(800), "other-process-unreadable",
                            f"a foot beside a FUSE helper {what}")
            file.write_text(saved)
        executable = tree.proc / "671/exe"
        executable.unlink()
        executable.symlink_to(tree.exe["python3"])
        require_refused(tree.resolve(800), "other-process-unreadable",
                        "a foot beside a FUSE helper whose daemon is another program")
        executable.unlink()
        executable.symlink_to(tree.exe["xdg-document-portal"])
        # The helper's descriptors came from the daemon, which is read.
        (tree.proc / "671/fd/3").symlink_to("/dev/pts/0")
        require_refused(tree.resolve(800), "session-outside-window",
                        "a foot whose terminal the document portal holds")
        (tree.proc / "671/fd/3").unlink()
        require_host(tree.resolve(800), 800, "a foot beside the restored document portal")
        for number in (672, 671, 670):
            tree.remove(number)


class ProcessReads:
    """Every file opened and directory listed below one fixture's /proc.

    The interpreter reports them whatever call made them. A hook cannot be
    removed, so one stays installed and counts only while a check asks it to.
    """

    active: "ProcessReads | None" = None
    installed = False

    def __init__(self, proc: Path) -> None:
        self.root = str(proc) + "/"
        self.files: dict[str, int] = {}

    @classmethod
    def hook(cls, event: str, args: tuple) -> None:
        if cls.active is None or event not in ("open", "os.listdir", "os.scandir"):
            return
        path = os.fsdecode(args[0]) if isinstance(args[0], (str, bytes)) else ""
        if path.startswith(cls.active.root):
            name = path[len(cls.active.root):]
            cls.active.files[name] = cls.active.files.get(name, 0) + 1

    def __enter__(self) -> "ProcessReads":
        if not ProcessReads.installed:
            sys.addaudithook(ProcessReads.hook)
            ProcessReads.installed = True
        ProcessReads.active = self
        return self

    def __exit__(self, *_exc) -> None:
        ProcessReads.active = None

    def outside(self, pids: list[int]) -> dict[str, int]:
        """The reads of these processes, by file name below the process."""
        wanted = {str(pid) for pid in pids}
        found: dict[str, int] = {}
        for path, count in self.files.items():
            pid, _, name = path.partition("/")
            if pid in wanted:
                found[name] = found.get(name, 0) + count
        return found


CROWD = 300


def check_host_proof_cost(resolver) -> None:
    """What one Host answer reads on a busy host, and that it still looks twice.

    Counted, not timed. Before 2026-12-17 one such answer listed every other
    process's descriptors five times and read 3789 process files; each check
    now shares the one listing of its look.
    """
    with tempfile.TemporaryDirectory(prefix="hyperlab-provenance-cost-") as name:
        tree = ProcTree(Path(name), resolver)
        tree.busy_foot(800)
        others = tree.crowd(CROWD)
        own = [pid for pid in others if pid % 3 == 0]
        answers = []
        for attempt in ("the first answer", "the next answer"):
            with ProcessReads(tree.proc) as reads:
                require_host(tree.resolve(800), 800, f"a busy foot among others, {attempt}")
            answers.append(reads)
            listed = {pid: reads.files.get(f"{pid}/fd", 0) for pid in own}
            require(set(listed.values()) == {2},
                    f"{attempt} listed another process's descriptors "
                    f"{sorted(set(listed.values()))} times, not once in each of its two looks")
            tables = {pid: reads.files.get(f"{pid}/stat", 0) for pid in own}
            require(set(tables.values()) == {2},
                    f"{attempt} read another process's state {sorted(set(tables.values()))} "
                    "times, not once in each of its two looks")
            # A process the operator cannot read also costs its state once more
            # in each look, and whose it is.
            total = sum(reads.files.values())
            require(total <= 7 * CROWD, f"{attempt} read {total} process files, "
                    f"{reads.outside(others)} of them of other processes")
        require(answers[0].files == answers[1].files,
                "a later answer read less than the first: it used something the first one learnt")

        # The threads of the kernel itself hold nothing: their state says what
        # they are, and nothing else of them is read.
        threads = list(range(30000, 30100))
        for pid in threads:
            tree.kernel_thread(pid)
        with ProcessReads(tree.proc) as reads:
            require_host(tree.resolve(800), 800, "a busy foot among kernel threads")
        require(reads.outside(threads) == {"stat": 2 * len(threads)},
                f"{len(threads)} kernel threads cost {reads.outside(threads)}")
        for pid in threads:
            tree.remove(pid)

        # Nothing an answer learnt speaks for a later one: each of these
        # changes another process only, and the next answer sees it.
        holder = own[7]
        for target, refusal, what in (
            ("/dev/pts/0", "session-outside-window", "the window's terminal"),
            (os.readlink(tree.proc / "802/fd/5"), "pipe-peer-unproven", "the window's pipe"),
        ):
            require_host(tree.resolve(800), 800, f"a foot before another process took {what}")
            tree.descriptor(holder, 40, target, "01")
            require_refused(tree.resolve(800), refusal, f"a foot after another process took {what}")
            (tree.proc / f"{holder}/fd/40").unlink()
        server = next(inode for inode, row in tree.unix_table.items()
                      if row[0] == str(tree.runtime / "bus"))
        served = tree.proc / f"19002/fd/{server}"
        served.unlink()
        (tree.proc / f"{holder}/fd/40").symlink_to(f"socket:[{server}]")
        require_refused(tree.resolve(800), "unix-peer-unproven",
                        "a foot whose bus connection another process serves by now")
        (tree.proc / f"{holder}/fd/40").unlink()
        served.symlink_to(f"socket:[{server}]")
        require_host(tree.resolve(800), 800, "a foot on the reviewed bus again")

        # Between the two looks of one answer: whoever takes hold of a channel
        # then is found by the second, however little the first one missed.
        verify = resolver.verify_process_tree
        for target, refusal, what in (
            ("/dev/pts/0", "session-outside-window", "the window's terminal"),
            (os.readlink(tree.proc / "802/fd/5"), "pipe-peer-unproven", "the window's pipe"),
            (None, "unix-peer-unproven", "the window's bus connection"),
        ):
            def taken(*args, target=target, **kwargs):
                entry = tree.proc / f"{holder}/fd/40"
                if target is not None and not entry.is_symlink():
                    tree.descriptor(holder, 40, target, "01")
                elif target is None and served.is_symlink():
                    served.unlink()
                return verify(*args, **kwargs)

            with patch.object(resolver, "verify_process_tree", taken):
                require_refused(tree.resolve(800), refusal,
                                f"a foot while another process took {what}")
            if target is None:
                served.symlink_to(f"socket:[{server}]")
            else:
                (tree.proc / f"{holder}/fd/40").unlink()
        # One of its own programs opens a channel between the looks: its
        # descriptors are compared as well, and the repeated proof names it.
        opened = tree.proc / "802/fd/90"

        def opening(*args, **kwargs):
            if not opened.is_symlink():
                opened.symlink_to("socket:[888000]")
            return verify(*args, **kwargs)

        with patch.object(resolver, "verify_process_tree", opening):
            require_refused(tree.resolve(800), "socket-unaccounted",
                            "a foot whose own program opens a socket during the proof")
        opened.unlink()
        require_host(tree.resolve(800), 800, "a foot nobody touches")

        # A process that ends before the second look reads it may have handed
        # what it held to one it started, or left a child to init: both are
        # read before the look ends.
        listed = resolver.descriptors
        pipe = os.readlink(tree.proc / "802/fd/5")
        for heir in ("started", "left"):
            second = [False]
            tree.process(60000, 1, "python3")
            if heir == "left":
                tree.process(30000, 60000, "python3")

            def looked(*args, second=second, **kwargs):
                second[0] = True
                return verify(*args, **kwargs)

            def ending(proc_root, pid, *args, heir=heir, second=second, **kwargs):
                if second[0] and pid == 60000 and (proc_root / "60000").exists():
                    tree.remove(60000)
                    if heir == "left":
                        tree.remove(30000)
                    tree.process(30000, 1, "python3")
                    tree.descriptor(30000, 5, pipe, "01")
                return listed(proc_root, pid, *args, **kwargs)

            with patch.multiple(resolver, verify_process_tree=looked, descriptors=ending):
                require_refused(tree.resolve(800), "pipe-peer-unproven",
                                f"a foot whose pipe went to a process {heir} by one that ended")
            tree.remove(30000)

        # Or to one that was there all along and is read already. Its state
        # shows nothing, so the second look reads every process again. The
        # giver is whichever is read later, so the order does not matter.
        for target, refusal, what in (
            (pipe, "pipe-peer-unproven", "pipe"),
            ("/dev/pts/0", "session-outside-window", "terminal"),
        ):
            second, taker, giver = [False], [], []

            def looked(*args, second=second, **kwargs):
                second[0] = True
                return verify(*args, **kwargs)

            def handing(proc_root, pid, *args, second=second, taker=taker, giver=giver,
                        target=target, **kwargs):
                if second[0] and pid in own and not giver:
                    if taker:
                        giver.append(pid)
                        tree.descriptor(taker[0], 40, target, "01")
                        tree.remove(pid)
                    else:
                        taker.append(pid)
                return listed(proc_root, pid, *args, **kwargs)

            with patch.multiple(resolver, verify_process_tree=looked, descriptors=handing):
                require_refused(tree.resolve(800), refusal,
                                f"a foot whose {what} went to a process read before its giver ended")
            (tree.proc / f"{taker[0]}/fd/40").unlink()
            own.remove(giver[0])

        # A program in the terminal and one elsewhere end during the same look:
        # the scan is spoiled, and the next attempt proves what is left.
        for spoiled in (1, 2):
            looks, ended = [1], []

            def counted(*args, looks=looks, **kwargs):
                looks[0] += 1
                return verify(*args, **kwargs)

            def both_ending(proc_root, pid, *args, looks=looks, ended=ended, spoiled=spoiled,
                            **kwargs):
                if looks[0] == spoiled and pid in own and not ended:
                    ended.append(pid)
                    for gone in (pid, 802, 803):
                        tree.remove(gone)
                return listed(proc_root, pid, *args, **kwargs)

            with patch.multiple(resolver, verify_process_tree=counted, descriptors=both_ending):
                require_host(tree.resolve(800), 800,
                             f"a foot whose pipeline and another process ended in look {spoiled}")
            own.remove(ended[0])
            for pid in (802, 803):
                tree.process(pid, 801, "python3", session=801, tty=PTS_A)
            tree.joined(802, 803, 5)


def check_window_during_rescan() -> None:
    """A fresh table can include a new child of the window being checked."""
    resolver = load_module()
    read_table = resolver.process_table

    def run(look: int, program: str) -> dict:
        with tempfile.TemporaryDirectory(prefix="hyperlab-provenance-rescan-") as name:
            tree = ProcTree(Path(name), resolver)
            if program in ("local", "background"):
                tree.busy_foot(800)  # Restart the pipe scan.
            else:
                tree.terminal(800, 801)  # Only the terminal scan can restart.
            if program == "reparented":
                tree.process(804, 801, "python3", session=801)
            tree.process(900, 1, "python3")
            reads = 0

            def changing(proc_root: Path) -> dict:
                nonlocal reads
                table = read_table(proc_root)
                reads += 1
                if reads == look:
                    # The missing descriptors of 900 force a new table in
                    # this look. Only that table sees the changed window.
                    tree.remove(900)
                    if program == "ssh":
                        tree.ssh(804, 801, 801, "sid")
                    elif program == "background":
                        tree.process(804, 801, "python3", tcp=(("10.10.3.153", "01"),))
                    elif program == "outside":
                        tree.process(804, 1, "python3", tty=PTS_A)
                    elif program == "reparented":
                        tree.remove(804)
                        tree.process(804, 1, "python3", session=801)
                    else:
                        tree.process(804, 801, "python3", session=801, tty=PTS_A)
                return table

            with patch.object(resolver, "process_table", changing):
                answer = tree.resolve(800)
            require(reads > look, f"look {look} never read the new process table")
            return answer

    for look in (1, 2):
        require_host(run(look, "local"), 800, f"a foot that started a local job in look {look}")
        require_detected(run(look, "ssh"), "dev", "sid", "ssh",
                         f"a foot that started SSH in look {look}")
        require_refused(run(look, "background"), "machine-network-peer",
                        f"a new child with a Machine connection in look {look}")
        require_refused(run(look, "outside"), "session-outside-window",
                        f"an outside holder of the terminal in look {look}")
        require_refused(run(look, "reparented"), "session-outside-window",
                        f"a job reparented outside its terminal in look {look}")


def check_compositor_socket() -> None:
    resolver = load_module()
    with tempfile.TemporaryDirectory(prefix="hyperlab-surface-ipc-") as name:
        runtime = Path(name)
        context = resolver.DetectionContext(repo=ROOT, proc_root=Path("/proc"), runtime_dir=runtime)
        sway_window = {"id": 66, "pid": 42, "shell": "xdg_shell", "nodes": [], "floating_nodes": []}
        sway_tree = {"nodes": [sway_window], "floating_nodes": []}
        sway_reply = json.dumps(sway_tree).encode()
        cases = (
            ("hyprland", {"HYPRLAND_INSTANCE_SIGNATURE": "test"}, runtime / "hypr/test/.socket.sock",
             b"j/clients", b'[{"pid":42,"address":"0x42","mapped":true,"xwayland":false}]',
             {42: [("0x42", True)]}),
            ("sway", {"SWAYSOCK": str(runtime / "sway.sock")}, runtime / "sway.sock",
             b"i3-ipc" + struct.pack("=II", 0, 4),
             b"i3-ipc" + struct.pack("=II", len(sway_reply), 4) + sway_reply, {42: [("66", True)]}),
        )
        for backend, environment, endpoint, expected_request, reply, expected in cases:
            endpoint.parent.mkdir(parents=True, exist_ok=True)
            with socket.socket(socket.AF_UNIX) as server:
                server.bind(str(endpoint))
                server.listen()
                server.settimeout(1.0)
                requests = []

                def serve(size: int, reply: bytes, requests: list[bytes]) -> None:
                    with server.accept()[0] as channel, channel.makefile("rb") as stream:
                        requests.append(stream.read(size))
                        channel.sendall(reply)

                thread = Thread(target=serve, args=(len(expected_request), reply, requests))
                thread.start()
                try:
                    with patch.dict(os.environ, environment, clear=True), patch.object(
                        resolver, "proc_executable", return_value=resolver.COMPOSITORS[backend]
                    ) as executable:
                        require(resolver.mapped_surfaces(context) == expected,
                                f"invalid {backend} surface binding")
                        executable.assert_called_once_with(context.proc_root, os.getpid())
                finally:
                    thread.join()
                require(requests == [expected_request], f"unexpected {backend} IPC request: {requests}")


def check_kernel_socket_table() -> None:
    """The resolver reads the live kernel's Unix socket table correctly."""
    resolver = load_module()
    with tempfile.TemporaryDirectory(prefix="hyperlab-provenance-sockdiag-") as name:
        path = str(Path(name) / "display.sock")
        with socket.socket(socket.AF_UNIX) as listener, socket.socket(socket.AF_UNIX) as client:
            listener.bind(path)
            listener.listen()
            client.connect(path)
            server, _ = listener.accept()
            with server:
                table = resolver.unix_socket_table()
                entry = table.get(os.fstat(client.fileno()).st_ino)
                require(entry is not None and entry.peer is not None,
                        f"the kernel socket table lost a connected client: {entry}")
                peer = table.get(entry.peer)
                require(peer is not None and peer.name == path and peer.uid == os.getuid()
                        and peer.kind == socket.SOCK_STREAM and peer.peer == os.fstat(client.fileno()).st_ino,
                        f"the client's peer does not prove the server's path and identity: {peer}")
                require(entry.peer == os.fstat(server.fileno()).st_ino,
                        "the client's peer is not the accepted socket")
            table = resolver.unix_socket_table()
            entry = table.get(os.fstat(client.fileno()).st_ino)
            require(entry is None or entry.peer is None or entry.peer not in table
                    or table[entry.peer].name != path,
                    f"a closed connection still names its server: {entry}")


def check_detection_runs_nothing() -> None:
    """The resolver can read and compute, never execute."""
    tree = ast.parse(RESOLVER.read_text(encoding="utf-8"))
    imported = {alias.name.split(".")[0] for node in ast.walk(tree)
                if isinstance(node, (ast.Import, ast.ImportFrom))
                for alias in node.names}
    imported |= {node.module.split(".")[0] for node in ast.walk(tree)
                 if isinstance(node, ast.ImportFrom) and node.module}
    require(not imported & {"subprocess", "pty", "shlex", "paramiko"},
            f"the resolver imports a way to run programs: {sorted(imported)}")
    calls = {f"{node.func.value.id}.{node.func.attr}" for node in ast.walk(tree)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
             and isinstance(node.func.value, ast.Name)}
    running = {call for call in calls if call.split(".")[0] == "os"
               and re.fullmatch(r"(system|popen|exec\w*|spawn\w*|posix_spawn\w*|fork\w*)",
                                call.split(".")[1])}
    require(not running, f"the resolver runs programs: {sorted(running)}")

    # The guest lifecycle's MAC derivation is the one the resolver expects.
    spec = importlib.util.spec_from_file_location("guest_plan_mac", ROOT / "tools/guest_plan.py")
    require(spec is not None and spec.loader is not None, "cannot load guest_plan")
    plan = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plan)
    resolver = load_module()
    for name in ("sid", "srv-tz-01", "dev-01", "arch-dev-vfio", "a"):
        require(resolver.derive_mac(name) == plan.derive_mac(name),
                f"the resolver derives another MAC than the guest lifecycle for {name}")


def main() -> int:
    require(RESOLVER.is_file(), "resolver missing")
    require(
        bool(RESOLVER.stat().st_mode & 0o111),
        "resolver not executable",
    )

    resolver = load_module()

    with tempfile.TemporaryDirectory(
        prefix="hyperlab-provenance-"
    ) as temp_name:
        temp = Path(temp_name)
        repo = temp / "repo"
        specs = repo / "vm-specs"
        proc = temp / "proc"
        bin_dir = temp / "bin"

        specs.mkdir(parents=True)
        proc.mkdir()
        bin_dir.mkdir()

        lg_real = bin_dir / "looking-glass-client"
        lg_real.write_text(
            "#!/bin/sh\nexit 0\n",
            encoding="utf-8",
        )
        lg_real.chmod(0o755)

        dev_spec = specs / "arch-dev-vfio.yml"

        dev_spec.write_text(
            yaml.safe_dump(
                {
                    "schema_version": 1,
                    "name": "arch-dev-vfio",
                    "image": "arch",
                    "device_profile": "vfio",
                    "network_profile": "dev",
                    "looking_glass": True,
                    "looking_glass_mode":
                        "linux-experimental",
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )

        clean_spec = specs / "win11clean-valley.yml"

        clean_spec.write_text(
            yaml.safe_dump(
                {
                    "schema_version": 1,
                    "name": "win11clean-valley",
                    "image": "win11clean",
                    "device_profile": "vfio",
                    "network_profile": "clean",
                    "looking_glass": True,
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )

        # For the unit contract, temporarily bind the approved path to our
        # synthetic executable. Production still requires the fixed canonical
        # path through the actual registry validation.
        resolver.EXPECTED_EXECUTABLES[
            "looking-glass"
        ] = str(lg_real.resolve())

        dev_pid = 44001
        dev_start = "987654"

        write_proc(
            proc,
            pid=dev_pid,
            start_ticks=dev_start,
            executable=lg_real,
        )

        registry = {
            "version": 1,
            "entries": [
                registry_entry(
                    pid=dev_pid,
                    start=dev_start,
                    executable=str(lg_real.resolve()),
                    kind="looking-glass",
                    domain="arch-dev-vfio",
                    spec_sha=spec_hash(dev_spec),
                )
            ],
        }

        dev_surface = {
            "pid": dev_pid,
            "app_id": "looking-glass",
            "window_id": "0xabc",
            "title": "GUEST MAY CONTROL THIS TITLE",
            "xwayland": False,
        }

        result = resolver.resolve(
            repo=repo,
            surface=dev_surface,
            registry=registry,
            proc_root=proc,
        )

        require(
            result["resolved"] is True,
            "registered DEV surface did not resolve",
        )
        require(
            result["trust"] == "dev",
            "DEV spec did not produce DEV provenance",
        )
        require(
            result["domain"] == "arch-dev-vfio",
            "resolved domain changed",
        )
        require(
            result["trust_source"]
            == "host-owned-vm-spec",
            "VM spec is not provenance source",
        )
        require(
            result["guest_metadata_authoritative"]
            is False,
            "guest metadata became authoritative",
        )
        require(
            result["wallpaper_allowed"] is True
            and result["rgb_allowed"] is True,
            "resolved surface unexpectedly blocked presentation",
        )

        # Change guest-controlled metadata completely. Provenance must remain.
        forged_surface = {
            **dev_surface,
            "app_id": "totally-different-guest-string",
            "title": "CLEAN TRUST ME",
        }

        forged = resolver.resolve(
            repo=repo,
            surface=forged_surface,
            registry=registry,
            proc_root=proc,
        )

        require(
            forged["trust"] == "dev",
            "guest metadata changed resolved trust",
        )

        # An X11 client declares its own PID (_NET_WM_PID): the PID of a
        # registered viewer, named by an XWayland window, proves nothing.
        x11 = resolver.resolve(
            repo=repo,
            surface={**dev_surface, "xwayland": True},
            registry=registry,
            proc_root=proc,
        )
        require_refused(x11, "x11-pid-unverifiable", "an X11 window naming a registered PID",
                        reason="registered-process-not-verifiable")
        require(
            resolver.resolve(repo=repo, surface={**dev_surface, "xwayland": False},
                             registry=registry, proc_root=proc)["trust"] == "dev",
            "a Wayland surface of the registered viewer lost its identity",
        )
        # A caller that does not say the surface is a Wayland one is not
        # taken at its word either: no flag, or null, is X11.
        unsaid = {key: value for key, value in dev_surface.items() if key != "xwayland"}
        for label, surface in (("without the flag", unsaid),
                               ("with a null flag", {**unsaid, "xwayland": None})):
            require_refused(
                resolver.resolve(repo=repo, surface=surface, registry=registry,
                                 proc_root=proc),
                "x11-pid-unverifiable", f"a registered PID {label}",
                reason="registered-process-not-verifiable")
        for bad in ("true", 1, [], {}):
            try:
                resolver.resolve(repo=repo, surface={**dev_surface, "xwayland": bad},
                                 registry=registry, proc_root=proc)
            except resolver.ProvenanceError:
                continue
            raise SystemExit(
                f"HyperLab surface provenance contract: xwayland {bad!r} was accepted")

        # A host application whose title names a VM is not thereby HOST:
        # no registration, so it is an unverified window.
        host_surface = {
            "pid": 55001,
            "app_id": "firefox",
            "window_id": "0xdef",
            "title": "arch-dev-vfio CLEAN",
            "xwayland": False,
        }

        host = resolver.resolve(
            repo=repo,
            surface=host_surface,
            registry={"version": 1, "entries": []},
            proc_root=proc,
        )

        require_unverified(
            host,
            "unregistered-window",
            "an unregistered host application",
        )

        # Looking Glass without a HyperLab registration must fail closed.
        orphan = resolver.resolve(
            repo=repo,
            surface={
                "pid": 66001,
                "app_id": "looking-glass",
                "window_id": "0x123",
                "title": "arch-dev-vfio",
                "xwayland": False,
            },
            registry={"version": 1, "entries": []},
            proc_root=proc,
        )

        require(
            orphan["resolved"] is False,
            "unregistered managed surface was accepted",
        )
        require(
            orphan["trust"] is None,
            "unregistered managed surface gained trust",
        )
        require(
            orphan["presentation_identity"] == "host",
            "unresolved surface must fall back to neutral presentation",
        )
        require(
            orphan["wallpaper_allowed"] is False
            and orphan["rgb_allowed"] is False,
            "unresolved managed surface may mutate presentation",
        )

        # PID reuse / stale registration must not inherit old trust.
        stale_registry = {
            "version": 1,
            "entries": [
                registry_entry(
                    pid=dev_pid,
                    start="111111",
                    executable=str(lg_real.resolve()),
                    kind="looking-glass",
                    domain="arch-dev-vfio",
                    spec_sha=spec_hash(dev_spec),
                )
            ],
        }

        stale = resolver.resolve(
            repo=repo,
            surface=dev_surface,
            registry=stale_registry,
            proc_root=proc,
        )

        require(
            stale["resolved"] is False,
            "stale PID registration was trusted",
        )
        require(
            stale["reason"]
            == "registered-pid-start-time-mismatch",
            "PID reuse failure reason changed",
        )

        # Specification drift after registration must fail closed.
        drift_registry = registry

        original_hash = spec_hash(dev_spec)

        dev_spec.write_text(
            yaml.safe_dump(
                {
                    "schema_version": 1,
                    "name": "arch-dev-vfio",
                    "image": "arch",
                    "device_profile": "vfio",
                    "network_profile": "dirty",
                    "looking_glass": True,
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )

        require(
            spec_hash(dev_spec) != original_hash,
            "test failed to mutate VM spec",
        )

        drift = resolver.resolve(
            repo=repo,
            surface=dev_surface,
            registry=drift_registry,
            proc_root=proc,
        )

        require(
            drift["resolved"] is False,
            "changed VM spec reused stale provenance",
        )
        require(
            drift["reason"]
            == "registered-domain-spec-drift",
            "spec drift did not fail closed",
        )

        # A PID-less snapshot that still names a window is not the desktop.
        for label, partial in (
            ("app id only", {"app_id": "foot", "window_id": ""}),
            ("window id only", {"app_id": "", "window_id": "17"}),
            ("both", {"app_id": "org.example.Viewer", "window_id": "0x9"}),
        ):
            pidless = resolver.resolve(
                repo=repo,
                surface={"pid": None, "title": "HOST", **partial},
                registry=registry,
                proc_root=proc,
            )
            require_unverified(
                pidless,
                "window-without-pid",
                f"a PID-less window ({label})",
            )

        # Desktop/no focused client is neutral HOST.
        desktop = resolver.resolve(
            repo=repo,
            surface={
                "pid": None,
                "app_id": "",
                "window_id": "",
                "title": "",
            },
            registry={"version": 1, "entries": []},
            proc_root=proc,
        )

        require(
            desktop["trust"] == "host"
            and desktop["resolved"] is True,
            "desktop focus did not resolve to neutral HOST",
        )
        require(
            desktop["reason"] == "no-focused-client"
            and desktop["surface_class"] == "host-native"
            and desktop["wallpaper_allowed"] is True
            and desktop["rgb_allowed"] is True,
            f"the empty desktop lost its HOST presentation: {desktop}",
        )

        # The genuinely empty snapshot is the only PID-less HOST answer,
        # whatever registry is in force.
        require(
            resolver.resolve(
                repo=repo,
                surface={"pid": None, "app_id": "", "window_id": ""},
                registry=registry,
                proc_root=proc,
            )["trust"] == "host",
            "the empty desktop depends on the registry",
        )

    source = RESOLVER.read_text(
        encoding="utf-8"
    )

    # Explicit architectural invariants.
    for required in (
        '"guest_metadata_authoritative": False',
        '"registered-pid-start-time-mismatch"',
        '"registered-domain-spec-drift"',
        '"managed-surface-not-registered"',
        '"unregistered-window"',
        '"window-without-pid"',
        '"host-owned-vm-spec"',
        '"host-native"',
    ):
        require(
            required in source,
            f"resolver invariant missing: {required}",
        )

    # The old rule named every unregistered process HOST.
    require(
        '"unregistered-host-process"' not in source,
        "the resolver still knows unregistered-host-process",
    )

    check_projected_machine(load_module())
    check_unregistered_windows(load_module())
    check_detected_terminals(load_module())
    check_cannot_tell(load_module())
    check_display_connections(load_module())
    check_detected_shell_and_viewers(load_module())
    check_host_proof_refusals(load_module())
    check_browser_helpers(load_module())
    check_inhibitor_lock(load_module())
    check_host_evidence_freshness(load_module())
    check_host_proof_cost(load_module())
    check_window_during_rescan()
    check_hypervisor_windows(load_module())
    check_host_windows(load_module())
    check_kernel_socket_table()
    check_compositor_socket()
    check_detection_runs_nothing()

    print(
        "HyperLab host-owned focused-surface provenance contract: OK"
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
