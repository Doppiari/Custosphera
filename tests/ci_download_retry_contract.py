#!/usr/bin/env python3
"""CI downloads survive one failed answer and use only pinned bytes.

The toolchain step downloads release archives with curl. On 2026-12-01 one
release download was answered with status 618, which curl's `--retry` does
not count as transient, and CI stopped
(problems/ci-download-gave-up-on-an-unlisted-status.md).

This contract parses .github/workflows/ci.yml and holds every curl command
in every run block to one modelled form: `--fail`, `--retry N` (N >= 1),
`--retry-all-errors`, one https URL and an `--output` file under
`${RUNNER_TEMP}`, alone on its line, followed at once by a SHA-256 check of
that file. The pin decides only while a failed command stops the step, so
a step that downloads must run under a shell that GitHub starts with `-e`
(the default, `bash` or `sh`), must not turn errexit off with `set +...`
anywhere on a line, must define no shell function, and must hold no group,
subshell, command substitution, negation, `||` list or compound command
(`if`, `while`, `until`, `for`, `case`, `select`, `coproc`), where Bash
ignores errexit or runs the check apart from the step. Neither it, its job nor the workflow may set
`continue-on-error`, `defaults`, an `env` that is not a mapping, or the
`env` keys `BASH_ENV`, `ENV` or `SHELLOPTS`, which the shell reads as it
starts. Then it runs each real argv against a local server that redirects
like the release host and answers 618 once: curl must exit 0 with exactly
the bytes served. The same argv without `--retry-all-errors` must fail with
22, which shows the fixture reproduces the runner's failure.
"""

from __future__ import annotations

import http.server
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ci_verify_parity_contract import UniqueKeyLoader

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = Path(".github/workflows/ci.yml")

# The status one release download was answered with on 2026-12-01.
UNLISTED_STATUS = 618
CURL_HTTP_ERROR = 22
RUNNER_TEMP = "${RUNNER_TEMP}/"
FLAGS = frozenset({"--fail", "--location", "--retry-all-errors"})
VALUED = frozenset({"--retry", "--output"})
OPERATORS = frozenset("|&;()<>")
DIGEST = re.compile(r"[0-9a-f]{64}")
PLAIN_NAME = re.compile(r"[A-Za-z0-9._-]+")
# GitHub starts a run block in these with -e (jobs.<id>.steps[*].shell).
ERREXIT_SHELLS = (None, "bash", "sh")
# Bash ignores errexit inside a group, subshell, negation, `||` list or
# condition whose status is tested, and in a command substitution; a
# coproc runs apart from the step.
ERREXIT_ESCAPE_WORDS = frozenset({"{", "}", "!"})
ERREXIT_ESCAPE_OPERATORS = ("(", ")", "||")
COMPOUND_WORDS = frozenset({"if", "while", "until", "for", "case", "select", "coproc"})
# Read by the shell GitHub starts before the run block (bash, and sh as dash).
SHELL_STARTUP_ENV = frozenset({"BASH_ENV", "ENV", "SHELLOPTS"})


@dataclass(frozen=True)
class Download:
    where: str
    argv: tuple[str, ...]
    url: str
    output: str


def logical_lines(script: str) -> list[str]:
    """Join backslash-newline continuations the way the shell does."""
    return script.replace("\\\n", "").splitlines()


def tokens(line: str) -> list[str]:
    lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = "#"
    return list(lexer)


def is_operator(token: str) -> bool:
    return bool(token) and set(token) <= OPERATORS


def program(token: str) -> str:
    return token.rsplit("/", 1)[-1]


def parse_curl(argv: list[str], where: str, errors: list[str]) -> Download | None:
    seen: Counter[str] = Counter()
    values: dict[str, str] = {}
    urls: list[str] = []
    index = 1
    while index < len(argv):
        word = argv[index]
        if word in FLAGS:
            seen[word] += 1
        elif word in VALUED:
            seen[word] += 1
            if index + 1 == len(argv):
                errors.append(f"{where}: {word} has no value")
                return None
            values[word] = argv[index + 1]
            index += 1
        elif word.startswith("-"):
            errors.append(f"{where}: curl option {word!r} is not one this contract models")
            return None
        else:
            urls.append(word)
        index += 1

    failed = False
    for option, count in sorted(seen.items()):
        if count > 1:
            errors.append(f"{where}: curl repeats {option}")
            failed = True
    for flag in ("--fail", "--retry-all-errors"):
        if not seen[flag]:
            errors.append(f"{where}: curl lacks {flag}")
            failed = True
    retry = values.get("--retry")
    if retry is None or not retry.isdigit() or int(retry) < 1:
        errors.append(f"{where}: curl --retry must be at least 1, not {retry!r}")
        failed = True
    if len(urls) != 1 or not urls[0].startswith("https://"):
        errors.append(f"{where}: curl must name exactly one https URL, not {urls}")
        failed = True
    output = values.get("--output")
    if (
        output is None
        or not output.startswith(RUNNER_TEMP)
        or not PLAIN_NAME.fullmatch(output[len(RUNNER_TEMP):])
    ):
        errors.append(f"{where}: curl --output must be a plain file name under {RUNNER_TEMP}, not {output!r}")
        failed = True
    if failed:
        return None
    assert output is not None
    return Download(where, tuple(argv), urls[0], output)


def pinned(line_tokens: list[str], output: str) -> bool:
    if len(line_tokens) != 5:
        return False
    echo, record, pipe, checker, check = line_tokens
    digest, separator, path = record.partition("  ")
    return (
        (echo, pipe, checker, check) == ("echo", "|", "sha256sum", "--check")
        and separator == "  "
        and DIGEST.fullmatch(digest) is not None
        and path == output
    )


def downloads_in(script: str, label: str, errors: list[str]) -> list[Download]:
    found: list[Download] = []
    pending: Download | None = None
    for number, line in enumerate(logical_lines(script), start=1):
        where = f"{label} line {number}"
        try:
            words = tokens(line)
        except ValueError as exc:
            errors.append(f"{where} cannot be tokenised: {exc}")
            return found
        if not words:
            continue
        if pending is not None:
            if not pinned(words, pending.output):
                errors.append(
                    f"{pending.where}: the download is not followed by a SHA-256 check of its output "
                    f"{pending.output!r}"
                )
            pending = None
        names = [program(word) for word in words]
        if "wget" in names:
            errors.append(f"{where}: wget is not a modelled download; use the curl form")
        if "curl" not in names:
            continue
        if names.count("curl") != 1 or names[0] != "curl":
            errors.append(f"{where}: curl must be the first and only command on its line")
            continue
        if any(is_operator(word) for word in words):
            errors.append(f"{where}: a curl line must hold no shell operator, pipe or redirection")
            continue
        download = parse_curl(words, where, errors)
        if download is not None:
            found.append(download)
            pending = download
    if pending is not None:
        errors.append(f"{pending.where}: the download is the last command of its block, with no SHA-256 check")
    return found


def errexit_errors(script: str, step: dict[str, Any], containers: list[tuple[str, Any]], label: str) -> list[str]:
    """Refuse what would let a step go on after a failed SHA-256 check."""
    errors: list[str] = []
    shell = step.get("shell")
    if not (shell is None or (isinstance(shell, str) and shell in ERREXIT_SHELLS)):
        errors.append(
            f"{label} downloads under shell {shell!r}; a failed SHA-256 check must stop the step "
            "(leave shell unset, or use bash or sh)"
        )
    for where, mapping in [(label, step), *containers]:
        if not isinstance(mapping, dict):
            continue
        for key in ("continue-on-error", "defaults"):
            if key in mapping:
                errors.append(f"{where} sets {key!r}, which could let a failed SHA-256 check pass")
        if "env" in mapping:
            env = mapping["env"]
            if not isinstance(env, dict):
                errors.append(f"{where} sets an env that is not a mapping; its keys cannot be checked")
                continue
            for key in sorted(str(name) for name in env if str(name) in SHELL_STARTUP_ENV):
                errors.append(
                    f"{where} sets env {key!r}, which the step's shell reads as it starts; "
                    "a failed SHA-256 check must stop the step"
                )
    for number, line in enumerate(logical_lines(script), start=1):
        try:
            words = tokens(line)
        except ValueError:
            continue
        # Anywhere on the line: `true && set +e` and `builtin set +e` act like `set +e`.
        if any(
            program(word) == "set" and any(later.startswith("+") for later in words[index + 1:])
            for index, word in enumerate(words)
        ):
            errors.append(f"{label} line {number}: `set +...` in a download step could turn errexit off")
        for index, word in enumerate(words):
            command_position = index == 0 or is_operator(words[index - 1])
            if (
                word in ERREXIT_ESCAPE_WORDS
                or "`" in word
                or (is_operator(word) and any(part in word for part in ERREXIT_ESCAPE_OPERATORS))
                or (command_position and word in COMPOUND_WORDS)
            ):
                errors.append(
                    f"{label} line {number}: {word!r} in a download step could run a failed check "
                    "with errexit ignored"
                )
        # A function called as `f || true` runs its body with errexit ignored.
        if "()" in words or "function" in words or any(
            first == "(" and second == ")" for first, second in zip(words, words[1:])
        ):
            errors.append(
                f"{label} line {number}: a download step defines a shell function, "
                "whose failures a caller could ignore"
            )
    return errors


def load_downloads(root: Path, errors: list[str]) -> list[Download]:
    path = root / WORKFLOW
    try:
        if path.resolve() != path or not stat.S_ISREG(path.lstat().st_mode):
            errors.append(f"{WORKFLOW}: must be a regular, unredirected file")
            return []
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        errors.append(f"cannot read {WORKFLOW}: {exc}")
        return []
    try:
        workflow: Any = yaml.load(text, Loader=UniqueKeyLoader)
    except (yaml.YAMLError, TypeError, ValueError) as exc:
        errors.append(f"{WORKFLOW} cannot be parsed: {exc}")
        return []
    jobs = workflow.get("jobs") if isinstance(workflow, dict) else None
    if not isinstance(jobs, dict) or not jobs:
        errors.append(f"{WORKFLOW} has no jobs mapping")
        return []

    found: list[Download] = []
    for job_name, job in jobs.items():
        steps = job.get("steps") if isinstance(job, dict) else None
        if not isinstance(steps, list):
            errors.append(f"job {job_name!r} steps must be a list")
            continue
        for number, step in enumerate(steps, start=1):
            if not isinstance(step, dict):
                errors.append(f"job {job_name!r} step {number} must be a mapping")
                continue
            if "run" not in step:
                continue
            label = f"{job_name} step {number} ({step.get('name', 'unnamed')!r})"
            if not isinstance(step["run"], str):
                errors.append(f"{label} run block must be a string")
                continue
            step_downloads = downloads_in(step["run"], label, errors)
            if step_downloads:
                errors.extend(
                    errexit_errors(
                        step["run"],
                        step,
                        [(f"job {job_name!r}", job), ("the workflow", workflow)],
                        label,
                    )
                )
            found.extend(step_downloads)
    if not found and not errors:
        errors.append(f"{WORKFLOW} holds no curl download in the modelled form; nothing was checked")
    return found


class ReleaseHost(http.server.BaseHTTPRequestHandler):
    """Redirect /<key>/download to /<key>/asset; refuse each asset once with 618."""

    payload = b""
    lock = threading.Lock()
    asset_requests: Counter[str] = Counter()

    def do_GET(self) -> None:  # noqa: N802 - the http.server API
        parts = self.path.strip("/").split("/")
        if len(parts) != 2:
            self.send_error(404)
            return
        key, leaf = parts
        if leaf == "download":
            self.send_response(302)
            self.send_header("Location", f"/{key}/asset")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if leaf != "asset":
            self.send_error(404)
            return
        with self.lock:
            self.asset_requests[key] += 1
            first = self.asset_requests[key] == 1
        body = b"refused once\n" if first else self.payload
        self.send_response(UNLISTED_STATUS if first else 200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - inherited name
        return


def fetch(download: Download, argv: list[str], port: int, key: str, base: Path) -> tuple[int, Path, str]:
    output = base / key / download.output[len(RUNNER_TEMP):]
    output.parent.mkdir()
    local = []
    for word in argv:
        if word == download.url:
            local.append(f"http://127.0.0.1:{port}/{key}/download")
        elif word == download.output:
            local.append(str(output))
        else:
            local.append(word)
    home = base / key / "home"
    home.mkdir()
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "CURL_HOME": str(home),
        "XDG_CONFIG_HOME": str(home),
        "LC_ALL": "C",
    }
    completed = subprocess.run(
        local, env=env, capture_output=True, text=True, timeout=120, check=False
    )
    lines = completed.stderr.strip().splitlines()
    return completed.returncode, output, lines[-1] if lines else ""


def behaviour_errors(found: list[Download]) -> list[str]:
    errors: list[str] = []
    curl = shutil.which("curl")
    if curl is None:
        return ["curl is not installed; the downloads cannot be exercised"]
    ReleaseHost.payload = os.urandom(65536)
    ReleaseHost.asset_requests = Counter()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ReleaseHost)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with tempfile.TemporaryDirectory(prefix="hyperlab-ci-download-") as tmp:
            base = Path(tmp)
            for index, download in enumerate(found):
                without = [word for word in download.argv if word != "--retry-all-errors"]
                code, _, stderr = fetch(download, without, port, f"plain{index}", base)
                if code != CURL_HTTP_ERROR or ReleaseHost.asset_requests[f"plain{index}"] != 1:
                    errors.append(
                        f"{download.where}: the fixture does not reproduce the runner: without "
                        f"--retry-all-errors curl exited {code} after "
                        f"{ReleaseHost.asset_requests[f'plain{index}']} asset request(s) ({stderr})"
                    )
                key = f"real{index}"
                code, output, stderr = fetch(download, list(download.argv), port, key, base)
                if code != 0:
                    errors.append(
                        f"{download.where}: curl exited {code} after one {UNLISTED_STATUS} answer ({stderr})"
                    )
                elif not output.is_file() or output.read_bytes() != ReleaseHost.payload:
                    errors.append(f"{download.where}: curl exited 0 without exactly the served bytes")
                elif ReleaseHost.asset_requests[key] != 2:
                    errors.append(
                        f"{download.where}: expected one refused and one served asset request, "
                        f"saw {ReleaseHost.asset_requests[key]}"
                    )
    except (OSError, subprocess.TimeoutExpired) as exc:
        errors.append(f"the download fixture could not run: {exc}")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)
    return errors


def collect_errors(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    found = load_downloads(root.resolve(), errors)
    if errors:
        return errors
    return behaviour_errors(found)


def main() -> int:
    errors = collect_errors()
    if errors:
        print("CI DOWNLOAD RETRY CONTRACT FAILED", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print("ci download retry contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
