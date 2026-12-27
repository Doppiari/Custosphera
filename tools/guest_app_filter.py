#!/usr/bin/env python3
"""Let one Machine's windows draw and type on the host, and nothing else.

    WAYLAND_DISPLAY=wayland-1 python3 -I -B guest_app_filter.py --socket PATH

This stands between Waypipe, which repeats what a Machine's applications say,
and the host's compositor (ADR 0041). One process serves one Machine. For each
client on PATH it holds one connection to the compositor, reads every message
in both directions and passes on only what the table below describes.

* Allowlist: only the interfaces in ALLOWED are announced, at a version whose
  messages are in PROTOCOL. A bind to anything else closes that client.
* Clipboard: the last copy of any client is offered to all of them, and a paste
  goes straight to the client that owns the copy. The compositor never hears of
  a copy, its types or a drag. An offer that the compositor makes is destroyed
  here, and the guest never hears of it.
* Object numbers: a client's numbers are the same on both sides, because the
  compositor refuses a gap. A copy is therefore created there too, but empty and
  never used. No other message on the list lets the compositor create objects,
  so the numbers from SERVER_NUMBERS on that a client sees are this program's.
* Descriptors travel beside the bytes and belong to messages in order. Each one
  is sent with the message it belongs to.
* A client that breaks a rule or passes a bound is closed. The others go on.

A title and an application name are the guest's own words. They pass unchanged
and say nothing about where a window comes from.

It says "ready" once PATH accepts connections. It ends when no client is left
for IDLE_SECONDS, or on SIGTERM, SIGINT or SIGHUP, and removes PATH.
"""

from __future__ import annotations

import argparse
import array
import contextlib
import fcntl
import itertools
import os
import resource
import selectors
import signal
import socket
import stat
import struct
import sys
import termios
import time
from collections import deque
from collections.abc import Callable
from typing import Any, NamedTuple

# What a client is told about, when the compositor offers it.
ALLOWED = (
    "wl_compositor", "wl_subcompositor", "wl_shm", "wl_seat", "wl_output", "xdg_wm_base",
    "wp_viewporter", "wp_fractional_scale_manager_v1", "wp_cursor_shape_manager_v1",
    "zxdg_decoration_manager_v1", "wp_single_pixel_buffer_manager_v1", "wp_presentation",
    "zxdg_output_manager_v1", "wl_data_device_manager",
)

# The allowed interfaces and the ones they create, from the Wayland protocol
# files. A line without indent is an interface and the highest version known
# here. Under it, in the order that gives them their numbers, are its requests
# (>) and its events (<). "@" is the version a message came with, "!" ends the
# object, "?" may be null, and "new:" creates an object. The contract compares
# this table with the installed files.
TABLE = """
wl_display 1
  > sync new:wl_callback
  > get_registry new:wl_registry
  < error any uint string
  < delete_id uint
wl_registry 1
  > bind uint string uint new
  < global uint string uint
  < global_remove uint
wl_callback 1
  < done! uint
wl_compositor 7
  > create_surface new:wl_surface
  > create_region new:wl_region
  > release@7!
wl_surface 7
  > destroy!
  > attach wl_buffer? int int
  > damage int int int int
  > frame new:wl_callback
  > set_opaque_region wl_region?
  > set_input_region wl_region?
  > commit
  > set_buffer_transform@2 int
  > set_buffer_scale@3 int
  > damage_buffer@4 int int int int
  > offset@5 int int
  > get_release@7 new:wl_callback
  < enter wl_output
  < leave wl_output
  < preferred_buffer_scale@6 int
  < preferred_buffer_transform@6 uint
wl_region 7
  > destroy!
  > add int int int int
  > subtract int int int int
wl_subcompositor 1
  > destroy!
  > get_subsurface new:wl_subsurface wl_surface wl_surface
wl_subsurface 1
  > destroy!
  > set_position int int
  > place_above wl_surface
  > place_below wl_surface
  > set_sync
  > set_desync
wl_shm 3
  > create_pool new:wl_shm_pool fd int
  > release@2!
  < format uint
wl_shm_pool 3
  > create_buffer new:wl_buffer int int int int uint
  > destroy!
  > resize int
wl_buffer 1
  > destroy!
  < release
wl_seat 11
  > get_pointer new:wl_pointer
  > get_keyboard new:wl_keyboard
  > get_touch new:wl_touch
  > release@5!
  < capabilities uint
  < name@2 string
wl_pointer 11
  > set_cursor uint wl_surface? int int
  > release@3!
  < enter uint wl_surface fixed fixed
  < leave uint wl_surface
  < motion uint fixed fixed
  < button uint uint uint uint
  < axis uint uint fixed
  < frame@5
  < axis_source@5 uint
  < axis_stop@5 uint uint
  < axis_discrete@5 uint int
  < axis_value120@8 uint int
  < axis_relative_direction@9 uint uint
  < warp@11 fixed fixed
wl_keyboard 11
  > release@3!
  < keymap uint fd uint
  < enter uint wl_surface array
  < leave uint wl_surface
  < key uint uint uint uint
  < modifiers uint uint uint uint uint
  < repeat_info@4 int int
wl_touch 11
  > release@3!
  < down uint uint wl_surface int fixed fixed
  < up uint uint int
  < motion uint int fixed fixed
  < frame
  < cancel
  < shape@6 int fixed fixed
  < orientation@6 int fixed
wl_output 4
  > release@3!
  < geometry int int int int int string string int
  < mode uint int int int
  < done@2
  < scale@2 int
  < name@4 string
  < description@4 string
xdg_wm_base 7
  > destroy!
  > create_positioner new:xdg_positioner
  > get_xdg_surface new:xdg_surface wl_surface
  > pong uint
  < ping uint
xdg_positioner 7
  > destroy!
  > set_size int int
  > set_anchor_rect int int int int
  > set_anchor uint
  > set_gravity uint
  > set_constraint_adjustment uint
  > set_offset int int
  > set_reactive@3
  > set_parent_size@3 int int
  > set_parent_configure@3 uint
xdg_surface 7
  > destroy!
  > get_toplevel new:xdg_toplevel
  > get_popup new:xdg_popup xdg_surface? xdg_positioner
  > set_window_geometry int int int int
  > ack_configure uint
  < configure uint
xdg_toplevel 7
  > destroy!
  > set_parent xdg_toplevel?
  > set_title string
  > set_app_id string
  > show_window_menu wl_seat uint int int
  > move wl_seat uint
  > resize wl_seat uint uint
  > set_max_size int int
  > set_min_size int int
  > set_maximized
  > unset_maximized
  > set_fullscreen wl_output?
  > unset_fullscreen
  > set_minimized
  < configure int int array
  < close
  < configure_bounds@4 int int
  < wm_capabilities@5 array
xdg_popup 7
  > destroy!
  > grab wl_seat uint
  > reposition@3 xdg_positioner uint
  < configure int int int int
  < popup_done
  < repositioned@3 uint
wp_viewporter 1
  > destroy!
  > get_viewport new:wp_viewport wl_surface
wp_viewport 1
  > destroy!
  > set_source fixed fixed fixed fixed
  > set_destination int int
wp_fractional_scale_manager_v1 1
  > destroy!
  > get_fractional_scale new:wp_fractional_scale_v1 wl_surface
wp_fractional_scale_v1 1
  > destroy!
  < preferred_scale uint
wp_cursor_shape_manager_v1 2
  > destroy!
  > get_pointer new:wp_cursor_shape_device_v1 wl_pointer
  > get_tablet_tool_v2 new:wp_cursor_shape_device_v1 zwp_tablet_tool_v2
wp_cursor_shape_device_v1 2
  > destroy!
  > set_shape uint uint
zxdg_decoration_manager_v1 2
  > destroy!
  > get_toplevel_decoration new:zxdg_toplevel_decoration_v1 xdg_toplevel
zxdg_toplevel_decoration_v1 2
  > destroy!
  > set_mode uint
  > unset_mode
  < configure uint
wp_single_pixel_buffer_manager_v1 1
  > destroy!
  > create_u32_rgba_buffer new:wl_buffer uint uint uint uint
wp_presentation 2
  > destroy!
  > feedback wl_surface new:wp_presentation_feedback
  < clock_id uint
wp_presentation_feedback 2
  < sync_output wl_output
  < presented! uint uint uint uint uint uint uint
  < discarded!
zxdg_output_manager_v1 3
  > destroy!
  > get_xdg_output new:zxdg_output_v1 wl_output
zxdg_output_v1 3
  > destroy!
  < logical_position int int
  < logical_size int int
  < done
  < name@2 string
  < description@2 string
wl_data_device_manager 4
  > create_data_source new:wl_data_source
  > get_data_device new:wl_data_device wl_seat
  > release@4!
wl_data_device 4
  > start_drag wl_data_source? wl_surface wl_surface? uint
  > set_selection wl_data_source? uint
  > release@2!
  < data_offer new:wl_data_offer
  < enter uint wl_surface fixed fixed wl_data_offer?
  < leave
  < motion uint fixed fixed
  < drop
  < selection wl_data_offer?
wl_data_source 4
  > offer string
  > destroy!
  > set_actions@3 uint
  < target string?
  < send string fd
  < cancelled
  < dnd_drop_performed@3
  < dnd_finished@3
  < action@3 uint
wl_data_offer 4
  > accept uint string?
  > receive string fd
  > destroy!
  > finish@3
  > set_actions@3 uint uint
  < offer string
  < source_actions@3 uint
  < action@3 uint
"""

# With its defaults the reference library accepts no larger message, in either
# direction, and sends no more descriptors at once. Hyprland takes longer ones,
# but an application that needs them fails on other compositors too.
MAX_MESSAGE = 4096
BATCH_DESCRIPTORS = 28

MAX_CLIENTS = 48
MAX_DESCRIPTORS = 64  # held for one client, in both directions
# Sent to an end that has not read them. The kernel counts these for the whole user,
# so a client past it is closed, and for the compositor the next ones wait here.
MAX_UNREAD_DESCRIPTORS = 16
RETRY_SECONDS = 0.01  # nothing says when the compositor has read them
MAX_OBJECTS = 16384
MAX_SOURCES = 64
MAX_DEVICES = 8
MAX_TYPES = 128
MAX_TYPE_LENGTH = 256
MAX_OFFERS = 16  # not destroyed yet; the next copy waits, nobody is closed
MAX_QUEUE = 1024 * 1024
HOLD_QUEUE = 64 * 1024  # above it a client, or the next copy for it, waits
READ_SIZE = 64 * 1024
MAX_NOTES = 100

IDLE_SECONDS = 10
# Between "ready" and the first client an application starts over SSH.
FIRST_CLIENT_SECONDS = 120

HEADER = struct.Struct("=II")
WORD = struct.Struct("=I")
DISPLAY = 1
SERVER_NUMBERS = 0xFF000000
READ, WRITE = selectors.EVENT_READ, selectors.EVENT_WRITE


class Refused(Exception):
    """A rule is broken: this connection ends. The text never quotes the guest."""


class Message(NamedTuple):
    name: str
    since: int
    destructor: bool
    arguments: tuple[str, ...]


class Interface(NamedTuple):
    version: int
    requests: list[Message]
    events: list[Message]


def parse_table(table: str) -> dict[str, Interface]:
    protocol: dict[str, Interface] = {}
    current = Interface(0, [], [])
    for line in filter(None, table.splitlines()):
        first, *rest = line.split()
        if first in "<>":
            name, _at, since = rest[0].rstrip("!").partition("@")
            entry = Message(name, int(since or 1), rest[0].endswith("!"), tuple(rest[1:]))
            (current.requests if first == ">" else current.events).append(entry)
        else:
            current = protocol[first] = Interface(int(rest[0]), [], [])
    return protocol


PROTOCOL = parse_table(TABLE)


def event(interface: str, name: str) -> int:
    return next(number for number, entry in enumerate(PROTOCOL[interface].events) if entry.name == name)


OFFER_DESTROY = next(number for number, entry in enumerate(PROTOCOL["wl_data_offer"].requests)
                     if entry.name == "destroy")
GLOBAL = event("wl_registry", "global")
DATA_OFFER = event("wl_data_device", "data_offer")
SELECTION = event("wl_data_device", "selection")
OFFER_TYPE = event("wl_data_offer", "offer")
SOURCE_SEND = event("wl_data_source", "send")
SOURCE_CANCELLED = event("wl_data_source", "cancelled")


def encode(target: int, opcode: int, *arguments: int | bytes) -> bytes:
    body = b""
    for argument in arguments:
        if isinstance(argument, bytes):
            body += WORD.pack(len(argument) + 1) + argument + bytes(4 - len(argument) % 4)
        else:
            body += WORD.pack(argument)
    return HEADER.pack(target, (HEADER.size + len(body)) << 16 | opcode) + body


def decode(entry: Message, raw: bytes) -> list[Any]:
    """One value for each argument; None for a descriptor and for a null string."""
    values: list[Any] = []
    at = HEADER.size
    for kind in entry.arguments:
        if kind == "fd":
            values.append(None)
            continue
        if at + 4 > len(raw):
            raise Refused("a message is shorter than its arguments")
        value: Any = WORD.unpack_from(raw, at)[0]
        at += 4
        if kind in ("string", "string?", "array"):
            content = raw[at:at + value]
            at += (value + 3) // 4 * 4
            if at > len(raw):
                raise Refused("a string is longer than its message")
            if kind == "array":
                value = content
            elif content:
                if content.find(0) != len(content) - 1:
                    raise Refused("a string does not end where it says")
                value = content[:-1]
            elif kind == "string":
                raise Refused("a string is missing")
            else:
                value = None
        values.append(value)
    if at != len(raw):
        raise Refused("a message is longer than its arguments")
    return values


def close_all(descriptors: list[int] | deque[int]) -> None:
    for descriptor in descriptors:
        os.close(descriptor)
    descriptors.clear()


class Wire:
    """One socket: whole messages in, whole messages out, each with its descriptors."""

    def __init__(self, sock: socket.socket, patient: bool = False) -> None:
        sock.setblocking(False)
        self.sock = sock
        # Whether descriptors wait here until the other end has read the earlier ones.
        self.patient = patient
        self.waiting = False
        self.input = bytearray()
        self.descriptors: deque[int] = deque()
        # Pieces to write. Only a piece that is one message carries descriptors.
        self.output: deque[tuple[bytearray, list[int]]] = deque()
        self.queued = 0
        self.sending = 0
        self.unread = 0
        self.deaf = False
        self.watched = 0

    def receive(self) -> bool:
        """Read once; False when the other end has closed."""
        try:
            data, extra, flags, _address = self.sock.recvmsg(
                READ_SIZE, socket.CMSG_SPACE(BATCH_DESCRIPTORS * 4), socket.MSG_CMSG_CLOEXEC)
        except BlockingIOError:
            return True
        except ConnectionResetError:
            return False
        for level, kind, content in extra:
            if (level, kind) == (socket.SOL_SOCKET, socket.SCM_RIGHTS):
                numbers = array.array("i")
                numbers.frombytes(content[:len(content) - len(content) % numbers.itemsize])
                self.descriptors.extend(numbers)
        if flags & socket.MSG_CTRUNC:
            raise Refused("too many descriptors at once")
        self.input += data
        return bool(data)

    def next(self) -> bytes | None:
        """The next message that has arrived whole."""
        if len(self.input) < HEADER.size:
            return None
        size = HEADER.unpack_from(self.input)[1] >> 16
        if size < HEADER.size or size % 4 or size > MAX_MESSAGE:
            raise Refused("a message has a size that is not allowed")
        if len(self.input) < size:
            return None
        raw = bytes(self.input[:size])
        del self.input[:size]
        return raw

    def take(self, entry: Message) -> list[int]:
        """The descriptors of this message: the oldest ones that arrived."""
        count = entry.arguments.count("fd")
        if count > len(self.descriptors):
            raise Refused("a message comes without its descriptor")
        return [self.descriptors.popleft() for _ in range(count)]

    def send(self, raw: bytes, descriptors: list[int] | None = None) -> None:
        """Queue one message. The descriptors are this object's from here on."""
        if self.deaf:
            close_all(descriptors or [])
            return
        if descriptors or not self.output or self.output[-1][1]:
            self.output.append((bytearray(raw), descriptors or []))
            self.sending += len(descriptors or [])
        else:
            self.output[-1][0].extend(raw)
        self.queued += len(raw)

    def read_by_peer(self) -> bool:
        """Whether the other end has read everything written so far."""
        return fcntl.ioctl(self.sock, termios.TIOCOUTQ, bytes(4)) == bytes(4)

    def flush(self) -> None:
        # Asked before anything is written: right after a write the answer is always no.
        if self.unread and self.read_by_peer():
            self.unread = 0
        self.waiting = False
        while self.output:
            data, descriptors = self.output[0]
            if descriptors and self.patient and self.unread + len(descriptors) > MAX_UNREAD_DESCRIPTORS:
                self.waiting = True
                return
            extra = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", descriptors))] if descriptors else []
            try:
                sent = self.sock.sendmsg([data], extra)
            except BlockingIOError:
                return
            except (BrokenPipeError, ConnectionResetError):
                # What the other end said before it closed is still to be read.
                self.discard()
                self.deaf = True
                return
            except OSError as error:
                raise Refused(f"a message cannot be written: {error.strerror}") from error
            self.sending -= len(descriptors)
            self.unread += len(descriptors)
            close_all(descriptors)
            del data[:sent]
            self.queued -= sent
            if not data:
                self.output.popleft()

    def discard(self) -> None:
        for _data, descriptors in self.output:
            close_all(descriptors)
        self.output.clear()
        self.queued = self.sending = 0
        self.waiting = False

    def close(self) -> None:
        self.discard()
        close_all(self.descriptors)
        self.sock.close()


class Object:
    """An object the client made. It stays, dead, until the compositor frees its number."""

    __slots__ = ("dead", "interface", "version")

    def __init__(self, interface: str, version: int) -> None:
        self.interface = interface
        self.version = version
        self.dead = False


class Source:
    """Something a client can copy, or has copied."""

    def __init__(self, owner: Client, number: int) -> None:
        self.owner = owner
        self.number = number
        self.types: list[bytes] = []
        self.alive = True

    def end(self) -> None:
        self.alive = False
        self.types.clear()


class Offer(NamedTuple):
    """A copy as one client sees it."""

    source: Source
    version: int


class Client:
    """One application of the Machine and its own connection to the compositor."""

    def __init__(self, program: Filter, guest: Wire, host: Wire) -> None:
        self.program = program
        self.guest = guest
        self.host = host
        self.objects = {DISPLAY: Object("wl_display", 1)}
        self.globals: dict[int, tuple[bytes, int]] = {}
        self.sources: dict[int, Source] = {}
        self.offers: dict[int, Offer] = {}
        # Each data device, and whether it has still to hear of the last copy.
        self.devices: dict[int, bool] = {}
        self.host_offers: set[int] = set()
        self.leaving: str | None = None

    def leave(self, reason: str = "") -> None:
        if self.leaving is None:
            self.leaving = reason

    def ready(self, wire: Wire) -> None:
        """Something arrived on this wire: read once and handle what is whole."""
        try:
            if not wire.receive():
                self.leave()
                return
            handle = self.from_guest if wire is self.guest else self.from_host
            while (raw := wire.next()) is not None:
                handle(raw)
        except Refused as error:
            self.leave(str(error) if wire is self.guest else f"from the compositor: {error}")

    def settle(self) -> None:
        """Write what can be written, then judge the bounds."""
        try:
            for number, waiting in self.devices.items():
                if waiting:
                    self.present(number)
            self.guest.flush()
            self.host.flush()
        except Refused as error:
            self.leave(str(error))
        held = sum(len(wire.descriptors) + wire.sending for wire in (self.guest, self.host))
        if held > MAX_DESCRIPTORS:
            self.leave("too many descriptors are held")
        if self.guest.queued > MAX_QUEUE or self.guest.unread > MAX_UNREAD_DESCRIPTORS:
            self.leave("it does not read what it is sent")
        if self.host.queued > MAX_QUEUE:
            self.leave("the compositor does not read")

    # --- from the guest ---------------------------------------------------

    def from_guest(self, raw: bytes) -> None:
        target, word = HEADER.unpack_from(raw)
        if target in self.offers:
            known = Object("wl_data_offer", self.offers[target].version)
        elif target in self.objects and not self.objects[target].dead:
            known = self.objects[target]
        else:
            raise Refused("a request names an object that does not exist")
        requests = PROTOCOL[known.interface].requests
        opcode = word & 0xFFFF
        if opcode >= len(requests) or requests[opcode].since > known.version:
            raise Refused("a request does not exist")
        entry = requests[opcode]
        values = decode(entry, raw)
        for kind, value in zip(entry.arguments, values):
            if kind.startswith("new:"):
                self.create(value, kind[4:], known.version)
            elif kind.rstrip("?") not in ("int", "uint", "fixed", "string", "array", "fd", "new"):
                self.check_object(kind, value)
        descriptors = self.guest.take(entry)
        if known.interface.startswith("wl_data_") or known.interface == "wl_registry":
            passes = self.ANSWERS[known.interface, entry.name](self, target, values, descriptors)
        else:
            passes = True
        if entry.destructor:
            known.dead = True
        if passes:
            self.host.send(raw, descriptors)

    def create(self, number: int, interface: str, version: int) -> None:
        if not 0 < number < SERVER_NUMBERS or number in self.objects:
            raise Refused("a new object has a number that is not free")
        if len(self.objects) >= MAX_OBJECTS:
            raise Refused("too many objects")
        self.objects[number] = Object(interface, version)

    def check_object(self, kind: str, number: int) -> None:
        if number == 0 and kind.endswith("?"):
            return
        known = self.objects.get(number)
        if known is None or known.dead or known.interface != kind.rstrip("?"):
            raise Refused("a request has an object of another kind")

    # Each answer says whether the compositor gets the request too.

    def bind(self, _target: int, values: list[Any], _descriptors: list[int]) -> bool:
        name, interface, version, number = values
        shown, highest = self.globals.get(name, (b"", 0))
        if interface != shown or not 1 <= version <= highest:
            raise Refused("a bind to something that was not announced")
        self.create(number, shown.decode(), version)
        return True

    def create_source(self, _target: int, values: list[Any], _descriptors: list[int]) -> bool:
        if len(self.sources) >= MAX_SOURCES:
            raise Refused("too many copies are prepared")
        self.sources[values[0]] = Source(self, values[0])
        return True

    def create_device(self, _target: int, values: list[Any], _descriptors: list[int]) -> bool:
        if len(self.devices) >= MAX_DEVICES:
            raise Refused("too many data devices")
        self.devices[values[0]] = self.program.selection is not None
        return True

    def release_manager(self, _target: int, _values: list[Any], _descriptors: list[int]) -> bool:
        return True

    def release_device(self, target: int, _values: list[Any], _descriptors: list[int]) -> bool:
        del self.devices[target]
        return True

    def offer_type(self, target: int, values: list[Any], _descriptors: list[int]) -> bool:
        types = self.sources[target].types
        if len(values[0]) > MAX_TYPE_LENGTH:
            raise Refused("a copy has a type with a name that is too long")
        if values[0] not in types:
            types.append(values[0])
        if len(types) > MAX_TYPES:
            raise Refused("a copy has too many types")
        return False

    def destroy_source(self, target: int, _values: list[Any], _descriptors: list[int]) -> bool:
        source = self.sources.pop(target)
        source.end()
        if self.program.selection is source:
            self.program.select(None)
        return True

    def set_selection(self, _target: int, values: list[Any], _descriptors: list[int]) -> bool:
        self.program.select(self.sources[values[0]] if values[0] else None)
        return False

    def start_drag(self, _target: int, values: list[Any], _descriptors: list[int]) -> bool:
        """No drag starts. The client learns that it is over, or it would wait for its end."""
        source = self.sources.get(values[0])
        if source is not None and source is not self.program.selection and self.objects[source.number].version >= 3:
            self.guest.send(encode(source.number, SOURCE_CANCELLED))
        return False

    def ignore(self, _target: int, _values: list[Any], _descriptors: list[int]) -> bool:
        """What only a drag needs."""
        return False

    def receive_offer(self, target: int, values: list[Any], descriptors: list[int]) -> bool:
        """A paste: the owner of the copy writes to the descriptor by itself."""
        source = self.offers[target].source
        if source.alive and values[0] in source.types and source.owner.takes_paste():
            source.owner.guest.send(encode(source.number, SOURCE_SEND, values[0]), descriptors)
        else:
            close_all(descriptors)
        return False

    def destroy_offer(self, target: int, _values: list[Any], _descriptors: list[int]) -> bool:
        del self.offers[target]
        return False

    ANSWERS: dict[tuple[str, str], Callable[[Client, int, list[Any], list[int]], bool]] = {
        ("wl_registry", "bind"): bind,
        ("wl_data_device_manager", "create_data_source"): create_source,
        ("wl_data_device_manager", "get_data_device"): create_device,
        ("wl_data_device_manager", "release"): release_manager,
        ("wl_data_device", "start_drag"): start_drag,
        ("wl_data_device", "set_selection"): set_selection,
        ("wl_data_device", "release"): release_device,
        ("wl_data_source", "offer"): offer_type,
        ("wl_data_source", "destroy"): destroy_source,
        ("wl_data_source", "set_actions"): ignore,
        ("wl_data_offer", "accept"): ignore,
        ("wl_data_offer", "receive"): receive_offer,
        ("wl_data_offer", "destroy"): destroy_offer,
        ("wl_data_offer", "finish"): ignore,
        ("wl_data_offer", "set_actions"): ignore,
    }

    # --- the Machine's own clipboard --------------------------------------

    def takes_paste(self) -> bool:
        """Whether this owner still answers. Others must not push it over its bound."""
        if self.guest.unread and self.guest.read_by_peer():
            self.guest.unread = 0
        return self.guest.unread + self.guest.sending < MAX_UNREAD_DESCRIPTORS // 2

    def present(self, device: int) -> None:
        """Tell this data device what the last copy is, or that there is none."""
        source = self.program.selection
        if self.guest.queued > HOLD_QUEUE or (source and len(self.offers) >= MAX_OFFERS):
            self.devices[device] = True
            return
        self.devices[device] = False
        number = 0
        if source:
            # The client's library refuses a gap, so the lowest free number is next.
            number = next(free for free in itertools.count(SERVER_NUMBERS) if free not in self.offers)
            self.offers[number] = Offer(source, self.objects[device].version)
            self.guest.send(encode(device, DATA_OFFER, number))
            for kind in source.types:
                self.guest.send(encode(number, OFFER_TYPE, kind))
        self.guest.send(encode(device, SELECTION, number))

    # --- from the compositor ----------------------------------------------

    def from_host(self, raw: bytes) -> None:
        target, word = HEADER.unpack_from(raw)
        if target in self.host_offers:
            interface = "wl_data_offer"
        elif target in self.objects:
            interface = self.objects[target].interface
        else:
            raise Refused("an event names an object that does not exist")
        events = PROTOCOL[interface].events
        if word & 0xFFFF >= len(events):
            raise Refused("an event does not exist")
        entry = events[word & 0xFFFF]
        values = decode(entry, raw)
        descriptors = self.host.take(entry)
        if interface.startswith("wl_data_"):
            # The host's clipboard, or a drag over the window. It ends here.
            close_all(descriptors)
            if entry.name == "data_offer":
                self.host_offers.add(values[0])
                self.host.send(encode(values[0], OFFER_DESTROY))
            return
        if interface == "wl_registry":
            announced = self.announce(target, entry.name, values)
            if announced is None:
                return
            raw = announced or raw
        elif (interface, entry.name) == ("wl_display", "delete_id"):
            self.objects.pop(values[0], None)
        elif (interface, entry.name) == ("wl_keyboard", "enter"):
            # Compositors offer the clipboard again just before the focus, and
            # some clients forget it when they lose the focus.
            for device, waiting in self.devices.items():
                if waiting or self.program.selection:
                    self.present(device)
        self.guest.send(raw, descriptors)

    def announce(self, registry: int, name: str, values: list[Any]) -> bytes | None:
        """The announcement as the client gets it: None is hidden, empty is unchanged."""
        number = values[0]
        if name == "global_remove":
            # The number stays known: a bind that crossed this on its way is no fault.
            return b"" if number in self.globals else None
        interface, version = values[1], values[2]
        self.globals.pop(number, None)
        if interface not in ALLOWED_NAMES:
            return None
        version = min(version, PROTOCOL[interface.decode()].version)
        self.globals[number] = (interface, version)
        return encode(registry, GLOBAL, number, interface, version)


class Filter:
    """The listening socket and every client on it."""

    def __init__(self, listener: socket.socket, compositor: str, stop: socket.socket) -> None:
        self.listener = listener
        self.compositor = compositor
        self.clients: list[Client] = []
        self.selection: Source | None = None
        self.notes = 0
        self.selector = selectors.DefaultSelector()
        self.selector.register(listener, READ, None)
        self.selector.register(stop, READ, stop)
        self.stop = stop

    def note(self, text: str) -> None:
        """Say why a client was closed, a limited number of times."""
        self.notes += 1
        if self.notes <= MAX_NOTES:
            with contextlib.suppress(OSError):
                print(f"guest_app_filter: {text}", file=sys.stderr, flush=True)

    def select(self, source: Source | None) -> None:
        """This is the last copy now. The clients hear of it when the turn ends."""
        old = self.selection
        if source is old:
            return
        self.selection = source
        if old is not None and old.alive:
            old.owner.guest.send(encode(old.number, SOURCE_CANCELLED))
        for client in self.clients:
            client.devices = dict.fromkeys(client.devices, True)

    def accept(self) -> None:
        try:
            guest, _address = self.listener.accept()
        except (BlockingIOError, ConnectionAbortedError):
            return
        except OSError as error:
            # The system has nothing left to give. The client waits; do not spin meanwhile.
            self.note(f"a client cannot be accepted: {error.strerror}")
            time.sleep(RETRY_SECONDS)
            return
        if len(self.clients) >= MAX_CLIENTS:
            guest.close()
            self.note("a client was refused: there are too many")
            return
        host = None
        try:
            host = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            host.setblocking(False)
            host.connect(self.compositor)
        except OSError as error:
            guest.close()
            if host is not None:
                host.close()
            self.note(f"a client was refused: no connection to the compositor: {error.strerror}")
            return
        self.clients.append(Client(self, Wire(guest), Wire(host, patient=True)))

    def drop(self, client: Client) -> None:
        self.clients.remove(client)
        if client.leaving:
            self.note(f"a client was closed: {client.leaving}")
        for source in client.sources.values():
            source.end()
        if self.selection is not None and self.selection.owner is client:
            self.select(None)
        for wire in (client.guest, client.host):
            with contextlib.suppress(Refused):
                wire.flush()
            self.watch(client, wire, 0)
            wire.close()
        # An offer that another client keeps still leads here. It must hold little.
        for kept in (client.objects, client.globals, client.sources, client.offers, client.devices):
            kept.clear()

    def watch(self, client: Client, wire: Wire, events: int) -> None:
        if events == wire.watched:
            return
        if not wire.watched:
            self.selector.register(wire.sock, events, (client, wire))
        elif events:
            self.selector.modify(wire.sock, events, (client, wire))
        else:
            self.selector.unregister(wire.sock)
        wire.watched = events

    def settle(self) -> None:
        """End a turn: write, close who has to leave, and choose what to wait for."""
        changed = True
        while changed:
            changed = False
            for client in list(self.clients):
                client.settle()
                if client.leaving is not None:
                    self.drop(client)
                    changed = True
        for client in self.clients:
            # A compositor that is behind holds its client back; nothing is lost.
            held = client.host.queued > HOLD_QUEUE or client.host.sending
            self.watch(client, client.guest, (0 if held else READ) | (WRITE if client.guest.output else 0))
            writes = client.host.output and not client.host.waiting
            self.watch(client, client.host, READ | (WRITE if writes else 0))

    def run(self) -> None:
        deadline = time.monotonic() + FIRST_CLIENT_SECONDS
        while True:
            wait = None if self.clients else max(0.0, deadline - time.monotonic())
            if any(client.host.waiting for client in self.clients):
                wait = RETRY_SECONDS
            served = bool(self.clients)
            ready = self.selector.select(wait)
            for key, events in ready:
                if key.data is self.stop:
                    return
                if key.data is None:
                    self.accept()
                    served = served or bool(self.clients)
                elif events & READ:
                    client, wire = key.data
                    if client.leaving is None:
                        client.ready(wire)
            self.settle()
            if self.clients:
                continue
            if served:
                deadline = time.monotonic() + IDLE_SECONDS
            elif not ready and time.monotonic() >= deadline:
                return


ALLOWED_NAMES = frozenset(name.encode() for name in ALLOWED)


class StartError(Exception):
    """The filter cannot start as asked."""


def compositor_path(environment: dict[str, str] | os._Environ[str]) -> str:
    name = environment.get("WAYLAND_DISPLAY", "")
    path = os.path.join(environment.get("XDG_RUNTIME_DIR", ""), name)
    if not name or not os.path.isabs(path):
        raise StartError("WAYLAND_DISPLAY and XDG_RUNTIME_DIR do not name a compositor")
    return path


def listen(path: str) -> socket.socket:
    """Create the socket, 0600, in a directory that only this user can enter."""
    if not os.path.isabs(path):
        raise StartError("the socket needs an absolute path")
    directory = os.path.dirname(path)
    try:
        found = os.lstat(directory)
    except OSError as error:
        raise StartError(f"{directory}: {error.strerror}") from error
    if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.geteuid() or stat.S_IMODE(found.st_mode) != 0o700:
        raise StartError(f"{directory} is not a directory of this user with mode 0700")
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    previous = os.umask(0o177)
    try:
        listener.bind(path)
    except OSError as error:
        listener.close()
        raise StartError(f"{path}: {error.strerror or error}") from error
    finally:
        os.umask(previous)
    listener.setblocking(False)
    listener.listen(MAX_CLIENTS)
    return listener


def allow_descriptors() -> None:
    """Make room for every client at its bound, so that none can take another's.

    The bound is judged when a turn ends. Until then each of a client's two sockets
    can bring one batch more.
    """
    needed = 64 + MAX_CLIENTS * (MAX_DESCRIPTORS + 2 * BATCH_DESCRIPTORS + 2)
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if hard != resource.RLIM_INFINITY and hard < needed:
        raise StartError(f"the limit of open files is {hard}; {needed} are needed")
    if soft != resource.RLIM_INFINITY and soft < needed:
        resource.setrlimit(resource.RLIMIT_NOFILE, (needed, hard))


def serve(path: str, compositor: str) -> None:
    allow_descriptors()
    stop, wake = socket.socketpair()
    wake.setblocking(False)
    signal.set_wakeup_fd(wake.fileno(), warn_on_full_buffer=False)
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(number, lambda _number, _frame: None)
    listener = listen(path)
    created = os.lstat(path)
    try:
        program = Filter(listener, compositor, stop)
        print("ready", flush=True)
        program.run()
    finally:
        # Only the socket made here: something else may have its name by now.
        with contextlib.suppress(FileNotFoundError):
            found = os.lstat(path)
            if (found.st_dev, found.st_ino) == (created.st_dev, created.st_ino):
                os.unlink(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0], allow_abbrev=False)
    parser.add_argument("--socket", action="append", required=True, metavar="PATH", help="the socket to create")
    paths = parser.parse_args().socket
    if len(paths) != 1:
        parser.error("--socket was given more than once")
    try:
        serve(paths[0], compositor_path(os.environ))
    except StartError as error:
        print(f"guest_app_filter: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
