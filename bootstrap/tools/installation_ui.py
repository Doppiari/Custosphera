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

from installation_plan import MIN_DISK_BYTES, MIN_SYSTEM_BYTES, PROFILES, diagnostics, discover, plan, review_bootstrap, validate_plan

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
        "bootstrap_refused": "The bootstrap needs a vacant disk with a verified attachment, on a supported computer.",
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
        "not_internal": "Choose a writable internal disk other than the live medium.",
        "attachment_unknown": "The disk attachment could not be verified.",
        "encrypted_observed": "An encrypted volume was detected.",
        "contains_layout": "Existing partitions or a filesystem were detected.",
        "insufficient_capacity": "This disk is too small. The EFI partition and the system need at least {size}.",
        "below_minimum_capacity": "This disk is too small. Custosphera needs at least {minimum}.",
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
        "supported-computer": "Supported computer", "architecture": "CPU architecture", "firmware-preflight": "Firmware",
        "installed-boot-integrity": "Installed boot integrity", "virtualization": "Virtualization",
        "gpu-passthrough": "GPU assignment", "storage": "Storage",
        "SUPPORTED": "Prerequisite observed", "CONFIGURATION_REQUIRED": "Configuration required",
        "EXPERIMENTAL": "Requires physical qualification", "UNSUPPORTED": "Unsupported",
        "UNKNOWN": "Still to verify",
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
        "bootstrap_refused": "Il bootstrap richiede un disco dedicato libero, con collegamento verificato, su un computer supportato.",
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
        "not_internal": "Scegli un disco interno scrivibile diverso dal supporto di avvio.",
        "attachment_unknown": "Non riesco a verificare il collegamento del disco.",
        "encrypted_observed": "È stato rilevato un volume cifrato.",
        "contains_layout": "Sono state rilevate partizioni o un filesystem.",
        "insufficient_capacity": "Questo disco è troppo piccolo. La partizione EFI e il sistema richiedono almeno {size}.",
        "below_minimum_capacity": "Questo disco è troppo piccolo. Custosphera richiede almeno {minimum}.",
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
        "supported-computer": "Computer supportato", "architecture": "Architettura CPU", "firmware-preflight": "Firmware",
        "installed-boot-integrity": "Integrità dell’avvio installato", "virtualization": "Virtualizzazione",
        "gpu-passthrough": "Assegnazione della GPU", "storage": "Archiviazione",
        "SUPPORTED": "Prerequisito rilevato", "CONFIGURATION_REQUIRED": "Configurazione richiesta",
        "EXPERIMENTAL": "Richiede collaudo fisico", "UNSUPPORTED": "Non supportato",
        "UNKNOWN": "Da verificare",
    },
}


class PlannerWindow(Gtk.ApplicationWindow):
    def __init__(self, application, observed):
        super().__init__(application=application, title="Custosphera by Doppiari")
        self.set_default_size(900, 750)
        self.add_css_class("custosphera-planner")
        self.observed = observed
        self.disks = observed["storage"] or []
        self.translating = False
        self.feedback_key = None

        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.set_child(layout)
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
        guardian.set_size_request(72, 72)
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
        self.bootstrap_check.set_visible(model["source"] == "iso")
        self.bootstrap_check.set_sensitive(storage["evidence"] is not None)
        self.update_disk_review(storage)
        if model["source"] == "existing-arch":
            hint = "conversion"
        elif {"insufficient_capacity", "below_minimum_capacity"} & set(storage["findings"]):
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
        efi_size = storage["efi_partition_bytes"]
        layout = efi_size + MIN_SYSTEM_BYTES if type(efi_size) is int else None
        for finding in storage["findings"]:
            message = text[finding].format(size=self.disk_size(layout), minimum=f"{MIN_DISK_BYTES // 10 ** 9} GB")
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
        self.warning.set_text(text["warning"])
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
