#!/usr/bin/env python3
"""A real kernel drops what a NAT Machine sends to the home network.

`lab_isolation_home_network_contract.py` judges the rendered rules with a
Python model. This contract loads the same render into the kernel and sends
packets through it, in throwaway network namespaces that need no root:

    guest-dirty 10.10.2.50 -- virbr-dirty  \\
                                             "host" -- wan0 -- world
    guest-lab   10.10.9.50 -- virbr-hl-lab /

"world" holds 192.168.1.1, the home router, and 198.51.100.7, a public
address.

  1. dirty reaches the public address; the home router times out, and the
     chain's own counter saw the packets;
  2. dirty reaches DNS on its own gateway, not the host's uplink address;
  3. a service of dirty published with a DNAT answers the home network;
  4. the nested lab host's network still reaches the home router;
  5. a reload forgets an address that the file no longer lists;
  6. NOT RUN is only for a computer that cannot make the namespaces, never
     for a ruleset that does not load, and never for root.

Everything that needs the kernel runs again from this file, under `unshare
--user --map-root-user --net`. Those modes refuse to start anywhere else, so
they never touch the host's interfaces or tables.
"""

from __future__ import annotations

import json
import os
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "Lab isolation kernel contract"
TOOLS = ("unshare", "nsenter", "ip", "nft")
NAMESPACE = ("unshare", "--user", "--map-root-user", "--net", "--")
REFUSED = 3  # exit status of --probe when the kernel refuses a step

DROP_WAIT = 1.5  # seconds, where a drop is expected
ANSWER_WAIT = 20  # seconds, where an answer is expected: the lab can be slow
INSIDE_WAIT = 100
LIFETIME = 120  # no child outlives this, even if this process is killed

DIRTY, DIRTY_GATEWAY, DIRTY_GUEST = "virbr-dirty", "10.10.2.1", "10.10.2.50"
LAB, LAB_GATEWAY, LAB_GUEST = "virbr-hl-lab", "10.10.9.1", "10.10.9.50"
UPLINK, ROUTER, PUBLIC = "192.168.1.20", "192.168.1.1", "198.51.100.7"
PUBLIC_RANGE = "198.51.100.0/24"

TEST_NAT = f"""
table ip hl_test_nat {{
    chain prerouting {{
        type nat hook prerouting priority dstnat; policy accept;
        iifname "wan0" tcp dport 8096 dnat to {DIRTY_GUEST}:8096
    }}
}}
"""

# What the harness needs from the kernel, and nothing of the product.
PROBE_RULES = """
table inet hl_probe {
    set some_v4 {
        type ipv4_addr; flags interval;
        elements = { 203.0.113.0/24, 192.0.2.1 }
    }
    chain forward {
        type filter hook forward priority -10; policy accept;
        iifname "probe-br" ct state established,related accept
        iifname "probe-br" ip daddr @some_v4 counter drop
    }
}
table ip hl_probe_nat {
    chain prerouting {
        type nat hook prerouting priority dstnat; policy accept;
        iifname "probe-br" tcp dport 8096 dnat to 192.0.2.2:8096
    }
}
"""


class StepError(Exception):
    """A command of the harness failed."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


# --- inside the throwaway namespace ----------------------------------------

def run(*argv: str, stdin: str = "") -> str:
    require(argv[0] in TOOLS, f"the harness does not use {argv[0]}")
    try:
        result = subprocess.run(argv, input=stdin, capture_output=True, text=True,
                                timeout=ANSWER_WAIT, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise StepError(f"{' '.join(argv)}: {error}") from error
    if result.returncode:
        said = result.stderr.strip().splitlines() or [f"exit {result.returncode}"]
        raise StepError(f"{' '.join(argv)}: {said[0]}")
    return result.stdout


def throwaway(uid_map: str) -> bool:
    """Only a user namespace made by --map-root-user maps root and nobody else."""
    fields = uid_map.split()
    return len(fields) == 3 and fields[0] == "0" and fields[2] == "1"


def refuse_the_host() -> None:
    require(throwaway(Path("/proc/self/uid_map").read_text()),
            "this mode runs only in the namespace the contract makes for it")


def enable_forwarding() -> None:
    try:
        Path("/proc/sys/net/ipv4/ip_forward").write_text("1\n")
    except OSError as error:
        raise StepError(f"net.ipv4.ip_forward: {error}") from error


class Children:
    """The namespaces and listeners of one run, killed when it ends."""

    def __init__(self) -> None:
        self.started: list[subprocess.Popen[str]] = []

    def __enter__(self) -> Children:
        return self

    def __exit__(self, *_: object) -> None:
        for child in self.started:
            child.kill()
        for child in self.started:
            child.communicate()

    def start(self, *argv: str) -> subprocess.Popen[str]:
        child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True)
        self.started.append(child)
        return child

    def namespace(self) -> str:
        """The PID that holds a new network namespace."""
        own = os.readlink("/proc/self/ns/net")
        child = self.start("unshare", "--net", "sleep", str(LIFETIME))
        deadline = time.monotonic() + ANSWER_WAIT
        while time.monotonic() < deadline:
            if child.poll() is not None:
                raise StepError(f"unshare --net: {child.communicate()[0].strip()}")
            if os.readlink(f"/proc/{child.pid}/ns/net") != own:
                return str(child.pid)
            time.sleep(0.01)
        raise StepError("unshare --net: no new namespace appeared")

    def listen(self, where: tuple[str, ...], protocol: str, address: str, port: int,
               word: str) -> None:
        child = self.start(*where, sys.executable, __file__, "--listen", protocol, address,
                           str(port), word)
        require(bool(select.select([child.stdout], [], [], ANSWER_WAIT)[0]),
                f"the listener on {address}:{port} never said it was ready")
        line = child.stdout.readline()
        if line != "listening\n":
            child.kill()
            raise StepError(f"listener on {address}:{port}: {line}{child.communicate()[0]}")


def inside_of(pid: str) -> tuple[str, ...]:
    return ("nsenter", "-t", pid, "-n", "--")


def bridge(name: str, address: str) -> None:
    run("ip", "link", "add", "name", name, "type", "bridge")
    run("ip", "address", "add", address, "dev", name)
    run("ip", "link", "set", name, "up")


def cable(near: str, pid: str, address: str) -> None:
    """A veth pair from `near` here to eth0, with an address, in that namespace."""
    run("ip", "link", "add", "name", near, "type", "veth", "peer", "name", "eth0", "netns", pid)
    run("ip", "link", "set", near, "up")
    run(*inside_of(pid), "ip", "link", "set", "lo", "up")
    run(*inside_of(pid), "ip", "address", "add", address, "dev", "eth0")
    run(*inside_of(pid), "ip", "link", "set", "eth0", "up")


def guest(pid: str, tap: str, on: str, address: str, gateway: str) -> None:
    cable(tap, pid, f"{address}/24")
    run("ip", "link", "set", tap, "master", on)
    run(*inside_of(pid), "ip", "route", "add", "default", "via", gateway)


def probe() -> int:
    """Every kernel feature the harness uses, with none of the product's rules."""
    refuse_the_host()
    try:
        with Children() as children:
            pid = children.namespace()
            enable_forwarding()
            bridge("probe-br", "192.0.2.1/24")
            guest(pid, "probe-tap", "probe-br", "192.0.2.2", "192.0.2.1")
            run("nft", "-f", "-", stdin=PROBE_RULES)
            json.loads(run("nft", "-j", "list", "ruleset"))
    except StepError as error:
        print(error)
        return REFUSED
    return 0


def listen(protocol: str, address: str, port: str, word: str) -> int:
    """Answer every connection with a word, or every datagram with itself."""
    signal.alarm(LIFETIME)
    kind = socket.SOCK_STREAM if protocol == "tcp" else socket.SOCK_DGRAM
    with socket.socket(socket.AF_INET, kind) as server:
        server.bind((address, int(port)))
        if protocol == "tcp":
            server.listen()
        print("listening", flush=True)
        while True:
            if protocol == "tcp":
                client, _ = server.accept()
                with client:
                    client.sendall(word.encode())
            else:
                data, sender = server.recvfrom(512)
                server.sendto(data, sender)


def connect(protocol: str, address: str, port: str, seconds: str) -> int:
    """Print what happened: `connected` and the answer, `timeout` or `refused`."""
    kind = socket.SOCK_STREAM if protocol == "tcp" else socket.SOCK_DGRAM
    with socket.socket(socket.AF_INET, kind) as client:
        client.settimeout(float(seconds))
        reached = "connected, then " if protocol == "tcp" else ""
        try:
            client.connect((address, int(port)))
        except TimeoutError:
            print("timeout")
            return 0
        except ConnectionRefusedError:
            print("refused")
            return 0
        except OSError as error:
            print(error)
            return 0
        try:
            if protocol == "udp":
                client.sendall(b"echo")
            print(f"connected {client.recv(64).decode()}")
        except TimeoutError:
            print(f"{reached}timeout")
        except ConnectionRefusedError:
            print(f"{reached}refused")
        except OSError as error:
            print(f"{reached}{error}")
    return 0


def ask(where: tuple[str, ...], protocol: str, address: str, port: int, seconds: float) -> str:
    result = subprocess.run(
        [*where, sys.executable, __file__, "--connect", protocol, address, str(port), str(seconds)],
        capture_output=True, text=True, timeout=2 * ANSWER_WAIT + 5, check=False)
    require(result.returncode == 0, f"the client for {address}:{port} failed: {result.stderr}")
    return result.stdout.strip()


def answers(where: tuple[str, ...], address: str, port: int, word: str, claim: str,
            protocol: str = "tcp") -> None:
    got = ask(where, protocol, address, port, ANSWER_WAIT)
    require(got == f"connected {word}", f"{claim}: {address}:{port} gave {got!r}")


def dropped(where: tuple[str, ...], address: str, port: int, chain: str, to: str | None,
            claim: str) -> int:
    """The connection times out, and it is this chain's rule for dirty that drops it."""
    before = drop_counter(chain, to)
    got = ask(where, "tcp", address, port, DROP_WAIT)
    require(got == "timeout", f"{claim}: {address}:{port} gave {got!r}")
    packets = drop_counter(chain, to) - before
    require(packets > 0, f"{claim}: {address}:{port} timed out, but the drop in the {chain} "
                         "chain counted no packet")
    return packets


def drop_counter(chain: str, to: str | None) -> int:
    """Packets counted by dirty's drop in this chain, with this IPv4 set or with none."""
    listed = json.loads(run("nft", "-j", "list", "chain", "inet", "lab_isolation", chain))
    found = []
    for rule in (item["rule"] for item in listed["nftables"] if "rule" in item):
        matches = [part["match"] for part in rule["expr"] if "match" in part]
        wanted = [{"op": "==", "left": {"meta": {"key": "iifname"}}, "right": DIRTY}]
        if to is not None:
            wanted.append({"op": "==", "left": {"payload": {"protocol": "ip", "field": "daddr"}},
                           "right": f"@{to}"})
        if matches == wanted and "drop" in rule["expr"][-1]:
            found += [part["counter"]["packets"] for part in rule["expr"] if "counter" in part]
    require(len(found) == 1, f"the {chain} chain does not have exactly one counted drop for {DIRTY}")
    return found[0]


def set_elements(name: str) -> list[str]:
    listed = json.loads(run("nft", "-j", "list", "set", "inet", "lab_isolation", name))
    [found] = [item["set"] for item in listed["nftables"] if "set" in item]
    return sorted(element if isinstance(element, str)
                  else f"{element['prefix']['addr']}/{element['prefix']['len']}"
                  for element in found.get("elem", []))


def load(ruleset: str, which: str) -> None:
    try:
        run("nft", "-f", "-", stdin=ruleset)
    except StepError as error:
        raise AssertionError(f"{which} does not load: {error}") from error


def inside(ruleset: str, wider: str, nonpublic_v4: list[str]) -> str:
    """Contracts 1 to 5, on this namespace's own kernel tables."""
    refuse_the_host()
    # Twice, as a reload does on a host that already has the table.
    load(ruleset, "the rendered ruleset")
    load(ruleset, "the rendered ruleset, a second time,")
    load(TEST_NAT, "the test's own NAT")

    with Children() as children:
        dirty_pid, lab_pid, world_pid = (children.namespace() for _ in range(3))
        dirty, lab, world = map(inside_of, (dirty_pid, lab_pid, world_pid))
        enable_forwarding()
        run("ip", "link", "set", "lo", "up")
        bridge(DIRTY, f"{DIRTY_GATEWAY}/24")
        bridge(LAB, f"{LAB_GATEWAY}/24")
        guest(dirty_pid, "tap-dirty", DIRTY, DIRTY_GUEST, DIRTY_GATEWAY)
        guest(lab_pid, "tap-lab", LAB, LAB_GUEST, LAB_GATEWAY)
        cable("wan0", world_pid, f"{ROUTER}/24")
        run("ip", "address", "add", f"{UPLINK}/24", "dev", "wan0")
        run("ip", "route", "add", "default", "via", ROUTER)
        run(*world, "ip", "address", "add", f"{PUBLIC}/32", "dev", "lo")
        run(*world, "ip", "route", "add", "10.10.0.0/16", "via", UPLINK)

        children.listen(world, "tcp", ROUTER, 8080, "router")
        children.listen(world, "tcp", PUBLIC, 8080, "public")
        children.listen((), "tcp", UPLINK, 8080, "uplink")
        children.listen((), "udp", DIRTY_GATEWAY, 53, "-")
        children.listen(dirty, "tcp", DIRTY_GUEST, 8096, "published")

        answers(dirty, PUBLIC, 8080, "public", "dirty does not reach the internet")
        home = dropped(dirty, ROUTER, 8080, "home_network", "nonpublic_v4",
                       "dirty is not kept off the home network")

        answers(dirty, DIRTY_GATEWAY, 53, "echo", "dirty lost its own gateway's DNS", "udp")
        # The home network reaches this listener, so dirty's timeout is the rule's.
        answers(world, UPLINK, 8080, "uplink", "the host's uplink listener is not reachable")
        host = dropped(dirty, UPLINK, 8080, "input", None,
                       "dirty is not kept off the host's uplink address")

        answers(world, UPLINK, 8096, "published", "a published service does not answer")
        answers(lab, ROUTER, 8080, "router", "the nested lab's network changed")

        load(wider, f"the copy with {PUBLIC_RANGE}")
        dropped(dirty, PUBLIC, 8080, "home_network", "nonpublic_v4",
                f"the copy with {PUBLIC_RANGE} does not drop it")
        load(ruleset, "the rendered ruleset, after the copy,")
        answers(dirty, PUBLIC, 8080, "public", "a reload kept an address the file does not list")
        elements = set_elements("nonpublic_v4")
        require(elements == sorted(nonpublic_v4),
                f"nonpublic_v4 differs from the reviewed ranges after a reload: {elements}")

    return (f"dirty to the internet connected, to the home router timeout ({home} packets "
            f"dropped), to its own DNS answered, to the host's uplink timeout ({host} packets "
            "dropped); published service answered; nested lab to the home router connected; "
            f"reload left {len(elements)} ranges")


# --- outside it ------------------------------------------------------------

def rerun(mode: str, path: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    """This file again, in a throwaway namespace.

    It runs a private copy. Root in a user namespace has no rights over
    another user's files, and in the lab root checks a checkout in a home
    directory that only its user may enter.
    """
    with tempfile.TemporaryDirectory(prefix="hl-kernel-contract-") as directory:
        copy = shutil.copy(__file__, directory)
        return subprocess.run([*NAMESPACE, sys.executable, copy, mode], input=stdin, cwd=directory,
                              env={**os.environ, "PATH": path}, capture_output=True, text=True,
                              timeout=INSIDE_WAIT, check=False)


def last_line(result: subprocess.CompletedProcess[str]) -> str:
    lines = (result.stderr.strip() or result.stdout.strip()).splitlines()
    return lines[-1].removeprefix(f"{NAME}: FAIL - ") if lines else f"exit {result.returncode}"


def why_not(path: str) -> str | None:
    """Why this computer cannot run the harness, or None when it can."""
    missing = [tool for tool in TOOLS if shutil.which(tool, path=path) is None]
    if missing:
        return f"missing {', '.join(missing)}"
    empty = subprocess.run([*NAMESPACE, sys.executable, "-c", ""], env={**os.environ, "PATH": path},
                           cwd="/", capture_output=True, text=True, timeout=INSIDE_WAIT, check=False)
    if empty.returncode:
        return f"no user and network namespace: {last_line(empty)}"
    result = rerun("--probe", path)
    if result.returncode == REFUSED:
        return f"the fixed probe was refused: {last_line(result)}"
    require(result.returncode == 0, f"the fixed probe broke: {last_line(result)}")
    return None


def verdict(uid: int, path: str, ruleset: str, wider: str, nonpublic_v4: list[str]) -> str:
    reason = why_not(path)
    if reason is not None:
        require(uid != 0, f"root can always run this contract, and it did not run: {reason}")
        return f"NOT RUN - {reason}"
    result = rerun("--inside", path, json.dumps(
        {"ruleset": ruleset, "wider": wider, "nonpublic_v4": nonpublic_v4}))
    require(result.returncode == 0, last_line(result))
    return f"OK - {result.stdout.strip()}"


def red(message: str, *arguments: object) -> None:
    """verdict() refuses these arguments, and says this."""
    try:
        said = verdict(*arguments)
    except AssertionError as error:
        require(message in str(error), f"red for another reason than {message!r}: {error}")
        return
    raise AssertionError(f"not red ({message}): {said}")


def not_run_is_only_for_a_missing_kernel(path: str, able: bool, rules: tuple) -> None:
    """Contract 6, with a faked user and faked tools."""
    ruleset, wider, elements = rules
    with tempfile.TemporaryDirectory(prefix="hl-kernel-contract-") as directory:
        bare, refusing = Path(directory, "bare"), Path(directory, "refusing")
        bare.mkdir()
        refusing.mkdir()
        cases = [(str(bare), "NOT RUN - missing unshare, nsenter, ip, nft")]
        for tool in TOOLS:
            fake = refusing / tool
            fake.write_text("#!/bin/sh\necho 'Operation not permitted' >&2\nexit 1\n")
            fake.chmod(0o755)
        cases.append((str(refusing), "NOT RUN - no user and network namespace: "
                                     "Operation not permitted"))
        if able:
            # Only nft refuses, inside a namespace that works.
            only_nft = Path(directory, "nft-refuses")
            only_nft.mkdir()
            shutil.copy(refusing / "nft", only_nft)
            cases.append((f"{only_nft}{os.pathsep}{path}",
                          "NOT RUN - the fixed probe was refused: nft -f -: Operation not permitted"))
        for faked, line in cases:
            said = verdict(1000, faked, ruleset, wider, elements)
            require(said == line, f"expected {line!r}, not {said!r}")
            red("root can always run this contract", 0, faked, ruleset, wider, elements)

    if able:
        start, chain = ruleset.split("    chain home_network {\n")
        require("counter drop" in chain, "home_network has no counted drop to misspell")
        broken = f"{start}    chain home_network {{\n{chain.replace('counter drop', 'counter dorp', 1)}"
        for uid in (1000, 0):
            red("the rendered ruleset does not load", uid, path, broken, wider, elements)


def rendered() -> tuple[str, str, list[str]]:
    """The shipped rules, a copy that also drops the public range, and the reviewed set."""
    # Imported here: the copy in the namespace has no repository around it.
    import yaml
    from lab_isolation_home_network_contract import SETS, render

    networks = yaml.safe_load((ROOT / "group_vars/all/networks.yml").read_text())
    domains, lab_nets = networks["network_domains"], networks["lab_host_networks"]
    declared = {(net["bridge"], net["gateway"], net["forward"]) for net in domains + lab_nets}
    for used in ((DIRTY, DIRTY_GATEWAY, "nat"), (LAB, LAB_GATEWAY, "nat")):
        require(used in declared, f"networks.yml does not declare the network this test uses: {used}")
    ruleset = render(domains, lab_nets)
    opening = "    set nonpublic_v4 {\n        type ipv4_addr; flags interval;\n        elements = { "
    require(ruleset.count(opening) == 1, "nonpublic_v4 is not where the wider copy adds a range")
    return ruleset, ruleset.replace(opening, f"{opening}{PUBLIC_RANGE}, "), sorted(
        SETS["nonpublic_v4"][1])


def main() -> int:
    require(throwaway("         0       1000          1\n"), "the throwaway namespace is refused")
    require(not throwaway("         0          0 4294967295\n"), "the host passes for a namespace")
    path = os.environ.get("PATH", os.defpath)
    rules = rendered()
    said = verdict(os.getuid(), path, *rules)
    not_run_is_only_for_a_missing_kernel(path, said.startswith("OK"), rules)
    print(f"{NAME}: {said}")
    return 0


if __name__ == "__main__":
    mode, arguments = (sys.argv[1], sys.argv[2:]) if len(sys.argv) > 1 else ("", [])
    try:
        if mode == "--probe":
            sys.exit(probe())
        if mode == "--inside":
            print(inside(**json.load(sys.stdin)))
        elif mode == "--listen":
            sys.exit(listen(*arguments))
        elif mode == "--connect":
            sys.exit(connect(*arguments))
        else:
            sys.exit(main())
    except (AssertionError, StepError) as failure:
        sys.exit(f"{NAME}: FAIL - {failure}")
