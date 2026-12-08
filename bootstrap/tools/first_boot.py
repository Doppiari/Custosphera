#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The first start of an installed Custosphera.

The installer leaves the encrypted base system, the platform repository in
the user's home and this program, enabled until it succeeds once. It applies
the platform the way the reference laptop does (preflight.yml, then
v1-host.yml twice; the second pass must change nothing) with its progress on
the whole screen, then restarts into the desktop. A failure keeps the reason
on screen and in /var/log/custosphera-first-boot.log; the next start, or the
"Riprova" button, tries again.

The service runs this file as root. With `--window` it is only the display:
it reads the state file and writes the operator's choice back, so the apply
never depends on the window staying alive.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
from threading import Thread
import time

HERE = Path(__file__).resolve().parent
CONFIG = Path("/etc/custosphera/first-boot.json")
DONE = Path("/var/lib/custosphera/first-boot.done")
LOG = Path("/var/log/custosphera-first-boot.log")
# The run folder moves only for previews of the window on another display.
RUN = Path(os.environ.get("CUSTOSPHERA_FIRST_BOOT_RUN", "/run/custosphera-first-boot"))
STATE = RUN / "state.json"
COMMAND = RUN / "command"
UNIT = "custosphera-first-boot.service"
WAYLAND = Path("/run/user/0/wayland-0")
SEATD = Path("/run/seatd.sock")
RESTART_AFTER = 20

# The playbooks, in order, as README "Start here" runs them on the laptop.
STEPS = (("preflight", "playbooks/preflight.yml"),
         ("platform", "playbooks/v1-host.yml"),
         ("verify", "playbooks/v1-host.yml"))
PHASES = ("network", "preflight", "platform", "verify")
WEIGHTS = {"network": 2, "preflight": 3, "platform": 80, "verify": 15}
# Tasks Ansible announces in each step, counted on the reference laptop on
# 2026-12-08. Only the progress bar uses them; a different count never fails.
EXPECTED_TASKS = {"preflight": 27, "platform": 441, "verify": 441}

TASK = re.compile(r"^TASK \[(?:[^\]]*? : )?(.*?)\] \**\s*$")
RECAP = re.compile(r"^\S+\s+: ok=(\d+)\s+changed=(\d+)\s+unreachable=(\d+)\s+failed=(\d+)")
FAILURE = re.compile(r"^(?:fatal|failed): \[")
MESSAGE = re.compile(r'"msg": "((?:[^"\\]|\\.)*)"')

TEXT = {
    "it": {
        "title": "Preparo Custosphera",
        "body": "Installo la piattaforma come sul portatile di riferimento. Non serve fare niente: "
                "alla fine il computer si riavvia da solo.",
        "phases": {"network": "Connessione a Internet", "preflight": "Controllo dell’hardware",
                   "platform": "Installazione della piattaforma", "verify": "Verifica finale"},
        "waiting_network": "Aspetto la rete. Con il cavo parte da sola; la Wi‑Fi scelta "
                           "nell’installatore è già memorizzata.",
        "details": "Dettagli",
        "failed_title": "Il primo avvio si è fermato",
        "failed_body": "Si è fermato durante: {phase}.",
        "failed_log": "Il registro completo è in /var/log/custosphera-first-boot.log.",
        "retry": "Riprova",
        "login": "Vai al login",
        "done_title": "Custosphera è pronta",
        "done_body": "Riavvio tra {seconds}. Al login scegli Hyprland ed entra con il tuo utente.",
        "second": ("secondo", "secondi"),
        "done_warning": "La seconda verifica ha ancora cambiato {changed} elementi: è annotato nel registro.",
        "restart_now": "Riavvia ora",
        "text_failed": "Invio = riprova · L e Invio = vai al login",
    },
    "en": {
        "title": "Preparing Custosphera",
        "body": "The platform is being installed as on the reference laptop. Nothing to do: "
                "the computer restarts by itself at the end.",
        "phases": {"network": "Internet connection", "preflight": "Hardware check",
                   "platform": "Platform installation", "verify": "Final check"},
        "waiting_network": "Waiting for the network. A cable starts by itself; the Wi‑Fi chosen "
                           "in the installer is already known.",
        "details": "Details",
        "failed_title": "The first start stopped",
        "failed_body": "It stopped during: {phase}.",
        "failed_log": "The full log is in /var/log/custosphera-first-boot.log.",
        "retry": "Try again",
        "login": "Go to login",
        "done_title": "Custosphera is ready",
        "done_body": "Restarting in {seconds}. At login choose Hyprland and sign in.",
        "second": ("second", "seconds"),
        "done_warning": "The second check still changed {changed} items: see the log.",
        "restart_now": "Restart now",
        "text_failed": "Enter = try again · L and Enter = go to login",
    },
}


# ---- pure parts --------------------------------------------------------------

def task_name(line: str) -> str | None:
    match = TASK.match(line)
    return match.group(1).strip() if match else None


def recap(line: str) -> dict | None:
    match = RECAP.match(line)
    if not match:
        return None
    ok, changed, unreachable, failed = map(int, match.groups())
    return {"ok": ok, "changed": changed, "unreachable": unreachable, "failed": failed}


def decoded(text: str) -> str:
    try:
        return json.loads(f'"{text}"')
    except ValueError:
        return text


def failure_message(line: str) -> str | None:
    if not FAILURE.match(line):
        return None
    match = MESSAGE.search(line)
    return decoded(match.group(1)) if match else line.strip()


class Failures:
    """The message of each failed task. Ansible prints a short result on the
    `fatal:` line and a longer one (an assert's, for instance) as a block that
    opens with `=> {` and closes with a lone `}`: its "msg" is the message."""

    def __init__(self) -> None:
        self.messages: list[str] = []
        self.block = False

    def feed(self, line: str) -> None:
        if self.block:
            if line.rstrip() == "}":
                self.block = False
                return
            match = MESSAGE.search(line)
            if match:
                self.messages[-1] = decoded(match.group(1))
            return
        message = failure_message(line)
        if message is not None:
            self.messages.append(message)
            self.block = line.rstrip().endswith("=> {")


def done_body(t: dict, seconds: int) -> str:
    one, many = t["second"]
    return t["done_body"].format(seconds=f"{seconds} {one if seconds == 1 else many}")


def overall(phase: str, tasks_seen: int) -> float:
    """The share of the whole first start done when `phase` has announced
    `tasks_seen` tasks. Never reaches the end of a phase before it closes."""
    total = sum(WEIGHTS.values())
    before = sum(WEIGHTS[name] for name in PHASES[:PHASES.index(phase)])
    expected = EXPECTED_TASKS.get(phase)
    within = min(0.97, tasks_seen / expected) if expected else 0.0
    return (before + WEIGHTS[phase] * within) / total


def write_json(path: Path, data: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data), encoding="utf-8")
    os.replace(temporary, path)


# ---- the apply ---------------------------------------------------------------

class State:
    """What the display shows, written atomically for the window to read."""

    def __init__(self, lang: str, path: Path = STATE):
        self.path = path
        self.data = {"lang": lang, "phase": "network", "fraction": 0.0, "task": "", "started": time.time(),
                     "result": None, "error": "", "tail": [], "changed": 0, "seconds": RESTART_AFTER}

    def update(self, **values) -> None:
        if "fraction" in values:
            values["fraction"] = max(values["fraction"], self.data["fraction"])
        self.data.update(values)
        write_json(self.path, self.data)

    def line(self, text: str) -> None:
        tail = self.data["tail"][-199:] + [text]
        self.data["tail"] = tail


def online(host: str = "archlinux.org", port: int = 443, timeout: float = 4.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def ansible_env() -> dict:
    env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_FORCE_COLOR="0", PYTHONUNBUFFERED="1",
               HOME="/root", LANG="C.UTF-8")
    # The checkout belongs to the user and Ansible runs as root, as with sudo
    # on the reference laptop: Git must accept reading it.
    env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="safe.directory", GIT_CONFIG_VALUE_0="*")
    return env


def run_step(checkout: Path, phase: str, playbook: str, state: State, log, popen=subprocess.Popen) -> dict:
    """Run one playbook, feeding the state. Returns its recap with `rc`."""
    seen = 0
    summary = {"ok": 0, "changed": 0, "unreachable": 0, "failed": 0}
    failures = Failures()
    log.write(f"\n$ ansible-playbook -i inventory.ini {playbook}  ({phase})\n")
    process = popen(["ansible-playbook", "-i", "inventory.ini", playbook], cwd=checkout, env=ansible_env(),
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    for raw in process.stdout:
        line = raw.rstrip("\n")
        log.write(raw)
        log.flush()
        failures.feed(line)
        if not line.strip() or set(line.strip()) <= {"*"}:
            continue
        state.line(line)
        name = task_name(line)
        if name is not None:
            seen += 1
            state.update(task=name, fraction=overall(phase, seen))
            continue
        counted = recap(line)
        if counted:
            summary = counted
    rc = process.wait()
    state.update()
    return dict(summary, rc=rc, error=failures.messages[-1] if failures.messages else "")


def apply_all(config: dict, state: State, log, *, popen=subprocess.Popen, is_online=online,
              sleep=time.sleep) -> bool:
    checkout = Path(config["checkout"])
    state.update(phase="network", result=None, error="", task="")
    waited = 0
    while not is_online():
        state.update(task=TEXT[state.data["lang"]]["waiting_network"] if waited >= 10 else "")
        sleep(2)
        waited += 2
    state.update(fraction=overall("preflight", 0))
    for phase, playbook in STEPS:
        state.update(phase=phase, task="")
        result = run_step(checkout, phase, playbook, state, log, popen=popen)
        if result["rc"] != 0 or result["failed"] or result["unreachable"]:
            state.update(result="failed", error=result["error"] or f"ansible-playbook exit {result['rc']}")
            return False
        if phase == "verify":
            state.update(changed=result["changed"])
            if result["changed"]:
                log.write(f"\nThe second pass changed {result['changed']} items; it should change none.\n")
    state.update(phase="verify", fraction=1.0, task="", result="done")
    return True


# ---- display -----------------------------------------------------------------

EFI_GLOBAL = "8be4df61-93ca-11d2-aa0d-00e098032b8c"


def restart_from_this_disk(efivars: Path = Path("/sys/firmware/efi/efivars")) -> bool:
    """Set BootNext to BootCurrent, so the restart into the desktop starts
    this disk again even when the firmware puts a plugged-in stick first."""
    try:
        current = (efivars / f"BootCurrent-{EFI_GLOBAL}").read_bytes()[4:6]
        if len(current) != 2:
            return False
        target = efivars / f"BootNext-{EFI_GLOBAL}"
        if target.exists():
            subprocess.run(["chattr", "-i", str(target)], capture_output=True, check=False)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        try:
            os.write(fd, (7).to_bytes(4, "little") + current)
        finally:
            os.close(fd)
    except OSError:
        return False
    return True


def take_command(path: Path = COMMAND) -> str | None:
    try:
        command = path.read_text().strip()
    except OSError:
        return None
    path.unlink(missing_ok=True)
    return command or None


def console(graphics: bool) -> None:
    """Park the text console on VT 7 for the window, or give VT 1 back."""
    import fcntl
    try:
        fd = os.open("/dev/tty7", os.O_RDWR | os.O_NOCTTY)
        fcntl.ioctl(fd, 0x4B3A, 1 if graphics else 0)  # KDSETMODE: KD_GRAPHICS / KD_TEXT
        fcntl.ioctl(fd, 0x4B45, 4 if graphics else 3)  # KDSKBMODE: K_OFF / K_UNICODE
        os.close(fd)
    except OSError:
        pass
    subprocess.run(["chvt", "7" if graphics else "1"], check=False)


class Display:
    """Keeps the full-screen window up (graphics card first, then the CPU),
    or prints the progress on the text console when no window can open."""

    def __init__(self):
        self.window = None
        self.stopped = False
        self.text = False
        if shutil.which("cage") and self.window_available():
            subprocess.run(["systemctl", "start", "seatd.service"], check=False)
            # The unit counts as started before its socket exists: cage
            # started in between finds no seat (seen on the first boot).
            for _ in range(100):
                if SEATD.exists():
                    break
                time.sleep(0.2)
            console(True)
            Thread(target=self.keep_window, daemon=True).start()
        else:
            self.start_text()

    @staticmethod
    def window_available() -> bool:
        probe = subprocess.run([sys.executable, "-c", "import gi; gi.require_version('Gtk', '4.0')"],
                               capture_output=True, check=False)
        return probe.returncode == 0

    def keep_window(self) -> None:
        renderers = ["gpu", "gpu", "cpu", "cpu"]
        while renderers and not self.stopped:
            renderer = renderers.pop(0)
            drawing = {"GSK_RENDERER": "ngl"} if renderer == "gpu" else \
                {"WLR_RENDERER": "pixman", "GSK_RENDERER": "cairo"}
            env = dict(os.environ, LIBSEAT_BACKEND="seatd", GDK_BACKEND="wayland", XDG_RUNTIME_DIR="/run/user/0",
                       XKB_DEFAULT_LAYOUT="it", **drawing)
            Path("/run/user/0").mkdir(mode=0o700, parents=True, exist_ok=True)
            WAYLAND.unlink(missing_ok=True)
            self.window = subprocess.Popen(["dbus-run-session", "--", "cage", "--", sys.executable, "-B",
                                            str(Path(__file__).resolve()), "--window"], env=env)
            started = time.monotonic()
            self.window.wait()
            if self.stopped:
                return
            if time.monotonic() - started > 60:
                renderers = [renderer] * 2 + renderers  # it ran: keep this renderer
            time.sleep(2)
        if not self.stopped:
            console(False)
            self.start_text()

    def start_text(self) -> None:
        self.text = True
        # The kernel's font is tiny on a laptop panel: draw it twice as large.
        subprocess.run(["setfont", "-d", "-C", "/dev/tty1"], capture_output=True, check=False)
        Thread(target=self.print_text, daemon=True).start()

    def print_text(self) -> None:
        while not self.stopped:
            try:
                data = json.loads(STATE.read_text())
                t = TEXT[data["lang"]]
                filled = round(data["fraction"] * 40)
                lines = ["\033[2J\033[H", "  Custosphera by Doppiari", "", f"  {t['title']}", "",
                         f"  [{'#' * filled}{'.' * (40 - filled)}] {round(data['fraction'] * 100)} %",
                         f"  {t['phases'][data['phase']]}", f"  {data['task'][:70]}"]
                if data["result"] == "failed":
                    lines += ["", f"  {t['failed_title']}", f"  {data['error'][:300]}", f"  {t['failed_log']}",
                              "", f"  {t['text_failed']}"]
                elif data["result"] == "done":
                    lines += ["", f"  {t['done_title']}", f"  {done_body(t, data['seconds'])}"]
                with open("/dev/tty1", "w") as tty:
                    tty.write("\n".join(lines) + "\n")
            except (OSError, ValueError, KeyError):
                pass
            time.sleep(1)

    def ask_text(self) -> str:
        try:
            with open("/dev/tty1") as tty:
                return "login" if tty.readline().strip().lower().startswith("l") else "retry"
        except OSError:
            return "login"

    def stop(self) -> None:
        self.stopped = True
        if self.window and self.window.poll() is None:
            self.window.terminate()
            try:
                self.window.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.window.kill()
        if not self.text:
            console(False)


def wait_command(display: Display, allowed: tuple[str, ...], seconds: float | None = None) -> str | None:
    if display.text and seconds is None:
        return display.ask_text()
    end = None if seconds is None else time.monotonic() + seconds
    while end is None or time.monotonic() < end:
        command = take_command()
        if command in allowed:
            return command
        time.sleep(0.25)
    return None


def serve() -> int:
    if DONE.exists() or not CONFIG.is_file():
        return 0
    config = json.loads(CONFIG.read_text())
    RUN.mkdir(mode=0o755, parents=True, exist_ok=True)
    COMMAND.unlink(missing_ok=True)
    state = State(config.get("lang", "it") if config.get("lang") in TEXT else "it")
    state.update()
    display = Display()
    with LOG.open("a", encoding="utf-8") as log:
        log.write(f"\n=== first start {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
        while True:
            if apply_all(config, state, log):
                DONE.parent.mkdir(parents=True, exist_ok=True)
                DONE.write_text(time.strftime("%Y-%m-%dT%H:%M:%S%z\n"))
                subprocess.run(["systemctl", "disable", UNIT], check=False)
                for left in range(RESTART_AFTER, 0, -1):
                    state.update(seconds=left)
                    if wait_command(display, ("reboot",), 1.0):
                        break
                display.stop()
                restart_from_this_disk()
                subprocess.run(["systemctl", "reboot"], check=False)
                return 0
            log.write(f"\nStopped: {state.data['error']}\n")
            log.flush()
            if wait_command(display, ("retry", "login")) == "login":
                display.stop()
                return 0
            state.data["fraction"] = 0.0
            state.data["started"] = time.time()


# ---- window ------------------------------------------------------------------

def window() -> int:
    import gi
    gi.require_version("Gdk", "4.0")
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, GLib, Gtk, Pango

    display = Gdk.Display.get_default()
    monitors = display.get_monitors()
    scale, size = 1.0, (1366, 768)
    if monitors.get_n_items():
        geometry = monitors.get_item(0).get_geometry()
        size = (geometry.width, geometry.height)
        scale = max(0.75, min(2.0, int(min(geometry.height / 768, geometry.width / 1366) * 4) / 4))
    css_text = (HERE / "installation_wizard.css").read_text()
    if scale != 1.0:
        css_text = re.sub(r"(?<![\w.#])(\d+(?:\.\d+)?)px", lambda m: f"{float(m.group(1)) * scale:g}px", css_text)
    provider = Gtk.CssProvider()
    provider.load_from_string(css_text)
    Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
    settings = Gtk.Settings.get_default()
    if settings is not None:
        settings.set_property("gtk-application-prefer-dark-theme", True)

    def px(value):
        return round(value * scale)

    def label(text="", *classes, wrap=True, xalign=0.0):
        widget = Gtk.Label(label=text, xalign=xalign, wrap=wrap)
        if wrap:
            widget.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        if xalign == 0.5:
            widget.set_justify(Gtk.Justification.CENTER)
        for css in classes:
            widget.add_css_class(css)
        return widget

    def send(command):
        COMMAND.write_text(command + "\n")

    class Screen:
        def __init__(self, app):
            self.win = Gtk.ApplicationWindow(application=app, title="Custosphera")
            self.win.add_css_class("wz")
            self.win.set_default_size(*size)
            self.win.fullscreen()
            self.shown = 0.0
            self.result = None
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER,
                            halign=Gtk.Align.CENTER, spacing=px(18))
            outer.set_size_request(px(760), -1)
            brand = Gtk.Box(spacing=px(12), halign=Gtk.Align.CENTER)
            emblem = HERE / "assets" / "custosphera.svg"
            if emblem.is_file():
                image = Gtk.Image.new_from_file(str(emblem))
                image.set_pixel_size(px(44))
                brand.append(image)
            names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            names.append(label("Custosphera", "wz-brand-name", wrap=False))
            names.append(label("by Doppiari", "wz-brand-by", wrap=False))
            brand.append(names)
            outer.append(brand)
            self.title = label("", "wz-hero-title", xalign=0.5)
            self.body = label("", "wz-hero-body", xalign=0.5)
            outer.append(self.title)
            outer.append(self.body)
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(12))
            card.add_css_class("wz-card")
            top = Gtk.Box(spacing=px(12))
            self.percent = label("0 %", "wz-percent", wrap=False)
            top.append(self.percent)
            top.append(Gtk.Box(hexpand=True))
            self.elapsed = label("", "wz-muted", wrap=False)
            top.append(self.elapsed)
            card.append(top)
            self.bar = Gtk.ProgressBar()
            self.bar.add_css_class("wz-progress")
            card.append(self.bar)
            phases = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
            phases.add_css_class("wz-phases")
            self.rows = {}
            for name in PHASES:
                row = Gtk.Box(spacing=px(12))
                row.add_css_class("wz-phase")
                slot = Gtk.Stack()
                slot.set_size_request(px(20), -1)
                mark = label("·", "wz-pending-dot", wrap=False, xalign=0.5)
                slot.add_named(mark, "mark")
                spinner = Gtk.Spinner(spinning=True)
                slot.add_named(spinner, "running")
                row.append(slot)
                title = label("", "wz-phase-title", wrap=False)
                row.append(title)
                phases.append(row)
                self.rows[name] = (row, mark, title, slot)
            card.append(phases)
            self.task = label("", "wz-muted", "wz-small", wrap=False)
            self.task.set_ellipsize(Pango.EllipsizeMode.END)
            card.append(self.task)
            outer.append(card)
            self.error = label("", "wz-warning-text", xalign=0.5)
            self.error.set_visible(False)
            outer.append(self.error)
            actions = Gtk.Box(spacing=px(12), halign=Gtk.Align.CENTER)
            self.primary = Gtk.Button()
            self.primary.add_css_class("wz-primary")
            self.primary.connect("clicked", self.primary_clicked)
            self.secondary = Gtk.Button()
            self.secondary.add_css_class("wz-secondary")
            self.secondary.connect("clicked", lambda _b: send("login"))
            actions.append(self.secondary)
            actions.append(self.primary)
            self.actions = actions
            actions.set_visible(False)
            outer.append(actions)
            expander = Gtk.Expander()
            expander.add_css_class("wz-details")
            self.expander = expander
            self.log = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                                    wrap_mode=Gtk.WrapMode.WORD_CHAR)
            self.log.add_css_class("wz-log")
            scroll = Gtk.ScrolledWindow(min_content_height=px(160), max_content_height=px(200))
            scroll.set_child(self.log)
            self.scroll = scroll
            expander.set_child(scroll)
            outer.append(expander)
            self.win.set_child(outer)
            self.tail_length = 0
            GLib.timeout_add(250, self.refresh)
            GLib.timeout_add(33, self.animate)

        def primary_clicked(self, _button):
            send("reboot" if self.result == "done" else "retry")

        def animate(self):
            # The bar glides toward the reported share instead of jumping.
            target = getattr(self, "target", 0.0)
            if self.shown < target:
                self.shown = min(target, self.shown + max(0.0015, (target - self.shown) * 0.12))
                self.bar.set_fraction(self.shown)
                self.percent.set_text(f"{int(self.shown * 100)} %")
            return GLib.SOURCE_CONTINUE

        def refresh(self):
            try:
                data = json.loads(STATE.read_text())
            except (OSError, ValueError):
                return GLib.SOURCE_CONTINUE
            t = TEXT.get(data.get("lang"), TEXT["it"])
            self.target = data["fraction"]
            if data["result"] is None and self.shown > self.target + 0.01:
                self.shown = self.target  # a retry starts again from the beginning
                self.bar.set_fraction(self.shown)
            self.result = data["result"]
            minutes, seconds = divmod(int(time.time() - data["started"]), 60)
            self.elapsed.set_text(f"{minutes}:{seconds:02d}")
            self.expander.set_label(t["details"])
            position = PHASES.index(data["phase"])
            for index, name in enumerate(PHASES):
                row, mark, title, slot = self.rows[name]
                title.set_text(t["phases"][name])
                done = index < position or data["result"] == "done"
                failed = index == position and data["result"] == "failed"
                running = index == position and not done and not failed
                mark.set_text("✓" if done else "✕" if failed else "·")
                mark.remove_css_class("wz-done-icon")
                mark.remove_css_class("wz-failed-icon")
                if done or failed:
                    mark.add_css_class("wz-done-icon" if done else "wz-failed-icon")
                slot.set_visible_child_name("running" if running else "mark")
                row.remove_css_class("active")
                if index == position and not done:
                    row.add_css_class("active")
            self.task.set_text(data["task"])
            if data["result"] == "failed":
                self.title.set_text(t["failed_title"])
                self.body.set_text(t["failed_body"].format(phase=t["phases"][data["phase"]].lower()))
                self.error.set_text(f"{data['error']}\n{t['failed_log']}")
                self.error.set_visible(True)
                self.primary.set_label(t["retry"])
                self.secondary.set_label(t["login"])
                self.secondary.set_visible(True)
                self.actions.set_visible(True)
                self.expander.set_expanded(True)
            elif data["result"] == "done":
                self.title.set_text(t["done_title"])
                self.body.set_text(done_body(t, data["seconds"]))
                warning = t["done_warning"].format(changed=data["changed"]) if data["changed"] else ""
                self.error.set_text(warning)
                self.error.set_visible(bool(warning))
                self.primary.set_label(t["restart_now"])
                self.secondary.set_visible(False)
                self.actions.set_visible(True)
            else:
                self.title.set_text(t["title"])
                self.body.set_text(t["body"])
                self.error.set_visible(False)
                self.actions.set_visible(False)
            tail = data["tail"]
            if len(tail) != self.tail_length or (tail and data["result"]):
                self.tail_length = len(tail)
                self.log.get_buffer().set_text("\n".join(tail[-60:]))
                adjustment = self.scroll.get_vadjustment()
                GLib.idle_add(lambda: adjustment.set_value(adjustment.get_upper()) or GLib.SOURCE_REMOVE)
            return GLib.SOURCE_CONTINUE

    application = Gtk.Application(application_id="org.doppiari.Custosphera.FirstStart")
    application.connect("activate", lambda app: Screen(app).win.present())
    return application.run([])


if __name__ == "__main__":
    sys.exit(window() if sys.argv[1:] == ["--window"] else serve())
