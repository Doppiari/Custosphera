"""The fixture host the GPU lease start contracts share.

Not a contract and never run by itself: it holds no test.
"""
from __future__ import annotations

import getpass
import json
import sys
from pathlib import Path
from typing import Any

import yaml

import guest_contract as guest
from gpu_lease_validation_contract import LeaseBench
from guest_memory_bench import LOAD, LOCKED_FIRST, LOCKED_LAST, ROLE

REGISTRY_TOOL = guest.ROOT / "tools/vfio_registry.py"
LOCK_TOOL = guest.ROOT / "roles/guest/files/guest-lock.py"
HOLDER = "other-01"
IN_USE = f"are in use by running domain {HOLDER}"
ENTRY = "Offline reconfiguration requires a complete shut-off managed guest"
# What main.yml does with a choice before its locks (guest_order_contract.py holds the order).
PREFLIGHT = ("Refuse a GPU choice this operation cannot honour", LOAD,
             "Validate a running Machine that is asked for a GPU shape",
             "Refuse to change the GPU of a running Machine")
PLANNING = ("Build the host-local VFIO plan without side effects", "Publish the validated VFIO plan")
OTHER = {"with": "without", "without": "with"}

# In front of the bench's libvirt: the second Machine, a forced stop, no
# definition outside the two locks of a start, and one that succeeds and
# leaves another document (kept.xml) at the attempt named in `misdefines`.
VIRSH = r"""#!{python} -I
import json
import os
import sys
from pathlib import Path

here = Path(__file__).parent
args = sys.argv[1:]


def answer(text):
    with (here / "calls").open("a") as out:
        print(json.dumps(["domain", *args]), file=out)
    sys.stdout.write(text)
    sys.exit(0)


if args[0] == "list":
    running = ["{holder}"] if (here / "holder-runs").exists() else []
    answer("\n".join(["dev-01", "{holder}"] if "--all" in args else running) + "\n")
if args == ["dumpxml", "--inactive", "{holder}"]:
    answer((here / "holder.xml").read_text())
if args == ["dumpxml", "--inactive", "dev-01"] and (here / "second.xml").exists() and (here / "dumps").exists():
    answer((here / "second.xml").read_text())
if args[0] == "define" and not ((here / "gpu.lock").is_dir() and (here / "capacity.lock").is_dir()):
    sys.exit("error: defined outside the locks of a start")
if args[0] == "define" and (here / "misdefines").exists():
    left = int((here / "misdefines").read_text()) - 1
    (here / "misdefines").write_text(str(left))
    if left == 0:
        (here / "inactive.xml").write_bytes((here / "kept.xml").read_bytes())
        answer("Domain 'dev-01' defined\n")
if args[0] == "destroy":
    (here / "stopped").touch()
    answer("Domain 'dev-01' destroyed\n")
os.execv(here / "domain", [str(here / "domain"), *args])
"""

# The owner's publication lock uses mkdir directly, outside the Python lock tool.
MKDIR = r"""#!{python} -I
import json
import os
import sys
from pathlib import Path

here = Path(__file__).parent
with (here / "calls").open("a") as out:
    print(json.dumps(["mkdir", *sys.argv[1:]]), file=out)
assert sys.argv[1:] == [str(here / "dev-01.inventory.lock")]
os.mkdir(sys.argv[1])
"""


class ChoiceBench(LeaseBench):
    """One start of dev-01, whose receipt says 8192 MiB, which fits, unless a test says otherwise."""

    def setUp(self) -> None:
        super().setUp()
        virsh = self.root / "virsh"
        virsh.write_text(VIRSH.replace("{python}", sys.executable).replace("{holder}", HOLDER))
        virsh.chmod(0o700)
        self.variables.update(guest_virsh_bin=str(virsh), guest_operation="start")
        (self.root / "vfio-registry.yml").write_bytes((ROLE / "tasks/vfio-registry.yml").read_bytes())
        (self.root / "holder.xml").write_text(self.shape("with").replace("dev-01", HOLDER))
        self.lock = self.root / "machine.lock"
        self.plan["lock_path"] = str(self.lock)
        main = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
        names = [task["name"] for task in main]
        guest.write_yaml(self.root / "lifecycle.yml", [
            *(task for task in main if task["name"] in PREFLIGHT),
            *main[names.index(LOCKED_FIRST):names.index(LOCKED_LAST) + 1]])
        (self.root / "power-cycle.yml").write_bytes((ROLE / "tasks/power-cycle.yml").read_bytes())

    def disposable(self) -> None:
        self.lease_plan(lifecycle="disposable")
        # A start looks beside the disk for what the last boot left: nothing, here.
        (self.root / "disposable").mkdir(exist_ok=True)
        self.plan.update(lock_path=str(self.lock), owner=getpass.getuser(),
                         disk_path=str(self.root / "disposable/dev-01.qcow2"))
        (self.root / "disposable-leftover.yml").write_bytes((ROLE / "tasks/disposable-leftover.yml").read_bytes())
        mkdir = self.root / "mkdir"
        mkdir.write_text(MKDIR.replace("{python}", sys.executable))
        mkdir.chmod(0o700)
        self.variables.update(guest_identity_lock_root=str(self.root), guest_mkdir_bin=str(mkdir))

    def ask(self, choice: Any, defined: str | None, *, size: int = 8192, **options: Any) -> str:
        """A start asked for `choice` of a Machine defined in the `defined` shape; its failure, or nothing."""
        self.again()
        self.variables["guest_start_gpu"] = choice
        xml, held = self.shape(defined, size), self.lock.exists()
        options.setdefault("entry", [{"ansible.builtin.include_tasks": "lifecycle.yml"}])
        failure = self.start(size=size, managed=xml, inactive=xml, **options)
        self.assertEqual(self.lock.exists(), held, "the Machine's own lock is not as this operation found it")
        return failure

    def tools(self, tool: Any) -> list[list[str]]:
        return [call for call in self.calls if call[0] == "python" and call[1] == str(tool)]

    def each(self, cases: list[dict[str, Any]], defined: str | None, *, include: dict[str, Any] | None = None,
             **options: Any) -> list[tuple[str, list[list[str]]]]:
        """Several attempts in one playbook, each with its own variables: its failure, and what it called."""
        entry: list[dict[str, Any]] = []
        for number, variables in enumerate(cases):
            entry += [
                {"ansible.builtin.lineinfile": {"path": str(self.root / "calls"), "create": True,
                                                "line": json.dumps(["case", str(number)])}, "check_mode": False},
                {"vars": variables,
                 "block": [include or {"ansible.builtin.include_tasks": "lifecycle.yml"}],
                 "rescue": [{"ansible.builtin.copy": {"dest": str(self.root / f"failure-{number}"),
                                                      "content": "{{ ansible_failed_result.msg }}"},
                             "check_mode": False}]}]
        for old in self.root.glob("failure-*"):
            old.unlink()
        self.assertEqual(self.ask("", defined, entry=entry, **options), "", self.output)
        outcome: list[tuple[str, list[list[str]]]] = []
        for call in self.calls:
            if call[0] == "case":
                failure = self.root / f"failure-{call[1]}"
                outcome.append((failure.read_text() if failure.exists() else "", []))
            else:
                outcome[-1][1].append(call)
        self.assertEqual(len(outcome), len(cases))
        return outcome

    def now(self, shape: str | None, size: int = 8192) -> None:
        """Libvirt and the managed file both hold the reviewed render of this shape."""
        for name in ("inactive.xml", "managed.xml"):
            self.assertEqual((self.root / name).read_text(), self.shape(shape, size), name)

    def kept(self, shape: str | None, size: int = 8192) -> None:
        """Nothing persistent changed and nothing was launched."""
        self.untouched()
        self.now(shape, size)

    def locks(self, calls: list[list[str]], verb: str) -> list[str]:
        """The locks these calls checked or acquired."""
        return [Path(call[-1]).name for call in calls if call[:3] == ["python", str(LOCK_TOOL), verb]
                or (verb == "acquire" and call[0] == "mkdir")]
