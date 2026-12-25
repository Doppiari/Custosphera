#!/usr/bin/env python3
"""Structural contract for the one installed theme, Trust Model, and the wallpaper modes."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTROLLER = ROOT / "roles/host_desktop_sway/files/privatestack-theme.sh"
SHELL_UNIT = "roles/host_desktop_hyprland/files/hyperlab-quickshell.service"
WALLPAPER_UNIT = "roles/host_desktop_hyprland/files/hyperlab-hyprpaper.service"
RESTORE_HOOK = "-/usr/bin/timeout 5s /usr/local/bin/privatestack-theme wallpaper-start"
SHELL_STATE = "roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml"
# A saved choice that is not exactly one mode and at most one newline.
UNCLEAR_CHOICES = (
    b"personal\nproduct\n", b"product\npersonal\n", b"banana\n", b"", b"\n",
    b"personal\n\n", b" personal\n", b"personal \n", b"personal\r\n", b"personal\0\n",
)
# How long a step may take on a busy computer before the contract gives up.
PATIENCE = 40


def wallpaper_migration_contract() -> None:
    with tempfile.TemporaryDirectory(prefix="wallpaper-migration-") as directory:
        fixture = Path(directory)
        config = fixture / "config/hyperlab"
        state = fixture / "state/hyperlab"
        personal = fixture / "personal"
        trust = fixture / "trust/host"
        for path in (config, state, trust):
            path.mkdir(parents=True)
        guardian = fixture / "guardian.png"
        guardian.touch()
        for name in ("01.png", "02.png"):
            (trust / name).touch()
        adapter = fixture / "adapter"
        adapter.write_text(
            '#!/bin/sh\n'
            'test "$1" = wallpaper-set && test "$#" -eq 2 || exit 2\n'
            'if test -e "$RETRY"; then mv "$RETRY" "$RETRY.used"; exit 1; fi\n'
            'test ! -e "$REJECT" || exit 1\n'
            'printf "%s\\n" "$2" >"$WALLPAPER_LOG"\n',
            encoding="utf-8",
        )
        adapter.chmod(0o700)
        env = {
            "PATH": os.defpath,
            "XDG_CONFIG_HOME": str(config.parent),
            "XDG_STATE_HOME": str(state.parent),
            "XDG_DATA_HOME": str(fixture / "data"),
            "HYPERLAB_PERSONAL_WALLPAPER_ROOT": str(personal),
            "HYPERLAB_TRUST_WALLPAPER_ROOT": str(trust.parent),
            "HYPERLAB_PRODUCT_WALLPAPER": str(guardian),
            "HYPERLAB_COMPOSITOR_ADAPTER": str(adapter),
            "WALLPAPER_LOG": str(fixture / "wallpaper"),
            "RETRY": str(fixture / "retry"),
            "REJECT": str(fixture / "reject"),
        }

        def controller(*args: str, ok: bool = True) -> str:
            result = subprocess.run(
                ["bash", str(CONTROLLER), *args],
                env=env, capture_output=True, text=True, timeout=5, check=False,
            )
            require((result.returncode == 0) == ok, f"{args}: {result.stderr}")
            return result.stdout.strip()

        def selected(image: Path) -> None:
            require((fixture / "wallpaper").read_text().strip() == str(image),
                    f"compositor received the wrong wallpaper for {image.name}")
            require((state / "desktop-wallpaper").read_text().strip() == str(image),
                    "the last applied wallpaper disagrees with the compositor")

        # Fresh install. The first compositor request can precede IPC readiness.
        (fixture / "retry").touch()
        controller("wallpaper-start")
        selected(guardian)
        require((fixture / "retry.used").exists(), "startup did not retry IPC")
        require(controller("current") == "trust-model", "fresh theme fallback drifted")

        theme = config / "theme"
        wallpaper_mode = config / "wallpaper-mode"
        pool = config / "personal-wallpaper-pool"
        wallpaper_mode.write_text("personal\n", encoding="utf-8")
        index = state / "wallpaper-index"
        for old_theme in ("green", "violet", "blue", "red"):
            directory = personal / old_theme
            directory.mkdir()
            for name in ("01.png", "02.png", "03.png"):
                (directory / name).write_bytes(name.encode())
            theme.write_text(old_theme + "\n", encoding="utf-8")
            index.write_text("2\n", encoding="utf-8")
            controller("wallpaper-start")
            selected(directory / "03.png")
            require(theme.read_text().strip() == "trust-model", "legacy theme was kept")
            require(pool.read_text().strip() == old_theme, "personal pool was lost")
            require(wallpaper_mode.read_text().strip() == "personal", "personal mode was lost")
            controller("wallpaper-start")
            selected(directory / "03.png")
            require((directory / "03.png").read_bytes() == b"03.png", "personal image was rewritten")
            require(json.loads(controller("mode-json"))["class"] == "personal",
                    "personal mode is labelled as the trust pool")
            controller("next", "--quiet")
            selected(directory / "01.png")

        (fixture / "reject").touch()
        controller("next", "--quiet", ok=False)
        selected(personal / "red/01.png")
        require(index.read_text().strip() == "0", "failed IPC advanced the saved index")
        controller("mode-set", "product", ok=False)
        selected(personal / "red/01.png")
        require(controller("mode") == "personal", "failed IPC replaced the saved preference")
        (fixture / "reject").unlink()
        pool.write_text("../outside\n", encoding="utf-8")
        controller("wallpaper-start")
        selected(trust / "01.png")
        require(json.loads(controller("mode-json"))["class"] == "fallback",
                "missing personal pool did not report its fallback")
        require(wallpaper_mode.read_text().strip() == "personal", "fallback changed the preference")


# The compositor's side of a wallpaper change. "hold" keeps back the first
# request for a personal image, "hang" every request, until "release" exists;
# with "fail" the held one is then refused. The wait has a process group of
# its own, as the adapter's bounded hyprctl has, so a timeout that kills the
# controller's group leaves it behind.
BENCH_ADAPTER = r"""#!/bin/sh
cd "$BENCH" || exit 2
test "$1" = wallpaper-set && test "$#" -eq 2 || exit 2
printf '%s\n' "$2" >>requests
wait_for_release() {
    timeout 60 sh -c 'echo $$ >waiting.new && mv waiting.new waiting
        until test -e release; do sleep 0.02; done'
}
if test -e hang; then wait_for_release; exit 1; fi
case $2 in
    */personal/*)
        if mv hold held 2>/dev/null; then
            wait_for_release
            if test -e fail; then exit 1; fi
        fi
        ;;
esac
printf '%s\n' "$2" >displayed
"""
# A signal to the bar says that a change is complete: the lock is free then.
BENCH_PKILL = r"""#!/bin/sh
echo "$*" >>"$BENCH/signals"
flock -n "$BENCH/state/hyperlab/wallpaper.lock" true || echo "$*" >>"$BENCH/signals-under-lock"
"""
BENCH_FLOCK = """#!/bin/sh
test ! -e "$BENCH/no-lock" || exit 1
exec {flock} "$@"
"""


class Bench:
    """The real controller on private folders, with a compositor that can wait."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.home = root / "home"
        self.config = root / "config/hyperlab"
        self.state = root / "state/hyperlab"
        self.lock = self.state / "wallpaper.lock"
        self.choice = self.config / "wallpaper-mode"
        self.guardian = root / "guardian.png"
        self.personal = root / "personal/trust-model"
        for path in (self.home, self.config, self.state, self.personal, root / "bin",
                     root / "trust/host", root / "palettes"):
            path.mkdir(parents=True)
        self.guardian.touch()
        for name in ("01.png", "02.png", "03.png"):
            (self.personal / name).touch()
        for name in ("01.png", "02.png"):
            (root / "trust/host" / name).touch()
        (root / "palettes/trust-model").symlink_to(ROOT / "themes/trust-model/rendered")
        flock = shutil.which("flock")
        require(flock is not None, "flock is not installed")
        for name, body in (("adapter", BENCH_ADAPTER), ("pkill", BENCH_PKILL),
                           ("notify-send", "#!/bin/sh\nexit 0\n"),
                           ("flock", BENCH_FLOCK.format(flock=shlex.quote(str(flock))))):
            (root / "bin" / name).write_text(body, encoding="utf-8")
            (root / "bin" / name).chmod(0o700)
        self.env = {
            "PATH": f"{root / 'bin'}:{os.defpath}",
            "HOME": str(self.home),
            "BENCH": str(root),
            "XDG_CONFIG_HOME": str(self.config.parent),
            "XDG_STATE_HOME": str(self.state.parent),
            "XDG_DATA_HOME": str(root / "data"),
            "HYPERLAB_PALETTE_ROOT": str(root / "palettes"),
            "HYPERLAB_PERSONAL_WALLPAPER_ROOT": str(self.personal.parent),
            "HYPERLAB_TRUST_WALLPAPER_ROOT": str(root / "trust"),
            "HYPERLAB_PRODUCT_WALLPAPER": str(self.guardian),
            "HYPERLAB_COMPOSITOR_ADAPTER": str(root / "bin/adapter"),
            "HYPERLAB_THEME_SKIP_CONTROL_CENTER_RELOAD": "1",
            "HYPERLAB_THEME_DEFER_COMPOSITOR_RELOAD": "1",
        }

    def start(self, *args: str, wrapper: tuple[str, ...] = ()) -> subprocess.Popen[bytes]:
        # To a file: a request left behind would keep a pipe open.
        with (self.root / "errors").open("ab") as errors:
            return subprocess.Popen([*wrapper, "bash", str(CONTROLLER), *args], env=self.env,
                                    stdin=subprocess.DEVNULL, stdout=errors, stderr=errors)

    def run(self, *args: str, limit: float = PATIENCE) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["bash", str(CONTROLLER), *args], env=self.env, check=False,
                              capture_output=True, text=True, timeout=limit)

    def errors(self) -> str:
        return (self.root / "errors").read_text(encoding="utf-8")

    def displayed(self) -> str:
        path = self.root / "displayed"
        return path.read_text(encoding="utf-8").strip() if path.exists() else ""

    def waiting_for_lock(self) -> int:
        """How many processes the kernel lists as blocked on the wallpaper lock."""
        if not self.lock.exists():
            return 0
        inode = str(self.lock.stat().st_ino)
        lines = Path("/proc/locks").read_text(encoding="utf-8").splitlines()
        return sum(1 for line in lines if "-> FLOCK" in line
                   and line.split()[-3].split(":")[-1] == inode)

    def agrees_on(self, image: Path, mode: str, story: str) -> None:
        require(self.displayed() == str(image), f"{story}: the screen shows {self.displayed()!r}")
        require((self.state / "desktop-wallpaper").read_text(encoding="utf-8") == f"{image}\n",
                f"{story}: the recorded image is not the one on screen")
        require(self.choice.read_text(encoding="utf-8") == f"{mode}\n",
                f"{story}: the saved mode is {self.choice.read_text(encoding='utf-8')!r}")
        answer = self.run("mode-get")
        require((answer.returncode, answer.stdout) == (0, f"{mode}\n"),
                f"{story}: mode-get answers {answer.stdout!r}")


@contextmanager
def bench() -> Iterator[Bench]:
    with tempfile.TemporaryDirectory(prefix="wallpaper-bench-") as directory:
        fixture = Bench(Path(directory))
        try:
            yield fixture
        finally:
            # Let go of a request the stand-in still holds back.
            (fixture.root / "release").touch()
            waiting = fixture.root / "waiting"
            if waiting.exists():
                pid = int(waiting.read_text(encoding="utf-8"))
                until(lambda: not Path(f"/proc/{pid}").exists(), 10)


def until(condition: Callable[[], bool], limit: float = PATIENCE) -> bool:
    end = time.monotonic() + limit
    while not condition():
        if time.monotonic() >= end:
            return False
        time.sleep(0.02)
    return True


def older_start_newer_choice(held_request_fails: bool) -> None:
    """A personal start is held back while the operator chooses Product."""
    story = "older start, newer choice" + (", held request refused" if held_request_fails else "")
    with bench() as fixture:
        fixture.choice.write_text("personal\n", encoding="utf-8")
        (fixture.root / "hold").touch()
        if held_request_fails:
            (fixture.root / "fail").touch()
        restore = fixture.start("wallpaper-start")
        require(until((fixture.root / "waiting").exists), f"{story}: no personal request was made")
        chosen = fixture.start("mode-set", "product")
        # Either the choice waits for the older start, or it is complete.
        until(lambda: chosen.poll() is not None or fixture.waiting_for_lock() == 1, 10)
        (fixture.root / "release").touch()
        for name, process in (("the choice", chosen), ("the start", restore)):
            require(process.wait(timeout=PATIENCE) == 0, f"{story}: {name} failed: {fixture.errors()}")
        fixture.agrees_on(fixture.guardian, "product", story)


def hung_endpoint() -> None:
    """Hyprpaper's own hook is stopped in a request; the next choice works."""
    with bench() as fixture:
        fixture.choice.write_text("personal\n", encoding="utf-8")
        (fixture.root / "hang").touch()
        hook = shlex.split(RESTORE_HOOK.removeprefix("-"))
        require(hook[-2:] == ["/usr/local/bin/privatestack-theme", "wallpaper-start"],
                "the restore hook no longer ends with the controller's command")
        stopped = fixture.start("wallpaper-start", wrapper=tuple(hook[:-2]))
        require(stopped.wait(timeout=PATIENCE) == 124, "the hung restore was not stopped by its limit")
        (fixture.root / "hang").unlink()
        waiting = int((fixture.root / "waiting").read_text(encoding="utf-8"))
        os.kill(waiting, 0)  # The request outlived its controller, as hyprctl can.
        try:
            result = fixture.run("mode-set", "product", limit=15)
        except subprocess.TimeoutExpired:
            raise SystemExit("desktop theme contract: a stopped restore left the wallpaper lock "
                             "with its hung request") from None
        os.kill(waiting, 0)
        require(result.returncode == 0, f"a choice after a stopped restore failed: {result.stderr}")
        fixture.agrees_on(fixture.guardian, "product", "choice after a stopped restore")


def change_waits(commands: tuple[tuple[str, ...], ...], before: str, image: str) -> None:
    """The commands start while another process has the lock, and leave Personal."""
    story = " and ".join(" ".join(command) for command in commands)
    with bench() as fixture:
        fixture.choice.write_text(before + "\n", encoding="utf-8")
        holder = subprocess.Popen(["flock", str(fixture.lock), "timeout", "60", "sh", "-c",
                                   'echo >"$BENCH/holding"; until test -e "$BENCH/go"; do sleep 0.02; done'],
                                  env=fixture.env)
        require(until((fixture.root / "holding").exists), f"{story}: the lock was not taken")
        changes = [fixture.start(*command) for command in commands]
        waited = until(lambda: fixture.waiting_for_lock() == len(changes)
                       or any(change.poll() is not None for change in changes))
        asked = (fixture.root / "requests").exists()
        (fixture.root / "go").touch()
        codes = [process.wait(timeout=PATIENCE) for process in (holder, *changes)]
        require(waited and not asked, f"{story}: an image was set without waiting for the lock")
        require(not any(codes), f"{story}: {codes}: {fixture.errors()}")
        fixture.agrees_on(fixture.personal / image, "personal", story)


def every_change_waits() -> None:
    """All the commands that set an image take the same lock, and read inside it."""
    # Two steps from Product: the Trust pool, then Personal.
    change_waits((("mode-toggle",), ("mode-toggle",)), "product", "01.png")
    change_waits((("next",), ("next",)), "personal", "03.png")
    change_waits((("mode-set", "personal"),), "product", "01.png")
    change_waits((("wallpaper-start",),), "personal", "01.png")
    change_waits((("set", "trust-model"),), "personal", "01.png")
    with bench() as fixture:
        # One at a time, so that a lock in use can only be the command's own.
        for command in (("mode-set", "personal"), ("mode-toggle",), ("set", "trust-model")):
            (fixture.root / "signals").unlink(missing_ok=True)
            result = fixture.run(*command)
            require(result.returncode == 0, f"{command}: {result.stderr}")
            require((fixture.root / "signals").exists(), f"{command}: the bar was not told")
            require(not (fixture.root / "signals-under-lock").exists(),
                    f"{command}: the bar was told while the change still held the lock")
    with bench() as fixture:
        fixture.choice.write_text("personal\n", encoding="utf-8")
        (fixture.root / "no-lock").touch()
        for command in (("mode-set", "product"), ("mode-toggle",), ("next",), ("wallpaper-start",)):
            require(fixture.run(*command).returncode != 0, f"{command}: succeeded without the lock")
        require(not (fixture.root / "requests").exists() and not (fixture.root / "signals").exists()
                and fixture.choice.read_text(encoding="utf-8") == "personal\n",
                "a change that could not take the lock changed something")


def unclear_choice() -> None:
    """Only one whole word is a choice; anything else shows Product."""
    def refused(fixture: Bench, story: str) -> None:
        answer = fixture.run("mode-get")
        require(answer.returncode == 1 and answer.stdout == "", f"{story}: mode-get answers {answer.stdout!r}")
        result = fixture.run("wallpaper-start")
        require(result.returncode == 0 and fixture.displayed() == str(fixture.guardian),
                f"{story}: the start shows {fixture.displayed()!r}: {result.stderr}")

    with bench() as fixture:
        for mode in ("public", "personal", "product"):
            for content in (mode, mode + "\n"):
                fixture.choice.write_text(content, encoding="utf-8")
                answer = fixture.run("mode-get")
                require((answer.returncode, answer.stdout) == (0, mode + "\n"),
                        f"{content!r} is a valid choice and was refused")
        for content in UNCLEAR_CHOICES:
            fixture.choice.write_bytes(content)
            refused(fixture, repr(content))
            require(fixture.choice.read_bytes() == content, f"{content!r}: the file was changed")

        fixture.choice.write_text("personal\n", encoding="utf-8")
        fixture.choice.chmod(0)
        refused(fixture, "a file nobody may read")
        require(fixture.choice.stat().st_mode & 0o7777 == 0, "the unreadable file was changed")
        fixture.choice.chmod(0o644)
        require(fixture.choice.read_text(encoding="utf-8") == "personal\n", "the unreadable file was changed")

        fixture.choice.unlink()
        refused(fixture, "no file")
        require(not fixture.choice.exists(), "a start saved a choice nobody made")
        fixture.choice.mkdir()
        refused(fixture, "a folder in place of the file")
        fixture.choice.rmdir()

        target = fixture.root / "target"
        target.write_text("personal\n", encoding="utf-8")
        fixture.choice.symlink_to(target)
        refused(fixture, "a link to a personal choice")
        require(fixture.choice.is_symlink(), "the link was changed")
        # A new choice replaces the link; what it pointed to is not touched.
        require(fixture.run("mode-set", "public").returncode == 0 and not fixture.choice.is_symlink(),
                "a new choice did not replace the link")
        require(target.read_text(encoding="utf-8") == "personal\n", "a choice was written through a link")

    with bench() as fixture:
        elsewhere = fixture.root / "elsewhere"
        fixture.choice.write_text("personal\n", encoding="utf-8")
        fixture.config.rename(elsewhere)
        fixture.config.symlink_to(elsewhere)
        refused(fixture, "a linked settings folder")
        # It could not be read back, so it is refused before the image changes.
        require(fixture.run("mode-set", "personal").returncode != 0
                and fixture.displayed() == str(fixture.guardian),
                "a choice that cannot be read back changed the wallpaper")
        require((elsewhere / "wallpaper-mode").read_text(encoding="utf-8") == "personal\n",
                "a choice was written through a linked folder")


def one_folder() -> None:
    """The controller alone knows where the choice is, with XDG_CONFIG_HOME or without."""
    with bench() as fixture:
        default = fixture.home / ".config/hyperlab/wallpaper-mode"
        default.parent.mkdir(parents=True)
        default.write_text("product\n", encoding="utf-8")
        fixture.choice.write_text("personal\n", encoding="utf-8")
        require(fixture.run("wallpaper-start").returncode == 0, "the start failed")
        fixture.agrees_on(fixture.personal / "01.png", "personal", "XDG_CONFIG_HOME")
        del fixture.env["XDG_CONFIG_HOME"]
        fixture.choice.write_text("product\n", encoding="utf-8")
        default.write_text("personal\n", encoding="utf-8")
        require(fixture.run("mode-get").stdout == "personal\n", "the default folder was not read")
        require(fixture.run("wallpaper-start").returncode == 0
                and fixture.displayed() == str(fixture.personal / "01.png"),
                "the start did not read the default folder")
    with bench() as fixture:
        empty = fixture.root / "empty"
        empty.mkdir()
        for name in ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME"):
            fixture.env[name] = str(empty / name)
        fixture.env["HYPERLAB_PERSONAL_WALLPAPER_ROOT"] = str(empty / "personal")
        require(fixture.run("mode-get").returncode == 1, "a home without settings has a choice")
        require(not list(empty.iterdir()) and not (fixture.root / "signals").exists(),
                "reading the choice wrote something or sent a signal")
    state = text(SHELL_STATE)
    require(not [word for word in re.findall(r'"([^"\n]*)"', state) if word.endswith("wallpaper-mode")],
            "the shell names the file of the wallpaper choice")
    views = re.findall(r"(?m)^    FileView \{\n(.*?)^    \}\n", state, re.S)
    require(len(views) > 3 and not [view for view in views if "wallpaper" in view.lower()],
            "the shell reads the wallpaper choice from a file")


def unit_directives(relative: str) -> list[tuple[str, str]]:
    """Every directive of a unit in order; a repeated one stays visible."""
    lines = [line.strip() for line in text(relative).splitlines()]
    require(not [line for line in lines if line.endswith("\\")], f"{relative}: a directive spans lines")
    return [(key.strip(), value.strip()) for key, _, value in
            (line.partition("=") for line in lines if line and line[0] not in "#;[")]


def shell_never_waits() -> None:
    """Neither unit makes the shell wait for the wallpaper."""
    shell, wallpaper = unit_directives(SHELL_UNIT), unit_directives(WALLPAPER_UNIT)
    require([item for item in shell if item[0].startswith("Exec")] == [("ExecStart", "/usr/bin/qs -c hyperlab")],
            "the shell's unit runs something beside the shell")
    require(not [item for item in shell if "hyprpaper" in item[1]],
            "the shell's unit depends on the wallpaper daemon")
    require(not [item for item in wallpaper if "quickshell" in item[1]],
            "the wallpaper daemon's unit orders itself on the shell")
    require([item for item in wallpaper if item[0].startswith("Exec")]
            == [("ExecStart", "/usr/bin/hyprpaper"), ("ExecStartPost", RESTORE_HOOK)],
            "Hyprpaper no longer restores the wallpaper within five seconds, or it fails with it")


def wallpaper_choice_contract() -> None:
    shell_never_waits()
    checks: tuple[Callable[[], None], ...] = (
        lambda: older_start_newer_choice(False), lambda: older_start_newer_choice(True),
        hung_endpoint, every_change_waits, unclear_choice, one_folder)
    # Side by side: most of the time is spent waiting on purpose.
    with ThreadPoolExecutor(len(checks)) as pool:
        for outcome in [pool.submit(check) for check in checks]:
            outcome.result()


def require(condition: bool, message: str) -> None:
    if not condition: raise SystemExit(f"desktop theme contract: {message}")
def text(relative: str) -> str: return (ROOT / relative).read_text(encoding="utf-8")
def main() -> int:
    sway = text("roles/host_desktop_sway/files/sway.config")
    for marker in (
        "privatestack-waybar toggle", "privatestack-theme cycle",
        "privatestack-theme mode-toggle", "privatestack-theme daemon",
        "privatestack-hyperlab-session",
        "/usr/share/backgrounds/hyperlab/product.png",
    ): require(marker in sway, f"Sway integration missing: {marker}")
    theme = text("roles/host_desktop_sway/files/privatestack-theme.sh")
    for marker in (
        "readonly themes=(trust-model)",
        "removed_theme() { case ${1:-} in green|violet|blue|red) return 0",
        "is the only installed theme", "local value=product",
        "personal_wallpaper_count", "active_wallpaper_count",
        "personal_pool_file", "personal_wallpaper_root", "wallpaper_mode_file",
        "mode-toggle", "mode-json", "hyperlab-palette-swaylock.conf",
        "/usr/share/backgrounds/hyperlab/lock.png",
    ): require(marker in theme, f"theme controller missing: {marker}")
    palette_tasks = text("roles/host_desktop_sway/tasks/palette.yml")
    host_tasks = text("roles/host_desktop_sway/tasks/main.yml")
    host_defaults = text("roles/host_desktop_sway/defaults/main.yml")
    require(
        "hyperlab-palette-hyprland.lua" in host_defaults,
        "Hyprland palette is not published in the shared runtime pool",
    )
    for marker in (
        "Inspect the persisted runtime theme",
        "Resolve the active runtime palette",
        "host_desktop_sway_active_palette",
        "Refuse an invalid persisted runtime palette",
        "Seed the persisted runtime theme without overwriting a user toggle",
        "Seed the wallpaper preference without overwriting the user's choice",
    ):
        require(marker in palette_tasks, f"runtime theme preservation missing: {marker}")
    require(
        "themes/{{ host_desktop_sway_active_palette }}/rendered/{{ item.src }}" in palette_tasks,
        "active palette copies must follow the persisted theme, not the repository default",
    )
    for removed in ("green", "violet", "blue", "red"):
        require(f"/usr/share/hyperlab/palettes/{removed}" in host_tasks,
                f"the host keeps the removed {removed} palette")
        require(not (ROOT / f"roles/host_desktop_sway/files/palette/{removed}").exists()
                and not (ROOT / f"roles/host_desktop_sway/files/wallpapers/{removed}").exists(),
                f"the repository still carries the removed {removed} theme")
    public = "/usr/share/backgrounds/privatestack/public"
    require(f"{public}\n" not in host_tasks, "upgrade removes unrelated wallpaper directories")
    for removed in ("frog", "green", "violet", "blue", "red"):
        require(f"{public}/{removed}\n" in host_tasks, f"upgrade keeps the {removed} wallpaper pool")
    require(
        "superfile" not in palette_tasks.lower(),
        "retired Superfile palette still has active ownership",
    )
    require(
        "superfile" not in theme.lower(),
        "theme controller still copies retired Superfile assets",
    )
    require(
        "hyperlab-palette-gtk.css" in palette_tasks
        and "gtk-3.0/gtk.css" in host_tasks
        and "gtk-4.0/gtk.css" in host_tasks,
        "managed GTK palette is no longer the file-manager visual source of truth",
    )

    status = text("roles/host_desktop_sway/files/privatestack-swaybar-status.py")
    require('"trust-model"' in status, "fallback Swaybar palette missing: trust-model")
    for removed in ("green", "violet", "blue", "red"):
        require(f'"{removed}"' not in status, f"fallback Swaybar still offers {removed}")
    require('block("wallpaper"' in status and '"mode-toggle"' in status,
            "fallback wallpaper toggle missing")
    waybar = text("roles/host_desktop_sway/files/waybar.jsonc")
    require('"custom/wallpaper-mode"' in waybar and '"signal": 9' in waybar,
            "Waybar wallpaper-mode toggle missing")
    variant = "trust-model"
    lock = ROOT / f"themes/{variant}/rendered/hyperlab-palette-swaylock.conf"
    require(lock.is_file(), f"swaylock palette missing: {variant}")
    content = lock.read_text(encoding="utf-8")
    require("ring-color=" in content and "inside-wrong-color=" in content,
            f"swaylock colors incomplete: {variant}")
    hyprland = ROOT / f"themes/{variant}/rendered/hyperlab-palette-hyprland.lua"
    require(hyprland.is_file(), f"Hyprland palette missing: {variant}")
    hyprland_content = hyprland.read_text(encoding="utf-8")
    require("\\n" not in hyprland_content,
            f"Hyprland palette contains literal newline escapes: {variant}")
    require(hyprland_content.splitlines()[1] == "return {"
            and hyprland_content.splitlines()[-1] == "}",
            f"Hyprland palette is not a Lua return-table module: {variant}")
    for marker in (
        "Generated by theme_render.py; do not edit by hand.",
        "active_border = ", "inactive_border = ", "urgent_border = ",
        "dom_clean = ", "dom_dev = ", "dom_lab = ", "dom_dirty = ", "dom_services = ",
    ):
        require(marker in hyprland_content, f"Hyprland palette incomplete: {variant}: {marker}")
    require("wallpapers/personal/" in text(".gitignore"),
            "personal wallpaper ignore rule missing")
    wallpaper_migration_contract()
    wallpaper_choice_contract()
    print("Custosphera one-theme and wallpaper-mode contract: OK")
    return 0
if __name__ == "__main__": raise SystemExit(main())
