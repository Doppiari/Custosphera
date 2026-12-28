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
read without following a link and refused when it says a thing twice. A
record that cannot be read is a row that says so, and a libvirt that does
not answer is a line that says so: the other rows are still printed and the
exit status is 2, as it is for every refusal.

It runs as root, so nothing it runs or imports is taken from the caller: the
interpreter starts isolated, the paths below are fixed, the two modules come
from a folder that only root writes, and virsh gets an environment of its
own.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import textwrap
from typing import Any, NamedTuple

LIBRARY = "/usr/local/lib/custosphera-backup"
SETTINGS = "/etc/custosphera-backup/store.json"
VIRSH = ("/usr/bin/virsh", "-c", "qemu:///system", "list", "--all", "--name")
# libvirt answers this at once or not at all.
VIRSH_SECONDS = 20
VIRSH_ENVIRONMENT = {"LC_ALL": "C"}

LIFECYCLES = ("permanent", "disposable")
POLICIES = ("none", "manual", "weekly")
# A finished service backup: the UTC identifier its operator gave it. The
# folder being staged ends in .new and is not one.
BACKUP_RE = re.compile(r"[0-9]{8}T[0-9]{6}Z")

NO_COPY = "no copy"
NEVER_COPIED = "never copied, by its policy"
FOREIGN = "not a Machine of this platform: not covered"
UNREADABLE = "unknown: its receipt cannot be read"
UNLISTED = "unknown: its service backups cannot be listed"
NO_DOMAIN = "; its domain does not exist"
LIBVIRT_SILENT = ("libvirt did not answer: whether a domain exists is not known, and the domains that are "
                  "not Machines of this platform are not listed")
INCOMPLETE = "This list is not complete: read the rows and lines that say why."
NOTHING = "No Machine record and no libvirt domain was found."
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


def effective_uid() -> int:
    return os.geteuid()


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


class SettingsError(ValueError):
    """What is wrong with the settings file, as the end of a sentence about it."""


def once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise SettingsError("says a thing twice")
    return dict(pairs)


def read_store(reader: Any) -> str:
    """The Machine store that the settings name, and nothing else from them."""
    try:
        data = reader.read_bytes(SETTINGS)
        if data is None:
            raise SettingsError("does not exist")
        try:
            settings = json.loads(data.decode("utf-8"), object_pairs_hook=once)
        except SettingsError:
            raise
        except ValueError as exc:
            raise SettingsError(f"is not JSON ({exc})") from exc
        if not isinstance(settings, dict) or set(settings) != {"store"}:
            raise SettingsError("must name the store and nothing else")
        store = settings["store"]
        if not isinstance(store, str) or not os.path.isabs(store) or os.path.normpath(store) != store:
            raise SettingsError("must name the store by one plain absolute path")
    except (reader.ReceiptError, SettingsError) as exc:
        # The reader words its refusals the same way: what follows the path.
        raise Refusal(f"its settings cannot be used: {SETTINGS} {exc}") from exc
    return store


def entries(path: str) -> list[tuple[str, bool]] | None:
    """Each name in a folder and whether it is itself a folder; None without the folder.

    A link is not followed, neither the folder nor what it holds.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    try:
        with os.scandir(descriptor) as found:
            return sorted((entry.name, entry.is_dir(follow_symlinks=False)) for entry in found)
    finally:
        os.close(descriptor)


def records(reader: Any, folder: str, what: str) -> dict[str, dict[str, Any] | None]:
    """Every ``<name>.yml`` of a record folder, read strictly; None for one that cannot be read."""
    try:
        found = entries(folder)
    except OSError as exc:
        # Without the records nobody can tell a Machine from another domain.
        raise Refusal(f"the {what} records in {folder} cannot be listed ({exc.strerror})") from exc
    result: dict[str, dict[str, Any] | None] = {}
    for name, _ in found or []:
        if not name.endswith(".yml"):
            continue
        try:
            data = reader.read_bytes(os.path.join(folder, name))
            # A record that went away while it was listed is not one that was read.
            result[name[:-4]] = None if data is None else reader.parse(data)
        except (ValueError, RecursionError):
            # The reader's own refusal, or a value its YAML loader cannot build.
            result[name[:-4]] = None
    return result


def machine_sentence(name: str, record: dict[str, Any] | None, is_name: Any) -> tuple[str, str]:
    """Kind and sentence of a Machine that is not a service's."""
    if (record is None or not is_name(name) or record.get("name") != name
            or record.get("lifecycle") not in LIFECYCLES or record.get("backup_policy") not in POLICIES):
        return "unknown", UNREADABLE
    if record["lifecycle"] == "disposable" or record["backup_policy"] == "none":
        return "excluded", NEVER_COPIED
    return "machine", NO_COPY


def newest_backup(store: str, service: str) -> str | None:
    found = entries(os.path.join(store, "snapshots", "services", service))
    finished = [name for name, is_folder in found or [] if is_folder and BACKUP_RE.fullmatch(name)]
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
    store = read_store(reader)
    try:
        if entries(store) is None:
            raise Refusal(f"the Machine store {store} named in {SETTINGS} does not exist")
    except OSError as exc:
        raise Refusal(f"the Machine store {store} named in {SETTINGS} cannot be listed ({exc.strerror})") from exc

    def is_name(name: str) -> bool:
        return guest_plan.NAME_RE.fullmatch(name) is not None

    machines = records(reader, os.path.join(store, "state", "vms"), "Machine")
    services = records(reader, os.path.join(store, "state", "services"), "service")

    # Which services name each Machine. A service record that cannot be used
    # makes the Machine of its file name unknown: its backups cannot be told.
    owners: dict[str, list[str]] = {}
    unknown: set[str] = set()
    for stem, record in services.items():
        if record is None or record.get("id") != stem or not isinstance(record.get("vm"), str) \
                or not is_name(record["vm"]) or not is_name(stem):
            unknown.add(stem)
        else:
            owners.setdefault(record["vm"], []).append(stem)

    domains = domain_names()
    rows: list[Row] = []
    for name in sorted({*machines, *owners, *unknown}):
        copy = None
        # A service's Machine has a record of its own, held to the same rule as any other.
        kind, says = machine_sentence(name, machines[name], is_name) if name in machines else ("service", NO_COPY)
        if name in unknown or len(owners.get(name, [])) > 1:
            kind, says = "unknown", UNREADABLE
        elif name in owners and kind != "unknown":
            try:
                backup = newest_backup(store, owners[name][0])
            except OSError:
                kind, says = "unknown", UNLISTED
            else:
                kind, says = "service", NO_COPY
                if backup is not None:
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
        lines.append(NOTHING)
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
    if effective_uid() != 0:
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
