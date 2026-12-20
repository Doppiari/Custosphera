#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Export the reviewed rule and profiles for the live installer."""

import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from installation_plan import PROFILES_FILE, RULE, load_rule, policy_bytes  # noqa: E402


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit("usage: platform-files.py REPOSITORY OUT-DIR")
    repository, out = map(Path, sys.argv[1:3])
    inputs = {path: policy_bytes(repository / path) for path in (RULE, PROFILES_FILE)}
    rule = load_rule(inputs[RULE])
    profiles = rule.parse_profiles(inputs[PROFILES_FILE], exported=False)
    out.mkdir(parents=True, exist_ok=True)
    if out.resolve(strict=True) != out.absolute():
        raise ValueError("Redirected platform directory")
    for name, contents in (("host_profiles.py", inputs[RULE]),
                           ("hardware.json", (json.dumps({"host_profiles": profiles}, indent=2) + "\n").encode())):
        path = out / name
        path.unlink(missing_ok=True)
        with path.open("xb") as stream:
            stream.write(contents)


if __name__ == "__main__":
    main()
