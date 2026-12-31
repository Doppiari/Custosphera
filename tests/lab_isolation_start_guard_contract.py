#!/usr/bin/env python3
"""The hook that refuses a start without the isolation table is really there.

tests/lab_isolation_start_guard.bats drives the hook with a stub nft. This
contract checks what surrounds it:

  1. the hook asks for the table and the chains that the shipped template
     defines, each attached to the same netfilter hook, and every base chain
     of the template is one it asks for;
  2. the role installs it executable, in the directory where libvirt looks,
     after the ruleset is loaded, and the file is one that the integrity
     check and the audit rules watch;
  3. nftables is only ever reloaded; the only restart is libvirt's;
  4. Ansible reloads a changed matrix even if a running domain then stops
     the hook install. With no domain running the first run writes the hook
     and restarts libvirt before any later role. The second changes nothing.
     A refusal before the write preserves the restart for the next run. A
     domain that starts in between is never cut off by a restart. After
     that refusal or a failed restart the next run tries again. A check
     mode run without libvirt changes nothing and passes;
  5. docs/network-flows.md says what "fail closed" covers.
"""

from __future__ import annotations

import ast
import copy
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/lab_isolation"
HOOK = ROLE / "files/lab-isolation-start-guard.py"
MATRIX = "Install the isolation matrix (validated by nft before landing)"
STAMP = "Record that the lab_isolation brick landed"
INSTALL = "Install the start guard (a hook that cannot execute guards nothing)"
LOADED = "Load the ruleset only when the kernel is missing it (never restart)"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def load(path: Path) -> object:
    return yaml.safe_load(path.read_text())


def constants(path: Path) -> dict[str, object]:
    """The literal module constants of the hook."""
    found: dict[str, object] = {}
    for node in ast.parse(path.read_text()).body:
        if not isinstance(node, ast.Assign):
            continue
        value = ast.literal_eval(node.value)
        for target in node.targets:
            if isinstance(target, ast.Tuple):
                found.update(zip([name.id for name in target.elts], value, strict=True))
            else:
                found[target.id] = value
    return found


def check_names(defaults: dict) -> None:
    hook = constants(HOOK)
    require(f"{hook['FAMILY']} {hook['TABLE']}" == defaults["lab_isolation_table"],
            "the hook asks for another table than the one the role loads")
    template = (ROLE / "templates/lab-isolation.nft.j2").read_text()
    chains = re.findall(r"^    chain (\S+) \{\n\s+type (\S+) hook (\S+) priority", template, re.M)
    require(len(chains) == len(re.findall(r"^\s*chain ", template, re.M)), "a chain of the template is not a base chain")
    require(all(kind == "filter" for _, kind, _ in chains), "a base chain is not a filter chain")
    require(sorted((name, attached) for name, _, attached in chains) == sorted(hook["CHAINS"]),
            f"the hook does not ask for exactly the template's base chains: {chains} {hook['CHAINS']}")
    require(hook["SYSTEM_UID"] == 0 and hook["NFT"] == "/usr/bin/nft", "the hook's account or nft changed")
    require(os.access(HOOK, os.X_OK), "the hook is not executable in the tree")


def check_role(defaults: dict, tasks: list[dict], handlers: list[dict]) -> None:
    names = [task["name"] for task in tasks]
    path = Path(defaults["lab_isolation_guard_hook"])
    require(path.parent == Path("/etc/libvirt/hooks/qemu.d"), "libvirt does not look for the hook where it lands")
    install = tasks[names.index(INSTALL)]
    require(install["ansible.builtin.copy"] == {
        "src": HOOK.name, "dest": "{{ lab_isolation_guard_hook }}", "owner": "root", "group": "root", "mode": "0755"},
        "the hook is not installed root-owned and executable")
    require("when" not in install and names.index(INSTALL) > names.index(LOADED),
            "the hook is conditional, or installed before the ruleset is loaded")
    drift = tasks[names.index("Ask whether the start guard would change")]
    require(drift["ansible.builtin.copy"] == install["ansible.builtin.copy"] and drift["check_mode"] is True,
            "the question about the hook is not about the file that is installed")

    pending = names.index("Remember that libvirt must load the new hook")
    require(pending < names.index(INSTALL) and Path(defaults["lab_isolation_guard_pending"]).parent == Path("/run")
            and tasks[pending]["ansible.builtin.file"] == {
                "path": "{{ lab_isolation_guard_pending }}", "state": "touch", "owner": "root",
                "group": "root", "mode": "0600"},
            "the role must mark the pending restart privately in /run before writing the hook")

    services = [(task["ansible.builtin.systemd_service"]["name"], task["ansible.builtin.systemd_service"].get("state"))
                for task in tasks + handlers if "ansible.builtin.systemd_service" in task]
    require({state for name, state in services if name == "nftables"} == {None, "reloaded"},
            f"nftables is not only enabled and reloaded: {services}")
    require([entry for entry in services if entry[0] != "nftables"]
            == [("{{ lab_isolation_libvirt_service }}", "restarted")], f"another service is touched: {services}")

    watched = [Path(str(entry)) for entry in load(ROOT / "roles/host_integrity/defaults/main.yml")["host_integrity_paths"]]
    require(any(path.is_relative_to(entry) for entry in watched), "the integrity check does not watch the hook")
    audited = [Path(entry["path"]) for entry in load(ROOT / "roles/host_audit/defaults/main.yml")["host_audit_watches"]]
    require(any(path.is_relative_to(entry) for entry in audited), "the audit rules do not watch the hook")


class Host:
    """The role's start guard tasks on a throwaway host: virsh answers from a
    file, a restart is a line in a log, and root is the account running this."""

    def __init__(self, base: Path, tasks: list[dict], handlers: list[dict], first: str = "Look for virsh") -> None:
        self.base = base
        self.hook = base / "hooks/qemu.d/10-hyperlab-lab-isolation"
        self.pending = base / "pending"
        self.fail_restart = base / "fail-restart"
        self.matrix = base / "lab-isolation.nft"
        self.nft = base / "nft"
        self.virsh, self.log, self.domains = base / "virsh", base / "log", base / "domains"
        self.play = base / "play.yml"
        (base / "ansible.cfg").write_text("[defaults]\n")
        self.tool(self.virsh, f'echo virsh >> "{self.log}"\n/usr/bin/cat "{self.domains}"\n'
                              f'if [[ -e "{base}/next" ]]; then /usr/bin/mv "{base}/next" "{self.domains}"; fi\n')
        # Validation succeeds and "list table" always finds a live table.
        self.tool(self.nft, f'echo "$1" >> "{self.log}"\n')
        self.tool(base / "restart", f'echo restart >> "{self.log}"\n[[ ! -e "{self.fail_restart}" ]]\n')
        for name in ("enable", "reload", "later"):
            self.tool(base / name, f'echo {name} >> "{self.log}"\n')
        names = [task["name"] for task in tasks]
        guard = tasks[names.index(first):names.index(STAMP)]
        self.play.write_text(json.dumps([{
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            "vars_files": [str(ROOT / "group_vars/all/networks.yml")],
            "vars": {**load(ROLE / "defaults/main.yml"), "lab_isolation_guard_hook": str(self.hook),
                     "lab_isolation_guard_pending": str(self.pending)},
            # The rest of the playbook: if it fails, a restart left for the end
            # of the play is lost.
            "tasks": [*(self.adapt(task) for task in guard),
                      {"name": "A later role", "ansible.builtin.command": {"argv": [str(base / "later")]},
                       "changed_when": False}],
            "handlers": [self.adapt(handler) for handler in handlers],
        }]))
        self.running()

    @staticmethod
    def tool(path: Path, body: str) -> None:
        path.write_text(f"#!/bin/bash\n{body}")
        path.chmod(0o755)

    def adapt(self, task: dict) -> dict:
        task = copy.deepcopy(task)
        for module in ("ansible.builtin.copy", "ansible.builtin.file", "ansible.builtin.template"):
            for key in ("owner", "group"):
                task.get(module, {}).pop(key, None)
        if "ansible.builtin.copy" in task:
            task["ansible.builtin.copy"]["src"] = str(self.base / HOOK.name)
        if "ansible.builtin.template" in task:
            template = task["ansible.builtin.template"]
            template["src"] = str(ROLE / "templates" / template["src"])
            template["dest"] = str(self.matrix)
            require(template["validate"] == "nft -c -f %s", "unexpected matrix validation")
            template["validate"] = f"{self.nft} -c -f %s"
        if "ansible.builtin.stat" in task:
            paths = {"/usr/bin/virsh": self.virsh, "/usr/lib/systemd/system/nftables.service": self.nft,
                     "{{ lab_isolation_guard_pending }}": self.pending}
            probe = task["ansible.builtin.stat"]
            probe["path"] = str(paths[probe["path"]])
        if "loop" in task:
            task["loop"] = [entry.replace("/etc/libvirt", str(self.base)) for entry in task["loop"]]
        if "ansible.builtin.assert" in task:
            checks = task["ansible.builtin.assert"]["that"]
            owner = "lab_isolation_restart_marker.stat.uid == 0"
            if owner in checks:
                checks[checks.index(owner)] = f"lab_isolation_restart_marker.stat.uid == {os.geteuid()}"
        if task.get("ansible.builtin.command") == "nft list table {{ lab_isolation_table }}":
            task["ansible.builtin.command"] = {"argv": [str(self.nft), "list", "table", "inet", "lab_isolation"]}
        elif "ansible.builtin.command" in task:
            argv = task["ansible.builtin.command"]["argv"]
            require(argv == ["virsh", "--connect", "qemu:///system", "list", "--name"], f"unexpected command {argv}")
            argv[0] = str(self.virsh)
        if "ansible.builtin.systemd_service" in task:
            service = task.pop("ansible.builtin.systemd_service")
            action = {None: "enable", "reloaded": "reload", "restarted": "restart"}[service.get("state")]
            task["ansible.builtin.command"] = {"argv": [str(self.base / action)]}
        return task

    def running(self, *names: str, then: str | None = None) -> None:
        """The running domains, and the one that starts after virsh is asked."""
        self.domains.write_text("".join(f"{name}\n" for name in names) + "\n")
        if then is not None:
            (self.base / "next").write_text(f"{then}\n\n")

    def ship(self, text: str) -> None:
        (self.base / HOOK.name).write_text(text)

    def run(self, *options: str) -> tuple[int, int, list[str], str]:
        """Exit status, changed tasks, what the stubs logged, output."""
        self.log.write_text("")
        done = subprocess.run(
            ["ansible-playbook", "-i", "localhost,", *options, str(self.play)], capture_output=True, text=True,
            check=False, cwd=self.base,
            env={**os.environ, "ANSIBLE_CONFIG": str(self.base / "ansible.cfg"), "ANSIBLE_NOCOLOR": "1", "ANSIBLE_FORCE_COLOR": "0",
                 "ANSIBLE_PYTHON_INTERPRETER": sys.executable, "ANSIBLE_STDOUT_CALLBACK": "default"})
        output = done.stdout + done.stderr
        changed = re.search(r"\bchanged=(\d+)", output)
        require(changed is not None, f"no recap from Ansible:\n{output}")
        return done.returncode, int(changed.group(1)), self.log.read_text().split(), output


def check_reload(tasks: list[dict], handlers: list[dict]) -> None:
    """A failed host would lose a reload left for the end of the play."""
    with tempfile.TemporaryDirectory() as directory:
        host = Host(Path(directory), tasks, handlers, first=MATRIX)
        host.matrix.write_text("old matrix\n")
        host.ship("new hook\n")
        host.running("dev-01")
        status, _, log, output = host.run()
        require(status != 0 and "Stop every libvirt domain" in output and not host.hook.exists(),
                f"the hook install was not refused with a running domain: {log}\n{output}")
        require(host.matrix.read_text() != "old matrix\n" and log == ["-c", "enable", "list", "reload", "virsh"],
                f"the changed matrix was not reloaded before the refusal: {log}\n{output}")


def check_redirect(tasks: list[dict], handlers: list[dict]) -> None:
    with tempfile.TemporaryDirectory() as directory:
        host = Host(Path(directory), tasks, handlers)
        host.ship("new hook\n")
        host.pending.symlink_to(host.domains)
        status, _, log, output = host.run()
        require(status != 0 and "Refusing an unsafe restart marker" in output and host.pending.is_symlink()
                and not host.hook.exists() and "restart" not in log,
                f"the role accepted a redirected restart marker: {log}\n{output}")


def check_install(tasks: list[dict], handlers: list[dict]) -> None:
    with tempfile.TemporaryDirectory() as directory:
        host = Host(Path(directory), tasks, handlers)
        host.ship("first\n")

        host.virsh.rename(host.base / "kept")
        status, _, log, output = host.run("--check")
        require(status == 0 and log == [] and not host.hook.parent.exists() and not host.pending.exists(),
                f"a check mode run without libvirt failed or changed something:\n{output}")
        require("libvirt is not installed yet" in output, "a check mode run does not say what it cannot preview")
        (host.base / "kept").rename(host.virsh)

        status, _, log, output = host.run()
        require(status == 0 and host.hook.read_text() == "first\n" and log == ["virsh", "virsh", "restart", "later"],
                f"the first run did not write the hook and restart libvirt: {log}\n{output}")
        require(host.hook.stat().st_mode & 0o777 == 0o755, "the installed hook is not executable")

        host.running("dev-01")
        status, changed, log, output = host.run()
        require(status == 0 and changed == 0 and log == ["later"],
                f"a run with the hook in place did something: changed={changed} {log}\n{output}")

        host.ship("second\n")
        status, _, log, output = host.run()
        require(status != 0 and "Stop every libvirt domain" in output and "restart" not in log,
                f"the hook changed, or libvirt restarted, while a domain runs: {log}\n{output}")
        require(host.hook.read_text() == "first\n", "a refused run wrote the hook, so the next one would not restart libvirt")

        host.running()
        status, _, log, output = host.run()
        require(status == 0 and host.hook.read_text() == "second\n" and log[-2:] == ["restart", "later"],
                f"the run after a refusal did not restart libvirt: {log}\n{output}")

        host.ship("third\n")
        host.running(then="late-01")
        status, _, log, output = host.run()
        require(status != 0 and "restart" not in log and "systemctl restart libvirtd.service" in " ".join(output.split()),
                f"libvirt restarted under a domain that had just started, or nothing says what to do: {log}\n{output}")
        require(host.hook.read_text() == "third\n", "a late refusal discarded the installed hook")

        host.running()
        status, _, log, output = host.run()
        require(status == 0 and log == ["virsh", "restart", "later"] and not host.pending.exists(),
                f"the run after a late refusal forgot the restart: {log}\n{output}")

        host.ship("fourth\n")
        host.fail_restart.touch()
        status, _, log, output = host.run()
        require(status != 0 and log == ["virsh", "virsh", "restart"] and host.hook.read_text() == "fourth\n",
                f"a failed restart did not stop the play after the hook was written: {log}\n{output}")
        host.fail_restart.unlink()
        host.running("dev-01")
        status, _, log, output = host.run()
        require(status != 0 and log == ["virsh"] and host.pending.is_file(),
                f"the retry ignored a running domain or lost the failed restart: {log}\n{output}")
        host.running()
        status, _, log, output = host.run()
        require(status == 0 and log == ["virsh", "restart", "later"] and not host.pending.exists(),
                f"libvirt did not recover from the failed restart: {log}\n{output}")


def check_page(defaults: dict) -> None:
    page = " ".join((ROOT / "docs/network-flows.md").read_text().split())
    section = page.split("### What fail closed covers", 1)
    require(len(section) == 2, "the page does not say what fail closed covers")
    covered = section[1].split(" ## ", 1)[0]
    for words in (defaults["lab_isolation_guard_hook"], "accept by policy", "It does not read the rules",
                  "already runs", "user session", "nft -f /etc/nftables.conf"):
        require(words in covered, f"the page does not say: {words}")


def main() -> int:
    defaults = load(ROLE / "defaults/main.yml")
    tasks, handlers = load(ROLE / "tasks/main.yml"), load(ROLE / "handlers/main.yml")
    check_names(defaults)
    check_role(defaults, tasks, handlers)
    check_reload(tasks, handlers)
    check_redirect(tasks, handlers)
    check_install(tasks, handlers)
    check_page(defaults)
    print("Isolation start guard contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
