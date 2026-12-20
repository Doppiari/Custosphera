#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Copy what the installer needs to recognise a computer.

usage: platform-files.py REPOSITORY OUT-DIR

OUT-DIR receives host_profiles.py, the matching rule of roles/hardware_probe
as it is, and hardware.json, the host profiles of group_vars/all/hardware.yml
exported here because the live system has no YAML parser. Both come from the
repository being built, so the stick and the first start accept the same
computers.
"""

import importlib.util
import json
from pathlib import Path
import shutil
import sys

RULE = "roles/hardware_probe/filter_plugins/host_profiles.py"
PROFILES = "group_vars/all/hardware.yml"


def main():
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    repository, out = map(Path, sys.argv[1:])
    sys.dont_write_bytecode = True
    specification = importlib.util.spec_from_file_location("host_profiles", repository / RULE)
    rule = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(rule)
    profiles = rule.read_profiles(repository / PROFILES)
    out.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(repository / RULE, out / "host_profiles.py")
    (out / "hardware.json").write_text(json.dumps({"host_profiles": profiles}, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
