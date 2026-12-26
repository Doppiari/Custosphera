#!/usr/bin/env python3
"""A graphical profile restarts a new Machine when its kernel or driver waits.

  1. on the stock kernel, while the creation is not over, workstation_kernel
     restarts the guest once, before any task of guest_gpu_nvidia, and the
     rest of the play sees the new kernel; a creation restarts at most twice
     and its second pass changes nothing;
  2. Zen running with its build tree restarts nothing; Zen running without
     it, because the update brought a newer one, restarts once;
  3. once cloud-init's sudo rule is gone the creation is over: nothing
     restarts, and the run stops and says what to do;
  4. a card nouveau holds, or no driver, restarts the guest once, after the
     handlers and before the DRM alias is judged; a card nvidia holds, never;
  5. a guest that comes back without the kernel or the driver stops the run,
     which does not restart it again;
  6. the profiles that name no kernel never restart;
  7. a check run says that it would restart, and restarts nothing.

Ansible runs the real task files of the two roles. Every module that would
touch a guest is replaced, in a temporary copy, by one action plugin that
plays the guest: it answers from a small state file and records each call.
A module or a path the plugin does not know fails the run. Nothing restarts.
"""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
GUEST = "guest-01"
STOCK = "7.2.5-arch1-1"
OLD_ZEN = "7.2.4-zen1-1-zen"
ZEN = "7.2.5-zen1-1-zen"
SENTENCE = f"Restart {GUEST}, then apply the profile again."
WOULD = f"{GUEST} would restart here"
GAMING = "playbooks/guest-arch-gaming-clean.yml"
KERNEL_ROLE = "workstation_kernel"
GPU_ROLE = "guest_gpu_nvidia"
ALIAS = "/dev/dri/privatestack-nvidia"
REBOOT = "ansible.builtin.reboot"

# Ansible's own control flow, kept as it is. Everything else is simulated.
CONTROL = {f"ansible.builtin.{name}" for name in (
    "assert", "set_fact", "debug", "fail", "meta", "include_tasks", "import_tasks", "include_role")}

ACTION_PLUGIN = '''
import base64
import json
import os
from pathlib import Path

from ansible.plugins.action import ActionBase

CARD = "0000:05:00.0"
GRUB = "linux /boot/vmlinuz-linux-zen root=x\\ninitrd /boot/initramfs-linux-zen.img\\n"
PRESENT = ("/etc/arch-release", "/usr/bin/grub-mkconfig", "/usr/bin/grub-editenv", "/boot/grub/grub.cfg",
           "/boot/grub/grubenv", "/boot/vmlinuz-linux-zen", "/boot/initramfs-linux-zen.img")


class ActionModule(ActionBase):
    _supports_check_mode = True

    def run(self, tmp=None, task_vars=None):
        super().run(tmp, task_vars)
        module, args = self._task.args["module"], self._task.args.get("args") or {}
        self.check = bool(self._task.check_mode)
        place = Path(os.environ["SCENE_DIR"])
        self.state = json.loads((place / "state.json").read_text())
        role = self._task._role.get_name() if self._task._role else ""
        with (place / "events.jsonl").open("a") as events:
            events.write(json.dumps({"role": role, "name": self._task.name, "module": module, "args": args,
                                     "check": self.check}) + "\\n")
        handler = getattr(self, "do_" + module.rsplit(".", 1)[-1], None)
        if handler is None:
            return {"failed": True, "msg": "the simulated guest does not know " + module}
        result = handler(args)
        if not self.check:
            (place / "state.json").write_text(json.dumps(self.state))
        return result

    def do_probe(self, args):
        return {"changed": False}

    def do_setup(self, args):
        return {"changed": False, "ansible_facts": {
            "kernel": self.state["kernel"], "os_family": "Archlinux", "virtualization_role": "guest"}}

    def do_stat(self, args):
        path = args["path"]
        state = self.state
        nothing = {"exists": False}
        regular = {"exists": True, "isreg": True, "isdir": False, "islnk": False, "size": 1}
        parts = path.split("/")
        if path in PRESENT:
            stat = regular
        elif path == state["sudo_rule_path"]:
            stat = {"file": regular, "gone": nothing,
                    "link": {**regular, "isreg": False, "islnk": True}}[state["sudo_rule"]]
        elif path.startswith("/usr/lib/modules/") and parts[-1] == "build" and len(parts) == 6:
            found = parts[4] in state["trees"]
            stat = {"exists": True, "isreg": False, "isdir": True} if found else nothing
        elif path == "/sys/bus/pci/devices/" + CARD + "/driver":
            driver = state["driver"]
            stat = nothing if driver is None else {
                "exists": True, "isreg": False, "isdir": False, "islnk": True,
                "lnk_source": "/sys/bus/pci/drivers/" + driver, "lnk_target": "../../../bus/pci/drivers/" + driver}
        else:
            return {"failed": True, "msg": "the simulated guest does not know " + path}
        return {"changed": False, "stat": stat}

    def do_pacman(self, args):
        state = self.state
        if args.get("upgrade"):
            packages = []
            if state["newer_zen"]:
                # The update replaces the tree of the running Zen.
                state["trees"] = [tree for tree in state["trees"] if not tree.endswith("-zen")] + [state["newer_zen"]]
                state["zen"], state["newer_zen"] = state["newer_zen"], None
                packages = ["linux-zen", "linux-zen-headers"]
            return {"changed": bool(packages), "packages": packages}
        names = args["name"] if isinstance(args["name"], list) else [args["name"]]
        missing = [name for name in names if name not in state["packages"]]
        state["packages"] += missing
        if "linux-zen-headers" in missing:
            state["trees"].append(state["zen"])
        return {"changed": bool(missing), "packages": missing}

    def do_tempfile(self, args):
        return {"changed": True, "path": "/tmp/grub.hyperlab-grub.cfg"}

    def do_slurp(self, args):
        return {"changed": False, "content": base64.b64encode(GRUB.encode()).decode(), "encoding": "base64"}

    def written(self, target, args):
        wanted = json.dumps(args, sort_keys=True)
        changed = self.state["files"].get(target) != wanted
        self.state["files"][target] = wanted
        return {"changed": changed}

    def do_copy(self, args):
        return self.written(args["dest"], args)

    def do_template(self, args):
        return self.written(args["dest"], args)

    def do_file(self, args):
        if args.get("state") == "absent":
            return {"changed": False}
        return self.written(args["path"], args)

    def do_command(self, args):
        argv, state = args["argv"], self.state
        program, stdout = argv[0].rsplit("/", 1)[-1], ""
        if program == "mkinitcpio":
            state["initramfs"] = "/etc/modprobe.d/privatestack-nouveau.conf" in state["files"]
        elif program == "lspci":
            stdout = CARD + " 0300: 10de:2520 (rev a1)\\n0000:06:00.0 0403: 10de:228e (rev a1)"
        elif program == "modinfo":
            stdout = "/lib/modules/" + state["kernel"] + "/updates/dkms/nvidia.ko.zst"
        elif program == "readlink":
            stdout = "/dev/dri/card1" if argv[-1].startswith("/dev/dri/") else "/usr" + argv[-1]
        elif program not in ("grub-mkconfig", "grub-editenv", "udevadm"):
            return {"failed": True, "msg": "the simulated guest does not know " + program}
        return {"changed": True, "rc": 0, "stdout": stdout, "stdout_lines": stdout.splitlines(), "stderr": ""}

    def do_reboot(self, args):
        state = self.state
        if not self.check:
            state["restarts"] += 1
            state["kernel"] = state["comes_back_with"] or state["zen"]
            ready = "nvidia-open-dkms" in state["packages"] and state["initramfs"] and not state["driver_stuck"]
            if state["driver"] != "nvidia" and ready:
                state["driver"] = "nvidia"
        return {"changed": True, "rebooted": True, "elapsed": 0}
'''


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def load(relative: str) -> Any:
    return yaml.safe_load((ROOT / relative).read_text(encoding="utf-8"))


def simulated(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same tasks, every guest module replaced by the simulated guest."""
    result = []
    for task in tasks:
        changed = dict(task)
        for part in ("block", "rescue", "always"):
            if part in changed:
                changed[part] = simulated(changed[part])
        # Every module is fully qualified and no task keyword has a dot.
        for module in [key for key in task if "." in key and key not in CONTROL]:
            changed["scene"] = {"module": module, "args": changed.pop(module)}
        result.append(changed)
    return result


def build_roles(target: Path) -> None:
    for role in (KERNEL_ROLE, GPU_ROLE, "brick_guard"):
        for source in sorted((ROOT / "roles" / role).rglob("*.yml")):
            copy = target / source.relative_to(ROOT / "roles")
            copy.parent.mkdir(parents=True, exist_ok=True)
            document = load(str(source.relative_to(ROOT)))
            if copy.parent.name in ("tasks", "handlers"):
                document = simulated(document)
            copy.write_text(yaml.safe_dump(document, sort_keys=False, width=4096), encoding="utf-8")


def sudo_rule() -> str:
    """The rule whose removal ends a creation, as the step that removes it names it."""
    return load("roles/guest_access_close/defaults/main.yml")["guest_access_close_nopasswd_file"]


class Run:
    def __init__(self, result: subprocess.CompletedProcess[str], events: list[dict[str, Any]],
                 state: dict[str, Any]) -> None:
        self.code = result.returncode
        self.output = result.stdout + result.stderr
        self.events = events
        self.state = state
        recap = re.search(rf"^{GUEST}\s*:.*\bchanged=(\d+)", result.stdout, re.MULTILINE)
        self.changed = int(recap.group(1)) if recap else -1

    def positions(self, **wanted: Any) -> list[int]:
        return [index for index, event in enumerate(self.events)
                if all(event[key] == value for key, value in wanted.items())]

    def restarts(self, role: str | None = None) -> list[int]:
        return self.positions(module=REBOOT, check=False, **({"role": role} if role else {}))

    def commands(self, *words: str) -> list[int]:
        return [index for index in self.positions(module="ansible.builtin.command")
                if all(word in " ".join(self.events[index]["args"]["argv"]) for word in words)]


class Guest:
    """One simulated guest; apply() runs a profile's vars and the two roles on it."""

    def __init__(self, directory: Path, name: str, **state: Any) -> None:
        self.place = directory / name
        self.place.mkdir()
        self.state = {
            "kernel": ZEN, "zen": ZEN, "newer_zen": None, "trees": [ZEN], "driver": "nvidia",
            "packages": ["linux-zen", "linux-zen-headers"], "sudo_rule": "file", "sudo_rule_path": sudo_rule(),
            "files": {}, "initramfs": False, "comes_back_with": None, "driver_stuck": False, "restarts": 0,
        }
        unknown = set(state) - set(self.state)
        require(not unknown, f"the scenario {name} sets unknown state {sorted(unknown)}")
        self.state.update(state)

    def apply(self, playbook: str = GAMING, *, check: bool = False) -> Run:
        self.state["restarts"] = 0
        source = load(playbook)[0]
        named = [role if isinstance(role, str) else role["role"] for role in source["roles"]]
        play = {
            "hosts": "workstations", "gather_facts": False,
            "vars": {**load("group_vars/all/bricks.yml"), **source.get("vars", {})},
            "pre_tasks": [{"name": "Gather the facts of the play", "scene": {"module": "setup"}}],
            "roles": [role for role in named if role in (KERNEL_ROLE, GPU_ROLE)],
            "post_tasks": [{"name": "Read the kernel fact the rest of the play sees",
                            "scene": {"module": "probe", "args": {"kernel": "{{ ansible_facts['kernel'] }}"}}}],
        }
        (self.place / "play.yml").write_text(yaml.safe_dump([play], sort_keys=False, width=4096), encoding="utf-8")
        (self.place / "inventory.ini").write_text(f"[workstations]\n{GUEST} ansible_connection=local\n",
                                                  encoding="utf-8")
        (self.place / "ansible.cfg").write_text("[defaults]\n", encoding="utf-8")
        (self.place / "state.json").write_text(json.dumps(self.state), encoding="utf-8")
        events = self.place / "events.jsonl"
        events.write_text("", encoding="utf-8")
        shared = self.place.parent
        result = subprocess.run(
            ["ansible-playbook", "-i", "inventory.ini", *(["--check"] if check else []), "play.yml"],
            cwd=self.place, capture_output=True, text=True, timeout=180, check=False,
            env={**os.environ, "SCENE_DIR": str(self.place), "ANSIBLE_CONFIG": str(self.place / "ansible.cfg"),
                 "ANSIBLE_ROLES_PATH": str(shared / "roles"), "ANSIBLE_ACTION_PLUGINS": str(shared / "plugins"),
                 "ANSIBLE_LOCAL_TEMP": str(self.place / "local"), "ANSIBLE_NOCOLOR": "1",
                 "ANSIBLE_FORCE_COLOR": "0"},
        )
        self.state = json.loads((self.place / "state.json").read_text(encoding="utf-8"))
        run = Run(result, [json.loads(line) for line in events.read_text(encoding="utf-8").splitlines()], self.state)
        require("the simulated guest does not know" not in run.output,
                f"{self.place.name}: the simulation is incomplete: {run.output[-1500:]}")
        require(len(run.restarts()) == self.state["restarts"] or check, "the restart log and the guest disagree")
        return run


def finished(run: Run, what: str) -> None:
    require(run.code == 0, f"{what}: the profile stops: {run.output[-1500:]}")


def stopped(run: Run, what: str, sentence: str) -> None:
    require(run.code != 0, f"{what}: the profile goes on")
    require(sentence in run.output, f"{what}: the run does not say {sentence!r}: {run.output[-1500:]}")


FRESH = {"kernel": STOCK, "trees": [], "packages": [], "driver": "nouveau"}


# ---------------------------------------------------------------- contracts


def check_first_creation(directory: Path) -> None:
    for playbook in (GAMING, "playbooks/guest-arch-dev-vfio.yml"):
        guest = Guest(directory, f"creation-{Path(playbook).stem}", **FRESH)
        run = guest.apply(playbook)
        finished(run, f"contract 1, a first creation with {playbook}")
        kernel = run.restarts(KERNEL_ROLE)
        require(len(kernel) == 1, f"contract 1: the stock kernel gives {len(kernel)} restarts, not one")
        driver_tasks = run.positions(role=GPU_ROLE)
        require(bool(driver_tasks) and kernel[0] < driver_tasks[0],
                "contract 1: the driver role starts before the restart into Zen")
        probe = run.events[run.positions(module="probe")[0]]
        require(probe["args"]["kernel"] == ZEN,
                f"contract 1: after the restart the kernel fact is still {probe['args']['kernel']}")
        require(len(run.restarts()) == 2, f"a first creation restarts {len(run.restarts())} times, not twice")

        again = guest.apply(playbook)
        finished(again, "the second pass")
        require(again.restarts() == [], "the second pass of a creation restarts the guest")
        require(again.changed == 0, f"the second pass of a creation reports changed={again.changed}")


def check_running_zen(directory: Path) -> None:
    run = Guest(directory, "zen-ready").apply()
    finished(run, "contract 2, Zen with its build tree")
    require(run.restarts() == [], "contract 2: Zen with its build tree restarts")

    run = Guest(directory, "zen-replaced", kernel=OLD_ZEN, zen=OLD_ZEN, trees=[OLD_ZEN], newer_zen=ZEN).apply()
    finished(run, "contract 2, a newer Zen replaced the running one")
    require(len(run.restarts(KERNEL_ROLE)) == 1 == len(run.restarts()),
            f"contract 2: Zen without its build tree gives {len(run.restarts())} restarts, not one")


def check_machine_in_use(directory: Path) -> None:
    scenes = {
        "used-stock": {**FRESH, "sudo_rule": "gone"},
        "used-replaced": {"kernel": OLD_ZEN, "zen": OLD_ZEN, "trees": [OLD_ZEN], "newer_zen": ZEN,
                          "sudo_rule": "gone"},
        # Something else at that path is no proof that the creation goes on.
        "used-linked": {**FRESH, "sudo_rule": "link"},
    }
    for name, scene in scenes.items():
        run = Guest(directory, name, **scene).apply()
        require(run.restarts() == [], f"contract 3, {name}: a Machine in use is restarted")
        stopped(run, f"contract 3, {name}", SENTENCE)
        require(run.positions(role=GPU_ROLE) == [], f"contract 3, {name}: the driver role still runs")

    run = Guest(directory, "used-ready", sudo_rule="gone").apply()
    finished(run, "contract 3, a Machine in use with nothing waiting")
    require(run.restarts() == [], "contract 3: a Machine in use with nothing waiting is restarted")

    run = Guest(directory, "used-nouveau", sudo_rule="gone", driver="nouveau").apply()
    require(run.restarts() == [], "contract 3: a Machine in use is restarted for its driver")
    stopped(run, "contract 3, nouveau on the card of a Machine in use", SENTENCE)
    require(run.commands("readlink", ALIAS) == [], "contract 3: the alias is judged on the wrong driver")

    run = Guest(directory, "used-nouveau-linked", sudo_rule="link", driver="nouveau").apply()
    require(run.restarts() == [], "contract 3: a link in place of the sudo rule restarts the guest for its driver")
    stopped(run, "contract 3, nouveau and a link in place of the sudo rule", SENTENCE)


def check_driver(directory: Path) -> None:
    for name, driver in (("nouveau", "nouveau"), ("unbound", None)):
        run = Guest(directory, f"card-{name}", driver=driver).apply()
        finished(run, f"contract 4, a card with {name}")
        restarts = run.restarts()
        require(len(restarts) == 1 and run.restarts(GPU_ROLE) == restarts,
                f"contract 4, {name}: {len(restarts)} restarts, not one from the driver role")
        rebuilt = run.commands("mkinitcpio")
        require(bool(rebuilt) and max(rebuilt + run.commands("udevadm", "trigger")) < restarts[0],
                f"contract 4, {name}: the guest restarts before the handlers ran")
        alias = run.commands("readlink", "/dev/dri/")
        require(len(alias) == 2 and restarts[0] < alias[0],
                f"contract 4, {name}: the DRM alias is judged before the restart")

    run = Guest(directory, "card-nvidia").apply()
    finished(run, "contract 4, a card with nvidia")
    require(bool(run.commands("mkinitcpio")), "contract 4: the fixture does not reach the handlers")
    require(run.restarts() == [], "contract 4: a card nvidia already holds restarts the guest")


def check_restart_without_effect(directory: Path) -> None:
    for name, back in (("stock", STOCK), ("old-zen", OLD_ZEN)):
        # The kernel of the image has its headers too: only what is read
        # after the restart may answer.
        run = Guest(directory, f"back-{name}", **{**FRESH, "trees": [STOCK]}, comes_back_with=back).apply()
        require(len(run.restarts()) == 1, f"contract 5, {name}: {len(run.restarts())} restarts, not one")
        stopped(run, f"contract 5, {name}", f"{GUEST} restarted but runs {back}")
        require(run.positions(role=GPU_ROLE) == [], f"contract 5, {name}: the driver role still runs")

    run = Guest(directory, "back-nouveau", driver="nouveau", driver_stuck=True).apply()
    require(len(run.restarts()) == 1, f"contract 5, nouveau: {len(run.restarts())} restarts, not one")
    stopped(run, "contract 5, nouveau", f"Shut {GUEST} down and start it")
    require(run.commands("readlink", ALIAS) == [], "contract 5: the alias is judged on the wrong driver")


def check_other_profiles(directory: Path) -> None:
    for playbook in ("playbooks/guest-arch-personal.yml", "playbooks/guest-arch-dev.yml",
                     "playbooks/guest-arch-hyprland.yml"):
        run = Guest(directory, Path(playbook).stem, **FRESH).apply(playbook)
        finished(run, f"contract 6, {playbook}")
        require(bool(run.positions(role="brick_guard")), f"contract 6: {playbook} does not run workstation_kernel")
        require(run.restarts() == [] and run.state["kernel"] == STOCK, f"contract 6: {playbook} restarts the guest")
        require(run.positions(role=KERNEL_ROLE) == [], f"contract 6: {playbook} touches the kernel")


def check_check_mode(directory: Path) -> None:
    # Zen is installed and waits; the later refusals of a check run that never
    # restarted are the driver role's own, so only the kernel role is judged.
    waiting = {"kernel": STOCK, "trees": [ZEN], "driver": "nouveau"}
    run = Guest(directory, "check-kernel", **waiting).apply(check=True)
    require(run.restarts() == [] and run.state["restarts"] == 0, "contract 7: a check run restarts the guest")
    require(len(run.positions(module=REBOOT, check=True, role=KERNEL_ROLE)) == 1 and WOULD in run.output,
            f"contract 7: a check run does not say that it would restart: {run.output[-1500:]}")
    require(f"{GUEST} restarted but runs" not in run.output, "contract 7: a check run judges a restart it did not do")

    run = Guest(directory, "check-driver", driver="nouveau").apply(check=True)
    finished(run, "contract 7, a check run with nouveau on the card")
    require(run.restarts() == [] and run.state["restarts"] == 0, "contract 7: a check run restarts for the driver")
    require(len(run.positions(module=REBOOT, check=True, role=GPU_ROLE)) == 1 and WOULD in run.output,
            "contract 7: a check run does not say that it would restart for the driver")

    run = Guest(directory, "check-used", **waiting, sudo_rule="gone").apply(check=True)
    stopped(run, "contract 7, a check run on a Machine in use", SENTENCE)
    require(run.positions(module=REBOOT) == [], "contract 7: a check run would restart a Machine in use")


def check_real_modules(directory: Path) -> None:
    """What the simulated guest cannot tell: the arguments mean what they should."""
    run = Guest(directory, "arguments", **FRESH).apply()
    finished(run, "the run whose arguments are read")
    restarts = [run.events[index]["args"] for index in run.restarts()]
    # The module waits this long twice: for the new boot, then for an answer.
    require(len(restarts) == 2 and all(args.get("reboot_timeout") == 300 for args in restarts),
            f"a guest gets another time than 5 minutes to come back: {restarts}")
    require(all(set(args) <= {"reboot_timeout", "msg"} for args in restarts), f"unreviewed restart options {restarts}")

    # The real setup module, on this machine, with the arguments of the role:
    # it only reads, and must return the kernel fact.
    reads = run.positions(module="ansible.builtin.setup", role=KERNEL_ROLE)
    require(len(reads) == 1, f"the kernel is read {len(reads)} times after the restart, not once")
    play = directory / "setup.yml"
    play.write_text(yaml.safe_dump([{
        "hosts": "localhost", "connection": "local", "gather_facts": False,
        "tasks": [{"ansible.builtin.setup": run.events[reads[0]]["args"]},
                  {"ansible.builtin.assert": {"that": [f"ansible_facts['kernel'] == '{platform.release()}'"]}}],
    }]), encoding="utf-8")
    result = subprocess.run(
        ["ansible-playbook", "-i", "localhost,", str(play)], cwd=directory, capture_output=True, text=True,
        timeout=120, check=False,
        env={**os.environ, "ANSIBLE_LOCAL_TEMP": str(directory / "local"), "ANSIBLE_NOCOLOR": "1",
             "ANSIBLE_REMOTE_TEMP": str(directory / "remote")})
    require(result.returncode == 0,
            f"the role's setup arguments do not read the running kernel: {(result.stdout + result.stderr)[-1500:]}")


CHECKS = (check_first_creation, check_running_zen, check_machine_in_use, check_driver,
          check_restart_without_effect, check_other_profiles, check_check_mode, check_real_modules)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="guest-profile-restart-") as name:
        directory = Path(name)
        build_roles(directory / "roles")
        (directory / "plugins").mkdir()
        (directory / "plugins/scene.py").write_text(ACTION_PLUGIN, encoding="utf-8")
        failures = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            for check, future in [(check, pool.submit(check, directory)) for check in CHECKS]:
                try:
                    future.result()
                except AssertionError as exc:
                    failures.append(f"{check.__name__}: {exc}")
    if failures:
        print("\n".join(failures))
        print(f"guest profile restart contract: FAIL ({len(failures)} of {len(CHECKS)} checks)")
        return 1
    print("guest profile restart contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
