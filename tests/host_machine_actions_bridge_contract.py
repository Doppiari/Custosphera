#!/usr/bin/env python3
"""Behavioural contract for the typed machine-operation bridge.

The shell never reconstructs lifecycle rules; it shows what the bridge
answers. So the bridge's own evaluator is what must be right, and it must
agree with what the backend will actually enforce:

  * a managed domain whose spec is unavailable is not an external domain,
    and is never offered direct lifecycle (operations.py refuses it anyway);
  * an unreadable domain is neither managed nor external;
  * only shut-off (or crashed) machines are offered Start -- paused and
    unknown states are named, not treated as startable by elimination;
  * the SSH preflight answers exactly as the real `hyperlabctl open ssh`
    runtime-inventory validator does;
  * connection transports report their own mode, so the shell can track them
    apart from serialized lifecycle operations;
  * a capability answer carries tri-state managed/vfio facts;
  * a Machine whose definition leases the GPU is offered a start with it and
    a start without it (ADR 0019): the start with it only while no other
    Machine holds the GPU and the ladder still reaches this Machine's GPU
    profile, and a Machine without the lease costs no extra reading.

The real bridge module is loaded under a non-main name with its CLI calls
replaced by inert fixtures. Nothing here runs hyperlabctl, virsh or a
terminal, and nothing is written outside a temporary directory.
"""

from __future__ import annotations

import ast
import contextlib
import importlib.util
import io
import json
import os
import re
import signal
import stat
import sys
import tarfile
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "roles/host_desktop_common/files/privatestack-machine-actions.py"

sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))

from hyperlabctl.commands import open as open_command  # noqa: E402
from hyperlabctl.commands import diagnostics as collector  # noqa: E402
from hyperlabctl.commands import trust as trust_command  # noqa: E402
from hyperlabctl.errors import Unavailable  # noqa: E402
from hyperlabctl.registry import resolve as registry_resolve  # noqa: E402

FAILURES: list[str] = []

PRODUCT = json.loads((ROOT / "tools/product.yml").read_text(encoding="utf-8"))["name"]
# Words of the implementation, not of the person at the Machine pane. "spec"
# counts as a whole word: "inspect" is plain English.
JARGON = re.compile(r"vfio|managed|\bspecs?\b|transport", re.IGNORECASE)


def check(condition: bool, message: str) -> None:
    if not condition:
        FAILURES.append(message)


def load_bridge():
    spec = importlib.util.spec_from_file_location("hyperlab_machine_bridge", BRIDGE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def outcome(bridge, verb, machine, spec_row):
    try:
        return bridge.choose_action(verb, machine["name"], machine, spec_row)
    except bridge.Refused as exc:
        return "refused: " + str(exc)


SPEC_WINDOWS = {
    "path": "specs/win11.yml",
    "spec": {"name": "win", "looking_glass": True},
    "image": {"os_family": "windows"},
}


def choose_action_cases(bridge) -> None:
    running_managed = {"name": "win", "state": "running", "managed": True, "vfio": True}
    running_external = {"name": "ext", "state": "running", "managed": False, "vfio": False}

    # The finding this contract exists for: managed metadata without a spec.
    for verb in ("start", "shutdown", "reboot", "ssh", "looking-glass", "force-stop"):
        machine = dict(running_managed, state="shut off" if verb == "start" else "running")
        result = outcome(bridge, verb, machine, None)
        check(result.startswith("refused"),
              "managed domain without a spec was offered %s: %s" % (verb, result))
        check("vm.stop" not in result and "vm.start" not in result,
              "managed domain without a spec fell back to direct lifecycle for %s" % verb)

    # An unreadable domain is neither managed nor external.
    unreadable = {"name": "gone", "state": "unknown", "managed": None, "vfio": None}
    check(outcome(bridge, "start", unreadable, None).startswith("refused"),
          "an unknown-state machine was offered Start")
    unreadable_running = dict(unreadable, state="running")
    check(outcome(bridge, "shutdown", unreadable_running, None).startswith("refused"),
          "a machine with unreadable managed status was offered Shutdown")

    # Metadata and spec disagreeing is refused, not resolved by guessing.
    check(outcome(bridge, "shutdown", running_external, SPEC_WINDOWS).startswith("refused"),
          "an external domain with a same-named spec was offered lifecycle")

    # Only shut-off / crashed machines start.
    for state, startable in (("shut off", True), ("crashed", True), ("paused", False),
                             ("in shutdown", False), ("pmsuspended", False),
                             ("unknown", False), ("", False), ("running", False)):
        machine = {"name": "ext", "state": state, "managed": False, "vfio": False}
        result = outcome(bridge, "start", machine, None)
        check((result == "vm.start") == startable,
              "start eligibility for state %r was %s" % (state, result))

    # Verifying provisioning is offered only to a running product Machine
    # with its own generated spec; anything else is refused, never guessed.
    product = {"name": "dev-01", "state": "running", "managed": True, "vfio": False,
               "product_managed": True}
    generated = {"path": "vm-specs/.generated/dev-01.yml", "spec": {"name": "dev-01"}}
    check(outcome(bridge, "verify-existing", product, generated) == "machine.verify-existing",
          "a running product Machine was not offered Verify provisioning")
    for label, machine, spec_row in (
            ("shut off", dict(product, state="shut off"), generated),
            ("not a product Machine", dict(product, product_managed=False), generated),
            ("unreadable product status", dict(product, product_managed=None), generated),
            ("external", dict(product, managed=False), None),
            ("checked-in spec", product, dict(generated, path="vm-specs/dev-01.yml")),
            ("another Machine's spec", product, dict(generated, path="vm-specs/.generated/dev-02.yml"))):
        check(outcome(bridge, "verify-existing", machine, spec_row).startswith("refused"),
              "Verify provisioning was offered to a Machine that is %s" % label)
        # Closing access reaches the same guest: the same Machines only.
        check(outcome(bridge, "close-access", machine, spec_row).startswith("refused"),
              "Close access was offered to a Machine that is %s" % label)
    check(outcome(bridge, "close-access", product, generated) == "machine.close-access",
          "a running product Machine was not offered Close access")
    check("close-access" in bridge.DESTRUCTIVE_VERBS and bridge.detached("machine.close-access"),
          "Close access is not confirmed first or not run as a durable operation")

    # Valid paths still resolve to the reviewed actions.
    check(outcome(bridge, "shutdown", running_external, None) == "vm.stop",
          "an external running domain lost direct shutdown")
    check(outcome(bridge, "shutdown", running_managed, SPEC_WINDOWS) == "vm.managed-shutdown",
          "a managed running domain lost managed shutdown")
    # Force stop is for every running Machine the platform manages. The
    # graphics card decides nothing here: the stop behind it is the same.
    for label, card in (("with the card", True), ("without the card", False),
                        ("whose card could not be read", None)):
        check(outcome(bridge, "force-stop", dict(running_managed, vfio=card),
                      SPEC_WINDOWS) == "vm.force-stop",
              "a running Machine %s lost force stop" % label)
    for label, machine, spec_row in (
            ("off", dict(running_managed, vfio=False, state="shut off"), SPEC_WINDOWS),
            ("paused", dict(running_managed, vfio=False, state="paused"), SPEC_WINDOWS),
            ("in an unknown state", dict(running_managed, state="unknown"), SPEC_WINDOWS),
            ("external", running_external, None),
            ("external, with the card", dict(running_external, vfio=True), None),
            ("external under the name of a definition", dict(running_external, name="win"),
             SPEC_WINDOWS),
            ("ours without its definition", dict(running_managed, vfio=False), None),
            ("of unreadable identity", dict(running_managed, managed=None), SPEC_WINDOWS)):
        check(outcome(bridge, "force-stop", machine, spec_row).startswith("refused"),
              "force stop was offered to a Machine that is %s" % label)
    check(outcome(bridge, "looking-glass", running_managed, SPEC_WINDOWS) == "vm.looking-glass",
          "an approved Windows VFIO guest lost Looking Glass")
    linux = dict(SPEC_WINDOWS, image={"os_family": "linux"},
                 spec={"name": "win", "looking_glass": True})
    check(outcome(bridge, "looking-glass", running_managed, linux).startswith("refused"),
          "an unapproved Linux Looking Glass transport was offered")
    check(outcome(bridge, "console", running_external, None) == "vm.console",
          "console lost for a running domain")

    # Restarting the capture (ADR 0045): a running managed Linux Looking Glass
    # guest only; never Windows, never without VFIO, never a stopped guest.
    linux_lg = dict(SPEC_WINDOWS, image={"os_family": "linux"},
                    spec={"name": "win", "looking_glass": True,
                          "looking_glass_mode": "linux-experimental"})
    check(outcome(bridge, "restart-capture", running_managed, linux_lg) == "vm.looking-glass-restart",
          "a Linux Looking Glass guest cannot restart its capture")
    for label, machine, spec_row in (
        ("Windows", running_managed, SPEC_WINDOWS),
        ("no VFIO", dict(running_managed, vfio=False), linux_lg),
        ("stopped", dict(running_managed, state="shut off"), linux_lg),
        ("external", running_external, None),
        ("no spec", running_managed, None),
        ("Looking Glass off", running_managed,
         dict(linux_lg, spec={"name": "win", "looking_glass": False,
                              "looking_glass_mode": "linux-experimental"})),
    ):
        check(outcome(bridge, "restart-capture", machine, spec_row).startswith("refused"),
              "a capture restart was offered to a %s guest" % label)
    check("restart-capture" not in bridge.DESTRUCTIVE_VERBS
          and "restart-capture" not in bridge.CONNECTION_VERBS,
          "restarting the capture is not a plain foreground operation")
    check(outcome(bridge, "reboot", running_external, None).startswith("refused"),
          "guest reboot was offered to an external domain")


def refusal_sentences() -> list[tuple[int, str]]:
    """Every sentence the bridge can refuse with, read from its source.

    The literal parts of each `Refused(...)` are taken as written; a name
    stands for the module constant it is bound to, a call to a function of
    the bridge for the sentences that function returns, and the SSH
    preflight for the sentences it returns.
    """
    tree = ast.parse(BRIDGE.read_text(encoding="utf-8"))
    constants = {
        target.id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
        for target in node.targets if isinstance(target, ast.Name)
    }
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    found: list[tuple[int, str]] = []

    def said(expression: ast.AST, line: int, inside: tuple[str, ...] = ()) -> None:
        for part in ast.walk(expression):
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                found.append((line, part.value))
            elif isinstance(part, ast.Name) and part.id in constants:
                found.append((line, constants[part.id]))
            elif (isinstance(part, ast.Call) and isinstance(part.func, ast.Name)
                  and part.func.id in functions and part.func.id not in inside):
                for answer in ast.walk(functions[part.func.id]):
                    if isinstance(answer, ast.Return) and answer.value is not None:
                        said(answer.value, answer.lineno, (*inside, part.func.id))

    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "Refused"):
            for argument in node.args:
                said(argument, node.lineno)
        elif isinstance(node, ast.FunctionDef) and node.name == "runtime_ssh_problem":
            found.extend(
                (part.lineno, part.value.value) for part in ast.walk(node)
                if isinstance(part, ast.Return) and isinstance(part.value, ast.Constant)
                and isinstance(part.value.value, str))
    return found


def plain_refusal_cases(bridge) -> None:
    """A refusal is read by the person at the pane: plain words, and one
    sentence for one cause wherever it is met."""
    sentences = refusal_sentences()
    check(len(sentences) > 60, "the bridge's refusals could not be read from its source")
    for line, sentence in sentences:
        check(not JARGON.search(sentence),
              "a refusal is written for programmers (line %d): %s" % (line, sentence))

    # The product is named as the shared input names it.
    not_ours = "%s does not manage this Machine" % PRODUCT
    start_first = "Start the Machine first"
    not_running = "The Machine is not running"
    no_fast_screen = "This Machine has no fast screen: use the console"
    named = [sentence for _, sentence in sentences if "does not manage" in sentence]
    check(named and set(named) == {not_ours},
          "the refusal for a Machine that is not ours does not name the product: %r" % named)

    ours = {"name": "win", "state": "running", "managed": True, "vfio": True}
    plain = dict(ours, vfio=False)
    external = {"name": "ext", "state": "running", "managed": False, "vfio": False}
    linux = dict(SPEC_WINDOWS, image={"os_family": "linux"},
                 spec={"name": "win", "looking_glass": True,
                       "looking_glass_mode": "linux-experimental"})
    product = dict(plain, name="dev-01", product_managed=True)
    generated = {"path": "vm-specs/.generated/dev-01.yml", "spec": {"name": "dev-01"}}

    def refusal(verb, machine, spec_row):
        result = outcome(bridge, verb, machine, spec_row)
        return result.removeprefix("refused: ") if result.startswith("refused: ") else None

    # Not ours comes first: an off Machine the platform does not manage is
    # never told to start, only to be refused again once it runs.
    for verb in ("reboot", "ssh", "looking-glass", "restart-capture", "force-stop"):
        for state in ("running", "shut off"):
            said = refusal(verb, dict(external, state=state), None)
            check(said == not_ours,
                  "%s on a %s Machine that is not ours says %r" % (verb, state, said))
    for verb, machine, spec_row in (
            ("console", dict(external, state="shut off"), None),
            ("console", dict(ours, state="shut off"), SPEC_WINDOWS),
            ("ssh", dict(plain, state="shut off"), SPEC_WINDOWS),
            ("looking-glass", dict(ours, state="shut off"), SPEC_WINDOWS),
            ("verify-existing", dict(product, state="shut off"), generated),
            ("close-access", dict(product, state="shut off"), generated)):
        said = refusal(verb, machine, spec_row)
        check(said == start_first, "%s on a Machine that is off says %r" % (verb, said))
    for verb, machine, spec_row in (
            ("shutdown", dict(external, state="shut off"), None),
            ("shutdown", dict(ours, state="shut off"), SPEC_WINDOWS),
            ("reboot", dict(ours, state="shut off"), SPEC_WINDOWS),
            ("restart-capture", dict(ours, state="shut off"), linux),
            ("force-stop", dict(plain, state="shut off"), SPEC_WINDOWS)):
        said = refusal(verb, machine, spec_row)
        check(said == not_running,
              "%s on a Machine that is off says %r" % (verb, said))
    for verb, spec_row in (("looking-glass", SPEC_WINDOWS), ("restart-capture", linux)):
        for state in ("running", "shut off"):
            said = refusal(verb, dict(plain, state=state), spec_row)
            check(said == no_fast_screen,
                  "%s on a %s Machine without the card says %r" % (verb, state, said))

    # "Start the Machine first" is an instruction, so it is given only where
    # Start is offered. A Machine that is paused (an emergency stop leaves it
    # so), going down, suspended or unread is not running, and is not told to
    # do what its own Start row refuses.
    needs_running = ("console", "ssh", "looking-glass", "verify-existing", "close-access")
    states = ("shut off", "crashed", "paused", "in shutdown", "pmsuspended", "idle",
              "unknown", "")
    told = 0
    for state in states:
        for machine, spec_row in ((dict(ours, state=state), SPEC_WINDOWS),
                                  (dict(plain, state=state), SPEC_WINDOWS),
                                  (dict(external, state=state), None),
                                  (dict(product, state=state), generated)):
            startable = refusal("start", machine, spec_row) is None
            check(startable == (state in ("shut off", "crashed")),
                  "the fixture for a %r Machine is not what Start decides" % state)
            for verb in bridge.VERBS:
                if verb in ("diagnostics", "start"):
                    continue
                said = refusal(verb, machine, spec_row)
                told += said == start_first
                check(startable or said != start_first,
                      "%s on a Machine that is %r says %r, and Start is refused"
                      % (verb, state, said))
                check(said != start_first or verb in needs_running,
                      "%s on a Machine that is %r says %r" % (verb, state, said))
    check(told >= 12, "no Machine that is off was told to start: the check is empty")
    for state in ("paused", "in shutdown", "pmsuspended", "unknown"):
        for verb, machine, spec_row in (
                ("console", dict(external, state=state), None),
                ("console", dict(ours, state=state), SPEC_WINDOWS),
                ("ssh", dict(plain, state=state), SPEC_WINDOWS),
                ("looking-glass", dict(ours, state=state), SPEC_WINDOWS),
                ("verify-existing", dict(product, state=state), generated),
                ("close-access", dict(product, state=state), generated)):
            said = refusal(verb, machine, spec_row)
            check(said == not_running,
                  "%s on a Machine that is %s says %r" % (verb, state, said))
    for verb, machine, spec_row in (
            ("console", dict(ours, state="crashed"), SPEC_WINDOWS),
            ("ssh", dict(plain, state="crashed"), SPEC_WINDOWS),
            ("verify-existing", dict(product, state="crashed"), generated)):
        said = refusal(verb, machine, spec_row)
        check(said == start_first, "%s on a Machine that crashed says %r" % (verb, said))

    # Every reason a pane can show for these Machines, as the bridge gives it.
    for machine, spec_row in ((ours, SPEC_WINDOWS), (plain, SPEC_WINDOWS), (ours, linux),
                              (ours, None), (external, None), (dict(external, name="win"),
                                                               SPEC_WINDOWS),
                              (dict(ours, managed=None), SPEC_WINDOWS), (product, generated),
                              (dict(product, product_managed=False), generated),
                              (dict(ours, state="shut off"), SPEC_WINDOWS),
                              (dict(ours, state="paused"), SPEC_WINDOWS),
                              (ours, dict(SPEC_WINDOWS, spec={"name": "win"})),
                              (ours, dict(SPEC_WINDOWS, image=None))):
        for verb in bridge.VERBS:
            if verb == "diagnostics":
                continue
            said = refusal(verb, machine, spec_row)
            check(said is None or (said and not JARGON.search(said)),
                  "%s on %r is refused in the words of the code: %r" % (verb, machine, said))


def ssh_parity_cases(bridge) -> None:
    """The bridge and the real open path must agree on every file state."""
    with tempfile.TemporaryDirectory(prefix="hyperlab-ssh-") as runtime:
        previous = os.environ.get("XDG_RUNTIME_DIR")
        os.environ["XDG_RUNTIME_DIR"] = runtime
        os.chmod(runtime, 0o700)
        try:
            inventory = Path(runtime) / "guest.ini"
            real = Path(runtime) / "real.ini"

            def open_path_accepts() -> bool:
                try:
                    open_command._validate_runtime_inventory(
                        open_command._runtime_inventory_path("guest"), "guest"
                    )
                    return True
                except Unavailable:
                    return False

            # Missing: the open path publishes it, so the bridge must not
            # block it preemptively.
            check(bridge.runtime_ssh_problem("guest") is None,
                  "a missing runtime inventory blocked SSH that the open path would publish")

            inventory.write_text("[guest]\n")
            os.chmod(inventory, 0o600)
            check(open_path_accepts(), "fixture: open path refused a valid inventory")
            check(bridge.runtime_ssh_problem("guest") is None,
                  "a valid runtime inventory was refused by the bridge")

            os.chmod(inventory, 0o644)
            check(not open_path_accepts(), "fixture: open path accepted mode 0644")
            check(bridge.runtime_ssh_problem("guest") is not None,
                  "a world-readable runtime inventory was offered")

            inventory.unlink()
            real.write_text("[guest]\n")
            os.chmod(real, 0o600)
            inventory.symlink_to(real)
            check(not open_path_accepts(), "fixture: open path accepted a symlink")
            check(bridge.runtime_ssh_problem("guest") is not None,
                  "a symlinked runtime inventory was offered")

            inventory.unlink()
            inventory.mkdir()
            check(bridge.runtime_ssh_problem("guest") is not None,
                  "a directory in place of the runtime inventory was offered")
        finally:
            if previous is None:
                os.environ.pop("XDG_RUNTIME_DIR", None)
            else:
                os.environ["XDG_RUNTIME_DIR"] = previous


def capability_cases(bridge) -> None:
    """The real capabilities() answer, with inert inventory fixtures."""
    live_rows = [
        {"name": "win", "state": "running", "managed": True, "vfio": True},
        {"name": "srv", "state": "running", "managed": True, "vfio": False},
        {"name": "ext", "state": "running", "managed": False, "vfio": False},
        {"name": "orphan", "state": "running", "managed": True, "vfio": True},
        {"name": "gone", "state": "unknown", "managed": None, "vfio": None},
    ]
    spec_rows = [dict(SPEC_WINDOWS, spec={"name": "win", "looking_glass": True}),
                 {"path": "specs/srv.yml", "spec": {"name": "srv"},
                  "image": {"os_family": "linux"}}]

    def fake_cli_json(*args):
        if args[:2] == ("vm", "list"):
            return live_rows
        if args[:2] == ("compose", "list"):
            return spec_rows
        if args[:2] == ("actions", "--resolve"):
            return ["/usr/local/bin/hyperlabctl", "noop"]
        raise AssertionError("unexpected hyperlabctl call %r" % (args,))

    bridge.cli_json = fake_cli_json

    with tempfile.TemporaryDirectory(prefix="hyperlab-ssh-") as runtime:
        previous = os.environ.get("XDG_RUNTIME_DIR")
        os.environ["XDG_RUNTIME_DIR"] = runtime
        os.chmod(runtime, 0o700)
        try:
            answer = bridge.capabilities("win")
            check(answer["phase"] == "capabilities", "capabilities lost its phase")
            check(answer["machine"]["name"] == "win",
                  "capabilities did not name the machine it answered for")
            check(answer["machine"]["managed"] is True and answer["machine"]["spec"] is True,
                  "managed facts not reported for a managed machine")
            for verb in bridge.VERBS:
                entry = answer["verbs"].get(verb)
                check(isinstance(entry, dict)
                      and isinstance(entry.get("available"), bool)
                      and isinstance(entry.get("reason"), str),
                      "malformed capability entry for %s" % verb)
            check(answer["verbs"]["shutdown"]["available"] is True,
                  "managed shutdown not offered for a running managed machine")
            check(answer["verbs"]["start"]["available"] is False,
                  "start offered for a running machine")

            # Force stop is answered for the Machine, not for its card.
            for name, offered in (("win", True), ("srv", True), ("ext", False)):
                entry = bridge.capabilities(name)["verbs"]["force-stop"]
                check(entry["available"] is offered
                      and entry["action_id"] == ("vm.force-stop" if offered else None)
                      and entry["destructive"] is True,
                      "the capability answer for force stop on %s is %r" % (name, entry))
            for name in ("win", "srv", "ext", "orphan", "gone"):
                for verb, entry in bridge.capabilities(name)["verbs"].items():
                    check(not JARGON.search(entry["reason"]),
                          "%s on %s is refused in the words of the code: %s"
                          % (verb, name, entry["reason"]))

            orphan = bridge.capabilities("orphan")
            for verb in ("shutdown", "reboot", "force-stop", "ssh", "looking-glass"):
                check(orphan["verbs"][verb]["available"] is False,
                      "managed machine without spec offered %s" % verb)
                check(orphan["verbs"][verb]["action_id"] is None,
                      "managed machine without spec resolved an action for %s" % verb)

            gone = bridge.capabilities("gone")
            check(gone["machine"]["managed"] is None and gone["machine"]["vfio"] is None,
                  "unreadable managed/vfio facts were reported as known")
            check(not any(entry["available"] for entry in gone["verbs"].values()),
                  "an unreadable machine was offered an operation")
        finally:
            if previous is None:
                os.environ.pop("XDG_RUNTIME_DIR", None)
            else:
                os.environ["XDG_RUNTIME_DIR"] = previous


GPU_LEVELS = {"clean": 3, "dev": 2, "dirty": 1, "lab": 0}
NO_LEASE = "This Machine has no GPU lease"
HOLDER_UNREAD = "Who holds the GPU could not be read"
TRUST_UNKNOWN = "The GPU trust state is unknown"
PROFILE_UNREAD = "The GPU profile of this Machine could not be read"


def trust_answer(section) -> tuple[int, str]:
    """What the real `hyperlabctl --json trust` exits with and prints for one
    trust section, so the bridge is held to the command's own answer."""
    built = {"trust": section, "problems": []}
    printed = io.StringIO()
    with patch.object(trust_command.doc, "build", return_value=built), \
            contextlib.redirect_stdout(printed):
        code = trust_command.TrustCommand().run(SimpleNamespace(json=True, color=False), None)
    return code, printed.getvalue()


def ladder_at(level: str | None) -> tuple[int, str]:
    """The trust answer of a boot whose GPU was last used at `level`."""
    return trust_answer({"level": None if level is None else GPU_LEVELS[level], "name": level,
                         "claimed": level is not None, "ladder": dict(GPU_LEVELS),
                         "ladder_state": "recorded"})


def gpu_start_cases() -> None:
    """The two starts that choose the GPU (ADR 0019), through the real
    `cli_json` and the real registry: only the `hyperlabctl` process is a
    fixture, answering each argv as the command would."""
    bridge = load_bridge()
    name = "arch-dev-vfio"
    path = "vm-specs/arch-dev-vfio.yml"
    machine = {"name": name, "state": "shut off", "managed": True, "vfio": True,
               "device_profile": "vfio", "gpu_lease": "with"}
    leased = {"path": path, "image": {"os_family": "linux"},
              "spec": {"name": name, "device_profile": "vfio", "network_profile": "dev",
                       "gpu_lease": "optional"}}
    host = {"others": [], "machine": machine, "spec": leased, "trust": ladder_at(None),
            "second_list": None}
    calls: list[tuple[str, ...]] = []
    launched: list[list[str]] = []

    class Done:
        def __init__(self, returncode, stdout, stderr=""):
            self.returncode, self.stdout, self.stderr = returncode, stdout, stderr

    def hyperlabctl(argv, **kwargs):
        check(argv[:2] == [bridge.HYPERLABCTL, "--json"] and kwargs.get("check") is False
              and isinstance(kwargs.get("timeout"), int),
              "the bridge ran something else than a bounded hyperlabctl --json: %r" % (argv,))
        args = tuple(argv[2:])
        calls.append(args)
        if args == ("vm", "list"):
            if calls.count(args) > 1 and host["second_list"] is not None:
                answer = host["second_list"]
                if isinstance(answer, BaseException):
                    raise answer
                return answer
            return Done(0, json.dumps([host["machine"], *host["others"]]))
        if args == ("compose", "list"):
            return Done(0, json.dumps([host["spec"]] if host["spec"] else []))
        if args == ("trust",):
            if isinstance(host["trust"], BaseException):
                raise host["trust"]
            return Done(*host["trust"])
        if args[:2] == ("actions", "--resolve"):
            options = dict(zip(args[3::2], args[4::2]))
            return Done(0, json.dumps(registry_resolve(
                args[2], repo_root=ROOT, spec=options.get("--spec"),
                domain=options.get("--domain"))))
        raise AssertionError("unexpected hyperlabctl call %r" % (args,))

    def answer(**changes):
        """The capability answer for the Machine on a host changed this way."""
        saved = dict(host)
        host.update(changes)
        calls.clear()
        try:
            return bridge.capabilities(name)
        finally:
            host.update(saved)

    def readings() -> tuple[int, int]:
        return calls.count(("vm", "list")), calls.count(("trust",))

    def run(verb, **changes):
        """The bridge's own entry point for one verb, up to the launcher."""
        saved = dict(host)
        host.update(changes)
        calls.clear()
        launched.clear()
        try:
            with patch.object(sys, "argv", [str(BRIDGE), verb, name]):
                bridge.main()
            return "launched"
        except bridge.Refused as exc:
            return "refused: " + str(exc)
        finally:
            host.update(saved)

    def other(**facts):
        return {"name": "win", "state": "running", "managed": True, "vfio": True, **facts}

    with patch.object(bridge.subprocess, "run", hyperlabctl), \
            patch.object(bridge.os, "execv", lambda program, argv: launched.append(list(argv))), \
            patch.object(bridge, "runtime_ssh_problem", return_value=None):
        # Contract 1: shut off, leased, nobody holds the GPU, the profile reachable.
        free = answer()
        with_gpu, without_gpu = free["verbs"].get("start-gpu"), free["verbs"].get("start-no-gpu")
        check(isinstance(with_gpu, dict) and isinstance(without_gpu, dict),
              "the capability answer has no start with the GPU or no start without it")
        if not isinstance(with_gpu, dict) or not isinstance(without_gpu, dict):
            return
        check(with_gpu == {"available": True, "reason": "", "action_id": "vm.managed-start-gpu",
                           "destructive": False},
              "a shut-off leased Machine with a free GPU is not offered the start with it: %r"
              % (with_gpu,))
        check(without_gpu == {"available": True, "reason": "",
                              "action_id": "vm.managed-start-no-gpu", "destructive": False},
              "a shut-off leased Machine is not offered the start without the GPU: %r"
              % (without_gpu,))
        check(free["machine"].get("gpu_lease") is True,
              "the capability answer does not say that the Machine leases the GPU")
        check(free["verbs"]["start"]["action_id"] == "vm.managed-start"
              and free["verbs"]["start"]["available"] is True,
              "the plain start of a leased Machine no longer starts the defined shape")
        check(readings() == (2, 1),
              "a leased Machine cost other readings than its rows and the ladder, once: %r"
              % (calls,))
        resolved = [call[2] for call in calls if call[:2] == ("actions", "--resolve")]
        check(resolved[:3] == ["vm.managed-start", "vm.managed-start-gpu",
                               "vm.managed-start-no-gpu"]
              and all(("--spec", path) == call[3:5] for call in calls
                      if call[:2] == ("actions", "--resolve") and "start" in call[2]),
              "the starts were not resolved for the Machine's own definition: %r" % (calls,))
        check({"start-gpu", "start-no-gpu"} <= set(bridge.VERBS)
              and not {"start-gpu", "start-no-gpu"} & set(bridge.DESTRUCTIVE_VERBS)
              and not {"start-gpu", "start-no-gpu"} & set(bridge.CONNECTION_VERBS)
              and bridge.detached("vm.managed-start-gpu")
              and bridge.detached("vm.managed-start-no-gpu"),
              "the two starts are not plain durable operations")

        # What does not hold the GPU, and a ladder that still reaches the profile.
        for label, changes in (
                ("another Machine defined with the GPU and shut off",
                 {"others": [other(state="shut off")]}),
                ("another Machine that crashed without the GPU",
                 {"others": [other(state="crashed", vfio=False)]}),
                ("another Machine running without the GPU", {"others": [other(vfio=False)]}),
                ("a domain that is not ours running without the GPU",
                 {"others": [other(managed=False, vfio=False)]}),
                ("the GPU last used at its own level", {"trust": ladder_at("dev")}),
                ("the GPU last used at a cleaner level", {"trust": ladder_at("clean")}),
                ("an explicit GPU profile below its network, last used there",
                 {"trust": ladder_at("dirty"),
                  "spec": {**leased, "spec": {**leased["spec"],
                                              "gpu_handoff_profile": "dirty"}}})):
            entry = answer(**changes)["verbs"]["start-gpu"]
            check(entry["available"] is True and entry["action_id"] == "vm.managed-start-gpu",
                  "the start with the GPU was refused with %s: %r" % (label, entry))

        # Contract 2: each refusal of the start with the GPU, by its reason,
        # and the start without it still offered.
        unreadable = {"name": "gone", "state": "unknown", "managed": None, "vfio": None}
        outside = trust_answer({"ladder_state": "outside-policy", "outside_policy": ["win"],
                                "ladder": dict(GPU_LEVELS)})
        unverified = trust_answer({"ladder_state": "unverified", "unverified": ["win"],
                                   "ladder": dict(GPU_LEVELS)})
        free_rows = json.loads(ladder_at(None)[1])
        used_rows = json.loads(ladder_at("dirty")[1])

        def rows(document, change):
            changed = json.loads(json.dumps(document))
            change(changed)
            return 0, json.dumps(changed)

        check(trust_answer(None)[0] == 1 and outside[0] == 1 and unverified[0] == 1
              and json.loads(outside[1]).get("known") is False and ladder_at(None)[0] == 0,
              "fixture: the trust command no longer answers an unknown state with exit 1")
        refused = (
            ("another running Machine holds the GPU", {"others": [other()]},
             "The GPU is in use by win"),
            ("a domain that is not ours holds the GPU", {"others": [other(managed=False)]},
             "The GPU is in use by win"),
            ("a paused Machine holds the GPU", {"others": [other(state="paused")]},
             "The GPU is in use by win"),
            ("a Machine going down holds the GPU", {"others": [other(state="in shutdown")]},
             "The GPU is in use by win"),
            # Only shut off is known to hold nothing: a crashed domain may
            # still have the devices it was started with.
            ("a crashed Machine holds the GPU", {"others": [other(state="crashed")]},
             "The GPU is in use by win"),
            ("a crashed Machine does not say whether it holds the GPU",
             {"others": [other(state="crashed", vfio=None)]}, HOLDER_UNREAD),
            ("a holder is listed beside a row that could not be read",
             {"others": [unreadable, other()]}, "The GPU is in use by win"),
            ("a running row does not say whether it holds the GPU",
             {"others": [other(vfio=None)]}, HOLDER_UNREAD),
            ("a running row says it in another type", {"others": [other(vfio="no")]},
             HOLDER_UNREAD),
            ("a domain could not be read", {"others": [unreadable]}, HOLDER_UNREAD),
            ("a row is not a row", {"others": ["win"]}, HOLDER_UNREAD),
            ("a holder has no name", {"others": [other(name=None)]}, HOLDER_UNREAD),
            ("the second reading of the rows is not a list",
             {"second_list": Done(0, json.dumps({"rows": []}))}, HOLDER_UNREAD),
            ("the second reading of the rows failed",
             {"second_list": Done(1, "", "error: failed to connect to the hypervisor")},
             HOLDER_UNREAD),
            ("the second reading of the rows timed out",
             {"second_list": bridge.subprocess.TimeoutExpired(["hyperlabctl"], 15)},
             HOLDER_UNREAD),
            ("the trust state could not be read", {"trust": trust_answer(None)}, TRUST_UNKNOWN),
            ("a domain outside the policy holds a device", {"trust": outside}, TRUST_UNKNOWN),
            ("the holders could not be verified", {"trust": unverified}, TRUST_UNKNOWN),
            ("the trust command failed", {"trust": (2, "", )}, TRUST_UNKNOWN),
            ("the trust command timed out",
             {"trust": bridge.subprocess.TimeoutExpired(["hyperlabctl"], 15)}, TRUST_UNKNOWN),
            ("the trust command could not run", {"trust": OSError("not executable")},
             TRUST_UNKNOWN),
            ("the trust answer is not JSON", {"trust": (0, "GPU unclaimed this boot")},
             TRUST_UNKNOWN),
            ("the trust answer is a list", {"trust": (0, "[]")}, TRUST_UNKNOWN),
            ("the trust answer has no ladder", {"trust": (0, json.dumps({"claimed": False}))},
             TRUST_UNKNOWN),
            ("the trust answer has an empty ladder",
             {"trust": (0, json.dumps({"claimed": False, "level": None, "ladder": []}))},
             TRUST_UNKNOWN),
            ("an unknown answer left with exit 0", {"trust": (0, trust_answer(None)[1])},
             TRUST_UNKNOWN),
            ("a ladder said to be unknown",
             {"trust": rows(free_rows, lambda doc: doc.update(known=False))}, TRUST_UNKNOWN),
            ("a level that says reachable in another type",
             {"trust": rows(free_rows, lambda doc: doc["ladder"][1].update(reachable="yes"))},
             TRUST_UNKNOWN),
            ("a level without a name",
             {"trust": rows(free_rows, lambda doc: doc["ladder"][0].pop("name"))},
             TRUST_UNKNOWN),
            ("the profile listed twice",
             {"trust": rows(free_rows, lambda doc: doc["ladder"].append(doc["ladder"][1]))},
             TRUST_UNKNOWN),
            ("an unreachable profile and no level in use",
             {"trust": rows(used_rows, lambda doc: doc["ladder"][2].update(current=False))},
             TRUST_UNKNOWN),
            ("an unreachable profile and two levels in use",
             {"trust": rows(used_rows, lambda doc: doc["ladder"][3].update(current=True))},
             TRUST_UNKNOWN),
            ("the GPU last used at a dirtier level", {"trust": ladder_at("dirty")},
             "The GPU was used at dirty in this boot; dev needs a host restart"),
            ("the GPU last used at the lowest level", {"trust": ladder_at("lab")},
             "The GPU was used at lab in this boot; dev needs a host restart"),
            ("a network the ladder does not rank and no GPU profile",
             {"spec": {**leased, "spec": {**leased["spec"], "network_profile": "services"}}},
             PROFILE_UNREAD),
            ("no network and no GPU profile",
             {"spec": {**leased, "spec": {key: value for key, value in leased["spec"].items()
                                          if key != "network_profile"}}}, PROFILE_UNREAD),
            ("a GPU profile that is not a word",
             {"spec": {**leased, "spec": {**leased["spec"], "gpu_handoff_profile": 2}}},
             PROFILE_UNREAD),
        )
        for label, changes, reason in refused:
            verbs = answer(**changes)["verbs"]
            entry = verbs["start-gpu"]
            check(entry["available"] is False and entry["reason"] == reason
                  and entry["action_id"] is None,
                  "the start with the GPU when %s answered %r" % (label, entry))
            check(not JARGON.search(entry["reason"]),
                  "the start with the GPU is refused in the words of the code: %s"
                  % entry["reason"])
            check(verbs["start-no-gpu"]["available"] is True
                  and verbs["start-no-gpu"]["action_id"] == "vm.managed-start-no-gpu",
                  "the start without the GPU was lost when %s: %r"
                  % (label, verbs["start-no-gpu"]))
            check(verbs["start"]["available"] is True,
                  "the plain start was lost when %s" % label)

        # Contract 3: without the lease neither start, and no reading for them.
        plain = dict(machine, gpu_lease=None)

        def unleased(value=...):
            spec = {key: item for key, item in leased["spec"].items() if key != "gpu_lease"}
            if value is not ...:
                spec["gpu_lease"] = value
            return {**leased, "spec": spec}

        baseline = None
        for label, spec_row in (("no lease", unleased()), ("an empty lease", unleased(None)),
                                ("a truthy lease", unleased(True)),
                                ("the word of a run", unleased("with")),
                                ("another spelling", unleased("Optional")),
                                ("a list", unleased(["optional"]))):
            reply = answer(machine=plain, spec=spec_row)
            for verb in ("start-gpu", "start-no-gpu"):
                check(reply["verbs"][verb] == {"available": False, "reason": NO_LEASE,
                                               "action_id": None, "destructive": False},
                      "%s on a Machine with %s answered %r" % (verb, label, reply["verbs"][verb]))
            check(reply["machine"].get("gpu_lease") is False,
                  "a Machine with %s is said to lease the GPU" % label)
            check(readings() == (1, 0),
                  "a Machine with %s cost a reading of the other rows or of the ladder: %r"
                  % (label, calls))
            check(reply["verbs"]["start"]["action_id"] == "vm.managed-start",
                  "a Machine with %s lost its start" % label)
            baseline = baseline or list(calls)
            check(calls == baseline, "the probe cost of a Machine with %s changed: %r"
                  % (label, calls))
        check(baseline is not None and not any(
            call[:2] == ("actions", "--resolve") and call[2] != "vm.managed-start"
            and "start" in call[2] for call in baseline),
              "a start that chooses the GPU was resolved for a Machine without the lease")
        # The lease is the definition's. What the live domain says of its
        # last run neither gives it nor takes it away.
        for word in ("with", "without", None):
            reply = answer(machine=dict(machine, gpu_lease=word))
            check(reply["machine"].get("gpu_lease") is True
                  and reply["verbs"]["start-gpu"]["available"] is True
                  and reply["verbs"]["start-no-gpu"]["available"] is True,
                  "a leased definition beside a domain that says %r is not a lease" % (word,))
            reply = answer(machine=dict(machine, gpu_lease=word), spec=unleased())
            check(reply["machine"].get("gpu_lease") is False
                  and reply["verbs"]["start-gpu"]["reason"] == NO_LEASE
                  and reply["verbs"]["start-no-gpu"]["reason"] == NO_LEASE,
                  "a domain that says %r was given a lease its definition does not have"
                  % (word,))
        # A holder elsewhere costs a Machine without the lease nothing either.
        answer(machine=plain, spec=unleased(), others=[other()], trust=trust_answer(None))
        check(calls == baseline, "another Machine changed the probe cost of one without the lease")
        for label, changes, reason in (
                ("not ours", {"machine": dict(machine, managed=False), "spec": None},
                 "%s does not manage this Machine" % PRODUCT),
                ("ours without its definition", {"spec": None},
                 "The definition of this Machine is missing"),
                ("of unreadable identity", {"machine": dict(machine, managed=None)},
                 "Who manages this Machine could not be read"),
                ("not ours under the name of a leased definition",
                 {"machine": dict(machine, managed=False)},
                 "This Machine and its definition disagree about who manages it")):
            reply = answer(**changes)
            for verb in ("start-gpu", "start-no-gpu"):
                entry = reply["verbs"][verb]
                check(entry["available"] is False and entry["reason"] == reason,
                      "%s on a Machine that is %s answered %r" % (verb, label, entry))
            check(readings() == (1, 0),
                  "a Machine that is %s cost a reading of the other rows or the ladder" % label)

        # Contract 4: a Machine that runs, or is in any state Start refuses.
        for state, reason in (("running", "The Machine is already running"),
                              ("paused", "The Machine is paused, not shut off"),
                              ("in shutdown", "The Machine is in shutdown, not shut off"),
                              ("unknown", "The Machine is unknown, not shut off")):
            reply = answer(machine=dict(machine, state=state), others=[other()])
            for verb in ("start-gpu", "start-no-gpu"):
                entry = reply["verbs"][verb]
                check(entry["available"] is False and entry["reason"] == reason
                      and entry["reason"] == reply["verbs"]["start"]["reason"],
                      "%s on a leased Machine that is %s answered %r" % (verb, state, entry))
            check(readings() == (1, 0),
                  "a leased Machine that is %s cost a reading it cannot use" % state)
            check(reply["machine"].get("gpu_lease") is True,
                  "a leased Machine that is %s is not said to lease the GPU" % state)
        crashed = answer(machine=dict(machine, state="crashed"))["verbs"]
        check(crashed["start-gpu"]["available"] and crashed["start-no-gpu"]["available"],
              "a leased Machine that crashed cannot be started either way")

        # Contract 5: the verb launches its own operation, after the bridge
        # has read everything again; a refusal launches nothing.
        for verb, action in (("start-gpu", "vm.managed-start-gpu"),
                             ("start-no-gpu", "vm.managed-start-no-gpu")):
            check(run(verb) == "launched"
                  and launched == [[bridge.OPERATION, "launch", action, name]],
                  "%s did not hand %s to the operation launcher: %r" % (verb, action, launched))
            check(readings() == ((2, 1) if verb == "start-gpu" else (1, 0)),
                  "%s did not read again what it depends on, or read more: %r" % (verb, calls))
            check(run(verb, machine=dict(machine, state="running")).startswith("refused")
                  and not launched, "%s was launched for a running Machine" % verb)
            check(run(verb, machine=plain, spec=unleased()) == "refused: " + NO_LEASE
                  and not launched, "%s was launched for a Machine without the lease" % verb)
        for label, changes, reason in refused:
            check(run("start-gpu", **changes) == "refused: " + reason and not launched,
                  "the start with the GPU was launched when %s: %r" % (label, launched))
        check(run("start-no-gpu", others=[other()], trust=trust_answer(None)) == "launched"
              and launched == [[bridge.OPERATION, "launch", "vm.managed-start-no-gpu", name]],
              "the start without the GPU was refused while another Machine holds it")


def static_cases(bridge) -> None:
    check(set(bridge.CONNECTION_VERBS) == {"console", "ssh", "looking-glass"},
          "connection verbs changed without the shell following")
    source = BRIDGE.read_text(encoding="utf-8")
    check('"connection" if verb in CONNECTION_VERBS' in source,
          "connections no longer report their own mode")


CREATE_PLAN = {
    "schema": 1,
    "templates": [
        {"id": "server-debian", "creatable": True, "blocked_reason": "",
         "lifecycles": ["permanent", "disposable"],
         "network_profiles": ["dev", "services", "lab"], "resource_profiles": ["balanced", "custom"],
         "custom": {"memory_mb_min": 2048, "vcpus_min": 1, "vcpus_max": 8, "disk_gib_min": 3},
         "looking_glass_mode": "disabled"},
        {"id": "workstation-dev", "creatable": True, "blocked_reason": "",
         "lifecycles": ["permanent"],
         "network_profiles": ["dev"], "resource_profiles": ["balanced", "performance", "custom"],
         "custom": {"memory_mb_min": 4096, "vcpus_min": 1, "vcpus_max": 8, "disk_gib_min": 100},
         "looking_glass_mode": "linux-experimental"},
        {"id": "workstation-unreviewed", "creatable": False,
         "blocked_reason": "no reviewed profile playbook for this Template",
         "lifecycles": ["permanent"],
         "network_profiles": ["dev"], "resource_profiles": ["balanced"], "custom": None,
         "looking_glass_mode": "linux-experimental"},
    ],
}


def creation_cases(bridge) -> None:
    calls: list[tuple[str, ...]] = []
    launched: list[tuple[str, str]] = []

    def fake_cli(*args):
        calls.append(args)
        if args == ("machine", "create-plan"):
            return CREATE_PLAN
        if args[:2] == ("machine", "create"):
            return created_answer(args[3])
        raise AssertionError("unexpected hyperlabctl call %r" % (args,))

    bridge.cli_json = fake_cli
    bridge.privileged = lambda action, name: launched.append((action, name))

    def attempt(*args):
        calls.clear()
        launched.clear()
        try:
            bridge.create(list(args))
        except bridge.Refused as exc:
            return "refused: " + str(exc)
        except Exception as exc:  # noqa: BLE001 - a crash is a finding, not a refusal
            return "crashed: %r" % exc
        return "launched"

    check(attempt("server-debian", "srv-deb-02", "disposable", "services", "balanced") == "launched",
          "a valid server request was not launched")
    check(calls[1:] == [("machine", "create", "server-debian", "srv-deb-02", "--lifecycle", "disposable",
                         "--network-profile", "services", "--resource-profile", "balanced", "--project")],
          "the factory got a different request: %r" % (calls[1:],))
    check(launched == [("machine.provision", "srv-deb-02")],
          "provisioning not handed to the reviewed runner: %r" % launched)

    check(attempt("workstation-dev", "dev-02", "permanent", "dev", "custom", "8192", "4", "120") == "launched",
          "a valid custom workstation request was refused")
    check(calls[1][10:16] == ("--memory-mb", "8192", "--vcpus", "4", "--disk-gib", "120"),
          "custom values lost: %r" % (calls[1],))
    check(calls[1][-3:] == ("--looking-glass-mode", "linux-experimental", "--project"),
          "the Template's Looking Glass mode was not applied")

    refusals = {
        ("server-debian", "Srv", "permanent", "dev", "balanced"): "the name",
        ("server-debian", "x", "permanent", "dev", "balanced"): "the name",
        ("server-debian", "srv-a", "permanent", "clean", "balanced"): "network",
        ("server-debian", "srv-a", "permanent", "dev", "performance"): "resource profile",
        ("server-debian", "srv-a", "permanent", "dev", "balanced", "1", "1", "1"): "only custom",
        ("server-debian", "srv-a", "permanent", "dev", "custom"): "custom resources",
        ("server-debian", "srv-a", "permanent", "dev", "custom", "1024", "2", "16"): "memory must be",
        ("server-debian", "srv-a", "permanent", "dev", "custom", "2048", "9", "16"): "vCPUs must be",
        ("server-debian", "srv-a", "permanent", "dev", "custom", "2048", "2", "2"): "disk must be",
        ("server-debian", "srv-a", "permanent", "dev", "custom", "2048", "0", "16"): "custom resources",
        ("server-debian", "srv-a", "permanent", "dev", "custom", "2048", "-2", "16"): "custom resources",
        ("workstation-unreviewed", "dev-03", "permanent", "dev", "balanced"): "no reviewed profile playbook",
        ("missing", "srv-a", "permanent", "dev", "balanced"): "unknown",
        ("--repo=/tmp", "srv-a", "permanent", "dev", "balanced"): "invalid creation request",
        ("server-debian", "srv-a", "permanent", "dev"): "usage",
        ("workstation-dev", "dev-04", "disposable", "dev", "balanced"): "lifecycle",
    }
    for args, reason in refusals.items():
        result = attempt(*args)
        check(result.startswith("refused") and reason in result,
              "creation %r: expected refusal mentioning %r, got %r" % (args, reason, result))
        check(not any(call[:2] == ("machine", "create") for call in calls)
              and not launched, "a refused request reached the factory or the runner: %r" % (args,))

    # Every value is validated before anything runs: an option-like value in
    # any position never reaches hyperlabctl, not even the plan.
    for template in ("server-debian", "workstation-dev"):
        valid = [template, "srv-a", "permanent", "dev", "custom", "4096", "2", "100"]
        for position in range(len(valid)):
            for value in ("-x", "--repo=/tmp", "-1"):
                args = list(valid)
                args[position] = value
                result = attempt(*args)
                check(result.startswith("refused") and not calls and not launched,
                      "an option-like value at position %d reached hyperlabctl: %r %r"
                      % (position, args, calls))

    creation_answer_cases(bridge)

    source = BRIDGE.read_text(encoding="utf-8")
    check("password" not in source.lower(), "the bridge handles a password")


DIGEST = "ab" * 32


def created_answer(name):
    return {"record_path": "/state/x.yml", "machine": {"id": name}, "record_sha256": DIGEST,
            "spec": f"vm-specs/.generated/{name}.yml"}


def creation_answer_cases(bridge) -> None:
    """The Machine is recorded and projected by one staged call; the runner
    starts only on its exact confirmation, and nothing is ever withdrawn."""
    calls: list[tuple[str, ...]] = []
    launched: list[tuple[str, str]] = []
    behaviour: dict[str, object] = {}

    def fake_cli(*args, **kwargs):
        calls.append(args)
        if args == ("machine", "create-plan"):
            return CREATE_PLAN
        if args[:2] == ("machine", "create"):
            answer = behaviour.get("create", created_answer(args[3]))
            if isinstance(answer, BaseException):
                raise answer
            return answer
        raise AssertionError("unexpected hyperlabctl call %r" % (args,))

    bridge.cli_json = fake_cli
    bridge.privileged = lambda action, name: launched.append((action, name))

    def attempt(**changes):
        behaviour.clear()
        behaviour.update(changes)
        calls.clear()
        launched.clear()
        try:
            bridge.create(["server-debian", "srv-a", "permanent", "dev", "balanced"])
        except bridge.Refused as exc:
            return str(exc)
        except Exception as exc:  # noqa: BLE001 - a crash is a finding, not a refusal
            return "crashed: %r" % exc
        return "launched"

    check(attempt() == "launched" and launched == [("machine.provision", "srv-a")],
          "a confirmed creation was not launched")

    for label, failure in (
        ("refused", bridge.Refused("generated spec srv-a already exists")),
        ("timed out", bridge.subprocess.TimeoutExpired(["hyperlabctl"], 15)),
        ("unreadable", OSError("hyperlabctl is not executable")),
    ):
        result = attempt(create=failure)
        check(not result.startswith(("launched", "crashed")) and not launched,
              "a creation that %s went on: %r" % (label, result))
    check("generated spec srv-a already exists" in attempt(create=bridge.Refused(
        "generated spec srv-a already exists")), "the factory's reason was lost")

    good = created_answer("srv-a")
    for answer in ({key: value for key, value in good.items() if key != "spec"},
                   {key: value for key, value in good.items() if key != "record_sha256"},
                   {**good, "spec": "vm-specs/.generated/other.yml"},
                   {**good, "spec": 1},
                   {**good, "machine": {"id": "srv-b"}},
                   {**good, "machine": "srv-a"},
                   {**good, "record_sha256": "AB" * 32},
                   {**good, "record_sha256": 1},
                   ["srv-a"], None, {}):
        result = attempt(create=answer)
        check("did not confirm" in result and not launched,
              "an unconfirmed creation went on: %r -> %r" % (answer, result))

    # Whatever the answer, the bridge never projects or withdraws on its own.
    seen: list[tuple[str, ...]] = []
    for changes in ({}, {"create": bridge.Refused("x")}, {"create": {}},
                    {"create": {**good, "spec": "vm-specs/.generated/other.yml"}}):
        attempt(**changes)
        seen += calls
    check(all(call[:2] in (("machine", "create-plan"), ("machine", "create")) for call in seen),
          "the bridge made another call: %r" % (seen,))


def workbench_cases(bridge) -> None:
    registry = {"available": True, "errors": ["bad.json: invalid state or profile"], "candidates": [
        {"domain": "arch-dev", "image_id": "arch-dev-standard", "base_image": "arch",
         "profile": "dev", "state": "candidate", "adopted_at": "", "sha256": None},
        {"domain": "arch-old", "image_id": "arch-old-1", "base_image": "arch",
         "profile": "dev", "state": "captured", "adopted_at": "", "sha256": "a" * 64},
        {"domain": "gone-01", "image_id": "gone-1", "base_image": "arch",
         "profile": "dev", "state": "candidate", "adopted_at": "", "sha256": None},
    ]}
    live = [{"name": "arch-dev", "state": "shut off"}, {"name": "arch-old", "state": "running"},
            {"name": "dev-01", "state": "running"}]
    launched: list[tuple[str, str]] = []

    def fake_cli(*args):
        if args == ("workbench", "list"):
            return registry
        if args == ("vm", "list"):
            return live
        raise AssertionError("unexpected hyperlabctl call %r" % (args,))

    bridge.cli_json = fake_cli
    bridge.privileged = lambda action, name: launched.append((action, name))

    payload = bridge.workbench()
    check(payload["phase"] == "workbench" and payload["available"] is True, "Workbench payload shape")
    runtime = {row["domain"]: row["runtime"] for row in payload["candidates"]}
    check(runtime == {"arch-dev": "shut off", "arch-old": "running", "gone-01": "missing"},
          "candidates not joined with live state: %r" % runtime)
    check("dev-01" not in runtime, "a product Machine was listed in the Workbench")
    check(payload["errors"] == registry["errors"], "refused registry records were hidden")

    bridge.seal("arch-dev")
    check(launched == [("workbench.seal", "arch-dev")], "a shut-off candidate was not sealed: %r" % launched)
    for name, reason in (("dev-01", "not a Workbench candidate"),
                         ("arch-old", "already captured"),
                         ("gone-01", "not uniquely present")):
        launched.clear()
        try:
            bridge.seal(name)
            result = "launched"
        except bridge.Refused as exc:
            result = str(exc)
        check(reason in result and not launched, "seal %s: expected %r, got %r" % (name, reason, result))
    live[0]["state"] = "running"
    launched.clear()
    try:
        bridge.seal("arch-dev")
        result = "launched"
    except bridge.Refused as exc:
        result = str(exc)
    check("shut the candidate down" in result and not launched, "a running candidate was sealed")


def usb_cases(bridge) -> None:
    """Allowing a USB device (ADR 0038): blocked, not HID, then the runner."""
    devices = [
        {"port": "1-5", "vendor_id": "0408", "product_id": "a061", "authorized": 1,
         "interfaces": ["0e"], "hid": False, "product": "HD User Facing"},
        {"port": "1-2", "vendor_id": "0781", "product_id": "5581", "authorized": 0,
         "interfaces": ["08"], "hid": False, "product": "Ultra"},
        {"port": "1-3.4", "vendor_id": "1234", "product_id": "abcd", "authorized": 0,
         "interfaces": ["03", "08"], "hid": True, "product": "Stick with a keyboard"},
        {"port": "1-6", "vendor_id": "dead", "product_id": "beef", "authorized": 0,
         "interfaces": [], "hid": False},
        {"port": "1-7", "vendor_id": "dead", "product_id": "0001", "authorized": 0,
         "interfaces": ["08"]},
        {"port": "../1-8", "vendor_id": "dead", "product_id": "0002", "authorized": 0,
         "interfaces": ["08"], "hid": False},
    ]
    calls: list[tuple[str, ...]] = []
    launched: list[tuple[str, str]] = []

    def fake_cli(*args):
        calls.append(args)
        if args == ("usb", "list"):
            return {"devices": [dict(row) for row in devices]}
        raise AssertionError("unexpected hyperlabctl call %r" % (args,))

    bridge.cli_json = fake_cli
    bridge.privileged = lambda action, name: launched.append((action, name))

    payload = bridge.usb()
    check(payload["phase"] == "usb", "USB payload shape")
    ports = [row["port"] for row in payload["devices"]]
    check(ports == ["1-2", "1-3.4", "1-6", "1-7", "1-5"],
          "blocked devices are not listed first, or a bad port was listed: %r" % ports)

    def attempt(port, scope, identity):
        calls.clear()
        launched.clear()
        try:
            bridge.usb_allow(port, scope, identity)
        except bridge.Refused as exc:
            return "refused: " + str(exc)
        return "launched"

    for scope in ("once", "permanent"):
        check(attempt("1-2", scope, "0781:5581") == "launched"
              and launched == [("usb.allow", "usb:1-2:%s:0781:5581" % scope)],
              "a blocked storage device was not handed to the runner with its id: %r" % launched)
        check(calls == [("usb", "list")], "the device list was not read again before allowing")
    refusals = {
        ("1-3.4", "once", "1234:abcd"): "keyboard or mouse is allowed only from a terminal",
        ("1-5", "once", "0408:a061"): "not blocked",
        ("1-6", "once", "dead:beef"): "could not be read",
        ("1-7", "once", "dead:0001"): "keyboard or mouse",
        ("1-9", "once", "0781:5581"): "no USB device",
        ("../1-8", "once", "dead:0002"): "invalid USB port",
        ("usb1", "once", "0781:5581"): "invalid USB port",
        ("1-2\n", "once", "0781:5581"): "invalid USB port",
        ("1-2", "always", "0781:5581"): "once or permanent",
        ("1-2", "Once", "0781:5581"): "once or permanent",
        # The allow is bound to the device the operator saw: another device
        # now at that port, even a blocked storage one, is refused.
        ("1-2", "once", "1234:abcd"): "no longer the one shown",
        ("1-2", "permanent", "0781:5582"): "no longer the one shown",
        ("1-2", "once", ""): "invalid USB device id",
        ("1-2", "once", "0781:558A"): "invalid USB device id",
        ("1-2", "once", "0781-5581"): "invalid USB device id",
        ("1-2", "once", "0781:5581\n"): "invalid USB device id",
    }
    for (port, scope, identity), reason in refusals.items():
        result = attempt(port, scope, identity)
        check(result.startswith("refused") and reason in result and not launched,
              "usb-allow %r %r %r: expected refusal mentioning %r, got %r"
              % (port, scope, identity, reason, result))
    check(not any(call != ("usb", "list") for call in calls), "a refusal called something else")


def panic_cases(bridge) -> None:
    """The emergency stop (ADR 0047): read it, restore it, never engage it."""
    record = {"schema": 1, "engaged_at": 1760000000.5, "updated_at": 1760000001.0, "domains": {
        "dev-01": {"paused": True, "links_down": [
            {"mac": "52:54:00:00:00:01", "interface": "vnet0"},
            {"mac": "52:54:00:00:00:02", "interface": "vnet1"}]},
        "win-01": {"paused": False, "links_down": [
            {"mac": "52:54:00:00:00:03", "interface": "vnet2"}]}}}
    calls: list[tuple[str, ...]] = []

    def fake_cli(*args):
        calls.append(args)
        if args == ("panic", "status"):
            return {"engaged": True, "record": record, "failures": [], "notes": []}
        raise AssertionError("unexpected hyperlabctl call %r" % (args,))

    bridge.cli_json = fake_cli
    answer = bridge.panic_status()
    check(answer["phase"] == "panic" and answer["engaged"] is True
          and answer["engaged_at"] == 1760000000.5,
          "the emergency stop status lost its shape: %r" % answer)
    check(answer["domains"] == [{"name": "dev-01", "paused": True, "links_down": 2},
                                {"name": "win-01", "paused": False, "links_down": 1}],
          "the emergency stop domains were not summarised: %r" % answer["domains"])
    check(calls == [("panic", "status")], "panic-status asked for more than the status")
    clear = bridge.panic_summary({"engaged": False, "record": None})
    check(clear["engaged"] is False and clear["domains"] == [], "a clear status was not clear")
    for bad in (None, [], {"engaged": "yes"}, {"engaged": True, "record": None},
                {"engaged": True, "record": {"domains": {"x": "y"}}}):
        try:
            bridge.panic_summary(bad)
            result = "accepted"
        except bridge.Refused:
            result = "refused"
        check(result == "refused", "a malformed emergency stop answer was accepted: %r" % (bad,))

    # Restore runs exactly the confirmed command and reports what is left.
    runs: list[list[str]] = []
    emitted: list[dict] = []
    real_run, real_emit = bridge.subprocess.run, bridge.emit

    def fake_run(argv, **kwargs):
        runs.append(list(argv))
        return outcome

    class Done:
        def __init__(self, returncode, stdout, stderr=""):
            self.returncode, self.stdout, self.stderr = returncode, stdout, stderr

    bridge.subprocess.run = fake_run
    bridge.emit = emitted.append
    try:
        outcome = Done(0, json.dumps({"engaged": False, "record": None, "failures": [],
                                       "notes": []}))
        check(bridge.panic_restore() == 0 and emitted[-1]["phase"] == "panic-restore"
              and emitted[-1]["ok"] is True and emitted[-1]["engaged"] is False,
              "a full restore was not reported: %r" % emitted[-1:])
        check(runs[-1] == [bridge.HYPERLABCTL, "--json", "panic", "restore", "--confirm"],
              "restore ran something else: %r" % runs[-1])
        outcome = Done(1, json.dumps({"engaged": True, "record": record,
                                       "failures": ["win-01: could not be resumed"], "notes": []}))
        check(bridge.panic_restore() == 1 and emitted[-1]["ok"] is False
              and emitted[-1]["failures"] == ["win-01: could not be resumed"],
              "a partial restore was not reported as partial")
        outcome = Done(2, "", "hyperlabctl: the runtime directory is unavailable")
        try:
            bridge.panic_restore()
            result = "accepted"
        except bridge.Refused as exc:
            result = str(exc)
        check("runtime directory" in result, "a failed restore was not refused with its reason")
    finally:
        bridge.subprocess.run, bridge.emit = real_run, real_emit

    source = BRIDGE.read_text(encoding="utf-8")
    check('"panic", "engage"' not in source and "panic engage" not in source.split('"""', 2)[2],
          "the bridge can engage the emergency stop; only the host key may")


def diagnostics_cases() -> None:
    """Real registry, entrypoints and collector; every external source is synthetic."""
    bridge = load_bridge()
    if "diagnostics" not in bridge.VERBS:
        check(False, "diagnostics capability/entrypoint is absent")
        return
    with tempfile.TemporaryDirectory(prefix="hyperlab-diagnostics-") as temporary:
        output = Path(temporary) / "diagnostics"
        live = {"name": "dev-01", "state": "running", "managed": True,
                "product_managed": True, "vfio": False, "image": "base",
                "image_sha256": "a" * 64, "lifecycle": "permanent",
                "device_profile": "standard", "trust_profile": "dev",
                "gpu_handoff_profile": None, "gpu_policy_state": "not-required"}
        product = {"name": "dev-01", "state": "running", "managed": True,
                   "product_managed": True, "runtime_present": True, "runtime_drift": False,
                   "image": {"id": "base", "sha256": "a" * 64}, "lifecycle": "permanent",
                   "device_capability": "standard", "network_profile": "dev",
                   "gpu_handoff_profile": None}
        spec = {"path": "vm-specs/.generated/dev-01.yml", "spec": {
            "name": "dev-01", "image": "base", "lifecycle": "permanent",
            "device_profile": "standard", "network_profile": "dev", "gpu_handoff_profile": None}}
        inventories = {"live": [live], "product": [product], "spec": [spec]}
        calls, launches, answers, processes, process_events, refusals = [], [], [], [], [], []
        behavior = {}
        stamp = 0
        previous_handlers = {sig: signal.getsignal(sig)
                             for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}

        def cli(*args, **kwargs):
            calls.append(args)
            if args == ("vm", "list"):
                return inventories["live"]
            if args == ("compose", "list"):
                return inventories["spec"]
            if args == ("machine", "inventory"):
                return {"machines_available": True, "runtime_available": True,
                        "machines": inventories["product"]}
            if args[:2] == ("actions", "--resolve"):
                # Other capabilities use inert argv; diagnostics must use the registry.
                if args[2].startswith("machine.diagnostics"):
                    return registry_resolve(args[2], domain=args[4])
                return ["hyperlabctl", "status"]
            raise AssertionError("unexpected diagnostics CLI request: %r" % (args,))

        def source_run(argv, **kwargs):
            if argv[0] == "ssh":
                check("StrictHostKeyChecking=yes" in argv,
                      "collector changed the pinned synthetic SSH argv")
            if "dominfo" in argv and behavior.get("partial"):
                return SimpleNamespace(returncode=1, stdout="", stderr="token=SYNTHETIC_SECRET")
            if argv[:2] == ["hyperlabctl", "--json"]:
                text = json.dumps({"machines": [product]})
            else:
                text = "source password=SYNTHETIC_SECRET person@example.org\n"
            return SimpleNamespace(returncode=0, stdout=text, stderr="")

        class Process:
            pid = 123456789
            returncode = 0

            def __init__(self, argv, **kwargs):
                nonlocal stamp
                launches.append((argv, kwargs))
                processes.append(self)
                check(kwargs.get("start_new_session") is True,
                      "collector does not own a separately terminable process group")
                suffix = ["--host-only"] if product["state"] == "shut off" else []
                check(argv == ["hyperlabctl", "diagnostics", "collect", "dev-01", *suffix, "--json"],
                      "diagnostics did not use the resolved fixed argv: %r" % argv)
                if behavior.get("replay"):
                    self.stdout = behavior["replay"]
                    return
                stamp += 1
                with patch.object(collector, "operation_records", return_value=("[]\n", "")), \
                        patch.object(collector, "_ssh_argv", return_value=["ssh", "-o", "StrictHostKeyChecking=yes", "fixture@dev-01"]), \
                        patch.object(collector, "_wait_for_ssh_ready", side_effect=(Unavailable("synthetic unreachable") if behavior.get("unreachable") else None)):
                    try:
                        path, manifest = collector.collect(None, "dev-01", run=source_run,
                            output=output, now=0 if behavior.get("collision") else stamp,
                            with_guest=not suffix)
                        self.stdout = json.dumps({"archive": str(path), **manifest})
                    except OSError:
                        self.stdout, self.returncode = "", 2
                if behavior.get("change"):
                    payload = json.loads(self.stdout)
                    payload.update(behavior["change"])
                    self.stdout = json.dumps(payload)
                if behavior.get("malformed"):
                    self.stdout = "<b>unreviewed log</b>"
                if behavior.get("duplicate_json"):
                    self.stdout = self.stdout[:-1] + ', "machine": "dev-01"}'
                if behavior.get("missing"):
                    path.unlink()
                if behavior.get("symlink"):
                    target = path.with_suffix(".other")
                    path.rename(target)
                    path.symlink_to(target)
                if behavior.get("public"):
                    path.chmod(0o644)
                if behavior.get("nonzero"):
                    self.returncode = 1

            def communicate(self, timeout=None):
                process_events.append(("communicate", timeout))
                check(timeout in (bridge.DIAGNOSTICS_TIMEOUT, 3, None),
                      "collector did not get its own bounded lifetime")
                if behavior.get("interrupt") and timeout == bridge.DIAGNOSTICS_TIMEOUT:
                    sig = behavior["interrupt"]
                    handler = signal.getsignal(sig)
                    check(callable(handler) and handler is not previous_handlers[sig],
                          "collector interruption handler was not installed")
                    if callable(handler) and handler is not previous_handlers[sig]:
                        handler(sig, None)
                if behavior.get("timeout") and (timeout == bridge.DIAGNOSTICS_TIMEOUT
                                               or timeout == 3 and behavior.get("stubborn")):
                    raise bridge.subprocess.TimeoutExpired([], timeout)
                return self.stdout, "SYNTHETIC_UNREVIEWED_STDERR"

        def killpg(pid: int, sig: int) -> None:
            process_events.append(("killpg", pid, sig))

        def execute(*, through_main=True, **changes):
            behavior.clear()
            behavior.update(changes)
            answers.clear()
            process_events.clear()
            refusals.clear()
            try:
                if not through_main:
                    return bridge.collect_diagnostics("dev-01", "diagnostics-1")
                with patch.object(sys, "argv", [str(BRIDGE), "diagnostics", "dev-01", "diagnostics-1"]):
                    rc = bridge.main()
                return answers[-1] if rc == 0 and answers else None
            except (bridge.Refused, OSError) as exc:
                refusals.append(exc)
                return None
            finally:
                check(all(signal.getsignal(sig) is handler for sig, handler in previous_handlers.items()),
                      "collector did not restore the previous signal handlers")

        with patch.object(bridge, "cli_json", cli), patch.object(bridge, "DIAGNOSTICS_OUTPUT", output), \
                patch.object(bridge.subprocess, "Popen", Process), patch.object(bridge, "emit", answers.append), \
                patch.object(bridge.os, "killpg", killpg), patch.object(bridge, "runtime_ssh_problem", return_value=None):
            def offered():
                return bridge.capabilities("dev-01")["verbs"]["diagnostics"]

            check(offered()["available"], "running product Machine cannot collect diagnostics")
            for state, scope in (("running", "host-and-guest"), ("shut off", "host-only")):
                live["state"] = product["state"] = state
                calls.clear()
                check(offered()["available"], "shut-off product Machine cannot collect host diagnostics")
                expected = [("vm", "list"), ("compose", "list")]
                if state == "running":
                    expected += [("actions", "--resolve", action, "--spec", spec["path"], "--domain", "dev-01")
                                 for action in ("vm.managed-shutdown", "vm.managed-reboot")]
                    expected += [("actions", "--resolve", action, "--domain", "dev-01")
                                 for action in ("vm.console", "vm.ssh")]
                    # A running product Machine may verify its provisioning
                    # and close its access, and any running Machine of ours
                    # may be force-stopped, this one without a card too.
                    expected += [("actions", "--resolve", action, "--spec", spec["path"], "--domain", "dev-01")
                                 for action in ("machine.verify-existing", "machine.close-access",
                                                "vm.force-stop")]
                else:
                    expected += [("actions", "--resolve", "vm.managed-start", "--spec", spec["path"],
                                  "--domain", "dev-01")]
                expected += [("machine", "inventory"), ("actions", "--resolve",
                             "machine.diagnostics" if state == "running" else "machine.diagnostics-host",
                             "--domain", "dev-01")]
                check(calls == expected and len(calls) == (11 if state == "running" else 5),
                      "diagnostics capability CLI probe cost changed: %r" % (calls,))
                result = execute()
                check(result is not None, "valid diagnostics did not return saved metadata")
                if result is None:
                    continue
                path = Path(result["archive"])
                check(set(result) == {"phase", "request_id", "machine", "scope", "archive", "collected", "unavailable", "redactions"},
                      "unreviewed collector fields crossed the bridge")
                check(result["machine"] == "dev-01" and result["request_id"] == "diagnostics-1"
                      and result["scope"] == scope, "diagnostics correlation or scope lost")
                check(stat.S_IMODE(path.lstat().st_mode) == 0o600 and path.stat().st_uid == os.getuid()
                      and stat.S_IMODE(output.stat().st_mode) == 0o700, "diagnostics output is not private")
                with tarfile.open(path) as archive:
                    members = archive.getmembers()
                    check(all(m.isfile() and m.mode == 0o600 for m in members), "archive members are not private files")
                    contents = {m.name.split("/", 1)[1]: archive.extractfile(m).read().decode() for m in members}
                manifest = json.loads(contents["manifest.json"])
                check(manifest["machine"] == "dev-01" and manifest["scope"] == scope,
                      "real archive manifest target/scope mismatch")
                check(result["collected"] == len(manifest["files"])
                      and result["unavailable"] == len(manifest["missing"])
                      and result["redactions"] == sum(f["redactions"] for f in manifest["files"].values()),
                      "saved counts do not match the actual manifest")
                check(not any("SYNTHETIC_SECRET" in text or "person@example.org" in text for text in contents.values()),
                      "real collector archive retained synthetic secrets")
                check(any(k.startswith("guest/") for k in manifest["files"]) == (state == "running"),
                      "host-only collection reached the guest")

            live["state"] = product["state"] = "running"
            result = execute(partial=True)
            check(result is not None and result["unavailable"] == 1, "partial collection was hidden")
            result = execute(unreachable=True)
            check(result is not None and result["unavailable"] == len(collector.GUEST_SOURCES),
                  "unreachable guest did not produce an honest partial archive")

            for label, key, value in (
                ("external", "live", [{**live, "managed": False, "product_managed": False}]),
                ("Workbench", "product", []), ("missing", "live", []),
                ("duplicate live", "live", [live, live]), ("duplicate product", "product", [product, product]),
                ("duplicate spec", "spec", [spec, spec]), ("missing spec", "spec", []),
                ("drifting product", "product", [{**product, "runtime_drift": True}]),
                ("drifting live", "live", [{**live, "image_sha256": "b" * 64}]),
                ("drifting spec", "spec", [{**spec, "spec": {**spec["spec"], "image": "foreign"}}]),
                ("paused", "live", [{**live, "state": "paused"}]),
            ):
                old = inventories[key]
                inventories[key] = value
                before = len(launches)
                try:
                    check(not offered()["available"], label + " target was offered diagnostics")
                except bridge.Refused:
                    pass
                check(execute() is None and len(launches) == before,
                      "execution recheck allowed a stale capability for " + label)
                inventories[key] = old

            # A GPU-capable Machine is itself with the GPU, and without it
            # only when its own live row says it is defined without (ADR 0019).
            capable = {
                "live": {**live, "device_profile": "vfio", "gpu_handoff_profile": "dev",
                         "gpu_trust_profile": "dev", "gpu_policy_state": "verified"},
                "product": {**product, "device_capability": "vfio", "gpu_handoff_profile": "dev"},
                "spec": {**spec, "spec": {**spec["spec"], "device_profile": "vfio",
                                          "gpu_handoff_profile": "dev"}},
            }
            standard = dict(inventories)
            for label, accepted, facts in (
                ("holding the GPU", True, {"vfio": True, "gpu_lease": None}),
                ("leased and holding the GPU", True, {"vfio": True, "gpu_lease": "with"}),
                ("leased and defined without the GPU", True, {"vfio": False, "gpu_lease": "without"}),
                ("without the GPU and no row key", False, {"vfio": False}),
                ("without the GPU and no lease", False, {"vfio": False, "gpu_lease": None}),
                ("said to hold the GPU without a host device", False,
                 {"vfio": False, "gpu_lease": "with"}),
                ("without the GPU and an unknown lease word", False,
                 {"vfio": False, "gpu_lease": "optional"}),
                ("without the GPU and a truthy lease", False, {"vfio": False, "gpu_lease": True}),
                ("leased with unreadable host devices", False, {"vfio": None, "gpu_lease": "without"}),
                ("leased without the GPU and no policy", False,
                 {"vfio": False, "gpu_lease": "without", "gpu_policy_state": "missing",
                  "gpu_trust_profile": None}),
                ("leased without the GPU and a leftover policy", False,
                 {"vfio": False, "gpu_lease": "without", "gpu_policy_state": "unexpected"}),
                ("leased without the GPU and another policy", False,
                 {"vfio": False, "gpu_lease": "without", "gpu_trust_profile": "dirty"}),
            ):
                inventories.update({key: [row] for key, row in capable.items()})
                inventories["live"] = [{**capable["live"], **facts}]
                before = len(launches)
                try:
                    try:
                        available = offered()["available"]
                    except bridge.Refused:
                        available = False
                    check(available is accepted,
                          "a GPU-capable Machine %s was %s diagnostics"
                          % (label, "refused" if accepted else "offered"))
                    result = execute()
                    check((result is not None and len(launches) == before + 1) if accepted
                          else (result is None and len(launches) == before),
                          "the execution recheck %s a GPU-capable Machine %s"
                          % ("refused" if accepted else "allowed", label))
                finally:
                    inventories.update(standard)
            # The lease's word gives a standard Machine no host device.
            inventories["live"] = [{**live, "vfio": True, "gpu_lease": "without"}]
            before = len(launches)
            try:
                check(not offered()["available"], "a standard Machine holding a host device was offered diagnostics")
            except bridge.Refused:
                pass
            check(execute() is None and len(launches) == before,
                  "the execution recheck allowed a standard Machine holding a host device")
            inventories.update(standard)

            # A state change after capability is read selects host-only at execution.
            check(offered()["available"], "fixture capability not ready")
            live["state"] = product["state"] = "shut off"
            result = execute()
            check(result is not None and result["scope"] == "host-only", "execution reused stale running scope")
            live["state"] = product["state"] = "running"
            result = execute()
            check(result is not None, "archive replay fixture did not create its first archive")
            replay = processes[-1].stdout
            previous_archives = set(output.iterdir())
            check(execute(replay=replay) is None and processes[-1].returncode == 0
                  and set(output.iterdir()) == previous_archives,
                  "successful JSON reused an archive from before the launch")

            pid = Process.pid
            for stubborn in (False, True):
                check(execute(through_main=False, timeout=True, stubborn=stubborn) is None
                      and refusals and isinstance(refusals[-1], bridge.Refused)
                      and "timed out" in str(refusals[-1]), "collector timeout was not refused")
                expected = [("communicate", bridge.DIAGNOSTICS_TIMEOUT),
                            ("killpg", pid, signal.SIGTERM), ("communicate", 3)]
                if stubborn:
                    expected += [("killpg", pid, signal.SIGKILL), ("communicate", None)]
                check(process_events == expected,
                      "collector timeout did not terminate and reap its process group: %r" % process_events)
            for sig in previous_handlers:
                check(execute(through_main=False, interrupt=sig) is None and refusals
                      and isinstance(refusals[-1], bridge.Refused)
                      and "interrupted" in str(refusals[-1]), "collector interruption was not refused")
                check(process_events == [("communicate", bridge.DIAGNOSTICS_TIMEOUT),
                                         ("killpg", pid, signal.SIGTERM), ("communicate", 3)],
                      "collector interruption did not terminate and reap its process group: %r" % process_events)

            for changes in ({"malformed": True}, {"missing": True}, {"nonzero": True},
                            {"symlink": True}, {"public": True}, {"timeout": True}, {"duplicate_json": True},
                            {"change": {"machine": "foreign"}}, {"change": {"files": []}},
                            {"change": {"files": {"host/fake": {"bytes": 0, "redactions": True, "truncated": False}}}},
                            {"change": {"missing": []}},
                            {"change": {"scope": "host-only"}}, {"change": {"archive": "/foreign.tar.gz"}}):
                check(execute(**changes) is None, "invalid collector result succeeded: %r" % changes)
            check(execute(collision=True) is not None, "first exclusive archive was refused")
            check(execute(collision=True) is None, "archive collision was treated as success")
            with patch.object(collector.os, "open", side_effect=PermissionError("synthetic denied write")):
                check(execute() is None, "denied write was treated as success")
            before = len(launches)
            redirected = Path(temporary) / "redirected"
            redirected.symlink_to(output, target_is_directory=True)
            with patch.object(bridge, "DIAGNOSTICS_OUTPUT", redirected):
                check(execute() is None and len(launches) == before,
                      "redirected output directory reached the collector")
            with patch.object(bridge, "DIAGNOSTICS_OUTPUT", output / ".." / "redirected" / "child"):
                check(execute() is None and len(launches) == before,
                      "redirected output parent reached the collector")


def main() -> int:
    bridge = load_bridge()
    choose_action_cases(bridge)
    plain_refusal_cases(bridge)
    ssh_parity_cases(bridge)
    capability_cases(bridge)
    gpu_start_cases()
    static_cases(bridge)
    creation_cases(bridge)
    workbench_cases(bridge)
    usb_cases(bridge)
    panic_cases(bridge)
    diagnostics_cases()

    if FAILURES:
        for failure in FAILURES:
            print("FAIL:", failure)
        return 1

    print("HyperLab machine-action bridge contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
