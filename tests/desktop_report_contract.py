#!/usr/bin/env python3
"""SUPER+Print keeps a report of what looks wrong, on the host and nowhere else.

The real privatestack-screenshot runs against programs that only answer and
log: grim, the prompt, the shell's IPC client, journalctl, git and the
clipboard program. The prompt leaves a mark when it opens, and every other
program answers differently once the mark is there, so "before the prompt"
is read in what the report holds and not only in the order of the calls.

  1. the photograph is taken and the state is read before the prompt opens;
     the directory holds screen.png and report.json, private to the user;
  2. Escape leaves no directory and no temporary file;
  3. without a shell, or with one that never answers, ignores the request
     to stop or answers without end, the report is saved and says unknown
     for what the shell would have told, also where timeout signals only
     the program it started;
  4. the clipboard program is never called for a report, and still is for
     the other modes;
  5. a window title in what the programs answer never reaches report.json;
  6. the two compositors and the key sheet bind the same key to it;
  7. at 200 reports the key says so, photographs nothing and deletes nothing;
  8. the shell's own read gives whose the focused window is in six fixed
     fields, and "Report saved" is one of its short messages
     (HYPERLAB_RENDER_OUT=<dir> saves a capture of it).

Run one check alone by naming it: desktop_report_contract.py check_escape
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import host_key_sheet_contract as key_sheet
import host_quickshell_runtime_contract as runtime

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "roles/host_desktop_sway/files/privatestack-screenshot.sh"
SWAY = ROOT / "roles/host_desktop_sway/files/sway.config"
COMMAND = "/usr/local/bin/privatestack-screenshot"
UNIT = "hyperlab-focus-accent.service"
LIMIT = 200

# What no report may hold: the stubs put it wherever a title could travel.
TITLE = "Quarterly accounts 4242 - private window"
REVISION = "0123456789abcdef0123456789abcdef01234567"
PNG = b"\x89PNG\r\n\x1a\n"
PAGE = {"workspace": "controls-audio", "form": "", "transient": ""}
FOCUS = {"kind": "machine", "identity": "dev", "machine": "dev-desk",
         "state": "resolved", "reason": "managed-surface-resolved", "refusal": ""}
KEYS = {"schema", "time", "line", "page", "revision", "focus", "colour_service"}

# Every stub logs its name and arguments, one call a line, then answers.
# STUB_SHELL: up, down (the client fails at once), hung (it never answers) or
# deaf (it never answers and ignores the request to stop).
# STUB_PROMPT: escape, broken (the prompt could not ask), or the line the
# operator types, after STUB_TYPING seconds.
STUBS = {
    "grim": r"""
[[ ${STUB_GRIM:-up} == up ]] || exit 1
if [[ -e ${FIXTURE}/prompt-open ]]; then seen=after; else seen=before; fi
printf '\x89PNG\r\n\x1a\n%s' "${seen}" >"${@: -1}"
""",
    "slurp": "printf '0,0 10x10\\n'\n",
    "xdg-user-dir": "printf '%s\\n' \"${HOME}/Pictures\"\n",
    "wl-copy": "cat >/dev/null\n",
    "rofi": r"""
if [[ ${1:-} == -e ]]; then exit 0; fi
date '+%s' >"${FIXTURE}/prompt-open"
# What the helper has left on disk by the time the prompt is up.
find "${FIXTURE}/state" "${FIXTURE}/run" -mindepth 1 2>/dev/null | sort >"${FIXTURE}/at-prompt"
if [[ $* == *"Save screenshot as"* ]]; then cat; exit 0; fi
cat >/dev/null
sleep "${STUB_TYPING:-0}"
[[ ${STUB_PROMPT} != escape ]] || exit 1
[[ ${STUB_PROMPT} != broken ]] || exit 127
printf '%s\n' "${STUB_PROMPT}"
""",
    "qs": r"""
case ${STUB_SHELL} in
    down) printf 'no running instance\n' >&2; exit 1 ;;
    # One process, like the client: a child would outlive a timeout that
    # stops only what it started, and hold the pipe the helper reads.
    hung) exec sleep 60 ;;
    deaf) trap '' TERM; exec sleep 60 ;;
esac
[[ "$1 $2 $3 $4" == "-c hyperlab ipc call" ]] || exit 2
if [[ -e ${FIXTURE}/prompt-open ]]; then seen=after; else seen=before; fi
case "$5 $6" in
    "navigate current") cat "${FIXTURE}/page-${seen}" ;;
    "networks focus") cat "${FIXTURE}/focus-${seen}" ;;
    "osd show") [[ $7 == report ]] || exit 2; printf 'shown\n' ;;
    *) exit 2 ;;
esac
""",
    "journalctl": r"""
if [[ -e ${FIXTURE}/prompt-open ]]; then seen=after; else seen=before; fi
[[ ${STUB_JOURNAL:-up} != down ]] || exit 1
# Like the real one, it names the host unless it is told not to.
if [[ " $* " == *" --no-hostname "* ]]; then name=""; else name="fixture-host-01 "; fi
for index in $(seq 1 24); do
    printf '2026-12-24T03:38:%02d+01:00 %spython3[77]: {"event":"rgb","n":%d,"seen":"%s"}' \
        "${index}" "${name}" "${index}" "${seen}"
    # The rest of the row is copied from a file: put together here, a row of
    # 40000 characters took longer than the two seconds a read is given.
    cat "${FIXTURE}/journal-wide"
    printf '\n'
done
""",
    "git": r"""
[[ ${STUB_GIT:-up} == up ]] || exit 128
printf '%s\n' "${STUB_REVISION}"
""",
}

# A timeout that signals its direct child and nothing below it. The one of
# Ubuntu 26.04 kills like this; the GNU one kills the whole group. It takes
# the helper's own bounds and writes down its process group, the program and
# how the read ended.
DIRECT_TIMEOUT = """#!/usr/bin/python3 -I
import os
import subprocess
import sys

if sys.argv[1:3] != ["--kill-after=1", "2"] or len(sys.argv) < 4:
    sys.exit(125)
os.setpgid(0, 0)
child = subprocess.Popen(sys.argv[3:])
ended, status = "answered", 0
try:
    status = child.wait(2)
except subprocess.TimeoutExpired:
    child.terminate()
    ended, status = "TERM", 124
    try:
        child.wait(1)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()
        ended, status = "KILL", 137
with open(os.environ["FIXTURE"] + "/bounded", "a", encoding="utf-8") as log:
    log.write(f"{os.getpgrp()} {sys.argv[3]} {ended}\\n")
sys.exit(status)
"""


def fail(message: str) -> None:
    raise SystemExit(f"Desktop report contract: {message}")


class Fixture:
    """One home, one runtime directory and one set of answering programs."""

    def __init__(self, base: Path, direct_timeout: bool = False) -> None:
        self.base = base
        self.timeout = "a timeout that signals only its child" if direct_timeout else "the installed timeout"
        self.bin = base / "bin"
        self.home = base / "home"
        self.state = base / "state"
        self.run_dir = base / "run"
        self.log = base / "log"
        self.reports = self.state / "hyperlab/reports"
        for directory in (self.bin, self.home, self.run_dir):
            directory.mkdir(parents=True)
        self.run_dir.chmod(0o700)
        for name, body in STUBS.items():
            path = self.bin / name
            path.write_text(
                "#!/bin/bash\n"
                f"printf '%s\\n' \"{name} $*\" >>\"${{FIXTURE}}/log\"\n" + body, encoding="utf-8")
            path.chmod(0o755)
        if direct_timeout:
            path = self.bin / "timeout"
            path.write_text(DIRECT_TIMEOUT, encoding="utf-8")
            path.chmod(0o755)
        self.pointer = base / "pointer"
        self.pointer.write_text(f"{base / 'checkout'}\n", encoding="utf-8")
        self.answers(PAGE, FOCUS)

    def answers(self, page: object, focus: object) -> None:
        """What the shell says before the prompt; after it, the prompt has the focus."""
        (self.base / "page-before").write_text(json.dumps(page), encoding="utf-8")
        (self.base / "focus-before").write_text(json.dumps(focus), encoding="utf-8")
        (self.base / "page-after").write_text(json.dumps(
            {"workspace": "", "form": "", "transient": "launcher", "title": TITLE}), encoding="utf-8")
        (self.base / "focus-after").write_text(json.dumps(
            {"kind": "unknown", "identity": "", "machine": "", "state": "unresolved",
             "reason": "unregistered-window", "refusal": ""}), encoding="utf-8")

    def press(self, *arguments: str, prompt: str = "the keyboard keeps changing colour",
              shell: str = "up", **extra: str) -> subprocess.CompletedProcess[str]:
        self.log.unlink(missing_ok=True)
        for name in ("prompt-open", "at-prompt", "bounded"):
            (self.base / name).unlink(missing_ok=True)
        environment = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.home),
            "XDG_STATE_HOME": str(self.state),
            "XDG_RUNTIME_DIR": str(self.run_dir),
            "HYPERLAB_CHECKOUT_POINTER": str(self.pointer),
            "FIXTURE": str(self.base),
            "STUB_PROMPT": prompt,
            "STUB_SHELL": shell,
            "STUB_REVISION": REVISION,
            "LC_ALL": "C.UTF-8",
            **extra,
        }
        for name, value in list(environment.items()):
            if value == "<unset>":
                del environment[name]
        # Journal rows far longer than the service writes, in characters of
        # four bytes.
        (self.base / "journal-wide").write_text(
            "\U0001D11E" * int(environment.pop("STUB_JOURNAL_WIDTH", "0")), encoding="utf-8")
        try:
            return subprocess.run(
                ["bash", str(HELPER), *arguments], env=environment, cwd=self.base,
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=45, check=False,
                # A permissive mask: the helper has to make its files private itself.
                umask=0o022)
        except subprocess.TimeoutExpired:
            fail(f"the helper did not end within 45 seconds "
                 f"(shell {shell}, {self.timeout}): {self.names()}")

    def calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [line.split(" ") for line in self.log.read_text(encoding="utf-8").splitlines()]

    def bounded(self) -> tuple[list[str], list[str]]:
        """How each bounded read ended when the fixture's own timeout ran it,
        and which of them left a process behind."""
        path = self.base / "bounded"
        ended, alive = [], []
        for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
            group, _, read = line.partition(" ")
            ended.append(read)
            try:
                os.killpg(int(group), 0)
            except ProcessLookupError:
                continue
            alive.append(read)
        return ended, alive

    def names(self) -> list[str]:
        return [call[0] for call in self.calls()]

    def saved(self) -> list[Path]:
        if not self.reports.is_dir():
            return []
        return sorted(self.reports.iterdir())

    def leftovers(self) -> list[str]:
        return sorted(str(path.relative_to(self.base)) for path in self.run_dir.rglob("*"))


def mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def one_report(fixture: Fixture, result: subprocess.CompletedProcess[str], what: str) -> tuple[Path, dict]:
    if result.returncode != 0:
        fail(f"{what}: the helper failed ({result.returncode}): {result.stderr.strip()}")
    saved = fixture.saved()
    if len(saved) != 1 or not saved[0].is_dir() or saved[0].is_symlink():
        fail(f"{what}: expected one report directory, found {[path.name for path in saved]}")
    directory = saved[0]
    if not re.fullmatch(r"\d{8}-\d{6}(-\d+)?", directory.name):
        fail(f"{what}: the report is not named after its time: {directory.name}")
    if result.stdout.strip() != str(directory):
        fail(f"{what}: the helper does not print where the report is: {result.stdout!r}")
    if sorted(path.name for path in directory.iterdir()) != ["report.json", "screen.png"]:
        fail(f"{what}: the report holds {sorted(path.name for path in directory.iterdir())}")
    try:
        report = json.loads((directory / "report.json").read_text(encoding="utf-8"))
    except ValueError as exc:
        fail(f"{what}: report.json is not JSON: {exc}")
    if not isinstance(report, dict) or set(report) != KEYS or report["schema"] != 1:
        fail(f"{what}: report.json has other fields than the documented ones: {sorted(report)}")
    try:
        taken = datetime.fromisoformat(report["time"])
    except (TypeError, ValueError):
        fail(f"{what}: the time of the report is not a time: {report['time']!r}")
    if taken.tzinfo is None:
        fail(f"{what}: the time of the report names no offset: {report['time']}")
    if directory.name.split("-")[:2] != taken.strftime("%Y%m%d-%H%M%S").split("-"):
        fail(f"{what}: the directory {directory.name} is not named after the report's time {report['time']}")
    if taken.timestamp() > int((fixture.base / "prompt-open").read_text(encoding="utf-8")):
        fail(f"{what}: the report's time is from after the prompt opened")
    if fixture.leftovers():
        fail(f"{what}: temporary files were left behind: {fixture.leftovers()}")
    return directory, report


def check_saved() -> None:
    """Contract 1, with the files and their modes."""
    with tempfile.TemporaryDirectory(prefix="desktop-report-") as name:
        fixture = Fixture(Path(name))
        # Another tool's directory above the reports keeps the mode it had.
        (fixture.state / "hyperlab").mkdir(parents=True)
        (fixture.state / "hyperlab").chmod(0o755)
        # The line takes a while to type: the report still carries the
        # moment of the photograph.
        result = fixture.press("report", prompt="the bar says host, then unresolved: perché?",
                               STUB_TYPING="1.2")
        directory, report = one_report(fixture, result, "a report")

        names = fixture.names()
        if names.count("grim") != 1 or names.count("rofi") != 1:
            fail(f"a report did not photograph once and ask once: {names}")
        if names[0] != "grim":
            fail(f"something ran before the photograph: {names}")
        prompt = names.index("rofi")
        reads = [index for index, call in enumerate(fixture.calls())
                 if call[0] in {"journalctl", "git"}
                 or call[:7] in (["qs", "-c", "hyperlab", "ipc", "call", "navigate", "current"],
                                 ["qs", "-c", "hyperlab", "ipc", "call", "networks", "focus"])]
        if len(reads) != 4 or max(reads) > prompt:
            fail(f"the state was not read, all of it, before the prompt opened: {fixture.calls()}")
        if fixture.calls()[prompt] != ["rofi", "-dmenu", "-p", "What", "looks", "wrong?"]:
            fail(f"the prompt is not the one line of region choose: {fixture.calls()[prompt]}")
        if fixture.calls()[-1] != ["qs", "-c", "hyperlab", "ipc", "call", "osd", "show", "report"] \
                or names.count("qs") != 3:
            fail(f"the shell was not told, once and last, that the report is saved: {fixture.calls()}")
        journal = next(call for call in fixture.calls() if call[0] == "journalctl")
        if "--user" not in journal or UNIT not in journal:
            fail(f"the colour service's own lines were not asked for: {journal}")

        # The content says when each thing was taken, whatever the order was.
        if (directory / "screen.png").read_bytes() != PNG + b"before":
            fail("the photograph was taken after the prompt opened, or is not what grim wrote")
        if report["page"] != PAGE or report["focus"] != FOCUS:
            fail(f"the report holds the shell's state from after the prompt: {report}")
        lines = report["colour_service"]
        if not isinstance(lines, list) or len(lines) != 20 or not all(isinstance(line, str) for line in lines):
            fail(f"the report does not hold the last 20 lines of the colour service: {lines}")
        if any('"seen":"before"' not in line for line in lines) or '"n":24' not in lines[-1] \
                or '"n":5,' not in lines[0]:
            fail(f"the colour service's lines are not the last 20 from before the prompt: {lines}")
        if any("fixture-host-01" in line for line in lines):
            fail("the report names the host in the colour service's lines")
        if report["line"] != "the bar says host, then unresolved: perché?":
            fail(f"the report does not hold the line as typed: {report['line']!r}")
        if report["revision"] != REVISION:
            fail(f"the report does not name the checkout's revision: {report['revision']!r}")
        git = next(call for call in fixture.calls() if call[0] == "git")
        if git[1:3] != ["-C", str(fixture.base / "checkout")]:
            fail(f"the revision was read somewhere else than the recorded checkout: {git}")

        # Nothing existed when the prompt opened but the photograph.
        at_prompt = set((fixture.base / "at-prompt").read_text(encoding="utf-8").splitlines())
        photographs = {path for path in at_prompt if Path(path).parent == fixture.run_dir}
        if len(photographs) != 1 or at_prompt - photographs != {str(fixture.state / "hyperlab")}:
            fail(f"more than the photograph was on disk while the prompt was open: {sorted(at_prompt)}")

        modes = {str(path.relative_to(fixture.state)): oct(mode(path))
                 for path in [fixture.reports, directory, *directory.iterdir()]}
        expected = {"hyperlab/reports": "0o700", f"hyperlab/reports/{directory.name}": "0o700",
                    f"hyperlab/reports/{directory.name}/report.json": "0o600",
                    f"hyperlab/reports/{directory.name}/screen.png": "0o600"}
        if modes != expected:
            fail(f"the report is not private to the user: {modes}")
        if mode(fixture.state / "hyperlab") != 0o755:
            fail("the directory above the reports changed its mode")

        # Without XDG_STATE_HOME the reports are under ~/.local/state.
        result = fixture.press("report", XDG_STATE_HOME="<unset>")
        home = fixture.home / ".local/state/hyperlab/reports"
        if result.returncode != 0 or not home.is_dir() or len(list(home.iterdir())) != 1:
            fail(f"without XDG_STATE_HOME the report is not under ~/.local/state: {result.stderr.strip()}")
        if any(mode(path) & 0o077 for path in [home, home.parent, *home.rglob("*")]):
            fail("a report under ~/.local/state can be read by others")

        # A state directory that is not an absolute path names no place:
        # it is ignored, as the XDG rule says, not followed from wherever
        # the compositor happened to start the helper.
        result = fixture.press("report", XDG_STATE_HOME="relative/state")
        if result.returncode != 0 or (fixture.base / "relative").exists() or len(list(home.iterdir())) != 2:
            fail(f"a relative XDG_STATE_HOME was followed, or cost the report: {result.stderr.strip()}")

        # An empty line is a report; two in one second are two reports.
        before = len(fixture.saved())
        for _ in range(3):
            result = fixture.press("report", prompt="")
            if result.returncode != 0:
                fail(f"a report with an empty line failed: {result.stderr.strip()}")
        saved = fixture.saved()
        if len(saved) != before + 3:
            fail(f"three reports in a row left {len(saved) - before} directories")
        if json.loads((saved[-1] / "report.json").read_text(encoding="utf-8"))["line"] != "":
            fail("an empty line was not kept as an empty line")


def check_escape() -> None:
    """Contract 2."""
    with tempfile.TemporaryDirectory(prefix="desktop-report-") as name:
        fixture = Fixture(Path(name))
        result = fixture.press("report", prompt="escape")
        if result.returncode != 0:
            fail(f"Escape is reported as a failure ({result.returncode}): {result.stderr.strip()}")
        if fixture.names()[:1] != ["grim"] or fixture.names()[-1] != "rofi":
            fail(f"Escape did not end the report at the prompt: {fixture.names()}")
        if fixture.state.exists() or (fixture.home / ".local").exists() or (fixture.home / "Pictures").exists():
            fail("Escape left a directory behind")
        if fixture.leftovers():
            fail(f"Escape left temporary files behind: {fixture.leftovers()}")
        if result.stdout.strip():
            fail(f"Escape still printed a report: {result.stdout!r}")

        # No photograph, no report: the prompt does not even open.
        result = fixture.press("report", STUB_GRIM="down")
        if result.returncode == 0 or fixture.names() != ["grim"] or fixture.state.exists() or fixture.leftovers():
            fail(f"a report without a photograph went on: {fixture.names()}")

        # A prompt that could not ask is not an answer: nothing is kept
        # either, and the helper says that it failed.
        result = fixture.press("report", prompt="broken")
        if result.returncode == 0 or result.stdout.strip() or not result.stderr.strip():
            fail("a prompt that could not ask was taken for an answer or for Escape")
        if fixture.state.exists() or fixture.leftovers() or "osd" in fixture.log.read_text(encoding="utf-8"):
            fail("a prompt that could not ask left something behind, or the shell said saved")


def check_without_shell() -> None:
    """Contract 3: a missing shell, a hung one, and each other source alone."""
    for shell, direct in (("down", False), ("hung", False), ("deaf", False), ("hung", True), ("deaf", True)):
        with tempfile.TemporaryDirectory(prefix="desktop-report-") as name:
            fixture = Fixture(Path(name), direct_timeout=direct)
            result = fixture.press("report", shell=shell)
            directory, report = one_report(fixture, result, f"a report with the shell {shell}")
            if direct:
                # The shell is asked before the prompt and told at the end.
                end = f"qs {'KILL' if shell == 'deaf' else 'TERM'}"
                ended, alive = fixture.bounded()
                if ended != [end, "journalctl answered", "git answered", end]:
                    fail(f"with {fixture.timeout} and the shell {shell} the reads ended as {ended}")
                if alive:
                    fail(f"with {fixture.timeout} and the shell {shell} a process outlived its read: {alive}")
            if report["page"] != "unknown" or report["focus"] != "unknown":
                fail(f"with the shell {shell} the page and the focus are not unknown: {report}")
            if report["revision"] != REVISION or len(report["colour_service"]) != 20:
                fail(f"with the shell {shell} the report lost what the shell does not tell: {report}")
            if (directory / "screen.png").read_bytes() != PNG + b"before":
                fail(f"with the shell {shell} the photograph is not the one from before the prompt")
            asked = [call for call in fixture.calls()[:fixture.names().index("rofi")] if call[0] == "qs"]
            # A shell that does not answer the first question is not asked the second.
            if len(asked) != 1:
                fail(f"a shell that is {shell} was asked {len(asked)} times before the prompt")

    with tempfile.TemporaryDirectory(prefix="desktop-report-") as name:
        fixture = Fixture(Path(name))
        for what, extra, field in (
                ("the journal cannot be read", {"STUB_JOURNAL": "down"}, "colour_service"),
                ("the checkout is no repository", {"STUB_GIT": "down"}, "revision"),
                ("the checkout answers something else", {"STUB_REVISION": TITLE}, "revision"),
                ("the host records no checkout",
                 {"HYPERLAB_CHECKOUT_POINTER": str(fixture.base / "absent")}, "revision")):
            shutil.rmtree(fixture.state, ignore_errors=True)
            result = fixture.press("report", **extra)
            _, report = one_report(fixture, result, f"a report when {what}")
            unknown = sorted(key for key, value in report.items() if value == "unknown")
            if unknown != [field]:
                fail(f"when {what}, unknown is written for {unknown}, not only for {field}")
            if TITLE in json.dumps(report):
                fail(f"when {what}, an unexpected answer reached the report")
        # An answer far longer than the read it should be is not believed,
        # and never costs the report: the line is typed by then.
        shutil.rmtree(fixture.state, ignore_errors=True)
        fixture.answers({**PAGE, "more": "x" * 300000}, {**FOCUS, "more": "x" * 300000})
        result = fixture.press("report")
        _, report = one_report(fixture, result, "a report beside a shell that answers without end")
        if report["page"] != "unknown" or report["focus"] != "unknown" or report["revision"] != REVISION:
            fail(f"an answer of 300000 characters was believed, or cost the rest: {sorted(report.items())[:3]}")
        fixture.answers(PAGE, FOCUS)
        # Rows of 2000 characters, and one row longer than all that is kept:
        # in bytes, four times as much as in characters.
        for width, rows in (("2000", 10), ("40000", 1)):
            shutil.rmtree(fixture.state, ignore_errors=True)
            result = fixture.press("report", STUB_JOURNAL_WIDTH=width)
            _, report = one_report(fixture, result, f"a report beside journal rows of {width} characters")
            lines = report["colour_service"]
            if lines == "unknown":
                fail(f"journal rows of {width} characters were not read at all")
            if not isinstance(lines, list) or not rows <= len(lines) <= 20 or report["page"] != PAGE \
                    or any(not isinstance(line, str) or len(line) > 1000 for line in lines):
                fail(f"journal rows of {width} characters were kept whole, or cost the newest rows or the page")
            if width == "2000" and '"n":24' not in lines[-1]:
                fail("very long rows in the journal cost the newest row")

        fixture.pointer.write_text("relative/checkout\n", encoding="utf-8")
        shutil.rmtree(fixture.state, ignore_errors=True)
        result = fixture.press("report")
        _, report = one_report(fixture, result, "a report with a relative checkout")
        if report["revision"] != "unknown" or "git" in fixture.names():
            fail("a checkout that is not an absolute path was asked for its revision")


def check_clipboard() -> None:
    """Contract 4, and the other modes as they were."""
    with tempfile.TemporaryDirectory(prefix="desktop-report-") as name:
        fixture = Fixture(Path(name))
        for prompt in ("a line", "", "escape"):
            fixture.press("report", prompt=prompt)
            if "wl-copy" in fixture.names() or "slurp" in fixture.names():
                fail(f"a report used the clipboard or asked for a region: {fixture.names()}")
        shutil.rmtree(fixture.state, ignore_errors=True)
        archive = fixture.home / "Pictures/Screenshots"
        for arguments, programs in ((["full"], ["xdg-user-dir", "grim", "wl-copy"]),
                                    ([], ["xdg-user-dir", "grim", "wl-copy"]),
                                    (["region"], ["xdg-user-dir", "slurp", "grim", "wl-copy"]),
                                    (["region", "choose"], ["xdg-user-dir", "slurp", "grim", "rofi", "wl-copy"])):
            shutil.rmtree(archive, ignore_errors=True)
            result = fixture.press(*arguments)
            if result.returncode != 0:
                fail(f"mode {arguments} failed: {result.stderr.strip()}")
            if fixture.names() != programs:
                fail(f"mode {arguments} ran {fixture.names()}, not {programs}")
            if fixture.calls()[-1] != ["wl-copy", "--type", "image/png"]:
                fail(f"mode {arguments} no longer copies the picture")
            pictures = list(archive.iterdir())
            if len(pictures) != 1 or pictures[0].read_bytes()[:8] != PNG or mode(pictures[0]) != 0o600 \
                    or result.stdout.strip() != str(pictures[0]):
                fail(f"mode {arguments} did not archive one private picture: {pictures}")
            if fixture.state.exists() or fixture.leftovers():
                fail(f"mode {arguments} left a report or a temporary file")
        for arguments in (["report", "choose"], ["report", "archive"], ["reports"]):
            result = fixture.press(*arguments)
            if result.returncode != 2 or "grim" in fixture.names() or fixture.state.exists():
                fail(f"{arguments} is not refused as a usage error before anything is done")


def check_no_title() -> None:
    """Contract 5: only the named fields, and only in their fixed shapes."""
    with tempfile.TemporaryDirectory(prefix="desktop-report-") as name:
        fixture = Fixture(Path(name))
        # A title beside the fields the helper knows: the fields stay, it goes.
        fixture.answers({**PAGE, "title": TITLE, "machine": TITLE, "output": TITLE},
                        {**FOCUS, "title": TITLE, "app_id": TITLE, "words": TITLE})
        result = fixture.press("report")
        directory, report = one_report(fixture, result, "a report beside a title")
        if report["page"] != PAGE or report["focus"] != FOCUS:
            fail(f"an extra field changed what the report says: {report}")
        if TITLE in (directory / "report.json").read_text(encoding="utf-8"):
            fail("a window title reached report.json beside the reviewed fields")

        # A title inside one of them: that answer is not believed at all.
        for field in FOCUS:
            shutil.rmtree(fixture.state)
            fixture.answers(PAGE, {**FOCUS, field: TITLE})
            _, report = one_report(fixture, fixture.press("report"), f"a report with a title as {field}")
            if report["focus"] != "unknown" or report["page"] != PAGE or TITLE in json.dumps(report):
                fail(f"a title in the focus field {field} reached report.json: {report}")
        for field in PAGE:
            shutil.rmtree(fixture.state)
            fixture.answers({**PAGE, field: TITLE}, FOCUS)
            _, report = one_report(fixture, fixture.press("report"), f"a report with a title as {field}")
            if report["page"] != "unknown" or report["focus"] != FOCUS or TITLE in json.dumps(report):
                fail(f"a title in the page field {field} reached report.json: {report}")
        for answer in (TITLE, [TITLE], {"kind": {"title": TITLE}}, None, {k: v for k, v in FOCUS.items() if k != "kind"}):
            shutil.rmtree(fixture.state)
            fixture.answers(answer, answer)
            _, report = one_report(fixture, fixture.press("report"), "a report with a malformed answer")
            if report["page"] != "unknown" or report["focus"] != "unknown" or TITLE in json.dumps(report):
                fail(f"a malformed answer of the shell reached report.json: {report}")

        # Only the first line of what was typed, and not without end.
        shutil.rmtree(fixture.state)
        _, report = one_report(fixture, fixture.press("report", prompt="first\nsecond"), "a two-line answer")
        if report["line"] != "first":
            fail(f"the report kept more than one line: {report['line']!r}")
        shutil.rmtree(fixture.state)
        _, report = one_report(fixture, fixture.press("report", prompt="x" * 5000), "a very long line")
        if len(report["line"]) != 500:
            fail(f"a very long line was kept whole or lost: {len(report['line'])} characters")


def check_limit() -> None:
    """Contract 7, and a reports directory that is not what it should be."""
    with tempfile.TemporaryDirectory(prefix="desktop-report-") as name:
        fixture = Fixture(Path(name))
        fixture.reports.mkdir(parents=True)
        fixture.reports.chmod(0o755)
        for index in range(LIMIT - 1):
            (fixture.reports / f"20261224-{index:06d}").mkdir()
        result = fixture.press("report")
        if result.returncode != 0 or len(fixture.saved()) != LIMIT:
            fail(f"report number {LIMIT} was not saved: {result.stderr.strip()}")
        if mode(fixture.reports) != 0o700:
            fail("a reports directory that others could read was not made private")
        kept = [path.name for path in fixture.saved()]
        for prompt in ("one more", "escape"):
            result = fixture.press("report", prompt=prompt)
            if result.returncode == 0 or result.stdout.strip():
                fail(f"a report beyond {LIMIT} was accepted")
            if [path.name for path in fixture.saved()] != kept:
                fail(f"at {LIMIT} reports the key added or deleted one")
            calls = fixture.calls()
            if len(calls) != 1 or calls[0][:2] != ["rofi", "-e"] or str(LIMIT) not in calls[0]:
                fail(f"at {LIMIT} reports the key did not say so and stop: {calls}")
            if fixture.leftovers():
                fail(f"at {LIMIT} reports a temporary file was left: {fixture.leftovers()}")
        # A leftover of an interrupted run is not a report.
        (fixture.reports / kept[0]).rmdir()
        (fixture.reports / ".incoming.old").mkdir()
        if fixture.press("report").returncode != 0 or len(fixture.saved()) != LIMIT + 1:
            fail("a leftover staging directory was counted as a report")

    cases = [
        ("a link", lambda reports, elsewhere: reports.symlink_to(elsewhere, target_is_directory=True)),
        ("a file", lambda reports, elsewhere: reports.write_text("", encoding="utf-8")),
    ]
    # Root reads and writes whatever the mode says, so for root these two
    # directories are usable and there is nothing to refuse.
    if os.geteuid() != 0:
        cases += [
            ("unreadable", lambda reports, elsewhere: (reports.mkdir(), reports.chmod(0o300))),
            ("read-only", lambda reports, elsewhere: (reports.mkdir(), reports.chmod(0o500))),
        ]
    for what, build in cases:
        with tempfile.TemporaryDirectory(prefix="desktop-report-") as name:
            fixture = Fixture(Path(name))
            elsewhere = fixture.base / "elsewhere"
            elsewhere.mkdir()
            fixture.reports.parent.mkdir(parents=True)
            build(fixture.reports, elsewhere)
            result = fixture.press("report")
            if fixture.reports.is_dir() and not fixture.reports.is_symlink():
                fixture.reports.chmod(0o700)
            if result.returncode == 0 or fixture.names() or list(elsewhere.iterdir()) or fixture.leftovers():
                fail(f"a reports directory that is {what} was used: {fixture.names()}")


def check_keys() -> None:
    """Contract 6: Sway, Hyprland and the key sheet."""
    modes = {"Print": "full", "Shift+Print": "region", "Ctrl+Print": "region choose", "$mod+Print": "report"}
    sway = {}
    for line in SWAY.read_text(encoding="utf-8").splitlines():
        words = line.split()
        if words[:1] == ["bindsym"] and "Print" in words[1].split("+"):
            if words[1] in sway:
                fail(f"Sway binds {words[1]} twice")
            sway[words[1]] = " ".join(words[2:])
    if sway != {key: f"exec {COMMAND} {value}" for key, value in modes.items()}:
        fail(f"Sway binds the Print keys to {sway}")

    hyprland = {chord: (kind, command, flags)
                for submap, chord, kind, command, flags in key_sheet.executed_bindings()
                if submap == "global" and "Print" in chord.split(" + ")}
    expected = {key.replace("$mod", "SUPER").replace("Shift", "SHIFT").replace("Ctrl", "CTRL").replace("+", " + "):
                ("exec", f"{COMMAND} {value}", "") for key, value in modes.items()}
    if hyprland != expected:
        fail(f"Hyprland binds the Print keys to {hyprland}, Sway to {sway}")

    rows = {row["keys"]: row["does"] for row in key_sheet.sheet_chords()}
    listed = {key for key in rows if "Print" in key.split("+")}
    if listed != {chord.replace(" + ", "+") for chord in expected}:
        fail(f"the key sheet lists {sorted(listed)} for the Print keys")
    if "report" not in rows["SUPER+Print"].lower() or str(LIMIT) not in rows["SUPER+Print"]:
        fail(f"the key sheet does not say what SUPER+Print keeps, and how many: {rows['SUPER+Print']!r}")


SCENARIO = """
            const real = @@PROVENANCE@@;
            const title = @@TITLE@@;
            function answer(provenance) {
                sharedState.applyProvenancePayload(JSON.stringify({
                    "schema": 1, "status": "ok",
                    "request": sharedState.provenanceRequest, "provenance": provenance }));
            }
            function focus(pid, app, windowId, wayland) {
                const snapshot = { "pid": pid, "app_id": app, "window_id": windowId,
                                   "title": title, "fullscreen": false };
                if (wayland === true)
                    snapshot.xwayland = false;
                sharedState.applyFocusPayload(JSON.stringify(snapshot));
            }
            const networks = ipcTarget("networks");
            const osdTarget = ipcTarget("osd");
            check(networks !== null && typeof networks.focus === "function",
                  "the report reaches no networks.focus receiver");
            check(osdTarget !== null && typeof osdTarget.show === "function",
                  "the report reaches no osd.show receiver");
            if (window.firstFailure >= 0) { Qt.exit(@@BASE@@ + window.firstFailure); return; }
            const fields = "identity,kind,machine,reason,refusal,state";
            function read(what) {
                const text = networks.focus();
                const value = JSON.parse(text);
                check(Object.keys(value).sort().join(",") === fields,
                      what + ": the read has other fields than the six reviewed ones");
                check(Object.keys(value).every(key => typeof value[key] === "string"),
                      what + ": a field of the read is not a word");
                check(text.indexOf(title) < 0 && text.indexOf("looking-glass-client") < 0
                      && text.indexOf("0x21") < 0 && text.indexOf("901") < 0,
                      what + ": the read tells the window's title, application, id or process");
                return value;
            }
            function same(value, kind, identity, machine, state, reason) {
                return value.kind === kind && value.identity === identity && value.machine === machine
                    && value.state === state && value.reason === reason;
            }
            // A window still being resolved: unknown, as the rail says.
            focus(901, "looking-glass-client", "0x21", false);
            let value = read("a window being resolved");
            check(same(value, "unknown", "", "", "resolving", sharedState.focusedProvenance.reasonCode)
                  && sharedState.focusedMachine.kind === "unknown",
                  "a window being resolved does not read unknown and resolving");

            // A verified guest window: its Machine and its network.
            answer(real.dev);
            value = read("a guest window");
            check(same(value, "machine", "dev", real.dev.domain, "resolved", real.dev.reason)
                  && value.refusal === "" && sharedState.focusedMachine.kind === "machine",
                  "a verified guest window does not read as its Machine and network");

            // The rail shows no identity its palette cannot draw, and the
            // read says what the rail shows.
            const palette = sharedTheme.palette;
            const partial = Object.assign({}, palette);
            delete partial["dom_services"];
            sharedTheme.palette = partial;
            check(!sharedTheme.provenanceAvailable, "the partial palette is still complete");
            check(same(read("a guest window under a partial palette"),
                       "unknown", "", "", "resolved", real.dev.reason),
                  "the read names an identity the rail does not show");
            sharedTheme.palette = palette;
            check(read("a guest window, palette restored").kind === "machine",
                  "restoring the palette did not restore the read");

            // A window the host cannot place, with the resolver's refusal.
            focus(910, "foot", "0x10", true);
            answer(Object.assign({}, real.windows.foot, { "transport_refusal": "ssh-peer-unproven" }));
            value = read("an unplaced window");
            check(same(value, "unknown", "", "", "unresolved", real.windows.foot.reason)
                  && value.refusal === "ssh-peer-unproven",
                  "a window the host cannot place does not read unknown with its refusal");

            // A proven Host window, and the empty desktop.
            focus(920, "foot", "0x20", true);
            answer(real.host);
            value = read("a Host window");
            check(same(value, "host", "host", "", "resolved", real.host.reason),
                  "a proven Host window does not read host");
            focus(null, "", "", false);
            answer(real.desktop);
            check(same(read("the desktop"), "host", "host", "", "resolved", real.desktop.reason),
                  "the empty desktop does not read host");

            // The read changes nothing: no ring, no request, the same answer twice.
            const asked = sharedState.provenanceRequest;
            const shown = sharedState.networksShown;
            check(networks.focus() === networks.focus() && sharedState.provenanceRequest === asked
                  && sharedState.networksShown === shown && sharedActions.invoked.length === 0,
                  "reading the focus changed the shell");

            // "Report saved": one more short message, with no value from the caller.
            check(osdTarget.show("theme") === "shown" && osd.label === "Theme",
                  "the default kind lost its words to the report");
            check(osdTarget.show("reports") === "refused" && osdTarget.show("report saved") === "refused"
                  && sharedSurfaces.osdKind === "theme",
                  "a kind that is not reviewed was shown");
            check(sharedSurfaces.validOsdKind("report"), "report is not a kind of short message");
            check(osdTarget.show("report") === "shown" && sharedSurfaces.osdKind === "report"
                  && !sharedSurfaces.osdPending && sharedSurfaces.osdFailure === "",
                  "the shell did not accept the saved report's message");
            // The card draws its label in capitals and its value like "Muted" or "Failed".
            check(osd.shown && osd.label === "Report" && osd.value === "Saved",
                  "the short message does not say Report saved: " + osd.label + " " + osd.value);
            check(osd.glyph === sharedIcons.check && !osd.hasProgress,
                  "the saved report's message draws a level or another kind's icon");
"""


def check_shell() -> None:
    """Contract 8, in the real shell files, offscreen."""
    runner = shutil.which("qmlscene", path="/usr/lib/qt6/bin") or shutil.which("qmlscene6")
    if not runner:
        if os.environ.get("HYPERLAB_REQUIRE_QML_RUNTIME") == "1":
            fail("Qt 6 qmlscene is required")
        print("  shell read and short message SKIPPED, no Qt 6 qmlscene")
        return
    if runtime.OUT:
        Path(runtime.OUT).mkdir(parents=True, exist_ok=True)
    directory = runtime.stage()
    try:
        out = str(Path(runtime.OUT) / "report-saved.png") if runtime.OUT else ""
        body = (SCENARIO.replace("@@PROVENANCE@@", json.dumps(runtime.resolver_answers()))
                .replace("@@TITLE@@", json.dumps(TITLE))
                .replace("@@BASE@@", str(runtime.FAILURE_BASE)))
        source, messages = runtime.scenario_source(1920, 1080, runtime.machines(4), body, out=out)
        runtime.run(runner, directory, "report", runtime.with_receivers(source, directory), messages)
    finally:
        shutil.rmtree(directory, ignore_errors=True)


CHECKS = (check_keys, check_saved, check_escape, check_without_shell, check_clipboard,
          check_no_title, check_limit, check_shell)


def main(arguments: list[str]) -> int:
    known = {check.__name__: check for check in CHECKS}
    if any(name not in known for name in arguments):
        fail(f"no such check: {arguments}; there are {sorted(known)}")
    for check in ([known[name] for name in arguments] or CHECKS):
        check()
    print("Desktop report contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
