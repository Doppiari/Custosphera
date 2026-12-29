#!/usr/bin/python3 -I
"""Say, for every Machine, whether a copy of it exists.

    sudo custosphera-backup list [--json]

One row per name: every Machine that has a record in the store, and every
libvirt domain that has none. A row never says more than what was found. A
Machine has no copy unless a registered service made an offline backup of
it, and that backup is on the same disk as the Machine and is not encrypted.
A domain without a record is not a Machine of this platform and is named as
not covered. The list ends with what is not covered at all.

It makes, restores and deletes nothing, and it writes nothing: it reads the
settings, the Machine and service records and the names of the service
backup folders, and asks libvirt for the names of its domains. A record is
read without following a link and refused when it says a thing twice, and
every folder on the way to it is opened by itself, never through a link. A
service's backup counts only when the service's record and its Machine's
record agree. A record that cannot be read, or that disagrees with another,
is a row that says so, and a libvirt that does not answer is a line that
says so: the other rows are still printed and the exit status is 2, as it is
for every refusal.

It runs as root, so nothing it runs or imports is taken from the caller: the
interpreter starts isolated, the paths below are fixed, the two modules come
from a folder that only root writes, and virsh gets an environment of its
own.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
import textwrap
from collections.abc import Iterator
from typing import Any, NamedTuple

LIBRARY = "/usr/local/lib/custosphera-backup"
SETTINGS = "/etc/custosphera-backup/store.json"
VIRSH = ("/usr/bin/virsh", "-c", "qemu:///system", "list", "--all", "--name")
# libvirt answers this at once or not at all.
VIRSH_SECONDS = 20
VIRSH_ENVIRONMENT = {"LC_ALL": "C"}

# A folder is opened by itself, never through a link, and a file below it is
# named through the open descriptor, the way the kernel publishes it.
FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
DESCRIPTORS = "/proc/self/fd"

LIFECYCLES = ("permanent", "disposable")
POLICIES = ("none", "manual", "weekly")
# What a service's id and policy may be (tools/service_plan.py).
SERVICE_RE = re.compile(r"svc-[a-z0-9][a-z0-9-]*")
SERVICE_POLICIES = ("manual", "weekly")
# A finished service backup: the UTC identifier its operator gave it. The
# folder being staged ends in .new and is not one.
BACKUP_RE = re.compile(r"[0-9]{8}T[0-9]{6}Z")

NO_COPY = "no copy"
NEVER_COPIED = "never copied, by its policy"
FOREIGN = "not a Machine of this platform: not covered"
UNREADABLE = "unknown: its receipt cannot be read"
UNLISTED = "unknown: its service backups cannot be listed"
CONFLICT = "unknown: its records disagree"
NO_DOMAIN = "; its domain does not exist"
LIBVIRT_SILENT = ("libvirt did not answer: whether a domain exists is not known, and the domains that are "
                  "not Machines of this platform are not listed")
INCOMPLETE = "This list is not complete: read the rows and lines that say why."
NOTHING = "No Machine record and no libvirt domain was found."
NO_RECORD = "No Machine record was found."
WARNING = "A copy on this same disk does not survive a broken or stolen laptop."
NOT_COVERED = ("home folders", "Machine records and specs", "host settings", "Secure Boot keys",
               "the disk's encryption header", "Golden Images", "ISO files")


class Refusal(Exception):
    """Nothing true can be listed."""


class Row(NamedTuple):
    name: str
    kind: str
    says: str
    # The service backup found, or None. Nothing else is ever a copy.
    copy: dict[str, Any] | None
    # Whether libvirt has a domain of this name; None when it did not answer.
    domain: bool | None


def library() -> tuple[Any, Any]:
    """The Machine name rule and the strict receipt reader, from root's folder."""
    # Root importing a module would otherwise leave its bytecode beside it.
    sys.dont_write_bytecode = True
    if LIBRARY not in sys.path:
        sys.path.insert(0, LIBRARY)
    try:
        import guest_plan
        import guest_receipt
    except ImportError as exc:
        raise Refusal(f"its library in {LIBRARY} cannot be loaded ({exc})") from exc
    return guest_plan, guest_receipt


def descend(parent: int | None, names: list[str] | tuple[str, ...]) -> int | None:
    """An open folder, reached one name at a time below ``parent`` (below / without one).

    No link is followed at any step: a name that is a link, or anything but a
    folder, is an OSError. None when a name does not exist. What is listed
    and read afterwards goes through the descriptor, so a name that is
    replaced later does not change what was reached.
    """
    current = os.open("/", FOLDER) if parent is None else os.dup(parent)
    for name in names:
        try:
            below = os.open(name, FOLDER, dir_fd=current)
        except FileNotFoundError:
            return None
        finally:
            os.close(current)
        current = below
    return current


@contextlib.contextmanager
def opened(parent: int | None, names: list[str] | tuple[str, ...]) -> Iterator[int | None]:
    descriptor = descend(parent, names)
    try:
        yield descriptor
    finally:
        if descriptor is not None:
            os.close(descriptor)


def names_in(folder: int) -> list[tuple[str, bool]]:
    """Each name in an open folder, and whether it is itself a folder and not a link."""
    with os.scandir(folder) as found:
        return sorted((entry.name, entry.is_dir(follow_symlinks=False)) for entry in found)


def read_in(reader: Any, folder: int, name: str) -> bytes | None:
    """One file of an open folder, through the strict reader: no link, a regular file, bounded."""
    return reader.read_bytes(f"{DESCRIPTORS}/{folder}/{name}")


class SettingsError(ValueError):
    """What is wrong with the settings file, as the end of a sentence about it."""


def once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise SettingsError("says a thing twice")
    return dict(pairs)


def plain_parts(path: Any) -> list[str] | None:
    """The names of an absolute path written one plain way; None for anything else.

    The rule of the image store's own root: longer than /, no empty, ``.``
    or ``..`` name, no trailing slash. A NUL or a character that is not
    text is no path at all.
    """
    if not isinstance(path, str) or not path.startswith("/") or "\0" in path:
        return None
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        return None
    parts = path.split("/")[1:]
    return None if any(part in ("", ".", "..") for part in parts) else parts


def read_store(reader: Any) -> tuple[str, list[str]]:
    """The Machine store that the settings name, with its names from / down, and nothing else from them."""
    folder_names, name = plain_parts(os.path.dirname(SETTINGS)), os.path.basename(SETTINGS)
    try:
        if folder_names is None:
            raise SettingsError("is not a plain path")
        try:
            with opened(None, folder_names) as folder:
                data = None if folder is None else read_in(reader, folder, name)
        except OSError as exc:
            raise SettingsError(f"is not in a folder that can be opened without following a link ({exc.strerror})") from exc
        if data is None:
            raise SettingsError("does not exist")
        try:
            settings = json.loads(data.decode("utf-8"), object_pairs_hook=once)
        except SettingsError:
            raise
        except (ValueError, RecursionError) as exc:
            raise SettingsError(f"is not JSON ({exc})") from exc
        if not isinstance(settings, dict) or set(settings) != {"store"}:
            raise SettingsError("must name the store and nothing else")
        names = plain_parts(settings["store"])
        if names is None:
            raise SettingsError("must name the store by one plain absolute path")
    except (reader.ReceiptError, SettingsError) as exc:
        # The reader words its refusals the same way: what follows the path.
        raise Refusal(f"its settings cannot be used: {SETTINGS} {exc}") from exc
    return settings["store"], names


def records(reader: Any, root: int, names: tuple[str, ...], what: str) -> dict[str, dict[str, Any] | None]:
    """Every ``<name>.yml`` of a record folder of the store, read strictly; None for one that cannot be read."""
    result: dict[str, dict[str, Any] | None] = {}
    try:
        with opened(root, names) as folder:
            # A store that never held one has no such folder: that is no record, not an error.
            for name, _ in names_in(folder) if folder is not None else []:
                if not name.endswith(".yml"):
                    continue
                try:
                    data = read_in(reader, folder, name)
                    # A record that went away while it was listed is not one that was read.
                    result[name[:-4]] = None if data is None else reader.parse(data)
                except Exception:  # noqa: BLE001 - whatever one record makes the loader raise is that record's row
                    result[name[:-4]] = None
    except OSError as exc:
        # Without the records nobody can tell a Machine from another domain.
        raise Refusal(f"the {what} records in {'/'.join(names)} of the store cannot be listed without "
                      f"following a link ({exc.strerror})") from exc
    return result


def machine_sentence(name: str, record: dict[str, Any] | None, is_name: Any) -> tuple[str, str]:
    """Kind and sentence of a Machine by its own record."""
    if (record is None or not is_name(name) or record.get("name") != name
            or record.get("lifecycle") not in LIFECYCLES or record.get("backup_policy") not in POLICIES):
        return "unknown", UNREADABLE
    if record["lifecycle"] == "disposable" or record["backup_policy"] == "none":
        return "excluded", NEVER_COPIED
    return "machine", NO_COPY


def service_usable(stem: str, record: dict[str, Any] | None, is_name: Any) -> bool:
    """Whether a service record is a registration of the Machine its file is named after.

    The rules a registration is made and counted under: the id is the file's
    name and the Machine's name, the service is registered, and its policy
    is one a service may have.
    """
    return (record is not None and is_name(stem) and SERVICE_RE.fullmatch(stem) is not None
            and record.get("id") == stem and record.get("vm") == stem
            and record.get("registered") is True and record.get("backup_policy") in SERVICE_POLICIES)


def newest_backup(root: int, service: str) -> str | None:
    with opened(root, ("snapshots", "services", service)) as folder:
        found = names_in(folder) if folder is not None else []
    finished = [name for name, is_folder in found if is_folder and BACKUP_RE.fullmatch(name)]
    return max(finished, default=None)


def domain_names() -> set[str] | None:
    """The names of libvirt's domains, or None when it did not say."""
    try:
        done = subprocess.run(list(VIRSH), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, env=dict(VIRSH_ENVIRONMENT),
                              timeout=VIRSH_SECONDS, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    try:
        return {line for line in done.stdout.decode("utf-8").split("\n") if line}
    except UnicodeDecodeError:
        return None


def collect() -> tuple[list[Row], list[str]]:
    """The rows, sorted by name, and the lines that say what could not be asked."""
    guest_plan, reader = library()
    store, names = read_store(reader)
    try:
        with opened(None, names) as root:
            if root is None:
                raise Refusal(f"the Machine store {store} named in {SETTINGS} does not exist")
            return rows_of(guest_plan, reader, root)
    except OSError as exc:
        raise Refusal(f"the Machine store {store} named in {SETTINGS} cannot be opened as a folder "
                      f"without following a link ({exc.strerror})") from exc


def rows_of(guest_plan: Any, reader: Any, root: int) -> tuple[list[Row], list[str]]:
    def is_name(name: str) -> bool:
        return guest_plan.NAME_RE.fullmatch(name) is not None

    machines = records(reader, root, ("state", "vms"), "Machine")
    services = records(reader, root, ("state", "services"), "service")
    # A service record that is no registration of its own Machine makes that
    # Machine unknown. When it names another Machine, it says something of
    # that one too, and it cannot be believed: that one is unknown as well,
    # when it has a record. A name is never a row by such a word alone.
    unusable = {stem for stem, record in services.items() if not service_usable(stem, record, is_name)}
    claimed = {record["vm"] for stem, record in services.items()
               if record is not None and isinstance(record.get("vm"), str)
               and record["vm"] != stem and is_name(record["vm"])}

    def decide(name: str) -> tuple[str, str]:
        if name in unusable:
            return "unknown", UNREADABLE
        if name in claimed:
            return "unknown", CONFLICT
        record, service = machines.get(name), services.get(name)
        if service is None:
            return machine_sentence(name, record, is_name)
        if name not in machines:
            # A service is registered before its Machine is made.
            return "service", NO_COPY
        own = machine_sentence(name, record, is_name)
        if record is None or own[0] == "unknown":
            return "unknown", UNREADABLE
        # A service's Machine is permanent and has the service's own policy:
        # a backup is not counted for a Machine whose record says otherwise.
        if record["lifecycle"] != "permanent" or record["backup_policy"] != service["backup_policy"]:
            return "unknown", CONFLICT
        return "service", NO_COPY

    domains = domain_names()
    rows: list[Row] = []
    for name in sorted({*machines, *services}):
        copy = None
        kind, says = decide(name)
        if kind == "service":
            try:
                backup = newest_backup(root, name)
            except OSError:
                kind, says = "unknown", UNLISTED
            else:
                if backup is not None and name not in machines:
                    # A backup is of a Machine: without that Machine's record it is nobody's.
                    kind, says = "unknown", CONFLICT
                elif backup is not None:
                    # The identifier as its operator wrote it; no file of the backup is opened.
                    day, time = f"{backup[0:4]}-{backup[4:6]}-{backup[6:8]}", f"{backup[9:11]}:{backup[11:13]}:{backup[13:15]}"
                    says = f"service backup of {day} {time} UTC, on this same disk, not encrypted"
                    copy = {"backup": backup, "same_disk": True, "encrypted": False}
        exists = None if domains is None else name in domains
        rows.append(Row(name, kind, says + (NO_DOMAIN if exists is False else ""), copy, exists))
    # Nothing is adopted implicitly: a domain without a record is named, never covered.
    known = {row.name for row in rows}
    rows.extend(Row(name, "foreign", FOREIGN, None, True) for name in (domains or set()) - known)
    return sorted(rows, key=lambda row: row.name), ([] if domains is not None else [LIBVIRT_SILENT])


def shown(name: str) -> str:
    """A name for a terminal of any locale: one that is not plain visible ASCII is quoted and escaped."""
    plain = name.isascii() and name.isprintable() and name == name.strip() and "  " not in name
    return name if name and plain else ascii(name)


def as_text(rows: list[Row], problems: list[str], complete: bool) -> str:
    lines: list[str] = []
    if rows:
        table = [("NAME", "KIND", "COPY"), *((shown(row.name), row.kind, row.says) for row in rows)]
        widths = [max(len(line[column]) for line in table) for column in (0, 1)]
        lines += [f"{name:<{widths[0]}}  {kind:<{widths[1]}}  {says}" for name, kind, says in table]
    else:
        # Without an answer from libvirt nothing is said about its domains here.
        lines.append(NO_RECORD if problems else NOTHING)
    lines.append("")
    lines += problems
    if not complete:
        lines += [INCOMPLETE, ""]
    listed = ", ".join(NOT_COVERED[:-1]) + " and " + NOT_COVERED[-1]
    lines += [WARNING, *textwrap.wrap(f"Not covered at all: {listed}.", width=78)]
    return "\n".join(lines) + "\n"


def as_json(rows: list[Row], problems: list[str], complete: bool) -> str:
    document = {"complete": complete, "rows": [row._asdict() for row in rows], "problems": problems,
                "warning": WARNING, "not_covered": list(NOT_COVERED)}
    return json.dumps(document, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="custosphera-backup",
        description="Say which Machines have a copy and what is not covered. It makes no copy.")
    verbs = parser.add_subparsers(dest="verb", required=True, metavar="verb", title="verbs")
    listing = verbs.add_parser("list", help="one row per Machine and per other libvirt domain")
    listing.add_argument("--json", action="store_true", help="print the same rows as data")
    arguments = parser.parse_args(argv)
    if os.geteuid() != 0:
        print("custosphera-backup: only root can read the Machine records: run it with sudo", file=sys.stderr)
        return 2
    try:
        rows, problems = collect()
    except Refusal as refusal:
        print(f"custosphera-backup: {refusal}", file=sys.stderr)
        return 2
    complete = not problems and all(row.kind != "unknown" for row in rows)
    sys.stdout.write((as_json if arguments.json else as_text)(rows, problems, complete))
    return 0 if complete else 2


if __name__ == "__main__":
    raise SystemExit(main())
