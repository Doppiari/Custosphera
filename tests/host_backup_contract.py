#!/usr/bin/env python3
"""One command says, for every Machine, whether a copy of it exists.

The program of roles/host_backup is imported and run against a temporary
store, with a stand-in for virsh that records its arguments:

  1. a permanent Machine, a disposable one, one whose policy is none, a
     service with two backups, a service without any, a record without a
     domain and two domains without a record give exactly eight rows, each
     of its kind; the service row carries the newest backup, and the text
     shows the same rows as the data;
  2. no row says that a Machine has a copy;
  3. a record that is a link, a FIFO, not YAML, says a thing twice or makes
     the loader fail gives an unknown row, every other row and exit 2,
     without waiting; a service's backup is counted only for the Machine
     the service is registered for, when both records agree; a service
     registered before its Machine is made is a service without a copy; a
     name that only another record claims is no row, and a domain so named
     is still not covered; no folder on the way to a record or to a backup
     is reached through a link;
  4. a virsh that is missing, fails or does not end gives its line, the
     rows of the records and exit 2, within its time limit;
  5. anyone but root, by the effective uid the operating system gives, gets
     one sentence and exit 2, and nothing is read;
  6. the only command ever run is the virsh list, without the caller's
     environment, and the store, the settings and the library are the same
     bytes afterwards;
  7. the role installs the program and its two library files owned by root
     and writable by nobody else, leaves nothing that points at the checkout
     and stamps its brick last; applied to a fixture it installs what the
     program reads, and a second apply changes nothing;
  8. the brick requires the image store only, and no broad target imports
     its playbook.

Store is the temporary store; later contracts of this brick import it.
"""

from __future__ import annotations

import ast
import importlib.util
import io
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

import playbook_topology_contract as topology

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/host_backup"
PROGRAM = ROLE / "files/custosphera-backup.py"
LIBRARY_FILES = ("guest_plan.py", "guest_receipt.py")
VIRSH = ("/usr/bin/virsh", "-c", "qemu:///system", "list", "--all", "--name")
INSTALLED = {
    "settings": "/etc/custosphera-backup",
    "library": "/usr/local/lib/custosphera-backup",
    "program": "/usr/local/bin/custosphera-backup",
}
# A listing that has not ended by then is waiting on something it opened.
LIMIT_SECONDS = 30

NO_COPY = "no copy"
NEVER = "never copied, by its policy"
FOREIGN = "not a Machine of this platform: not covered"
UNREADABLE = "unknown: its receipt cannot be read"
UNLISTED = "unknown: its service backups cannot be listed"
CONFLICT = "unknown: its records disagree"
NO_DOMAIN = "; its domain does not exist"
BACKUP_ID = re.compile(r"\d{8}T\d{6}Z")
SERVICE_COPY = re.compile(r"service backup of (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) UTC, on this same disk, not encrypted")
LIBVIRT_SILENT = "libvirt did not answer"
NOT_COVERED = ["home folders", "Machine records and specs", "host settings", "Secure Boot keys",
               "the disk's encryption header", "Golden Images", "ISO files"]

STAND_IN = """\
#!/usr/bin/python3 -I
import json, os, sys, time
from pathlib import Path
here = Path(__file__).resolve().parent
with open(here / "log", "a", encoding="utf-8") as log:
    log.write(json.dumps({"argv": sys.argv[1:], "environment": sorted(os.environ)}) + "\\n")
answer = json.loads((here / "answer.json").read_text(encoding="utf-8"))
time.sleep(answer["sleep"])
sys.stdout.buffer.write(answer["output"].encode("utf-8", "surrogateescape"))
sys.exit(answer["status"])
"""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def load_program() -> Any:
    spec = importlib.util.spec_from_file_location("custosphera_backup", PROGRAM)
    require(spec is not None and spec.loader is not None, f"{PROGRAM} cannot be imported")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # No bytecode beside the role's file: the role's folder holds only what it installs.
    writes, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = writes
    return module


class Watch:
    """What this process opened, listed and started while the program ran."""

    STARTS = {"subprocess.Popen": 1, "os.exec": 1, "os.posix_spawn": 1, "os.spawn": 2}
    READS = ("open", "os.scandir", "os.listdir")

    def __init__(self) -> None:
        self.on = False
        self.read: list[str | int] = []
        self.started: list[tuple[str, list[str]]] = []

    def __call__(self, event: str, arguments: tuple[Any, ...]) -> None:
        if not self.on:
            return
        if event in self.READS:
            target = arguments[0]
            self.read.append(target if isinstance(target, int) else os.fsdecode(target or "."))
        elif event in self.STARTS:
            self.started.append((event, [os.fsdecode(part) for part in arguments[self.STARTS[event]]]))
        elif event in ("os.system", "os.fork", "os.forkpty", "pty.spawn"):
            self.started.append((event, []))


WATCH = Watch()
sys.addaudithook(WATCH)


def touches(item: str | int, below: str) -> bool:
    """Whether an open or a listing can have reached the store, its settings or its library.

    A descriptor, a name below an open folder, the root folder a walk starts
    from and the kernel's names for descriptors can; an absolute path
    elsewhere, such as a module the interpreter loads, cannot.
    """
    if isinstance(item, int) or not os.path.isabs(item):
        return True
    return item == "/" or item.startswith(("/proc/", below))


@dataclass
class Outcome:
    code: int
    stdout: str
    stderr: str
    # (audit event, argv) of every process the program started.
    started: list[tuple[str, list[str]]]
    # What it opened or listed that can have reached the store: see touches().
    read: list[str | int]
    # Paths below the base whose bytes, kind or mode differ afterwards.
    changed: list[str]
    seconds: float
    document: dict[str, Any] | None = field(default=None)

    @property
    def rows(self) -> list[dict[str, Any]]:
        require(self.document is not None, f"no JSON document was printed:\n{self.stdout}\n{self.stderr}")
        assert self.document is not None
        return self.document["rows"]


def machine_record(name: str, lifecycle: str = "permanent", backup_policy: str = "manual") -> dict[str, Any]:
    """What roles/guest/templates/state.yml.j2 writes, for a standard Machine."""
    return {
        "schema_version": 1, "name": name, "uuid": "5f0f7c5e-1c56-5f0b-9d3b-0d6e0c1f2a3b",
        "mac": "52:54:00:12:34:56", "image": "arch", "image_sha256": "0" * 64,
        "instance_policy": "clone", "lifecycle": lifecycle, "device_profile": "standard",
        "network_profile": "dev", "resource_profile": "balanced", "memory_mb": 4096,
        "memory_request": "auto", "vcpus": 2, "disk_gib": 40,
        "disk_path": f"/store/{lifecycle}/{name}.qcow2", "xml_path": f"/store/state/domains/{name}.xml",
        "seed_image": None, "cloud_init_user": None, "cloud_init_ssh_public_keys": [], "nvram_path": None,
        "tpm_path": None, "autostart": False, "qemu_guest_agent": True, "looking_glass": False,
        "looking_glass_mode": None, "vfio": None, "owner": "operator", "purpose": "a fixture",
        "tags": ["fixture"], "snapshot_policy": "none", "backup_policy": backup_policy, "benchmark": None,
    }


def service_record(name: str) -> dict[str, Any]:
    """What roles/service_registry/templates/receipt.yml.j2 writes."""
    return {
        "schema_version": 1, "id": name, "vm": name, "spec_sha256": "1" * 64, "vm_spec_sha256": "2" * 64,
        "network_profile": "services", "memory_reservation_mb": 2048,
        "dhcp": {"mac": "52:54:00:aa:bb:cc", "ip": "10.10.5.10"}, "exposures": [],
        "backup_policy": "manual", "restore_policy": "offline-only",
        "disk_path": f"/store/permanent/{name}.qcow2", "registered": True,
    }


class Store:
    """A temporary Machine store with its settings, its library and a stand-in virsh.

    The layout is the installed one: ``etc/store.json`` names ``store/``,
    ``lib/`` holds the two files the role copies, and ``virsh/virsh`` answers
    what ``domains`` and ``virsh_answers`` say. ``run`` points the program's
    constants at them, for one call, and reports what the program did.
    """

    def __init__(self, base: Path, program: Any) -> None:
        self.base, self.program = base, program
        self.root = base / "store"
        self.settings = base / "etc/store.json"
        self.library = base / "lib"
        self.virsh = base / "virsh/virsh"
        self.log = base / "virsh/log"
        self.seconds = 20
        for folder in (self.root / "state/vms", self.root / "state/services", self.root / "snapshots/services",
                       self.settings.parent, self.library, self.virsh.parent):
            folder.mkdir(parents=True)
        self.settings.write_text(json.dumps({"store": str(self.root)}) + "\n", encoding="utf-8")
        for name in LIBRARY_FILES:
            shutil.copyfile(ROOT / "tools" / name, self.library / name)
        self.virsh.write_text(STAND_IN, encoding="utf-8")
        self.virsh.chmod(0o755)
        self.domains()

    def vm_path(self, name: str) -> Path:
        return self.root / "state/vms" / f"{name}.yml"

    def service_path(self, name: str) -> Path:
        return self.root / "state/services" / f"{name}.yml"

    def machine(self, name: str, **fields: Any) -> Path:
        path = self.vm_path(name)
        path.write_text(yaml.safe_dump(machine_record(name, **fields), sort_keys=False), encoding="utf-8")
        return path

    def service(self, name: str, backups: tuple[str, ...] = ()) -> Path:
        """A registered service, its Machine, and one folder per backup name."""
        self.machine(name)
        path = self.service_path(name)
        path.write_text(yaml.safe_dump(service_record(name), sort_keys=False), encoding="utf-8")
        for backup in backups:
            folder = self.root / "snapshots/services" / name / backup
            folder.mkdir(parents=True)
            (folder / "disk.qcow2").write_bytes(b"QFI\xfb fixture")
        return path

    def domains(self, *names: str) -> None:
        self.virsh_answers("".join(f"{name}\n" for name in names) + "\n")

    def virsh_answers(self, output: str, status: int = 0, sleep: float = 0) -> None:
        answer = {"output": output, "status": status, "sleep": sleep}
        (self.virsh.parent / "answer.json").write_text(json.dumps(answer), encoding="utf-8")

    def calls(self) -> list[dict[str, Any]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def snapshot(self) -> dict[str, tuple[int, bytes]]:
        """Kind, mode and bytes of everything below the base, except virsh's log."""
        seen: dict[str, tuple[int, bytes]] = {}
        for folder, folders, files in os.walk(self.base):
            for name in (*folders, *files):
                path = Path(folder) / name
                if path == self.log:
                    continue
                mode = path.lstat().st_mode
                if stat.S_ISLNK(mode):
                    content = os.fsencode(os.readlink(path))
                elif stat.S_ISREG(mode):
                    content = path.read_bytes()
                else:
                    content = b""
                seen[str(path.relative_to(self.base))] = (mode, content)
        return seen

    def run(self, *arguments: str, uid: int = 0) -> Outcome:
        """One call of the program on this store, as the user ``uid``."""
        program = self.program
        names = ("SETTINGS", "LIBRARY", "VIRSH", "VIRSH_SECONDS")
        saved = {name: getattr(program, name) for name in names}
        # The program has no uid of its own to replace: it asks the operating system, here.
        geteuid = os.geteuid
        before = self.snapshot()
        out, err = io.StringIO(), io.StringIO()

        def late(*_: object) -> None:
            raise AssertionError(f"the listing had not ended after {LIMIT_SECONDS} seconds")

        previous = signal.signal(signal.SIGALRM, late)
        program.SETTINGS, program.LIBRARY = str(self.settings), str(self.library)
        program.VIRSH, program.VIRSH_SECONDS = (str(self.virsh), *saved["VIRSH"][1:]), self.seconds
        WATCH.read, WATCH.started = [], []
        # Whether importing the library leaves bytecode there is the program's own choice.
        writes, sys.dont_write_bytecode = sys.dont_write_bytecode, False
        started_at = time.monotonic()
        signal.alarm(LIMIT_SECONDS)
        try:
            WATCH.on = True
            os.geteuid = lambda: uid
            with redirect_stdout(out), redirect_stderr(err):
                try:
                    code = program.main(list(arguments))
                except SystemExit as exit_:
                    code = exit_.code if isinstance(exit_.code, int) else 1
        finally:
            os.geteuid = geteuid
            WATCH.on = False
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)
            sys.dont_write_bytecode = writes
            for name, value in saved.items():
                setattr(program, name, value)
        seconds = time.monotonic() - started_at
        after = self.snapshot()
        below = str(self.base) + os.sep
        outcome = Outcome(
            code=code, stdout=out.getvalue(), stderr=err.getvalue(), started=list(WATCH.started),
            read=[item for item in WATCH.read if touches(item, below)],
            changed=sorted(path for path in {*before, *after} if before.get(path) != after.get(path)),
            seconds=seconds)
        if "--json" in arguments and outcome.stdout:
            outcome.document = json.loads(outcome.stdout)
        return outcome


def row(name: str, kind: str, says: str, domain: bool | None = True, backup: str | None = None) -> dict[str, Any]:
    copy = None if backup is None else {"backup": backup, "same_disk": True, "encrypted": False}
    return {"name": name, "kind": kind, "says": says, "copy": copy, "domain": domain}


NEWEST = "20261101T120000Z"
DOMAINS = ("dev", "browser", "vault", "svc-media", "svc-dns", "hl-lab-host", "win11-manual")
EIGHT = [
    row("browser", "excluded", NEVER),
    row("dev", "machine", NO_COPY),
    row("hl-lab-host", "foreign", FOREIGN),
    row("old-box", "machine", NO_COPY + NO_DOMAIN, domain=False),
    row("svc-dns", "service", NO_COPY),
    row("svc-media", "service", "service backup of 2026-11-01 12:00:00 UTC, on this same disk, not encrypted",
        backup=NEWEST),
    row("vault", "excluded", NEVER),
    row("win11-manual", "foreign", FOREIGN),
]
SEEN_ROWS: list[dict[str, Any]] = []


def eight(base: Path, program: Any) -> Store:
    """The store of contract 1."""
    store = Store(base, program)
    store.machine("dev")
    # A spec written by hand may give a disposable Machine a policy: it is still never copied.
    store.machine("browser", lifecycle="disposable", backup_policy="weekly")
    store.machine("vault", backup_policy="none")
    store.machine("old-box", backup_policy="weekly")
    store.service("svc-media", backups=("20260728T050000Z", NEWEST))
    media = store.root / "snapshots/services/svc-media"
    # None of these is a finished backup: a staging folder, other names, a file.
    for name in ("20270101T000000Z.new", "latest", "2026-12-01", "20270101T000000"):
        (media / name).mkdir()
    (media / "20280101T000000Z").write_bytes(b"a file, not a backup folder")
    # Nor is a link, whatever its name and wherever it leads: here to a folder beside it.
    (media / "20290101T000000Z").symlink_to("latest")
    store.service("svc-dns")
    (store.root / "snapshots/services/svc-dns/20270101T000000Z.new").mkdir(parents=True)
    # Not records: a staged receipt and a lock beside them.
    (store.root / "state/vms/dev.yml.new").write_text("name: dev\n", encoding="utf-8")
    (store.root / "state/vms/notes.txt").write_text("not a record\n", encoding="utf-8")
    store.domains(*DOMAINS)
    return store


def require_only_virsh(store: Store, outcome: Outcome) -> None:
    """Contract 6 for one call: one process, the virsh list, and not a byte changed."""
    expected = [str(store.virsh), *VIRSH[1:]]
    # The interpreter may report one start twice, as the Popen and as the spawn below it.
    spawned = [argv for event, argv in outcome.started if event == "subprocess.Popen"]
    require(spawned == [expected] and all(argv == expected for _, argv in outcome.started),
            f"contract 6: the program started something other than one virsh list: {outcome.started}")
    require(outcome.changed == [], f"contract 6: the listing changed {outcome.changed}")


def require_no_promise(item: dict[str, Any]) -> None:
    """Contract 2 for one row: it says one of the reviewed sentences, and only a service backup is a copy."""
    says = item["says"].removesuffix(NO_DOMAIN)
    if item["kind"] == "service" and item["copy"] is not None:
        require(SERVICE_COPY.fullmatch(says) is not None and BACKUP_ID.fullmatch(item["copy"]["backup"]) is not None
                and item["copy"]["same_disk"] is True and item["copy"]["encrypted"] is False,
                f"contract 2: a service backup is not said to be on this same disk and not encrypted: {item}")
        return
    allowed = {"machine": NO_COPY, "excluded": NEVER, "service": NO_COPY, "foreign": FOREIGN}
    sentences = {UNREADABLE, UNLISTED, CONFLICT} if item["kind"] == "unknown" else {allowed.get(item["kind"])}
    require(says in sentences and item["copy"] is None,
            f"contract 2: a row promises a copy, or says something that was not reviewed: {item}")


def listed(store: Store, *, code: int, what: str = "a listing") -> Outcome:
    """One ``list --json`` as root, held to contracts 2 and 6 on every call."""
    calls = len(store.calls())
    outcome = store.run("list", "--json")
    require(outcome.document is not None, f"{what}: no JSON document:\n{outcome.stdout}\n{outcome.stderr}")
    for item in outcome.rows:
        require_no_promise(item)
    require(outcome.code == code, f"{what}: list ended with {outcome.code}, not {code}:\n{outcome.stdout}")
    require_only_virsh(store, outcome)
    new = store.calls()[calls:]
    if os.access(store.virsh, os.X_OK):
        require([call["argv"] for call in new] == [list(VIRSH[1:])],
                f"contract 6: virsh was not asked exactly once for {VIRSH[1:]}: {new}")
        require(set(new[0]["environment"]) <= {"LC_ALL", "LC_CTYPE"},
                f"contract 6: virsh inherited the caller's environment: {new[0]['environment']}")
    assert outcome.document is not None
    require(outcome.document["complete"] is (code == 0), "the document's complete flag and the exit code disagree")
    require(outcome.document["not_covered"] == NOT_COVERED and "same disk" in outcome.document["warning"],
            f"the document does not name what is not covered: {outcome.document}")
    SEEN_ROWS.extend(outcome.rows)
    return outcome


def text_rows(text: str) -> list[list[str]]:
    """The table of the text output: the lines between its heading and the first empty line."""
    lines = text.split("\n")
    require(re.split(r" {2,}", lines[0]) == ["NAME", "KIND", "COPY"], f"the text does not open with its heading:\n{text}")
    table = lines[1:lines.index("")]
    return [re.split(r" {2,}", line, maxsplit=2) for line in table]


def check_constants(program: Any) -> None:
    require(program.VIRSH == VIRSH, f"the virsh command is {program.VIRSH}")
    reads = {"settings": os.path.dirname(program.SETTINGS), "library": program.LIBRARY}
    require(reads == {name: INSTALLED[name] for name in reads} and os.path.basename(program.SETTINGS) == "store.json",
            f"the program does not read the settings and the library the role installs: {reads}")
    require(isinstance(program.VIRSH_SECONDS, int) and 0 < program.VIRSH_SECONDS <= 60,
            f"contract 4: virsh has no usable time limit: {program.VIRSH_SECONDS!r}")
    source = PROGRAM.read_text(encoding="utf-8")
    require(source.split("\n", 1)[0] == "#!/usr/bin/python3 -I",
            "the program does not start the system Python isolated from the caller's environment and folders")
    tree = ast.parse(source)
    environment = {"environ", "environb", "getenv", "getenvb", "putenv", "expanduser", "expandvars"}
    named = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    named |= {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    named |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for alias in node.names}
    require(not named & environment, f"the program reads the environment: {sorted(named & environment)}")
    verbs = [node.args[0].value for node in ast.walk(tree)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_parser"]
    require(verbs == ["list"], f"the program has other verbs than list: {verbs}")


def check_not_root(base: Path, program: Any) -> None:
    """Contract 5, before anything else has loaded the library."""
    store = eight(base, program)
    for arguments in (("list",), ("list", "--json")):
        outcome = store.run(*arguments, uid=1000)
        require(outcome.code == 2 and outcome.stdout == "",
                f"contract 5: without root the program printed or did not refuse: {outcome.code}, {outcome.stdout!r}")
        sentence = outcome.stderr.splitlines()
        require(len(sentence) == 1 and "root" in sentence[0], f"contract 5: not one sentence about root: {sentence}")
        require(outcome.read == [] and outcome.started == [] and store.calls() == [],
                f"contract 5: without root the program read {outcome.read} and started {outcome.started}")
        require(not {"guest_receipt", "guest_plan"} & set(sys.modules),
                "contract 5: without root the program loaded its library")
    # The same store as root: the refusal above came from the uid alone. This
    # is the call that loads the library, and it must leave no bytecode there.
    outcome = listed(store, code=0, what="the store that was refused without root")
    require({str(store.library / name) for name in LIBRARY_FILES} <= set(outcome.read),
            "the program did not load the strict reader from its own library folder")


def check_eight_rows(base: Path, program: Any) -> Store:
    """Contracts 1, 2 and 6."""
    store = eight(base, program)
    outcome = listed(store, code=0, what="contract 1")
    require(outcome.rows == EIGHT,
            "contract 1: the eight rows are not the expected ones:\n"
            + "\n".join(json.dumps(item) for item in outcome.rows))
    require(outcome.document is not None and outcome.document["problems"] == [],
            f"contract 1: a complete listing reports a problem: {outcome.document}")
    plain = store.run("list")
    require(plain.code == 0 and plain.stderr == "", f"the text listing failed: {plain.code}, {plain.stderr}")
    require(text_rows(plain.stdout) == [[item["name"], item["kind"], item["says"]] for item in EIGHT],
            f"contract 1: the text does not show the rows of the data:\n{plain.stdout}")
    paragraph = " ".join(plain.stdout.split("\n\n")[-1].split())
    require("A copy on this same disk does not survive a broken or stolen laptop." in paragraph
            and all(item in paragraph for item in NOT_COVERED) and "Not covered at all:" in paragraph,
            f"the text does not end with what is not covered:\n{plain.stdout}")
    require_only_virsh(store, plain)
    require(LIBVIRT_SILENT not in plain.stdout, "a complete listing says that libvirt did not answer")

    for arguments in ((), ("copy",), ("list", "--store", str(store.root)), ("restore", "dev"), ("list", "dev")):
        refused = store.run(*arguments)
        require(refused.code == 2 and refused.stdout == "" and refused.started == [] and refused.read == [],
                f"the program accepted {arguments}: {refused.code}, {refused.stdout!r}")
    return store


def check_every_kind_was_seen() -> None:
    """Contract 2 was asked about every kind of row, with and without a backup."""
    kinds = {(item["kind"], item["copy"] is not None) for item in SEEN_ROWS}
    require(kinds == {("machine", False), ("excluded", False), ("service", False), ("service", True),
                      ("foreign", False), ("unknown", False)} and len(SEEN_ROWS) > 100,
            f"contract 2 did not see every kind of row: {sorted(kinds)}")


def with_broken(expected: list[dict[str, Any]], name: str, says: str = UNREADABLE,
                domain: bool | None = True) -> list[dict[str, Any]]:
    others = [item for item in expected if item["name"] != name]
    return sorted([*others, row(name, "unknown", says, domain=domain)], key=lambda item: item["name"])


def check_unreadable_records(base: Path, program: Any) -> None:
    """Contract 3."""
    good = yaml.safe_dump(machine_record("broken"), sort_keys=False)

    def link(store: Store) -> None:
        # The target is a perfect record of this very Machine: only the link is wrong.
        target = store.base / "elsewhere/broken.yml"
        target.parent.mkdir()
        target.write_text(good, encoding="utf-8")
        store.vm_path("broken").symlink_to(target)

    breaks = {
        "a link": link,
        "a FIFO": lambda store: os.mkfifo(store.vm_path("broken")),
        "not YAML": lambda store: store.vm_path("broken").write_text("name: [broken\n", encoding="utf-8"),
        "a repeated key": lambda store: store.vm_path("broken").write_text(
            good + "backup_policy: none\n", encoding="utf-8"),
        "a folder": lambda store: store.vm_path("broken").mkdir(),
        "not UTF-8": lambda store: store.vm_path("broken").write_bytes(b"name: broken\nowner: \xff\xfe\n"),
        "a list": lambda store: store.vm_path("broken").write_text("- name: broken\n", encoding="utf-8"),
        "an alias": lambda store: store.vm_path("broken").write_text(
            good + "first: &one [a]\nsecond: *one\n", encoding="utf-8"),
        "another Machine's name": lambda store: store.vm_path("broken").write_text(
            yaml.safe_dump(machine_record("dev")), encoding="utf-8"),
        "no lifecycle": lambda store: store.vm_path("broken").write_text(
            yaml.safe_dump({k: v for k, v in machine_record("broken").items() if k != "lifecycle"}), encoding="utf-8"),
        "an unknown lifecycle": lambda store: store.machine("broken", lifecycle="eternal"),
        "no policy": lambda store: store.vm_path("broken").write_text(
            yaml.safe_dump({k: v for k, v in machine_record("broken").items() if k != "backup_policy"}),
            encoding="utf-8"),
        "an unknown policy": lambda store: store.machine("broken", backup_policy="daily"),
        "a policy that is not text": lambda store: store.machine("broken", backup_policy=["manual"]),
        "nothing": lambda store: store.vm_path("broken").write_bytes(b""),
        # The YAML loader makes a date of it and fails with an error of its own kind.
        "a date that does not exist": lambda store: store.vm_path("broken").write_text(
            good + "created: 2026-13-45\n", encoding="utf-8"),
        # Three values the loader cannot build, each with another error: a key, an index, an attribute.
        "a truth value that is none": lambda store: store.vm_path("broken").write_text(
            good.replace("backup_policy: manual", "backup_policy: !!bool maybe"), encoding="utf-8"),
        "a number that is empty": lambda store: store.vm_path("broken").write_text(
            good.replace("backup_policy: manual", "backup_policy: !!int ''"), encoding="utf-8"),
        "a time that is none": lambda store: store.vm_path("broken").write_text(
            good.replace("backup_policy: manual", "backup_policy: !!timestamp nonsense"), encoding="utf-8"),
    }
    require(good.count("backup_policy: manual") == 1, "the sound record no longer writes its policy that way")
    for number, (what, damage) in enumerate(breaks.items()):
        store = eight(base / f"record-{number}", program)
        store.domains("dev", "browser", "vault", "svc-media", "svc-dns", "hl-lab-host", "win11-manual", "broken")
        damage(store)
        outcome = listed(store, code=2, what=f"contract 3: a record that is {what}")
        require(outcome.rows == with_broken(EIGHT, "broken"),
                f"contract 3: a record that is {what} does not give one unknown row and every other row:\n"
                + "\n".join(json.dumps(item) for item in outcome.rows))
        require(outcome.seconds < 10, f"contract 3: a record that is {what} held the listing {outcome.seconds:.1f} s")
        plain = store.run("list")
        expected = [[item["name"], item["kind"], item["says"]] for item in with_broken(EIGHT, "broken")]
        require(plain.code == 2 and text_rows(plain.stdout) == expected and "not complete" in plain.stdout,
                f"contract 3: the text listing hides a record that is {what}, or another row:\n{plain.stdout}")

    # A sound record of the right name for comparison: the damage, not the name, made the rows above.
    store = eight(base / "record-sound", program)
    store.machine("broken")
    outcome = listed(store, code=0, what="a sound record named broken")
    require(row("broken", "machine", NO_COPY + NO_DOMAIN, domain=False) in outcome.rows,
            "a sound record named broken is not a Machine without a copy")

    # A file name that is no Machine name is still shown, and never as a Machine.
    store = eight(base / "record-name", program)
    store.vm_path("Not A Name").write_text(yaml.safe_dump(machine_record("Not A Name")), encoding="utf-8")
    outcome = listed(store, code=2, what="contract 3: a file name that is no Machine name")
    require(row("Not A Name", "unknown", UNREADABLE + NO_DOMAIN, domain=False) in outcome.rows,
            f"a record whose file name is no Machine name is not an unknown row: {outcome.rows}")

    def rewrite(path: Path, **fields: Any) -> None:
        record = {**yaml.safe_load(path.read_text(encoding="utf-8")), **fields}
        path.write_text(yaml.safe_dump({key: value for key, value in record.items() if value is not ...},
                                       sort_keys=False), encoding="utf-8")

    # A service record that is no registration of its own Machine: nothing is said of that Machine's backups.
    service_breaks = {
        "a link": lambda store, path: (path.rename(store.base / "moved.yml"), path.symlink_to(store.base / "moved.yml")),
        "a repeated key": lambda store, path: path.write_text(path.read_text() + "vm: svc-dns\n", encoding="utf-8"),
        "without a Machine": lambda store, path: rewrite(path, vm=None),
        "under another id": lambda store, path: rewrite(path, id="svc-dns"),
        "not registered": lambda store, path: rewrite(path, registered=False),
        "without the registration": lambda store, path: rewrite(path, registered=...),
        "registered by a word": lambda store, path: rewrite(path, registered="true"),
        "under a policy no service has": lambda store, path: rewrite(path, backup_policy="none"),
        "without a policy": lambda store, path: rewrite(path, backup_policy=...),
    }
    for number, (what, damage) in enumerate(service_breaks.items()):
        store = eight(base / f"service-{number}", program)
        damage(store, store.service_path("svc-media"))
        outcome = listed(store, code=2, what=f"contract 3: a service record that is {what}")
        require(outcome.rows == with_broken(EIGHT, "svc-media"),
                f"contract 3: a service record that is {what} does not make its Machine unknown:\n"
                + "\n".join(json.dumps(item) for item in outcome.rows))

    def expect_unknown(store: Store, what: str, unknown: dict[str, str]) -> None:
        """Exit 2, the named rows unknown with their sentence, every other row as it was, no backup claimed for them."""
        outcome = listed(store, code=2, what=f"contract 3: {what}")
        expected = EIGHT
        for name, says in unknown.items():
            domain = next((item["domain"] for item in EIGHT if item["name"] == name), False)
            expected = with_broken(expected, name, says + ("" if domain else NO_DOMAIN), domain=domain)
        require(outcome.rows == expected,
                f"contract 3: {what}: the rows are not the expected ones:\n"
                + "\n".join(json.dumps(item) for item in outcome.rows))
        plain = store.run("list")
        require(plain.code == 2 and text_rows(plain.stdout) == [[item["name"], item["kind"], item["says"]]
                                                               for item in expected],
                f"contract 3: {what}: the text does not show the same rows:\n{plain.stdout}")

    # A service record that names another Machine: its backups are nobody's. The
    # Machine it names is excluded from copying by its own record, and must not get one.
    store = eight(base / "service-names-vault", program)
    rewrite(store.service_path("svc-media"), vm="vault")
    expect_unknown(store, "a service record that names an excluded Machine",
                   {"svc-media": UNREADABLE, "vault": CONFLICT})

    # A plain Machine that a service record names is not believed to be that service's either.
    store = eight(base / "service-names-dev", program)
    rewrite(store.service_path("svc-media"), vm="dev")
    expect_unknown(store, "a service record that names a Machine without a service",
                   {"svc-media": UNREADABLE, "dev": CONFLICT})

    # What such a record names is not a row by that alone. A domain that has no
    # record stays named as not covered, and a name nothing else knows is no row.
    for number, (what, damage) in enumerate({
        "names a domain that is no Machine": lambda path: rewrite(path, vm="hl-lab-host"),
        "holds nothing but the name of a domain that is no Machine": lambda path: path.write_text(
            "vm: hl-lab-host\n", encoding="utf-8"),
        "names a Machine that nothing else knows": lambda path: rewrite(path, vm="ghost-name"),
    }.items()):
        store = eight(base / f"service-names-other-{number}", program)
        damage(store.service_path("svc-media"))
        expect_unknown(store, f"a service record that {what}", {"svc-media": UNREADABLE})

    # The same record under the other Machine's file name too: a copy of one registration is not a second one.
    store = eight(base / "service-copied", program)
    store.service_path("svc-media").write_text(yaml.safe_dump(service_record("svc-dns")), encoding="utf-8")
    expect_unknown(store, "a service record that is another service's", {"svc-media": UNREADABLE, "svc-dns": CONFLICT})

    # Two services that name one Machine: which backups are its own is not known.
    store = eight(base / "service-twice", program)
    rewrite(store.service_path("svc-dns"), vm="svc-media")
    expect_unknown(store, "two services naming one Machine", {"svc-dns": UNREADABLE, "svc-media": CONFLICT})

    # A service record under a name that is no service's, with a dated folder waiting for it.
    store = eight(base / "service-not-a-service", program)
    store.service_path("dev").write_text(yaml.safe_dump(service_record("dev")), encoding="utf-8")
    (store.root / "snapshots/services/dev/20270101T000000Z").mkdir(parents=True)
    expect_unknown(store, "a service record for a Machine that is no service", {"dev": UNREADABLE})

    # The Machine of a service has a record too, and the two must agree before a backup is counted.
    machine_breaks = {
        "is not YAML": (lambda store: store.vm_path("svc-media").write_text("name: [svc-media\n", encoding="utf-8"),
                        UNREADABLE),
        "names another Machine": (lambda store: rewrite(store.vm_path("svc-media"), name="dev"), UNREADABLE),
        "is disposable": (lambda store: rewrite(store.vm_path("svc-media"), lifecycle="disposable"), CONFLICT),
        "has the policy none": (lambda store: rewrite(store.vm_path("svc-media"), backup_policy="none"), CONFLICT),
        "has another policy than the service": (
            lambda store: rewrite(store.vm_path("svc-media"), backup_policy="weekly"), CONFLICT),
        "does not exist": (lambda store: store.vm_path("svc-media").unlink(), CONFLICT),
    }
    for number, (what, (damage, says)) in enumerate(machine_breaks.items()):
        store = eight(base / f"service-machine-{number}", program)
        damage(store)
        expect_unknown(store, f"a service whose Machine record {what}", {"svc-media": says})

    # A service is registered before its Machine is made: until then it has a
    # record, no Machine record and no backup. That is a service without a
    # copy and a complete list, with or without the domain and an empty folder.
    def by_name(item: dict[str, Any]) -> str:
        return item["name"]

    for number, (what, domain, folder) in enumerate((("before its Machine is made", False, False),
                                                     ("while its Machine is made", True, False),
                                                     ("with an empty backup folder", False, True))):
        store = eight(base / f"service-registered-{number}", program)
        store.service_path("svc-new").write_text(yaml.safe_dump(service_record("svc-new")), encoding="utf-8")
        if domain:
            store.domains(*DOMAINS, "svc-new")
        if folder:
            (store.root / "snapshots/services/svc-new/20270101T000000Z.new").mkdir(parents=True)
        expected = sorted([*EIGHT, row("svc-new", "service", NO_COPY + ("" if domain else NO_DOMAIN), domain=domain)],
                          key=by_name)
        outcome = listed(store, code=0, what=f"a service that is registered {what}")
        require(outcome.rows == expected and outcome.document is not None and outcome.document["complete"] is True,
                f"a service that is registered {what} is not a service without a copy in a complete list:\n"
                + "\n".join(json.dumps(item) for item in outcome.rows))
        plain = store.run("list")
        require(plain.code == 0 and text_rows(plain.stdout) == [[item["name"], item["kind"], item["says"]]
                                                               for item in expected],
                f"a service that is registered {what}: the text does not show the same rows:\n{plain.stdout}")

    # The same for a service whose Machine record went away and that never had a backup.
    store = eight(base / "service-machine-gone", program)
    store.vm_path("svc-dns").unlink()
    outcome = listed(store, code=0, what="a service without a backup whose Machine record does not exist")
    require(outcome.rows == EIGHT, f"a registered service without a Machine record is not listed: {outcome.rows}")

    # A finished backup is another matter: without the Machine's record it is nobody's.
    store = eight(base / "service-registered-backup", program)
    store.service_path("svc-new").write_text(yaml.safe_dump(service_record("svc-new")), encoding="utf-8")
    (store.root / "snapshots/services/svc-new/20270101T000000Z").mkdir(parents=True)
    expect_unknown(store, "a backup of a service whose Machine has no record", {"svc-new": CONFLICT})

    # Both policies a service may have, when the two records agree.
    store = eight(base / "service-weekly", program)
    rewrite(store.service_path("svc-media"), backup_policy="weekly")
    rewrite(store.vm_path("svc-media"), backup_policy="weekly")
    outcome = listed(store, code=0, what="a service and its Machine under the weekly policy")
    require(outcome.rows == EIGHT, f"a weekly service is not listed with its backup: {outcome.rows}")

    # A backup folder that is a link, or not a folder, is not a place to count backups in.
    for number, kind in enumerate(("link", "file")):
        store = eight(base / f"backups-{number}", program)
        folder = store.root / "snapshots/services/svc-media"
        folder.rename(store.base / "moved-backups")
        if kind == "link":
            folder.symlink_to(store.base / "moved-backups")
        else:
            folder.write_bytes(b"")
        outcome = listed(store, code=2, what=f"contract 3: a backup folder that is a {kind}")
        require(outcome.rows == with_broken(EIGHT, "svc-media", UNLISTED),
                f"a backup folder that is a {kind} is counted or hidden: {outcome.rows}")

    # A folder on the way to the backups that is a link: where it leads there are
    # dated folders for both services, and none of them is counted. A link that
    # leads nowhere is not an empty folder either.
    both = with_broken(with_broken(EIGHT, "svc-media", UNLISTED), "svc-dns", UNLISTED)
    for number, (folder, dangling) in enumerate((("snapshots", False), ("snapshots/services", False),
                                                 ("snapshots", True), ("snapshots/services", True))):
        store = eight(base / f"backups-above-{number}", program)
        moved = store.base / "moved"
        (store.root / folder).rename(moved)
        (store.root / folder).symlink_to(store.base / "nowhere" if dangling else moved)
        inside = moved / "services" if folder == "snapshots" else moved
        (inside / "svc-dns/20270101T000000Z").mkdir()
        what = f"contract 3: {folder} is a link that leads {'nowhere' if dangling else 'to dated folders'}"
        outcome = listed(store, code=2, what=what)
        require(outcome.rows == both and all(item["copy"] is None for item in outcome.rows),
                f"{what}: a backup is counted, or the services are not unknown:\n"
                + "\n".join(json.dumps(item) for item in outcome.rows))


def check_refusals(base: Path, program: Any) -> None:
    """Inputs without which no row is true: one sentence, no row, exit 2."""

    def unlink_then(path: Path, content: bytes | None) -> None:
        path.unlink()
        if content is not None:
            path.write_bytes(content)

    def relink(path: Path, moved: Path) -> None:
        path.rename(moved)
        path.symlink_to(moved)

    def below_a_link(store: Store) -> None:
        # The same sound settings, named through a link two folders above them.
        (store.base / "alias").symlink_to(store.base)
        store.settings = store.base / "alias/etc/store.json"

    breaks = {
        "missing settings": lambda store: unlink_then(store.settings, None),
        "settings that are a link": lambda store: relink(store.settings, store.base / "moved.json"),
        "settings that are not JSON": lambda store: unlink_then(store.settings, b"store: /tmp\n"),
        "settings nested deeper than the parser goes": lambda store: unlink_then(
            store.settings, b"[" * 200000 + b"]" * 200000),
        "settings that name the store twice": lambda store: unlink_then(
            store.settings, b'{"store": "/nowhere", "store": %s}\n' % json.dumps(str(store.root)).encode()),
        "settings with another key": lambda store: unlink_then(
            store.settings, json.dumps({"store": str(store.root), "virsh": "/bin/true"}).encode()),
        "a store that is not an absolute path": lambda store: unlink_then(
            store.settings, json.dumps({"store": "store"}).encode()),
        "a store with a way back up": lambda store: unlink_then(
            store.settings, json.dumps({"store": f"{store.root}/../store"}).encode()),
        "a store that is not text": lambda store: unlink_then(
            store.settings, json.dumps({"store": [str(store.root)]}).encode()),
        "a store that does not exist": lambda store: unlink_then(
            store.settings, json.dumps({"store": str(store.base / "absent")}).encode()),
        "a store that is a link": lambda store: relink(store.root, store.base / "moved-store"),
        "Machine records that are a link": lambda store: relink(
            store.root / "state/vms", store.base / "moved-vms"),
        "service records that are a link": lambda store: relink(
            store.root / "state/services", store.base / "moved-services"),
        "service records that are a file": lambda store: (
            shutil.rmtree(store.root / "state/services"), (store.root / "state/services").write_bytes(b"")),
        # A folder above the records that is a link, to sound records or to nowhere: neither is the store's.
        "a state folder that is a link to sound records": lambda store: relink(
            store.root / "state", store.base / "moved-state"),
        "a state folder that is a link to nowhere": lambda store: (
            shutil.rmtree(store.root / "state"), (store.root / "state").symlink_to(store.base / "nowhere")),
        "Machine records that are a link to nowhere": lambda store: (
            shutil.rmtree(store.root / "state/vms"), (store.root / "state/vms").symlink_to(store.base / "nowhere")),
        "a store below a link": lambda store: (
            (store.base / "alias").symlink_to(store.base),
            unlink_then(store.settings, json.dumps({"store": f"{store.base}/alias/store"}).encode())),
        "settings in a folder that is a link": lambda store: relink(store.settings.parent, store.base / "moved-etc"),
        "settings below a folder that is a link": below_a_link,
        # Paths that are none, or that name the same folder another way.
        "the root folder as the store": lambda store: unlink_then(store.settings, b'{"store": "/"}'),
        "a store with a doubled first slash": lambda store: unlink_then(
            store.settings, json.dumps({"store": f"/{store.root}"}).encode()),
        "a store with a doubled slash inside": lambda store: unlink_then(
            store.settings, json.dumps({"store": f"{store.base}//store"}).encode()),
        "a store with a trailing slash": lambda store: unlink_then(
            store.settings, json.dumps({"store": f"{store.root}/"}).encode()),
        "a store with a dot": lambda store: unlink_then(
            store.settings, json.dumps({"store": f"{store.base}/./store"}).encode()),
        "a store with a NUL": lambda store: unlink_then(
            store.settings, json.dumps({"store": f"{store.root}\0"}).encode()),
        "a store with half a character": lambda store: unlink_then(
            store.settings, b'{"store": "%s/\\ud800"}' % str(store.base).encode()),
        "a store with a byte that is no text": lambda store: unlink_then(
            store.settings, b'{"store": "%s/\\udcff"}' % str(store.base).encode()),
    }
    for number, (what, damage) in enumerate(breaks.items()):
        store = eight(base / f"refusal-{number}", program)
        damage(store)
        for arguments in (("list",), ("list", "--json")):
            outcome = store.run(*arguments)
            require(outcome.code == 2 and outcome.stdout == "" and len(outcome.stderr.splitlines()) == 1,
                    f"{what}: not one sentence, no row and exit 2: {outcome.code}, {outcome.stdout!r}, {outcome.stderr!r}")
            require(outcome.changed == [] and outcome.started == [],
                    f"{what}: the refusal changed {outcome.changed} or started {outcome.started}")
            # What is wrong in the settings is refused as that, before any folder is looked for.
            settings = what.startswith(("settings", "missing settings", "a store with", "a store that is not",
                                        "the root folder"))
            require(("its settings cannot be used" in outcome.stderr) is settings,
                    f"{what}: the sentence does not say where the fault is: {outcome.stderr!r}")

    # A store that has no record folder yet has no Machine: only what libvirt runs is listed.
    store = Store(base / "empty", program)
    shutil.rmtree(store.root / "state")
    shutil.rmtree(store.root / "snapshots")
    store.domains("hl-lab-host")
    outcome = listed(store, code=0, what="a store without record folders")
    require(outcome.rows == [row("hl-lab-host", "foreign", FOREIGN)], f"an empty store lists {outcome.rows}")
    store.domains()
    outcome = listed(store, code=0, what="a store without record folders and without domains")
    plain = store.run("list")
    require(outcome.rows == [] and plain.code == 0 and "NAME" not in plain.stdout
            and plain.stdout.split("\n")[0] == "No Machine record and no libvirt domain was found."
            and "Not covered at all:" in " ".join(plain.stdout.split()),
            f"an empty store with no domain does not say so and name what is not covered:\n{plain.stdout}")
    # Without an answer from libvirt nothing is known about its domains, and nothing is said about them.
    store.virsh_answers("", status=1)
    outcome = listed(store, code=2, what="an empty store and a libvirt that does not answer")
    plain = store.run("list")
    silent = [line for line in plain.stdout.splitlines() if line.startswith(LIBVIRT_SILENT)]
    require(outcome.rows == [] and plain.code == 2 and plain.stdout.split("\n")[0] == "No Machine record was found."
            and "no libvirt domain" not in plain.stdout and len(silent) == 1 and "not complete" in plain.stdout,
            f"an empty store says that libvirt has no domain when libvirt did not answer:\n{plain.stdout}")


def check_virsh(base: Path, program: Any) -> None:
    """Contract 4."""
    records = [{**item, "domain": None, "says": item["says"].removesuffix(NO_DOMAIN)}
               for item in EIGHT if item["kind"] != "foreign"]
    names = "dev\nhl-lab-host\nwin11-manual\n\n"

    def expect(store: Store, what: str, limit: float) -> None:
        outcome = listed(store, code=2, what=f"contract 4: virsh {what}")
        require(outcome.rows == records,
                f"contract 4: with virsh {what} the rows are not those of the records, domain unknown:\n"
                + "\n".join(json.dumps(item) for item in outcome.rows))
        assert outcome.document is not None
        problems = outcome.document["problems"]
        require(len(problems) == 1 and problems[0].startswith(LIBVIRT_SILENT),
                f"contract 4: with virsh {what} the problems are {problems}")
        require(outcome.seconds < limit, f"contract 4: with virsh {what} the listing took {outcome.seconds:.1f} s")
        plain = store.run("list")
        silent = [line for line in plain.stdout.splitlines() if line.startswith(LIBVIRT_SILENT)]
        require(plain.code == 2 and len(silent) == 1 and "not complete" in plain.stdout
                and text_rows(plain.stdout) == [[item["name"], item["kind"], item["says"]] for item in records],
                f"contract 4: with virsh {what} the text does not say it once, with the rows:\n{plain.stdout}")

    store = eight(base / "virsh-missing", program)
    store.virsh.unlink()
    expect(store, "missing", 10)

    store = eight(base / "virsh-not-a-program", program)
    store.virsh.chmod(0o644)
    expect(store, "not executable", 10)

    # What a failed virsh printed is not a list of domains.
    store = eight(base / "virsh-failing", program)
    store.virsh_answers(names, status=1)
    expect(store, "failing", 10)

    store = eight(base / "virsh-garbled", program)
    store.virsh_answers("dev\n\udcff\udcfe\n")
    expect(store, "answering bytes that are no text", 10)

    store = eight(base / "virsh-slow", program)
    store.virsh_answers(names, sleep=LIMIT_SECONDS * 2)
    store.seconds = 1
    expect(store, "not ending", 10)

    # An answer without any domain is an answer: every record lacks its domain.
    store = eight(base / "virsh-empty", program)
    store.domains()
    outcome = listed(store, code=0, what="contract 4: an answer without domains")
    require(all(item["domain"] is False and item["says"].endswith(NO_DOMAIN) for item in outcome.rows)
            and len(outcome.rows) == len(records),
            f"an answer without domains does not mark every record: {outcome.rows}")

    # A domain name is printed as text, whatever it holds.
    store = eight(base / "virsh-odd", program)
    odd, accented = "odd\x1b[2Jname", "caf\u00e9"
    store.virsh_answers(f"dev\n{odd}\n{accented}\n\n")
    outcome = listed(store, code=0, what="a domain name with a control character")
    plain = store.run("list")
    require(row(odd, "foreign", FOREIGN) in outcome.rows and row(accented, "foreign", FOREIGN) in outcome.rows,
            f"a domain with an unusual name is not listed under its name: {outcome.rows}")
    # Root's terminal may be in the C locale: what is not visible ASCII is written escaped.
    require((plain.stdout + outcome.stdout).isascii() and "\x1b" not in plain.stdout + outcome.stdout
            and [ascii(accented), "foreign", FOREIGN] in text_rows(plain.stdout),
            f"a domain name reaches the terminal as it is:\n{plain.stdout!r}")


def task_module(task: dict[str, Any]) -> str:
    modules = [key for key in task if key.startswith("ansible.builtin.")]
    require(len(modules) == 1, f"the task {task.get('name')!r} does not name one builtin module")
    return modules[0]


def strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for key, item in value.items() for text in (*strings(key), *strings(item))]
    if isinstance(value, list):
        return [text for item in value for text in strings(item)]
    return []


def with_item(value: Any, item: Any) -> Any:
    """One argument of a looped task, for one item of its loop."""
    if not isinstance(value, str) or item is None:
        return value
    fields = item if isinstance(item, dict) else {}
    value = re.sub(r"\{\{ item\.(\w+) \}\}", lambda field_: str(fields[field_[1]]), value)
    return value.replace("{{ item }}", str(item))


def installs(tasks: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Destination -> the arguments that install it, loops expanded."""
    found: dict[str, dict[str, Any]] = {}
    for task in tasks:
        module = task_module(task)
        if module not in ("ansible.builtin.file", "ansible.builtin.copy"):
            continue
        for item in task.get("loop", [None]):
            arguments = {key: with_item(value, item) for key, value in task[module].items()}
            destination = arguments.get("dest", arguments.get("path"))
            require(isinstance(destination, str) and destination not in found,
                    f"the role installs {destination!r} twice or without a name")
            found[destination] = arguments
    return found


def check_role(base: Path, program: Any) -> None:
    """Contract 7."""
    tasks = yaml.load((ROLE / "tasks/main.yml").read_text(encoding="utf-8"), Loader=topology.UniqueKeyLoader)
    require(isinstance(tasks, list) and all(isinstance(task, dict) for task in tasks), "the role is not a task list")
    require({task_module(task) for task in tasks}
            == {"ansible.builtin.file", "ansible.builtin.copy", "ansible.builtin.include_role"},
            "contract 7: the role does more than create folders, copy files and stamp its brick")
    found = installs(tasks)
    library, settings = INSTALLED["library"], INSTALLED["settings"]
    expected = {
        settings: ("directory", "0700"), library: ("directory", "0755"),
        f"{settings}/store.json": ("file", "0600"), INSTALLED["program"]: ("file", "0755"),
        **{f"{library}/{name}": ("file", "0644") for name in LIBRARY_FILES},
    }
    require(set(found) == set(expected), f"contract 7: the role installs {sorted(found)}")
    for destination, (kind, mode) in expected.items():
        arguments = found[destination]
        require(arguments.get("owner") == "root" and arguments.get("group") == "root",
                f"contract 7: {destination} is not installed for root")
        require(arguments.get("mode") == mode and int(mode, 8) & 0o022 == 0,
                f"contract 7: {destination} has mode {arguments.get('mode')!r}, not {mode}")
        require((arguments.get("state") == "directory") is (kind == "directory"),
                f"contract 7: {destination} is not a {kind}")
        require(not {"remote_src", "follow", "force", "validate"} & set(arguments),
                f"contract 7: {destination} is installed with {sorted(arguments)}")
    require(found[INSTALLED["program"]].get("src") == "custosphera-backup.py",
            "contract 7: the program is not the role's own file")
    for name in LIBRARY_FILES:
        require(found[f"{library}/{name}"].get("src") == "{{ playbook_dir }}/../tools/" + name,
                f"contract 7: {name} is not copied from tools/")
    # The checkout is named only as the source of a copy made at apply time.
    for task in tasks:
        module = task_module(task)
        rest = {key: value for key, value in task.items() if key != module}
        arguments = {key: value for key, value in task[module].items() if key != "src"}
        texts = " ".join(strings(rest) + strings(arguments))
        require(not re.search(r"playbook_dir|role_path|inventory_dir|ansible_env|lookup|tools/", texts),
                f"contract 7: the task {task.get('name')!r} leaves something that points at the checkout")
    # The program names three paths, all of them root's: no other file decides what it runs or reads.
    paths = {node.value for node in ast.walk(ast.parse(PROGRAM.read_text(encoding="utf-8")))
             if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith("/")}
    # Beside them only the root folder, where every walk starts, and the kernel's folder of descriptors.
    require(paths == {library, f"{settings}/store.json", VIRSH[0], "/", "/proc/self/fd"},
            f"contract 7: the program names other paths than its library, its settings and virsh: {sorted(paths)}")
    last = tasks[-1]
    require(last.get("ansible.builtin.include_role") == {"name": "brick_guard", "tasks_from": "stamp"}
            and last.get("vars") == {"brick_guard_brick": "host_backup"},
            "contract 7: the last task does not stamp host_backup")
    stamps = [task for task in tasks if task_module(task) == "ansible.builtin.include_role"]
    require(len(stamps) == 1, "contract 7: the role includes more than its stamp")
    check_applied(base, program)


def relocated(value: Any, base: Path) -> Any:
    """The role's tasks for a fixture: the three installed paths below ``base``, no owner."""
    if isinstance(value, str):
        for path in INSTALLED.values():
            value = re.sub(rf"^{re.escape(path)}(?=/|$)", str(base / path.lstrip("/")), value)
        return value
    if isinstance(value, list):
        return [relocated(item, base) for item in value]
    if isinstance(value, dict):
        return {key: relocated(item, base) for key, item in value.items() if key not in ("owner", "group")}
    return value


def check_applied(base: Path, program: Any) -> None:
    """The real tasks, run by the installed Ansible on paths below a fixture."""
    host = base / "applied"
    role, guard = host / "roles/host_backup", host / "roles/brick_guard"
    (host / "playbooks").mkdir(parents=True)
    (host / "tools").mkdir()
    # Every host has the folder for local programs; the role creates only its own two.
    (host / INSTALLED["program"].lstrip("/")).parent.mkdir(parents=True)
    for name in LIBRARY_FILES:
        shutil.copyfile(ROOT / "tools" / name, host / "tools" / name)
    shutil.copytree(ROLE, role)
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text(encoding="utf-8"))
    (role / "tasks/main.yml").write_text(yaml.safe_dump(relocated(tasks, host), sort_keys=False), encoding="utf-8")
    # The stamp belongs to root on a real host; the fixture's user is not.
    shutil.copytree(ROOT / "roles/brick_guard", guard)
    for path in guard.rglob("*.yml"):
        path.write_text(re.sub(r"^ +(owner|group): root\n", "", path.read_text(), flags=re.MULTILINE))
    # A path that JSON has to quote and escape.
    store = '/srv/a "store"/caf\u00e9 \\ one'
    bricks = yaml.safe_load((ROOT / "group_vars/all/bricks.yml").read_text(encoding="utf-8"))
    (host / "inventory.yml").write_text(yaml.safe_dump({"all": {"hosts": {"fixture": {
        "ansible_connection": "local", "ansible_python_interpreter": sys.executable, **bricks,
        "brick_stamp_dir": str(host / "bricks"), "hyperlab_root": store}}}}), encoding="utf-8")
    (host / "playbooks/play.yml").write_text(yaml.safe_dump([{
        "name": "Install the backup listing", "hosts": "all", "gather_facts": False,
        "roles": ["host_backup"]}]), encoding="utf-8")
    (host / "ansible.cfg").write_text("[defaults]\n", encoding="utf-8")
    env = {**os.environ, "ANSIBLE_CONFIG": str(host / "ansible.cfg"), "ANSIBLE_NOCOLOR": "1",
           "ANSIBLE_ROLES_PATH": str(host / "roles"), "ANSIBLE_STDOUT_CALLBACK": "ansible.builtin.default",
           "ANSIBLE_LOCAL_TEMP": str(host / "local"), "ANSIBLE_REMOTE_TEMP": str(host / "remote")}

    def apply(*options: str) -> int:
        result = subprocess.run(["ansible-playbook", "-i", str(host / "inventory.yml"), *options,
                                 str(host / "playbooks/play.yml")],
                                capture_output=True, text=True, env=env, cwd=host, check=False, timeout=300)
        output = result.stdout + result.stderr
        recap = re.search(r"^fixture\s+: ok=\d+\s+changed=(\d+)\s+unreachable=0\s+failed=0\s", output, re.MULTILINE)
        require(result.returncode == 0 and recap is not None, f"contract 7: the role did not apply:\n{output}")
        assert recap is not None
        return int(recap[1])

    installed = {name: host / path.lstrip("/") for name, path in INSTALLED.items()}
    apply("--check")
    require(not any(path.exists() for path in installed.values()) and not (host / "bricks").exists(),
            "contract 7: a check mode run installed something")
    require(apply() > 0, "contract 7: the first apply changed nothing")
    require(apply() == 0, "contract 7: a second apply still changes something")

    def mode(path: Path) -> int:
        return stat.S_IMODE(path.lstat().st_mode)

    require(installed["program"].read_bytes() == PROGRAM.read_bytes() and mode(installed["program"]) == 0o755,
            "contract 7: the installed program is not the role's file, mode 0755")
    require(sorted(path.name for path in installed["library"].iterdir()) == sorted(LIBRARY_FILES)
            and mode(installed["library"]) == 0o755,
            "contract 7: the library folder holds more or less than its two files")
    for name in LIBRARY_FILES:
        copy = installed["library"] / name
        require(copy.read_bytes() == (ROOT / "tools" / name).read_bytes() and mode(copy) == 0o644
                and not copy.is_symlink(), f"contract 7: the installed {name} is not a copy of tools/{name}, mode 0644")
    settings = installed["settings"] / "store.json"
    require(mode(installed["settings"]) == 0o700 and mode(settings) == 0o600,
            "contract 7: the settings are readable by others")
    require(json.loads(settings.read_text(encoding="utf-8")) == {"store": store},
            f"contract 7: the settings do not name the store: {settings.read_text(encoding='utf-8')!r}")
    require((host / "bricks/host_backup").read_text() == "host_backup\n", "contract 7: the brick is not stamped")
    # What the role wrote is what the program reads.
    saved = program.SETTINGS
    program.SETTINGS = str(settings)
    try:
        require(program.read_store(program.library()[1]) == (store, store.split("/")[1:]),
                "contract 7: the program does not read the store the role wrote")
    finally:
        program.SETTINGS = saved


def check_brick() -> None:
    """Contract 8."""
    bricks = yaml.load((ROOT / "group_vars/all/bricks.yml").read_text(encoding="utf-8"),
                       Loader=topology.UniqueKeyLoader)
    require(bricks["brick_requires"].get("host_backup") == ["image_store"],
            f"contract 8: host_backup requires {bricks['brick_requires'].get('host_backup')}, not the image store alone")
    require(bricks["brick_playbooks"].get("host_backup") == "playbooks/host-backup.yml",
            "contract 8: host_backup does not name its playbook")
    plays = yaml.load((ROOT / "playbooks/host-backup.yml").read_text(encoding="utf-8"),
                      Loader=topology.UniqueKeyLoader)
    require(len(plays) == 1 and plays[0].get("hosts") == "hypervisor" and plays[0].get("become") is True
            and plays[0].get("roles") == [{"role": "brick_guard", "vars": {"brick_guard_brick": "host_backup"}},
                                          "host_backup"]
            and set(plays[0]) <= topology.PLAY_KEYS,
            "contract 8: the playbook does not run the role behind its guard, and nothing else")
    for entry in ("playbooks/v1-host.yml", "playbooks/lab.yml"):
        closure = topology.playbook_closure(ROOT, entry)
        roles = [name for name, *_ in closure.roles]
        require("foundation.yml" in closure.files and "image_store" in roles,
                f"contract 8: the imports of {entry} were not followed: {closure.files}")
        require("host-backup.yml" not in closure.files, f"contract 8: {entry} imports host-backup.yml")
        require("host_backup" not in roles, f"contract 8: {entry} runs the host_backup role")
    page = (ROOT / "docs/playbooks.md").read_text(encoding="utf-8")
    narrow = page.split("\n## Narrow host reconciliation\n")[1].split("\n## ")[0]
    entry = [item for item in re.split(r"^- ", narrow, flags=re.MULTILINE) if item.startswith("`host-backup.yml`")]
    require(len(entry) == 1 and "`sudo custosphera-backup list`" in " ".join(entry[0].split()),
            "the narrow playbooks do not describe host-backup.yml and its command")


def main() -> int:
    program = load_program()
    check_constants(program)
    with tempfile.TemporaryDirectory(prefix="host-backup-contract-") as directory:
        # Every folder on the way to a store is opened by itself: the base is named without a link.
        base = Path(directory).resolve()
        check_not_root(base / "not-root", program)
        check_eight_rows(base / "eight", program)
        check_unreadable_records(base, program)
        check_refusals(base, program)
        check_virsh(base, program)
        check_every_kind_was_seen()
        check_role(base, program)
        check_brick()
    print("Host backup listing contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
