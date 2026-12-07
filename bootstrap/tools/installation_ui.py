# SPDX-License-Identifier: GPL-3.0-or-later
"""Graphical frontend to Custosphera's shared installation preview."""

import json
import os
from pathlib import Path
from threading import Thread
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

from installation_plan import PROFILES, diagnostics, discover, plan, review_bootstrap, validate_plan
import installation_run as run

STRINGS = {
    "English": {
        "reuse": "This disk has partitions, a filesystem or another sign of existing use. Use a vacant dedicated disk.",
        "clean": "A dedicated disk must be checked and explicitly approved before any data is erased.",
        "larger_disk": "Select a larger dedicated disk.",
        "conversion": "Conversion of an existing system needs a separate data-preservation check.",
        "title": "Plan your Custosphera installation",
        "introduction": "Review firmware, virtualization and storage before installation.",
        "source": "Installation path", "profile": "Profile", "disk": "Dedicated disk",
        "export": "Export plan", "diagnostics": "Export diagnostics", "none": "Select a disk",
        "check_bootstrap": "Check bootstrap target",
        "bootstrap_ready": "The dedicated disk passed the bootstrap review.",
        "bootstrap_refused": "The bootstrap needs a vacant disk with a verified attachment and UEFI boot.",
        "warning": "Read-only preview.",
        "refresh": "Rescan storage",
        "disk_review": "Selected disk",
        "partition_layout": "Partition table",
        "proposed_layout": "Proposed layout",
        "partition": "Partition",
        "no_partitions": "No partitions observed.",
        "efi": "EFI system partition",
        "proposed_root": "Remaining usable space · LUKS2 encryption and Btrfs",
        "in_use": "Disk or a volume on it is in use.",
        "read_only": "The disk is read-only.",
        "removable": "The disk is removable.",
        "encrypted_observed": "An encrypted volume was detected.",
        "contains_layout": "Existing partitions or a filesystem were detected.",
        "insufficient_capacity": "This disk is too small. The EFI partition alone needs {size}.",
        "unknown": "Some storage information could not be verified.",
        "scanning": "Checking storage…",
        "changed": "The observations changed. Review the updated plan before exporting it again.",
        "scan_failed": "Storage information could not be refreshed.",
        "choose_disk": "Select a dedicated disk to see its layout.",
        "no_disks": "No disks were detected. You can scan again.",
        "checks": "System checks",
        "iso": "Bootable installer", "existing-arch": "Existing Arch system",
        "standard-workstation": "Standard Workstation", "gpu-workstation": "GPU Workstation",
        "headless": "Headless Platform",
        "architecture": "CPU architecture", "firmware-preflight": "Firmware",
        "installed-boot-integrity": "Installed boot integrity", "virtualization": "Virtualization",
        "gpu-passthrough": "GPU assignment", "storage": "Storage",
        "SUPPORTED": "Prerequisite observed", "CONFIGURATION_REQUIRED": "Configuration required",
        "EXPERIMENTAL": "Requires physical qualification", "UNSUPPORTED": "Unsupported",
        "UNKNOWN": "Still to verify",
        "live_warning": "Nothing is written until you confirm the installation.",
        "install": "Install Custosphera…", "wipe": "Erase this disk…",
        "online": "Internet: connected", "offline": "Internet: not connected. Plug in a cable or choose a Wi-Fi network.",
        "checking_network": "Internet: checking…", "wifi": "Wi-Fi…", "wifi_title": "Wi-Fi networks",
        "wifi_scan": "Search again", "wifi_connect": "Connect", "wifi_password": "Network password",
        "wifi_none": "No Wi-Fi adapter found.", "wifi_failed": "The connection did not succeed.",
        "wifi_connected": "connected", "back": "Back",
        "install_title": "Install Custosphera on {disk}",
        "erase_warning": "Every file on {disk} ({size}) will be erased. Other drives are not touched.",
        "confirm_label": "To confirm, type the disk path: {disk}",
        "passphrase_label": "Disk encryption passphrase (at least 8 characters)",
        "passphrase_hint": "You type it at every start. If it is lost, the data cannot be recovered.",
        "repeat": "Repeat", "user_label": "User name",
        "password_label": "User password (also for sudo)", "same_root": "Use the same password for root",
        "root_label": "Root password",
        "keyboard_hint": "Italian keyboard layout, also for the passphrase at start-up.",
        "start": "Erase the disk and install",
        "confirm_mismatch": "The typed path does not match the disk.",
        "passphrase_short": "The passphrase needs at least 8 characters.",
        "passphrase_mismatch": "The two passphrases differ.",
        "passphrase_ascii": "Use only letters without accents, digits, spaces and common symbols: the start-up prompt may not read the others.",
        "user_invalid": "Use a lowercase user name other than root (letters, digits, - and _).",
        "password_empty": "Choose a password.", "password_mismatch": "The two passwords differ.",
        "secret_newline": "Passwords cannot contain line breaks.",
        "needs_network": "Connect to the Internet first: the packages are downloaded during the installation.",
        "progress_title": "Installing Custosphera",
        "progress_note": "Keep the computer on and the USB stick in. Downloading the packages takes a few minutes.",
        "done_title": "Custosphera is installed",
        "done_body": "At the next start type the disk passphrase, then log in as {user}. PRIMI-PASSI.md in the home folder lists the commands that install the platform.",
        "remove_stick": "Remove the USB stick when the screen goes dark.",
        "reboot": "Restart", "failed_title": "The installation stopped",
        "failed_body": "Step: {stage}. The full log is in /run/custosphera-install/install.log.",
        "failed_written": "The disk was already partly written: erase it before trying again.",
        "repository_failed": "The platform repository could not be copied; clone it after the first start.",
        "repository_missing": "This medium carries no platform repository; clone it after the first start.",
        "home_missing": "The user folder was not found, so the first-steps guide was not written.",
        "release_failed": "The new system could not be unmounted cleanly. Restarting is still safe.",
        "wipe_title": "Erase {disk}",
        "wipe_body": "This removes every partition and filesystem signature on {disk} ({size}), including any operating system on it.",
        "wipe_start": "Erase the disk", "boot_medium": "This is the disk the installer started from.",
        "wipe_failed": "The disk could not be erased.",
        "finishing": "Copying the platform repository…",
    },
    "Italiano": {
        "reuse": "Il disco è partizionato, contiene dati o risulta in uso. Scegli un disco dedicato libero.",
        "clean": "Il disco dedicato va controllato e approvato prima di qualsiasi cancellazione.",
        "larger_disk": "Scegli un disco dedicato più capiente.",
        "conversion": "La conversione di un sistema esistente richiede una verifica per preservare i dati.",
        "title": "Prepara l’installazione di Custosphera",
        "introduction": "Controlla firmware, virtualizzazione e dischi prima di installare.",
        "source": "Percorso di installazione", "profile": "Profilo", "disk": "Disco dedicato",
        "export": "Esporta piano", "diagnostics": "Esporta diagnostica", "none": "Scegli un disco",
        "check_bootstrap": "Verifica disco per il bootstrap",
        "bootstrap_ready": "Il disco dedicato ha superato la verifica del bootstrap.",
        "bootstrap_refused": "Il bootstrap richiede un disco dedicato libero, con collegamento verificato e avvio UEFI.",
        "warning": "Anteprima in sola lettura.",
        "refresh": "Ricontrolla dischi",
        "disk_review": "Disco selezionato",
        "partition_layout": "Tabella partizioni",
        "proposed_layout": "Schema proposto",
        "partition": "Partizione",
        "no_partitions": "Nessuna partizione rilevata.",
        "efi": "Partizione di sistema EFI",
        "proposed_root": "Spazio utilizzabile rimanente · cifratura LUKS2 e Btrfs",
        "in_use": "Il disco o uno dei suoi volumi è in uso.",
        "read_only": "Il disco è in sola lettura.",
        "removable": "Il disco è rimovibile.",
        "encrypted_observed": "È stato rilevato un volume cifrato.",
        "contains_layout": "Sono state rilevate partizioni o un filesystem.",
        "insufficient_capacity": "Questo disco è troppo piccolo. La sola partizione EFI richiede {size}.",
        "unknown": "Alcune informazioni sul disco sono da verificare.",
        "scanning": "Controllo dei dischi in corso…",
        "changed": "Le informazioni sono cambiate. Rivedi il piano aggiornato prima di esportarlo di nuovo.",
        "scan_failed": "Impossibile aggiornare le informazioni sui dischi.",
        "choose_disk": "Scegli un disco dedicato per vedere le sue partizioni.",
        "no_disks": "Nessun disco rilevato. Puoi ripetere il controllo.",
        "checks": "Controlli del sistema",
        "iso": "Supporto di avvio", "existing-arch": "Sistema Arch esistente",
        "standard-workstation": "Postazione standard", "gpu-workstation": "Postazione con GPU",
        "headless": "Sistema senza desktop",
        "architecture": "Architettura CPU", "firmware-preflight": "Firmware",
        "installed-boot-integrity": "Integrità dell’avvio installato", "virtualization": "Virtualizzazione",
        "gpu-passthrough": "Assegnazione della GPU", "storage": "Archiviazione",
        "SUPPORTED": "Prerequisito rilevato", "CONFIGURATION_REQUIRED": "Configurazione richiesta",
        "EXPERIMENTAL": "Richiede collaudo fisico", "UNSUPPORTED": "Non supportato",
        "UNKNOWN": "Da verificare",
        "live_warning": "Nessun disco viene scritto finché non confermi l’installazione.",
        "install": "Installa Custosphera…", "wipe": "Svuota questo disco…",
        "online": "Internet: connesso", "offline": "Internet: non connesso. Collega il cavo o scegli una rete Wi‑Fi.",
        "checking_network": "Internet: controllo…", "wifi": "Wi‑Fi…", "wifi_title": "Reti Wi‑Fi",
        "wifi_scan": "Cerca di nuovo", "wifi_connect": "Connetti", "wifi_password": "Password della rete",
        "wifi_none": "Nessuna scheda Wi‑Fi trovata.", "wifi_failed": "Connessione non riuscita.",
        "wifi_connected": "connessa", "back": "Indietro",
        "install_title": "Installa Custosphera su {disk}",
        "erase_warning": "Tutti i dati su {disk} ({size}) verranno cancellati. Le altre unità non vengono toccate.",
        "confirm_label": "Per confermare, scrivi il percorso del disco: {disk}",
        "passphrase_label": "Passphrase di cifratura del disco (almeno 8 caratteri)",
        "passphrase_hint": "Te la chiederà a ogni avvio. Se la perdi, i dati non si recuperano.",
        "repeat": "Ripeti", "user_label": "Nome utente",
        "password_label": "Password dell’utente (vale anche per sudo)", "same_root": "Usa la stessa password per root",
        "root_label": "Password di root",
        "keyboard_hint": "Tastiera italiana: anche la passphrase all’avvio usa il layout italiano.",
        "start": "Cancella il disco e installa",
        "confirm_mismatch": "Il percorso scritto non corrisponde al disco.",
        "passphrase_short": "La passphrase deve avere almeno 8 caratteri.",
        "passphrase_mismatch": "Le due passphrase sono diverse.",
        "passphrase_ascii": "Usa solo lettere senza accenti, cifre, spazi e simboli comuni: all’avvio gli altri caratteri potrebbero non essere letti.",
        "user_invalid": "Usa un nome utente minuscolo diverso da root (lettere, cifre, - e _).",
        "password_empty": "Scegli una password.", "password_mismatch": "Le due password sono diverse.",
        "secret_newline": "Le password non possono contenere a capo.",
        "needs_network": "Prima collegati a Internet: i pacchetti si scaricano durante l’installazione.",
        "progress_title": "Installazione di Custosphera",
        "progress_note": "Non spegnere il computer e non togliere la chiavetta. Lo scaricamento dei pacchetti richiede qualche minuto.",
        "done_title": "Custosphera è installato",
        "done_body": "Al prossimo avvio scrivi la passphrase del disco, poi accedi come {user}. Nella cartella personale trovi PRIMI-PASSI.md con i comandi che installano la piattaforma.",
        "remove_stick": "Togli la chiavetta quando lo schermo si spegne.",
        "reboot": "Riavvia", "failed_title": "L’installazione si è fermata",
        "failed_body": "Fase: {stage}. Il registro completo è in /run/custosphera-install/install.log.",
        "failed_written": "Il disco è già stato scritto in parte: svuotalo prima di riprovare.",
        "repository_failed": "Non sono riuscito a copiare il repository della piattaforma: clonalo dopo il primo avvio.",
        "repository_missing": "Questo supporto non contiene il repository della piattaforma: clonalo dopo il primo avvio.",
        "home_missing": "Non trovo la cartella dell’utente, quindi la guida dei primi passi non è stata scritta.",
        "release_failed": "Non sono riuscito a smontare il nuovo sistema in modo pulito. Puoi comunque riavviare.",
        "wipe_title": "Svuota {disk}",
        "wipe_body": "Rimuove tutte le partizioni e le firme dei filesystem su {disk} ({size}), compreso un eventuale sistema operativo.",
        "wipe_start": "Svuota il disco", "boot_medium": "È il disco da cui è partito l’installatore.",
        "wipe_failed": "Non sono riuscito a svuotare il disco.",
        "finishing": "Copia del repository della piattaforma…",
    },
}

STAGE_LABELS = {
    "English": {
        "check-privileges": "Checking privileges", "check-firmware": "Checking UEFI firmware",
        "check-network": "Checking the Internet connection", "check-storage": "Checking storage",
        "select-target": "Reviewing the disk", "authorize-target": "Confirming the disk",
        "confirm-encryption-secret": "Reading the passphrase", "confirm-account-secret": "Reading the passwords",
        "recheck-target": "Checking the disk again", "partition-target": "Partitioning",
        "encrypt-target": "Encrypting (LUKS2)", "create-filesystems": "Creating filesystems",
        "create-subvolumes": "Creating Btrfs subvolumes", "mount-filesystems": "Mounting",
        "install-packages": "Downloading and installing packages", "write-mount-config": "Writing fstab",
        "configure-system": "Configuring the system", "install-bootloader": "Installing the boot loader",
        "configure-zram": "Configuring zram", "sign-boot-files": "Signing boot files",
        "detect-vm-storage": "Checking VM storage", "finalize-vm-storage-key": "Preparing VM storage",
        "verify-vm-storage": "Verifying VM storage", "publish-storage-contract": "Writing the platform hand-off",
    },
    "Italiano": {
        "check-privileges": "Controllo dei privilegi", "check-firmware": "Controllo del firmware UEFI",
        "check-network": "Controllo della connessione", "check-storage": "Controllo dei dischi",
        "select-target": "Verifica del disco", "authorize-target": "Conferma del disco",
        "confirm-encryption-secret": "Lettura della passphrase", "confirm-account-secret": "Lettura delle password",
        "recheck-target": "Nuovo controllo del disco", "partition-target": "Partizionamento",
        "encrypt-target": "Cifratura (LUKS2)", "create-filesystems": "Creazione dei filesystem",
        "create-subvolumes": "Creazione dei sottovolumi Btrfs", "mount-filesystems": "Montaggio",
        "install-packages": "Scaricamento e installazione dei pacchetti", "write-mount-config": "Scrittura di fstab",
        "configure-system": "Configurazione del sistema", "install-bootloader": "Installazione del boot loader",
        "configure-zram": "Configurazione di zram", "sign-boot-files": "Firma dei file di avvio",
        "detect-vm-storage": "Controllo dello spazio per le VM", "finalize-vm-storage-key": "Preparazione dello spazio per le VM",
        "verify-vm-storage": "Verifica dello spazio per le VM", "publish-storage-contract": "Passaggio alla piattaforma",
    },
}
WIPEABLE = {"contains_layout", "encrypted_observed"}


class PlannerWindow(Gtk.ApplicationWindow):
    def __init__(self, application, observed):
        super().__init__(application=application, title="Custosphera by Doppiari")
        self.set_default_size(900, 750)
        self.add_css_class("custosphera-planner")
        self.observed = observed
        self.disks = observed["storage"] or []
        self.translating = False
        self.feedback_key = None

        self.live = run.live_session()
        self.online = None
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.set_child(self.stack)
        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.stack.add_named(layout, "planner")
        viewport = Gtk.ScrolledWindow(
            vexpand=True,
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_width=True,
            max_content_width=820,
        )
        viewport.add_css_class("planner-viewport")
        layout.append(viewport)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, halign=Gtk.Align.CENTER)
        body.set_margin_top(26)
        body.set_margin_bottom(26)
        body.set_margin_start(24)
        body.set_margin_end(24)
        viewport.set_child(body)

        header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        heading_row = Gtk.Box(spacing=16)
        body.append(heading_row)
        guardian = Gtk.Picture.new_for_filename(
            str(Path(__file__).with_name("assets") / "custosphera.svg")
        )
        guardian.set_size_request(76, 67)
        guardian.set_valign(Gtk.Align.CENTER)
        guardian.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
        heading_row.append(guardian)
        heading_row.append(header)
        self.title = Gtk.Label(xalign=0, wrap=True, max_width_chars=44)
        self.title.add_css_class("planner-title")
        header.append(self.title)
        self.intro = Gtk.Label(xalign=0, wrap=True, max_width_chars=70)
        self.intro.add_css_class("planner-description")
        header.append(self.intro)

        form = Gtk.Grid(column_spacing=20, row_spacing=10)
        form.add_css_class("planner-card")
        self.form = form
        body.append(form)
        self.language = Gtk.DropDown(model=Gtk.StringList.new(list(STRINGS)))
        language_label = Gtk.Label(label="_Language / Lingua", use_underline=True, xalign=0)
        language_label.add_css_class("planner-field")
        language_label.set_mnemonic_widget(self.language)
        form.attach(language_label, 0, 0, 1, 1)
        form.attach(self.language, 1, 0, 1, 1)
        self.choices = {}
        for row, key in enumerate(("source", "profile", "disk"), start=1):
            label = Gtk.Label(xalign=0, use_underline=True, wrap=True)
            label.add_css_class("planner-field")
            choice = Gtk.DropDown(hexpand=True)
            label.set_mnemonic_widget(choice)
            form.attach(label, 0, row, 1, 1)
            form.attach(choice, 1, row, 1, 1)
            self.choices[key] = label, choice
            choice.connect("notify::selected", self.selection_changed)

        self.refresh = Gtk.Button(halign=Gtk.Align.END)
        self.refresh.add_css_class("planner-secondary")
        self.refresh.connect("clicked", self.refresh_storage)
        form.attach(self.refresh, 1, 4, 1, 1)

        self.disk_review = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.disk_review.add_css_class("planner-card")
        body.append(self.disk_review)

        report = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        report.add_css_class("planner-card")
        body.append(report)
        self.report_title = Gtk.Label(xalign=0, margin_bottom=4)
        self.report_title.add_css_class("planner-section-title")
        report.append(self.report_title)
        self.results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        report.append(self.results)
        self.hint = Gtk.Label(xalign=0, wrap=True, margin_top=8, max_width_chars=70)
        self.hint.add_css_class("planner-hint")
        report.append(self.hint)

        footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        footer.add_css_class("planner-footer")
        layout.append(footer)
        self.warning = Gtk.Label(wrap=True, max_width_chars=70)
        self.warning.add_css_class("planner-warning")
        footer.append(self.warning)
        self.feedback = Gtk.Label(wrap=True, max_width_chars=70)
        self.feedback.add_css_class("planner-warning")
        footer.append(self.feedback)
        buttons = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER)
        buttons.add_css_class("planner-actions")
        footer.append(buttons)
        self.save_plan = Gtk.Button()
        self.save_plan.add_css_class("planner-primary")
        self.save_plan.connect("clicked", self.export, False)
        buttons.append(self.save_plan)
        self.save_diagnostics = Gtk.Button()
        self.save_diagnostics.connect("clicked", self.export, True)
        buttons.append(self.save_diagnostics)
        self.bootstrap_check = Gtk.Button()
        self.bootstrap_check.connect("clicked", self.check_bootstrap)
        buttons.append(self.bootstrap_check)
        self.wipe_button = Gtk.Button(visible=False)
        self.wipe_button.add_css_class("planner-secondary")
        self.wipe_button.connect("clicked", self.open_wipe)
        self.install_button = Gtk.Button(visible=False)
        self.install_button.add_css_class("planner-primary")
        self.install_button.connect("clicked", self.open_install)
        self.network_row = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER, visible=self.live)
        self.network_label = Gtk.Label()
        self.network_label.add_css_class("planner-hint")
        self.wifi_button = Gtk.Button()
        self.wifi_button.add_css_class("planner-secondary")
        self.wifi_button.connect("clicked", self.open_wifi)
        self.network_row.append(self.network_label)
        self.network_row.append(self.wifi_button)
        if self.live:
            # On the live medium the plan is executed, not exported: there is
            # no other disk to save it to.
            self.save_plan.set_visible(False)
            self.save_diagnostics.set_visible(False)
            buttons.append(self.wipe_button)
            buttons.append(self.install_button)
            footer.prepend(self.network_row)
            self.check_online()

        self.language.connect("notify::selected", self.translate)
        if os.environ.get("LANG", "").startswith("it"):
            self.language.set_selected(list(STRINGS).index("Italiano"))
        self.translate()

    @property
    def text(self):
        return STRINGS[self.language.get_selected_item().get_string()]

    def current(self):
        source = ("iso", "existing-arch")[self.choices["source"][1].get_selected()]
        profile = PROFILES[self.choices["profile"][1].get_selected()]
        disk_index = self.choices["disk"][1].get_selected()
        target = self.disks[disk_index - 1]["path"] if source == "iso" and 0 < disk_index <= len(self.disks) else None
        return plan(self.observed, profile, source, target)

    def selection_changed(self, *_):
        if self.translating:
            return
        if self.feedback_key in {"bootstrap_ready", "bootstrap_refused"}:
            self.set_feedback(None)
        self.update_report()

    def update_report(self, *_):
        if self.translating:
            return
        text = self.text
        model = self.current()
        self.choices["disk"][1].set_sensitive(model["source"] == "iso")
        while child := self.results.get_first_child():
            self.results.remove(child)
        for key, info in model["capabilities"].items():
            status = info["status"]
            row = Gtk.Box(spacing=12)
            row.add_css_class("planner-result")
            row.append(Gtk.Label(label=text[key], hexpand=True, xalign=0, wrap=True))
            label = Gtk.Label(label=text[status], xalign=1, wrap=True)
            label.add_css_class("planner-status")
            label.add_css_class(status.lower().replace("_", "-"))
            row.append(label)
            self.results.append(row)
        storage = model["capabilities"]["storage"]
        self.bootstrap_check.set_visible(model["source"] == "iso" and not self.live)
        self.bootstrap_check.set_sensitive(storage["evidence"] is not None)
        findings = set(storage["findings"])
        self.wipe_button.set_visible(self.live and storage["evidence"] is not None
                                     and bool(findings) and findings <= WIPEABLE)
        self.install_button.set_visible(self.live and model["source"] == "iso")
        self.install_button.set_sensitive(storage["evidence"] is not None and not findings)
        self.update_disk_review(storage)
        if model["source"] == "existing-arch":
            hint = "conversion"
        elif "insufficient_capacity" in storage["findings"]:
            hint = "larger_disk"
        elif storage["evidence"] is not None:
            hint = "reuse" if storage["status"] == "CONFIGURATION_REQUIRED" else "clean"
        elif self.observed["storage"] is None:
            hint = "scan_failed"
        else:
            hint = "choose_disk" if self.disks else "no_disks"
        self.hint.set_text(text[hint])

    def disk_size(self, size):
        return f"{size / 1024**3:.1f} GiB" if size is not None else self.text["UNKNOWN"]

    @staticmethod
    def filesystem_label(filesystem):
        return "LUKS" if filesystem.lower() == "crypto_luks" else filesystem.upper()

    def update_disk_review(self, storage):
        disk = storage["evidence"]
        self.disk_review.set_visible(disk is not None)
        while child := self.disk_review.get_first_child():
            self.disk_review.remove(child)
        if disk is None:
            return

        text = self.text
        heading = Gtk.Label(label=text["disk_review"], xalign=0)
        heading.add_css_class("planner-section-title")
        self.disk_review.append(heading)
        identity = f'{disk["path"]} · {self.disk_size(disk["size_bytes"])}'
        if disk["partition_table"]:
            identity += f' · {text["partition_layout"]} {disk["partition_table"].upper()}'
        if disk["filesystem"]:
            identity += f' · {self.filesystem_label(disk["filesystem"])}'
        self.disk_review.append(Gtk.Label(label=identity, xalign=0, wrap=True))
        for index, part in enumerate(disk["partitions"], start=1):
            name = part["path"] or f'{text["partition"]} {index}'
            details = [name, self.disk_size(part["size_bytes"])]
            if part["efi"]:
                details.append(text["efi"])
            if part["filesystem"]:
                details.append(self.filesystem_label(part["filesystem"]))
            label = Gtk.Label(label=" · ".join(details), xalign=0, wrap=True)
            label.add_css_class("planner-hint")
            self.disk_review.append(label)
        if not disk["partitions"]:
            self.disk_review.append(Gtk.Label(label=text["no_partitions"], xalign=0, wrap=True))
        for finding in storage["findings"]:
            message = text[finding].format(size=self.disk_size(storage["efi_partition_bytes"]))
            label = Gtk.Label(label=message, xalign=0, wrap=True)
            label.add_css_class("planner-warning")
            self.disk_review.append(label)
        if not storage["findings"] and storage["efi_partition_bytes"] is not None:
            title = Gtk.Label(label=text["proposed_layout"], xalign=0, margin_top=8)
            title.add_css_class("planner-section-title")
            self.disk_review.append(title)
            efi_size = self.disk_size(storage["efi_partition_bytes"])
            for description in (f"{text['efi']} · {efi_size}", text["proposed_root"]):
                row = Gtk.Label(label=description, xalign=0, wrap=True)
                self.disk_review.append(row)

    def set_feedback(self, key):
        self.feedback_key = key
        self.feedback.set_visible(key is not None)
        self.feedback.set_text(self.text[key] if key else "")

    def set_busy(self, busy):
        for widget in (self.form, self.save_plan, self.save_diagnostics):
            widget.set_sensitive(not busy)
        self.bootstrap_check.set_sensitive(not busy and self.current()["capabilities"]["storage"]["evidence"] is not None)

    def rescan(self, done):
        self.set_busy(True)
        self.set_feedback("scanning")

        def discover_in_background():
            try:
                observed = discover()
            except (OSError, ValueError):
                observed = None
            GLib.idle_add(self.rescan_finished, done, observed)

        Thread(target=discover_in_background, daemon=True).start()

    def rescan_finished(self, done, observed):
        if not self.get_mapped():
            return GLib.SOURCE_REMOVE
        self.set_busy(False)
        if observed is None:
            self.set_feedback("scan_failed")
        else:
            self.set_feedback(None)
            done(observed)
        return GLib.SOURCE_REMOVE

    def refresh_storage(self, _button):
        def refreshed(observed):
            self.replace_observation(observed)
            if observed["storage"] is None:
                self.set_feedback("scan_failed")

        self.rescan(refreshed)

    def check_bootstrap(self, _button):
        preview = self.current()

        def checked(observed):
            self.replace_observation(observed)
            try:
                verified = validate_plan(preview, observed)
            except ValueError:
                self.set_feedback("changed")
                return
            try:
                review_bootstrap(verified, observed)
            except ValueError:
                self.set_feedback("bootstrap_refused")
            else:
                self.set_feedback("bootstrap_ready")

        self.rescan(checked)

    def replace_observation(self, observed):
        previous_disk = self.current()["capabilities"]["storage"]["evidence"]
        self.observed = observed
        self.disks = observed["storage"] or []
        # Preserve a selection only when the attachment and the complete observed layout match.
        selected = next((index for index, disk in enumerate(self.disks, 1) if disk == previous_disk), 0)
        self.translate(disk_index=selected)

    def translate(self, *_, disk_index=None):
        self.translating = True
        text = self.text
        self.title.set_text(text["title"])
        self.intro.set_text(text["introduction"])
        self.report_title.set_text(text["checks"])
        self.warning.set_text(text["live_warning" if self.live else "warning"])
        self.install_button.set_label(text["install"])
        self.wipe_button.set_label(text["wipe"])
        self.wifi_button.set_label(text["wifi"])
        self.show_online()
        self.save_plan.set_label(text["export"])
        self.save_diagnostics.set_label(text["diagnostics"])
        self.bootstrap_check.set_label(text["check_bootstrap"])
        self.refresh.set_label(text["refresh"])
        self.set_feedback(self.feedback_key)
        disk_rows = [text["none"]]
        for entry in self.disks:
            label = self.disk_size(entry["size_bytes"])
            disk_rows.append(f'{entry["path"]} · {label}')
        options = {
            "source": [text["iso"], text["existing-arch"]],
            "profile": [text[key] for key in PROFILES],
            "disk": disk_rows,
        }
        for key, (label, choice) in self.choices.items():
            previous = choice.get_selected() if choice.get_model() is not None else 0
            if key == "disk" and disk_index is not None:
                previous = disk_index
            label.set_label("_" + text[key])
            choice.set_model(Gtk.StringList.new(options[key]))
            choice.set_selected(previous)
        self.translating = False
        self.update_report()

    def export(self, _button, include_diagnostics):
        preview = self.current()
        label = "diagnostics" if include_diagnostics else "export"
        dialog = Gtk.FileDialog(
            title=self.text[label],
            initial_name="custosphera-diagnostics.json" if include_diagnostics else "custosphera-plan.json",
        )
        dialog.save(self, None, self.save_finished, (preview, include_diagnostics))

    def save_finished(self, dialog, result, export_request):
        try:
            target = dialog.save_finish(result).get_path()
            if target is None:
                raise OSError("The selected destination is not a local file")
        except GLib.Error as exc:
            if not exc.matches(Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED):
                self.show_save_error()
            return
        except OSError:
            self.show_save_error()
            return

        preview, include_diagnostics = export_request

        def write_if_current(observed):
            try:
                verified = validate_plan(preview, observed)
            except ValueError:
                self.replace_observation(observed)
                self.set_feedback("changed")
                return

            payload = diagnostics(observed, verified) if include_diagnostics else verified
            try:
                # An earlier report remains available for comparison.
                with Path(target).open("x", encoding="utf-8") as file:
                    json.dump(payload, file, indent=2, sort_keys=True)
                    file.write("\n")
            except OSError:
                self.show_save_error()

        self.rescan(write_if_current)

    def show_save_error(self):
        message = ("Impossibile creare un nuovo file" if self.language.get_selected() == 1
                   else "Could not create a new file")
        Gtk.AlertDialog(message=message).show(self)

    # ---- live medium: network, wipe and installation ----------------------

    def check_online(self):
        self.online = None
        self.show_online()

        def probe():
            result = run.online()
            GLib.idle_add(self.online_known, result)

        Thread(target=probe, daemon=True).start()

    def online_known(self, result):
        self.online = result
        self.show_online()
        if getattr(self, "revalidate", None):
            self.revalidate()
        return GLib.SOURCE_REMOVE

    def show_online(self):
        if not hasattr(self, "network_label"):
            return
        key = {None: "checking_network", True: "online", False: "offline"}[self.online]
        self.network_label.set_text(self.text[key])

    def page(self, name, child):
        old = self.stack.get_child_by_name(name)
        if old is not None:
            self.stack.remove(old)
        self.stack.add_named(child, name)
        self.stack.set_visible_child_name(name)

    def back_to_planner(self, *_):
        self.revalidate = None
        self.stack.set_visible_child_name("planner")
        self.refresh_storage(None)
        self.check_online()

    def card(self, title):
        outer = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                   propagate_natural_width=True, max_content_width=760)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, halign=Gtk.Align.CENTER)
        box.add_css_class("planner-actions")
        box.set_size_request(680, -1)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(26)
        outer.set_child(box)
        heading = Gtk.Label(label=title, xalign=0, wrap=True, max_width_chars=50)
        heading.add_css_class("planner-title")
        box.append(heading)
        return outer, box

    def labelled(self, box, label, widget):
        caption = Gtk.Label(label=label, xalign=0, wrap=True, max_width_chars=70)
        caption.add_css_class("planner-field")
        box.append(caption)
        box.append(widget)
        return widget

    def open_wifi(self, _button):
        text = self.text
        outer, box = self.card(text["wifi_title"])
        status = Gtk.Label(xalign=0, wrap=True, max_width_chars=70)
        status.add_css_class("planner-warning")
        listing = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        listing.add_css_class("planner-card")
        password = Gtk.PasswordEntry(show_peek_icon=True)
        actions = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER)
        scan = Gtk.Button(label=text["wifi_scan"])
        back = Gtk.Button(label=text["back"])
        actions.append(back)
        actions.append(scan)
        box.append(listing)
        self.labelled(box, text["wifi_password"], password)
        box.append(status)
        box.append(actions)
        back.connect("clicked", self.back_to_planner)

        try:
            wifi = run.Wifi()
        except (ImportError, GLib.Error):
            wifi = None

        def connect(_button, network):
            status.set_text("")
            secret = password.get_text()

            def work():
                try:
                    wifi.connect(network, secret)
                    ok = True
                except (GLib.Error, OSError, ValueError):
                    ok = False
                GLib.idle_add(finished, ok)

            def finished(ok):
                status.set_text("" if ok else text["wifi_failed"])
                fill()
                self.check_online()
                return GLib.SOURCE_REMOVE

            Thread(target=work, daemon=True).start()

        def fill(*_):
            while child := listing.get_first_child():
                listing.remove(child)
            networks = []
            if wifi is not None:
                try:
                    if wifi.station() is None:
                        raise OSError
                    networks = wifi.networks()
                except (GLib.Error, OSError):
                    status.set_text(text["wifi_none"])
                    return GLib.SOURCE_REMOVE
            else:
                status.set_text(text["wifi_none"])
                return GLib.SOURCE_REMOVE
            for network in networks[:14]:
                row = Gtk.Box(spacing=12)
                row.add_css_class("planner-result")
                name = network["name"] + (f' · {text["wifi_connected"]}' if network["connected"] else "")
                row.append(Gtk.Label(label=name, hexpand=True, xalign=0, wrap=True))
                join = Gtk.Button(label=text["wifi_connect"])
                join.connect("clicked", connect, network)
                row.append(join)
                listing.append(row)
            return GLib.SOURCE_REMOVE

        def rescan(*_):
            if wifi is not None:
                Thread(target=lambda: (wifi.scan(), GLib.timeout_add(3500, fill)), daemon=True).start()
            fill()

        scan.connect("clicked", rescan)
        self.page("wifi", outer)
        rescan()

    def selected_disk(self):
        storage = self.current()["capabilities"]["storage"]
        return storage["evidence"]

    def open_wipe(self, _button):
        disk = self.selected_disk()
        if disk is None:
            return
        text = self.text
        size = self.disk_size(disk["size_bytes"])
        outer, box = self.card(text["wipe_title"].format(disk=disk["path"]))
        body = Gtk.Label(label=text["wipe_body"].format(disk=disk["path"], size=size),
                         xalign=0, wrap=True, max_width_chars=70)
        body.add_css_class("planner-warning")
        box.append(body)
        confirm = self.labelled(box, text["confirm_label"].format(disk=disk["path"]), Gtk.Entry())
        status = Gtk.Label(xalign=0, wrap=True, max_width_chars=70)
        status.add_css_class("planner-warning")
        box.append(status)
        actions = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER)
        back = Gtk.Button(label=text["back"])
        start = Gtk.Button(label=text["wipe_start"], sensitive=False)
        start.add_css_class("destructive-action")
        actions.append(back)
        actions.append(start)
        box.append(actions)
        back.connect("clicked", self.back_to_planner)
        confirm.connect("changed", lambda entry: start.set_sensitive(entry.get_text() == disk["path"]))

        def wipe(_button):
            start.set_sensitive(False)
            back.set_sensitive(False)
            typed = confirm.get_text()

            def work():
                try:
                    run.wipe_disk(disk["path"], typed)
                    problem = None
                except ValueError as error:
                    problem = str(error) if str(error) in text else "wipe_failed"
                except (OSError, run.subprocess.SubprocessError):
                    problem = "wipe_failed"
                GLib.idle_add(done, problem)

            def done(problem):
                back.set_sensitive(True)
                if problem:
                    status.set_text(text[problem])
                    start.set_sensitive(True)
                else:
                    self.back_to_planner()
                return GLib.SOURCE_REMOVE

            Thread(target=work, daemon=True).start()

        start.connect("clicked", wipe)
        self.page("wipe", outer)

    def open_install(self, _button):
        preview = self.current()

        def checked(observed):
            self.replace_observation(observed)
            try:
                verified = validate_plan(preview, observed)
                review_bootstrap(verified, observed)
            except ValueError:
                self.set_feedback("bootstrap_refused")
                return
            self.install_form(verified, verified["capabilities"]["storage"]["evidence"])

        self.rescan(checked)

    def install_form(self, verified, disk):
        text = self.text
        size = self.disk_size(disk["size_bytes"])
        outer, box = self.card(text["install_title"].format(disk=disk["path"]))
        warning = Gtk.Label(label=text["erase_warning"].format(disk=disk["path"], size=size),
                            xalign=0, wrap=True, max_width_chars=70)
        warning.add_css_class("planner-warning")
        box.append(warning)
        form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        form.add_css_class("planner-card")
        box.append(form)
        confirm = self.labelled(form, text["confirm_label"].format(disk=disk["path"]), Gtk.Entry())
        passphrase = self.labelled(form, text["passphrase_label"], Gtk.PasswordEntry(show_peek_icon=True))
        passphrase_again = self.labelled(form, text["repeat"], Gtk.PasswordEntry(show_peek_icon=True))
        hint = Gtk.Label(label=text["passphrase_hint"] + " " + text["keyboard_hint"],
                         xalign=0, wrap=True, max_width_chars=70)
        hint.add_css_class("planner-hint")
        form.append(hint)
        user = self.labelled(form, text["user_label"], Gtk.Entry(text="sid"))
        password = self.labelled(form, text["password_label"], Gtk.PasswordEntry(show_peek_icon=True))
        password_again = self.labelled(form, text["repeat"], Gtk.PasswordEntry(show_peek_icon=True))
        same_root = Gtk.CheckButton(label=text["same_root"], active=True)
        form.append(same_root)
        root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        root = self.labelled(root_box, text["root_label"], Gtk.PasswordEntry(show_peek_icon=True))
        root_again = self.labelled(root_box, text["repeat"], Gtk.PasswordEntry(show_peek_icon=True))
        form.append(root_box)
        same_root.connect("toggled", lambda button: root_box.set_visible(not button.get_active()))
        problem = Gtk.Label(xalign=0, wrap=True, max_width_chars=70)
        problem.add_css_class("planner-warning")
        box.append(problem)
        actions = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER)
        back = Gtk.Button(label=text["back"])
        start = Gtk.Button(label=text["start"], sensitive=False)
        start.add_css_class("destructive-action")
        actions.append(back)
        actions.append(start)
        box.append(actions)
        back.connect("clicked", self.back_to_planner)

        def answers():
            secret = password.get_text()
            root_secret = secret if same_root.get_active() else root.get_text()
            root_repeat = password_again.get_text() if same_root.get_active() else root_again.get_text()
            return (disk["path"], confirm.get_text(), passphrase.get_text(), passphrase_again.get_text(),
                    user.get_text().strip(), secret, password_again.get_text(), root_secret, root_repeat)

        def validate(*_):
            key = run.answer_problem(*answers())
            if key is None and self.online is not True:
                key = "needs_network"
            typed = any(entry.get_text() for entry in (passphrase, password))
            problem.set_text(text[key] if key and typed else "")
            start.set_sensitive(key is None)

        for entry in (confirm, passphrase, passphrase_again, user, password, password_again, root, root_again):
            entry.connect("changed", validate)
        same_root.connect("toggled", validate)

        def begin(_button):
            self.revalidate = None
            values = answers()
            if run.answer_problem(*values) is not None:
                return
            self.install_progress(verified, disk, values[4], values[2], values[7], values[5])

        start.connect("clicked", begin)
        self.revalidate = validate
        self.page("install", outer)
        self.check_online()

    def install_progress(self, verified, disk, user, passphrase, root_password, password):
        text = self.text
        labels = STAGE_LABELS[self.language.get_selected_item().get_string()]
        outer, box = self.card(text["progress_title"])
        note = Gtk.Label(label=text["progress_note"], xalign=0, wrap=True, max_width_chars=70)
        note.add_css_class("planner-description")
        box.append(note)
        bar = Gtk.ProgressBar()
        box.append(bar)
        stage = Gtk.Label(xalign=0, wrap=True, max_width_chars=70)
        stage.add_css_class("planner-section-title")
        box.append(stage)
        log = Gtk.Label(xalign=0, wrap=True, max_width_chars=90, selectable=False)
        log.add_css_class("planner-hint")
        box.append(log)
        self.page("progress", outer)
        state = {"completed": set(), "current": None, "failed": None, "lines": []}

        def on_event(event):
            GLib.idle_add(apply_event, event)

        def apply_event(event):
            name = event["stage"]
            if event["state"] == "started":
                state["current"] = name
            elif event["state"] == "completed":
                state["completed"].add(name)
            else:
                state["failed"] = name
            fraction = run.progress(state["completed"])
            bar.set_fraction(fraction)
            if state["current"]:
                stage.set_text(f'{labels.get(state["current"], state["current"])} · {round(fraction * 100)} %')
            return GLib.SOURCE_REMOVE

        def on_line(line):
            GLib.idle_add(apply_line, line)

        def apply_line(line):
            if line.strip():
                state["lines"] = (state["lines"] + [line[:140]])[-6:]
                log.set_text("\n".join(state["lines"]))
            return GLib.SOURCE_REMOVE

        def on_exit(code):
            GLib.idle_add(finished, code)

        def finished(code):
            if code == 0:
                stage.set_text(text["finishing"])
                bar.pulse()

                def finalize():
                    try:
                        warnings = run.finalize_target(user, log_path=installer.log_path)
                    except (OSError, ValueError, run.subprocess.SubprocessError):
                        warnings = ["repository_failed"]
                    if not run.release_target():
                        warnings.append("release_failed")
                    GLib.idle_add(self.install_done, user, warnings)

                Thread(target=finalize, daemon=True).start()
            else:
                self.install_failed(disk, state, labels)
            return GLib.SOURCE_REMOVE

        installer = run.InstallRun(verified, disk["path"], user, passphrase, root_password, password,
                                   on_event, on_line, on_exit)
        installer.start()

    def install_done(self, user, warnings):
        text = self.text
        outer, box = self.card(text["done_title"])
        body = Gtk.Label(label=text["done_body"].format(user=user), xalign=0, wrap=True, max_width_chars=70)
        body.add_css_class("planner-description")
        box.append(body)
        for key in warnings:
            label = Gtk.Label(label=text[key], xalign=0, wrap=True, max_width_chars=70)
            label.add_css_class("planner-warning")
            box.append(label)
        stick = Gtk.Label(label=text["remove_stick"], xalign=0, wrap=True, max_width_chars=70)
        stick.add_css_class("planner-hint")
        box.append(stick)
        reboot = Gtk.Button(label=text["reboot"], halign=Gtk.Align.CENTER)
        reboot.add_css_class("planner-primary")
        reboot.connect("clicked", lambda _b: run.subprocess.run(["systemctl", "reboot"], check=False))
        box.append(reboot)
        self.page("done", outer)
        return GLib.SOURCE_REMOVE

    def install_failed(self, disk, state, labels):
        text = self.text
        outer, box = self.card(text["failed_title"])
        failed = state["failed"] or state["current"] or "?"
        body = Gtk.Label(label=text["failed_body"].format(stage=labels.get(failed, failed)),
                         xalign=0, wrap=True, max_width_chars=70)
        body.add_css_class("planner-description")
        box.append(body)
        written = "partition-target" in state["completed"] or failed == "partition-target"
        if written:
            note = Gtk.Label(label=text["failed_written"], xalign=0, wrap=True, max_width_chars=70)
            note.add_css_class("planner-warning")
            box.append(note)
        log = Gtk.Label(label="\n".join(state["lines"]), xalign=0, wrap=True, max_width_chars=90)
        log.add_css_class("planner-hint")
        box.append(log)
        back = Gtk.Button(label=text["back"], halign=Gtk.Align.CENTER)
        back.add_css_class("planner-primary")
        back.connect("clicked", self.back_to_planner)
        box.append(back)
        self.page("failed", outer)


def launch(observed):
    if not Gtk.init_check() or Gdk.Display.get_default() is None:
        raise OSError(
            "Cannot open a Wayland or X11 display. Run --gui from an active desktop session."
        )
    css = Gtk.CssProvider()
    css.load_from_path(str(Path(__file__).with_suffix(".css")))
    # The session's glass stylesheet has user priority. Override only planner nodes.
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
    application = Gtk.Application(application_id="org.doppiari.Custosphera.Planner")
    application.connect("activate", lambda app: PlannerWindow(app, observed).present())
    return application.run([])
