#!/usr/bin/env python3
"""A new host makes the key it enters its Machines with.

hyperlabctl and playbooks/vm-guest-inventory.yml read one key pair,
~/.ssh/hyperlab_ed25519 of the administrator. The base role makes it on a host
that has neither half, and never replaces, follows or prints what is already
there. This contract runs the role's own tasks with the installed Ansible and
the real ssh-keygen. Each fake host has a copy of the role, a temporary home,
a getent that answers with that home, a sudo that gives no privilege and
records whom the role became, and a recorder in front of ssh-keygen. It
requires:

  1. on an empty home the tasks, reached through the import in main.yml, make
     a pair that hyperlabctl accepts, without a passphrase, in a directory of
     mode 0700 and a private half of mode 0600; ssh-keygen gets the reviewed
     arguments and no standard input; a second run changes nothing;
  2. whatever is already there stays byte for byte and link for link, and the
     run succeeds: a complete pair says nothing, and one half alone, a link,
     a directory, or an SSH directory or a home that is not a real directory
     of the account, written by the account alone, is named in one sentence;
  3. a first run with -vvv --diff shows neither half;
  4. a check mode run makes nothing and names what an apply would make, with
     and without ssh-keygen; before the account exists it says so, which no
     other run may do;
  5. everything below the home runs as the account, never as root: the look,
     the directory and ssh-keygen are in one block that becomes it, and
     ssh-keygen was called through that become. Ansible leaves out a become
     to the account it believes it already is, so the block asks who runs it
     and touches nothing as anybody else.

The task that installs openssh needs root and pacman: it is read here, and
left out of the copy that runs. Before anything runs, the contract requires
that the tasks take the home from the account database only, because the
account of a fake host is the one that runs this file.
"""

from __future__ import annotations

import base64
import getpass
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))

from hyperlabctl.machine_provision import guest_key  # noqa: E402

TASKS = ROOT / "roles/base/tasks/guest-key.yml"
KEY = "hyperlab_ed25519"
ACCOUNT = getpass.getuser()
# Words of the three messages that no task name has.
LEFT = "nothing was changed, and Machines cannot be entered until this is settled"
MADE = "Made the Machine key"
PREVIEW = "Check mode: nothing was made"
NO_ACCOUNT = "does not exist yet"

GETENT = r"""#!/usr/bin/env python3
import os, sys
from pathlib import Path
if len(sys.argv) != 3 or sys.argv[1] != "passwd":
    sys.exit(1)
for entry in Path(os.environ["GUEST_KEY_FIXTURE"], "passwd").read_text().splitlines():
    if entry.split(":")[0] == sys.argv[2]:
        print(entry)
        sys.exit(0)
sys.exit(2)
"""

# sudo [-H -S -n] -u ACCOUNT COMMAND: the command runs as whoever runs the
# contract, and learns from the environment whom it was meant to be.
SUDO = r"""#!/usr/bin/env python3
import os, sys
from pathlib import Path
words, account = sys.argv[1:], "root"
while words and words[0].startswith("-"):
    if words.pop(0) == "-u":
        account = words.pop(0)
with Path(os.environ["GUEST_KEY_FIXTURE"], "became").open("a") as log:
    log.write(account + "\n")
os.environ["GUEST_KEY_AS"] = account
os.execvp(words[0], words)
"""

# The real ssh-keygen, after a record of how it was called. It writes only
# inside the fixture, whatever path a broken role gives it.
KEYGEN = r"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
state, words = Path(os.environ["GUEST_KEY_FIXTURE"]), sys.argv[1:]
with (state / "keygen").open("a") as log:
    log.write(json.dumps({"as": os.environ.get("GUEST_KEY_AS"), "argv": words,
                          "stdin": os.readlink("/proc/self/fd/0")}) + "\n")
target = words[words.index("-f") + 1] if "-f" in words[:-1] else ""
if not target.startswith(str(state / "world") + "/"):
    sys.exit("the contract's ssh-keygen writes only inside its fixture")
os.execv(os.environ["GUEST_KEY_REAL"], ["ssh-keygen", *words])
"""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def flat(tasks: list[dict]) -> Iterator[dict]:
    """Every task, the ones inside a block after the block itself."""
    for task in tasks:
        yield task
        yield from flat(task.get("block", []))


def strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from strings(key)
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def module_of(task: dict) -> str:
    names = [key for key in task if "." in key or key == "block"]
    require(len(names) == 1, f"a task of guest-key.yml does not name one module: {sorted(task)}")
    return names[0]


def role_tasks() -> list[dict]:
    require(TASKS.is_file(), "roles/base/tasks/guest-key.yml is missing: no role makes the Machine key")
    return yaml.safe_load(TASKS.read_text())


def keygen_path() -> str:
    defaults = yaml.safe_load((ROOT / "roles/base/defaults/main.yml").read_text())
    path = defaults.get("base_guest_key_keygen_path")
    require(path == "/usr/bin/ssh-keygen", f"the role looks for ssh-keygen at {path!r}")
    require(Path(path).is_file(), f"this contract needs the real ssh-keygen at {path}")
    return path


def check_home_source() -> None:
    """The home is the account database's answer, read once, and nothing else."""
    tasks = role_tasks()
    for text in strings(tasks):
        for word in ("~", "/home", "/root", "HOME", "ansible_env", "ansible_user_dir", "expanduser"):
            require(word not in text, f"a task builds a path from {word!r}, not from the account database: {text!r}")
    asked = [task["ansible.builtin.getent"] for task in flat(tasks) if "ansible.builtin.getent" in task]
    require(asked == [{"database": "passwd", "key": "{{ admin_user }}", "fail_key": False}],
            f"the account database is not asked once for the administrator: {asked}")
    blocks = [task for task in tasks if "block" in task]
    require(len(blocks) == 1, f"guest-key.yml has {len(blocks)} blocks, not one")
    names = blocks[0].get("vars", {})
    require(" ".join(names.get("base_guest_key_home", "").split())
            == "{{ ansible_facts.getent_passwd[admin_user][4] }}",
            "the home is not the fifth field of the account's entry")
    require(names.get("base_guest_key_dir") == "{{ base_guest_key_home }}/.ssh"
            and names.get("base_guest_key_path") == "{{ base_guest_key_dir }}/" + KEY,
            "the key is not .ssh/hyperlab_ed25519 below that home")


def check_role_runs_it() -> None:
    tasks = yaml.safe_load((ROOT / "roles/base/tasks/main.yml").read_text())
    imports = [number for number, task in enumerate(tasks)
               if task.get("ansible.builtin.import_tasks") == "guest-key.yml"]
    require(len(imports) == 1 and set(tasks[imports[0]]) == {"name", "ansible.builtin.import_tasks"},
            "the base role does not always run its Machine key tasks")
    names = [task["name"] for task in tasks]
    require(names.index("Create the admin user in wheel") < imports[0],
            "the Machine key is made before the account exists")
    require(imports[0] < names.index("Record that the base brick landed"),
            "the base brick is stamped before the Machine key is made")
    require(not any("tags" in task for task in flat(role_tasks())), "a tag can hide a Machine key task")


def check_package() -> None:
    """openssh brings ssh-keygen; nothing in the file starts or enables a unit."""
    tasks = role_tasks()
    require({key: value for key, value in tasks[0].items() if key != "name"}
            == {"community.general.pacman": {"name": "openssh", "state": "present"}},
            "the first task does not install openssh, and only that")
    modules = {module_of(task) for task in flat(tasks)}
    allowed = {"community.general.pacman", "ansible.builtin.getent", "ansible.builtin.assert", "ansible.builtin.debug",
               "ansible.builtin.stat", "ansible.builtin.set_fact", "ansible.builtin.file", "ansible.builtin.command",
               "block"}
    require(modules <= allowed, f"the Machine key tasks use more than they need: {sorted(modules - allowed)}")
    require(not any("notify" in task for task in flat(tasks)), "a Machine key task calls a handler")


class Host:
    """One fake host: its copy of the role, its home and what was asked of sudo and ssh-keygen."""

    def __init__(self, base: Path, name: str, *, account: bool = True, uid: int | None = None,
                 home: str | None = None) -> None:
        self.state = base / re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        self.world = self.state / "world"
        self.home = self.world / "home"
        self.elsewhere = self.world / "elsewhere"
        self.ssh = self.home / ".ssh"
        for directory in (self.state / "bin", self.home, self.elsewhere):
            directory.mkdir(parents=True)
        # Whatever the umask of whoever runs the contract.
        self.home.chmod(0o755)
        for tool, source in (("bin/getent", GETENT), ("bin/sudo", SUDO), ("keygen-recorder", KEYGEN)):
            (self.state / tool).write_text(source)
            (self.state / tool).chmod(0o755)
        entry = (f"{ACCOUNT}:x:{os.getuid() if uid is None else uid}:{os.getgid()}:The administrator:"
                 f"{self.home if home is None else home}:/bin/bash\n")
        (self.state / "passwd").write_text(entry if account else "")
        (self.state / "ansible.cfg").write_text("[defaults]\n")
        self.roles = self.state / "checkout/roles"
        shutil.copytree(ROOT / "roles/base", self.roles / "base", ignore=shutil.ignore_patterns("__pycache__"))
        tasks = self.roles / "base/tasks"
        # Without the package task: an ordinary account installs nothing.
        (tasks / "guest-key.yml").write_text(yaml.safe_dump(role_tasks()[1:], sort_keys=False))
        # The way main.yml reaches the tasks, and nothing else of main.yml.
        main = yaml.safe_load((tasks / "main.yml").read_text())
        (tasks / "entry.yml").write_text(yaml.safe_dump(
            [task for task in main if task.get("ansible.builtin.import_tasks") == "guest-key.yml"], sort_keys=False))

    def run(self, *, check: bool = False, verbose: bool = False, keygen: str | None = None) -> tuple[bool, int, str]:
        """(succeeded, changed tasks, output) of the role's tasks."""
        play = self.state / "play.yml"
        play.write_text(yaml.safe_dump([{
            "name": "Run the Machine key tasks", "hosts": "localhost", "gather_facts": False,
            "vars": {"admin_user": ACCOUNT,
                     "base_guest_key_keygen_path": keygen or str(self.state / "keygen-recorder")},
            "tasks": [{"name": "Machine key", "ansible.builtin.include_role": {"name": "base", "tasks_from": "entry"}}],
        }]))
        env = {**os.environ, "PATH": f"{self.state / 'bin'}:{os.environ['PATH']}",
               "GUEST_KEY_FIXTURE": str(self.state), "GUEST_KEY_REAL": keygen_path(),
               "ANSIBLE_ROLES_PATH": str(self.roles), "ANSIBLE_CONFIG": str(self.state / "ansible.cfg"),
               "ANSIBLE_STDOUT_CALLBACK": "ansible.builtin.default", "ANSIBLE_NOCOLOR": "1",
               # Ansible leaves out a become to the account that already runs it;
               # here that is every become, and the record needs them.
               "ANSIBLE_BECOME_METHOD": "sudo", "ANSIBLE_BECOME_EXE": "sudo", "ANSIBLE_BECOME_ALLOW_SAME_USER": "1",
               "ANSIBLE_PYTHON_INTERPRETER": sys.executable,
               "ANSIBLE_LOCAL_TEMP": str(self.state / "local"), "ANSIBLE_REMOTE_TEMP": str(self.state / "remote")}
        env.pop("GUEST_KEY_AS", None)
        result = subprocess.run(
            ["ansible-playbook", "-i", "localhost,", "-c", "local", *(["--check"] if check else []),
             *(["-vvv", "--diff"] if verbose else []), str(play)],
            capture_output=True, text=True, env=env, cwd=self.state, check=False)
        output = result.stdout + result.stderr
        recap = re.search(r"^localhost\s*:.*\bchanged=(\d+)", output, re.M)
        require(recap is not None, f"the Machine key tasks did not run:\n{output}")
        return result.returncode == 0, int(recap.group(1)), output

    def lines(self, record: str) -> list[str]:
        path = self.state / record
        return path.read_text().splitlines() if path.exists() else []

    def keygen_calls(self) -> list[dict]:
        return [json.loads(line) for line in self.lines("keygen")]

    def snapshot(self) -> dict[str, tuple]:
        """Every path of the home and beside it: kind, mode, inode, time, target and bytes."""
        seen: dict[str, tuple] = {}
        paths = [self.world]
        for directory, directories, files in os.walk(self.world, followlinks=False):
            paths += [Path(directory) / name for name in directories + files]
        for path in paths:
            status = path.lstat()
            seen[str(path.relative_to(self.world))] = (
                stat.S_IFMT(status.st_mode), stat.S_IMODE(status.st_mode), status.st_ino, status.st_mtime_ns,
                os.readlink(path) if stat.S_ISLNK(status.st_mode) else None,
                path.read_bytes() if stat.S_ISREG(status.st_mode) else None)
        return seen

    def make_pair(self, directory: Path | None = None, passphrase: str = "") -> None:
        directory = directory or self.ssh
        directory.mkdir(exist_ok=True)
        directory.chmod(0o700)
        subprocess.run([keygen_path(), "-q", "-t", "ed25519", "-N", passphrase, "-C", "fixture",
                        "-f", str(directory / KEY)], check=True, stdin=subprocess.DEVNULL, capture_output=True)


def said(output: str) -> str:
    return " ".join(output.split())


def bodies(host: Host) -> list[str]:
    """What must never be shown: the lines of both halves, and each file as a module would return it."""
    private, public = (host.ssh / KEY).read_bytes(), (host.ssh / f"{KEY}.pub").read_bytes()
    secret = [line for line in private.decode().splitlines() if not line.startswith("-----")]
    require(len(secret) > 3 and len(public.split()) == 3, "the fixture did not read a key pair")
    return [*secret, public.split()[1].decode(), base64.b64encode(private).decode(), base64.b64encode(public).decode()]


def check_new_host(base: Path) -> Host:
    host = Host(base, "new")
    ok, changed, output = host.run()
    require(ok, f"the first apply on an empty home failed:\n{output}")
    require((host.ssh / KEY).is_file() and (host.ssh / f"{KEY}.pub").is_file(),
            f"an apply on an empty home made no Machine key:\n{output}")
    require(changed == 2, f"the first apply reports {changed} changes, not the directory and the key")
    accepted = guest_key(host.home)
    derived = subprocess.run([keygen_path(), "-y", "-P", "", "-f", str(host.ssh / KEY)], check=False,
                             capture_output=True, text=True, stdin=subprocess.DEVNULL)
    require(derived.returncode == 0, "the private half asks for a passphrase, or is not a key")
    require(" ".join(derived.stdout.split()[:2]) == accepted["line"], "the two halves are not one pair")
    require((host.ssh / f"{KEY}.pub").read_text().split()[2:] == ["custosphera-machines"],
            "the public half does not say what the key is for")
    for path, mode in ((host.ssh, 0o700), (host.ssh / KEY, 0o600)):
        status = path.lstat()
        require(stat.S_IMODE(status.st_mode) == mode and status.st_uid == os.getuid(),
                f"{path.name} is not the account's, with mode {mode:o}: {stat.S_IMODE(status.st_mode):o}")
    calls = host.keygen_calls()
    require([call["argv"] for call in calls] == [
        ["-q", "-t", "ed25519", "-N", "", "-C", "custosphera-machines", "-f", str(host.ssh / KEY)]],
        f"ssh-keygen was not called once with the reviewed arguments: {calls}")
    require(calls[0]["stdin"] == "/dev/null", f"ssh-keygen could be asked a question: its input was {calls[0]['stdin']}")
    require(MADE in said(output) and str(host.ssh / KEY) in said(output), "the apply does not say what it made")
    require(LEFT not in said(output) and PREVIEW not in said(output), f"a new key was reported as a problem:\n{output}")

    before = host.snapshot()
    ok, changed, output = host.run()
    require(ok and changed == 0, f"the second apply is not changed=0:\n{output}")
    require(host.snapshot() == before and len(host.keygen_calls()) == 1, "the second apply touched the key")
    for words in (LEFT, MADE, PREVIEW):
        require(words not in said(output), f"a complete pair made the role say {words!r}")

    # An SSH directory that is already there keeps its mode.
    kept = Host(base, "an open ssh directory")
    kept.ssh.mkdir()
    kept.ssh.chmod(0o755)
    ok, changed, output = kept.run()
    require(ok and guest_key(kept.home)["line"], f"an empty SSH directory got no key:\n{output}")
    require(stat.S_IMODE(kept.ssh.lstat().st_mode) == 0o755 and changed == 1, "an existing SSH directory was changed")
    return host


def check_existing(base: Path) -> None:
    def passphrase(host: Host) -> None:
        host.make_pair(passphrase="a passphrase nobody types here")

    def only(half: str) -> Callable[[Host], None]:
        def prepare(host: Host) -> None:
            host.make_pair()
            (host.ssh / (KEY if half == "public" else f"{KEY}.pub")).unlink()
        return prepare

    def link(name: str) -> Callable[[Host], None]:
        def prepare(host: Host) -> None:
            host.ssh.mkdir(mode=0o700)
            (host.ssh / name).symlink_to(host.elsewhere / "missing")
        return prepare

    def directory(name: str) -> Callable[[Host], None]:
        def prepare(host: Host) -> None:
            host.ssh.mkdir(mode=0o700)
            (host.ssh / name).mkdir()
        return prepare

    def pair_through_a_link(host: Host) -> None:
        host.make_pair(host.elsewhere)
        host.ssh.mkdir(mode=0o700)
        (host.ssh / KEY).symlink_to(host.elsewhere / KEY)
        shutil.copy(host.elsewhere / f"{KEY}.pub", host.ssh / f"{KEY}.pub")

    def ssh_link(host: Host) -> None:
        host.ssh.symlink_to(host.elsewhere)

    def ssh_link_with_a_pair(host: Host) -> None:
        host.make_pair(host.elsewhere)
        host.ssh.symlink_to(host.elsewhere)

    def ssh_link_to_missing(host: Host) -> None:
        host.ssh.symlink_to(host.elsewhere / "missing")

    def ssh_file(host: Host) -> None:
        host.ssh.write_text("")

    def ssh_closed(host: Host) -> None:
        host.ssh.mkdir()
        host.ssh.chmod(0)

    def ssh_mode(mode: int, pair: bool = False) -> Callable[[Host], None]:
        def prepare(host: Host) -> None:
            if pair:
                host.make_pair()
            else:
                host.ssh.mkdir()
            host.ssh.chmod(mode)
        return prepare

    def home_mode(mode: int) -> Callable[[Host], None]:
        def prepare(host: Host) -> None:
            host.home.chmod(mode)
        return prepare

    def pipe(host: Host) -> None:
        host.ssh.mkdir(mode=0o700)
        os.mkfifo(host.ssh / KEY)

    def no_home(host: Host) -> None:
        host.home.rmdir()

    def home_link(host: Host) -> None:
        host.home.rmdir()
        host.home.symlink_to(host.elsewhere)

    def nothing(host: Host) -> None:
        pass

    private, public = f".ssh/{KEY}", f".ssh/{KEY}.pub"
    alone, kind = "{0} is there without {1}", "{0} is not a regular file"
    real = "{0} is not a real directory that belongs to " + ACCOUNT
    owned = "{0} is not a directory that belongs to " + ACCOUNT
    guarded = "{0} is not a directory that only " + ACCOUNT + " can write to"
    # (the case, how the home is prepared, how the sentence starts, what it names, what the account database says)
    cases: list[tuple[str, Callable[[Host], None], str | None, tuple[str, ...], dict]] = [
        ("a pair with a passphrase", passphrase, None, (), {}),
        ("a pair in a directory nobody can write to", ssh_mode(0o500, pair=True), None, (), {}),
        ("only the private half", only("private"), alone, (private, public), {}),
        ("only the public half", only("public"), alone, (public, private), {}),
        ("the private half is a link to a missing file", link(KEY), alone, (private, public), {}),
        ("the public half is a link to a missing file", link(f"{KEY}.pub"), alone, (public, private), {}),
        ("the private half is a directory", directory(KEY), alone, (private, public), {}),
        ("the public half is a directory", directory(f"{KEY}.pub"), alone, (public, private), {}),
        ("the private half is a pipe", pipe, alone, (private, public), {}),
        ("a pair whose private half is a link", pair_through_a_link, kind, (private,), {}),
        ("the SSH directory is a link", ssh_link, real, (".ssh",), {}),
        ("the SSH directory is a link to a pair", ssh_link_with_a_pair, real, (".ssh",), {}),
        ("the SSH directory is a link to a missing one", ssh_link_to_missing, real, (".ssh",), {}),
        ("the SSH directory is a file", ssh_file, real, (".ssh",), {}),
        ("others can write to the SSH directory", ssh_mode(0o777), guarded, (".ssh",), {}),
        ("others can write to the home", home_mode(0o775), guarded, ("",), {}),
        ("the home is missing", no_home, owned, ("",), {}),
        ("the home is a link", home_link, owned, ("",), {}),
        ("the tasks run as another account", nothing, "{0} would be written by another account than " + ACCOUNT,
         ("",), {"uid": os.getuid() + 1}),
        ("the home is not a whole path", nothing,
         f"The home of {ACCOUNT} in the account database is not an absolute path", (), {"home": "somewhere/home"}),
    ]
    # Root reads and writes whatever the mode says, so only an ordinary account sees these.
    if os.geteuid() != 0:
        cases += [
            ("the SSH directory cannot be read", ssh_closed, "{0} could not be looked at", (private,), {}),
            ("the SSH directory cannot be written", ssh_mode(0o500), guarded, (".ssh",), {}),
            ("the home cannot be written", home_mode(0o555), guarded, ("",), {}),
        ]

    def attempt(case: tuple[str, Callable[[Host], None], str | None, tuple[str, ...], dict]) -> str | None:
        """What went wrong in this case, so that one break shows every case it reaches."""
        label, prepare, start, named, database = case
        host = Host(base, label, **database)
        prepare(host)
        before = host.snapshot()
        try:
            ok, changed, output = host.run()
            after = host.snapshot()
        finally:
            # So that the fixture can be removed.
            for directory in (host.home, host.ssh):
                if directory.is_dir() and not directory.is_symlink():
                    directory.chmod(0o700)
        if after != before:
            return (f"{label}: the apply changed "
                    f"{sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))}")
        if not ok:
            return f"{label}: the apply did not go on:\n{output}"
        if changed or host.keygen_calls():
            return f"{label}: the apply reports a change:\n{output}"
        if start is None:
            return f"{label}: a complete pair was reported:\n{output}" if LEFT in said(output) else None
        sentence = start.format(*(str(host.home / name) if name else str(host.home) for name in named))
        if f'"msg": "{sentence}' not in said(output) or said(output).count(LEFT) != 1:
            return f"{label}: the apply does not say in one sentence: {sentence}\n{output}"
        return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        failures = [failure for failure in pool.map(attempt, cases) if failure]
    require(not failures, "\n".join(failures))


def check_never_shown(base: Path) -> None:
    host = Host(base, "watched")
    ok, _, output = host.run(verbose=True)
    require(ok and "base_guest_key_keygen_path" not in output and str(host.ssh / KEY) in output,
            f"the verbose apply did not show its tasks:\n{output}")
    for body in bodies(host):
        require(body not in output, "an apply with -vvv --diff shows a half of the Machine key")


def check_check_mode(base: Path) -> None:
    messages = []
    for label, keygen in (("previewed with ssh-keygen", None), ("previewed without ssh-keygen", "absent/ssh-keygen")):
        host = Host(base, label)
        before = host.snapshot()
        ok, _, output = host.run(check=True, keygen=keygen and str(host.state / keygen))
        require(ok, f"{label}: the check mode run failed:\n{output}")
        require(host.snapshot() == before and not host.keygen_calls(), f"{label}: check mode changed the home")
        text = said(output)
        require(PREVIEW in text and all(str(path) in text for path in (host.ssh, host.ssh / KEY, host.ssh / f"{KEY}.pub")),
                f"{label}: check mode does not name what an apply would make:\n{output}")
        require(MADE not in text and LEFT not in text, f"{label}: check mode says more than a preview:\n{output}")
        messages.append(re.search(r'"msg": "(Check mode: [^"]*)"', text.replace(str(host.state), "")))
    require(None not in messages and messages[0].group(1) == messages[1].group(1),
            "the preview depends on whether ssh-keygen is installed")

    bare = Host(base, "no account yet", account=False)
    before = bare.snapshot()
    ok, changed, output = bare.run(check=True)
    require(ok and changed == 0 and NO_ACCOUNT in said(output) and bare.snapshot() == before,
            f"a check mode run before the account exists did not only describe:\n{output}")
    ok, _, output = bare.run()
    require(not ok and bare.snapshot() == before and not bare.keygen_calls(),
            f"an apply passed over a missing administrator account:\n{output}")


def check_account(made: Host) -> None:
    """Nothing below the home is done as root."""
    calls = made.keygen_calls()
    require([call["as"] for call in calls] == [ACCOUNT], f"ssh-keygen did not run as the administrator: {calls}")
    became = set(made.lines("became"))
    require(became == {ACCOUNT}, f"the tasks below the home became {sorted(became)}")

    tasks = role_tasks()
    block = next(task for task in tasks if "block" in task)
    require(block.get("become") is True and block.get("become_user") == "{{ admin_user }}",
            "the tasks below the home do not become the administrator")
    for task in flat(tasks):
        inside = any(task is member for member in block["block"])
        require(task is block or not {"become", "become_user", "become_method", "delegate_to", "remote_user"} & set(task),
                f"{task['name']!r} chooses who runs it")
        if module_of(task) in ("ansible.builtin.stat", "ansible.builtin.file", "ansible.builtin.command"):
            require(inside, f"{task['name']!r} touches the home outside the block that becomes the administrator")
    looks = [task for task in block["block"] if "ansible.builtin.stat" in task]
    require(len(looks) == 1 and all(looks[0]["ansible.builtin.stat"].get(option) is False for option in
                                    ("follow", "get_checksum", "get_mime", "get_attributes")),
            "the look follows links, or reads more than names and kinds")
    require(looks[0].get("when") == "base_guest_key_as_owner | bool", "the look does not wait for the right account")
    made_as = [task["ansible.builtin.file"] for task in block["block"] if "ansible.builtin.file" in task]
    require(made_as == [{"path": "{{ base_guest_key_dir }}", "state": "directory", "mode": "0700", "follow": False}],
            f"the SSH directory is not made as a plain 0700 directory, through no link: {made_as}")
    commands = [task["ansible.builtin.command"]["argv"][:2] for task in block["block"]
                if "ansible.builtin.command" in task]
    require(commands == [["id", "-u"], ["/bin/sh", "-c"]],
            f"the block runs more than the question of who it is and ssh-keygen: {commands}")


def main() -> int:
    check_home_source()
    check_role_runs_it()
    check_package()
    with tempfile.TemporaryDirectory(prefix="hyperlab-guest-key-") as temporary:
        base = Path(temporary).resolve()
        made = check_new_host(base)
        check_existing(base)
        check_never_shown(base)
        check_check_mode(base)
        check_account(made)
    print("Host guest key contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
