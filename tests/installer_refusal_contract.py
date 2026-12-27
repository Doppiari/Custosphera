#!/usr/bin/env python3
"""The installer's own tests run wherever the platform's checks run.

`bootstrap/verify.sh` runs them for the installer alone. What they prove is
a promise of the whole platform: a supported laptop is named and may go on,
an unsupported computer sees one page from which nothing reaches a disk, and
the test flag shows its warning on every page. A battery that never ran them
would stay green with the refusal page's guard removed, so this contract
runs them from the repository root too, without a display and without
privilege.

They are discovered the way `bootstrap/verify.sh` discovers them. A test may
be left to that script alone only when it needs something a tree exported
with `git archive` does not carry, and is then named below with what it
needs. None is: such a tree carries everything the tests read.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = ROOT / "bootstrap"
PATTERN = "test_installation_*.py"
LEFT_TO_THE_INSTALLER: set[str] = set()
# The promises, by the test that carries each. A renamed or deleted test must
# not leave this contract green on whatever is left.
REQUIRED = {
    "test_installation_support.Support.test_a_supported_laptop_is_named_and_its_disk_can_be_reviewed",
    "test_installation_support.Support.test_a_missing_device_is_named_and_the_review_refuses",
    "test_installation_support.Medium.test_the_image_embeds_the_exported_policy",
    "test_installation_support.Medium.test_a_bundle_that_cannot_be_cloned_is_refused_twice",
    "test_installation_refusal.Refused.test_no_button_and_no_step_reaches_a_disk",
    "test_installation_refusal.Busy.test_a_target_the_bootstrap_would_refuse_is_never_erased",
    "test_installation_refusal.Allowed.test_the_flag_goes_on_with_the_warning_on_every_page",
    "test_installation_run.RealListing.test_the_real_listing_of_a_partitioned_disk_reaches_the_wipe",
    # Both copy the installer's avatar from the tree. They were once left to
    # the installer's script, while every export lacked that file.
    "test_installation_run.FirstBoot.test_the_first_start_is_left_enabled_with_its_settings",
    "test_installation_support.Medium.test_the_image_carries_the_platform_files",
}
RUNNER = """
import json, sys, unittest

def tests(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from tests(item)
        else:
            yield item

left = set(json.loads(sys.argv[2]))
found = list(tests(unittest.defaultTestLoader.discover("tests", sys.argv[1])))
chosen = [test for test in found if test.id() not in left]
result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(unittest.TestSuite(chosen))
unfinished = {test.id() for test, _text in (*result.failures, *result.errors, *result.skipped)}
print(json.dumps({
    "found": sorted(test.id() for test in found),
    "passed": sorted(test.id() for test in chosen if test.id() not in unfinished),
    "skipped": sorted(test.id() for test, _reason in result.skipped),
    "successful": result.wasSuccessful(),
}))
"""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"installer refusal contract: {message}")


def main() -> None:
    result = subprocess.run([sys.executable, "-B", "-c", RUNNER, PATTERN, json.dumps(sorted(LEFT_TO_THE_INSTALLER))],
                            cwd=BOOTSTRAP, capture_output=True, text=True, check=False)
    require(result.returncode == 0, f"the installer's tests did not run:\n{result.stderr}")
    report = json.loads(result.stdout.splitlines()[-1])
    require(report["successful"], f"the installer's tests failed:\n{result.stderr}")
    found, passed = set(report["found"]), set(report["passed"])
    require(LEFT_TO_THE_INSTALLER.issubset(found),
            f"a test left to the installer is gone: {sorted(LEFT_TO_THE_INSTALLER - found)}")
    require(REQUIRED.issubset(passed), f"a required test did not run to a pass: {sorted(REQUIRED - passed)}")
    skipped = report["skipped"]
    print(f"installer refusal contract: OK ({len(passed)} of {len(found)} installer tests passed here, "
          f"{len(LEFT_TO_THE_INSTALLER)} left to bootstrap/verify.sh, {len(skipped)} skipped"
          + (f": {', '.join(skipped)}" if skipped else "") + ")")


if __name__ == "__main__":
    main()
