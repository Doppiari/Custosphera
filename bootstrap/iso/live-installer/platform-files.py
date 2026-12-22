#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Export the reviewed rule and profiles, checking the build's actual bundle.

embed-payload.py derives the same two files again from the bundle it
embeds (`bundled_policy`) and refuses staged files that differ."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from installation_plan import PROFILES_FILE, RULE, load_rule, policy_bytes  # noqa: E402


@contextmanager
def imported(bundle: bytes) -> Iterator[tuple[Callable[..., bytes], str]]:
    """Git in a repository of its own that holds what these bytes carry and
    nothing else, and the one revision they name. The new system clones the
    bundle after the disk is erased: one that is cut short, or that needs an
    object only the builder has, is refused here."""
    with tempfile.TemporaryDirectory() as private:
        # No setting, repository or object store of the builder reaches Git.
        environment = {"PATH": os.environ["PATH"], "HOME": private, "LC_ALL": "C",
                       "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

        def git(*arguments: str) -> bytes:
            return subprocess.run(["git", *arguments], cwd=private, env=environment, check=True,
                                  capture_output=True).stdout

        (Path(private) / "copy.bundle").write_bytes(bundle)
        try:
            # Cloning checks every object it unpacks and that none is missing.
            git("clone", "--quiet", "--bare", "--template=", "copy.bundle", "clone")
            refs = git("bundle", "list-heads", "copy.bundle").decode().splitlines()
            cloned = git("-C", "clone", "rev-parse", "HEAD").decode().strip()
        except subprocess.CalledProcessError as error:
            detail = error.stderr.decode("utf-8", "replace").strip()
            raise ValueError(f"The bundle cannot be cloned by itself: {detail}") from error
        heads = [line.split()[0] for line in refs if line.endswith(" HEAD")]
        if len(heads) != 1 or any(line.split()[0] != heads[0] for line in refs) or cloned != heads[0]:
            raise ValueError("Expected one bundled revision")
        yield partial(git, "-C", "clone"), cloned


def bundled_blob(git: Callable[..., bytes], head: str, path: Path) -> bytes:
    entry = git("ls-tree", head, "--", str(path)).split()
    if len(entry) != 4 or entry[0] not in {b"100644", b"100755"}:
        raise ValueError(f"{path} is not a file of the bundle")
    return git("cat-file", "blob", entry[2].decode())


def verify_bundle(bundle: bytes, inputs: dict[Path, bytes]) -> None:
    with imported(bundle) as (git, head):
        for path, content in inputs.items():
            if bundled_blob(git, head, path) != content:
                raise ValueError(f"{path} differs from the bundle")


def exported(rule_source: bytes, profiles: bytes) -> dict[str, bytes]:
    """The two files the medium carries, by name under platform/."""
    rule = load_rule(rule_source)
    parsed = rule.parse_profiles(profiles, exported=False)
    return {"host_profiles.py": rule_source,
            "hardware.json": (json.dumps({"host_profiles": parsed}, indent=2) + "\n").encode()}


def bundled_policy(bundle: bytes) -> dict[str, bytes]:
    """The export of the revision these bytes carry, whatever the checkout holds now."""
    with imported(bundle) as (git, head):
        return exported(bundled_blob(git, head, RULE), bundled_blob(git, head, PROFILES_FILE))


def main() -> None:
    if len(sys.argv) not in (3, 4):
        raise SystemExit("usage: platform-files.py REPOSITORY OUT-DIR [BUNDLE]")
    repository, out = map(Path, sys.argv[1:3])
    inputs = {path: policy_bytes(repository / path) for path in (RULE, PROFILES_FILE)}
    if len(sys.argv) == 4:
        verify_bundle(policy_bytes(Path(sys.argv[3])), inputs)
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
