# SPDX-License-Identifier: GPL-3.0-or-later
"""An unsupported computer sees one page, and nothing on it can reach a disk.

The whole guided installer runs against a GTK made of plain objects. Its real
wipe and its real runner sit behind a subprocess that records every command,
so a path that partitions, formats or encrypts shows up whatever starts it.
The supported computer walks the same harness to the end: it proves that the
recorder sees those calls when they do happen."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_gtk  # noqa: E402
from installer_fixtures import (  # noqa: E402
    DISK, FLAG, GB, NITRO, VIRTUAL_MACHINE, disk, observe, planning, write_computer,
)

import installation_run as run  # noqa: E402

wizard = fake_gtk.load("wizard_without_a_display",
                       Path(__file__).resolve().parents[1] / "tools/installation_wizard.py")
WRITES = {"wipefs", "sgdisk", "parted", "cryptsetup", "mkfs.fat", "mkfs.btrfs", "dd", "blockdev", "bash", "sh"}
ITALIAN = "Modalità di prova: hardware non supportato"
ENGLISH = "Test mode: unsupported hardware"


class Now:
    """A thread that has already finished when start() returns."""

    def __init__(self, target, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


class Installation:
    """Stands in for the bootstrap: one that succeeds, or fails, at once."""

    def __init__(self, code, started):
        self.code, self.started = code, started

    def __call__(self, plan, path, *_answers):
        on_exit = _answers[-1]
        self.started.append(path)
        this = self

        class Run:
            log_path = None

            def start(self):
                on_exit(this.code)
        return Run()


class Installer(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.temp)
        self.commands, self.installed, self.observations = [], [], []
        self.refusal_only = False
        language = patch.dict(os.environ, LANG="it_IT.UTF-8")
        language.start()
        self.addCleanup(language.stop)
        for target, name, value in ((wizard, "Thread", Now), (subprocess, "run", self.command),
                                    (subprocess, "Popen", self.command)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def command(self, argv, **_options):
        argv = [str(item) for item in argv]
        if self.refusal_only and argv not in (["systemctl", "reboot"], ["systemctl", "poweroff"]):
            self.fail(f"unexpected command on the refusal page: {argv}")
        self.commands.append(argv)
        listing = f"{argv[-1]} disk \n" if argv[:2] == ["lsblk", "-nrpo"] else ""
        return subprocess.CompletedProcess(argv, 0, stdout=listing, stderr="")

    def writes(self):
        return [argv for argv in self.commands if WRITES & {Path(item).name for item in argv}] + self.installed

    def computer(self, name, disks=None, **facts):
        root = self.temp / name
        root.mkdir()
        # The fixture's own discovery needs no command.
        return observe(write_computer(root, **facts), disks or [disk(layout=True)])

    def open(self, observed, later=None, code=0):
        def rediscover():
            now = later or observed
            if any(argv[0] == "sgdisk" for argv in self.commands):
                now = {**now, "storage": [{**item, "contains_layout": False, "partitions": [], "partition_count": 0,
                                           "partition_table": None} for item in now["storage"]]}
            self.observations.append(now)
            return now

        return wizard.Wizard(
            None, observed, wifi_factory=self.no_wifi, online=lambda _timeout: True,
            wipe=lambda path, confirmation: run.wipe_disk(path, confirmation, runner=self.command),
            installer=Installation(code, self.installed), rediscover=rediscover,
            finalize=lambda _user, **_options: [], release=lambda: True, boot_disk=lambda: None,
            describe=lambda _path: ("Disk", "nvme"), boot_next=lambda _disk: True, boot_entry=lambda _disk: 1)

    @staticmethod
    def no_wifi():
        raise OSError

    @staticmethod
    def texts(window):
        return [widget.properties["label"] for widget in window.walk() if widget.properties.get("label")]

    @staticmethod
    def buttons(window):
        return [widget for widget in window.walk() if isinstance(widget, fake_gtk.Button)]

    def button(self, window, text):
        return next(button for button in self.buttons(window)
                    if text in [widget.properties.get("label") for widget in button.walk()])

    def install(self, window, seen=lambda _name: None):
        """Walk every page to the end, as a person does."""
        text = window.t
        page = window.stack.get_visible_child_name
        for name, label in (("welcome", text["start"]), ("network", text["next"]), ("disk", text["next"]),
                            ("account", text["next"]), ("summary", text["install"])):
            self.assertEqual(page(), name)
            seen(name)
            if name == "disk":
                row, = [row for row in window.disk_list.children if row.get_activatable()]
                window.disk_list.select_row(row)
            if name == "account":
                for key in ("password", "password2", "passphrase", "passphrase2"):
                    window.entries[key].set_text("long enough")
            if name == "summary":
                next(item for item in window.walk() if isinstance(item, fake_gtk.CheckButton)).click()
            self.button(window, label).click()
        seen(page())


class Refused(Installer):
    def assert_refused(self, window):
        self.assertEqual(window.stack.get_visible_child_name(), "unsupported")
        self.assertIn(window.t["unsupported_title"], self.texts(window))
        self.assertEqual(self.writes(), [])

    def test_the_page_says_what_is_missing_and_what_to_do(self):
        window = self.open(self.computer("m", pci=NITRO[:3]))
        self.assert_refused(window)
        text = "\n".join(self.texts(window))
        for part in ("Questo computer non è supportato", "Acer Nitro 5 / RTX 3060 Mobile", "10de:228e",
                     "non è stato scritto", "Acer Predator Helios 300"):
            self.assertIn(part, text)
        self.assertNotIn("10de:2520", text)
        self.button(window, "English").click()
        text = "\n".join(self.texts(window))
        self.assertIn("This computer is not supported", text)
        self.assertIn("10de:228e", text)
        self.assertNotIn("Questo computer", text)

    def test_every_reason_has_words_in_both_languages(self):
        for index, facts in enumerate(({"pci": VIRTUAL_MACHINE}, {"pci": (*NITRO, "10de:2520")}, {"uefi": False},
                                       {"secure_boot": True}, {"secure_boot": None}, {"memory_mib": 4096},
                                       {"disks": [disk(size=64 * GB)]})):
            observed = self.computer(str(index), **facts)
            problems = planning.hardware_support(observed)["problems"]
            self.assertEqual(len(problems), 1)
            self.assertEqual(set(wizard.TEXT["it"]["unsupported"]), set(wizard.TEXT["en"]["unsupported"]))
            for language in ("it", "en"):
                window = self.open(observed)
                window.lang = language
                window.relanguage()
                reason, advice = window.problem_text(problems[0])
                self.assertNotIn("{", reason + advice)
                self.assertIn(reason, self.texts(window))
                self.assertIn(advice, self.texts(window))
        self.assertIn("4 GiB", window_text := "\n".join(
            self.texts(self.open(self.computer("small", memory_mib=4096)))))
        self.assertIn("8 GiB", window_text)

    def test_no_button_and_no_step_reaches_a_disk(self):
        self.refusal_only = True
        for index, pci in enumerate((VIRTUAL_MACHINE, NITRO[:3], (*NITRO[:2], NITRO[3]))):
            with self.subTest(pci=pci):
                self.commands.clear()
                self.observations.clear()
                self.exercise_refusal(self.computer(str(index), pci=pci))

    def exercise_refusal(self, observed):
        window = self.open(observed)
        self.assert_refused(window)
        self.assertNotIn("disk", window.stack.names)
        pressed = 0
        for _round in range(3):
            for index in range(len(self.buttons(window))):
                buttons = self.buttons(window)
                if index < len(buttons):
                    buttons[index].click()
                    pressed += 1
                    self.assert_refused(window)
        self.assertGreaterEqual(pressed, 9)
        self.assertGreaterEqual(len(self.observations), 1)
        self.assertEqual([argv for argv in self.commands if argv[0] == "systemctl"][:2],
                         [["systemctl", "poweroff"], ["systemctl", "reboot"]])
        # Not by the hidden bar, a key press or a late call either.
        window.disk_path = DISK
        window.values.update(confirm=DISK, password="p", password2="p", passphrase="long enough",
                             passphrase2="long enough")
        window.next.sensitive = True
        window.next.click()
        window.advance()
        window.back.click()
        for index in range(len(wizard.STEPS)):
            window.go(index)
            self.assert_refused(window)
        window.begin_install()
        self.assert_refused(window)
        window.poll()
        self.assert_refused(window)

    def test_the_worker_reads_the_computer_again_before_the_wipe(self):
        window = self.open(self.computer("nitro"), later=self.computer("changed", pci=NITRO[:3]))
        self.install(window)
        self.assertEqual(window.stack.get_visible_child_name(), "failed")
        self.assertEqual(self.writes(), [])
        self.button(window, window.t["retry"]).click()
        self.assert_refused(window)

    def test_the_page_does_not_deny_an_earlier_attempt_that_wrote(self):
        window = self.open(self.computer("nitro"), code=1)
        self.install(window)
        self.assertEqual(window.stack.get_visible_child_name(), "failed")
        window.deps["rediscover"] = lambda: self.computer("changed", pci=NITRO[:3])
        self.button(window, window.t["retry"]).click()
        self.assertEqual(window.stack.get_visible_child_name(), "unsupported")
        texts = self.texts(window)
        self.assertIn(window.t["unsupported_written"], texts)
        for untrue in ("unsupported_body", "unsupported_leave"):
            self.assertNotIn(window.t[untrue], texts)

    def test_checking_again_opens_the_first_page_of_a_supported_computer(self):
        window = self.open(self.computer("bios", secure_boot=True), later=self.computer("nitro"))
        self.assert_refused(window)
        self.button(window, window.t["check_again"]).click()
        self.assertEqual(len(self.observations), 1)
        self.assertEqual(window.stack.get_visible_child_name(), "welcome")
        self.install(window)
        self.assertEqual(self.installed, [DISK])

    def test_a_rescan_that_finds_an_unsupported_computer_leaves_the_disk_page(self):
        window = self.open(self.computer("nitro"), later=self.computer("changed", pci=NITRO[:3]))
        self.button(window, window.t["start"]).click()
        self.button(window, window.t["next"]).click()
        self.button(window, window.t["disk_rescan"]).click()
        self.assert_refused(window)


class Allowed(Installer):
    def warnings(self, window):
        labels = [widget for widget in window.walk() if widget.get_text() in (ITALIAN, ENGLISH)]
        for widget in labels:
            self.assertIn("wz-test-line", widget.css_classes)
        return [widget.get_text() for widget in labels]

    def test_a_supported_laptop_installs_as_before(self):
        window = self.open(self.computer("nitro"))
        shown = []
        self.install(window, lambda name: shown.append((name, self.warnings(window))))
        self.assertEqual(shown, [(name, []) for name in (*wizard.STEPS[:5], "done")])
        # The recorder sees the wipe and the bootstrap when they do run.
        self.assertIn(["sgdisk", "--zap-all", DISK], self.writes())
        self.assertEqual(self.installed, [DISK])

    def test_the_flag_goes_on_with_the_warning_on_every_page(self):
        observed = self.computer("vm", [disk(size=40 * GB, layout=True)], pci=VIRTUAL_MACHINE, cmdline=FLAG,
                                 memory_mib=4096, secure_boot=None)
        for code, last in ((0, "done"), (1, "failed")):
            with self.subTest(last=last):
                window = self.open(observed, code=code)
                shown = []
                original = window.install_worker

                def worker(*args, window=window, shown=shown, original=original):
                    shown.append((window.stack.get_visible_child_name(), self.warnings(window)))
                    return original(*args)

                window.install_worker = worker
                self.install(window, lambda name, shown=shown, window=window: shown.append(
                    (name, self.warnings(window))))
                self.assertEqual(shown, [(name, [ITALIAN]) for name in (*wizard.STEPS, last)])
        self.assertEqual(self.installed, [DISK] * 2)
        window = self.open(observed)
        self.button(window, "English").click()
        self.assertEqual(self.warnings(window), [ENGLISH])

    def test_the_warning_is_red(self):
        window = self.open(self.computer("vm", pci=VIRTUAL_MACHINE, cmdline=FLAG))
        self.assertEqual(window.test_line.get_text(), ITALIAN)
        self.assertIn("wz-test-line", window.test_line.css_classes)
        style = Path(wizard.__file__).with_suffix(".css").read_text()
        self.assertRegex(style, r"\.wz-test-line \{[^}]*background-color: #b3261e;")


if __name__ == "__main__":
    unittest.main()
