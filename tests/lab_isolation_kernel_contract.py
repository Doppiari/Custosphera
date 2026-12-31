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
--user --map-root-user --net`. Each of those modes is told which network the
contract started from, and refuses to act in it.
"""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
NAME = "Lab isolation kernel contract"
TOOLS = ("unshare", "nsenter", "ip", "nft")
NAMESPACE = ("unshare", "--user", "--map-root-user", "--net", "--")
GUARD = "this mode runs only in the namespace the contract makes for it"
REFUSED = 3  # exit status of --probe when the kernel refuses a step
DENIED = (errno.EACCES, errno.EPERM, errno.EROFS)

DROP_WAIT = 1.5  # seconds, where a drop is expected
ANSWER_WAIT = 20  # seconds, where an answer is expected: the lab can be slow
INSIDE_WAIT = 100
LIFETIME = 120  # no child outlives this, even if this process is killed

DIRTY, DIRTY_GATEWAY, DIRTY_GUEST = "virbr-dirty", "10.10.2.1", "10.10.2.50"
LAB, LAB_GATEWAY, LAB_GUEST = "virbr-hl-lab", "10.10.9.1", "10.10.9.50"
UPLINK, ROUTER, PUBLIC = "192.168.1.20", "192.168.1.1", "198.51.100.7"
PUBLIC_RANGE = "198.51.100.0/24"

# Every connection of the run and what it must give. The run is complete only
# with all of them, and with a counted drop for each timeout.
EXPECTED = {
    "dirty to the internet": "connected public",
    "dirty to the home router": "timeout",
    "dirty to its gateway's DNS": "connected echo",
    "home network to the host's uplink": "connected uplink",
    "dirty to the host's uplink": "timeout",
    "home network to a published service": "connected published",
    "nested lab to the home router": "connected router",
    "dirty to the copy's extra range": "timeout",
    "dirty to the internet after a reload": "connected public",
}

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


class Refused(Exception):
    """This computer does not allow a step. Before the run it means NOT RUN."""


class Place(NamedTuple):
    """A network namespace: the command that enters it, and its identity."""

    enter: tuple[str, ...]
    network: str


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


@contextlib.contextmanager
def refusals(step: str) -> Iterator[None]:
    """A denied permission is a refusal. Any other system error is a failure."""
    try:
        yield
    except OSError as error:
        if error.errno in DENIED:
            raise Refused(f"{step}: {error.strerror}") from error
        raise AssertionError(f"{step}: {error}") from error


def call(argv: list[str], label: str, stdin: str = "", timeout: float = ANSWER_WAIT,
         cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run a command to its own end. One that crashes or hangs did not refuse anything."""
    with refusals(label):
        try:
            result = subprocess.run(argv, input=stdin, cwd=cwd, capture_output=True, text=True,
                                    timeout=timeout, check=False)
        except subprocess.TimeoutExpired as error:
            raise AssertionError(f"{label}: no end after {timeout} seconds") from error
    require(result.returncode >= 0, f"{label}: killed by signal {-result.returncode}")
    return result


def network(pid: str = "self") -> str:
    with refusals(f"the network namespace of {pid}"):
        return os.readlink(f"/proc/{pid}/ns/net")


def user_map() -> str:
    with refusals("/proc/self/uid_map"):
        return Path("/proc/self/uid_map").read_text()


# --- inside the throwaway namespace ----------------------------------------

def refuse_the_host(host: str, intended: str) -> None:
    """Pass only in a network that is not the host's, and is the intended one if named.

    The user map alone would not do: it says who runs, not on which network.
    """
    users, current = user_map().split(), network()
    require(len(users) == 3 and users[0] == "0" and users[2] == "1"
            and re.fullmatch(r"net:\[\d+\]", host) is not None
            and current != host and intended in ("", current), GUARD)


def run(*argv: str, stdin: str = "") -> str:
    require(argv[0] in TOOLS, f"the harness does not use {argv[0]}")
    result = call(list(argv), " ".join(argv), stdin)
    if result.returncode:
        said = result.stderr.strip().splitlines() or [f"exit {result.returncode}"]
        raise Refused(f"{' '.join(argv)}: {said[0]}")
    return result.stdout


def enable_forwarding() -> None:
    with refusals("net.ipv4.ip_forward"):
        Path("/proc/sys/net/ipv4/ip_forward").write_text("1\n")


class Children:
    """The namespaces and listeners of one run, killed when it ends."""

    def __init__(self, host: str) -> None:
        self.host = host
        self.started: list[subprocess.Popen[str]] = []

    def __enter__(self) -> Children:
        return self

    def __exit__(self, *_: object) -> None:
        for child in self.started:
            child.kill()
        for child in self.started:
            child.communicate()

    def start(self, *argv: str) -> subprocess.Popen[str]:
        with refusals(" ".join(argv)):
            child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True)
        self.started.append(child)
        return child

    def namespace(self) -> Place:
        """A new network namespace, held by a sleeping child."""
        own = network()
        child = self.start("unshare", "--net", "sleep", str(LIFETIME))
        deadline = time.monotonic() + ANSWER_WAIT
        while time.monotonic() < deadline:
            status = child.poll()
            if status is not None:
                require(status >= 0, f"unshare --net: killed by signal {-status}")
                raise Refused(f"unshare --net: {child.communicate()[0].strip()}")
            theirs = network(str(child.pid))
            if theirs != own:
                return Place(("nsenter", "-t", str(child.pid), "-n", "--"), theirs)
            time.sleep(0.01)
        raise AssertionError("unshare --net: no new namespace appeared")

    def listen(self, place: Place, protocol: str, address: str, port: int, word: str) -> None:
        child = self.start(*place.enter, sys.executable, __file__, "--listen", self.host,
                           place.network, protocol, address, str(port), word)
        require(bool(select.select([child.stdout], [], [], ANSWER_WAIT)[0]),
                f"the listener on {address}:{port} never said it was ready")
        line = child.stdout.readline()
        if line != "listening\n":
            child.kill()
            raise AssertionError(f"listener on {address}:{port}: {line}{child.communicate()[0]}")


def bridge(name: str, address: str) -> None:
    run("ip", "link", "add", "name", name, "type", "bridge")
    run("ip", "address", "add", address, "dev", name)
    run("ip", "link", "set", name, "up")


def cable(near: str, place: Place, address: str) -> None:
    """A veth pair from `near` here to eth0, with an address, in that namespace."""
    pid = place.enter[2]
    run("ip", "link", "add", "name", near, "type", "veth", "peer", "name", "eth0", "netns", pid)
    run("ip", "link", "set", near, "up")
    run(*place.enter, "ip", "link", "set", "lo", "up")
    run(*place.enter, "ip", "address", "add", address, "dev", "eth0")
    run(*place.enter, "ip", "link", "set", "eth0", "up")


def guest(place: Place, tap: str, on: str, address: str, gateway: str) -> None:
    cable(tap, place, f"{address}/24")
    run("ip", "link", "set", tap, "master", on)
    run(*place.enter, "ip", "route", "add", "default", "via", gateway)


def probe(host: str) -> None:
    """Every kernel feature the harness uses, with none of the product's rules."""
    with Children(host) as children:
        place = children.namespace()
        enable_forwarding()
        bridge("probe-br", "192.0.2.1/24")
        guest(place, "probe-tap", "probe-br", "192.0.2.2", "192.0.2.1")
        run("nft", "-f", "-", stdin=PROBE_RULES)
        json.loads(run("nft", "-j", "list", "ruleset"))


def listen(protocol: str, address: str, port: str, word: str) -> None:
    """Answer every connection with a word, or every datagram with itself."""
    kind = socket.SOCK_STREAM if protocol == "tcp" else socket.SOCK_DGRAM
    with socket.socket(socket.AF_INET, kind) as server:
        server.bind((address, int(port)))
        if protocol == "tcp":
            server.listen()
        signal.alarm(LIFETIME)
        print("listening", flush=True)
        while True:
            if protocol == "tcp":
                client, _ = server.accept()
                with client:
                    client.sendall(word.encode())
            else:
                data, sender = server.recvfrom(512)
                server.sendto(data, sender)


def connect(protocol: str, address: str, port: str, seconds: str) -> str:
    """What happened: `connected` and the answer, `timeout`, `refused` or the error."""
    kind = socket.SOCK_STREAM if protocol == "tcp" else socket.SOCK_DGRAM
    reached = ""
    with socket.socket(socket.AF_INET, kind) as client:
        client.settimeout(float(seconds))
        try:
            client.connect((address, int(port)))
            if protocol == "tcp":
                reached = "connected, then "
            else:
                client.sendall(b"echo")
            return f"connected {client.recv(64).decode()}"
        except TimeoutError:
            return f"{reached}timeout"
        except ConnectionRefusedError:
            return f"{reached}refused"
        except OSError as error:
            return f"{reached}{error}"


class Evidence:
    """What the packets did, kept for the side that decides."""

    def __init__(self, host: str) -> None:
        self.host = host
        self.answers: dict[str, str] = {}
        self.drops: dict[str, int] = {}

    def ask(self, name: str, place: Place, address: str, port: int,
            protocol: str = "tcp") -> None:
        expected = EXPECTED[name]
        seconds = DROP_WAIT if expected == "timeout" else ANSWER_WAIT
        result = call([*place.enter, sys.executable, __file__, "--connect", self.host,
                       place.network, protocol, address, str(port), str(seconds)],
                      name, timeout=2 * ANSWER_WAIT + 5)
        require(result.returncode == 0, f"{name}: the client failed: {last_line(result)}")
        got = result.stdout.strip()
        require(got == expected, f"{name}: {address}:{port} gave {got!r}, not {expected!r}")
        self.answers[name] = got

    def dropped(self, name: str, place: Place, address: str, chain: str, to: str | None) -> None:
        """The connection times out, and it is this chain's rule for dirty that drops it."""
        before = drop_counter(chain, to)
        self.ask(name, place, address, 8080)
        packets = drop_counter(chain, to) - before
        require(packets > 0, f"{name}: {address}:8080 timed out, but the drop in the {chain} "
                             "chain counted no packet")
        self.drops[name] = packets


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
    except Refused as error:
        raise AssertionError(f"{which} does not load: {error}") from error


def inside(host: str, ruleset: str, wider: str) -> dict:
    """Contracts 1 to 5, on this namespace's own kernel tables."""
    # Twice, as a reload does on a host that already has the table.
    load(ruleset, "the rendered ruleset")
    load(ruleset, "the rendered ruleset, a second time,")
    load(TEST_NAT, "the test's own NAT")

    seen, here = Evidence(host), Place((), network())
    with Children(host) as children:
        dirty, lab, world = (children.namespace() for _ in range(3))
        enable_forwarding()
        run("ip", "link", "set", "lo", "up")
        bridge(DIRTY, f"{DIRTY_GATEWAY}/24")
        bridge(LAB, f"{LAB_GATEWAY}/24")
        guest(dirty, "tap-dirty", DIRTY, DIRTY_GUEST, DIRTY_GATEWAY)
        guest(lab, "tap-lab", LAB, LAB_GUEST, LAB_GATEWAY)
        cable("wan0", world, f"{ROUTER}/24")
        run("ip", "address", "add", f"{UPLINK}/24", "dev", "wan0")
        run("ip", "route", "add", "default", "via", ROUTER)
        run(*world.enter, "ip", "address", "add", f"{PUBLIC}/32", "dev", "lo")
        run(*world.enter, "ip", "route", "add", "10.10.0.0/16", "via", UPLINK)

        children.listen(world, "tcp", ROUTER, 8080, "router")
        children.listen(world, "tcp", PUBLIC, 8080, "public")
        children.listen(here, "tcp", UPLINK, 8080, "uplink")
        children.listen(here, "udp", DIRTY_GATEWAY, 53, "-")
        children.listen(dirty, "tcp", DIRTY_GUEST, 8096, "published")

        seen.ask("dirty to the internet", dirty, PUBLIC, 8080)
        seen.dropped("dirty to the home router", dirty, ROUTER, "home_network", "nonpublic_v4")
        seen.ask("dirty to its gateway's DNS", dirty, DIRTY_GATEWAY, 53, "udp")
        # The home network reaches this listener, so dirty's timeout is the rule's.
        seen.ask("home network to the host's uplink", world, UPLINK, 8080)
        seen.dropped("dirty to the host's uplink", dirty, UPLINK, "input", None)
        seen.ask("home network to a published service", world, UPLINK, 8096)
        seen.ask("nested lab to the home router", lab, ROUTER, 8080)

        load(wider, f"the copy with {PUBLIC_RANGE}")
        seen.dropped("dirty to the copy's extra range", dirty, PUBLIC, "home_network",
                     "nonpublic_v4")
        load(ruleset, "the rendered ruleset, after the copy,")
        seen.ask("dirty to the internet after a reload", dirty, PUBLIC, 8080)
        ranges = set_elements("nonpublic_v4")
    return {"answers": seen.answers, "drops": seen.drops, "ranges": ranges}


# --- outside it ------------------------------------------------------------

def rerun(mode: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    """This file again, in a throwaway namespace.

    It runs a private copy. Root in a user namespace has no rights over
    another user's files, and in the lab root checks a checkout in a home
    directory that only its user may enter.
    """
    with tempfile.TemporaryDirectory(prefix="hl-kernel-contract-") as directory:
        copy = shutil.copy(__file__, directory)
        return call([*NAMESPACE, sys.executable, copy, mode, network(), ""], f"the {mode} run",
                    stdin, INSIDE_WAIT, directory)


def last_line(result: subprocess.CompletedProcess[str]) -> str:
    lines = (result.stderr.strip() or result.stdout.strip()).splitlines()
    return lines[-1].removeprefix(f"{NAME}: FAIL - ") if lines else f"exit {result.returncode}"


def why_not() -> str | None:
    """Why this computer cannot run the harness, or None when it can."""
    missing = [tool for tool in TOOLS if shutil.which(tool) is None]
    if missing:
        return f"missing {', '.join(missing)}"
    try:
        empty = call([*NAMESPACE, sys.executable, "-c", ""], "unshare", cwd="/")
        if empty.returncode:
            return f"no user and network namespace: {last_line(empty)}"
        result = rerun("--probe")
    except Refused as error:
        return f"refused: {error}"
    if result.returncode == REFUSED:
        return f"the fixed probe was refused: {last_line(result)}"
    require(result.returncode == 0, f"the fixed probe broke: {last_line(result)}")
    return None


def complete(said: str, nonpublic_v4: list[str]) -> str:
    """The run's evidence in one line. A run that skipped a packet proves nothing."""
    try:
        found = json.loads(said)
        answers, drops, ranges = found["answers"], found["drops"], found["ranges"]
    except (ValueError, KeyError, TypeError) as error:
        raise AssertionError(f"the run gave no evidence: {said.strip()!r}") from error
    require(answers == EXPECTED, "the run did not prove: " + ", ".join(
        name for name in EXPECTED if answers.get(name) != EXPECTED[name]))
    timeouts = {name for name, answer in EXPECTED.items() if answer == "timeout"}
    require(set(drops) == timeouts and all(count > 0 for count in drops.values()),
            f"the run did not count a drop for each timeout: {drops}")
    require(ranges == nonpublic_v4,
            f"nonpublic_v4 differs from the reviewed ranges after a reload: {ranges}")
    parts = [f"{name}: {answer}" + (f" ({drops[name]} packets dropped)" if name in drops else "")
             for name, answer in answers.items()]
    return "; ".join([*parts, f"{len(ranges)} ranges after a reload"])


def verdict(uid: int, ruleset: str, wider: str, nonpublic_v4: list[str]) -> tuple[int, str]:
    """The exit status and the one line of a run by this user."""
    try:
        reason = why_not()
        if reason is not None:
            require(uid != 0, f"root can always run this contract, and it did not run: {reason}")
            return 0, f"{NAME}: NOT RUN - {reason}"
        result = rerun("--inside", json.dumps({"ruleset": ruleset, "wider": wider}))
        require(result.returncode == 0, last_line(result))
        return 0, f"{NAME}: OK - {complete(result.stdout, nonpublic_v4)}"
    except (AssertionError, Refused) as failure:
        return 1, f"{NAME}: FAIL - {failure}"


# --- the contract's own tests, on a computer in memory ----------------------

class Computer:
    """Answers for the kernel and the tools, so that no refusal needs a real one.

    `step` sees each command first: it returns an exit status with a message,
    raises, or returns None for success. The probe runs in this process, on
    these answers; the packet run gives `result`.
    """

    def __init__(self, step: Callable[[list[str]], tuple[int, str] | None] = lambda argv: None,
                 missing: tuple[str, ...] = (), inspect: OSError | None = None,
                 forwarding: OSError | None = None, result: str = "") -> None:
        self.step, self.missing, self.result = step, missing, result
        self.inspect, self.forwarding = inspect, forwarding
        self.inside = False

    def which(self, tool: str) -> str | None:
        return None if tool in self.missing else f"/usr/bin/{tool}"

    def run(self, argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        worker = argv[len(NAMESPACE) + 2:] if tuple(argv[:len(NAMESPACE)]) == NAMESPACE else []
        if worker[:1] == ["--inside"]:
            return subprocess.CompletedProcess(argv, 0, self.result, "")
        if worker[:1] == ["--probe"]:
            out, err = io.StringIO(), io.StringIO()
            self.inside = True
            try:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    status = entry(worker)
            finally:
                self.inside = False
            return subprocess.CompletedProcess(argv, status, out.getvalue(), err.getvalue())
        status, message = self.step(argv) or (0, "")
        return subprocess.CompletedProcess(argv, status, "{}", message)

    def start(self, argv: tuple[str, ...], **_: object) -> SimpleNamespace:
        self.step(list(argv))
        return SimpleNamespace(pid=7, poll=lambda: None, kill=lambda: None,
                               communicate=lambda: ("", None))

    def readlink(self, path: str) -> str:
        if path == "/proc/self/ns/net":
            return "net:[2]" if self.inside else "net:[1]"
        if self.inspect is not None:
            raise self.inspect
        return "net:[3]"

    def write(self, *_: object) -> int:
        if self.forwarding is not None:
            raise self.forwarding
        return 0

    @contextlib.contextmanager
    def running(self) -> Iterator[None]:
        with mock.patch.object(shutil, "which", self.which), \
                mock.patch.object(subprocess, "run", self.run), \
                mock.patch.object(subprocess, "Popen", self.start), \
                mock.patch.object(os, "readlink", self.readlink), \
                mock.patch.object(Path, "write_text", self.write), \
                mock.patch.dict(globals(), user_map=lambda: "0 1000 1\n"):
            yield


def denied(number: int = errno.EPERM) -> OSError:
    return OSError(number, os.strerror(number))


def on(tool: str, outcome: OSError | tuple[int, str]) -> Callable[[list[str]], tuple[int, str] | None]:
    """A step answer for the commands that start with this tool."""
    def step(argv: list[str]) -> tuple[int, str] | None:
        if argv[0] != tool:
            return None
        if isinstance(outcome, OSError):
            raise outcome
        return outcome
    return step


def not_run_is_only_for_a_refusal(rules: tuple) -> None:
    """Contract 6: a normal user gets NOT RUN and 0, root gets a failure."""
    no = "Operation not permitted"
    for computer, reason in (
            (Computer(missing=TOOLS), "missing unshare, nsenter, ip, nft"),
            (Computer(missing=("nft",)), "missing nft"),
            (Computer(on("unshare", (1, f"unshare: unshare failed: {no}"))),
             f"no user and network namespace: unshare: unshare failed: {no}"),
            (Computer(on("unshare", denied())), f"refused: unshare: {no}"),
            (Computer(on("ip", denied())),
             f"the fixed probe was refused: ip link add name probe-br type bridge: {no}"),
            (Computer(on("nft", (1, no))), f"the fixed probe was refused: nft -f -: {no}"),
            (Computer(inspect=denied(errno.EACCES)),
             "the fixed probe was refused: the network namespace of 7: Permission denied"),
            (Computer(forwarding=denied(errno.EROFS)),
             "the fixed probe was refused: net.ipv4.ip_forward: Read-only file system")):
        with computer.running():
            user, root = verdict(1000, *rules), verdict(0, *rules)
        require(user == (0, f"{NAME}: NOT RUN - {reason}"), f"expected NOT RUN - {reason}: {user}")
        require(root == (1, f"{NAME}: FAIL - root can always run this contract, and it did not "
                            f"run: {reason}"), f"root did not fail on {reason}: {root}")


def a_crash_is_not_a_refusal(rules: tuple) -> None:
    for computer, reason in (
            (Computer(on("unshare", (-signal.SIGSEGV, ""))), "unshare: killed by signal 11"),
            (Computer(on("nft", (-signal.SIGSEGV, ""))),
             "the fixed probe broke: nft -f -: killed by signal 11"),
            (Computer(on("nft", denied(errno.ENOMEM))),
             "the fixed probe broke: nft -f -: [Errno 12] Cannot allocate memory")):
        for uid in (1000, 0):
            with computer.running():
                said = verdict(uid, *rules)
            require(said == (1, f"{NAME}: FAIL - {reason}"), f"expected {reason}: {said}")


def only_complete_evidence_is_ok(rules: tuple) -> None:
    ranges = rules[2]
    drops = {name: 2 for name, answer in EXPECTED.items() if answer == "timeout"}
    whole = {"answers": EXPECTED, "drops": drops, "ranges": ranges}
    partial = [{**whole, "answers": {k: v for k, v in EXPECTED.items() if k != name}}
               for name in EXPECTED]
    partial += [{**whole, "drops": {**drops, name: 0}} for name in drops]
    partial += [{**whole, "drops": {}}, {**whole, "ranges": ranges[1:]}, {}]
    for result, status in [(json.dumps(whole), 0), ("", 1), *((json.dumps(p), 1) for p in partial)]:
        for uid in (1000, 0):
            with Computer(result=result).running():
                said = verdict(uid, *rules)
            require(said[0] == status, f"the evidence {result!r} gave {said}")


class Reached(Exception):
    """A worker went past its guard."""


def workers_refuse_the_host() -> None:
    """Every mode, before any socket, command or write, even with a throwaway user map."""
    tcp = ("tcp", "127.0.0.1", "9", "1")
    modes = {"--probe": (), "--inside": (), "--listen": tcp, "--connect": tcp}
    root_here, everyone = "0 1000 1\n", "0 0 4294967295\n"

    def tried(mode: str, users: str, current: str, intended: str) -> str:
        said = io.StringIO()
        reached = mock.Mock(side_effect=Reached)
        with mock.patch.object(socket, "socket", reached), \
                mock.patch.object(subprocess, "run", reached), \
                mock.patch.object(subprocess, "Popen", reached), \
                mock.patch.object(Path, "write_text", reached), \
                mock.patch.object(os, "readlink", lambda _: current), \
                mock.patch.object(sys, "stdin", io.StringIO('{"ruleset": "", "wider": ""}')), \
                mock.patch.dict(globals(), user_map=lambda: users), \
                contextlib.redirect_stderr(said):
            try:
                status = entry([mode, "net:[1]", intended, *modes[mode]])
            except Reached:
                return "acted"
        return "refused" if status == 1 and GUARD in said.getvalue() else said.getvalue()

    for mode, arguments in modes.items():
        own = "net:[2]" if arguments else ""
        cases = [(root_here, "net:[2]", own, "acted"),
                 (root_here, "net:[1]", own and "net:[1]", "refused"),
                 (everyone, "net:[2]", own, "refused")]
        if arguments:
            cases += [(root_here, "net:[2]", "net:[3]", "refused"),
                      (root_here, "net:[2]", "", "refused")]
        for users, current, intended, expected in cases:
            got = tried(mode, users, current, intended)
            require(got == expected, f"{mode} in {current} for {intended or 'any'}, with the "
                                     f"users {users.strip()!r}: {got}, not {expected}")


def a_broken_ruleset_is_red(rules: tuple) -> None:
    """On the real kernel, once it has passed the probe."""
    ruleset, wider, ranges = rules
    start, chain = ruleset.split("    chain home_network {\n")
    require("counter drop" in chain, "home_network has no counted drop to misspell")
    broken = f"{start}    chain home_network {{\n{chain.replace('counter drop', 'counter dorp', 1)}"
    for uid in (1000, 0):
        status, line = verdict(uid, broken, wider, ranges)
        require(status == 1 and "FAIL - the rendered ruleset does not load" in line,
                f"a ruleset that does not load gave {status}, {line}")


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
    rules = rendered()
    workers_refuse_the_host()
    not_run_is_only_for_a_refusal(rules)
    a_crash_is_not_a_refusal(rules)
    only_complete_evidence_is_ok(rules)
    status, line = verdict(os.getuid(), *rules)
    if ": OK - " in line:
        a_broken_ruleset_is_red(rules)
    print(line, file=sys.stderr if status else sys.stdout)
    return status


def entry(argv: list[str]) -> int:
    """The contract, or one worker: MODE, the host's network, the worker's own, arguments."""
    mode = argv[0] if argv else ""
    try:
        if not argv:
            return main()
        require(len(argv) >= 3 and (argv[2] != "" or mode in ("--probe", "--inside")), GUARD)
        host, intended, *arguments = argv[1:]
        refuse_the_host(host, intended)
        if mode == "--probe":
            probe(host)
        elif mode == "--inside":
            print(json.dumps(inside(host, **json.load(sys.stdin))))
        elif mode == "--listen":
            listen(*arguments)
        elif mode == "--connect":
            print(connect(*arguments))
        else:
            raise AssertionError(f"unknown mode {mode}")
    except (AssertionError, Refused) as failure:
        if mode == "--probe" and isinstance(failure, Refused):
            print(failure)
            return REFUSED
        print(f"{NAME}: FAIL - {failure}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(entry(sys.argv[1:]))
