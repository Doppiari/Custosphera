"""What one `virsh event --all` call reported, read from its own output.

The lines follow virsh's C-locale format strings (as carried by virsh 12.7):

    event 'lifecycle' for domain 'NAME': TYPE DETAIL
    event 'reboot' for domain 'NAME'
    event 'OTHER' for domain 'NAME'...
    events received: N

An event is believed only as far as its line states it. A lifecycle or reboot
line delimits the domain name exactly, so its name is reported as data. The
free text of other event kinds can contain quotes and cannot delimit a name:
those report no domain rather than a guess. A line that matches no format is
an "unknown" event with no domain. Nothing here compares two reads.
"""

import re

_STATUS_LINES = (
    re.compile(r"events received: \d+"),
    re.compile(r"event loop timed out"),
    re.compile(r"event loop interrupted"),
)
_LIFECYCLE_PREFIX = "event 'lifecycle' for domain '"
# libvirt's lifecycle details are fixed words such as "Booted", "Destroyed" or
# "API error"; none contains a quote, so the last "': " ends the domain name.
_LIFECYCLE_REST = re.compile(r"(?P<type>[A-Za-z]+) (?P<detail>[^'\x00-\x1f\x7f]+)")
_REBOOT = re.compile(r"event 'reboot' for domain '(?P<domain>.+)'")
_OTHER = re.compile(r"event '(?P<event>[a-z][a-z-]*)' for domain '.*")
_LIFECYCLE_KINDS = {"Started": "started", "Stopped": "stopped"}


def _event(kind, domain=None, event=None, detail=None):
    return {"kind": kind, "domain": domain, "event": event, "detail": detail}


def _unknown():
    return _event("unknown")


def _usable_name(name):
    return bool(name) and not any(ord(char) < 0x20 or ord(char) == 0x7f for char in name)


def parse_line(line):
    if line.startswith(_LIFECYCLE_PREFIX):
        body = line[len(_LIFECYCLE_PREFIX):]
        name, separator, rest = body.rpartition("': ")
        match = _LIFECYCLE_REST.fullmatch(rest) if separator else None
        if match is None or not _usable_name(name):
            return _unknown()
        kind = _LIFECYCLE_KINDS.get(match.group("type"), "other")
        detail = match.group("detail")
        if kind == "other":
            detail = "%s %s" % (match.group("type"), detail)
        return _event(kind, name, "lifecycle", detail)
    match = _REBOOT.fullmatch(line)
    if match is not None:
        name = match.group("domain")
        if not _usable_name(name):
            return _unknown()
        return _event("rebooted", name, "reboot")
    match = _OTHER.fullmatch(line)
    if match is not None and match.group("event") not in ("lifecycle", "reboot"):
        return _event("other", None, match.group("event"))
    return _unknown()


def parse_events(text):
    """Every event line of one successful `virsh event` call, in order.

    A successful call that printed no event line still woke the loop: that
    wake-up is reported as one unknown event, never as a heartbeat.
    """
    events = []
    for raw in text.splitlines():
        line = raw.rstrip("\r")
        if not line.strip():
            continue
        if any(status.fullmatch(line.strip()) for status in _STATUS_LINES):
            continue
        events.append(parse_line(line))
    return events or [_unknown()]
