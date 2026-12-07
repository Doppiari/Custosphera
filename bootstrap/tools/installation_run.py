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
    moves them to its own main loop."""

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
        threading.Thread(target=self._read_events, args=(read_events,), daemon=True).start()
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
        self.on_exit(self.process.wait())


GUIDE = """# Custosphera: primi passi

L'installazione di base è finita: disco cifrato (LUKS2), Arch Linux, rete,
utente {user} con sudo. La piattaforma si installa ora, dal repository
già copiato in ~/Custosphera (commit {commit}).

Serve Internet. Con il cavo la rete parte da sola, e la rete Wi-Fi scelta
nell'installatore è già memorizzata. Per un'altra rete Wi-Fi:

    iwctl station wlan0 connect "NOME-RETE"

Poi, nella cartella del repository (sono i passi di "Start here" nel
README):

    cd ~/Custosphera
    ansible-playbook -K playbooks/preflight.yml
    ansible-playbook -K playbooks/v1-host.yml --check --diff
    ansible-playbook -K playbooks/v1-host.yml
    ansible-playbook -K playbooks/v1-host.yml      # la seconda volta: changed=0

v1-host.yml comprende il laboratorio (lab.yml), il desktop Hyprland con la
shell e la protezione dalla sospensione mentre una Machine usa la GPU.
Il preflight riconosce il portatile dagli ID PCI (nitro-3060 o
predator-3070) e si ferma se qualcosa non torna: leggi il motivo prima di
proseguire. Riavvia dopo la seconda esecuzione.

Per aggiornare il repository quando esce una nuova versione:

    git -C ~/Custosphera remote add origin https://github.com/Doppiari/Custosphera.git
    git -C ~/Custosphera pull --ff-only origin main

Secure Boot: le chiavi sono già create e i file di avvio firmati. Per
attivarlo, metti il firmware in Setup Mode e poi esegui
`sudo sbctl enroll-keys -m`.

Il registro completo dell'installazione è in /var/log/custosphera-install.log.
{identity}"""

IDENTITY_NOTE = """
Attenzione: la piattaforma usa l'utente indicato in
group_vars/all/identity.yml (admin_user). Hai scelto {user}: aggiorna quel
valore prima di eseguire i playbook.
"""


def finalize_target(user, *, mount_root=MOUNT_ROOT, share=SHARE, log_path=None,
                    chroot="arch-chroot", iwd_storage=Path("/var/lib/iwd")):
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
    identity_file = home / "Custosphera/group_vars/all/identity.yml"
    if identity_file.is_file() and f"admin_user: {user}\n" not in identity_file.read_text():
        identity = IDENTITY_NOTE.format(user=user)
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


def boot_medium_disk():
    """The whole disk the live system booted from, or None."""
    source = subprocess.run(["findmnt", "-no", "SOURCE", "/run/archiso/bootmnt"],
                            capture_output=True, text=True, check=False).stdout.strip()
    if not source:
        return None
    parent = subprocess.run(["lsblk", "-no", "PKNAME", source],
                            capture_output=True, text=True, check=False).stdout.strip()
    return f"/dev/{parent}" if parent else source


def wipe_disk(disk, confirmation, runner=subprocess.run):
    """Remove every partition table and filesystem signature from one whole
    disk the person named twice. Refuses the live medium and anything mounted."""
    if not disk.startswith("/dev/") or confirmation != disk:
        raise ValueError("confirm_mismatch")
    if disk == boot_medium_disk():
        raise ValueError("boot_medium")
    listing = runner(["lsblk", "-nrpo", "NAME,TYPE,MOUNTPOINTS", disk],
                     capture_output=True, text=True, check=True).stdout.splitlines()
    names = []
    for line in listing:
        fields = line.split(" ")
        if len(fields) >= 3 and fields[2]:
            raise ValueError("in_use")
        if fields[1:2] not in (["disk"], ["part"]):
            raise ValueError("in_use")
        names.append(fields[0])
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
