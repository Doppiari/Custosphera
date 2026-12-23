#!/usr/bin/env python3
"""A Machine that libvirt would start by itself is refused.

roles/guest/tasks/inspect.yml reads the autostart of a domain from
`virsh dominfo`, and validate.yml compares it with the VM spec before every
operation on an existing Machine. virsh prints `enable` or `disable`, never
`yes`, and a second line for autostart-once. The contract:

  1. autostart on is refused when the spec says false, accepted when true;
  2. autostart-once is refused whatever the spec says;
  3. autostart off is accepted when the spec says false, refused when true;
  4. an answer without a readable `Autostart:` line is refused;
  5. a libvirt too old to print `Autostart Once:` is still accepted.

The expressions, the conditions and the message are the role's own, found by
task name and evaluated by Ansible. Nothing here repeats a pattern of theirs.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import yaml
from ansible.errors import AnsibleError
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from guest_access_close_contract import load_condition_input, named_task, require  # noqa: E402

INSPECT = Path("roles/guest/tasks/inspect.yml")
VALIDATE = Path("roles/guest/tasks/validate.yml")
RECORD_NAME = "Record whether the domain is defined and autostarts"
VERIFY_NAME = "Verify declared autostart state"
NAME = "dev-01"

UNREADABLE = ("virsh did not say whether dev-01 starts by itself",)
ONCE = (
    "libvirt will start dev-01 the next time it starts (autostart once)",
    "`virsh -c qemu:///system autostart --once --disable dev-01`",
)
DIFFERS_OFF = (
    "Libvirt autostart for dev-01 no longer matches the VM spec",
    "`virsh -c qemu:///system autostart --disable dev-01`",
)
DIFFERS_ON = (
    "Libvirt autostart for dev-01 no longer matches the VM spec",
    "`virsh -c qemu:///system autostart dev-01`",
)

ON = "Autostart:      enable\n"
OFF = "Autostart:      disable\n"
ONCE_ON = "Autostart Once: enable\n"
ONCE_OFF = "Autostart Once: disable\n"


def dominfo(lines: str) -> str:
    """The answer around those lines; `Persistent: yes` is not an autostart."""
    return (
        f"Id:             -\nName:           {NAME}\nOS Type:        hvm\n"
        f"State:          shut off\nPersistent:     yes\n{lines}Managed save:   no\n"
    )


# (contract, answer of virsh, autostart in the spec, words of the refusal or None)
CASES: tuple[tuple[str, str, bool, tuple[str, ...] | None], ...] = (
    ("1: autostart on, spec false", dominfo(ON + ONCE_OFF), False, DIFFERS_OFF),
    ("1: autostart on, spec true", dominfo(ON + ONCE_OFF), True, None),
    ("2: once on, spec false", dominfo(OFF + ONCE_ON), False, ONCE),
    ("2: once on, spec true", dominfo(OFF + ONCE_ON), True, ONCE),
    ("2: both on, spec true", dominfo(ON + ONCE_ON), True, ONCE),
    ("3: both off, spec false", dominfo(OFF + ONCE_OFF), False, None),
    ("3: both off, spec true", dominfo(OFF + ONCE_OFF), True, DIFFERS_ON),
    *(
        (f"4: {label}, spec {str(spec).lower()}", answer, spec, UNREADABLE)
        for label, answer in (
            ("Italian answer", dominfo("Avvio automatico:      abilita\n")),
            ("old yes", dominfo("Autostart: yes\n")),
            ("only the once line", dominfo(ONCE_ON)),
            ("empty answer", ""),
        )
        for spec in (False, True)
    ),
    ("5: no once line, spec false", dominfo(OFF), False, None),
)


def load_tasks(root: Path, loader: DataLoader) -> tuple[dict[str, str], dict[str, Any]]:
    record = named_task(load_condition_input(root, INSPECT, loader), RECORD_NAME)
    verify = named_task(load_condition_input(root, VALIDATE, loader), VERIFY_NAME)
    # A `when`, an ignored error or a loop would make the evaluation below
    # say something the role does not do.
    require(set(record) == {"name", "ansible.builtin.set_fact"}, f"{RECORD_NAME}: keys changed: {sorted(record)}")
    require(set(verify) == {"name", "ansible.builtin.assert"}, f"{VERIFY_NAME}: keys changed: {sorted(verify)}")
    check = verify["ansible.builtin.assert"]
    require(isinstance(check.get("that"), list) and bool(check["that"]), f"{VERIFY_NAME}: no list of conditions")
    require(isinstance(check.get("fail_msg"), str), f"{VERIFY_NAME}: no message")
    return record["ansible.builtin.set_fact"], check


def read_facts(loader: DataLoader, record: dict[str, str], rc: int, stdout: str) -> dict[str, Any]:
    templar = Templar(loader=loader, variables={"guest_dominfo": {"rc": rc, "stdout": stdout}})
    facts = {name: templar.template(expression) for name, expression in record.items()}
    for name, value in facts.items():
        require(isinstance(value, bool), f"{name} is {value!r}, not a boolean")
    return facts


def refusal(loader: DataLoader, check: dict[str, Any], facts: dict[str, Any], autostart: bool) -> str | None:
    """The message the assert would fail with, or None when it passes."""
    variables = {**facts, "guest_plan": {"name": NAME, "autostart": autostart}}
    templar = Templar(loader=loader, variables=variables)
    if all(templar.evaluate_conditional(condition) for condition in check["that"]):
        return None
    return str(templar.template(check["fail_msg"]))


def collect_errors(root: Path = ROOT) -> list[str]:
    loader = DataLoader()
    try:
        record, check = load_tasks(root, loader)
    except (AssertionError, OSError, UnicodeError, yaml.YAMLError, AnsibleError) as exc:
        return [f"tasks rejected: {exc}"]

    errors = []
    for label, answer, autostart, expected in CASES:
        try:
            message = refusal(loader, check, read_facts(loader, record, 0, answer), autostart)
        except (AssertionError, AnsibleError) as exc:
            errors.append(f"{label}: not evaluated: {exc}")
            continue
        if expected is None:
            if message is not None:
                errors.append(f"{label}: expected success, got refusal {message!r}")
        elif message is None:
            errors.append(f"{label}: expected refusal, got success")
        elif message != " ".join(message.split()) or not all(words in message for words in expected):
            errors.append(f"{label}: refused with the wrong words: {message!r}")

    # A domain that is not defined has no autostart, whatever was printed.
    try:
        absent = read_facts(loader, record, 1, dominfo(ON + ONCE_ON))
        if any(absent.values()):
            errors.append(f"not defined: expected only false facts, got {absent}")
    except (AssertionError, AnsibleError) as exc:
        errors.append(f"not defined: not evaluated: {exc}")
    return errors


def main() -> int:
    errors = collect_errors()
    require(not errors, "\n".join(errors))
    print("Guest autostart contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
