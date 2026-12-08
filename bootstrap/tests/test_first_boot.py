# SPDX-License-Identifier: GPL-3.0-or-later
"""The first start's apply, without Ansible, a display or root."""

import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import first_boot  # noqa: E402

PREFLIGHT = """
PLAY [Check the host] **********************************************************

TASK [Gathering Facts] *********************************************************
ok: [localhost]

TASK [hardware_probe : Select the physical host profile] ***********************
ok: [localhost]

PLAY RECAP *********************************************************************
localhost                  : ok=2    changed=0    unreachable=0    failed=0    skipped=0    rescued=0    ignored=0
"""

REFUSED = """
TASK [hardware_probe : Select the physical host profile] ***********************
fatal: [localhost]: FAILED! => {"changed": false, "msg": "No host profile matches the PCI IDs 10de:2520, 10de:228e."}

PLAY RECAP *********************************************************************
localhost                  : ok=1    changed=0    unreachable=0    failed=1    skipped=0    rescued=0    ignored=0
"""

PLATFORM = """
TASK [base : Install the packages] *********************************************
changed: [localhost]

PLAY RECAP *********************************************************************
localhost                  : ok=9    changed={changed}    unreachable=0    failed=0    skipped=1    rescued=0    ignored=0
"""


class FakeProcess:
    def __init__(self, output, rc):
        self.stdout = io.StringIO(output)
        self.rc = rc

    def wait(self):
        return self.rc


def fake_popen(outputs):
    calls = []

    def popen(argv, **kwargs):
        calls.append((argv, kwargs["cwd"], kwargs["env"]))
        output, rc = outputs.pop(0)
        return FakeProcess(output, rc)

    return popen, calls


class Parsing(unittest.TestCase):
    def test_task_recap_and_failure_lines(self):
        self.assertEqual(first_boot.task_name("TASK [hardware_probe : Select the profile] ****"), "Select the profile")
        self.assertEqual(first_boot.task_name("TASK [Gathering Facts] ****"), "Gathering Facts")
        self.assertIsNone(first_boot.task_name("ok: [localhost]"))
        self.assertEqual(first_boot.recap("localhost                  : ok=23   changed=4    unreachable=0    "
                                          "failed=1    skipped=4"),
                         {"ok": 23, "changed": 4, "unreachable": 0, "failed": 1})
        line = 'fatal: [localhost]: FAILED! => {"changed": false, "msg": "Il disco \\"vda\\" manca."}'
        self.assertEqual(first_boot.failure_message(line), 'Il disco "vda" manca.')
        self.assertIsNone(first_boot.failure_message("changed: [localhost]"))

    def test_a_failure_printed_over_several_lines_gives_its_msg(self):
        failures = first_boot.Failures()
        for line in [
            'fatal: [localhost]: FAILED! => {',
            '    "assertion": "checkout_stat.stat.exists | default(false)",',
            '    "changed": false,',
            '    "msg": "The checkout must contain tools/hyperlabctl/bin/hyperlabctl."',
            '}',
            'PLAY RECAP ****',
            'fatal: [localhost]: FAILED! => {"changed": false, "msg": "Short."}',
        ]:
            failures.feed(line)
        self.assertEqual(failures.messages,
                         ["The checkout must contain tools/hyperlabctl/bin/hyperlabctl.", "Short."])

    def test_progress_moves_forward_and_stays_inside_each_phase(self):
        values = [first_boot.overall("preflight", 0), first_boot.overall("preflight", 500),
                  first_boot.overall("platform", 0), first_boot.overall("platform", 220),
                  first_boot.overall("platform", 10_000), first_boot.overall("verify", 0)]
        self.assertEqual(values, sorted(values))
        self.assertLess(first_boot.overall("platform", 10_000), first_boot.overall("verify", 0))
        self.assertLess(first_boot.overall("verify", 10_000), 1.0)


class Apply(unittest.TestCase):
    def run_apply(self, outputs, online=(True,)):
        answers = list(online)
        with tempfile.TemporaryDirectory() as temp:
            state = first_boot.State("it", path=Path(temp) / "state.json")
            popen, calls = fake_popen(list(outputs))
            log = io.StringIO()
            ok = first_boot.apply_all({"checkout": "/home/anna/Custosphera"}, state, log, popen=popen,
                                      is_online=lambda: answers.pop(0) if len(answers) > 1 else answers[0],
                                      sleep=lambda _s: None)
            written = json.loads(state.path.read_text())
        return ok, written, calls, log.getvalue()

    def test_preflight_then_the_platform_twice(self):
        ok, state, calls, log = self.run_apply(
            [(PREFLIGHT, 0), (PLATFORM.format(changed=31), 0), (PLATFORM.format(changed=0), 0)],
            online=(False, False, True))
        self.assertTrue(ok)
        self.assertEqual([argv[-1] for argv, _cwd, _env in calls],
                         ["playbooks/preflight.yml", "playbooks/v1-host.yml", "playbooks/v1-host.yml"])
        self.assertTrue(all(cwd == Path("/home/anna/Custosphera") for _argv, cwd, _env in calls))
        self.assertEqual(calls[0][2]["GIT_CONFIG_VALUE_0"], "*")
        self.assertEqual((state["result"], state["fraction"], state["changed"]), ("done", 1.0, 0))
        self.assertIn("ansible-playbook -i inventory.ini playbooks/preflight.yml", log)

    def test_a_refused_preflight_stops_with_its_reason(self):
        ok, state, calls, _log = self.run_apply([(REFUSED, 2)])
        self.assertFalse(ok)
        self.assertEqual(len(calls), 1)
        self.assertEqual((state["result"], state["phase"]), ("failed", "preflight"))
        self.assertEqual(state["error"], "No host profile matches the PCI IDs 10de:2520, 10de:228e.")
        self.assertIn("TASK [hardware_probe : Select the physical host profile] "
                      "***********************", state["tail"])

    def test_a_second_pass_that_still_changes_is_reported(self):
        ok, state, _calls, log = self.run_apply(
            [(PREFLIGHT, 0), (PLATFORM.format(changed=31), 0), (PLATFORM.format(changed=2), 0)])
        self.assertTrue(ok)
        self.assertEqual(state["changed"], 2)
        self.assertIn("The second pass changed 2 items", log)

    def test_the_restart_starts_the_same_disk_again(self):
        with tempfile.TemporaryDirectory() as temp:
            efivars = Path(temp)
            g = first_boot.EFI_GLOBAL
            self.assertFalse(first_boot.restart_from_this_disk(efivars))
            (efivars / f"BootCurrent-{g}").write_bytes(bytes([6, 0, 0, 0, 5, 0]))
            self.assertTrue(first_boot.restart_from_this_disk(efivars))
            self.assertEqual((efivars / f"BootNext-{g}").read_bytes(), bytes([7, 0, 0, 0, 5, 0]))

    def test_the_countdown_says_one_second_and_many_seconds(self):
        italian = first_boot.TEXT["it"]
        self.assertTrue(first_boot.done_body(italian, 1).startswith("Riavvio tra 1 secondo."))
        self.assertTrue(first_boot.done_body(italian, 20).startswith("Riavvio tra 20 secondi."))
        self.assertTrue(first_boot.done_body(first_boot.TEXT["en"], 1).startswith("Restarting in 1 second."))

    def test_texts_match_between_languages(self):
        italian, english = first_boot.TEXT["it"], first_boot.TEXT["en"]
        self.assertEqual(set(italian), set(english))
        self.assertEqual(set(italian["phases"]), set(first_boot.PHASES))
        self.assertEqual(set(english["phases"]), set(first_boot.PHASES))


if __name__ == "__main__":
    unittest.main()
