#!/usr/bin/env python3
"""A Looking Glass checkout that is already right needs no network
(problems/looking-glass-apply-needed-github.md).

`ansible.builtin.git` fetches on every run, also when the pinned commit is
checked out, so an apply that had nothing to change failed whenever
github.com could not be reached. The role now reads the checkout on disk
first and runs the clone task only when something differs from the pin.

This contract runs the role's own tasks, from that reading to the refusal
of a wrong identity, under ansible-playbook. The upstream is a scratch
repository with a submodule inside a submodule, moved away to stand for an
outage. A checkout that differs in any way must still reach the clone task:
it fails there without the upstream, and is repaired or refused with it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/looking_glass"
READ = "Read the Looking Glass checkout already on disk"
CLONE = "Clone Looking Glass at the pinned commit"
REFUSE = "Refuse a checkout whose identity differs from the contract"
MODULES = {"ansible.builtin.command", "ansible.builtin.set_fact", "ansible.builtin.git",
           "ansible.builtin.assert"}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"Looking Glass offline checkout contract: {message}")


def role_tasks() -> list[dict]:
    """The contiguous tasks that settle the checkout, and nothing else."""
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text(encoding="utf-8"))
    names = [task.get("name") for task in tasks]
    for name in (READ, CLONE, REFUSE):
        require(names.count(name) == 1, f"the role does not have exactly one task {name!r}")
    selected = tasks[names.index(READ):names.index(REFUSE) + 1]
    require(CLONE in [task["name"] for task in selected], "the clone task is outside the checkout tasks")
    for task in selected:
        modules = {key for key in task if "." in key}
        require(len(modules) == 1 and modules <= MODULES, f"unexpected module in {task['name']!r}")
        command = task.get("ansible.builtin.command")
        # The reading builds its argv from a fixed git prefix and a loop item.
        require(command is None or command["argv"][0] == "git" or command["argv"].startswith("{{ ['git', "),
                f"{task['name']!r} runs something other than git")
    return selected


class Bench:
    def __init__(self, base: Path) -> None:
        self.base = base
        self.upstream = base / "upstream"
        self.away = base / "upstream-away"
        self.checkout = base / "checkout"
        self.environment = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
            # A submodule at a local path is refused by default.
            "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "protocol.file.allow",
            "GIT_CONFIG_VALUE_0": "always",
            **{f"GIT_{role}_{key}": value for role in ("AUTHOR", "COMMITTER")
               for key, value in (("NAME", "fixture"), ("EMAIL", "fixture@example.invalid"))},
            "ANSIBLE_CONFIG": str(base / "ansible.cfg"), "ANSIBLE_STDOUT_CALLBACK": "ansible.posix.json",
            "ANSIBLE_LOCAL_TEMP": str(base / "local"), "ANSIBLE_REMOTE_TEMP": str(base / "remote"),
        }
        (base / "ansible.cfg").touch()
        self.upstream.mkdir()
        nested, module, main = (self.upstream / name for name in ("nested", "module", "main"))
        self.repository(nested)
        self.repository(module, ("nested", nested))
        self.repository(main, ("module", module))
        self.git(main, "tag", "-a", "B7", "-m", "B7")
        (main / "source.c").write_text("second\n", encoding="utf-8")
        self.git(main, "commit", "-qam", "Second")
        self.commit = self.git(main, "rev-parse", "HEAD")
        self.build = self.git(main, "describe", "--always", "--long", "--abbrev=10")
        # The module stores a plain path as file://, an https address as it is.
        self.url = f"file://{main}"
        self.tasks = role_tasks()

    def git(self, where: Path, *argv: str) -> str:
        return subprocess.run(["git", "-C", str(where), *argv], env=self.environment, check=True,
                              capture_output=True, text=True).stdout.strip()

    def repository(self, where: Path, submodule: tuple[str, Path] | None = None) -> None:
        where.mkdir()
        self.git(where, "init", "-q", "-b", "main")
        (where / "source.c").write_text("first\n", encoding="utf-8")
        if submodule:
            self.git(where, "submodule", "--quiet", "add", str(submodule[1]), submodule[0])
        self.git(where, "add", ".")
        self.git(where, "commit", "-qm", "First")

    def run(self, *, check: bool = False) -> tuple[str | None, str, bool, bool]:
        """The task that failed, its message, whether the clone task ran, whether anything changed."""
        play = [{"hosts": "localhost", "connection": "local", "gather_facts": False, "tasks": self.tasks,
                 "vars": {"ansible_python_interpreter": sys.executable,
                          "looking_glass_src": str(self.checkout), "looking_glass_repo": self.url,
                          "looking_glass_commit": self.commit, "looking_glass_build": self.build}}]
        path = self.base / "play.yml"
        path.write_text(yaml.safe_dump(play, sort_keys=False), encoding="utf-8")
        result = subprocess.run(["ansible-playbook", "-i", "localhost,", *(["--check"] if check else []), str(path)],
                                env=self.environment, cwd=self.base, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=120, check=False)
        try:
            report = json.loads(result.stdout[result.stdout.index("{"):])
        except ValueError:
            require(False, f"ansible-playbook gave no report: {result.stdout}\n{result.stderr}")
        answers = {task["task"]["name"]: task["hosts"]["localhost"] for task in report["plays"][0]["tasks"]}
        failed = [name for name, answer in answers.items() if answer.get("failed")]
        require((result.returncode == 0) == (not failed), f"exit {result.returncode} with failures {failed}")
        cloned = CLONE in answers and not answers[CLONE].get("skipped", False)
        changed = report["stats"]["localhost"]["changed"] > 0
        return (failed[0] if failed else None, str(answers[failed[0]].get("msg", "")) if failed else "",
                cloned, changed)

    def fresh(self) -> None:
        """A complete checkout of the pin, as an earlier apply leaves it."""
        if self.away.exists():
            self.away.rename(self.upstream)
        shutil.rmtree(self.checkout, ignore_errors=True)
        self.git(self.base, "clone", "-q", self.url, str(self.checkout))
        self.git(self.checkout, "checkout", "-q", "--detach", self.commit)
        self.git(self.checkout, "submodule", "--quiet", "update", "--init", "--recursive")

    def outage(self) -> None:
        self.upstream.rename(self.away)


def check_current(bench: Bench) -> None:
    failed, message, cloned, changed = bench.run()
    require(failed is None and cloned and changed, f"a first apply did not clone the pin: {failed}: {message}")
    require(bench.git(bench.checkout, "rev-parse", "HEAD") == bench.commit, "a first apply left another commit")
    require((bench.checkout / "module/nested/source.c").is_file(), "a first apply left a submodule out")

    bench.outage()
    # Build products are not tracked and do not make the source differ.
    (bench.checkout / "built.o").write_text("object\n", encoding="utf-8")
    for check in (False, True):
        failed, message, cloned, changed = bench.run(check=check)
        run = "a check mode run" if check else "an apply"
        require(failed is None, f"{run} needs the upstream for a checkout that is already right: {failed}: {message}")
        require(not cloned and not changed, f"{run} touched a checkout that is already right")


def edit(checkout: Path) -> None:
    (checkout / "source.c").write_text("edited\n", encoding="utf-8")


def stray(directory: Path) -> None:
    (directory / "stray.c").write_text("stray\n", encoding="utf-8")


# Differences the clone task refuses in the words of the git module.
LOCAL_MODIFICATIONS = ("an edited source", "a file added inside a submodule",
                       "a file added inside a nested submodule")


# What differs, how, and whether an apply that reaches the upstream repairs it.
DIFFERENCES: tuple[tuple[str, Callable[[Bench, Path], object], bool], ...] = (
    ("no checkout", lambda bench, checkout: shutil.rmtree(checkout), True),
    ("another commit", lambda bench, checkout: bench.git(checkout, "checkout", "-q", "HEAD~1"), True),
    ("a missing tag", lambda bench, checkout: bench.git(checkout, "tag", "-d", "B7"), True),
    ("another origin",
     lambda bench, checkout: bench.git(checkout, "remote", "set-url", "origin", "file:///nowhere"), True),
    ("a missing submodule",
     lambda bench, checkout: bench.git(checkout, "submodule", "--quiet", "deinit", "-f", "module"), True),
    ("a missing nested submodule",
     lambda bench, checkout: bench.git(checkout / "module", "submodule", "--quiet", "deinit", "-f", "nested"), False),
    # The build name carries ten digits of the commit; the pin has all forty.
    ("a pin that differs after the tenth digit",
     lambda bench, checkout: setattr(bench, "commit", bench.commit[:10] + bench.commit[:9:-1]), False),
    # git fails here without an answer, which must not read as "no difference".
    ("a submodule without its repository",
     lambda bench, checkout: shutil.rmtree(checkout / ".git/modules/module"), False),
    ("an edited source", lambda bench, checkout: edit(checkout), False),
    # Beside the tracked files an untracked one is a build product, as built.o
    # above. Inside a submodule it makes the submodule differ, and the git
    # module has always refused that.
    ("a file added inside a submodule", lambda bench, checkout: stray(checkout / "module"), False),
    ("a file added inside a nested submodule",
     lambda bench, checkout: stray(checkout / "module/nested"), False),
)


def check_difference(bench: Bench, label: str, differ: Callable[[Bench, Path], object], repaired: bool) -> None:
    bench.fresh()
    differ(bench, bench.checkout)
    bench.outage()
    failed, message, cloned, _ = bench.run()
    require(cloned and failed == CLONE, f"{label}: an apply without the upstream stopped at {failed!r}, "
                                        f"not at the clone task: {message}")
    if label in LOCAL_MODIFICATIONS:
        require("Local modifications exist" in message, f"{label} is not named as the reason: {message}")
    if not repaired:
        return
    bench.fresh()
    differ(bench, bench.checkout)
    failed, message, _, _ = bench.run()
    require(failed is None, f"{label}: an apply that reaches the upstream failed at {failed!r}: {message}")
    bench.outage()
    failed, message, cloned, _ = bench.run()
    require(failed is None and not cloned, f"{label} was not repaired: {failed}: {message}")


def main() -> int:
    for program in ("git", "ansible-playbook"):
        require(shutil.which(program) is not None, f"{program} is required")
    checks: list[tuple[Callable[..., None], tuple]] = [(check_current, ())]
    checks += [(check_difference, difference) for difference in DIFFERENCES]
    with (tempfile.TemporaryDirectory(prefix="looking-glass-checkout-") as temporary,
          ThreadPoolExecutor(max_workers=4) as pool):
        # Every check has its own upstream and checkout, so they can overlap.
        running = []
        for number, (check, arguments) in enumerate(checks):
            base = Path(temporary) / str(number)
            base.mkdir()
            running.append(pool.submit(lambda check, base, arguments: check(Bench(base), *arguments),
                                       check, base, arguments))
        try:
            for result in running:
                result.result()
        finally:
            pool.shutdown(cancel_futures=True)
    print("Looking Glass offline checkout contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
