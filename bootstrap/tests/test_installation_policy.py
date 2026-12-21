# SPDX-License-Identifier: GPL-3.0-or-later
"""Only the reviewed files may decide which laptop is on the other side."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from installer_fixtures import FLAG, observe, planning, write_computer  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
EXPORT = ROOT / "bootstrap/iso/live-installer/platform-files.py"
RULE = Path("roles/hardware_probe/filter_plugins/host_profiles.py")
PROFILES = Path("group_vars/all/hardware.yml")


class Policy(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bus = write_computer(self.root / "bus", cmdline=FLAG)
        self.marker = self.root / "executed"

    def checkout(self, name: str) -> Path:
        root = self.root / name
        for path in (RULE, PROFILES):
            (root / path).parent.mkdir(parents=True)
            shutil.copyfile(ROOT / path, root / path)
        return root

    def export(self, checkout: Path, destination: Path, *args: Path, env=None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-I", EXPORT, checkout, destination, *args],
                              env=env, capture_output=True, text=True, check=False)

    def refuse(self, checkout: Path, medium: Path) -> None:
        with patch.object(planning, "CHECKOUT", checkout), patch.object(planning, "MEDIUM_PLATFORM", medium):
            observed = observe(self.bus)
            self.assertFalse(self.marker.exists(), "executed a substituted rule")
            self.assertIsNone(observed["host_profile"])
            self.assertFalse(planning.installable(planning.hardware_support(observed)))

    def instrument(self, rule: Path) -> None:
        with rule.open("a", encoding="utf-8") as stream:
            stream.write(f"\nfrom pathlib import Path\nPath({str(self.marker)!r}).touch()\n")

    def redirect(self, path: Path) -> None:
        other = path.with_name("redirected")
        path.rename(other)
        path.symlink_to(other)

    def test_redirected_checkout_inputs_never_run_or_export(self) -> None:
        for index, relative in enumerate((RULE, PROFILES, RULE.parent, PROFILES.parent)):
            with self.subTest(path=relative):
                checkout = self.checkout(str(index))
                self.instrument(checkout / RULE)
                self.redirect(checkout / relative)
                result = self.export(checkout, checkout / "out")
                self.assertFalse(self.marker.exists(), "exporter executed an untrusted rule")
                self.assertNotEqual(result.returncode, 0)
                self.refuse(checkout, checkout / "bootstrap/platform")

    def test_redirected_or_ambiguous_live_policy_never_runs(self) -> None:
        checkout = self.checkout("checkout")
        for index, name in enumerate(("host_profiles.py", "hardware.json", ".", "both")):
            with self.subTest(name=name):
                platform = self.root / str(index) / "platform"
                self.assertEqual(self.export(checkout, platform).returncode, 0)
                self.instrument(platform / "host_profiles.py")
                if name != "both":
                    self.redirect(platform / name)
                self.refuse(checkout if name == "both" else self.root / "absent", platform)

    def test_a_policy_file_with_a_second_name_never_runs_or_exports(self) -> None:
        # A second hard link lets another directory entry rewrite the policy.
        for index, relative in enumerate((RULE, PROFILES)):
            with self.subTest(path=relative):
                checkout = self.checkout(f"named{index}")
                self.instrument(checkout / RULE)
                os.link(checkout / relative, checkout / "second-name")
                result = self.export(checkout, checkout / "out")
                self.assertFalse(self.marker.exists(), "exporter executed an untrusted rule")
                self.assertNotEqual(result.returncode, 0)
                self.refuse(checkout, checkout / "bootstrap/platform")
        checkout = self.checkout("checkout")
        for name in ("host_profiles.py", "hardware.json"):
            with self.subTest(name=name):
                platform = self.root / name / "platform"
                self.assertEqual(self.export(checkout, platform).returncode, 0)
                self.instrument(platform / "host_profiles.py")
                os.link(platform / name, platform.parent / "second-name")
                self.refuse(self.root / "absent", platform)

    def test_duplicate_json_key_cannot_replace_the_required_pair(self) -> None:
        platform = self.root / "platform"
        self.assertEqual(self.export(self.checkout("checkout"), platform).returncode, 0)
        profiles = platform / "hardware.json"
        data = json.loads(profiles.read_text())
        data["host_profiles"]["nitro-3060"]["vfio_ids"] = ["10de:2520", "10de:9999"]
        profiles.write_text(json.dumps(data).replace(
            '"10de:9999"]', '"10de:9999"], "vfio_ids": ["10de:2520", "10de:228e"]'))
        self.refuse(self.root / "absent", platform)

    def test_the_build_refuses_policy_different_from_the_bundle(self) -> None:
        # HEAD and the disposable copy share objects only. No refs or index are changed.
        checkout = self.checkout("checkout")
        bundle = self.root / "custosphera.bundle"
        subprocess.run(["git", "-C", ROOT, "bundle", "create", bundle, "-1", "HEAD"], check=True)
        git_dir = subprocess.check_output(["git", "-C", ROOT, "rev-parse", "--absolute-git-dir"], text=True).strip()
        env = {**os.environ, "GIT_DIR": git_dir, "GIT_WORK_TREE": str(checkout)}
        # Give the real build a small bundle, without packing the entire history.
        packages = self.root / "packages"
        packages.mkdir()
        git = self.root / "git"
        git.write_text("""#!/bin/sh
if [ "$3 $4" = "bundle create" ]; then
    cp "$FIXTURE_BUNDLE" "$5"
else
    exec "$REAL_GIT" "$@"
fi
""")
        git.chmod(0o755)
        env.update(PATH=f"{self.root}:{env['PATH']}", REAL_GIT=shutil.which("git"), FIXTURE_BUNDLE=str(bundle))
        build = ["bash", EXPORT.with_name("build"), self.root, self.root, packages, self.root / "out", self.root]
        for path in (RULE, PROFILES):
            (checkout / path).write_bytes(subprocess.check_output(["git", "-C", ROOT, "show", f"HEAD:{path}"]))
        for path in (PROFILES, RULE):
            original = (checkout / path).read_bytes()
            if path == RULE:
                self.instrument(checkout / path)
            else:
                (checkout / path).write_bytes(original.replace(b"10de:228e", b"10de:8888"))
            with self.subTest(path=path):
                result = subprocess.run(build, env=env, capture_output=True, text=True, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("differs from the bundle", result.stderr)
                self.assertFalse(self.marker.exists())
            (checkout / path).write_bytes(original)
        self.assertEqual(self.export(checkout, self.root / "out", bundle, env=env).returncode, 0)
        # The output directory is the build's own: however it is spelled, the
        # build resolves it before the export looks for a redirection. The
        # fixture has no packages, so the step after the export stops it.
        (self.root / "sub").mkdir()
        (self.root / "link").symlink_to(self.root / "sub")
        for spelled, real in ((self.root / "sub/../indirect", self.root / "indirect"),
                              (self.root / "link/linked", self.root / "sub/linked")):
            with self.subTest(out=spelled):
                build[5] = spelled
                result = subprocess.run(build, env=env, capture_output=True, text=True, check=False)
                self.assertNotIn("Redirected", result.stderr)
                self.assertIn("132 reviewed packages", result.stderr)
                self.assertEqual(json.loads((real / "platform/hardware.json").read_text()),
                                 json.loads((self.root / "out/hardware.json").read_text()))


if __name__ == "__main__":
    unittest.main()
