#!/usr/bin/env python3
"""The disposable browser image has its recipe (ADR 0030, option A, Firefox).

  1. playbooks/guest-arch-browser.yml is one play of the reviewed role and
     passes Ansible's syntax check; the role's check-mode fixture, every
     task condition evaluated by Ansible itself, skips exactly what needs
     the packages or the account a fresh guest does not have, and runs
     everything on a real apply; the role's file steps, run by Ansible in
     an empty directory, preview every file in a check run, write them all
     in an apply and change nothing in a second one;
  2. the greetd configuration, rendered by Ansible from the role defaults
     and parsed as TOML, starts cage with Firefox as the browser account;
     the account has a UID below 1000, no supplementary group and no
     sudo rule, and the role proves that on the guest; the role installs
     and enables that session, keeps its memory out of the swap file and
     core dumps, lets systemd restart it without a limit, and records its
     brick last;
  3. the Workbench leftover scan, given the image's passwd with that
     account, reports nothing: the account survives generalization;
  4. browser-disposable is still a draft whose reason names only the
     missing sealed image, and arch-browser is still the placeholder the
     seal replaces;
  5. the candidate VM spec, the image and the capture guide agree: the
     standard device on dirty, no clipboard and no shared folder, and a
     Workbench profile whose network is dirty; the manifest the seal
     renders, with the corrections the guide lists, is the reviewed image;
  6. Firefox keeps no password, no account, no history and no updater.

No host is contacted: the only tasks that run are the role's file steps, on
this machine, with every path moved into a temporary directory.
"""

from __future__ import annotations

import configparser
import os
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any

import yaml
from ansible.errors import AnsibleError
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))

import workbench  # noqa: E402
from hyperlabctl.machine_factory import template_catalog  # noqa: E402

PLAYBOOK = "playbooks/guest-arch-browser.yml"
ROLE = "guest_disposable_browser"
ROLE_DIR = ROOT / "roles" / ROLE
TEMPLATE = ROOT / "templates/browser-disposable.yml"
IMAGE = ROOT / "images/arch-browser.yml"
SPEC = ROOT / "vm-specs/arch-browser.yml"
GUIDE = ROOT / "docs/disposable-browser-capture.md"
ADR = ROOT / "docs/adr/0030-disposable-browser-image.md"

# Tasks a check run on a guest that never had the session must skip: they
# need the account or the greetd unit, which the run did not install.
CHECK_SKIPPED = {
    "Enable greetd",
    "Read the browser session account",
    "Read the browser session account's groups",
    "Require a system account with no login and no administrator group",
}
RELOAD = "Reload systemd after a unit change"
UNIT_FILES = ("guest_disposable_browser_home_mount", "guest_disposable_browser_greetd_dropin",
              "guest_disposable_browser_slice")
FILE_MODULES = ("ansible.builtin.file", "ansible.builtin.template", "ansible.builtin.copy")
STAMP = "Record that the guest_disposable_browser brick landed"
ACCOUNT_PROOF = "Require a system account with no login and no administrator group"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def load(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def defaults() -> dict[str, Any]:
    return load(ROLE_DIR / "defaults/main.yml")


def tasks() -> list[dict[str, Any]]:
    loaded = load(ROLE_DIR / "tasks/main.yml")
    require(isinstance(loaded, list) and loaded, "the role has no task list")
    return loaded


def task_named(name: str) -> dict[str, Any]:
    found = [task for task in tasks() if task.get("name") == name]
    require(len(found) == 1, f"expected one task named {name!r}, found {len(found)}")
    return found[0]


def render(text: str, variables: dict[str, Any]) -> str:
    templar = Templar(loader=DataLoader(), variables=variables)
    return templar.template(trust_as_template(text))


# ---------------------------------------------------------------- contract 1


def check_playbook() -> None:
    plays = load(ROOT / PLAYBOOK)
    require(isinstance(plays, list) and len(plays) == 1, "the browser playbook is not one play")
    play = plays[0]
    require(set(play) == {"name", "hosts", "become", "roles"}, f"unexpected play keys {sorted(play)}")
    require(play["hosts"] == "workstations", "the browser session is built only in guests")
    require(play["become"] is True, "the session needs root on the candidate guest")
    require(play["roles"] == [ROLE], f"the browser playbook runs {play['roles']}")
    result = subprocess.run(
        ["ansible-playbook", "--syntax-check", "-i", "inventory.ini", PLAYBOOK],
        cwd=ROOT, capture_output=True, text=True, timeout=120, check=False,
    )
    require(result.returncode == 0, f"syntax check failed: {result.stderr[-2000:]}")


def runs(task: dict[str, Any], variables: dict[str, Any]) -> bool:
    """Ansible's own evaluation of a task's when: a list is a conjunction."""
    loader = DataLoader()
    raw_tasks = loader.load_from_file(str(ROLE_DIR / "tasks/main.yml"), cache="none",
                                      trusted_as_template=True)
    trusted = next(item for item in raw_tasks if item.get("name") == task["name"])
    scope = dict(variables)
    scope.update(trusted.get("vars", {}))
    guard = trusted.get("when", [])
    conditions = guard if isinstance(guard, list) else [guard]
    templar = Templar(loader=loader, variables=scope)
    try:
        return all(templar.evaluate_conditional(item) for item in conditions)
    except AnsibleError as exc:
        raise AssertionError(f"{task['name']} depends on what the fixture does not know: {exc}") from exc


def fixture(check_mode: bool, fresh: bool) -> dict[str, Any]:
    """A guest in check mode that never had the session, or a real apply."""
    variables = dict(defaults())
    variables.update({
        "ansible_check_mode": check_mode,
        "group_names": ["workstations"],
        **{name: {"changed": True} for name in UNIT_FILES},
        "guest_disposable_browser_greetd_unit": {"stat": {"exists": not fresh}},
    })
    return variables


def check_mode_fixture() -> None:
    names = [task["name"] for task in tasks()]
    require(len(names) == len(set(names)), "two role tasks share a name")
    missing = CHECK_SKIPPED - set(names)
    require(not missing, f"the fixture names tasks the role does not have: {sorted(missing)}")

    fresh_check = fixture(check_mode=True, fresh=True)
    skipped = {task["name"] for task in tasks() if not runs(task, fresh_check)}
    require(skipped == CHECK_SKIPPED,
            f"a check run on a fresh guest skips {sorted(skipped)}, expected {sorted(CHECK_SKIPPED)}")

    applied = fixture(check_mode=False, fresh=False)
    skipped = {task["name"] for task in tasks() if not runs(task, applied)}
    require(not skipped, f"a real apply skips {sorted(skipped)}")

    # A check run on a guest that already has the session previews it all.
    built_check = fixture(check_mode=True, fresh=False)
    skipped = {task["name"] for task in tasks() if not runs(task, built_check)}
    expected = {name for name in CHECK_SKIPPED if name.startswith(("Read", "Require"))}
    require(skipped == expected, f"a check run on a built guest skips {sorted(skipped)}")

    # Any one changed unit file reloads systemd; none changed, none reloads.
    reload_task = task_named(RELOAD)
    idle = {**applied, **{name: {"changed": False} for name in UNIT_FILES}}
    require(not runs(reload_task, idle), "systemd is reloaded when no unit file changed")
    for name in UNIT_FILES:
        require(runs(reload_task, {**idle, name: {"changed": True}}), f"a change of {name} does not reload systemd")

    for name in ("Create the browser session group", "Create the browser session account",
                 "Create the mount point of the memory-only home"):
        require("when" not in task_named(name), f"{name} must run, or preview, in every run")
    mount_point = task_named("Create the mount point of the memory-only home")["ansible.builtin.command"]
    require(mount_point.get("creates") == "{{ guest_disposable_browser_home }}",
            "the mount point step is not previewed in check mode, or touches the mounted home")


def moved_file_steps(root: Path) -> list[dict[str, Any]]:
    """The file steps of the role and of its brick record, below root.

    Only the target moves, the template source becomes absolute, and the
    owner is dropped because the contract does not run as root
    (check_installation holds the owner).
    """
    moved = []
    for task in tasks() + load(ROOT / "roles/brick_guard/tasks/stamp.yml"):
        module = next((name for name in FILE_MODULES if name in task), None)
        if module is None:
            continue
        args = {key: value for key, value in task[module].items() if key not in ("owner", "group")}
        target = "path" if "path" in args else "dest"
        args[target] = f"{root}{args[target]}"
        if module == "ansible.builtin.template":
            args["src"] = str(ROLE_DIR / "templates" / args["src"])
        moved.append({**task, module: args})
    return moved


def check_file_steps() -> None:
    """Run the file steps: a check run on a fresh guest, an apply, a second one."""
    with tempfile.TemporaryDirectory(prefix="disposable-browser-") as directory:
        tmp = Path(directory)
        root = tmp / "guest"
        # The one directory the role writes to that every Arch guest has.
        (root / "etc/systemd/system").mkdir(parents=True)
        before = sorted(root.rglob("*"))
        steps = moved_file_steps(root)
        bricks = load(ROOT / "group_vars/all/bricks.yml")
        play = tmp / "play.yml"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            "vars": {**defaults(), "brick_stamp_dir": bricks["brick_stamp_dir"], "brick_guard_brick": ROLE},
            "tasks": steps,
        }], sort_keys=False), encoding="utf-8")
        environment = {**os.environ, "ANSIBLE_NOCOLOR": "1", "ANSIBLE_LOCAL_TEMP": str(tmp / "local"),
                       "ANSIBLE_REMOTE_TEMP": str(tmp / "remote")}

        def run(label: str, changed: int, *options: str) -> None:
            result = subprocess.run(["ansible-playbook", "-i", "localhost,", *options, str(play)], cwd=ROOT,
                                    env=environment, capture_output=True, text=True, timeout=120, check=False)
            require(result.returncode == 0, f"{label} fails: {(result.stdout + result.stderr)[-1500:]}")
            recap = re.search(r"^localhost\s*:(.*)$", result.stdout, re.MULTILINE)
            require(recap is not None, f"{label} has no recap")
            counts = dict(re.findall(r"(\w+)=(\d+)", recap.group(1)))
            require((counts["ok"], counts["changed"], counts["skipped"]) == (str(len(steps)), str(changed), "0"),
                    f"{label}: {recap.group(1).strip()}; expected {len(steps)} steps, {changed} changed, none skipped")

        run("a check run on a fresh guest", len(steps), "--check", "--diff")
        require(sorted(root.rglob("*")) == before, "a check run writes files")
        run("an apply", len(steps))
        run("a second apply", 0)


# ---------------------------------------------------------------- contract 2


def rendered_greetd() -> dict[str, Any]:
    text = (ROLE_DIR / "templates/greetd-config.toml.j2").read_text(encoding="utf-8")
    return tomllib.loads(render(text, defaults()))


def check_greetd() -> None:
    values = defaults()
    config = rendered_greetd()
    require(set(config) == {"terminal", "default_session"},
            f"greetd configuration sections {sorted(config)}; no initial session or greeter")
    session = config["default_session"]
    require(set(session) == {"command", "user"}, f"default_session keys {sorted(session)}")
    require(session["user"] == values["guest_disposable_browser_account"] == "browser",
            f"greetd runs the session as {session['user']!r}")
    argv = shlex.split(session["command"])
    require("/usr/bin/cage" in argv, f"the session is not cage: {argv}")
    cage = argv.index("/usr/bin/cage")
    require(argv[cage + 1:] == ["--", "/usr/bin/firefox"],
            f"cage does not run Firefox alone, with no option: {argv}")
    require(argv[:cage] in ([], ["/usr/bin/env", "WLR_RENDERER=pixman"]),
            f"unexpected wrapper around cage: {argv[:cage]}")
    require(config["terminal"]["vt"] == values["guest_disposable_browser_vt"],
            "greetd takes another virtual console")


def check_account() -> None:
    values = defaults()
    uid = values["guest_disposable_browser_uid"]
    require(isinstance(uid, int) and 0 < uid < 1000, f"the browser UID {uid} is not a system UID")
    require(values["guest_disposable_browser_home"] == "/var/lib/browser",
            "the browser home is not under /var/lib")
    require(values["guest_disposable_browser_shell"] == "/usr/bin/nologin", "the account has a login shell")

    user = task_named("Create the browser session account")["ansible.builtin.user"]
    require(user["system"] is True and user["create_home"] is False, "not a system account without a home")
    require(user["groups"] == "" and user["append"] is False,
            "the account keeps or gains a supplementary group")
    require(user["password_lock"] is True and "password" not in user, "the account can get a password")
    require(user["uid"] == "{{ guest_disposable_browser_uid }}", "the UID is not the reviewed one")

    for task in tasks():
        for module, args in task.items():
            if not isinstance(args, dict):
                continue
            for key in ("dest", "path"):
                target = str(args.get(key, ""))
                require(not target.startswith("/etc/sudoers"), f"{task['name']} writes a sudo rule")
            require("wheel" not in yaml.safe_dump(args), f"{task['name']} ({module}) names wheel")

    proof = task_named(ACCOUNT_PROOF)["ansible.builtin.assert"]["that"]
    flat = [" ".join(item.split()) for item in proof]
    require("ansible_facts.getent_passwd[guest_disposable_browser_account][1] | int < 1000" in flat,
            "the role does not prove a system UID on the guest")
    require("guest_disposable_browser_groups.stdout.split() == [guest_disposable_browser_account]" in flat,
            "the role does not prove the account has only its own group")

    mount = render((ROLE_DIR / "templates/home.mount.j2").read_text(encoding="utf-8"), values)
    options = dict(line.split("=", 1) for line in mount.splitlines() if "=" in line and not line.startswith("#"))
    require(options["What"] == "tmpfs" and options["Type"] == "tmpfs", "the home is not memory only")
    require(options["Where"] == values["guest_disposable_browser_home"], "the mount is not the home")
    fields = options["Options"].split(",")
    require({"mode=0700", f"uid={uid}", f"gid={uid}", "nosuid", "nodev"} <= set(fields),
            f"the memory-only home options are {fields}")
    dropin = render((ROLE_DIR / "templates/greetd-home.conf.j2").read_text(encoding="utf-8"), values)
    require(f"RequiresMountsFor={values['guest_disposable_browser_home']}" in dropin.splitlines(),
            "greetd can start without the memory-only home")


def installed_template(name: str, src: str, dest: str) -> str:
    """The rendered template of a task that installs it, root-owned, at dest."""
    values = defaults()
    args = task_named(name)["ansible.builtin.template"]
    require(args["src"] == src, f"{name} installs {args['src']}")
    require(render(args["dest"], values) == dest, f"{name} writes {args['dest']}, not {dest}")
    require((args["owner"], args["group"], args["mode"]) == ("root", "root", "0644"),
            f"{name}: the file is not root's alone to write")
    return render((ROLE_DIR / "templates" / src).read_text(encoding="utf-8"), values)


def unit_sections(text: str) -> dict[str, dict[str, str]]:
    parser = configparser.ConfigParser(interpolation=None, delimiters=("=",), comment_prefixes=("#",))
    parser.optionxform = str  # type: ignore[assignment, method-assign]
    parser.read_string(text)
    return {section: dict(parser[section]) for section in parser.sections()}


def check_installation() -> None:
    """What the role does with the session, not only what it is made of."""
    values = defaults()
    home = values["guest_disposable_browser_home"]
    uid = values["guest_disposable_browser_uid"]

    wanted = task_named("Install the browser session packages")["community.general.pacman"]
    require(wanted == {"name": "{{ guest_disposable_browser_packages }}", "state": "present"},
            f"the session packages are not installed: {wanted}")
    missing = {"greetd", "cage", "firefox"} - set(values["guest_disposable_browser_packages"])
    require(not missing, f"the session packages lack {sorted(missing)}")
    unwanted = task_named("Keep the host clipboard agent out of the image")["community.general.pacman"]
    require(unwanted == {"name": "{{ guest_disposable_browser_absent_packages }}", "state": "absent"},
            f"the clipboard agent is not kept absent: {unwanted}")

    enable = task_named("Enable greetd")["ansible.builtin.systemd_service"]
    require(enable == {"name": "greetd.service", "enabled": True}, f"greetd is not enabled: {enable}")
    target = task_named("Boot into the graphical target")["ansible.builtin.file"]
    require(target == {"src": "/usr/lib/systemd/system/graphical.target",
                       "dest": "/etc/systemd/system/default.target", "state": "link", "force": True},
            f"the guest does not boot into the graphical target: {target}")

    installed_template("Configure greetd to run Firefox under cage as the browser account",
                       "greetd-config.toml.j2", "/etc/greetd/config.toml")
    installed_template("Install the memory-only home mount", "home.mount.j2",
                       "/etc/systemd/system/var-lib-browser.mount")
    dropin = unit_sections(installed_template(
        "Start greetd only on the memory-only home", "greetd-home.conf.j2",
        "/etc/systemd/system/greetd.service.d/browser-home.conf"))
    require(dropin == {"Unit": {"RequiresMountsFor": home, "StartLimitIntervalSec": "0"},
                       "Service": {"Restart": "always", "RestartSec": "1"}},
            f"systemd does not restart the session without a limit, on its home: {dropin}")

    # The home may not be swapped, nor the session's memory, nor dumped: the
    # generalization removes neither the swap file nor a core dump.
    mount = unit_sections(render((ROLE_DIR / "templates/home.mount.j2").read_text(encoding="utf-8"), values))
    require("noswap" in mount["Mount"]["Options"].split(","), "the memory-only home can be swapped to the disk")
    swap = unit_sections(installed_template(
        "Keep the browser session out of the swap file", "user-slice.conf.j2",
        f"/etc/systemd/system/user-{uid}.slice.d/60-no-swap.conf"))
    require(swap == {"Slice": {"MemorySwapMax": "0"}}, f"the session can reach the swap file: {swap}")
    dumps = unit_sections(installed_template(
        "Keep no core dump", "coredump.conf.j2", "/etc/systemd/coredump.conf.d/60-disposable-browser.conf"))
    require(dumps == {"Coredump": {"Storage": "none", "ProcessSizeMax": "0"}},
            f"a browser crash can leave its memory on the disk: {dumps}")

    last = tasks()[-1]
    require(last["name"] == STAMP
            and last.get("ansible.builtin.include_role") == {"name": "brick_guard", "tasks_from": "stamp"}
            and last.get("vars") == {"brick_guard_brick": ROLE},
            "the role does not end by recording its brick")


# ---------------------------------------------------------------- contract 3


def scan_output(passwd: list[str]) -> str:
    """The guestfish scan of a generalized image, as the Workbench reads it."""
    return "\n".join([
        "@@home", "@@root", ".bashrc", "@@machine-id", "", "@@ssh-hostkeys",
        "@@cloud-instances", "@@sudoers-cloud-init", "false", "@@apt-archives",
        "@@apt-logs", "@@dpkg-log", "false", "@@passwd", *passwd, "",
    ])


def check_leftover_scan() -> None:
    values = defaults()
    account = values["guest_disposable_browser_account"]
    uid = values["guest_disposable_browser_uid"]
    entry = f"{account}:x:{uid}:{uid}::{values['guest_disposable_browser_home']}:{values['guest_disposable_browser_shell']}"
    passwd = ["root:x:0:0::/root:/bin/bash", entry,
              "nobody:x:65534:65534:Kernel Overflow User:/:/usr/bin/nologin"]
    problems = workbench.evaluate_scan(scan_output(passwd))
    require(problems == [], f"the leftover scan refuses the image with the browser account: {problems}")
    # The fixture reaches the passwd rule: the same account as an ordinary
    # one is a leftover.
    ordinary = entry.replace(f":{uid}:{uid}:", ":1000:1000:")
    require(workbench.evaluate_scan(scan_output([ordinary])) == [f"user account {account} (uid 1000) remains"],
            "the fixture does not reach the leftover rule for ordinary accounts")
    require(not values["guest_disposable_browser_home"].startswith("/home/"),
            "the browser home would be removed with /home")


# ---------------------------------------------------------------- contract 4


def comment_above(path: Path, key: str) -> str:
    """The comment lines directly above a top-level key of a YAML file."""
    node = yaml.compose(path.read_text(encoding="utf-8"))
    require(isinstance(node, yaml.MappingNode), f"{path.name} is not a mapping")
    lines = [key_node.start_mark.line for key_node, _ in node.value if key_node.value == key]
    require(len(lines) == 1, f"{path.name} has {len(lines)} {key} keys")
    source = path.read_text(encoding="utf-8").splitlines()
    comment: list[str] = []
    index = lines[0] - 1
    while index >= 0 and source[index].startswith("#"):
        comment.insert(0, source[index].lstrip("#").strip())
        index -= 1
    return " ".join(comment)


def check_template_draft() -> None:
    template = load(TEMPLATE)
    require(template["status"] == "draft", "browser-disposable is ready before its image is sealed")
    require(template["image"] == "arch-browser", "browser-disposable names another image")
    reason = comment_above(TEMPLATE, "status")
    require(reason != "", "the draft does not say why it is a draft")
    require("arch-browser" in reason and "sealed" in reason, f"the draft reason is {reason!r}")
    require(not re.search(r"ADR|decid|choose|option", reason, re.IGNORECASE),
            f"the draft reason still waits for a decision: {reason!r}")
    image = load(IMAGE)
    require(workbench.is_placeholder(IMAGE, "arch-browser"),
            "arch-browser is no longer the placeholder the seal may replace")
    require(image["status"] == "not-built" and image["sha256"] is None, "arch-browser claims a build")
    entries = {entry["id"]: entry for entry in template_catalog(ROOT)}
    require(entries["browser-disposable"]["ready"] is False, "the catalogue offers browser-disposable")


# ---------------------------------------------------------------- contract 5


def guide_commands() -> list[list[str]]:
    text = GUIDE.read_text(encoding="utf-8")
    commands: list[list[str]] = []
    for block in re.findall(r"^```bash\n(.*?)^```", text, re.MULTILINE | re.DOTALL):
        for line in block.replace("\\\n", " ").splitlines():
            argv = shlex.split(line, comments=True)
            if argv and argv[0] == "ansible-playbook":
                commands.append(argv)
    return commands


def extra_vars(argv: list[str]) -> dict[str, str]:
    values = {}
    for index, item in enumerate(argv[:-1]):
        if item == "-e" and "=" in argv[index + 1]:
            key, value = argv[index + 1].split("=", 1)
            values[key] = value
    return values


def check_spec_and_guide() -> None:
    spec = load(SPEC)
    image = load(IMAGE)
    base = load(ROOT / f"images/{spec['image']}.yml")
    require(spec["name"] == "arch-browser" and spec["image"] == "arch", "the candidate is not built on arch")
    require(base["status"] == "sealed", "the candidate's base is not sealed")
    require(spec["device_profile"] == "standard" and spec["network_profile"] == "dirty",
            "the candidate is not the standard device on dirty")
    require(spec["network_profile"] in base["network_allowlist"], "the base refuses the dirty network")
    require(image["network_allowlist"] == ["dirty"] and image["supports"]["vfio"] is False,
            "the browser image is not dirty-only and standard-only")
    require(spec["lifecycle"] == "permanent", "the candidate would lose its build at the first stop")
    require(spec["clipboard"] is False and spec["shared_folders"] is False and spec["usb_allowlist"] == [],
            "the candidate has a channel to the host")
    require(spec["looking_glass"] is False and "gpu_handoff_profile" not in spec, "the candidate has a GPU path")
    require(spec["resources"]["disk_gib"] == image["virtual_size_gib"],
            "the captured disk would not be the size the placeholder reserves")
    values = defaults()
    require("spice-vdagent" in values["guest_disposable_browser_absent_packages"],
            "the image may carry the host clipboard agent")
    require(not {"spice-vdagent", "wl-clipboard"} & set(values["guest_disposable_browser_packages"]),
            "the session installs a clipboard tool")

    commands = guide_commands()
    playbooks = [next((item for item in argv if item.startswith("playbooks/")), "") for argv in commands]
    order = ["playbooks/vm-create.yml", "playbooks/vm-guest-inventory.yml", PLAYBOOK,
             "playbooks/vm-shutdown.yml", "playbooks/workbench-adopt.yml", "playbooks/workbench-seal.yml",
             "playbooks/image-prepare.yml", "playbooks/image-validate.yml", "playbooks/workbench-release.yml"]
    positions = []
    for name in order:
        require(name in playbooks, f"the capture guide never runs {name}")
        positions.append(playbooks.index(name))
    require(positions == sorted(positions), f"the capture guide runs the steps out of order: {playbooks}")
    require(playbooks.count(PLAYBOOK) == 2, "the guide does not apply the profile twice (changed=0)")
    for argv, name in zip(commands, playbooks):
        variables = extra_vars(argv)
        if name.startswith("playbooks/vm-"):
            require(variables.get("guest_spec") == "vm-specs/arch-browser.yml", f"{name} names another spec")
        if name.startswith("playbooks/workbench-"):
            require(variables.get("workbench_domain") == "arch-browser", f"{name} names another domain")
        if name == "playbooks/workbench-adopt.yml":
            require(variables.get("workbench_image_id") == "arch-browser", "adoption names another image id")
            profile = variables.get("workbench_profile", "")
            require(workbench.PROFILE_NETWORK.get(profile) == spec["network_profile"],
                    f"the Workbench profile {profile!r} does not seal a dirty image")
        if name in ("playbooks/image-prepare.yml", "playbooks/image-validate.yml"):
            require(variables.get("image_factory_manifest") == "images/arch-browser.yml",
                    f"{name} names another manifest")
        if name == PLAYBOOK:
            require(argv[1:5] == ["-i", "inventory.ini", "-i", "/run/user/$UID/arch-browser.ini"],
                    "the profile does not run on the candidate's inventory")
            require("-K" not in argv, "the profile asks for a become password the guest does not need")


def guide_corrections() -> dict[str, Any]:
    """The manifest fields section 4 of the guide tells the operator to set."""
    text = GUIDE.read_text(encoding="utf-8")
    section = re.search(r"^## 4\. .*?(?=^## 5\. )", text, re.MULTILINE | re.DOTALL)
    require(section is not None, "the guide has no manifest review")
    corrections: dict[str, Any] = {}
    for key, value in re.findall(r"^- `([a-z_.]+): ([^`]+)`", section.group(0), re.MULTILINE):
        require(key not in corrections, f"the guide corrects {key} twice")
        corrections[key] = yaml.safe_load(value)
    return corrections


def check_sealed_manifest() -> None:
    """The seal's manifest plus the guide's corrections is the reviewed image."""
    adopt = next(argv for argv in guide_commands() if "playbooks/workbench-adopt.yml" in argv)
    variables = extra_vars(adopt)
    record = {"domain": variables["workbench_domain"], "image_id": variables["workbench_image_id"],
              "profile": variables["workbench_profile"], "base_image": load(SPEC)["image"]}
    image = load(IMAGE)
    size = load(SPEC)["resources"]["disk_gib"] * 1024 ** 3
    sealed = yaml.safe_load(workbench.render_manifest(ROOT, record, "0" * 64, size, {}))
    corrections = guide_corrections()
    require(bool(corrections), "the guide corrects nothing in the sealed manifest")
    for path, value in corrections.items():
        *parents, key = path.split(".")
        target = sealed
        for parent in parents:
            target = target[parent]
        require(key in target, f"the guide corrects {path}, which the seal does not write")
        target[key] = value
    # version, notes, build and the digests are the capture's own.
    for key in ("id", "display_name", "os_family", "os_variant", "private", "contains_personal_data",
                "generalized", "instance_policy", "source_type", "filename", "virtual_size_gib",
                "minimum_size_gib", "min_memory_mb", "supports", "requires", "defaults",
                "network_allowlist", "licensing"):
        require(sealed[key] == image[key],
                f"after the guide's corrections the sealed manifest has {key} {sealed[key]!r}, not {image[key]!r}")


# ---------------------------------------------------------------- contract 6


def check_policies() -> None:
    policies = defaults()["guest_disposable_browser_policies"]["policies"]
    expected = {
        "PasswordManagerEnabled": False, "OfferToSaveLogins": False, "DisableFirefoxAccounts": True,
        "SanitizeOnShutdown": True, "DisableAppUpdate": True, "DisableFormHistory": True,
    }
    for key, value in expected.items():
        require(policies.get(key) is value, f"Firefox policy {key} is {policies.get(key)!r}, expected {value}")
    copy = task_named("Install the Firefox policies")["ansible.builtin.copy"]
    require(copy["dest"] == "/etc/firefox/policies/policies.json", "the policies are not where Firefox reads them")
    require("guest_disposable_browser_policies | to_nice_json" in copy["content"], "the policies are not the defaults")


def check_adr() -> None:
    status = next(line for line in ADR.read_text(encoding="utf-8").splitlines() if line.startswith("Status:"))
    require(status.startswith("Status: accepted (2026-12-21, operator's decision: option A, Firefox)"),
            f"ADR 0030 says {status!r}")


CHECKS = (
    ("1 playbook", check_playbook),
    ("1 check-mode fixture", check_mode_fixture),
    ("1 file steps", check_file_steps),
    ("2 greetd session", check_greetd),
    ("2 account", check_account),
    ("2 installation", check_installation),
    ("3 leftover scan", check_leftover_scan),
    ("4 template draft", check_template_draft),
    ("5 spec and capture guide", check_spec_and_guide),
    ("5 sealed manifest", check_sealed_manifest),
    ("6 Firefox policies", check_policies),
    ("ADR 0030", check_adr),
)


def main() -> int:
    """Run every check, so one break names every contract it turns red."""
    failed = []
    for label, check in CHECKS:
        try:
            check()
        except (AssertionError, KeyError, OSError, StopIteration, TypeError, ValueError,
                configparser.Error, yaml.YAMLError) as exc:
            failed.append(label)
            print(f"FAIL {label}: {exc}", file=sys.stderr)
    if failed:
        print(f"disposable browser image recipe contract: {len(failed)} failed", file=sys.stderr)
        return 1
    print("disposable browser image recipe contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
