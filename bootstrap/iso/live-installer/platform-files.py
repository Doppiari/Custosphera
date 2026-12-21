#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Export the reviewed rule and profiles, checking the build's actual bundle.

embed-payload.py derives the same two files again from the bundle it
embeds (`bundled_policy`) and refuses staged files that differ."""

import json
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from installation_plan import PROFILES_FILE, RULE, load_rule, policy_bytes  # noqa: E402


def git(repository: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(repository), *args])


def bundled_head(repository: Path, bundle: Path) -> str:
    refs = git(repository, "bundle", "list-heads", str(bundle.absolute())).decode().splitlines()
    heads = [line.split()[0] for line in refs if line.endswith(" HEAD")]
    if len(heads) != 1 or any(line.split()[0] != heads[0] for line in refs):
        raise ValueError("Expected one bundled revision")
    return heads[0]


def bundled_blob(repository: Path, head: str, path: Path) -> bytes:
    entry = git(repository, "ls-tree", head, "--", str(path)).split()
    if len(entry) != 4 or entry[0] not in {b"100644", b"100755"}:
        raise ValueError(f"{path} is not a file of the bundle")
    return git(repository, "cat-file", "blob", entry[2].decode())


def verify_bundle(repository: Path, bundle: Path, inputs: dict[Path, bytes]) -> None:
    head = bundled_head(repository, bundle)
    for path, content in inputs.items():
        if bundled_blob(repository, head, path) != content:
            raise ValueError(f"{path} differs from the bundle")


def exported(rule_source: bytes, profiles: bytes) -> dict[str, bytes]:
    """The two files the medium carries, by name under platform/."""
    rule = load_rule(rule_source)
    parsed = rule.parse_profiles(profiles, exported=False)
    return {"host_profiles.py": rule_source,
            "hardware.json": (json.dumps({"host_profiles": parsed}, indent=2) + "\n").encode()}


def bundled_policy(repository: Path, bundle: Path) -> dict[str, bytes]:
    """The export of the revision the bundle carries, whatever the checkout holds now."""
    head = bundled_head(repository, bundle)
    return exported(bundled_blob(repository, head, RULE), bundled_blob(repository, head, PROFILES_FILE))


def main() -> None:
    if len(sys.argv) not in (3, 4):
        raise SystemExit("usage: platform-files.py REPOSITORY OUT-DIR [BUNDLE]")
    repository, out = map(Path, sys.argv[1:3])
    inputs = {path: policy_bytes(repository / path) for path in (RULE, PROFILES_FILE)}
    if len(sys.argv) == 4:
        verify_bundle(repository, Path(sys.argv[3]), inputs)
    files = exported(inputs[RULE], inputs[PROFILES_FILE])
    out.mkdir(parents=True, exist_ok=True)
    if out.resolve(strict=True) != out.absolute():
        raise ValueError("Redirected platform directory")
    for name, contents in files.items():
        path = out / name
        path.unlink(missing_ok=True)
        with path.open("xb") as stream:
            stream.write(contents)


if __name__ == "__main__":
    main()
