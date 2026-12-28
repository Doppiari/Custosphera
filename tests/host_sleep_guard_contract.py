#!/usr/bin/env python3
"""The host never sleeps, and a Machine with a passed-through device is safe.

A running VFIO Machine does not survive a host suspend:

  1. the libvirt hook starts the inhibitor unit for a domain with a PCI
     hostdev once it has started, starts nothing for any other domain,
     ignores unrelated phases and invalid names, and reports unreadable
     XML at start;
  2. a release stops the domain's unit only if systemd confirms it is active.
     The hook does nothing for an account other than root. A stop in the
     user session would ask for a password
     (problems/session-vm-asked-a-password-when-it-stopped.md);
  3. the unit holds a block inhibitor for sleep, idle, the suspend and
     hibernate keys and the lid (logind ignores sleep inhibitors for the lid
     by default), naming the domain;
  4. libvirt is restarted for the hook only with no domain running.

A Custosphera host never sleeps at all:

  5. the shipped sleep.conf file has one section, [Sleep], with exactly the
     four Allow*=no keys;
  6. the role creates /etc/systemd/sleep.conf.d (root, 0755), writes the file
     there (root, 0644), asks logind the five Can* questions and refuses the
     host, in that order and before the first task that notifies a handler:
     a refusal after it would lose the handler;
  7. the refusal passes only when every answer is exactly `s "na"` or
     `s "no"`, judged with Jinja over recorded answers and by Ansible running
     the same tasks on a throwaway directory with a recorded busctl. A check
     mode run asks nothing, also on a host that has no such directory yet;
  8. the integrity check watches the file.

Closing the lid, a sleep key and idleness do nothing on it:

  9. the shipped logind.conf file has one section, [Login], with exactly the
     seven settings, after a two-line header that names the role;
 10. one block of the role, with no condition and nothing that absorbs a
     failure, creates /etc/systemd/logind.conf.d (root, 0755), writes the
     file there (root, 0644), reads the seven properties from logind, reloads
     logind, reads them again and refuses the host, in that order, after the
     sleep refusal and before the first task that notifies a handler. The
     reload is the only thing in the role's tasks and handlers that names
     systemd-logind: nothing restarts it;
 11. the reload runs when the file changed in this run or an answer differs
     from the expected one, and never in check mode; the refusal fails on
     every answer of the second reading that differs, naming the property,
     its value and the expected one. Both are judged with Jinja over recorded
     answers, and every condition also evaluates with nothing registered;
 12. Ansible runs the same block on a throwaway directory with a recorded
     busctl and systemctl: a check mode run asks and reloads nothing, before
     the first apply and after it; a first apply reloads once and a second
     changes nothing; a file of another content under the same name is one
     more reload; a host that still differs after the reload is refused, and
     a reload that fails stops the run;
 13. the integrity check watches that file too.
"""

from __future__ import annotations

import contextlib
import copy
import io
import itertools
import json
import os
import re
import runpy
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest import mock

import jinja2
import yaml
from ansible.errors import AnsibleError
from ansible.plugins.test.core import changed as ansible_changed

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/host_sleep_guard"
HOOK = ROLE / "files/hyperlab-vfio-sleep-guard.py"
VFIO = ("<domain><name>dev-01</name><devices><hostdev mode='subsystem' type='pci' managed='yes'>"
        "<source><address domain='0x0000' bus='0x01' slot='0x00' function='0x0'/></source></hostdev>"
        "</devices></domain>")
PLAIN = "<domain><name>srv-01</name><devices><disk type='file' device='disk'/></devices></domain>"
ACTIVE = (0, "active\n")
POLICY = ROLE / "files/sleep-always-on.conf"
POLICY_DIRECTORY = "/etc/systemd/sleep.conf.d"
POLICY_DEST = f"{POLICY_DIRECTORY}/90-hyperlab-always-on.conf"
SLEEP_KINDS = ("AllowSuspend", "AllowHibernation", "AllowHybridSleep", "AllowSuspendThenHibernate")
CAN_METHODS = ["CanSleep", "CanSuspend", "CanHibernate", "CanHybridSleep", "CanSuspendThenHibernate"]
MANAGER = ["org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager"]
BUSCTL = ["busctl", "call", *MANAGER]
NEVER = ('s "na"', 's "no"')
# The other answers org.freedesktop.login1(5) names, then answers that only
# look like a refusal.
NOT_NEVER = ('s "yes"', 's "challenge"', 's "inhibited"', 's "inhibitor-blocked"', 's "challenge-inhibitor-blocked"',
             "", "no", '"no"', 's "No"', 's "no" ', ' s "no"', 's "nope"', 's "no"\ns "yes"', 's "yes"\ns "no"')


LOGIND_POLICY = ROLE / "files/logind-always-on.conf"
LOGIND_DIRECTORY = "/etc/systemd/logind.conf.d"
LOGIND_DEST = f"{LOGIND_DIRECTORY}/90-hyperlab-always-on.conf"
# logind.conf(5) names the setting, org.freedesktop.login1(5) the property
# that shows what logind does: a time is shown in microseconds, and
# "infinity" as the largest 64-bit number.
LOGIND_SETTINGS = {
    "HandleSuspendKey": "ignore", "HandleHibernateKey": "ignore", "HandleLidSwitch": "ignore",
    "HandleLidSwitchExternalPower": "ignore", "HandleLidSwitchDocked": "ignore", "IdleAction": "ignore",
    "StopIdleSessionSec": "infinity",
}
LOGIND_ANSWERS = {
    "HandleSuspendKey": 's "ignore"', "HandleHibernateKey": 's "ignore"', "HandleLidSwitch": 's "ignore"',
    "HandleLidSwitchExternalPower": 's "ignore"', "HandleLidSwitchDocked": 's "ignore"', "IdleAction": 's "ignore"',
    "StopIdleSessionUSec": "t 18446744073709551615",
}
GET_PROPERTY = ["busctl", "get-property", *MANAGER]
RELOAD = ["systemctl", "reload", "systemd-logind.service"]
# What logind does by default or could be told to do, each property's
# expected answer given to the others, then answers that only look right.
LOGIND_WRONG = ('s "suspend"', 's "hibernate"', 's "poweroff"', 's "lock"', "t 0", "t 18446744073709551614",
                *sorted(set(LOGIND_ANSWERS.values())), "", "ignore", '"ignore"', 's "Ignore"', 's "ignore" ',
                ' s "ignore"', 's "ignored"', 's "ignore"\ns "suspend"', 's "suspend"\ns "ignore"',
                "18446744073709551615", "t 18446744073709551615\nt 0")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


class Hook:
    """One run of the hook with a chosen account and a recorded systemctl."""

    def __init__(self, domain: str, phase: str, xml: str, *, reply: tuple[int, str] = (3, "inactive\n"),
                 uid: int = 0, dry_run: bool = True) -> None:
        self.calls: list[list[str]] = []
        self.reply = reply
        out, err = io.StringIO(), io.StringIO()
        with (mock.patch.dict(os.environ),
              mock.patch.object(os, "geteuid", lambda: uid), mock.patch.object(os, "getuid", lambda: uid),
              mock.patch.object(subprocess, "run", self.systemctl),
              mock.patch.object(sys, "argv", [str(HOOK), domain, phase, "begin", "-"]),
              mock.patch.object(sys, "stdin", io.StringIO(xml)),
              contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
            if dry_run:
                os.environ["HYPERLAB_SLEEP_GUARD_DRY_RUN"] = "1"
            else:
                os.environ.pop("HYPERLAB_SLEEP_GUARD_DRY_RUN", None)
            try:
                runpy.run_path(str(HOOK), run_name="__main__")
            except SystemExit as exc:
                self.returncode = exc.code
            else:
                self.returncode = 0
        self.stdout, self.stderr = out.getvalue(), err.getvalue()

    def systemctl(self, argv: list[str], **options: object) -> subprocess.CompletedProcess:
        self.calls.append(argv)
        if argv[1] == "is-active":
            require(options.get("capture_output") is True and options.get("text") is True,
                    f"is-active did not capture text: {options}")
            code, output = self.reply
            return subprocess.CompletedProcess(argv, code, stdout=output, stderr="")
        return subprocess.CompletedProcess(argv, 0)


def unit(domain: str) -> str:
    return f"hyperlab-vfio-inhibit@{domain}.service"


def action(verb: str, domain: str) -> list[str]:
    return ["/usr/bin/systemctl", verb, "--no-block", unit(domain)]


def query(domain: str) -> list[str]:
    return ["/usr/bin/systemctl", "is-active", unit(domain)]


def check_hook() -> None:
    started = Hook("dev-01", "started", VFIO)
    require(started.returncode == 0 and started.calls == []
            and started.stdout.strip() == "ACTION " + " ".join(action("start", "dev-01")),
            f"a VFIO Machine did not take the inhibitor: {started.stdout!r} {started.stderr!r}")
    plain = Hook("srv-01", "started", PLAIN)
    require(plain.returncode == 0 and plain.stdout == "" and plain.calls == [],
            "a Machine without a passed-through device inhibited sleep")
    for domain, phase in (("dev-01", "prepare"), ("dev-01", "stopped"), ("../x", "started"), ("Dev_01", "started"),
                          ("../x", "release")):
        result = Hook(domain, phase, VFIO, reply=ACTIVE)
        require(result.returncode == 0 and result.stdout == "" and result.calls == [],
                f"the hook acted on {domain} {phase}")
    require(Hook("dev-01", "started", "not xml").returncode == 1, "unreadable XML at start was not reported")

    for dry_run in (True, False):
        failures = []
        for phase in ("started", "release"):
            result = Hook("dev-01", phase, VFIO, reply=ACTIVE, uid=1000, dry_run=dry_run)
            if result.returncode != 0 or result.stdout or result.stderr or result.calls:
                failures.append((phase, result.returncode, result.stdout, result.stderr, result.calls))
        require(not failures, f"the hook acted for the user session ({dry_run=}): {failures}")


def check_release() -> None:
    # Neither a successful exit nor the word "active" suffices on its own.
    for reply in (
        (3, "inactive\n"), (3, "failed\n"), (3, "unknown\n"), (3, "activating\n"),
        (1, ""), (1, "active\n"), (0, ""), (0, "inactive\n"), (0, "activating\n"), (0, "invalid\n"),
        (0, "active\nactive\n"), (0, "active\n\n"), (0, "active \n"),
    ):
        for domain, xml, dry_run in (("srv-01", PLAIN, True), ("dev-01", VFIO, False)):
            result = Hook(domain, "release", xml, reply=reply, dry_run=dry_run)
            require(result.returncode == 0 and result.stdout == "" and result.calls == [query(domain)],
                    f"release without confirmed activity ({reply!r}, {dry_run=}) ran {result.calls} {result.stdout!r}")

    for reply in (ACTIVE, (0, "active")):
        released = Hook("dev-01", "release", VFIO, reply=reply)
        require(released.returncode == 0 and released.calls == [query("dev-01")]
                and released.stdout.strip() == "ACTION " + " ".join(action("stop", "dev-01")),
                f"active inhibitor was not released for {reply!r}: {released.calls} {released.stdout!r}")


def check_domain_commands() -> None:
    for domain in ("dev-01", "dev-02"):
        xml = VFIO.replace("dev-01", domain)
        for phase, expected in (("started", [action("start", domain)]),
                                ("release", [query(domain), action("stop", domain)])):
            result = Hook(domain, phase, xml, reply=ACTIVE, dry_run=False)
            require(result.returncode == 0 and result.stdout == "" and result.calls == expected,
                    f"{domain} {phase} ran {result.calls}, expected {expected}")


def check_hook_as_an_account() -> None:
    """The file itself, run as libvirt runs it, by an account that is not root."""
    account = {"user": 65534, "group": 65534, "extra_groups": []} if os.geteuid() == 0 else {}
    env = dict(os.environ, HYPERLAB_SLEEP_GUARD_DRY_RUN="1")
    for phase in ("started", "release"):
        # The source travels as an argument: the checkout may be closed to nobody.
        result = subprocess.run(["/usr/bin/python3", "-I", "-c", HOOK.read_text(), "dev-01", phase, "begin", "-"],
                                input=VFIO, capture_output=True, text=True, env=env, cwd="/", check=False, **account)
        require(result.returncode == 0 and result.stdout == "" and result.stderr == "",
                f"the hook acted for an ordinary account on {phase}: {result.stdout!r} {result.stderr!r}")


def when(task: dict) -> list[str]:
    value = task.get("when", [])
    return [value] if isinstance(value, str) else list(value)


def assignments(text: str, what: str = "the sleep policy") -> dict[str, list[tuple[str, str]]]:
    """Each section of a systemd configuration file with its assignments."""
    sections: dict[str, list[tuple[str, str]]] = {}
    current: list[tuple[str, str]] | None = None
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped[0] in "#;":
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            require(stripped[1:-1] not in sections, f"{what} opens {stripped} twice")
            current = sections.setdefault(stripped[1:-1], [])
            continue
        key, separator, value = stripped.partition("=")
        require(separator == "=" and current is not None,
                f"line {number} of {what} is not a comment, a section or an assignment: {line!r}")
        assert current is not None
        current.append((key.strip(), value.strip()))
    return sections


def check_policy_file() -> None:
    require(POLICY.is_file() and not POLICY.is_symlink(), f"the role ships no {POLICY.name}")
    text = POLICY.read_text()
    require(text.endswith("\n"), "the sleep policy does not end with a newline")
    found = assignments(text)
    require(list(found) == ["Sleep"] and sorted(found["Sleep"]) == sorted((kind, "no") for kind in SLEEP_KINDS),
            f"the sleep policy does not switch off exactly suspend, hibernation, hybrid sleep and "
            f"suspend-then-hibernate: {found}")


def only(tasks: list[dict], what: str, matches: Callable[[dict], bool]) -> int:
    found = [index for index, task in enumerate(tasks) if matches(task)]
    require(len(found) == 1, f"the role has {len(found)} tasks that {what}")
    return found[0]


def without_name(task: dict) -> dict:
    return {key: value for key, value in task.items() if key != "name"}


def target(task: dict) -> str:
    """The path a task writes, if its module has one."""
    for arguments in task.values():
        if isinstance(arguments, dict) and ("dest" in arguments or "path" in arguments):
            return str(arguments.get("dest") or arguments.get("path"))
    return ""


def check_policy_tasks(tasks: list[dict]) -> list[dict]:
    """The directory, the file, the questions and the refusal, in the role's order."""
    writers = [index for index, task in enumerate(tasks) if Path(target(task)).is_relative_to(POLICY_DIRECTORY)]
    directory = only(tasks, "create the sleep configuration directory", lambda task: target(task) == POLICY_DIRECTORY)
    written = only(tasks, "write the sleep policy", lambda task: target(task) == POLICY_DEST)
    require(writers == [directory, written], f"other tasks write under {POLICY_DIRECTORY}: {writers}")
    placed = {"owner": "root", "group": "root"}
    # Neither has a condition: every run creates the directory and writes the file.
    require(without_name(tasks[directory]) == {
        "ansible.builtin.file": {"path": POLICY_DIRECTORY, "state": "directory", "mode": "0755", **placed}},
        f"the sleep configuration directory is not created as root's, with mode 0755, on every run: {tasks[directory]}")
    require(without_name(tasks[written]) == {
        "ansible.builtin.copy": {"src": POLICY.name, "dest": POLICY_DEST, "mode": "0644", **placed}},
        f"the sleep policy is not written as {POLICY_DEST}, root:root 0644, on every run: {tasks[written]}")

    asked = only(tasks, "ask logind", lambda task: isinstance(task.get("ansible.builtin.command"), dict)
                 and task["ansible.builtin.command"].get("argv", [])[:1] == BUSCTL[:1])
    register = tasks[asked].get("register")
    # Nothing more: an ignored or redefined failure would hide a logind that
    # did not answer.
    require(without_name(tasks[asked]) == {
        "ansible.builtin.command": {"argv": [*BUSCTL, "{{ item }}"]}, "loop": CAN_METHODS, "register": register,
        "changed_when": False, "when": "not ansible_check_mode"} and isinstance(register, str),
        f"logind is not asked the five questions, once each and outside check mode: {tasks[asked]}")
    refused = only(tasks, "judge logind's answers", lambda task: "ansible.builtin.assert" in task
                   and task.get("loop") == f"{{{{ {register}.results }}}}")
    # The answer is judged in the assertion: a condition on the task would
    # skip an answer instead of refusing it.
    require(set(tasks[refused]) == {"name", "when", "ansible.builtin.assert", "loop", "loop_control"}
            and set(tasks[refused]["ansible.builtin.assert"]) == {"that", "fail_msg", "quiet"}
            and isinstance(tasks[refused]["ansible.builtin.assert"]["that"], str)
            and when(tasks[refused]) == ["not ansible_check_mode"],
            f"the refusal is not one assertion per answer, skipped only in check mode: {tasks[refused]}")

    notifying = [index for index, task in enumerate(tasks) if "notify" in task]
    require(notifying != [] and directory < written < asked < refused < notifying[0],
            f"the order is not directory, policy, questions, refusal and only then a task with a handler: "
            f"{[directory, written, asked, refused]} before {notifying[:1]}")
    return [tasks[index] for index in (directory, written, asked, refused)]


def refusals(refuse: dict, answers: dict[str, str], check_mode: bool = False) -> dict[str, str]:
    """The message for each recorded answer the refusal fails on, as Jinja judges it."""
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    arguments = refuse["ansible.builtin.assert"]
    runs = [environment.compile_expression(condition) for condition in when(refuse)]
    holds = environment.compile_expression(arguments["that"])
    message = environment.from_string(arguments["fail_msg"])
    failed = {}
    for method, answer in answers.items():
        # A question skipped in check mode has no answer at all.
        item = {"item": method, "skipped": True} if check_mode else {"item": method, "stdout": answer, "rc": 0}
        if not all(condition(item=item, ansible_check_mode=check_mode) for condition in runs):
            continue
        if holds(item=item) is not True:
            failed[method] = " ".join(message.render(item=item).split())
    return failed


def check_refusal(refuse: dict) -> None:
    for mix in itertools.product(NEVER, repeat=len(CAN_METHODS)):
        answers = dict(zip(CAN_METHODS, mix, strict=True))
        require(refusals(refuse, answers) == {}, f"a host that cannot sleep was refused: {answers}")
    for method, answer in itertools.product(CAN_METHODS, NOT_NEVER):
        answers = dict.fromkeys(CAN_METHODS, NEVER[1]) | {method: answer}
        failed = refusals(refuse, answers)
        require(list(failed) == [method], f"{method} answered {answer!r} and the refusal named {list(failed)}")
        require(failed[method] == " ".join(f"logind would still allow {method} ({answer}): "
                                           "another sleep.conf file wins".split()),
                f"the refusal of {method} {answer!r} does not name the method and its answer: {failed[method]!r}")
    require(refusals(refuse, dict.fromkeys(CAN_METHODS, NOT_NEVER[0]), check_mode=True) == {},
            "a check mode run, which asks nothing, was refused")


class Host:
    """Tasks of the role on a throwaway host: the configuration directory
    they write is a directory of this test, busctl records its arguments and
    answers from files, and systemctl records its own."""

    def __init__(self, base: Path, policy_tasks: list[dict], dest: str, answers: dict[str, str]) -> None:
        self.base = base
        self.real = str(Path(dest).parent)
        self.directory = base / Path(dest).parent.name
        self.policy = self.directory / Path(dest).name
        self.log, self.answers, tools = base / "log", base / "answers", base / "bin"
        self.reloaded, self.broken = base / "reloaded", base / "reload-fails"
        self.answers.mkdir()
        self.reloaded.mkdir()
        tools.mkdir()
        self.path = f"{tools}{os.pathsep}{os.environ['PATH']}"
        # The method or the property is the last argument; a question without
        # a recorded answer fails, as busctl does when logind does not answer.
        self.tool(tools / "busctl", f'echo "$*" >> "{self.log}"\nexec /usr/bin/cat "{self.answers}/${{!#}}"\n')
        # Whatever it is asked, logind then gives the answers kept for after
        # a reload, unless the reload is set to fail.
        self.tool(tools / "systemctl", f'echo "systemctl $*" >> "{self.log}"\n[[ ! -e "{self.broken}" ]] || exit 1\n'
                                       f'exec /usr/bin/cp -r "{self.reloaded}/." "{self.answers}/"\n')
        self.tool(base / "later", f'echo later >> "{self.log}"\n')
        self.answer(answers)
        (base / "ansible.cfg").write_text("[defaults]\n")
        self.play = base / "play.yml"
        self.play.write_text(json.dumps([{
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            # What follows the refusal stands for the hook, its unit and the
            # rest of the play.
            "tasks": [*(self.adapt(task) for task in policy_tasks),
                      {"name": "A later task", "ansible.builtin.command": {"argv": [str(base / "later")]},
                       "changed_when": False}],
        }]))

    @staticmethod
    def tool(path: Path, body: str) -> None:
        path.write_text(f"#!/bin/bash\n{body}")
        path.chmod(0o755)

    def adapt(self, task: dict) -> dict:
        """The task with this test's directory for the host's, and its own account for root."""
        task = copy.deepcopy(task)
        if "block" in task:
            task["block"] = [self.adapt(inner) for inner in task["block"]]
        for module in ("ansible.builtin.file", "ansible.builtin.copy"):
            arguments = task.get(module, {})
            for key in ("owner", "group"):
                arguments.pop(key, None)
            for key in ("path", "dest"):
                if key in arguments:
                    arguments[key] = arguments[key].replace(self.real, str(self.directory))
            if "src" in arguments:
                arguments["src"] = str(ROLE / "files" / arguments["src"])
        return task

    def answer(self, answers: dict[str, str | None], after_reload: bool = False) -> None:
        """What logind answers now, or what it will answer once it was reloaded."""
        directory = self.reloaded if after_reload else self.answers
        for method, text in answers.items():
            if text is None:
                (directory / method).unlink()
            else:
                (directory / method).write_text(f"{text}\n")

    def run(self, *options: str) -> tuple[int, int, list[str], str]:
        """Exit status, changed tasks, what busctl and the later task logged, output."""
        self.log.write_text("")
        done = subprocess.run(
            ["ansible-playbook", "-i", "localhost,", *options, str(self.play)], capture_output=True, text=True,
            check=False, cwd=self.base,
            env={**os.environ, "PATH": self.path, "ANSIBLE_CONFIG": str(self.base / "ansible.cfg"),
                 "ANSIBLE_NOCOLOR": "1", "ANSIBLE_FORCE_COLOR": "0", "ANSIBLE_PYTHON_INTERPRETER": sys.executable,
                 "ANSIBLE_STDOUT_CALLBACK": "default"})
        output = done.stdout + done.stderr
        changed = re.search(r"\bchanged=(\d+)", output)
        require(changed is not None, f"no recap from Ansible:\n{output}")
        assert changed is not None
        return done.returncode, int(changed.group(1)), self.log.read_text().splitlines(), output


def check_policy_run(policy_tasks: list[dict]) -> None:
    questions = [" ".join([*BUSCTL[1:], method]) for method in CAN_METHODS]
    with tempfile.TemporaryDirectory() as td:
        host = Host(Path(td), policy_tasks, POLICY_DEST, dict.fromkeys(CAN_METHODS, NEVER[1]))
        # Check mode on a host that never had the directory: both changes
        # are announced, nothing is asked and nothing is written.
        code, changed, log, output = host.run("--check")
        require(code == 0 and changed == 2 and log == [] and not host.directory.exists(),
                f"check mode on a host without sleep.conf.d: exit {code}, changed={changed}, {log}\n{output}")

        code, changed, log, output = host.run()
        require(code == 0 and changed == 2 and log == [*questions, "later"],
                f"the first apply: exit {code}, changed={changed}, {log}\n{output}")
        require(host.policy.read_bytes() == POLICY.read_bytes()
                and stat.S_IMODE(host.policy.stat().st_mode) == 0o644
                and stat.S_IMODE(host.directory.stat().st_mode) == 0o755,
                "the first apply did not install the shipped policy as 0644 in a 0755 directory")
        code, changed, log, output = host.run()
        require(code == 0 and changed == 0 and log == [*questions, "later"],
                f"the second apply: exit {code}, changed={changed}, {log}\n{output}")

        # The Nitro today: the directory is there, the file is not this one.
        host.policy.write_text("# HyperLab always-on host policy.\n[Sleep]\nAllowSuspend=no\n")
        host.answer({"CanHibernate": 's "yes"'})
        code, changed, log, output = host.run("--check")
        require(code == 0 and changed == 1 and log == [] and "always-on host policy" in host.policy.read_text(),
                f"check mode on a host with an older policy: exit {code}, changed={changed}, {log}\n{output}")

        # Every question is asked before any answer is judged, and the
        # refusal names only the method that is still allowed.
        code, changed, log, output = host.run()
        named = set(re.findall(r"logind would still allow (\w+) ", output))
        require(code != 0 and changed == 1 and log == questions and named == {"CanHibernate"}
                and host.policy.read_bytes() == POLICY.read_bytes(),
                f"a host that can still hibernate: exit {code}, changed={changed}, {log}, named {named}\n{output}")

        host.answer({"CanHibernate": NEVER[1], "CanSuspend": None})
        code, _, log, output = host.run()
        require(code != 0 and "later" not in log and "logind would still allow" not in output,
                f"a logind that does not answer: exit {code}, {log}\n{output}")


def check_policy_watched(dest: str) -> None:
    watched = yaml.safe_load((ROOT / "roles/host_integrity/defaults/main.yml").read_text())["host_integrity_paths"]
    require(any(Path(dest).is_relative_to(str(entry)) for entry in watched),
            f"the integrity check does not watch {dest}")


def check_logind_file() -> None:
    require(LOGIND_POLICY.is_file() and not LOGIND_POLICY.is_symlink(), f"the role ships no {LOGIND_POLICY.name}")
    text = LOGIND_POLICY.read_text()
    require(text.endswith("\n"), "the logind policy does not end with a newline")
    found = assignments(text, "the logind policy")
    require(list(found) == ["Login"] and sorted(found["Login"]) == sorted(LOGIND_SETTINGS.items()),
            f"the logind policy does not make exactly the lid, the suspend and hibernate keys and idleness "
            f"do nothing: {found}")
    header = text[:text.index("[Login]")].splitlines()
    require(len(header) == 2 and all(line.startswith("# ") for line in header)
            and any("roles/host_sleep_guard" in line for line in header),
            f"the logind policy does not open with two comment lines that name the role: {header}")


def walk(tasks: list[dict]) -> Iterator[dict]:
    """Every task, with those inside a block, its rescue and its always."""
    for task in tasks:
        yield task
        for part in ("block", "rescue", "always"):
            yield from walk(task.get(part) or [])


def strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, inner in value.items():
            yield from strings(key)
            yield from strings(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from strings(inner)


def check_logind_tasks(tasks: list[dict], handlers: list[dict], sleep_refusal: dict) -> dict:
    """The block that makes logind ignore the lid, the keys and idleness, in the role's order."""
    held = only(tasks, "hold the logind policy in a block", lambda task: "block" in task)
    block = tasks[held]
    # Nothing skips the block and nothing absorbs its refusal: it has no
    # condition, no rescue, no always and no ignored error.
    require(set(block) == {"name", "vars", "block"} and isinstance(block["vars"], dict) and len(block["vars"]) == 1,
            f"the logind block is not a name, the expected answers and its tasks: {sorted(block)}")
    (expected, answers), = block["vars"].items()
    require(answers == LOGIND_ANSWERS, f"the role does not expect the seven properties with their values: {answers}")
    inner = block["block"]
    require(len(inner) == 6 and all(isinstance(task, dict) for task in inner),
            f"the logind block is not directory, policy, reading, reload, reading and refusal: {len(inner)} tasks")
    directory, written, before, reload, after, refuse = inner

    placed = {"owner": "root", "group": "root"}
    # Neither has a condition: every run creates the directory and writes the file.
    require(without_name(directory) == {
        "ansible.builtin.file": {"path": LOGIND_DIRECTORY, "state": "directory", "mode": "0755", **placed}},
        f"the logind configuration directory is not created as root's, with mode 0755, on every run: {directory}")
    policy = written.get("register")
    require(without_name(written) == {
        "ansible.builtin.copy": {"src": LOGIND_POLICY.name, "dest": LOGIND_DEST, "mode": "0644", **placed},
        "register": policy} and isinstance(policy, str),
        f"the logind policy is not written as {LOGIND_DEST}, root:root 0644, on every run, and registered: {written}")
    writers = [task for task in walk([*tasks, *handlers]) if Path(target(task)).is_relative_to(LOGIND_DIRECTORY)]
    require(writers == [directory, written], f"other tasks write under {LOGIND_DIRECTORY}: {writers}")

    registers = []
    for position, reading in (("first", before), ("second", after)):
        register = reading.get("register")
        # Nothing more: an ignored or redefined failure would hide a logind
        # that did not answer.
        require(without_name(reading) == {
            "ansible.builtin.command": {"argv": [*GET_PROPERTY, "{{ item }}"]}, "loop": f"{{{{ {expected} | list }}}}",
            "register": register, "changed_when": False, "when": "not ansible_check_mode"}
            and isinstance(register, str),
            f"the {position} reading does not ask logind the seven properties, once each and outside check mode: "
            f"{reading}")
        registers.append(register)
    require(len({policy, *registers}) == 3, f"the copy and the two readings share a register: {policy}, {registers}")

    # A command, changed whenever it runs. Its second condition is judged
    # over recorded answers.
    require(set(reload) == {"name", "when", "ansible.builtin.command", "changed_when"}
            and reload["ansible.builtin.command"] == {"argv": RELOAD} and reload["changed_when"] is True
            and len(when(reload)) == 2 and when(reload)[0] == "not ansible_check_mode",
            f"logind is not reloaded by `{' '.join(RELOAD)}`, outside check mode and on one more condition: {reload}")
    naming = [task for task in walk([*tasks, *handlers])
              if "block" not in task and any("systemd-logind" in text for text in strings(task))]
    require(naming == [reload],
            f"something other than the reload names systemd-logind, which is never restarted: "
            f"{[task for task in naming if task is not reload]}")

    # The answer is judged in the assertion: a condition on the task would
    # skip an answer instead of refusing it.
    require(set(refuse) == {"name", "when", "ansible.builtin.assert", "loop", "loop_control"}
            and set(refuse["ansible.builtin.assert"]) == {"that", "fail_msg", "quiet"}
            and isinstance(refuse["ansible.builtin.assert"]["that"], str)
            and when(refuse) == ["not ansible_check_mode"] and refuse["loop"] == f"{{{{ {registers[1]}.results }}}}",
            f"the logind refusal is not one assertion per answer of the second reading, skipped only in check mode: "
            f"{refuse}")

    notifying = [index for index, task in enumerate(tasks) if "notify" in task]
    require(notifying != [] and tasks.index(sleep_refusal) < held < notifying[0],
            f"the logind block (task {held}) is not between the sleep refusal (task {tasks.index(sleep_refusal)}) "
            f"and the first task with a handler ({notifying[:1]})")
    return block


class Logind:
    """The reload and the refusal of the block, as Jinja judges them over recorded answers."""

    def __init__(self, block: dict) -> None:
        self.environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
        # Ansible's own test: the reload asks whether the copy changed.
        self.environment.tests["changed"] = ansible_changed
        self.compiled: dict[str, Callable[..., object]] = {}
        (self.expected, _), = block["vars"].items()
        _, written, before, self.reload, after, self.refuse = self.tasks = block["block"]
        self.policy, self.before, self.after = written["register"], before["register"], after["register"]

    def expression(self, source: str) -> Callable[..., object]:
        if source not in self.compiled:
            self.compiled[source] = self.environment.compile_expression(source)
        return self.compiled[source]

    def runs(self, task: dict, **variables: object) -> bool:
        # Ansible stops at the first condition that does not hold.
        return all(self.expression(condition)(**variables) is True for condition in when(task))

    @staticmethod
    def recorded(answers: dict[str, str], check_mode: bool) -> dict:
        """What a reading registers: a reading skipped in check mode has no answer at all."""
        return {"changed": False, "skipped": check_mode, "results": [
            {"item": name, "changed": False, "skipped": True} if check_mode
            else {"item": name, "changed": False, "stdout": answer, "rc": 0} for name, answer in answers.items()]}

    def judge(self, *, changed: bool, before: dict[str, str], after: dict[str, str],
              check_mode: bool = False) -> tuple[bool, dict[str, str]]:
        """Whether logind is reloaded, and the message for each property the refusal fails on."""
        variables = {
            "ansible_check_mode": check_mode, self.expected: dict(LOGIND_ANSWERS),
            self.policy: {"changed": changed, "dest": LOGIND_DEST},
            self.before: self.recorded(before, check_mode), self.after: self.recorded(after, check_mode)}
        arguments = self.refuse["ansible.builtin.assert"]
        holds = self.expression(arguments["that"])
        failed = {}
        # The answers the refusal itself loops over.
        for item in self.expression(self.refuse["loop"].removeprefix("{{").removesuffix("}}"))(**variables):
            if self.runs(self.refuse, item=item, **variables) and holds(item=item, **variables) is not True:
                message = self.environment.from_string(arguments["fail_msg"])
                failed[item["item"]] = " ".join(message.render(item=item, **variables).split())
        return self.runs(self.reload, **variables), failed

    def evaluates_unregistered(self) -> None:
        """Every condition has a value before any task of the block has run."""
        for task in self.tasks:
            try:
                self.runs(task, ansible_check_mode=False, **{self.expected: dict(LOGIND_ANSWERS)})
            # Ansible's test refuses what is not a registered result.
            except (jinja2.UndefinedError, AnsibleError) as exc:
                raise AssertionError(f"a condition of {task['name']!r} has no value with nothing registered: "
                                     f"{exc}") from exc


def check_logind_verdicts(block: dict) -> None:
    logind = Logind(block)
    obeyed = dict(LOGIND_ANSWERS)
    require(logind.judge(changed=False, before=obeyed, after=obeyed) == (False, {}),
            "an unchanged policy that logind obeys was reloaded or refused")
    require(logind.judge(changed=True, before=obeyed, after=obeyed) == (True, {}),
            "a policy written in this run did not reload logind, or was refused")
    for name, answer in itertools.product(LOGIND_ANSWERS, LOGIND_WRONG):
        if answer == LOGIND_ANSWERS[name]:
            continue
        differs = obeyed | {name: answer}
        require(logind.judge(changed=False, before=differs, after=obeyed) == (True, {}),
                f"{name} read {answer!r} with an unchanged policy and logind was not reloaded, or the reloaded "
                f"host was refused")
        expected = " ".join(f"logind reports {name} as {answer}, expected {LOGIND_ANSWERS[name]}: "
                            "another logind.conf file wins".split())
        for changed, before in ((False, differs), (True, differs), (False, obeyed)):
            reloaded, failed = logind.judge(changed=changed, before=before, after=differs)
            require(list(failed) == [name], f"{name} read {answer!r} in the second reading and the refusal named "
                                            f"{list(failed)}")
            require(failed[name] == expected, f"the refusal of {name} {answer!r} does not name the property, its "
                                              f"value and the expected one: {failed[name]!r}")
            require(reloaded is (changed or before is differs), f"the reload of {name} {answer!r}: {reloaded}")
    never = dict.fromkeys(LOGIND_ANSWERS, LOGIND_WRONG[0])
    require(logind.judge(changed=True, before=never, after=never, check_mode=True) == (False, {}),
            "a check mode run, which reads nothing, reloaded logind or was refused")
    for task in logind.tasks[2:]:
        require(not logind.runs(task, ansible_check_mode=True), f"{task['name']!r} runs in check mode")
    logind.evaluates_unregistered()


def check_logind_run(block: dict) -> None:
    readings = [" ".join([*GET_PROPERTY[1:], name]) for name in LOGIND_ANSWERS]
    reload = " ".join(RELOAD)
    # A lid that still suspends: logind has not read the policy yet.
    unread = dict(LOGIND_ANSWERS) | {"HandleLidSwitch": 's "suspend"'}
    with tempfile.TemporaryDirectory() as td:
        host = Host(Path(td), [block], LOGIND_DEST, unread)
        host.answer(dict(LOGIND_ANSWERS), after_reload=True)
        code, changed, log, output = host.run("--check")
        require(code == 0 and changed == 2 and log == [] and not host.directory.exists(),
                f"check mode on a host without logind.conf.d: exit {code}, changed={changed}, {log}\n{output}")

        code, changed, log, output = host.run()
        require(code == 0 and changed == 3 and log == [*readings, reload, *readings, "later"],
                f"the first apply: exit {code}, changed={changed}, {log}\n{output}")
        require(host.policy.read_bytes() == LOGIND_POLICY.read_bytes()
                and stat.S_IMODE(host.policy.stat().st_mode) == 0o644
                and stat.S_IMODE(host.directory.stat().st_mode) == 0o755,
                "the first apply did not install the shipped logind policy as 0644 in a 0755 directory")
        code, changed, log, output = host.run()
        require(code == 0 and changed == 0 and log == [*readings, *readings, "later"],
                f"the second apply: exit {code}, changed={changed}, {log}\n{output}")
        # A preview of the host as it is now: no reading has an answer for
        # the reload to compare.
        code, changed, log, output = host.run("--check")
        require(code == 0 and changed == 0 and log == [],
                f"check mode on a host that has the policy: exit {code}, changed={changed}, {log}\n{output}")

        # The Nitro today: a file written by hand under this name, which
        # logind already obeys. The new file is one more reload, nothing else.
        host.policy.write_text("# HyperLab hardware-worker policy.\n[Login]\nHandleLidSwitch=ignore\n")
        code, changed, log, output = host.run()
        require(code == 0 and changed == 2 and log == [*readings, reload, *readings, "later"]
                and host.policy.read_bytes() == LOGIND_POLICY.read_bytes(),
                f"a host with an older policy: exit {code}, changed={changed}, {log}\n{output}")

        # A file that sorts later wins: the reload changes nothing, every
        # property is read again, and the refusal names only this one.
        for after_reload in (False, True):
            host.answer({"IdleAction": 's "suspend"'}, after_reload)
        code, changed, log, output = host.run()
        named = set(re.findall(r"logind reports (\w+) as ", output))
        require(code != 0 and changed == 1 and log == [*readings, reload, *readings] and named == {"IdleAction"},
                f"a host whose idleness still suspends: exit {code}, changed={changed}, {log}, named {named}\n{output}")

        # Nothing is read after a reload that failed, and nothing else runs.
        host.broken.write_text("")
        code, _, log, output = host.run()
        require(code != 0 and log == [*readings, reload] and "logind reports" not in output,
                f"a reload that fails: exit {code}, {log}\n{output}")


def main() -> int:
    check_hook()
    check_release()
    check_domain_commands()
    check_hook_as_an_account()
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    check_policy_file()
    policy_tasks = check_policy_tasks(tasks)
    check_refusal(policy_tasks[3])
    check_policy_watched(POLICY_DEST)
    check_logind_file()
    block = check_logind_tasks(tasks, yaml.safe_load((ROLE / "handlers/main.yml").read_text()), policy_tasks[3])
    check_logind_verdicts(block)
    check_policy_watched(LOGIND_DEST)
    # Ansible itself, once everything it would run has been read.
    check_policy_run(policy_tasks)
    check_logind_run(block)

    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    service = jinja2.Template((ROLE / "templates/hyperlab-vfio-inhibit@.service.j2").read_text()).render(**defaults)
    require("--mode=block" in service and "systemd-inhibit" in service and "%i" in service, "the unit does not block sleep")
    what = defaults["host_sleep_guard_what"].split(":")
    for needed in ("sleep", "idle", "handle-suspend-key", "handle-hibernate-key", "handle-lid-switch"):
        require(needed in what, f"the inhibitor does not cover {needed}")

    handlers = (ROLE / "handlers/main.yml").read_text()
    require(handlers.index("Refuse a libvirt restart while any domain is active")
            < handlers.index("- name: Restart libvirt for the sleep guard hook\n  listen"),
            "libvirt could restart with Machines running")
    bricks = yaml.safe_load((ROOT / "group_vars/all/bricks.yml").read_text())
    require(bricks["brick_requires"]["host_sleep_guard"] == ["kvm_host"]
            and bricks["brick_playbooks"]["host_sleep_guard"] == "playbooks/host-sleep-guard.yml",
            "the sleep guard brick is not in the graph")
    print("Host sleep guard contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
