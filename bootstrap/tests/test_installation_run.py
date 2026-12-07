# SPDX-License-Identifier: GPL-3.0-or-later
"""The graphical installer's execution path, against a fake bootstrap."""

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import installation_run as run  # noqa: E402

FAKE_BOOTSTRAP = r'''#!/usr/bin/env bash
# Reads the answers like the real bootstrap and reports through fd 3.
set -u
printf '%s\n' "$@" > "$OUT/argv"
env > "$OUT/env"
ls -l /proc/$$/fd > "$OUT/fds"
read -r disk; read -r p1; read -r p2; read -r r1; read -r r2; read -r u1; read -r u2
printf '%s|%s|%s|%s|%s|%s|%s\n' "$disk" "$p1" "$p2" "$r1" "$r2" "$u1" "$u2" > "$OUT/stdin"
for stage in check-privileges partition-target install-packages; do
	printf '{"version":1,"stage":"%s","state":"started","exit_code":0}\n' "$stage" >&3
	echo "working on $stage"
	printf '{"version":1,"stage":"%s","state":"completed","exit_code":0}\n' "$stage" >&3
done
echo 'not json' >&3
exit "${FAKE_EXIT:-0}"
'''


class Answers(unittest.TestCase):
    def test_problems_are_reported_in_order(self):
        good = ["/dev/vda", "/dev/vda", "long enough", "long enough", "sid", "pw", "pw", "pw", "pw"]
        self.assertIsNone(run.answer_problem(*good))
        cases = {
            0: ("", "confirm_mismatch"), 1: ("/dev/vdb", "confirm_mismatch"),
            2: ("short", "passphrase_short"), 3: ("long enougX", "passphrase_mismatch"),
            4: ("Sid", "user_invalid"), 5: ("", "password_empty"), 6: ("pX", "password_mismatch"),
            8: ("pX", "password_mismatch"),
        }
        for index, (value, expected) in cases.items():
            answers = list(good)
            answers[index] = value
            self.assertEqual(run.answer_problem(*answers), expected, index)
        accented = list(good)
        accented[2] = accented[3] = "perché sì sempre"
        self.assertEqual(run.answer_problem(*accented), "passphrase_ascii")
        root = list(good)
        root[4] = "root"
        self.assertEqual(run.answer_problem(*root), "user_invalid")

    def test_answer_stream_order(self):
        self.assertEqual(run.answer_bytes("/dev/vda", "luks", "root", "user").decode().splitlines(),
                         ["/dev/vda", "luks", "luks", "root", "root", "user", "user"])

    def test_events_and_progress(self):
        self.assertIsNone(run.parse_event(b"nope"))
        self.assertIsNone(run.parse_event(b'{"version":2,"stage":"x","state":"started"}'))
        event = run.parse_event(b'{"version":1,"stage":"partition-target","state":"failed","exit_code":3}')
        self.assertEqual(event["exit_code"], 3)
        self.assertEqual(run.progress(set()), 0)
        self.assertEqual(run.progress(set(run.STAGES)), 1)


class Execution(unittest.TestCase):
    def execute(self, exit_code=0):
        temp = Path(tempfile.mkdtemp())
        self.addCleanup(subprocess.run, ["rm", "-rf", str(temp)])
        script = temp / "bootstrap"
        script.write_text(FAKE_BOOTSTRAP)
        script.chmod(0o700)
        events, lines, finished = [], [], threading.Event()
        result = {}

        def on_exit(code):
            result["code"] = code
            finished.set()

        installer = run.InstallRun(
            {"schema": "fixture"}, "/dev/vda", "sid", "luks secret", "root secret", "user secret",
            events.append, lines.append, on_exit, share=temp, run_dir=temp / "run",
            command=["bash", str(script)], extra_env={"OUT": str(temp), "FAKE_EXIT": str(exit_code)})
        installer.start()
        self.assertTrue(finished.wait(20))
        return temp, events, lines, result["code"], installer

    def test_secrets_only_travel_on_stdin(self):
        temp, events, lines, code, installer = self.execute()
        self.assertEqual(code, 0)
        self.assertEqual((temp / "stdin").read_text().strip(),
                         "/dev/vda|luks secret|luks secret|root secret|root secret|user secret|user secret")
        argv = (temp / "argv").read_text()
        environment = (temp / "env").read_text()
        for secret in ("luks secret", "root secret", "user secret"):
            self.assertNotIn(secret, argv)
            self.assertNotIn(secret, environment)
            self.assertNotIn(secret, installer.log_path.read_text())
        self.assertEqual(argv.splitlines()[-3:], ["--reviewed-plan", str(temp / "run/plan.json"), "--single-disk"])
        self.assertIn("DRY_RUN=0", environment)
        self.assertIn("TARGET_ADMIN_USER=sid", environment)
        self.assertIn("TARGET_KEYMAP=it", environment)
        plan = temp / "run/plan.json"
        self.assertEqual(stat.S_IMODE(plan.stat().st_mode), 0o600)
        self.assertEqual(json.loads(plan.read_text()), {"schema": "fixture"})
        self.assertEqual([(e["stage"], e["state"]) for e in events][:2],
                         [("check-privileges", "started"), ("check-privileges", "completed")])
        self.assertEqual(len(events), 6)
        self.assertIn("working on install-packages", lines)
        self.assertEqual(stat.S_IMODE(installer.log_path.stat().st_mode), 0o600)

    def test_failure_code_reaches_the_interface(self):
        _, events, _, code, _ = self.execute(exit_code=7)
        self.assertEqual(code, 7)
        self.assertEqual(len(events), 6)


class Wipe(unittest.TestCase):
    def runner(self, listing):
        calls = []

        def fake(command, **_):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, stdout=listing, stderr="")
        return calls, fake

    def test_wipe_requires_the_typed_path_and_an_idle_disk(self):
        calls, fake = self.runner("/dev/vda disk \n/dev/vda1 part \n/dev/vda2 part \n")
        with self.assertRaisesRegex(ValueError, "confirm_mismatch"):
            run.wipe_disk("/dev/vda", "/dev/vdb", runner=fake)
        self.assertEqual(calls, [])
        run.wipe_disk("/dev/vda", "/dev/vda", runner=fake)
        wiped = [call[-1] for call in calls if call[0] == "wipefs"]
        self.assertEqual(wiped, ["/dev/vda2", "/dev/vda1", "/dev/vda"])
        self.assertIn(["sgdisk", "--zap-all", "/dev/vda"], calls)

        for listing in ("/dev/vda disk \n/dev/vda1 part /boot\n",
                        "/dev/vda disk \n/dev/vda1 part \n/dev/mapper/old crypt \n"):
            calls, fake = self.runner(listing)
            with self.assertRaisesRegex(ValueError, "in_use"):
                run.wipe_disk("/dev/vda", "/dev/vda", runner=fake)
            self.assertFalse(any(call[0] in {"wipefs", "sgdisk"} for call in calls))


class Network(unittest.TestCase):
    def test_iwd_profile_names(self):
        self.assertEqual(run.iwd_profile_name("Casa Riri", "psk"), "Casa Riri.psk")
        self.assertEqual(run.iwd_profile_name("Wi-Fi è", "psk"), "=" + "Wi-Fi è".encode().hex() + ".psk")

    def test_psk_file_is_private(self):
        with tempfile.TemporaryDirectory() as temp:
            path = run.write_psk("Casa", "abcdefgh", storage=Path(temp) / "iwd")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(path.read_text(), "[Security]\nPassphrase=abcdefgh\n")
            with self.assertRaises(ValueError):
                run.write_psk("Casa", "short", storage=Path(temp))


class Finalize(unittest.TestCase):
    def test_guide_is_written_for_the_user_without_a_repository(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "etc").mkdir()
            (root / "home/sid").mkdir(parents=True)
            (root / "var/log").mkdir(parents=True)
            uid, gid = os.getuid(), os.getgid()
            (root / "etc/passwd").write_text(f"root:x:0:0::/root:/bin/bash\nsid:x:{uid}:{gid}::/home/sid:/bin/bash\n")
            log = root / "install.log"
            log.write_text("fixture log\n")
            iwd = root / "live-iwd"
            iwd.mkdir()
            (iwd / "Casa.psk").write_text("[Security]\nPassphrase=abcdefgh\n")
            (iwd / "ignored.txt").write_text("x")
            warnings = run.finalize_target("sid", mount_root=root, share=root / "empty", log_path=log,
                                           iwd_storage=iwd)
            copied = root / "var/lib/iwd/Casa.psk"
            self.assertEqual(stat.S_IMODE(copied.stat().st_mode), 0o600)
            self.assertFalse((root / "var/lib/iwd/ignored.txt").exists())
            self.assertEqual(warnings, ["repository_missing"])
            guide = (root / "home/sid/PRIMI-PASSI.md").read_text()
            self.assertIn("playbooks/preflight.yml", guide)
            self.assertEqual((root / "var/log/custosphera-install.log").read_text(), "fixture log\n")
            self.assertEqual(run.finalize_target("nobody", mount_root=root, share=root, iwd_storage=iwd),
                             ["home_missing"])


if __name__ == "__main__":
    unittest.main()
