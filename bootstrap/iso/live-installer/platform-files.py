#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Export the reviewed rule and profiles, checking the build's actual bundle."""

import json
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from installation_plan import PROFILES_FILE, RULE, load_rule, policy_bytes  # noqa: E402


def verify_bundle(repository: Path, bundle: Path, inputs: dict[Path, bytes]) -> None:
    def git(*args: str) -> bytes:
        return subprocess.check_output(["git", "-C", str(repository), *args])

    refs = git("bundle", "list-heads", str(bundle.absolute())).decode().splitlines()
    heads = [line.split()[0] for line in refs if line.endswith(" HEAD")]
    if len(heads) != 1 or any(line.split()[0] != heads[0] for line in refs):
        raise ValueError("Expected one bundled revision")
    for path, content in inputs.items():
        entry = git("ls-tree", heads[0], "--", str(path)).split()
        if (len(entry) != 4 or entry[0] not in {b"100644", b"100755"}
                or git("cat-file", "blob", entry[2].decode()) != content):
            raise ValueError(f"{path} differs from the bundle")


def main() -> None:
    if len(sys.argv) not in (3, 4):
        raise SystemExit("usage: platform-files.py REPOSITORY OUT-DIR [BUNDLE]")
    repository, out = map(Path, sys.argv[1:3])
    inputs = {path: policy_bytes(repository / path) for path in (RULE, PROFILES_FILE)}
    if len(sys.argv) == 4:
        verify_bundle(repository, Path(sys.argv[3]), inputs)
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
