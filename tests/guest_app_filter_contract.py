#!/usr/bin/env python3
"""A Machine's windows draw and type on the host, and nothing else (ADR 0041).

  1. a client sees exactly the allowlisted interfaces the compositor offers,
     each at a version the filter knows;
  2. a bind to a hidden number, or to a shown number with another interface or
     a higher version, closes that client only;
  3. host to guest: an offer and a selection of the compositor never reach the
     guest, with the keyboard focus or without, and the offer is destroyed;
  4. guest to host: a copy and a drag never reach the compositor, and neither
     do the types of the copy;
  5. another client reads exactly the copied bytes, from the client that owns
     them, and learns that the selection is empty when that client leaves;
  6. a descriptor arrives with its own message, also when messages arrive
     split or joined;
  7. a malformed message, a flood and a client that stops reading close that
     client only, within bounded memory;
  8. ten seconds after the last client the process ends, its socket is gone,
     and no descriptor was left behind;
  9. the protocol table is the one of the installed Wayland files, and no event
     but the clipboard's creates an object.

The filter runs as a real process between raw clients and a fake compositor, on
sockets in a temporary directory. The live session is never touched. This file
encodes and decodes messages by itself: it takes from the filter only its table,
to compare it, and the size of its bounds.
"""

from __future__ import annotations

import array
import ast
import contextlib
import importlib.util
import os
import resource
import select
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
FILTER = ROOT / "tools/guest_app_filter.py"
FIRST_OFFER = 0xFF000000
DISPLAY, REGISTRY = 1, 2
MIB = 1024 * 1024

# What the fake compositor offers: number, interface, version.
SHOWN = {
    11: ("wl_compositor", 6), 14: ("wl_subcompositor", 1), 15: ("wl_shm", 1), 18: ("wl_seat", 9),
    21: ("wl_output", 4), 22: ("xdg_wm_base", 6), 25: ("wp_viewporter", 1),
    26: ("wp_fractional_scale_manager_v1", 1), 29: ("wp_cursor_shape_manager_v1", 1),
    30: ("zxdg_decoration_manager_v1", 1), 33: ("wp_single_pixel_buffer_manager_v1", 1),
    34: ("wp_presentation", 1), 37: ("zxdg_output_manager_v1", 3), 38: ("wl_data_device_manager", 3),
}
HIDDEN = {
    12: ("zwp_primary_selection_device_manager_v1", 1), 13: ("xdg_activation_v1", 1),
    16: ("zwp_keyboard_shortcuts_inhibit_manager_v1", 1), 17: ("zwp_idle_inhibit_manager_v1", 1),
    19: ("ext_data_control_manager_v1", 1), 20: ("zwlr_data_control_manager_v1", 2),
    23: ("zwlr_layer_shell_v1", 5), 24: ("zwlr_screencopy_manager_v1", 3),
    27: ("zwp_virtual_keyboard_manager_v1", 1), 28: ("zwp_linux_dmabuf_v1", 5),
    31: ("wl_shell", 1), 32: ("wp_security_context_manager_v1", 1),
    35: ("ext_session_lock_manager_v1", 1), 36: ("wl_fixes", 1),
}
# Loads the filter as the module m, for a start that differs from the real one.
LOAD = ("import importlib.util as u\n"
        f"s = u.spec_from_file_location('guest_app_filter', {str(FILTER)!r})\n"
        "m = u.module_from_spec(s); sys.modules[s.name] = m; s.loader.exec_module(m)\n")
NUMBER = {interface: number for number, (interface, _version) in SHOWN.items()}


def require(ok: bool, message: str) -> None:
    if not ok:
        raise AssertionError(message)


class Closed(AssertionError):
    """The filter closed a connection while this end was still writing."""


def load_filter() -> ModuleType:
    spec = importlib.util.spec_from_file_location("guest_app_filter", FILTER)
    require(spec is not None and spec.loader is not None, f"{FILTER} cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# --- the wire, written again here -------------------------------------------

def text(value: str | bytes) -> bytes:
    raw = value.encode() if isinstance(value, str) else value
    return struct.pack("=I", len(raw) + 1) + raw + bytes(4 - len(raw) % 4)


def message(target: int, opcode: int, *parts: int | bytes) -> bytes:
    body = b"".join(part if isinstance(part, bytes) else struct.pack("=I", part) for part in parts)
    return struct.pack("=II", target, (len(body) + 8) << 16 | opcode) + body


def read_text(body: bytes, at: int = 0) -> tuple[bytes, int]:
    size = struct.unpack_from("=I", body, at)[0]
    return body[at + 4:at + 4 + size - 1], at + 4 + (size + 3) // 4 * 4


def words(body: bytes) -> tuple[int, ...]:
    return struct.unpack(f"={len(body) // 4}I", body)


@dataclass
class Received:
    target: int
    opcode: int
    body: bytes
    end: int
    kind: str = ""


@dataclass(eq=False)
class Stream:
    """One end of a connection, with everything that arrived on it."""

    sock: socket.socket
    paused: bool = False
    closed: bool = False
    pending: bytes = b""
    total: int = 0
    log: list[Received] = field(default_factory=list)
    arrivals: list[tuple[int, list[int]]] = field(default_factory=list)

    def pump(self) -> list[Received]:
        try:
            data, extra, _flags, _address = self.sock.recvmsg(65536, socket.CMSG_SPACE(64 * 4))
        except BlockingIOError:
            return []
        except ConnectionResetError:
            data, extra = b"", []
        got = array.array("i")
        for level, kind, raw in extra:
            if (level, kind) == (socket.SOL_SOCKET, socket.SCM_RIGHTS):
                got.frombytes(raw[:len(raw) - len(raw) % got.itemsize])
        self.closed = not data
        self.total += len(data)
        if got:
            self.arrivals.append((self.total, list(got)))
        self.pending += data
        new = []
        while len(self.pending) >= 8:
            target, word = struct.unpack_from("=II", self.pending)
            size = word >> 16
            require(size >= 8 and size % 4 == 0, f"the filter wrote a message of {size} bytes")
            if len(self.pending) < size:
                break
            end = self.total - len(self.pending) + size
            new.append(Received(target, word & 0xFFFF, self.pending[8:size], end))
            self.pending = self.pending[size:]
        self.log += new
        return new

    def send(self, data: bytes, fds: tuple[int, ...] | list[int] = ()) -> None:
        self.sock.setblocking(True)
        self.sock.settimeout(10)
        try:
            sent = socket.send_fds(self.sock, [data], list(fds)) if fds else 0
            # An empty write would report a close that this message has caused.
            if sent < len(data):
                self.sock.sendall(data[sent:])
        except (BrokenPipeError, ConnectionResetError) as error:
            raise Closed("the filter closed a client that broke no rule") from error
        except TimeoutError as error:
            raise Closed("the filter reads nothing from a client for ten seconds") from error
        finally:
            self.sock.setblocking(False)

    def own(self, received: Received) -> list[int]:
        """The descriptors whose bytes end exactly where this message ends."""
        return [fd for end, fds in self.arrivals if end == received.end for fd in fds]

    def drop_descriptors(self) -> None:
        for _end, fds in self.arrivals:
            for fd in fds:
                with contextlib.suppress(OSError):
                    os.close(fd)
        self.arrivals.clear()

    def close(self) -> None:
        self.sock.close()
        self.drop_descriptors()


class Host(Stream):
    """The compositor's end of one connection. It answers what every client needs."""

    kinds: dict[int, str]

    def answer(self, received: Received, shown: dict[int, tuple[str, int]]) -> None:
        if not hasattr(self, "kinds"):
            self.kinds = {DISPLAY: "wl_display"}
        received.kind = self.kinds.get(received.target, f"server object {received.target:#x}")
        call, body = (received.kind, received.opcode), received.body
        if call == ("wl_display", 0):
            new = words(body)[0]
            self.send(message(new, 0, 7) + message(DISPLAY, 1, new))
        elif call == ("wl_display", 1):
            new = words(body)[0]
            self.kinds[new] = "wl_registry"
            self.send(b"".join(message(new, 0, number, text(interface), version)
                               for number, (interface, version) in sorted(shown.items())))
        elif call == ("wl_registry", 0):
            interface, at = read_text(body, 4)
            self.kinds[words(body[at:])[1]] = interface.decode()
        else:
            created = {("wl_compositor", 0): "wl_surface", ("wl_seat", 1): "wl_keyboard",
                       ("wl_shm", 0): "wl_shm_pool", ("wl_data_device_manager", 0): "wl_data_source",
                       ("wl_data_device_manager", 1): "wl_data_device", ("xdg_wm_base", 2): "xdg_surface",
                       ("xdg_surface", 1): "xdg_toplevel"}.get(call)
            if created:
                self.kinds[words(body)[0]] = created
            if call in {("wl_data_source", 1), ("wl_data_device", 2), ("wl_surface", 0)}:
                self.send(message(DISPLAY, 1, received.target))

    def calls(self, kind: str, opcode: int) -> list[Received]:
        return [item for item in self.log if (item.kind, item.opcode) == (kind, opcode)]


class Guest(Stream):
    """One application of the Machine."""

    last: int = REGISTRY
    host: Host

    def new(self) -> int:
        self.last += 1
        return self.last

    def bind(self, interface: str, version: int = 1, number: int | None = None) -> int:
        new = self.new()
        self.send(message(REGISTRY, 0, NUMBER[interface] if number is None else number,
                          text(interface), version, new))
        return new

    def events(self, target: int, opcode: int) -> list[Received]:
        return [item for item in self.log if (item.target, item.opcode) == (target, opcode)]

    def globals(self) -> list[tuple[int, str, int]]:
        found = []
        for item in self.events(REGISTRY, 0):
            interface, at = read_text(item.body, 4)
            found.append((words(item.body)[0], interface.decode(), words(item.body[at:])[0]))
        return found

    def copy(self, types: list[str]) -> int:
        """Offer these types as the selection, and give the source's number."""
        source = self.new()
        self.send(message(self.manager, 0, source) + b"".join(message(source, 0, text(t)) for t in types)
                  + message(self.device, 1, source, 5))
        return source

    def offers(self) -> list[tuple[int, list[str]]]:
        """Every offer this client was told about, with its types, in order."""
        found: list[tuple[int, list[str]]] = []
        for item in self.log:
            if (item.target, item.opcode) == (self.device, 0):
                found.append((words(item.body)[0], []))
            elif item.target >= FIRST_OFFER and item.opcode == 0:
                next(types for number, types in reversed(found) if number == item.target).append(
                    read_text(item.body)[0].decode())
        return found

    def selections(self) -> list[int]:
        return [words(item.body)[0] for item in self.events(self.device, 5)]


class World:
    """The fake compositor, the filter's process and the clients of one test."""

    def __init__(self, base: Path, prelude: str = "") -> None:
        self.shown = SHOWN | HIDDEN
        self.base = base
        self.path = base / "apps/wayland-0"
        self.path.parent.mkdir(mode=0o700)
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(str(base / "compositor"))
        self.listener.listen(128)
        self.listener.setblocking(False)
        self.hosts: list[Host] = []
        self.guests: list[Guest] = []
        self.stderr = (base / "stderr").open("w+b")
        argv = [str(FILTER), "--socket", str(self.path)]
        command = ["-c", f"import runpy, sys\nsys.argv = {argv!r}\n{prelude}"] if prelude else argv
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-B", *command], cwd="/", stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=self.stderr,
            env={"XDG_RUNTIME_DIR": str(base), "WAYLAND_DISPLAY": "compositor"})
        ready = select.select([self.process.stdout], [], [], 20)[0]
        line = self.process.stdout.readline() if ready else b""
        require(line == b"ready\n", f"the filter did not say ready: {line!r}; {self.notes()}")

    def notes(self) -> str:
        return (self.base / "stderr").read_text(errors="replace")

    def turn(self, timeout: float = 0.02) -> None:
        streams = [s for s in (*self.hosts, *self.guests) if not s.paused and not s.closed]
        ready = select.select([self.listener, *(s.sock for s in streams)], [], [], timeout)[0]
        if self.listener in ready:
            sock, _address = self.listener.accept()
            sock.setblocking(False)
            self.hosts.append(Host(sock))
        for stream in streams:
            if stream.sock in ready:
                for received in stream.pump():
                    if isinstance(stream, Host):
                        with contextlib.suppress(Closed):
                            stream.answer(received, self.shown)

    def until(self, done: Callable[[], object], what: str, limit: float = 10.0) -> None:
        deadline = time.monotonic() + limit
        while not done():
            require(time.monotonic() < deadline, f"{what}: not within {limit:g} s; {self.notes()}")
            self.turn()

    def connect(self) -> Guest:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.connect(str(self.path))
        sock.setblocking(False)
        guest = Guest(sock)
        self.guests.append(guest)
        return guest

    def client(self) -> Guest:
        """A client that has read the list of globals."""
        before = len(self.hosts)
        guest = self.connect()
        self.until(lambda: len(self.hosts) > before, "the filter's connection for a new client")
        guest.host = self.hosts[before]
        guest.send(message(DISPLAY, 1, REGISTRY))
        self.sync(guest)
        return guest

    def sync(self, guest: Guest) -> None:
        """Everything sent before this is through, in both directions."""
        new = guest.new()
        guest.send(message(DISPLAY, 0, new))
        self.until(lambda: guest.events(new, 0) or guest.closed, "a round trip")
        require(not guest.closed, f"a client that broke no rule was closed; {self.notes()}")

    def desktop(self) -> Guest:
        """A client with a surface, a keyboard and a data device, like a GTK application."""
        guest = self.client()
        guest.compositor = guest.bind("wl_compositor", 4)
        guest.seat = guest.bind("wl_seat", 5)
        guest.manager = guest.bind("wl_data_device_manager", 3)
        guest.surface, guest.keyboard, guest.device = guest.new(), guest.new(), guest.new()
        guest.send(message(guest.compositor, 0, guest.surface) + message(guest.seat, 1, guest.keyboard)
                   + message(guest.manager, 1, guest.device, guest.seat))
        self.sync(guest)
        return guest

    def refused(self, guest: Guest, what: str, witness: Guest) -> None:
        """This client is closed, on both sides, and another one still works."""
        self.until(lambda: guest.closed, f"{what} does not close the client")
        if hasattr(guest, "host"):
            self.until(lambda: guest.host.closed, f"{what} leaves the compositor's side open")
        self.sync(witness)

    def descriptors(self) -> int:
        return len(os.listdir(f"/proc/{self.process.pid}/fd"))

    def peak(self) -> int:
        """The most memory the filter has used so far, in bytes."""
        status = Path(f"/proc/{self.process.pid}/status").read_text()
        return next(int(line.split()[1]) * 1024 for line in status.splitlines() if line.startswith("VmHWM"))

    def ended(self, limit: float) -> int | None:
        try:
            return self.process.wait(limit)
        except subprocess.TimeoutExpired:
            return None

    def stop(self) -> None:
        for stream in (*self.guests, *self.hosts):
            stream.close()
        self.listener.close()
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process.stdout.close()
        self.stderr.close()


@contextlib.contextmanager
def world(prelude: str = "") -> Iterator[World]:
    with tempfile.TemporaryDirectory(prefix="gaf-") as name:
        here = World(Path(name), prelude)
        try:
            yield here
            running = here.process.poll() is None
        finally:
            here.stop()
        require(here.process.returncode == 0, f"the filter ended with {here.process.returncode}: {here.notes()}")
        require(not running or not here.path.exists(), "a stopped filter leaves its socket")
        require("Traceback" not in here.notes(), here.notes())


def temporary_file(content: bytes) -> int:
    fd = os.memfd_create("contract")
    os.write(fd, content)
    return fd


def content(fd: int) -> bytes:
    return os.pread(fd, 4096, 0)


def drain(here: World, fd: int) -> bytes:
    """Read a pipe to its end while the others go on."""
    got = b""
    deadline = time.monotonic() + 10
    while True:
        require(time.monotonic() < deadline, "the pasted text never ends")
        here.turn(0.005)
        if select.select([fd], [], [], 0)[0]:
            chunk = os.read(fd, 65536)
            if not chunk:
                os.close(fd)
                return got
            got += chunk


def paste(here: World, guest: Guest, offer: int, kind: str) -> int:
    """Ask for the offer's text; give the end to read it from."""
    reader, writer = os.pipe()
    guest.send(message(offer, 1, text(kind)), [writer])
    os.close(writer)
    return reader


# --- the contracts ------------------------------------------------------------

def check_allowlist(module: ModuleType) -> None:
    with world() as here:
        guest = here.client()
        expected = sorted((number, *shown) for number, shown in SHOWN.items())
        require(sorted(guest.globals()) == expected,
                f"contract 1: a client sees {sorted(guest.globals())}, not {expected}")

        # A hidden interface that appears later stays hidden, and so does its end.
        guest.host.send(message(REGISTRY, 0, 90, text("xdg_activation_v1"), 1)
                        + message(REGISTRY, 0, 91, text("wl_output"), 4)
                        + message(REGISTRY, 1, 90) + message(REGISTRY, 1, 91))
        here.sync(guest)
        require(guest.globals()[len(SHOWN):] == [(91, "wl_output", 4)],
                "contract 1: a later global is not filtered")
        require([words(item.body) for item in guest.events(REGISTRY, 1)] == [(91,)],
                "contract 1: the end of a hidden global is announced, or a shown one's is not")

        here.shown = {number: (interface, 1000) for number, (interface, _v) in (SHOWN | HIDDEN).items()}
        capped = {interface: version for _n, interface, version in here.client().globals()}
        require(capped == {name: module.PROTOCOL[name].version for name in NUMBER},
                f"contract 1: a version the filter does not know is announced: {capped}")

        here.shown = {15: ("wl_shm", 1), 12: HIDDEN[12]}
        require(here.client().globals() == [(15, "wl_shm", 1)],
                "contract 1: a client sees what this compositor does not offer")


def check_bind() -> None:
    with world() as here:
        witness = here.client()
        for what, number, interface, version in (
                ("a hidden number with its own interface", 12, HIDDEN[12][0], 1),
                ("a hidden number with a shown interface", 13, "wl_shm", 1),
                ("a shown number with a hidden interface", NUMBER["wl_shm"], HIDDEN[12][0], 1),
                ("a shown number with another shown interface", NUMBER["wl_shm"], "wl_seat", 1),
                ("a number nobody announced", 77, "wl_shm", 1),
                ("a version above the announced one", NUMBER["wl_shm"], "wl_shm", 2),
                ("version zero", NUMBER["wl_shm"], "wl_shm", 0)):
            guest = here.client()
            new = guest.new()
            guest.send(message(REGISTRY, 0, number, text(interface), version, new))
            here.refused(guest, f"contract 2: a bind to {what}", witness)
            require(not guest.host.calls("wl_registry", 0), f"contract 2: a bind to {what} is forwarded")
        # A number that a shown interface had is not trusted for the next one.
        guest = here.client()
        guest.host.send(message(REGISTRY, 1, 21) + message(REGISTRY, 0, 21, text("xdg_activation_v1"), 1))
        here.sync(guest)
        guest.bind("wl_output", 1, 21)
        here.refused(guest, "contract 2: a bind to a number that went to a hidden interface", witness)


def check_host_to_guest() -> None:
    with world() as here:
        guest = here.desktop()
        host = guest.host
        before = len(guest.log)
        offer = FIRST_OFFER
        # The host's clipboard, with the focus on the guest's window; then a drag
        # of the host over that window, whose offer reuses the first one's number.
        host.send(message(guest.device, 0, offer) + message(offer, 0, text("text/plain;charset=utf-8"))
                  + message(offer, 0, text("x-host/secret")) + message(guest.device, 5, offer)
                  + message(guest.keyboard, 1, 3, guest.surface, 0))
        host.send(message(guest.device, 0, offer) + message(offer, 0, text("text/uri-list"))
                  + message(offer, 1, 1) + message(guest.device, 1, 4, guest.surface, 0, 0, offer)
                  + message(guest.device, 3, 9, 0, 0) + message(offer, 2, 1) + message(guest.device, 4)
                  + message(guest.device, 2) + message(guest.device, 5, 0))
        here.sync(guest)
        seen = [(item.target, item.opcode) for item in guest.log[before:]
                if item.target != DISPLAY and item.target != guest.last]
        require(seen == [(guest.keyboard, 1)], f"contract 3: the guest hears of the host's clipboard: {seen}")
        require([item.opcode for item in host.log if item.target == offer] == [2, 2],
                "contract 3: the host's offer is not destroyed exactly once each time")
        require(b"x-host" not in here.notes().encode(), "contract 3: a type of the host's clipboard is logged")

        # The guest cannot reach it by its number either.
        witness = here.client()
        reader = paste(here, guest, offer, "text/plain;charset=utf-8")
        here.refused(guest, "contract 3: a request on an offer the filter never made", witness)
        require(drain(here, reader) == b"", "contract 3: the host's text reaches the guest")
        require([item.opcode for item in host.log if item.target == offer] == [2, 2],
                "contract 3: a guest's request reaches the host's offer")


def check_guest_to_host() -> None:
    with world() as here:
        guest = here.desktop()
        source = guest.copy(["text/plain", "x-guest/secret"])
        guest.send(message(source, 2, 1))
        here.sync(guest)
        dragged = guest.new()
        icon = guest.new()
        guest.send(message(guest.manager, 0, dragged) + message(dragged, 0, text("text/uri-list"))
                   + message(dragged, 2, 1) + message(guest.compositor, 0, icon)
                   + message(guest.device, 0, dragged, guest.surface, icon, 4)
                   + message(guest.device, 0, 0, guest.surface, 0, 4))
        here.sync(guest)
        guest.send(message(guest.device, 1, 0, 6))
        here.sync(guest)
        host = guest.host
        require(host.calls("wl_data_device", 1) == [], "contract 4: set_selection reaches the compositor")
        require(host.calls("wl_data_device", 0) == [], "contract 4: start_drag reaches the compositor")
        require([item for item in host.log if item.kind == "wl_data_source"] == [],
                "contract 4: the compositor hears what was copied")
        require(b"x-guest/secret" not in b"".join(item.body for item in host.log),
                "contract 4: a type of the copy reaches the compositor")
        require(len(guest.events(dragged, 2)) == 1, "contract 4: a refused drag is not cancelled for its client")

        # The numbers of the copies stay usable, as the compositor counts them too.
        guest.send(message(dragged, 1) + message(source, 1))
        here.sync(guest)
        deleted = [words(item.body)[0] for item in guest.events(DISPLAY, 1)]
        require({dragged, source} <= set(deleted), "contract 4: a source's number is never given back")
        guest.send(message(guest.compositor, 0, source))
        here.sync(guest)

        # Titles are the guest's own words and pass as they are.
        shell, surface, window = guest.bind("xdg_wm_base", 2), guest.new(), guest.new()
        titles = message(window, 2, text("Host ✓ \x1b[1m")) + message(window, 3, text("org.custosphera.host"))
        guest.send(message(shell, 2, surface, guest.surface) + message(surface, 1, window) + titles)
        here.sync(guest)
        passed = [message(item.target, item.opcode, item.body) for item in host.log if item.kind == "xdg_toplevel"]
        require(b"".join(passed) == titles, "a title or an application name is changed on the way")


def check_clipboard() -> None:
    copied = os.urandom(300_000)
    with world() as here:
        owner, other = here.desktop(), here.desktop()
        source = owner.copy(["text/plain", "text/html"])
        here.sync(owner)
        here.until(lambda: other.selections(), "contract 5: the other client is not offered the copy")
        require(other.offers() == [(FIRST_OFFER, ["text/plain", "text/html"])]
                and other.selections() == [FIRST_OFFER], f"contract 5: the offer is wrong: {other.offers()}")

        reader = paste(here, other, FIRST_OFFER, "text/html")
        here.until(lambda: owner.events(source, 1), "contract 5: the owner is not asked for the text")
        asked = owner.events(source, 1)[0]
        require(read_text(asked.body)[0] == b"text/html", "contract 5: the owner is asked for another type")
        writer = owner.own(asked)
        require(len(writer) == 1, "contract 5: the descriptor does not come with the request for the text")
        child = os.fork()
        if child == 0:
            with os.fdopen(writer[0], "wb") as pipe:
                pipe.write(copied)
            os._exit(0)
        owner.drop_descriptors()
        require(drain(here, reader) == copied, "contract 5: the pasted bytes are not the copied ones")
        os.waitpid(child, 0)

        # A type that was not offered gives nothing, and the owner is not asked.
        require(drain(here, paste(here, other, FIRST_OFFER, "x-not/offered")) == b""
                and len(owner.events(source, 1)) == 1, "contract 5: a type that was not offered is asked for")

        # A client that starts later gets the copy, and a new copy replaces it.
        late = here.desktop()
        require(late.offers() == [(FIRST_OFFER, ["text/plain", "text/html"])],
                "contract 5: a client that starts after the copy is not offered it")
        other.copy(["image/png"])
        here.sync(other)
        here.until(lambda: len(late.selections()) == 2, "contract 5: a new copy is not offered")
        require(late.offers()[-1] == (FIRST_OFFER + 1, ["image/png"]),
                f"contract 5: the offers' numbers have a gap: {late.offers()}")
        here.until(lambda: owner.events(source, 2), "contract 5: the replaced copy is not cancelled")
        # The owner has not destroyed the old copy yet, so an old offer still leads to it.
        reader = paste(here, late, FIRST_OFFER, "text/plain")
        here.until(lambda: len(owner.events(source, 1)) == 2, "contract 5: an old offer leads nowhere")
        os.write(owner.own(owner.events(source, 1)[1])[0], b"old")
        owner.drop_descriptors()
        require(drain(here, reader) == b"old", "contract 5: an old offer gives other bytes")
        owner.send(message(source, 1))
        here.sync(owner)
        require(drain(here, paste(here, late, FIRST_OFFER, "text/plain")) == b"",
                "contract 5: an offer outlives its copy")

        # The number of a destroyed offer is the next one used.
        late.send(message(FIRST_OFFER, 2))
        here.sync(late)
        # The text is offered again just before the keyboard focus, as compositors do.
        mark = len(late.log)
        late.host.send(message(late.keyboard, 1, 3, late.surface, 0))
        here.sync(late)
        order = [(item.target, item.opcode) for item in late.log[mark:] if item.target not in (DISPLAY, late.last)]
        require(order == [(late.device, 0), (FIRST_OFFER, 0), (late.device, 5), (late.keyboard, 1)],
                f"contract 5: the offer does not come before the keyboard focus: {order}")

        # The owner leaves: no text is left behind, for the others and for later ones.
        count = len(late.selections())
        other.close()
        here.guests.remove(other)
        here.until(lambda: len(late.selections()) > count, "contract 5: nobody says that the owner left")
        require(late.selections()[-1] == 0, "contract 5: the selection is not empty after its owner left")
        require(drain(here, paste(here, late, FIRST_OFFER, "image/png")) == b"",
                "contract 5: an offer outlives its owner")
        require(here.desktop().selections() == [], "contract 5: a new client is offered a copy that is gone")

        # A client that destroys its copy empties the selection too.
        source = late.copy(["text/plain"])
        here.sync(late)
        late.send(message(source, 1))
        here.sync(late)
        here.until(lambda: late.selections()[-1] == 0, "contract 5: a destroyed copy is still offered")

        # An owner that the filter closes, while its own end is open, is gone too.
        broken = here.desktop()
        broken.copy(["text/plain"])
        here.sync(broken)
        here.until(lambda: late.selections()[-1] != 0, "contract 5: the last copy is not offered")
        offer = late.selections()[-1]
        broken.send(message(500, 0))
        here.refused(broken, "contract 7: an object that does not exist", late)
        require(drain(here, paste(here, late, offer, "text/plain")) == b"" and late.selections()[-1] == 0,
                "contract 5: the copy of a closed client is still offered")


def check_descriptors() -> None:
    with world() as here:
        guest = here.client()
        shm, seat = guest.bind("wl_shm", 1), guest.bind("wl_seat", 5)
        keyboard = guest.new()
        guest.send(message(seat, 1, keyboard))
        here.sync(guest)
        host = guest.host

        def pools(number: int) -> tuple[list[int], list[bytes], list[int]]:
            new = [guest.new() for _ in range(number)]
            return new, [message(shm, 0, pool, 4096) for pool in new], [
                temporary_file(b"pool %d" % pool) for pool in new]

        def arrived(new: list[int], how: str) -> None:
            here.sync(guest)
            for pool in new:
                sent = [item for item in host.calls("wl_shm", 0) if words(item.body)[0] == pool]
                require(len(sent) == 1, f"contract 6, {how}: the pool is not created once")
                got = host.own(sent[0])
                require([content(fd) for fd in got] == [b"pool %d" % pool],
                        f"contract 6, {how}: the descriptor does not arrive with its own message")

        # Joined: other messages before, between and after, all in one write.
        new, raw, fds = pools(2)
        resize = message(new[0], 2, 8192)
        noise = b"".join(message(DISPLAY, 0, guest.new()) for _ in range(5))
        guest.send(noise + raw[0] + resize + raw[1] + resize, fds)
        arrived(new, "joined")
        # Split: the descriptor comes with the first bytes, and one byte at a time follows.
        new, raw, fds = pools(1)
        guest.send(raw[0][:3], fds)
        for byte in raw[0][3:]:
            here.turn(0.002)
            guest.send(bytes([byte]))
        arrived(new, "split")
        # With the last bytes.
        new, raw, fds = pools(1)
        guest.send(raw[0][:12])
        here.turn(0.05)
        guest.send(raw[0][12:], fds)
        arrived(new, "late")
        # As many at once as the reference library sends.
        new, raw, fds = pools(28)
        guest.send(b"".join(raw), fds)
        arrived(new, "many")

        # The way in: a keymap between other events, whole and split.
        for how in ("joined", "split"):
            mark = len(guest.log)
            keymap = temporary_file(b"keymap " + how.encode())
            event = message(keyboard, 0, 1, 11)
            before = message(seat, 1, text("seat0"))
            if how == "joined":
                host.send(before + event + message(keyboard, 5, 25, 600), [keymap])
            else:
                host.send(before + event[:9], [keymap])
                here.turn(0.05)
                host.send(event[9:] + message(keyboard, 5, 25, 600))
            here.sync(guest)
            events = [item for item in guest.log[mark:] if item.target in (seat, keyboard)]
            require([(item.target, item.opcode) for item in events] == [(seat, 1), (keyboard, 0), (keyboard, 5)],
                    f"contract 6, {how}: the events are not the compositor's")
            require([content(fd) for fd in guest.own(events[1])] == [b"keymap " + how.encode()],
                    f"contract 6, {how}: the keymap does not arrive with its own message")


def check_malformed(module: ModuleType) -> None:
    def header(target: int, opcode: int, size: int) -> bytes:
        return struct.pack("=II", target, size << 16 | opcode)

    with world() as here:
        witness = here.client()
        cases: dict[str, Callable[[Guest], bytes]] = {
            "a message smaller than its header": lambda g: header(DISPLAY, 0, 4),
            "a misaligned message": lambda g: header(DISPLAY, 0, 13),
            "a message above the limit": lambda g: header(DISPLAY, 0, module.MAX_MESSAGE + 4),
            "the largest size a header can say": lambda g: header(DISPLAY, 0, 0xFFFC),
            "a request without its argument": lambda g: message(DISPLAY, 0),
            "a request with one argument more": lambda g: message(DISPLAY, 0, g.new(), 0),
            "a request that does not exist": lambda g: message(DISPLAY, 9),
            "a request of a later version": lambda g: message(g.bind("wl_compositor", 1), 2),
            "an object that does not exist": lambda g: message(500, 0),
            "an object argument that does not exist": lambda g: message(g.bind("wl_subcompositor"), 1, g.new(), 500, 501),
            "an object of another interface": lambda g: message(g.bind("wl_subcompositor"), 1, g.new(), REGISTRY, REGISTRY),
            "a number in use": lambda g: message(DISPLAY, 0, REGISTRY),
            "a number of the server's range": lambda g: message(DISPLAY, 0, FIRST_OFFER),
            "number zero": lambda g: message(DISPLAY, 0, 0),
            "a string longer than its message": lambda g: message(REGISTRY, 0, 15, 400, b"wl_shm\0\0", 1, g.new()),
            "a string without its end": lambda g: message(REGISTRY, 0, 15, 8, b"wl_shm!!", 1, g.new()),
            "a string with an end inside": lambda g: message(REGISTRY, 0, 15, 8, b"wl\0shm!\0", 1, g.new()),
            "no string where one is needed": lambda g: message(REGISTRY, 0, 15, 0, 1, g.new()),
            "a pool without its descriptor": lambda g: message(g.bind("wl_shm"), 0, g.new(), 4096),
        }
        for what, build in cases.items():
            guest = here.client()
            guest.send(build(guest))
            here.refused(guest, f"contract 7: {what}", witness)
        guest = here.desktop()
        guest.send(message(guest.surface, 0) + message(guest.surface, 6))
        here.refused(guest, "contract 7: a request on a destroyed object", witness)
        require(len(here.notes()) < 20_000, "contract 7: a client can fill the log")


def check_floods(module: ModuleType) -> None:
    with world() as here:
        witness = here.client()
        baseline, peak = here.descriptors(), here.peak()
        reader, writer = os.pipe()

        def closed(guest: Guest, what: str) -> None:
            here.refused(guest, f"contract 7: {what}", witness)
            here.until(lambda: here.descriptors() == baseline, f"contract 7: {what} leaves descriptors open")

        def pour(guest: Guest, chunks: Iterator[bytes], fds: list[int] | None = None) -> None:
            for chunk in chunks:
                try:
                    guest.send(chunk, fds or [])
                except Closed:
                    return
                here.turn(0)

        guest = here.client()
        with contextlib.suppress(Closed):
            guest.send(bytes(4), [writer] * 250)
        closed(guest, "250 descriptors at once")
        guest = here.client()
        half = message(DISPLAY, 0, guest.new())
        pour(guest, (half[at:at + 1] for at in range(7)), [writer] * 28)
        closed(guest, "descriptors without a message, a few at a time")
        os.close(writer)
        require(os.read(reader, 1) == b"", "contract 7: a descriptor of a closed client is still held")
        os.close(reader)

        for what, types in (("too many types", [f"x/{n}" for n in range(module.MAX_TYPES + 1)]),
                            ("a type that is too long", ["x" * (module.MAX_TYPE_LENGTH + 1)])):
            guest = here.desktop()
            with contextlib.suppress(Closed):
                guest.copy(types)
            closed(guest, what)
        guest = here.desktop()
        guest.copy([f"x/{n}".ljust(module.MAX_TYPE_LENGTH, "x") for n in range(module.MAX_TYPES)])
        here.sync(guest)
        here.until(lambda: guest.selections(), "a copy at both limits is not offered")
        guest.close()
        here.guests.remove(guest)

        for what, opcode, extra in (("copies without end", 0, False), ("data devices without end", 1, True)):
            guest = here.desktop()
            pour(guest, (message(guest.manager, opcode, guest.new(), *([guest.seat] if extra else []))
                         for _ in range(module.MAX_SOURCES + module.MAX_DEVICES + 1)))
            closed(guest, what)
        guest = here.desktop()
        pour(guest, (b"".join(message(guest.compositor, 1, guest.new()) for _ in range(500))
                     for _ in range(module.MAX_OBJECTS // 500 + 2)))
        closed(guest, "objects without end")

        # A client that stops reading while the compositor goes on.
        guest = here.desktop()
        guest.paused = True
        burst = message(guest.seat, 1, text("x" * 4000)) * 64
        sent = 0
        with contextlib.suppress(Closed):
            while sent < 64 * MIB:
                guest.host.send(burst)
                sent += len(burst)
                here.turn(0)
        require(sent < 64 * MIB, "contract 7: a client that does not read is never closed")
        guest.paused = False
        closed(guest, "a client that stops reading")
        require(here.peak() - peak < 24 * MIB, f"contract 7: the floods took {(here.peak() - peak) // MIB} MiB")

        # The kernel counts descriptors that wait unread for the whole user, so they stay few.
        guest = here.desktop()
        guest.paused = True
        keymap = temporary_file(b"keymap")
        with contextlib.suppress(Closed):
            for _ in range(40):
                guest.host.send(message(guest.keyboard, 0, 1, 6), [keymap])
                here.turn(0)
        os.close(keymap)
        here.until(lambda: guest.host.closed, "contract 7: descriptors without end wait for a client")
        guest.paused = False
        closed(guest, "a client that leaves its descriptors unread")

        # One client more than the limit: that one is closed, the others stay.
        crowd = [here.client() for _ in range(module.MAX_CLIENTS - 1)]
        extra_one = here.connect()
        here.until(lambda: extra_one.closed, "contract 7: a client above the limit is not closed")
        for guest in crowd:
            here.sync(guest)
        crowd[0].close()
        here.guests.remove(crowd[0])
        here.until(lambda: here.descriptors() == baseline + 2 * (len(crowd) - 1), "contract 7: a place is not freed")
        here.client()


def check_neighbours(module: ModuleType) -> None:
    """What one client does cannot push another one over a bound."""
    with world() as here:
        busy, idle, keeper = here.desktop(), here.desktop(), here.desktop()
        peak = here.peak()
        idle.paused = True
        types = [f"x/{n}".ljust(200, "x") for n in range(100)]
        for _ in range(300):
            source = busy.copy(types)
            busy.send(message(busy.device, 1, 0, 5) + message(source, 1))
            busy.copy(["text/plain"])
            here.sync(busy)
            busy.send(message(busy.last - 1, 1))
        last = busy.copy(["x/last"])
        here.sync(busy)
        idle.paused = False
        here.sync(idle)
        here.sync(keeper)
        live = [number for number, _types in keeper.offers()]
        require(len(live) == len(set(live)) and set(live) == set(range(FIRST_OFFER, FIRST_OFFER + len(live))),
                "contract 7: a client that destroys no offer gets a number twice")
        require(len(live) <= module.MAX_OFFERS, f"contract 7: {len(live)} offers wait for one client")
        require(here.peak() - peak < 24 * MIB, "contract 7: copies without end take memory without end")
        # Once it destroys an old offer it gets the newest copy.
        keeper.send(b"".join(message(number, 2) for number in live))
        here.until(lambda: keeper.offers()[-1][1] == ["x/last"], "contract 5: a slow client never gets the last copy")

        # Pastes that the owner does not answer cost the one who asks, not the owner.
        busy.paused = True
        offer = keeper.offers()[-1][0]
        readers = [paste(here, keeper, offer, "x/last") for _ in range(200)]
        here.sync(keeper)
        for reader in readers:
            os.close(reader)
        busy.paused = False
        here.sync(busy)
        require(0 < len(busy.events(last, 1)) < 200, "contract 7: every paste waits at the owner")


def check_prompt_reader() -> None:
    """A client that reads everything never uses up the bound on unread descriptors."""
    with world() as here:
        guest = here.desktop()
        keymap = temporary_file(b"keymap")
        for _ in range(40):
            guest.host.send(message(guest.keyboard, 5, 25, 600) + message(guest.keyboard, 0, 1, 6), [keymap])
            here.sync(guest)
        os.close(keymap)
        require(len(guest.events(guest.keyboard, 0)) == 40, "contract 7: a keymap is lost")


def check_descriptor_room(module: ModuleType) -> None:
    """Clients at their bound leave room for the others, also when all send at once."""
    # The descriptors on their way count against this process's own limit.
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft != hard:
        resource.setrlimit(resource.RLIMIT_NOFILE, (hard, hard))
    prelude = LOAD + "import resource as r\nr.setrlimit(r.RLIMIT_NOFILE, (256, r.getrlimit(r.RLIMIT_NOFILE)[1]))\n"
    with world(prelude + "sys.exit(m.main())") as here:
        witness = here.client()
        shm, pool = witness.bind("wl_shm"), witness.new()
        here.sync(witness)
        crowd = [here.client() for _ in range(module.MAX_CLIENTS - 2)]
        full = here.descriptors() + len(crowd) * module.MAX_DESCRIPTORS
        spare = temporary_file(b"spare")
        for count in (28, 28, module.MAX_DESCRIPTORS - 56):
            before = here.descriptors()
            for guest in crowd:
                guest.send(b"\1", [spare] * count)
            here.until(lambda before=before, count=count: here.descriptors() == before + count * len(crowd),
                       "contract 7: clients at their bound do not all keep their descriptors")
        require(here.descriptors() == full, "contract 7: the clients are not at their bound")
        # Stopped, the filter finds all of this in one turn.
        here.process.send_signal(signal.SIGSTOP)
        try:
            for guest in crowd:
                guest.send(b"\1", [spare] * 28)
            witness.send(message(shm, 0, pool, 4096), [spare])
            late = here.connect()
        finally:
            here.process.send_signal(signal.SIGCONT)
        os.close(spare)
        here.sync(witness)
        require(len(witness.host.calls("wl_shm", 0)) == 1, "contract 7: a neighbour's descriptor is lost")
        late.send(message(DISPLAY, 1, REGISTRY))
        here.until(lambda: late.globals() or late.closed, "contract 7: a new client gets no answer")
        require(bool(late.globals()), "contract 7: a new client is refused because others are at their bound")


def check_no_descriptor_left() -> None:
    """When the system has no descriptor to give, a new client waits or is refused; nobody else is touched."""
    # An odd and an even limit: once the client's socket is the one too many, once the compositor's.
    for limit in (16, 17):
        prelude = LOAD + ("import resource as r\nm.allow_descriptors = lambda: r.setrlimit("
                          f"r.RLIMIT_NOFILE, ({limit}, r.getrlimit(r.RLIMIT_NOFILE)[1]))\nsys.exit(m.main())")
        with world(prelude) as here:
            clients = [here.client() for _ in range((limit - here.descriptors()) // 2)]
            require(len(clients) > 1, "the limit of this case is too low")
            extra = here.connect()
            here.until(lambda: "a client " in here.notes(), "contract 7: a client is accepted without a descriptor left")
            spent = cpu_seconds(here)
            time.sleep(0.5)
            require(cpu_seconds(here) - spent < 0.25, "contract 7: the filter spins when no descriptor is left")
            for guest in clients:
                here.sync(guest)
            gone = clients.pop()
            gone.close()
            here.guests.remove(gone)
            here.until(lambda gone=gone: gone.host.closed, "a client that left")
            if extra.closed:
                extra = here.connect()
            extra.send(message(DISPLAY, 1, REGISTRY))
            here.until(extra.globals, "contract 7: a client is not served when there is room again")


def check_departed_owners() -> None:
    """An offer that a client keeps does not keep the whole client that made it."""
    with world() as here:
        keeper = here.desktop()
        peak = 0
        for turn in range(12):
            owner = here.desktop()
            for _ in range(20):
                owner.send(b"".join(message(owner.compositor, 1, owner.new()) for _ in range(500)))
            owner.copy([f"x/{turn}"])
            here.sync(owner)
            here.until(lambda turn=turn: keeper.offers()[-1:] and keeper.offers()[-1][1] == [f"x/{turn}"], "the copy")
            owner.close()
            here.guests.remove(owner)
            here.until(lambda: keeper.selections()[-1] == 0, "the end of the copy")
            peak = peak or here.peak()
        grown = here.peak() - peak
        require(grown < 4 * MIB, f"contract 7: clients that left still take {grown // MIB} MiB")


def check_slow_compositor() -> None:
    """A compositor that stops reading holds the client back and loses nothing."""
    with world() as here:
        guest = here.desktop()
        peak = here.peak()
        guest.host.paused = True
        commits = b"".join(message(guest.surface, 7, number) for number in range(1000))
        sent = 0
        while sent < 64 * MIB and select.select([], [guest.sock], [], 0.5)[1]:
            try:
                sent += guest.sock.send(commits[sent % len(commits):])
            except BlockingIOError:
                continue
            except (BrokenPipeError, ConnectionResetError) as error:
                raise Closed("contract 7: a slow compositor costs a client its connection") from error
        require(sent < 64 * MIB, "contract 7: the filter keeps everything for a compositor that does not read")
        require(here.peak() - peak < 8 * MIB, "contract 7: a slow compositor costs memory")
        guest.host.paused = False
        whole = sent - sent % 12
        here.until(lambda: len(guest.host.calls("wl_surface", 7)) >= whole // 12, "the held requests", 30)
        got = [words(item.body)[0] for item in guest.host.calls("wl_surface", 7)]
        require(got == [number % 1000 for number in range(len(got))], "requests are lost or out of order")


def check_slow_compositor_descriptors(module: ModuleType) -> None:
    """The kernel counts what waits unread for the whole user, so little waits at the compositor."""
    with world() as here:
        guest = here.client()
        shm = guest.bind("wl_shm")
        here.sync(guest)
        guest.host.paused = True
        sent: list[int] = []
        while len(sent) < 500 and select.select([], [guest.sock], [], 0.5)[1]:
            pool = guest.new()
            fd = temporary_file(b"pool %d" % pool)
            guest.send(message(shm, 0, pool, 4096), [fd])
            os.close(fd)
            sent.append(pool)
            here.turn(0)
        here.process.send_signal(signal.SIGSTOP)
        try:
            while select.select([guest.host.sock], [], [], 0)[0]:
                for received in guest.host.pump():
                    guest.host.answer(received, here.shown)
            waiting = sum(len(fds) for end, fds in guest.host.arrivals)
        finally:
            here.process.send_signal(signal.SIGCONT)
        require(0 < waiting <= module.MAX_UNREAD_DESCRIPTORS,
                f"contract 7: {waiting} descriptors wait at a compositor that does not read")
        spent = cpu_seconds(here)
        time.sleep(0.5)
        require(cpu_seconds(here) - spent < 0.25, "contract 7: the filter spins while the compositor is behind")
        guest.host.paused = False
        here.until(lambda: len(guest.host.calls("wl_shm", 0)) == len(sent), "the held pools", 30)
        for received, pool in zip(guest.host.calls("wl_shm", 0), sent):
            require(words(received.body)[0] == pool
                    and [content(fd) for fd in guest.host.own(received)] == [b"pool %d" % pool],
                    "contract 6: a held descriptor does not arrive with its own message")


def cpu_seconds(here: World) -> float:
    fields = Path(f"/proc/{here.process.pid}/stat").read_text().rpartition(")")[2].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


def check_compositor_end() -> None:
    with world() as here:
        guest, witness = here.client(), here.client()
        guest.host.send(message(DISPLAY, 0, DISPLAY, 1, text("the last words")))
        guest.host.sock.close()
        guest.host.closed = True
        here.until(lambda: guest.closed, "a client outlives its connection to the compositor")
        require(b"the last words" in b"".join(item.body for item in guest.events(DISPLAY, 0)), "the compositor's error is lost")
        here.sync(witness)


def check_life() -> None:
    with world() as here:
        mode = here.path.lstat().st_mode
        require(stat.S_ISSOCK(mode) and stat.S_IMODE(mode) == 0o600, f"the socket is {stat.filemode(mode)}")
        baseline = here.descriptors()
        first, second = here.desktop(), here.desktop()
        first.copy(["text/plain"])
        here.sync(first)
        here.until(lambda: second.selections(), "the copy")
        second.send(b"\1", [first.sock.fileno()] * 20)
        first.close()
        here.guests.remove(first)
        here.turn(0.1)
        second.close()
        here.guests.remove(second)
        here.until(lambda: here.descriptors() == baseline, "contract 8: a client that left keeps descriptors open")

        # A new client within the ten seconds starts them again.
        pause = time.monotonic() + 6
        while time.monotonic() < pause:
            here.turn(0.1)
        third = here.client()
        pause = time.monotonic() + 6
        while time.monotonic() < pause:
            here.turn(0.1)
        here.sync(third)
        third.close()
        here.guests.remove(third)
        left = time.monotonic()
        require(here.ended(30) == 0, "contract 8: the filter does not end by itself")
        waited = time.monotonic() - left
        require(waited > 9, f"contract 8: the filter ends {waited:.1f} s after the last client")
        require(not here.path.exists(), "contract 8: the socket is still there")
        require(here.process.stdout.read() == b"", "the filter says more than ready")

    # A filter that nobody ever uses does not stay for ever; the wait is shortened here.
    with world(LOAD + "m.FIRST_CLIENT_SECONDS = 1\nsys.exit(m.main())") as here:
        require(here.ended(20) == 0 and not here.path.exists(), "a filter that nobody uses stays")

    # Another file at that path is not the filter's to remove.
    with world() as here:
        here.path.unlink()
        here.path.write_text("other")
        here.process.send_signal(signal.SIGTERM)
        require(here.ended(10) == 0 and here.path.exists() and here.path.read_text() == "other",
                "the filter removes a file it did not make")
        here.path.unlink()


def check_start_refusals() -> None:
    with tempfile.TemporaryDirectory(prefix="gaf-") as name:
        base = Path(name)
        private, shared = base / "private", base / "shared"
        private.mkdir(mode=0o700)
        shared.mkdir()
        shared.chmod(0o750)
        (base / "link").symlink_to(private)
        (private / "taken").write_text("")
        good = {"XDG_RUNTIME_DIR": str(base), "WAYLAND_DISPLAY": "compositor"}
        for what, arguments, environment in (
                ("no socket", [], good),
                ("two sockets", ["--socket", str(private / "a"), "--socket", str(private / "b")], good),
                ("a relative path", ["--socket", "wayland-0"], good),
                ("a directory others can enter", ["--socket", str(shared / "a")], good),
                ("a directory behind a link", ["--socket", str(base / "link/a")], good),
                ("no directory", ["--socket", str(base / "none/a")], good),
                ("a path in use", ["--socket", str(private / "taken")], good),
                ("no compositor name", ["--socket", str(private / "a")], {"XDG_RUNTIME_DIR": str(base)}),
                ("no runtime directory", ["--socket", str(private / "a")], {"WAYLAND_DISPLAY": "compositor"})):
            try:
                result = subprocess.run([sys.executable, "-I", "-B", str(FILTER), *arguments], cwd=base,
                                        env=environment, capture_output=True, text=True, timeout=10, check=False)
            except subprocess.TimeoutExpired as error:
                raise AssertionError(f"the filter starts with {what}") from error
            require(result.returncode != 0 and "ready" not in result.stdout, f"the filter starts with {what}")
            require("Traceback" not in result.stderr and result.stderr, f"{what}: {result.stderr!r}")
        require(sorted(path.name for path in private.iterdir()) == ["taken"], "a refused start leaves a file")


def check_table(module: ModuleType) -> str:
    """The table against the files the desktop's own libraries are made from."""
    require(set(module.ALLOWED) == set(NUMBER), "the allowlist is not the reviewed one")
    creators = [(name, event.name) for name, interface in module.PROTOCOL.items()
                for event in interface.events if any(kind.startswith("new") for kind in event.arguments)]
    require(creators == [("wl_data_device", "data_offer")],
            f"another event creates an object, so the numbers are not the filter's alone: {creators}")
    carriers = [(name, request.name) for name, interface in module.PROTOCOL.items()
                for request in interface.requests if "fd" in request.arguments]
    require(sorted(carriers) == [("wl_data_offer", "receive"), ("wl_shm", "create_pool")],
            f"another request carries a descriptor: {carriers}")

    protocols = Path("/usr/share/wayland-protocols")
    installed: dict[str, ElementTree.Element] = {}
    for path in (Path("/usr/share/wayland/wayland.xml"), *sorted(protocols.glob("*/*/*.xml"))):
        if path.is_file():
            for element in ElementTree.parse(path).getroot().iter("interface"):
                installed.setdefault(element.get("name", ""), element)
    compared = 0
    for name, interface in module.PROTOCOL.items():
        element = installed.get(name)
        if element is None or int(element.get("version", "0")) < interface.version:
            continue
        compared += 1
        for tag, ours in (("request", interface.requests), ("event", interface.events)):
            theirs = []
            for item in element.findall(tag):
                since = int(item.get("since", "1"))
                if since > interface.version:
                    continue
                arguments: list[str] = []
                for argument in item.findall("arg"):
                    kind, of = argument.get("type", ""), argument.get("interface")
                    optional = "?" if argument.get("allow-null") == "true" else ""
                    if kind == "new_id":
                        arguments += [f"new:{of}"] if of else ["string", "uint", "new"]
                    else:
                        arguments.append(((of or "any") if kind == "object" else kind) + optional)
                theirs.append((item.get("name"), since, item.get("type") == "destructor", tuple(arguments)))
            require([(m.name, m.since, m.destructor, m.arguments) for m in ours] == theirs,
                    f"the {tag}s of {name} are not those of the installed Wayland files")
    return f"{compared} of {len(module.PROTOCOL)} interfaces compared with the installed Wayland files"


def check_standalone() -> None:
    tree = ast.parse(FILTER.read_text(encoding="utf-8"))
    names = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
             for alias in node.names}
    names |= {(node.module or "").split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    require(names <= set(sys.stdlib_module_names), f"the filter imports {names - set(sys.stdlib_module_names)}")


def main() -> int:
    module = load_filter()
    check_standalone()
    compared = check_table(module)
    check_start_refusals()
    check_allowlist(module)
    check_bind()
    check_host_to_guest()
    check_guest_to_host()
    check_clipboard()
    check_descriptors()
    check_malformed(module)
    check_floods(module)
    check_neighbours(module)
    check_prompt_reader()
    check_descriptor_room(module)
    check_no_descriptor_left()
    check_departed_owners()
    check_slow_compositor()
    check_slow_compositor_descriptors(module)
    check_compositor_end()
    check_life()
    print(f"guest application filter contract: OK ({compared})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
