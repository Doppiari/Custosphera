# SPDX-License-Identifier: GPL-3.0-or-later
"""Run the reviewed bootstrap from the graphical installer.

The interface collects the authorization and the credentials, then this
module starts ``bootstrap --reviewed-plan PLAN --single-disk`` with them on
standard input and reads its progress from descriptor 3. Credentials never
appear in an argument, the environment or the event stream. Nothing here runs
unless the live medium asked for it with ``CUSTOSPHERA_LIVE=1`` as root.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import uuid

from installation_plan import storage_reading

SHARE = Path(__file__).resolve().parents[1]
RUN_DIR = Path("/run/custosphera-install")
MOUNT_ROOT = Path("/mnt")
ADMIN_NAME = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
MIN_PASSPHRASE = 8
KEYMAP = "it"

# The order in which a single-disk reviewed run reports its stages.
STAGES = (
    "check-privileges", "check-firmware", "check-network", "check-storage",
    "select-target", "authorize-target", "confirm-encryption-secret",
    "confirm-account-secret", "recheck-target", "partition-target", "encrypt-target",
    "create-filesystems", "create-subvolumes", "mount-filesystems", "install-packages",
    "write-mount-config", "configure-system", "install-bootloader", "configure-zram",
    "sign-boot-files", "detect-vm-storage", "finalize-vm-storage-key",
    "verify-vm-storage", "publish-storage-contract",
)


def live_session() -> bool:
    """Execution is offered only on the live medium, as root."""
    return os.environ.get("CUSTOSPHERA_LIVE") == "1" and os.geteuid() == 0


def answer_problem(disk, confirmation, passphrase, passphrase_again, user,
                   password, password_again, root_password, root_again):
    """Return the key of the first problem with the answers, or None."""
    if not disk or confirmation != disk:
        return "confirm_mismatch"
    if len(passphrase) < MIN_PASSPHRASE:
        return "passphrase_short"
    if not all(" " <= character <= "~" for character in passphrase):
        # The boot prompt reads it through the console keymap: accented
        # letters and symbols outside ASCII are not reliably the same there.
        return "passphrase_ascii"
    if passphrase != passphrase_again:
        return "passphrase_mismatch"
    if not ADMIN_NAME.fullmatch(user) or user == "root":
        return "user_invalid"
    if not password:
        return "password_empty"
    if password != password_again:
        return "password_mismatch"
    if not root_password:
        return "password_empty"
    if root_password != root_again:
        return "password_mismatch"
    for secret in (passphrase, password, root_password):
        if "\n" in secret or "\r" in secret:
            return "secret_newline"
    return None


def answer_bytes(disk, passphrase, root_password, password) -> bytes:
    """The bootstrap reads, in order: the disk, the passphrase twice, the root
    password twice and the administrator's password twice."""
    lines = (disk, passphrase, passphrase, root_password, root_password, password, password)
    return "".join(line + "\n" for line in lines).encode()


def parse_event(line: bytes):
    """One JSON line from descriptor 3, or None when it is not an event."""
    try:
        event = json.loads(line)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if (not isinstance(event, dict) or event.get("version") != 1
            or event.get("state") not in {"started", "completed", "failed"}
            or not isinstance(event.get("stage"), str)):
        return None
    return event


def progress(completed: set) -> float:
    return min(1.0, len(completed & set(STAGES)) / len(STAGES))


class InstallRun:
    """One bootstrap execution. Callbacks run on worker threads: the caller
    moves them to its own main loop. The exit is reported last, after every
    event and line the bootstrap wrote."""

    # Events and output come through two pipes. When the output ends, what is
    # left in the event pipe is read at once; only a process that outlived
    # the bootstrap with that descriptor open keeps it from ending, and the
    # exit does not wait for such a process longer than this.
    EVENT_DRAIN_SECONDS = 5.0

    def __init__(self, plan, disk, user, passphrase, root_password, password,
                 on_event, on_line, on_exit, *, share=SHARE, run_dir=RUN_DIR,
                 command=None, extra_env=None):
        self.plan = plan
        self.disk = disk
        self.user = user
        self._answers = answer_bytes(disk, passphrase, root_password, password)
        self.on_event, self.on_line, self.on_exit = on_event, on_line, on_exit
        self.share, self.run_dir = Path(share), Path(run_dir)
        self.command = command or ["bash", str(self.share / "bootstrap")]
        self.extra_env = extra_env or {}
        self.process = None
        self._events = None
        self.log_path = self.run_dir / "install.log"

    def start(self):
        self.run_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        plan_path = self.run_dir / "plan.json"
        descriptor = os.open(plan_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(self.plan, file, indent=2, sort_keys=True)
            file.write("\n")
        env = {key: value for key, value in os.environ.items()
               if key in {"PATH", "LANG", "LC_ALL", "TERM", "HOME"}}
        env.update(DRY_RUN="0", CUSTOSPHERA_INSTALL_EVENTS="1",
                   TARGET_ADMIN_USER=self.user, TARGET_KEYMAP=KEYMAP,
                   **self.extra_env)
        read_events, write_events = os.pipe()
        # Descriptor 3 carries the events; the inherited copy is closed so the
        # bootstrap's children see only fd 3.
        wrapper = ['bash', '-c', 'eval "exec 3>&$0 $0>&-"; exec "$@"', str(write_events)]
        try:
            self.process = subprocess.Popen(
                [*wrapper, *self.command, "--reviewed-plan", str(plan_path), "--single-disk"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                pass_fds=(write_events,), env=env, cwd=str(self.share), start_new_session=True,
            )
        finally:
            os.close(write_events)
        self._events = threading.Thread(target=self._read_events, args=(read_events,), daemon=True)
        self._events.start()
        threading.Thread(target=self._read_output, daemon=True).start()
        try:
            self.process.stdin.write(self._answers)
            self.process.stdin.close()
        except BrokenPipeError:
            pass
        finally:
            self._answers = b""

    def _read_events(self, descriptor):
        with os.fdopen(descriptor, "rb") as stream:
            for line in stream:
                if (event := parse_event(line)) is not None:
                    self.on_event(event)

    def _read_output(self):
        descriptor = os.open(self.log_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "wb") as log:
            for line in self.process.stdout:
                log.write(line)
                log.flush()
                self.on_line(line.decode("utf-8", "replace").rstrip())
        self.process.stdout.close()
        code = self.process.wait()
        self._events.join(self.EVENT_DRAIN_SECONDS)
        self.on_exit(code)


GUIDE = """# Custosphera: primi passi

L'installazione di base è finita: disco cifrato (LUKS2), Arch Linux, rete,
utente {user} con sudo. Il repository della piattaforma è in ~/Custosphera
(commit {commit}).

Al primo avvio, dopo la passphrase del disco, Custosphera installa da sola
la piattaforma a tutto schermo: controllo dell'hardware (preflight.yml),
installazione (v1-host.yml) e verifica (v1-host.yml una seconda volta, che
non deve cambiare niente). Poi riavvia: al login scegli Hyprland, la sessione
principale; Sway resta come seconda scelta. Il registro è in
/var/log/custosphera-first-boot.log.

Serve Internet. Con il cavo la rete parte da sola, e la rete Wi-Fi scelta
nell'installatore è già memorizzata. Per un'altra rete Wi-Fi:

    iwctl station wlan0 connect "NOME-RETE"

Se il primo avvio si ferma, la schermata mostra il motivo: "Riprova" lo
ripete, "Vai al login" lo rimanda al prossimo avvio. Per lanciarlo a mano:

    sudo systemctl start custosphera-first-boot.service

oppure, nella cartella del repository, i passi di "Start here" nel README:

    cd ~/Custosphera
    ansible-playbook -K playbooks/preflight.yml
    ansible-playbook -K playbooks/v1-host.yml
    ansible-playbook -K playbooks/v1-host.yml      # la seconda volta: changed=0

Il preflight riconosce il portatile dagli ID PCI (nitro-3060 o
predator-3070) e si ferma se qualcosa non torna.
{identity}
Per aggiornare il repository quando esce una nuova versione:

    git -C ~/Custosphera remote add origin https://github.com/Doppiari/Custosphera.git
    git -C ~/Custosphera pull --ff-only origin main

Secure Boot: le chiavi sono già create e i file di avvio firmati. Per
attivarlo, metti il firmware in Setup Mode e poi esegui
`sudo sbctl enroll-keys -m`.

Il registro completo dell'installazione è in /var/log/custosphera-install.log.
"""

IDENTITY_NOTE = """
La piattaforma usa l'utente {user}: lo dice il file locale
group_vars/all/{local}, scritto dall'installatore e non tracciato da Git
(il repository nomina un altro utente in identity.yml).
"""

LOCAL_IDENTITY = "zz-local-identity.yml"
FIRST_BOOT_DIR = "usr/local/lib/custosphera-first-boot"
FIRST_BOOT_FILES = ("tools/first_boot.py", "tools/installation_wizard.css", "tools/assets/custosphera.svg")
# What the first start needs to draw its window; Ansible installs the rest.
FIRST_BOOT_PACKAGES = ("cage", "seatd", "gtk4", "python-gobject", "mesa", "ttf-dejavu", "adwaita-icon-theme")
FIRST_BOOT_UNIT = """[Unit]
Description=Custosphera first start: install the platform
Wants=seatd.service
After=systemd-user-sessions.service systemd-networkd.service iwd.service systemd-resolved.service seatd.service
Before=getty@tty1.service
Conflicts=getty@tty1.service
ConditionPathExists=/etc/custosphera/first-boot.json
ConditionPathExists=!/var/lib/custosphera/first-boot.done

[Service]
Type=exec
ExecStart=/usr/bin/python3 -B /usr/local/lib/custosphera-first-boot/first_boot.py
ExecStopPost=-/usr/bin/systemctl --no-block start getty@tty1.service

[Install]
WantedBy=multi-user.target
"""


def install_first_boot(user, lang="it", *, mount_root=MOUNT_ROOT, share=SHARE, chroot="arch-chroot"):
    """Leave the first start on the new system: its program, its window's
    packages, its settings and its unit, enabled once. Returns warnings."""
    mount_root, share = Path(mount_root), Path(share)
    warnings = []
    packages = subprocess.run([chroot, str(mount_root), "pacman", "-S", "--needed", "--noconfirm",
                               *FIRST_BOOT_PACKAGES], capture_output=True, text=True, timeout=1800,
                              check=False)
    if packages.returncode:
        warnings.append("first_boot_text_only")
    target = mount_root / FIRST_BOOT_DIR
    (target / "assets").mkdir(mode=0o755, parents=True, exist_ok=True)
    for relative in FIRST_BOOT_FILES:
        source = share / relative
        destination = target / ("assets" if "/assets/" in relative else "") / source.name
        shutil.copyfile(source, destination)
        destination.chmod(0o644)
    etc = mount_root / "etc/custosphera"
    etc.mkdir(mode=0o755, parents=True, exist_ok=True)
    (etc / "first-boot.json").write_text(json.dumps(
        {"user": user, "checkout": f"/home/{user}/Custosphera", "lang": lang if lang in ("it", "en") else "it"},
        indent=2) + "\n", encoding="utf-8")
    units = mount_root / "etc/systemd/system"
    (units / "multi-user.target.wants").mkdir(parents=True, exist_ok=True)
    (units / "custosphera-first-boot.service").write_text(FIRST_BOOT_UNIT, encoding="utf-8")
    link = units / "multi-user.target.wants/custosphera-first-boot.service"
    link.unlink(missing_ok=True)
    link.symlink_to("/etc/systemd/system/custosphera-first-boot.service")
    return warnings


def local_identity(user, checkout, owner):
    """Tell the platform, in a local file Git ignores, where this machine's
    checkout is (the desktop roles default to the reference laptop's path)
    and, when the repository names another account, who the user is.
    Returns the file's name or None."""
    identity_file = checkout / "group_vars/all/identity.yml"
    if not identity_file.is_file():
        return None
    lines = ["---", "# Written by the installer for this machine."]
    if f"admin_user: {user}\n" not in identity_file.read_text():
        lines.append(f"admin_user: {user}")
    target = f"/home/{user}/{checkout.name}"
    lines += [f"host_desktop_hyprland_hyperlab_checkout: {target}",
              f"host_desktop_sway_hyperlab_checkout: {target}"]
    local = checkout / "group_vars/all" / LOCAL_IDENTITY
    local.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chown(local, *owner)
    exclude = checkout / ".git/info/exclude"
    if exclude.parent.is_dir():
        lines = exclude.read_text().splitlines() if exclude.is_file() else []
        if f"/group_vars/all/{LOCAL_IDENTITY}" not in lines:
            exclude.write_text("\n".join([*lines, f"/group_vars/all/{LOCAL_IDENTITY}"]) + "\n")
    return LOCAL_IDENTITY


def finalize_target(user, *, mount_root=MOUNT_ROOT, share=SHARE, log_path=None,
                    chroot="arch-chroot", iwd_storage=Path("/var/lib/iwd"), lang="it"):
    """Copy the platform repository and the first-steps guide into the new
    system. Returns a list of warnings; none of them undo the installation."""
    warnings = []
    mount_root = Path(mount_root)
    home = mount_root / "home" / user
    if not ADMIN_NAME.fullmatch(user) or not home.is_dir():
        return ["home_missing"]
    owner = None
    for line in (mount_root / "etc/passwd").read_text().splitlines():
        fields = line.split(":")
        if len(fields) > 3 and fields[0] == user:
            owner = int(fields[2]), int(fields[3])
    if owner is None:
        return ["home_missing"]

    commit = "?"
    bundle = Path(share) / "custosphera.bundle"
    if bundle.is_file():
        staged = mount_root / "var/tmp/custosphera.bundle"
        shutil.copyfile(bundle, staged)
        clone = subprocess.run(
            [chroot, str(mount_root), "runuser", "-u", user, "--", "git", "clone", "--quiet",
             "/var/tmp/custosphera.bundle", f"/home/{user}/Custosphera"],
            capture_output=True, text=True, timeout=900, check=False)
        staged.unlink(missing_ok=True)
        if clone.returncode:
            warnings.append("repository_failed")
        else:
            # The bundle was a one-off carrier: no remote should point at it.
            subprocess.run([chroot, str(mount_root), "runuser", "-u", user, "--", "git", "-C",
                            f"/home/{user}/Custosphera", "remote", "remove", "origin"],
                           capture_output=True, timeout=60, check=False)
            head = subprocess.run(
                [chroot, str(mount_root), "runuser", "-u", user, "--", "git", "-C",
                 f"/home/{user}/Custosphera", "rev-parse", "--short", "HEAD"],
                capture_output=True, text=True, timeout=60, check=False)
            commit = head.stdout.strip() or "?"
    else:
        warnings.append("repository_missing")

    guide = home / "PRIMI-PASSI.md"
    identity = ""
    local = local_identity(user, home / "Custosphera", owner)
    if local:
        identity = IDENTITY_NOTE.format(user=user, local=local)
    if (home / "Custosphera/playbooks/v1-host.yml").is_file():
        warnings += install_first_boot(user, lang, mount_root=mount_root, share=share, chroot=chroot)
    guide.write_text(GUIDE.format(user=user, commit=commit, identity=identity), encoding="utf-8")
    os.chown(guide, *owner)
    # A Wi-Fi network joined in the installer is known to the new system too.
    networks = [path for path in Path(iwd_storage).glob("*")
                if path.suffix in {".psk", ".open"} and path.is_file()]
    if networks:
        target_iwd = mount_root / "var/lib/iwd"
        target_iwd.mkdir(mode=0o700, parents=True, exist_ok=True)
        for path in networks:
            shutil.copyfile(path, target_iwd / path.name)
            (target_iwd / path.name).chmod(0o600)
    if log_path and Path(log_path).is_file():
        target_log = mount_root / "var/log/custosphera-install.log"
        target_log.write_bytes(Path(log_path).read_bytes())
        target_log.chmod(0o600)
    return warnings


def release_target(mount_root=MOUNT_ROOT):
    """Unmount the new system and close its encrypted container."""
    subprocess.run(["sync"], check=False)
    unmounted = subprocess.run(["umount", "-R", str(mount_root)], capture_output=True,
                               check=False).returncode == 0
    closed = subprocess.run(["cryptsetup", "close", "cryptroot"], capture_output=True,
                            check=False).returncode == 0
    return unmounted and closed


EFI_GLOBAL = "8be4df61-93ca-11d2-aa0d-00e098032b8c"
ESP_TYPE = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
EFIVARS = Path("/sys/firmware/efi/efivars")


def load_option_partition(data: bytes):
    """The partition GUID a UEFI Boot#### load option starts from, or None."""
    if len(data) < 6:
        return None
    path_length = int.from_bytes(data[4:6], "little")
    position = 6
    while position + 1 < len(data) and data[position:position + 2] != b"\0\0":
        position += 2
    path = data[position + 2:position + 2 + path_length]
    offset = 0
    while offset + 4 <= len(path):
        kind, subtype = path[offset], path[offset + 1]
        length = int.from_bytes(path[offset + 2:offset + 4], "little")
        if length < 4:
            return None
        node = path[offset:offset + length]
        # Media device path, hard drive: partition number, start, size,
        # signature, MBR type, signature type (2 = GPT GUID).
        if kind == 0x04 and subtype == 0x01 and length >= 42 and node[41] == 2:
            return str(uuid.UUID(bytes_le=bytes(node[24:40])))
        if kind == 0x7F and subtype == 0xFF:
            break
        offset += length
    return None


BOOT_LOADER = "\\EFI\\systemd\\systemd-bootx64.efi"
BOOT_DESCRIPTION = "Custosphera"


def esp_partition(disk, runner=subprocess.run):
    """The EFI system partition of `disk`: its GUID, number, first sector and
    length in logical sectors, or None."""
    listed = runner(["lsblk", "-J", "-b", "-o", "PARTUUID,PARTTYPE,PARTN,START,SIZE,LOG-SEC", disk],
                    capture_output=True, text=True, check=False)
    try:
        devices = storage_reading(listed.stdout)["blockdevices"]
    except (ValueError, KeyError, TypeError):
        return None
    pending = list(devices)
    while pending:
        device = pending.pop()
        pending += device.get("children") or []
        if (device.get("parttype") or "").lower() == ESP_TYPE and device.get("partuuid"):
            sector = int(device.get("log-sec") or 512)
            return {"partuuid": device["partuuid"].lower(), "number": int(device["partn"]),
                    "start": int(device["start"]), "sectors": int(device["size"]) // sector}
    return None


def load_option(description, esp, loader=BOOT_LOADER):
    """An active UEFI load option starting `loader` from the partition `esp`."""
    hard_drive = (bytes([0x04, 0x01]) + (42).to_bytes(2, "little") + esp["number"].to_bytes(4, "little")
                  + esp["start"].to_bytes(8, "little") + esp["sectors"].to_bytes(8, "little")
                  + uuid.UUID(esp["partuuid"]).bytes_le + bytes([2, 2]))
    name = (loader + "\0").encode("utf-16-le")
    file_path = bytes([0x04, 0x04]) + (4 + len(name)).to_bytes(2, "little") + name
    path = hard_drive + file_path + bytes([0x7F, 0xFF, 0x04, 0x00])
    return ((1).to_bytes(4, "little") + len(path).to_bytes(2, "little")
            + (description + "\0").encode("utf-16-le") + path)


def write_efi_variable(efivars, name, value, runner=subprocess.run):
    """Write one global UEFI variable (non-volatile, boot and runtime)."""
    target = Path(efivars) / f"{name}-{EFI_GLOBAL}"
    if target.exists():
        # efivarfs marks existing variables immutable.
        runner(["chattr", "-i", str(target)], capture_output=True, check=False)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        os.write(fd, (7).to_bytes(4, "little") + value)
    finally:
        os.close(fd)


def register_boot_entry(disk, *, efivars=EFIVARS, runner=subprocess.run):
    """Make the new system a firmware boot entry, first in the boot order,
    and return its number. bootctl skips this inside arch-chroot, so without
    it the firmware only finds the disk through its removable fallback path
    and prefers a plugged-in stick."""
    esp = esp_partition(disk, runner)
    if esp is None:
        return None
    efivars = Path(efivars)
    numbers = []
    found = None
    for variable in sorted(efivars.glob(f"Boot[0-9A-F][0-9A-F][0-9A-F][0-9A-F]-{EFI_GLOBAL}")):
        number = int(variable.name[4:8], 16)
        numbers.append(number)
        try:
            if found is None and load_option_partition(variable.read_bytes()[4:]) == esp["partuuid"]:
                found = number
        except OSError:
            continue
    try:
        if found is None:
            found = next(number for number in range(0x10000) if number not in numbers)
            write_efi_variable(efivars, f"Boot{found:04X}", load_option(BOOT_DESCRIPTION, esp), runner)
        order_file = efivars / f"BootOrder-{EFI_GLOBAL}"
        current = order_file.read_bytes()[4:] if order_file.exists() else b""
        order = [int.from_bytes(current[k:k + 2], "little") for k in range(0, len(current) - 1, 2)]
        if order[:1] != [found]:
            order = [found] + [number for number in order if number != found]
            write_efi_variable(efivars, "BootOrder", b"".join(n.to_bytes(2, "little") for n in order), runner)
    except OSError:
        return None
    return found


def set_boot_next(disk, *, efivars=EFIVARS, runner=subprocess.run):
    """Make the firmware start the new system once on the next boot, even
    with the installer's stick still plugged in. True when it is set."""
    number = register_boot_entry(disk, efivars=efivars, runner=runner)
    if number is None:
        return False
    try:
        write_efi_variable(efivars, "BootNext", number.to_bytes(2, "little"), runner)
    except OSError:
        return False
    return True


def boot_medium_disk():
    """The whole disk the live system booted from, or None."""
    source = subprocess.run(["findmnt", "-no", "SOURCE", "/run/archiso/bootmnt"],
                            capture_output=True, text=True, check=False).stdout.strip()
    if not source:
        return None
    parent = subprocess.run(["lsblk", "-no", "PKNAME", source],
                            capture_output=True, text=True, check=False).stdout.strip()
    return f"/dev/{parent}" if parent else source


class TargetBusy(ValueError):
    """The bootstrap would refuse to start. `commands` release what is in
    use, as its guard names them; none when it could not look."""

    def __init__(self, commands=()):
        super().__init__("target_busy")
        self.commands = tuple(commands)


def check_target_idle(*, share=SHARE, runner=subprocess.run) -> None:
    """Ask the bootstrap's own guard, before the wipe, whether it would start.
    Nothing is released here: what is in use may belong to someone else."""
    try:
        guard = runner(["bash", str(Path(share) / "installer"), "--check-idle"],
                       capture_output=True, text=True, timeout=30, check=False)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise TargetBusy from error
    if guard.returncode != 0:
        raise TargetBusy(line.strip() for line in guard.stderr.splitlines() if line.startswith("  "))


class TargetChanged(ValueError):
    """The last read-only checks failed before any wipe command."""


LISTING = ("lsblk", "-J", "-b", "-p", "-l", "-o", "NAME,TYPE,SIZE,DISK-SEQ,START,PKNAME,MOUNTPOINTS")


def listed_devices(listing: str, sequence: int) -> list[tuple]:
    """The idle disk and its partitions from one typed listing, or a refusal."""
    try:
        rows = [(row["name"], row["type"], row["size"], row["start"], row["pkname"],
                 row["disk-seq"], row["mountpoints"]) for row in storage_reading(listing)["blockdevices"]]
    except (ValueError, KeyError, TypeError) as error:
        raise TargetChanged("disk_changed") from error
    names = [row[0] for row in rows]
    if not all(isinstance(name, str) for name in names) or len(set(names)) != len(names):
        raise TargetChanged("disk_changed")
    devices = []
    for name, kind, size, start, parent, attachment, mounts in rows:
        if not isinstance(mounts, list):
            raise TargetChanged("disk_changed")
        if any(mount is not None for mount in mounts) or kind not in ("disk", "part"):
            raise TargetChanged("in_use")
        # The kernel numbers the whole disk. A partition is tied to it by
        # its parent; lsblk may repeat the number there, never another one.
        if attachment is None and kind == "part":
            attachment = sequence
        if type(attachment) is not int or attachment != sequence:
            raise TargetChanged("disk_changed")
        devices.append((name, kind, size, start, parent))
    return devices


def wipe_disk(disk: str, confirmation: str, *, expected: dict, runner=subprocess.run) -> None:
    """Check the last listing against the confirmed disk before removing signatures."""
    if not disk.startswith("/dev/") or confirmation != disk or expected["path"] != disk:
        raise TargetChanged("confirm_mismatch")
    if disk == boot_medium_disk():
        raise TargetChanged("boot_medium")
    sequence = expected["attachment_sequence"]
    if type(sequence) is not int or sequence <= 0:
        raise TargetChanged("disk_changed")
    listing = runner([*LISTING, disk], capture_output=True, text=True, check=True).stdout
    wanted = [(disk, "disk", expected["size_bytes"], None, None)]
    wanted.extend((part["path"], "part", part["size_bytes"], part["start_sector"], disk)
                  for part in expected["partitions"])
    # Canonical encodings keep a JSON boolean distinct from a number.
    if sorted(map(json.dumps, listed_devices(listing, sequence))) != sorted(map(json.dumps, wanted)):
        raise TargetChanged("disk_changed")
    names = [entry[0] for entry in wanted]
    for name in reversed(names):
        runner(["wipefs", "--all", "--quiet", name], check=True, capture_output=True)
    runner(["sgdisk", "--zap-all", disk], check=True, capture_output=True)
    runner(["blockdev", "--rereadpt", disk], check=False, capture_output=True)
    runner(["udevadm", "settle"], check=False, capture_output=True)


# ---- network ----------------------------------------------------------------

def online(timeout=3) -> bool:
    return subprocess.run(["ping", "-c", "1", "-W", str(timeout), "archlinux.org"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          check=False).returncode == 0


def iwd_profile_name(ssid: str, security: str) -> str:
    """iwd's file name for a known network: plain when the SSID is made of
    letters, digits, space, - and _, hexadecimal after '=' otherwise."""
    if re.fullmatch(r"[A-Za-z0-9 _-]+", ssid):
        return f"{ssid}.{security}"
    return "=" + ssid.encode().hex() + f".{security}"


def write_psk(ssid: str, passphrase: str, storage=Path("/var/lib/iwd")) -> Path:
    if not 8 <= len(passphrase) <= 63 or "\n" in passphrase:
        raise ValueError("WPA passphrases are 8 to 63 characters")
    storage = Path(storage)
    storage.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = storage / iwd_profile_name(ssid, "psk")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write(f"[Security]\nPassphrase={passphrase}\n")
    return path


class Wifi:
    """iwd over the system bus: state, scan, list and connect."""

    STATION = "net.connman.iwd.Station"
    DEVICE = "net.connman.iwd.Device"
    ADAPTER = "net.connman.iwd.Adapter"
    NETWORK = "net.connman.iwd.Network"

    AGENT_PATH = "/org/doppiari/custosphera/iwd_agent"
    AGENT_XML = """<node><interface name="net.connman.iwd.Agent">
      <method name="Release"/>
      <method name="RequestPassphrase"><arg type="o" direction="in"/><arg type="s" direction="out"/></method>
      <method name="RequestPrivateKeyPassphrase"><arg type="o" direction="in"/><arg type="s" direction="out"/></method>
      <method name="RequestUserNameAndPassword"><arg type="o" direction="in"/>
        <arg type="s" direction="out"/><arg type="s" direction="out"/></method>
      <method name="RequestUserPassword"><arg type="o" direction="in"/><arg type="s" direction="in"/>
        <arg type="s" direction="out"/></method>
      <method name="Cancel"><arg type="s" direction="in"/></method>
    </interface></node>"""

    def __init__(self, storage=Path("/var/lib/iwd"), known_wait=5.0):
        from gi.repository import Gio, GLib
        self.Gio, self.GLib = Gio, GLib
        self.storage = Path(storage)
        self.known_wait = known_wait
        self.pending = None
        self.agent = False
        self.exported = False
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)

    def register_agent(self):
        """Answer iwd's passphrase requests for the network being joined, the way
        iwctl does. Call from the thread that runs the main loop: iwd's requests
        arrive there while Connect waits in a worker."""
        try:
            if not self.exported:
                info = self.Gio.DBusNodeInfo.new_for_xml(self.AGENT_XML).interfaces[0]
                self.bus.register_object(self.AGENT_PATH, info, self._agent_call)
                self.exported = True
            # A restarted iwd forgets its agents: register again before each join.
            self._call("/net/connman/iwd", "net.connman.iwd.AgentManager", "RegisterAgent",
                       self.GLib.Variant("(o)", (self.AGENT_PATH,)))
        except self.GLib.Error as error:
            self.agent = "AlreadyExists" in str(error)
            return self.agent
        self.agent = True
        return True

    def _agent_call(self, _bus, _sender, _path, _interface, method, parameters, invocation):
        pending = self.pending
        if method == "RequestPassphrase" and pending and parameters.unpack()[0] == pending[0]:
            invocation.return_value(self.GLib.Variant("(s)", (pending[1],)))
        elif method in {"Release", "Cancel"}:
            invocation.return_value(None)
        else:
            invocation.return_dbus_error("net.connman.iwd.Agent.Error.Canceled", "No passphrase for this network")

    def _call(self, path, interface, method, args=None, timeout=15000):
        return self.bus.call_sync("net.connman.iwd", path, interface, method, args,
                                  None, self.Gio.DBusCallFlags.NONE, timeout, None)

    def _objects(self):
        reply = self._call("/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects")
        return reply.unpack()[0]

    def _set(self, path, interface, name, value):
        variant = self.GLib.Variant("(ssv)", (interface, name, self.GLib.Variant("b", value)))
        self._call(path, "org.freedesktop.DBus.Properties", "Set", variant)

    def station(self):
        return next((path for path, ifaces in self._objects().items() if self.STATION in ifaces), None)

    def state(self):
        """One snapshot: adapter present and powered, scanning, the connected
        network's name and the visible networks, strongest first."""
        objects = self._objects()
        devices = [(path, ifaces) for path, ifaces in objects.items() if self.DEVICE in ifaces]
        adapters = [ifaces[self.ADAPTER] for ifaces in objects.values() if self.ADAPTER in ifaces]
        # Only client-mode devices count: an access point is not a way online.
        # A powered-off device keeps its Device object but loses Station.
        clients = [(path, ifaces) for path, ifaces in devices
                   if ifaces[self.DEVICE].get("Mode", "station") == "station"]
        result = {"adapter": bool(clients or (adapters and not devices)), "powered": False,
                  "scanning": False, "connected": None, "networks": []}
        station = None
        for path, ifaces in clients:
            result["powered"] = result["powered"] or bool(ifaces[self.DEVICE].get("Powered"))
            if self.STATION in ifaces and station is None:
                station = path
                result["scanning"] = bool(ifaces[self.STATION].get("Scanning"))
        if not station:
            return result
        ordered = self._call(station, self.STATION, "GetOrderedNetworks").unpack()[0]
        seen = set()
        for path, signal in ordered:
            info = objects.get(path, {}).get(self.NETWORK, {})
            name = info.get("Name")
            if not name or name in seen:
                continue
            seen.add(name)
            connected = bool(info.get("Connected"))
            if connected:
                result["connected"] = name
            # iwd reports signal strength in 100 * dBm.
            result["networks"].append({"path": path, "name": name, "type": info.get("Type", ""),
                                       "connected": connected, "dbm": signal / 100,
                                       "known": bool(info.get("KnownNetwork"))})
        return result

    def power_on(self):
        """Lift a soft block and power the adapter and its devices."""
        subprocess.run(["rfkill", "unblock", "wifi"], capture_output=True, check=False)
        for path, ifaces in self._objects().items():
            for interface in (self.ADAPTER, self.DEVICE):
                if interface in ifaces and not ifaces[interface].get("Powered"):
                    try:
                        self._set(path, interface, "Powered", True)
                    except self.GLib.Error:
                        pass

    def scan(self):
        station = self.station()
        if station:
            try:
                self._call(station, self.STATION, "Scan")
            except self.GLib.Error:  # A scan already in progress is fine.
                pass

    def networks(self):
        return self.state()["networks"]

    def connect(self, network, passphrase=""):
        """Join an open or WPA-PSK network. With the agent, iwd asks for the
        passphrase and saves the profile only after it works. Without it, the
        profile is written first and removed again if the connection fails."""
        if network["type"] not in {"psk", "open"}:
            raise ValueError("Only open and WPA-PSK networks can be joined here")
        if network["type"] == "psk" and not network.get("known"):
            if not 8 <= len(passphrase) <= 63 or "\n" in passphrase:
                raise ValueError("WPA passphrases are 8 to 63 characters")
        if self.agent or network["type"] == "open" or network.get("known"):
            self.pending = (network["path"], passphrase)
            try:
                self._call(network["path"], self.NETWORK, "Connect", timeout=45000)
            finally:
                self.pending = None
            return
        written = write_psk(network["name"], passphrase, storage=self.storage)
        try:
            # iwd reads new profiles asynchronously: wait until it links this one.
            deadline = time.monotonic() + self.known_wait
            while time.monotonic() < deadline:
                if self._objects().get(network["path"], {}).get(self.NETWORK, {}).get("KnownNetwork"):
                    break
                time.sleep(0.2)
            self._call(network["path"], self.NETWORK, "Connect", timeout=45000)
        except self.GLib.Error:
            written.unlink(missing_ok=True)
            raise


def signal_bars(dbm):
    """0-4 bars from a signal level in dBm."""
    for bars, floor in ((4, -55), (3, -67), (2, -75), (1, -85)):
        if dbm >= floor:
            return bars
    return 0
