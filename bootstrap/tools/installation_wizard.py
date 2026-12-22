# SPDX-License-Identifier: GPL-3.0-or-later
"""Custosphera's guided installer for the live medium.

Welcome, connection, disk, account and encryption, summary, installation and
result, one step at a time. A computer Custosphera does not support gets one
page that says why, and none of the steps. Discovery and the plan come from
installation_plan, execution from installation_run: this module only presents
them and collects the person's answers.
"""

from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import re
import subprocess
from threading import Thread
import time

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from installation_plan import (  # noqa: E402
    MIN_DISK_BYTES, MIN_MEMORY_BYTES, WIPEABLE, discover, hardware_support, installable, internal_disk,
    plan, review_bootstrap, review_target,
)
import installation_run as run  # noqa: E402

HERE = Path(__file__).resolve().parent
GUARDIAN = HERE / "assets" / "custosphera.svg"
PROFILE = "standard-workstation"
WIDTH = 860
STEPS = ("welcome", "network", "disk", "account", "summary", "install")
# What forget_secrets empties: never kept past a refusal or an attempt.
SECRETS = ("password", "password2", "root", "root2", "passphrase", "passphrase2")
# Reasons that say what the installer could not read. A page made only of
# these does not call the computer unsupported: a supported laptop with a
# busy disk or a damaged stick shows them too.
UNREAD = frozenset({"uefi_width", "secure_boot_unknown", "memory_unknown", "layout_unknown", "disk_unknown",
                    "profiles_unreadable", "pci_incomplete"})

TEXT = {
    "it": {
        "steps": ("Benvenuto", "Connessione", "Disco", "Account e cifratura", "Riepilogo", "Installazione"),
        "by": "by Doppiari",
        "power_off": "Spegni", "restart": "Riavvia",
        "back": "Indietro", "next": "Avanti", "start": "Inizia", "install": "Installa Custosphera",
        "welcome_title": "Benvenuto in Custosphera",
        "tagline": "Custode delle sfere.",
        "welcome_body": "Una postazione sicura a compartimenti: ogni attività vive nella sua macchina "
                        "isolata, e il computer resta tuo. In pochi passi prepariamo questo computer.",
        "language": "Lingua",
        "check_uefi": "Firmware UEFI", "check_virt": "Virtualizzazione", "check_memory": "Memoria {size}",
        "check_failed": "Questo computer non può ospitare Custosphera: {what}. Controlla le impostazioni del firmware.",
        "no_uefi": "manca l’avvio UEFI", "no_virt": "la virtualizzazione è spenta",
        "test_line": "Modalità di prova: hardware non supportato",
        "unsupported_title": "Questo computer non è supportato",
        "unchecked_title": "Non riesco a controllare questo computer",
        "unsupported_body": "L’installazione si ferma qui. Sul disco non è stato scritto niente: "
                            "i tuoi dati e il sistema che c’è già sono rimasti com’erano.",
        "unsupported_written": "L’installazione si ferma qui. Il tentativo precedente può aver già scritto sul disco scelto.",
        "unsupported_why": "Perché", "unsupported_do": "Cosa puoi fare",
        "unsupported_leave": "Per tornare al sistema di prima premi «Riavvia» e togli la chiavetta.",
        "unsupported_list": "Custosphera si installa su: {labels}.",
        "check_again": "Controlla di nuovo",
        "device": {"gpu": "scheda grafica, {id}", "gpu_audio": "audio della scheda grafica, {id}",
                   "device": "dispositivo {id}"},
        # For each problem: the reason, then what to do about it.
        "unsupported": {
            "no_uefi": ("Il computer non è partito in modalità UEFI.",
                        "Nelle impostazioni del firmware scegli l’avvio UEFI e spegni quello «Legacy» o «CSM»."),
            "uefi_width": ("Non riesco a confermare che il firmware UEFI sia a 64 bit.",
                           "Controlla che il computer usi UEFI a 64 bit e riavvia dalla chiavetta."),
            "architecture": ("Il processore non è x86-64.", "Usa un portatile supportato con processore x86-64."),
            "virtualization": ("La virtualizzazione non è disponibile.",
                               "Attiva la virtualizzazione nelle impostazioni del firmware e riavvia."),
            "layout_unknown": ("Non riesco a leggere la dimensione della partizione di avvio.",
                               "Prepara di nuovo la chiavetta."),
            "pci_incomplete": ("Non riesco a identificare tutti i dispositivi PCI.",
                               "Riavvia dalla chiavetta e controlla i dispositivi PCI nel firmware."),
            "secure_boot_on": ("Secure Boot è acceso: il sistema appena installato non partirebbe.",
                               "Spegni Secure Boot nelle impostazioni del firmware, poi riparti dalla chiavetta."),
            "secure_boot_unknown": ("Non riesco a leggere se Secure Boot è acceso o spento.",
                                    "Controlla nelle impostazioni del firmware che Secure Boot sia spento."),
            "memory_unknown": ("Non riesco a leggere quanta memoria ha il computer.",
                               "Riavvia dalla chiavetta e riprova."),
            "memory_small": ("La memoria utilizzabile è {size}: ne servono almeno {minimum}.",
                             "Aggiungi memoria, oppure usa un altro computer tra quelli supportati."),
            "disk_unknown": ("Non trovo un disco interno libero e scrivibile di cui possa verificare il collegamento.",
                             "Premi «Controlla di nuovo». Se non basta, riavvia dalla chiavetta."),
            "disk_no_room": ("Non resta spazio per il sistema dopo la partizione di avvio.",
                             "Usa un disco interno più grande e riprova."),
            "disk_small": ("Non c’è un disco interno abbastanza grande: servono almeno {minimum}.",
                           "Monta un disco interno più grande, poi premi «Controlla di nuovo»."),
            "profiles_unreadable": ("Su questa chiavetta manca l’elenco dei computer supportati, o è rovinato.",
                                    "Prepara di nuovo la chiavetta."),
            "unknown_computer": ("Nessun componente corrisponde a un portatile provato con Custosphera.",
                                 "Usa uno dei computer supportati."),
            "missing_device": ("Sembra {label}, ma manca un componente: {devices}.",
                               "Se il firmware ha un’opzione per la scheda grafica dedicata, accendila e riprova. "
                               "Altrimenti il modello è diverso da quello provato."),
            "repeated_device": ("Sembra {label}, ma un componente compare più di una volta: {devices}.",
                                "Scollega le schede grafiche aggiunte e riprova."),
            "ambiguous_computer": ("Corrisponde a più di un modello: {labels}.",
                                   "Scollega le schede grafiche aggiunte e riprova."),
        },
        "network_title": "Connettiti a Internet",
        "network_body": "L’installazione scarica il sistema, circa 1 GB. Collega un cavo di rete oppure scegli una rete Wi‑Fi.",
        "online": "Sei connesso a Internet", "offline": "Non sei ancora connesso",
        "online_wired": "Connessione via cavo", "online_wifi": "Wi‑Fi: {name}",
        "checking": "Controllo della connessione…",
        "offline_hint": "Scegli una rete qui sotto, oppure collega un cavo.",
        "wifi_title": "Reti Wi‑Fi", "wifi_scanning": "Ricerca delle reti…", "wifi_refresh": "Cerca di nuovo",
        "wifi_none": "Nessuna scheda Wi‑Fi trovata. Collega un cavo di rete.",
        "wifi_off": "Il Wi‑Fi è spento.", "wifi_on": "Accendi il Wi‑Fi",
        "wifi_empty": "Nessuna rete trovata per ora.",
        "wifi_connected": "Connessa", "wifi_open": "Aperta",
        "wifi_password_for": "Password di «{name}»", "wifi_connect": "Connetti",
        "wifi_connecting": "Connessione a «{name}»…",
        "wifi_failed": "Non riesco a connettermi a «{name}». Controlla la password e riprova.",
        "wifi_short": "La password Wi‑Fi ha almeno 8 caratteri.",
        "disk_title": "Scegli il disco",
        "disk_body": "Custosphera usa tutto il disco scelto e lo cifra. Le altre unità restano intatte.",
        "disk_rescan": "Ricontrolla i dischi",
        "disk_empty": "Vuoto", "disk_windows": "Contiene Windows", "disk_linux": "Contiene Linux",
        "disk_encrypted": "Contiene dati cifrati", "disk_data": "Contiene dati",
        "disk_in_use": "In uso", "disk_small": "Troppo piccolo", "disk_unknown": "Da verificare",
        "disk_will_erase": "Verrà cancellato",
        "disk_none": "Non trovo dischi interni utilizzabili.",
        "disk_changed": "Il disco scelto è cambiato: sceglilo di nuovo.",
        "disk_scan_failed": "Non riesco a leggere i dischi: ricontrollali.",
        "disk_generic": "Disco interno",
        "account_title": "Il tuo account e la cifratura",
        "account_body": "Questi dati servono a ogni avvio: scegli qualcosa che ricordi.",
        "user_card": "Il tuo account", "user": "Nome utente", "password": "Password",
        "repeat": "Ripeti", "same_root": "Usa la stessa password per l’amministratore (root)",
        "root_password": "Password di root",
        "crypt_card": "Cifratura del disco",
        "crypt_body": "Ogni volta che accendi il computer, Custosphera chiede questa passphrase prima di "
                      "partire. Senza, nessuno può leggere il disco: nemmeno tu, se la dimentichi.",
        "passphrase": "Passphrase del disco",
        "keyboard": "La tastiera è italiana, anche quando la scrivi all’avvio.",
        "strength": ("Troppo corta", "Debole", "Discreta", "Buona", "Ottima"),
        "confirm_mismatch": "Spunta la conferma: il disco scelto verrà cancellato.",
        "passphrase_short": "La passphrase deve avere almeno 8 caratteri.",
        "passphrase_ascii": "Usa lettere senza accenti, cifre, spazi e simboli comuni: all’avvio gli altri caratteri potrebbero non essere letti.",
        "passphrase_mismatch": "Le due passphrase sono diverse.",
        "user_invalid": "Il nome utente usa lettere minuscole, cifre, - e _ e non può essere root.",
        "password_empty": "Scegli una password.", "password_mismatch": "Le due password sono diverse.",
        "secret_newline": "Le password non possono andare a capo.",
        "summary_title": "Controlla e conferma",
        "summary_body": "Ultimo controllo prima di scrivere sul disco.",
        "summary_disk": "Disco", "summary_what": "Cosa succede",
        "summary_what_value": "Il disco viene cancellato, cifrato con LUKS2 e preparato con Btrfs; poi si installa il sistema.",
        "summary_account": "Account", "summary_account_value": "{user}, amministratore con sudo",
        "summary_network": "Rete", "summary_locale": "Lingua e tastiera",
        "summary_locale_value": "Italiano · tastiera italiana",
        "summary_warning": "Tutti i dati su {disk} verranno cancellati per sempre.",
        "summary_confirm": "Ho capito: tutto quello che c'è su {name} verrà cancellato.",
        "summary_offline": "Sei offline: torna a «Connessione».",
        "summary_type": "Spunta la conferma per attivare l’installazione.",
        "summary_scanning": "Controllo dei dischi in corso…",
        "install_title": "Installazione in corso",
        "install_body": "Non spegnere il computer e non togliere la chiavetta. Ci vogliono circa 10–20 minuti.",
        "phases": {
            "wipe": "Svuotamento del disco", "prepare": "Controlli iniziali", "disk": "Disco e cifratura",
            "packages": "Scaricamento e installazione del sistema", "configure": "Configurazione e avvio",
            "storage": "Spazio per le macchine", "finish": "Copia della piattaforma",
        },
        "packages_detail": "{done} di {total} pacchetti",
        "elapsed": "Tempo trascorso {time}",
        "details": "Dettagli tecnici",
        "done_title": "Custosphera è installato",
        "done_body": "Ecco cosa fare adesso:",
        "done_steps": ("Premi «Riavvia ora»: il computer riparte dal disco nuovo, la chiavetta può restare inserita.",
                       "All’avvio scrivi la passphrase del disco.",
                       "Custosphera installa da sola la piattaforma, con l’avanzamento a schermo. Serve Internet.",
                       "Alla fine riavvia: scegli Hyprland ed entra come {user}."),
        "done_steps_manual": ("Premi «Riavvia ora»: il computer riparte dal disco nuovo, la chiavetta può restare inserita.",
                              "All’avvio scrivi la passphrase del disco.",
                              "Entra come {user} con la tua password.",
                              "Apri PRIMI-PASSI.md nella tua cartella: contiene i comandi che installano la piattaforma."),
        "first_boot_text_only": "La finestra del primo avvio non è stata preparata: l’avanzamento comparirà come testo.",
        "boot_entry_failed": "Il firmware non ha accettato la voce di avvio di Custosphera: se riparte la chiavetta, toglila e riavvia.",
        "restart_now": "Riavvia ora",
        "failed_title": "L’installazione si è fermata",
        "failed_body": "Si è fermata durante: {phase}. Puoi riprovare: il disco verrà svuotato di nuovo e ti chiederò ancora password e passphrase.",
        "failed_plan": "Il disco non è pronto per l’installazione: {reason}",
        "failed_support": "Prima di toccare il disco ho ricontrollato il computer, e non è più come prima. {reason} "
                          "Questo tentativo non ha scritto niente.",
        "failed_target": "Il disco o il piano di installazione è cambiato o non è più verificabile. "
                         "Questo tentativo non ha scritto niente. Scegli e conferma di nuovo il disco.",
        "failed_busy": "L’installazione userebbe /mnt e i volumi «cryptroot» e «cryptvm», ma sono già in uso. "
                       "Questo tentativo non ha scritto niente. Riavvia dalla chiavetta, oppure liberali da un "
                       "terminale e riprova: {commands}",
        "failed_mounts": "Non riesco a controllare se /mnt e i volumi cifrati sono liberi. "
                         "Questo tentativo non ha scritto niente. Riavvia dalla chiavetta e riprova.",
        "failed_wipe": "Non sono riuscito a svuotare il disco: {reason}",
        "retry": "Riprova",
        "repository_failed": "Il repository della piattaforma non è stato copiato: lo potrai clonare dopo il primo avvio.",
        "repository_missing": "Questa chiavetta non contiene il repository della piattaforma: lo potrai clonare dopo il primo avvio.",
        "home_missing": "Non trovo la cartella dell’utente: la guida dei primi passi non è stata scritta.",
        "release_failed": "Il nuovo sistema non è stato smontato in modo pulito; riavviare è comunque sicuro.",
    },
    "en": {
        "steps": ("Welcome", "Connection", "Disk", "Account and encryption", "Summary", "Installation"),
        "by": "by Doppiari",
        "power_off": "Power off", "restart": "Restart",
        "back": "Back", "next": "Next", "start": "Start", "install": "Install Custosphera",
        "welcome_title": "Welcome to Custosphera",
        "tagline": "Guardian of Spheres.",
        "welcome_body": "A compartmentalized, secure workstation: every activity lives in its own "
                        "isolated machine, and the computer stays yours. A few steps prepare this computer.",
        "language": "Language",
        "check_uefi": "UEFI firmware", "check_virt": "Virtualization", "check_memory": "{size} memory",
        "check_failed": "This computer cannot host Custosphera: {what}. Check the firmware settings.",
        "no_uefi": "it did not start in UEFI mode", "no_virt": "virtualization is turned off",
        "test_line": "Test mode: unsupported hardware",
        "unsupported_title": "This computer is not supported",
        "unchecked_title": "This computer could not be checked",
        "unsupported_body": "The installation stops here. Nothing was written to the disk: "
                            "your files and the system already there are as they were.",
        "unsupported_written": "The installation stops here. The earlier attempt may already have written to the chosen disk.",
        "unsupported_why": "Why", "unsupported_do": "What you can do",
        "unsupported_leave": "To go back to your previous system, press “Restart” and remove the USB stick.",
        "unsupported_list": "Custosphera installs on: {labels}.",
        "check_again": "Check again",
        "device": {"gpu": "graphics card, {id}", "gpu_audio": "graphics card audio, {id}",
                   "device": "device {id}"},
        "unsupported": {
            "no_uefi": ("The computer did not start in UEFI mode.",
                        "In the firmware settings choose UEFI boot and turn “Legacy” or “CSM” off."),
            "uefi_width": ("The firmware could not be verified as 64-bit UEFI.",
                           "Check that the computer uses 64-bit UEFI and restart from the stick."),
            "architecture": ("The processor is not x86-64.", "Use a supported laptop with an x86-64 processor."),
            "virtualization": ("Virtualization is unavailable.",
                               "Enable virtualization in firmware settings and restart."),
            "layout_unknown": ("The size of the boot partition could not be read.",
                               "Prepare the installation stick again."),
            "pci_incomplete": ("Some PCI devices could not be identified.",
                               "Restart from the stick and check the PCI devices in the firmware settings."),
            "secure_boot_on": ("Secure Boot is on: the newly installed system would not start.",
                               "Turn Secure Boot off in the firmware settings, then start from the stick again."),
            "secure_boot_unknown": ("Whether Secure Boot is on or off could not be read.",
                                    "Check in the firmware settings that Secure Boot is off."),
            "memory_unknown": ("How much memory the computer has could not be read.",
                               "Restart from the stick and try again."),
            "memory_small": ("The usable memory is {size}: at least {minimum} are needed.",
                             "Add memory, or use another of the supported computers."),
            "disk_unknown": ("No idle, writable internal disk with a verified attachment was found.",
                             "Press “Check again”. If that is not enough, restart from the stick."),
            "disk_no_room": ("No space would remain for the system after the boot partition.",
                             "Use a larger internal disk and try again."),
            "disk_small": ("No internal disk is large enough: at least {minimum} are needed.",
                           "Fit a larger internal disk, then press “Check again”."),
            "profiles_unreadable": ("The list of supported computers on this stick is missing or damaged.",
                                    "Prepare the stick again."),
            "unknown_computer": ("No component matches a laptop tested with Custosphera.",
                                 "Use one of the supported computers."),
            "missing_device": ("This looks like {label}, but a component is missing: {devices}.",
                               "If the firmware has an option for the dedicated graphics card, turn it on and try "
                               "again. Otherwise this model differs from the tested one."),
            "repeated_device": ("This looks like {label}, but a component appears more than once: {devices}.",
                                "Disconnect any added graphics card and try again."),
            "ambiguous_computer": ("It matches more than one model: {labels}.",
                                   "Disconnect any added graphics card and try again."),
        },
        "network_title": "Connect to the Internet",
        "network_body": "The installation downloads the system, about 1 GB. Plug in a network cable or choose a Wi‑Fi network.",
        "online": "You are connected to the Internet", "offline": "You are not connected yet",
        "online_wired": "Wired connection", "online_wifi": "Wi‑Fi: {name}",
        "checking": "Checking the connection…",
        "offline_hint": "Choose a network below, or plug in a cable.",
        "wifi_title": "Wi‑Fi networks", "wifi_scanning": "Looking for networks…", "wifi_refresh": "Search again",
        "wifi_none": "No Wi‑Fi adapter found. Plug in a network cable.",
        "wifi_off": "Wi‑Fi is turned off.", "wifi_on": "Turn Wi‑Fi on",
        "wifi_empty": "No networks found yet.",
        "wifi_connected": "Connected", "wifi_open": "Open",
        "wifi_password_for": "Password for “{name}”", "wifi_connect": "Connect",
        "wifi_connecting": "Connecting to “{name}”…",
        "wifi_failed": "Could not connect to “{name}”. Check the password and try again.",
        "wifi_short": "Wi‑Fi passwords have at least 8 characters.",
        "disk_title": "Choose the disk",
        "disk_body": "Custosphera uses the whole disk you choose and encrypts it. Other drives are not touched.",
        "disk_rescan": "Check the disks again",
        "disk_empty": "Empty", "disk_windows": "Holds Windows", "disk_linux": "Holds Linux",
        "disk_encrypted": "Holds encrypted data", "disk_data": "Holds data",
        "disk_in_use": "In use", "disk_small": "Too small", "disk_unknown": "Needs checking",
        "disk_will_erase": "Will be erased",
        "disk_none": "No usable internal disk was found.",
        "disk_changed": "The chosen disk has changed: choose it again.",
        "disk_scan_failed": "The disks could not be read: check them again.",
        "disk_generic": "Internal disk",
        "account_title": "Your account and encryption",
        "account_body": "You will need these at every start: choose something you will remember.",
        "user_card": "Your account", "user": "User name", "password": "Password",
        "repeat": "Repeat", "same_root": "Use the same password for the administrator (root)",
        "root_password": "Root password",
        "crypt_card": "Disk encryption",
        "crypt_body": "Every time the computer starts, Custosphera asks for this passphrase first. "
                      "Without it nobody can read the disk: not even you, if you forget it.",
        "passphrase": "Disk passphrase",
        "keyboard": "The keyboard layout is Italian, also when you type it at start-up.",
        "strength": ("Too short", "Weak", "Fair", "Good", "Strong"),
        "confirm_mismatch": "Tick the confirmation: the chosen disk will be erased.",
        "passphrase_short": "The passphrase needs at least 8 characters.",
        "passphrase_ascii": "Use letters without accents, digits, spaces and common symbols: the start-up prompt may not read others.",
        "passphrase_mismatch": "The two passphrases differ.",
        "user_invalid": "The user name uses lowercase letters, digits, - and _, and cannot be root.",
        "password_empty": "Choose a password.", "password_mismatch": "The two passwords differ.",
        "secret_newline": "Passwords cannot contain line breaks.",
        "summary_title": "Review and confirm",
        "summary_body": "A last check before anything is written to the disk.",
        "summary_disk": "Disk", "summary_what": "What happens",
        "summary_what_value": "The disk is erased, encrypted with LUKS2 and prepared with Btrfs; then the system is installed.",
        "summary_account": "Account", "summary_account_value": "{user}, administrator with sudo",
        "summary_network": "Network", "summary_locale": "Language and keyboard",
        "summary_locale_value": "English · Italian keyboard",
        "summary_warning": "Every file on {disk} will be erased for good.",
        "summary_confirm": "I understand: everything on {name} will be erased.",
        "summary_offline": "You are offline: go back to “Connection”.",
        "summary_type": "Tick the confirmation to enable the installation.",
        "summary_scanning": "Checking the disks…",
        "install_title": "Installing",
        "install_body": "Keep the computer on and the USB stick in. This takes about 10–20 minutes.",
        "phases": {
            "wipe": "Erasing the disk", "prepare": "Initial checks", "disk": "Disk and encryption",
            "packages": "Downloading and installing the system", "configure": "Configuration and start-up",
            "storage": "Space for machines", "finish": "Copying the platform",
        },
        "packages_detail": "{done} of {total} packages",
        "elapsed": "Elapsed {time}",
        "details": "Technical details",
        "done_title": "Custosphera is installed",
        "done_body": "What to do now:",
        "done_steps": ("Press “Restart now”: the computer starts from the new disk, the USB stick can stay in.",
                       "At start-up, type the disk passphrase.",
                       "Custosphera installs the platform by itself, with its progress on screen. Internet is needed.",
                       "It restarts at the end: choose Hyprland and log in as {user}."),
        "done_steps_manual": ("Press “Restart now”: the computer starts from the new disk, the USB stick can stay in.",
                              "At start-up, type the disk passphrase.",
                              "Log in as {user} with your password.",
                              "Open PRIMI-PASSI.md in your home folder: it lists the commands that install the platform."),
        "first_boot_text_only": "The first-start window was not prepared: its progress will appear as text.",
        "boot_entry_failed": "The firmware refused Custosphera's boot entry: if the stick starts again, remove it and restart.",
        "restart_now": "Restart now",
        "failed_title": "The installation stopped",
        "failed_body": "It stopped during: {phase}. You can try again: the disk is erased again and the passwords are asked once more.",
        "failed_plan": "The disk is not ready for the installation: {reason}",
        "failed_support": "The computer was checked again before touching the disk, and it has changed. {reason} "
                          "This attempt wrote nothing.",
        "failed_target": "The disk or installation plan changed or could no longer be verified. "
                         "This attempt wrote nothing. Select and confirm the disk again.",
        "failed_busy": "The installation needs /mnt and the volumes “cryptroot” and “cryptvm”, but they are already in use. "
                       "This attempt wrote nothing. Restart from the USB stick, or release them from a "
                       "terminal and try again: {commands}",
        "failed_mounts": "It could not be checked whether /mnt and the encrypted volumes are free. "
                         "This attempt wrote nothing. Restart from the USB stick and try again.",
        "failed_wipe": "The disk could not be erased: {reason}",
        "retry": "Try again",
        "repository_failed": "The platform repository was not copied: clone it after the first start.",
        "repository_missing": "This medium carries no platform repository: clone it after the first start.",
        "home_missing": "The user folder was not found, so the first-steps guide was not written.",
        "release_failed": "The new system could not be unmounted cleanly; restarting is still safe.",
    },
}

# The bootstrap's stages, grouped into the phases a person can follow.
PHASES = (
    ("prepare", ("check-privileges", "check-firmware", "check-network", "check-storage", "select-target",
                 "authorize-target", "confirm-encryption-secret", "confirm-account-secret", "recheck-target")),
    ("disk", ("partition-target", "encrypt-target", "create-filesystems", "create-subvolumes",
              "mount-filesystems")),
    ("packages", ("install-packages",)),
    ("configure", ("write-mount-config", "configure-system", "install-bootloader", "configure-zram",
                   "sign-boot-files")),
    ("storage", ("detect-vm-storage", "finalize-vm-storage-key", "verify-vm-storage",
                 "publish-storage-contract")),
    ("finish", ()),
)
WEIGHTS = {"wipe": 2, "prepare": 3, "disk": 8, "packages": 65, "configure": 12, "storage": 4, "finish": 6}
STAGE_PHASE = {stage: phase for phase, stages in PHASES for stage in stages}
MIN_SYSTEM_PACKAGES = 40
PACKAGES_TOTAL = re.compile(r"^Packages \((\d+)\)")
PACKAGE_DOWNLOAD = re.compile(r"^\s*\S+ downloading\.\.\.$")
PACKAGE_INSTALL = re.compile(r"^\(\s*(\d+)/(\d+)\) installing ")


# Interface scale: the layout is drawn for 1366x768 and grows on larger screens.
SCALE = 1.0


def px(value):
    return round(value * SCALE)


def human_size(size, lang):
    """Disk sizes as vendors print them, in decimal units."""
    if not isinstance(size, int):
        return "?"
    if size < MIN_DISK_BYTES and round(size / 1e9) == MIN_DISK_BYTES // 10**9:
        return f"< {MIN_DISK_BYTES // 10**9} GB"
    value, unit = (size / 1e12, "TB") if size >= 1e12 else (size / 1e9, "GB")
    text = f"{value:.1f}".rstrip("0").rstrip(".") if value < 100 else f"{value:.0f}"
    return (text.replace(".", ",") if lang == "it" else text) + f" {unit}"


def disk_label(path):
    """Model and bus for presentation only: never used to choose a disk."""
    result = subprocess.run(["lsblk", "-dJ", "-o", "MODEL,TRAN", path], capture_output=True, text=True,
                            check=False)
    try:
        device = json.loads(result.stdout)["blockdevices"][0]
    except (ValueError, KeyError, IndexError, TypeError):
        return "", ""
    model = " ".join(str(device.get("model") or "").split())
    return model, str(device.get("tran") or "")


def disk_contents(disk):
    """The key of a short description of what a disk holds."""
    if not disk["contains_layout"]:
        return "disk_empty"
    kinds = {str(kind).lower() for kind in [disk["filesystem"],
                                            *(part["filesystem"] for part in disk["partitions"])] if kind}
    if kinds & {"ntfs", "bitlocker"}:
        return "disk_windows"
    if disk["encrypted_observed"]:
        return "disk_encrypted"
    if kinds & {"ext4", "btrfs", "xfs", "f2fs"}:
        return "disk_linux"
    return "disk_data"


def passphrase_strength(text):
    """0-4, a rough guide for the strength bar, never a gate."""
    if len(text) < run.MIN_PASSPHRASE:
        return 0
    classes = sum(bool(re.search(pattern, text)) for pattern in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]"))
    score = 1 + (len(text) >= 12) + (len(text) >= 16) + (classes >= 3)
    return min(4, score)


def format_elapsed(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes}:{seconds:02d}"


def icon(name, size=16, *classes):
    image = Gtk.Image.new_from_icon_name(name)
    image.set_pixel_size(px(size))
    for css in classes:
        image.add_css_class(css)
    return image


def guardian(size):
    image = Gtk.Image.new_from_file(str(GUARDIAN))
    image.set_pixel_size(px(size))
    return image


def label(text="", *classes, wrap=True, xalign=0.0, chars=None):
    widget = Gtk.Label(label=text, xalign=xalign, wrap=wrap)
    if wrap:
        widget.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if chars:
        widget.set_max_width_chars(chars)
    for css in classes:
        widget.add_css_class(css)
    return widget


class Wizard(Gtk.ApplicationWindow):
    def __init__(self, app, observed, *, wifi_factory=run.Wifi, online=run.online,
                 installer=run.InstallRun, idle=run.check_target_idle, wipe=run.wipe_disk, rediscover=discover,
                 finalize=run.finalize_target, release=run.release_target,
                 boot_disk=run.boot_medium_disk, describe=disk_label, boot_next=run.set_boot_next,
                 boot_entry=run.register_boot_entry, fullscreen=True):
        super().__init__(application=app, title="Custosphera")
        self.add_css_class("wz")
        self.set_default_size(1366, 768)
        if fullscreen:
            self.set_decorated(False)
            self.fullscreen()
        self.boot_disk = boot_disk
        self.observed = self.protect_medium(observed)
        self.deps = {"online": online, "installer": installer, "idle": idle, "wipe": wipe, "rediscover": rediscover,
                     "finalize": finalize, "release": release, "boot_next": boot_next,
                     "boot_entry": boot_entry}
        self.describe = describe
        try:
            self.wifi = wifi_factory()
        except (ImportError, GLib.Error, OSError):
            self.wifi = None
        self.lang = "it" if os.environ.get("LANG", "it").startswith("it") else "en"
        self.step = 0
        self.disk_path = None
        # The chosen disk as it was read when chosen: a later reading that
        # differs in anything asks for the choice again.
        self.disk_evidence = None
        self.disk_notice = None
        # The newest disk scan failed: nothing may be chosen until one succeeds.
        self.scan_failed = False
        self.confirmed_plan = None
        self.wrote = False  # an attempt has started to write to the chosen disk
        # Disk scans are numbered. Only the newest one is listened to, and
        # the installation does not start before it has answered.
        self.scan_wanted = 0
        self.scan_answered = 0
        # From the Install press until a failure, and for good after a
        # success: no reading of the computer may change the page meanwhile.
        self.installing = False
        self.online = None
        self.wifi_state = None
        self.wifi_signature = None
        self.wifi_target = None
        self.wifi_busy = False
        self.iwd_started = False
        self.polls = 0
        self.values = {"user": "sid", "password": "", "password2": "", "same_root": True,
                       "root": "", "root2": "", "passphrase": "", "passphrase2": ""}
        self.labels = {}
        self.entries = {}

        root = Gtk.Box()
        self.set_child(root)
        self.sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.sidebar.add_css_class("wz-sidebar")
        root.append(self.sidebar)
        main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        main.add_css_class("wz-main")
        root.append(main)
        # Outside the pages, so that no page can leave it out.
        self.test_line = label("", "wz-test-line", xalign=0.5)
        main.append(self.test_line)
        self.stack = Gtk.Stack(vexpand=True, transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT,
                               transition_duration=260)
        main.append(self.stack)
        self.actions = Gtk.Box(spacing=px(12), halign=Gtk.Align.CENTER)
        self.actions.set_size_request(px(WIDTH), -1)
        bar = Gtk.Box()
        bar.add_css_class("wz-actions")
        bar.append(self.actions)
        self.actions.set_hexpand(True)
        main.append(bar)
        self.back = Gtk.Button()
        self.back.add_css_class("wz-secondary")
        self.back.connect("clicked", lambda _b: self.go(self.step - 1))
        self.actions.append(self.back)
        self.actions.append(Gtk.Box(hexpand=True))
        self.hint = label("", "wz-hint", wrap=False, xalign=1.0)
        self.actions.append(self.hint)
        self.next = Gtk.Button()
        self.next.add_css_class("wz-primary")
        self.next.connect("clicked", self.advance)
        self.actions.append(self.next)

        self.build()
        self.go(0)
        GLib.timeout_add_seconds(3, self.poll)
        self.poll()

    # ---- structure ----------------------------------------------------------

    @property
    def t(self):
        return TEXT[self.lang]

    @property
    def refused(self):
        """Custosphera does not support this computer: no step may be opened."""
        return not installable(hardware_support(self.observed))

    def build(self):
        """(Re)build the sidebar and every page in the current language. A
        refused computer gets the refusal page alone: the others do not exist."""
        self.test_line.set_text(self.t["test_line"])
        self.test_line.set_visible(hardware_support(self.observed)["test_override"])
        while child := self.sidebar.get_first_child():
            self.sidebar.remove(child)
        brand = Gtk.Box(spacing=px(12))
        brand.add_css_class("wz-brand")
        brand.append(guardian(52))
        names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        names.append(label("Custosphera", "wz-brand-name", wrap=False))
        names.append(label(self.t["by"], "wz-brand-by", wrap=False))
        brand.append(names)
        self.sidebar.append(brand)
        self.step_rows = []
        steps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4))
        steps.add_css_class("wz-steps")
        for index, name in enumerate(self.t["steps"]):
            row = Gtk.Box(spacing=px(14))
            row.add_css_class("wz-step")
            number = label(str(index + 1), "wz-step-num", wrap=False, xalign=0.5)
            row.append(number)
            row.append(label(name, "wz-step-name", wrap=False))
            steps.append(row)
            self.step_rows.append((row, number))
        self.sidebar.append(steps)
        self.sidebar.append(Gtk.Box(vexpand=True))
        power = Gtk.Box(spacing=px(8))
        power.add_css_class("wz-power")
        for key, command, name in (("power_off", "poweroff", "system-shutdown-symbolic"),
                                   ("restart", "reboot", "system-reboot-symbolic")):
            button = Gtk.Button()
            content = Gtk.Box(spacing=px(8))
            content.append(icon(name, 16))
            content.append(Gtk.Label(label=self.t[key]))
            button.set_child(content)
            button.add_css_class("wz-ghost")
            button.connect("clicked", lambda _b, c=command: subprocess.run(["systemctl", c], check=False))
            power.append(button)
        self.sidebar.append(power)

        for name in STEPS + ("done", "failed", "unsupported"):
            old = self.stack.get_child_by_name(name)
            if old is not None:
                self.stack.remove(old)
        for name in ("unsupported",) if self.refused else STEPS[:5]:
            self.stack.add_named(getattr(self, f"page_{name}")(), name)
        self.back.set_label(self.t["back"])

    def page(self, title, body=None):
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        outer.add_css_class("wz-page")
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(16), halign=Gtk.Align.CENTER)
        column.set_size_request(px(WIDTH), -1)
        outer.append(column)
        scroller.set_child(outer)
        if title:
            column.append(label(title, "wz-title"))
        if body:
            column.append(label(body, "wz-subtitle", chars=70))
        return scroller, column

    def card(self, title=None):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(10))
        box.add_css_class("wz-card")
        if title:
            box.append(label(title, "wz-card-title"))
        return box

    def go(self, index):
        """Open one step, or the refusal when the computer is not supported."""
        if self.refused:
            self.show_refusal()
        else:
            self.open_step(index)

    def observe_again(self, observed):
        """Take a new reading of the computer. When it crosses the line
        between supported and not, the pages change with it."""
        before = self.refused
        self.observed = self.protect_medium(observed)
        self.test_line.set_visible(self.observed["unsupported_test"])
        if before or self.refused:
            self.build()
            self.go(0)
            self.poll()

    def open_step(self, index):
        index = max(0, min(index, len(STEPS) - 1))
        if STEPS[index] == "network" and self.step != index:
            self.wifi_signature = None
            self.request_scan()
        if STEPS[index] == "disk":
            self.refresh_disks()
        if STEPS[index] == "summary":
            self.stack.remove(self.stack.get_child_by_name("summary"))
            self.stack.add_named(self.page_summary(), "summary")
        if STEPS[index] == "account" and "password" in self.entries:
            first = "user" if not self.values["user"].strip() else "password"
            GLib.timeout_add(320, lambda: (self.entries[first].grab_focus(), GLib.SOURCE_REMOVE)[1])
        self.step = index
        self.stack.set_visible_child_name(STEPS[index])
        for position, (row, number) in enumerate(self.step_rows):
            for css in ("current", "done"):
                row.remove_css_class(css)
            if position < index:
                row.add_css_class("done")
                number.set_text("✓")
            else:
                number.set_text(str(position + 1))
            if position == index:
                row.add_css_class("current")
        self.update_actions()

    def update_actions(self):
        name = STEPS[self.step]
        self.actions.get_parent().set_visible(name != "install" and not self.refused)
        self.back.set_visible(0 < self.step < len(STEPS) - 1)
        self.next.remove_css_class("wz-danger")
        if name == "welcome":
            self.next.set_label(self.t["start"])
        elif name == "summary":
            self.next.set_label(self.t["install"])
            self.next.add_css_class("wz-danger")
        else:
            self.next.set_label(self.t["next"])
        problem = self.problem(name)
        self.next.set_sensitive(problem is None)
        self.hint.set_text(problem if isinstance(problem, str) else "")

    def problem(self, name):
        """None when the step can be left forward, else a hint (or True for no hint)."""
        if name == "welcome":
            return self.hardware_problem()
        if name == "network":
            return None if self.online else True
        if name == "disk":
            if self.disk_path and self.disk_eligible(self.disk_path):
                return None
            notice = "disk_scan_failed" if self.scan_failed else self.disk_notice
            return self.t[notice] if notice else True
        if name == "account":
            key = self.answer_problem(confirm=False)
            return None if key is None else (self.t[key] if self.typed() else True)
        if name == "summary":
            if self.scan_wanted != self.scan_answered:
                # Its answer may change the disk, or the verdict on the computer.
                return self.t["summary_scanning"]
            if not self.online:
                return self.t["summary_offline"]
            if self.answer_problem(confirm=True) is not None:
                return self.t["summary_type"] if not self.confirm_matches() else True
            return None
        return True

    def advance(self, _button=None):
        if self.problem(STEPS[self.step]) is not None:
            return
        if STEPS[self.step] == "summary":
            self.begin_install()
        else:
            self.go(self.step + 1)

    # ---- unsupported computer -------------------------------------------------

    def show_refusal(self):
        if self.stack.get_child_by_name("unsupported") is None:
            self.build()
        self.step = 0
        self.disk_path = None
        self.disk_evidence = None
        self.confirmed_plan = None
        # Nothing typed before the refusal waits behind it for another reading.
        self.forget_secrets()
        self.stack.set_visible_child_name("unsupported")
        self.update_actions()

    def problem_text(self, problem):
        """The reason and the advice, in the current language."""
        names = self.t["device"]
        values = {
            "label": problem.get("label"), "labels": ", ".join(problem.get("labels", ())),
            "devices": "; ".join(names[item["kind"]].format(id=item["id"]) for item in problem.get("devices", ())),
        }
        if problem["id"] == "memory_small":
            size = problem["size_bytes"]
            values["size"] = f"{size // 2**20} MiB" if size % 2**30 else f"{size // 2**30} GiB"
            values["minimum"] = f"{MIN_MEMORY_BYTES // 2**30} GiB"
        elif problem["id"] == "disk_small":
            values["minimum"] = human_size(MIN_DISK_BYTES, self.lang)
        return tuple(text.format(**values) for text in self.t["unsupported"][problem["id"]])

    def page_unsupported(self):
        """Why this computer is refused and what to do. Its only action reads
        the computer again; nothing here may open a step by itself."""
        scroller, column = self.page(None)
        column.append(icon("dialog-warning-symbolic", 56, "wz-failed-icon"))
        problems = hardware_support(self.observed)["problems"]
        blamed = any(problem["id"] not in UNREAD for problem in problems)
        column.append(label(self.t["unsupported_title" if blamed else "unchecked_title"], "wz-hero-title", xalign=0.5))
        column.append(label(self.t["unsupported_written" if self.wrote else "unsupported_body"], "wz-hero-body", xalign=0.5, chars=64))
        texts = [self.problem_text(problem) for problem in problems]
        advice = list(dict.fromkeys(text for _reason, text in texts))
        known = self.observed["host_profile"]
        if known and known["candidates"]:
            labels = ", ".join(item["label"] for item in known["candidates"])
            advice.append(self.t["unsupported_list"].format(labels=labels))
        if not self.wrote:
            advice.append(self.t["unsupported_leave"])
        for title, lines in (("unsupported_why", [reason for reason, _advice in texts]), ("unsupported_do", advice)):
            card = self.card(self.t[title])
            for line in lines:
                card.append(label(line, "wz-row-text", chars=80))
            column.append(card)
        again = Gtk.Button(label=self.t["check_again"], halign=Gtk.Align.CENTER)
        again.add_css_class("wz-secondary")
        again.connect("clicked", lambda _b: self.refresh_disks(rediscover=True))
        column.append(again)
        column.append(self.language_choice())
        return scroller

    # ---- welcome ------------------------------------------------------------

    def hardware_problem(self):
        missing = []
        if not self.observed["firmware"]["uefi"]:
            missing.append(self.t["no_uefi"])
        if not self.observed["cpu"]["virtualization_flag"]:
            missing.append(self.t["no_virt"])
        return self.t["check_failed"].format(what=", ".join(missing)) if missing else None

    def page_welcome(self):
        scroller, column = self.page(None)
        column.set_halign(Gtk.Align.CENTER)
        column.set_valign(Gtk.Align.CENTER)
        column.add_css_class("wz-welcome")
        column.append(guardian(168))
        column.append(label(self.t["welcome_title"], "wz-hero-title", xalign=0.5))
        column.append(label(self.t["tagline"], "wz-hero-tagline", xalign=0.5))
        column.append(label(self.t["welcome_body"], "wz-hero-body", xalign=0.5, chars=64))
        column.append(self.language_choice())
        chips = Gtk.Box(spacing=px(10), halign=Gtk.Align.CENTER)
        chips.add_css_class("wz-chips")
        memory = self.observed.get("memory", {}).get("total_bytes")
        checks = (
            (self.t["check_uefi"], bool(self.observed["firmware"]["uefi"])),
            (self.t["check_virt"], bool(self.observed["cpu"]["virtualization_flag"])),
        )
        if isinstance(memory, int):
            gib = round(memory / 2**30)
            checks += ((self.t["check_memory"].format(size=f"{gib} GB"), True),)
        for text, ok in checks:
            chip = Gtk.Box(spacing=px(8))
            chip.add_css_class("wz-chip")
            chip.add_css_class("ok" if ok else "bad")
            chip.append(icon("object-select-symbolic" if ok else "dialog-warning-symbolic", 14))
            chip.append(Gtk.Label(label=text))
            chips.append(chip)
        column.append(chips)
        return scroller

    def language_choice(self):
        languages = Gtk.Box(spacing=0, halign=Gtk.Align.CENTER)
        languages.add_css_class("wz-segmented")
        group = None
        for code, name in (("it", "Italiano"), ("en", "English")):
            button = Gtk.ToggleButton(label=name, active=self.lang == code)
            if group:
                button.set_group(group)
            group = group or button
            button.connect("toggled", self.choose_language, code)
            languages.append(button)
        return languages

    def choose_language(self, button, code):
        if button.get_active() and code != self.lang:
            self.lang = code
            GLib.idle_add(self.relanguage)

    def relanguage(self):
        self.build()
        self.go(self.step)
        return GLib.SOURCE_REMOVE

    # ---- network ------------------------------------------------------------

    def page_network(self):
        scroller, column = self.page(self.t["network_title"], self.t["network_body"])
        status = Gtk.Box(spacing=px(16))
        status.add_css_class("wz-card")
        status.add_css_class("wz-status")
        self.net_icon = icon("network-offline-symbolic", 28, "wz-status-icon")
        status.append(self.net_icon)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        self.net_title = label("", "wz-status-title")
        self.net_detail = label("", "wz-muted")
        text.append(self.net_title)
        text.append(self.net_detail)
        status.append(text)
        column.append(status)

        wifi = self.card()
        header = Gtk.Box(spacing=px(10))
        header.append(label(self.t["wifi_title"], "wz-card-title", wrap=False))
        self.scan_spinner = Gtk.Spinner()
        header.append(self.scan_spinner)
        self.scan_label = label("", "wz-muted", wrap=False)
        header.append(self.scan_label)
        header.append(Gtk.Box(hexpand=True))
        refresh = Gtk.Button()
        refresh.set_child(icon("view-refresh-symbolic", 16))
        refresh.set_tooltip_text(self.t["wifi_refresh"])
        refresh.add_css_class("wz-icon-button")
        refresh.connect("clicked", lambda _b: self.request_scan())
        header.append(refresh)
        wifi.append(header)
        self.wifi_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.wifi_list.add_css_class("wz-list")
        self.wifi_list.connect("row-activated", self.wifi_row_activated)
        wifi.append(self.wifi_list)
        self.wifi_join = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        join = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(8))
        join.add_css_class("wz-join")
        self.join_title = label("", "wz-field")
        join.append(self.join_title)
        line = Gtk.Box(spacing=px(10))
        self.join_password = Gtk.PasswordEntry(show_peek_icon=True, hexpand=True)
        self.join_password.connect("activate", lambda _e: self.join_network())
        line.append(self.join_password)
        self.join_button = Gtk.Button(label=self.t["wifi_connect"])
        self.join_button.add_css_class("wz-primary")
        self.join_button.add_css_class("wz-compact")
        self.join_button.connect("clicked", lambda _b: self.join_network())
        line.append(self.join_button)
        join.append(line)
        self.join_status = label("", "wz-join-status")
        join.append(self.join_status)
        self.wifi_join.set_child(join)
        wifi.append(self.wifi_join)
        column.append(wifi)
        self.wifi_signature = None
        self.show_network()
        return scroller

    def poll(self):
        """Every few seconds: Internet reachability, and the Wi-Fi state on the
        connection step. The work runs off the interface thread."""
        if self.refused or STEPS[self.step] == "install" or self.stack.get_visible_child_name() in {"done", "failed"}:
            return GLib.SOURCE_CONTINUE
        self.polls += 1
        want_wifi = STEPS[self.step] == "network" and self.wifi is not None

        def work():
            online = self.deps["online"](2)
            state = None
            if want_wifi:
                try:
                    state = self.wifi.state()
                    if (state["powered"] and not state["scanning"] and not state["connected"]
                            and self.polls % 4 == 0):
                        self.wifi.scan()
                except (GLib.Error, OSError):
                    # iwd is not on the bus: start it once, then report no adapter
                    # until it answers.
                    if not self.iwd_started:
                        self.iwd_started = True
                        subprocess.run(["systemctl", "start", "iwd.service"], capture_output=True, check=False)
                    state = {"adapter": False, "powered": False, "scanning": False,
                             "connected": None, "networks": []}
            GLib.idle_add(self.polled, online, state)

        Thread(target=work, daemon=True).start()
        return GLib.SOURCE_CONTINUE

    def polled(self, online, state):
        self.online = online
        if state is not None:
            self.wifi_state = state
        self.show_network()
        self.update_actions()
        return GLib.SOURCE_REMOVE

    def request_scan(self):
        if self.wifi is None:
            return

        def work():
            try:
                self.wifi.scan()
            except (GLib.Error, OSError):
                pass
            GLib.timeout_add(600, lambda: (self.poll(), GLib.SOURCE_REMOVE)[1])

        Thread(target=work, daemon=True).start()

    def show_network(self):
        if not hasattr(self, "net_title"):
            return
        state = self.wifi_state or {}
        if self.online is None:
            self.net_icon.set_from_icon_name("network-wired-acquiring-symbolic")
            self.net_title.set_text(self.t["checking"])
            self.net_detail.set_text("")
        elif self.online:
            via_wifi = state.get("connected")
            self.net_icon.set_from_icon_name("network-wireless-signal-excellent-symbolic" if via_wifi
                                             else "network-wired-symbolic")
            self.net_title.set_text(self.t["online"])
            self.net_detail.set_text(self.t["online_wifi"].format(name=via_wifi) if via_wifi
                                     else self.t["online_wired"])
        else:
            self.net_icon.set_from_icon_name("network-offline-symbolic")
            self.net_title.set_text(self.t["offline"])
            self.net_detail.set_text(self.t["offline_hint"])
        for css in ("ok", "bad"):
            self.net_icon.remove_css_class(css)
        if self.online is not None:
            self.net_icon.add_css_class("ok" if self.online else "bad")

        scanning = bool(state.get("scanning")) or self.wifi_state is None
        self.scan_spinner.set_spinning(scanning and self.wifi is not None)
        self.scan_label.set_text(self.t["wifi_scanning"] if scanning and self.wifi is not None else "")
        if self.wifi is None or (self.wifi_state is not None and not state.get("adapter")):
            signature = ("none",)
        elif self.wifi_state is not None and not state.get("powered"):
            signature = ("off",)
        else:
            signature = tuple((n["name"], n["type"], n["connected"], run.signal_bars(n["dbm"]))
                              for n in state.get("networks", ())[:16]) or ("empty", scanning)
        if signature == self.wifi_signature:
            return
        self.wifi_signature = signature
        while row := self.wifi_list.get_first_child():
            self.wifi_list.remove(row)
        if signature == ("none",):
            self.wifi_list.append(self.message_row("network-wireless-disabled-symbolic", self.t["wifi_none"]))
            return
        if signature == ("off",):
            row = self.message_row("network-wireless-disabled-symbolic", self.t["wifi_off"])
            turn_on = Gtk.Button(label=self.t["wifi_on"])
            turn_on.add_css_class("wz-secondary")
            turn_on.add_css_class("wz-compact")
            turn_on.connect("clicked", self.power_on_wifi)
            row.get_child().append(turn_on)
            self.wifi_list.append(row)
            return
        if signature[0] == "empty":
            self.wifi_list.append(self.message_row("network-wireless-acquiring-symbolic",
                                                   self.t["wifi_scanning"] if scanning else self.t["wifi_empty"]))
            return
        for network in state["networks"][:16]:
            self.wifi_list.append(self.network_row(network))

    def message_row(self, icon_name, text):
        row = Gtk.ListBoxRow(activatable=False, selectable=False)
        box = Gtk.Box(spacing=px(14))
        box.add_css_class("wz-row")
        box.append(icon(icon_name, 20, "wz-muted-icon"))
        box.append(label(text, "wz-muted"))
        box.get_last_child().set_hexpand(True)
        row.set_child(box)
        return row

    def network_row(self, network):
        row = Gtk.ListBoxRow(activatable=not network["connected"])
        row.network = network
        box = Gtk.Box(spacing=px(14))
        box.add_css_class("wz-row")
        bars = run.signal_bars(network["dbm"])
        level = ("none", "weak", "ok", "good", "excellent")[bars]
        box.append(icon(f"network-wireless-signal-{level}-symbolic", 20))
        name = label(network["name"], "wz-row-title", wrap=False)
        name.set_ellipsize(Pango.EllipsizeMode.END)
        name.set_hexpand(True)
        box.append(name)
        if network["connected"]:
            tag = label(self.t["wifi_connected"], "wz-tag", "ok", wrap=False)
            box.append(tag)
        if network["type"] == "open":
            box.append(label(self.t["wifi_open"], "wz-muted", wrap=False))
        else:
            box.append(icon("network-wireless-encrypted-symbolic", 16, "wz-muted-icon"))
        row.set_child(box)
        return row

    def power_on_wifi(self, _button):
        def work():
            try:
                self.wifi.power_on()
                time.sleep(1.5)
                self.wifi.scan()
            except (GLib.Error, OSError):
                pass
            GLib.idle_add(lambda: (self.poll(), GLib.SOURCE_REMOVE)[1])

        Thread(target=work, daemon=True).start()

    def wifi_row_activated(self, _listbox, row):
        network = getattr(row, "network", None)
        if network is None or network["connected"] or self.wifi_busy:
            return
        self.wifi_target = network
        if network["type"] == "open" or network.get("known"):
            self.wifi_join.set_reveal_child(False)
            self.join_network()
            return
        self.join_title.set_text(self.t["wifi_password_for"].format(name=network["name"]))
        self.join_status.set_text("")
        self.join_password.set_text("")
        self.wifi_join.set_reveal_child(True)
        self.join_password.grab_focus()
        self.reveal_join()

    def reveal_join(self):
        scroller = self.stack.get_child_by_name("network")

        def bottom():
            adjustment = scroller.get_vadjustment()
            adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
            return GLib.SOURCE_REMOVE

        GLib.timeout_add(320, bottom)

    def join_network(self):
        network = self.wifi_target
        if network is None or self.wifi_busy:
            return
        secret = self.join_password.get_text() if network["type"] == "psk" else ""
        if network["type"] == "psk" and not network.get("known") and len(secret) < 8:
            self.join_status.set_text(self.t["wifi_short"])
            return
        self.wifi_busy = True
        self.join_button.set_sensitive(False)
        register = getattr(self.wifi, "register_agent", None)
        if register is not None:
            register()  # here, on the main loop's thread, where iwd's requests arrive
        self.join_status.set_text(self.t["wifi_connecting"].format(name=network["name"]))

        def work():
            try:
                self.wifi.connect(network, secret)
                ok = True
            except (GLib.Error, OSError, ValueError):
                ok = False
            GLib.idle_add(done, ok)

        def done(ok):
            self.wifi_busy = False
            self.join_button.set_sensitive(True)
            if ok:
                self.join_password.set_text("")
                self.wifi_join.set_reveal_child(False)
                self.wifi_signature = None
            else:
                self.wifi_join.set_reveal_child(True)
                self.join_title.set_text(self.t["wifi_password_for"].format(name=network["name"]))
                self.join_status.set_text(self.t["wifi_failed"].format(name=network["name"]))
                self.join_password.grab_focus()
                self.reveal_join()
            self.poll()
            return GLib.SOURCE_REMOVE

        Thread(target=work, daemon=True).start()

    # ---- disk ---------------------------------------------------------------

    def protect_medium(self, observed: dict) -> dict:
        """Also exclude the boot disk found by findmnt, even if lsblk missed its mount."""
        boot = self.boot_disk()
        if not boot or not observed["storage"]:
            return observed
        return {**observed, "storage": [
            {**disk, "live_medium": True} if disk["path"] == boot else disk for disk in observed["storage"]
        ]}

    def disks(self):
        return [disk for disk in self.observed.get("storage") or [] if internal_disk(disk)]

    def disk_findings(self, path):
        try:
            preview = plan(self.observed, PROFILE, "iso", path)
        except ValueError:
            return {"unknown"}
        return set(preview["capabilities"]["storage"]["findings"])

    def disk_eligible(self, path):
        return not self.refused and self.disk_findings(path) <= WIPEABLE

    def selected_disk(self):
        return next((disk for disk in self.observed.get("storage") or [] if disk["path"] == self.disk_path), None)

    def page_disk(self):
        scroller, column = self.page(self.t["disk_title"], self.t["disk_body"])
        holder = self.card()
        self.disk_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.disk_list.add_css_class("wz-list")
        self.disk_list.add_css_class("wz-disks")
        self.disk_list.connect("row-selected", self.disk_selected)
        holder.append(self.disk_list)
        column.append(holder)
        rescan = Gtk.Button(halign=Gtk.Align.START)
        content = Gtk.Box(spacing=px(8))
        content.append(icon("view-refresh-symbolic", 16))
        content.append(Gtk.Label(label=self.t["disk_rescan"]))
        rescan.set_child(content)
        rescan.add_css_class("wz-secondary")
        rescan.add_css_class("wz-compact")
        rescan.connect("clicked", lambda _b: self.refresh_disks(rediscover=True))
        column.append(rescan)
        self.fill_disks()
        return scroller

    def refresh_disks(self, rediscover=False, then=None):
        """Fill the disk list; with `rediscover`, from a new reading of the
        computer taken off the interface thread. `then` receives that reading
        (None when it failed) instead of the usual redraw."""
        if not rediscover:
            self.fill_disks()
            return
        if self.installing:
            return
        self.scan_wanted += 1
        number = self.scan_wanted
        self.update_actions()

        def work():
            try:
                observed = self.deps["rediscover"]()
            except (OSError, ValueError):
                observed = None
            GLib.idle_add(done, observed)

        def done(observed):
            if number != self.scan_wanted:
                # A newer scan was asked for since: this answer is old.
                return GLib.SOURCE_REMOVE
            self.scan_answered = number
            if self.installing:
                # The worker reads the computer itself before the wipe: no
                # answer may replace the progress page or the last one.
                return GLib.SOURCE_REMOVE
            if observed is not None:
                self.scan_failed = False
                self.observe_again(observed)
            if then is not None:
                then(observed)
                return GLib.SOURCE_REMOVE
            if self.refused:
                return GLib.SOURCE_REMOVE
            if observed is None:
                # No reading: the last one may no longer be true.
                self.scan_failed = True
                self.drop_choice()
            elif self.disk_path and self.selected_disk() != self.disk_evidence:
                # Another disk, or the same one changed, at the chosen path.
                self.disk_notice = "disk_changed"
                self.drop_choice()
            self.fill_disks()
            if self.stack.get_visible_child_name() == "summary":
                # The answer came after the summary opened: its tick no longer
                # counts, so the page is drawn again from this reading.
                self.confirmed_plan = None
                self.open_step(STEPS.index("summary"))
            self.update_actions()
            return GLib.SOURCE_REMOVE

        Thread(target=work, daemon=True).start()

    def drop_choice(self):
        """Forget the chosen disk and its tick; past the disk step, go back to it."""
        self.disk_path = None
        self.disk_evidence = None
        self.confirmed_plan = None
        if self.step > STEPS.index("disk"):
            self.open_step(STEPS.index("disk"))

    def fill_disks(self):
        if not hasattr(self, "disk_list"):
            return
        while row := self.disk_list.get_first_child():
            self.disk_list.remove(row)
        if self.scan_failed:
            self.disk_list.append(self.message_row("dialog-warning-symbolic", self.t["disk_scan_failed"]))
            return
        disks = self.disks()
        if not disks:
            self.disk_list.append(self.message_row("drive-harddisk-symbolic", self.t["disk_none"]))
        selected = None
        for disk in disks:
            row = self.disk_row(disk)
            self.disk_list.append(row)
            if disk["path"] == self.disk_path and row.get_activatable():
                selected = row
        if selected is not None:
            self.disk_list.select_row(selected)
        elif self.disk_path and not any(d["path"] == self.disk_path for d in disks):
            self.disk_path = None

    def disk_row(self, disk):
        findings = self.disk_findings(disk["path"])
        eligible = findings <= WIPEABLE
        model, transport = self.describe(disk["path"])
        row = Gtk.ListBoxRow(activatable=eligible, selectable=eligible)
        row.disk_path = disk["path"]
        box = Gtk.Box(spacing=px(16))
        box.add_css_class("wz-row")
        box.add_css_class("wz-disk")
        solid = transport == "nvme" or "nvme" in disk["path"]
        box.append(icon("drive-harddisk-solidstate-symbolic" if solid else "drive-harddisk-symbolic", 32,
                        "wz-disk-icon"))
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2), hexpand=True)
        title = label(model or self.t["disk_generic"], "wz-row-title", wrap=False)
        title.set_ellipsize(Pango.EllipsizeMode.END)
        text.append(title)
        name = disk["path"].removeprefix("/dev/")
        details = [name, human_size(disk["size_bytes"], self.lang)]
        if transport:
            details.append({"nvme": "NVMe", "sata": "SATA", "ata": "SATA", "virtio": "VirtIO"}.get(
                transport, transport.upper()))
        text.append(label(" · ".join(details), "wz-muted", wrap=False))
        box.append(text)
        if "in_use" in findings:
            tag = ("disk_in_use", "off")
        elif {"insufficient_capacity", "below_minimum_capacity"} & findings:
            tag = ("disk_small", "off")
        elif not eligible:
            tag = ("disk_unknown", "off")
        else:
            contents = disk_contents(disk)
            tag = (contents, "ok" if contents == "disk_empty" else "warn")
        tags = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4), valign=Gtk.Align.CENTER)
        tags.append(label(self.t[tag[0]], "wz-tag", tag[1], wrap=False, xalign=1.0))
        if eligible and tag[0] != "disk_empty":
            tags.append(label(self.t["disk_will_erase"], "wz-muted", "wz-small", wrap=False, xalign=1.0))
        box.append(tags)
        row.set_child(box)
        if not eligible:
            row.add_css_class("wz-disabled")
        return row

    def disk_selected(self, _listbox, row):
        if row is not None and getattr(row, "disk_path", None):
            self.disk_path = row.disk_path
            self.disk_evidence = deepcopy(self.selected_disk())
            self.disk_notice = None
            self.confirmed_plan = None
        self.update_actions()

    # ---- account ------------------------------------------------------------

    def typed(self):
        return any(self.values[key] for key in ("password", "passphrase"))

    def forget_secrets(self):
        """Empty every password and passphrase, in the answers and in the fields."""
        for key in SECRETS:
            self.values[key] = ""
            entry = self.entries.get(key)
            if entry is not None:
                entry.set_text("")

    def answer_problem(self, confirm):
        disk = self.disk_path or ""
        confirmation = disk if not confirm else (disk if self.confirm_matches() else "")
        v = self.values
        root, root2 = (v["password"], v["password2"]) if v["same_root"] else (v["root"], v["root2"])
        return run.answer_problem(disk, confirmation, v["passphrase"], v["passphrase2"],
                                  v["user"].strip(), v["password"], v["password2"], root, root2)

    def confirm_matches(self):
        return (self.confirmed_plan is not None
                and self.confirmed_plan["capabilities"]["storage"]["evidence"]["path"] == self.disk_path)

    def field(self, box, caption, key, secret=True):
        box.append(label(caption, "wz-field"))
        entry = Gtk.PasswordEntry(show_peek_icon=True) if secret else Gtk.Entry()
        entry.set_text(self.values[key])
        entry.connect("changed", self.value_changed, key)
        entry.connect("activate", self.field_activated, key)
        box.append(entry)
        self.entries[key] = entry
        return entry

    def field_activated(self, _entry, key):
        """Enter moves to the next field to fill, and leaves the page from the last."""
        order = ["user", "password", "password2"]
        if not self.values["same_root"]:
            order += ["root", "root2"]
        order += ["passphrase", "passphrase2"]
        for following in order[order.index(key) + 1:] if key in order else []:
            if following in self.entries:
                self.entries[following].grab_focus()
                return
        self.advance()

    def value_changed(self, entry, key):
        self.values[key] = entry.get_text()
        if key.startswith("passphrase") and hasattr(self, "strength_bar"):
            score = passphrase_strength(self.values["passphrase"])
            self.strength_bar.set_value(score)
            self.strength_label.set_text(self.t["strength"][score] if self.values["passphrase"] else "")
        self.update_actions()

    def page_account(self):
        scroller, column = self.page(self.t["account_title"], self.t["account_body"])
        columns = Gtk.Box(spacing=px(18), homogeneous=True)
        account = self.card(self.t["user_card"])
        self.field(account, self.t["user"], "user", secret=False)
        self.field(account, self.t["password"], "password")
        self.field(account, self.t["repeat"], "password2")
        same = Gtk.CheckButton(label=self.t["same_root"], active=self.values["same_root"])
        same.add_css_class("wz-check")
        account.append(same)
        root_box = Gtk.Revealer(reveal_child=not self.values["same_root"])
        root_fields = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(10))
        self.field(root_fields, self.t["root_password"], "root")
        self.field(root_fields, self.t["repeat"], "root2")
        root_box.set_child(root_fields)
        account.append(root_box)

        def toggled(button):
            self.values["same_root"] = button.get_active()
            root_box.set_reveal_child(not button.get_active())
            self.update_actions()

        same.connect("toggled", toggled)
        columns.append(account)

        crypt = self.card(self.t["crypt_card"])
        crypt.append(label(self.t["crypt_body"], "wz-muted", chars=44))
        self.field(crypt, self.t["passphrase"], "passphrase")
        self.field(crypt, self.t["repeat"], "passphrase2")
        meter = Gtk.Box(spacing=px(12))
        self.strength_bar = Gtk.LevelBar(min_value=0, max_value=4, hexpand=True,
                                         mode=Gtk.LevelBarMode.DISCRETE)
        self.strength_bar.add_css_class("wz-strength")
        self.strength_label = label("", "wz-muted", wrap=False)
        meter.append(self.strength_bar)
        meter.append(self.strength_label)
        crypt.append(meter)
        score = passphrase_strength(self.values["passphrase"])
        self.strength_bar.set_value(score)
        self.strength_label.set_text(self.t["strength"][score] if self.values["passphrase"] else "")
        keyboard = Gtk.Box(spacing=px(8))
        keyboard.append(icon("input-keyboard-symbolic", 16, "wz-muted-icon"))
        keyboard.append(label(self.t["keyboard"], "wz-muted", "wz-small"))
        crypt.append(keyboard)
        columns.append(crypt)
        column.append(columns)
        return scroller

    # ---- summary ------------------------------------------------------------

    def page_summary(self):
        scroller, column = self.page(self.t["summary_title"], self.t["summary_body"])
        disk = self.selected_disk()
        name = self.disk_path.removeprefix("/dev/") if self.disk_path else "?"
        model = self.describe(self.disk_path)[0] if self.disk_path else ""
        disk_text = f"{model or self.t['disk_generic']} ({name}, {human_size(disk['size_bytes'], self.lang)})" \
            if disk else name
        rows = self.card()
        state = self.wifi_state or {}
        network = (self.t["online_wifi"].format(name=state["connected"]) if state.get("connected")
                   else self.t["online_wired"]) if self.online else self.t["offline"]
        for icon_name, key, value in (
            ("drive-harddisk-symbolic", "summary_disk", disk_text),
            ("security-high-symbolic", "summary_what", self.t["summary_what_value"]),
            ("avatar-default-symbolic", "summary_account",
             self.t["summary_account_value"].format(user=self.values["user"].strip())),
            ("network-wireless-symbolic", "summary_network", network),
            ("preferences-desktop-locale-symbolic", "summary_locale", self.t["summary_locale_value"]),
        ):
            row = Gtk.Box(spacing=px(14))
            row.add_css_class("wz-summary-row")
            row.append(icon(icon_name, 20, "wz-muted-icon"))
            caption = label(self.t[key], "wz-muted", wrap=False)
            caption.set_size_request(px(170), -1)
            row.append(caption)
            value_label = label(value, "wz-row-text", "wz-strong")
            value_label.set_hexpand(True)
            row.append(value_label)
            rows.append(row)
        column.append(rows)
        warning = Gtk.Box(spacing=px(14))
        warning.add_css_class("wz-warning")
        warning.append(icon("dialog-warning-symbolic", 22))
        warning.append(label(self.t["summary_warning"].format(disk=disk_text), "wz-warning-text"))
        column.append(warning)
        confirm = self.card()
        # Capture what this page shows, including the attachment and partition tree.
        preview = plan(self.observed, PROFILE, "iso", self.disk_path) if disk else None
        check = Gtk.CheckButton(label=self.t["summary_confirm"].format(name=disk_text))
        check.add_css_class("wz-confirm")
        check.set_active(self.confirm_matches())

        def toggled(button):
            self.confirmed_plan = preview if button.get_active() else None
            self.update_actions()

        check.connect("toggled", toggled)
        confirm.append(check)
        column.append(confirm)
        GLib.timeout_add(320, lambda: (check.grab_focus(), GLib.SOURCE_REMOVE)[1])
        return scroller

    # ---- installation -------------------------------------------------------

    def begin_install(self):
        if self.refused:
            self.show_refusal()
            return
        if self.problem("summary") is not None:
            return
        confirmed = self.confirmed_plan
        self.confirmed_plan = None
        # The summary waited for the newest scan, and none starts from here
        # on: whatever still answers belongs to an older question.
        self.installing = True
        v = dict(self.values)
        user = v["user"].strip()
        root = v["password"] if v["same_root"] else v["root"]
        # A Retry types them again: no field shows what no answer holds.
        self.forget_secrets()
        needs_wipe = confirmed["capabilities"]["storage"]["evidence"]["contains_layout"]
        self.install_state = {"started": time.monotonic(), "completed": set(), "current": None,
                              "failed": None, "lines": [], "packages_total": 0, "downloaded": 0,
                              "installed": 0, "wipe": needs_wipe, "warnings": [], "error": None}
        self.stack.add_named(self.page_install(), "install")
        self.step = STEPS.index("install")
        self.stack.set_visible_child_name("install")
        for position, (row, number) in enumerate(self.step_rows):
            row.remove_css_class("current")
            if position < self.step:
                row.add_css_class("done")
                number.set_text("✓")
        self.step_rows[self.step][0].add_css_class("current")
        self.update_actions()
        GLib.timeout_add(500, self.tick)
        Thread(target=self.install_worker, args=(confirmed, user, v["passphrase"], root, v["password"]),
               daemon=True).start()

    def page_install(self):
        scroller, column = self.page(self.t["install_title"], self.t["install_body"])
        progress = self.card()
        top = Gtk.Box(spacing=px(12))
        self.percent = label("0 %", "wz-percent", wrap=False)
        top.append(self.percent)
        top.append(Gtk.Box(hexpand=True))
        self.elapsed = label("", "wz-muted", wrap=False)
        top.append(self.elapsed)
        progress.append(top)
        self.bar = Gtk.ProgressBar()
        self.bar.add_css_class("wz-progress")
        progress.append(self.bar)
        self.phase_rows = {}
        phases = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        phases.add_css_class("wz-phases")
        names = (["wipe"] if self.install_state["wipe"] else []) + [name for name, _ in PHASES]
        for name in names:
            row = Gtk.Box(spacing=px(14))
            row.add_css_class("wz-phase")
            slot = Gtk.Stack()
            slot.set_size_request(px(20), px(20))
            slot.add_named(label("•", "wz-pending-dot", wrap=False, xalign=0.5), "pending")
            spinner = Gtk.Spinner(spinning=True)
            slot.add_named(spinner, "running")
            slot.add_named(icon("object-select-symbolic", 18, "wz-done-icon"), "done")
            slot.add_named(icon("dialog-error-symbolic", 18, "wz-failed-icon"), "failed")
            row.append(slot)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0, hexpand=True)
            title = label(self.t["phases"][name], "wz-phase-title", wrap=False)
            detail = label("", "wz-muted", "wz-small", wrap=False)
            text.append(title)
            text.append(detail)
            row.append(text)
            phases.append(row)
            self.phase_rows[name] = (row, slot, detail)
        progress.append(phases)
        column.append(progress)
        expander = Gtk.Expander(label=self.t["details"])
        expander.add_css_class("wz-details")
        self.log_view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                                     wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.log_view.add_css_class("wz-log")
        log_scroll = Gtk.ScrolledWindow(min_content_height=180, max_content_height=220)
        log_scroll.set_child(self.log_view)
        expander.set_child(log_scroll)
        column.append(expander)
        return scroller

    def phase_order(self):
        return list(self.phase_rows)

    def current_phase(self):
        state = self.install_state
        if state["current"] in {"wipe", "finish"}:
            return state["current"]
        return STAGE_PHASE.get(state["current"] or "", "wipe" if state["wipe"] else "prepare")

    def fraction(self):
        """Weighted progress over the phases, with package counts inside the
        long download-and-install phase."""
        state = self.install_state
        order = self.phase_order()
        current = self.current_phase()
        total = sum(WEIGHTS[name] for name in order)
        done = 0.0
        for name in order:
            if name == current:
                if name == "packages" and state["packages_total"]:
                    share = 0.45 * min(1, state["downloaded"] / state["packages_total"]) \
                        + 0.55 * min(1, state["installed"] / state["packages_total"])
                    done += WEIGHTS[name] * share
                elif name in STAGE_PHASE.values():
                    stages = dict(PHASES)[name]
                    share = len(state["completed"] & set(stages)) / max(1, len(stages))
                    done += WEIGHTS[name] * share
                break
            done += WEIGHTS[name]
        return min(0.99, done / total) if current != "done" else 1.0

    def tick(self):
        if not hasattr(self, "install_state") or self.stack.get_visible_child_name() != "install":
            return GLib.SOURCE_REMOVE
        state = self.install_state
        self.elapsed.set_text(self.t["elapsed"].format(time=format_elapsed(time.monotonic() - state["started"])))
        current = self.current_phase()
        order = self.phase_order()
        position = order.index(current) if current in order else 0
        for index, name in enumerate(order):
            _row, slot, detail = self.phase_rows[name]
            slot.set_visible_child_name("done" if index < position else
                                        "running" if index == position else "pending")
            self.phase_rows[name][0].remove_css_class("active")
            if index == position:
                self.phase_rows[name][0].add_css_class("active")
            if name == "packages" and state["packages_total"]:
                counted = min(state["packages_total"], state["installed"] or state["downloaded"])
                detail.set_text(self.t["packages_detail"].format(done=counted, total=state["packages_total"]))
        # The bar never moves back, whatever the estimate does.
        fraction = max(self.fraction(), state.get("shown", 0.0))
        state["shown"] = fraction
        self.bar.set_fraction(fraction)
        self.percent.set_text(f"{round(fraction * 100)} %")
        return GLib.SOURCE_CONTINUE

    def on_event(self, event):
        GLib.idle_add(self.apply_event, event)

    def apply_event(self, event):
        state = self.install_state
        if event["state"] == "started":
            state["current"] = event["stage"]
        elif event["state"] == "completed":
            state["completed"].add(event["stage"])
        else:
            state["failed"] = event["stage"]
        return GLib.SOURCE_REMOVE

    def on_line(self, line):
        GLib.idle_add(self.apply_line, line)

    def apply_line(self, line):
        state = self.install_state
        if match := PACKAGES_TOTAL.match(line):
            total = int(match.group(1))
            # Small transactions (the keyring, a helper tool) are not the system.
            if total >= max(MIN_SYSTEM_PACKAGES, state["packages_total"]):
                state.update(packages_total=total, downloaded=0, installed=0)
        elif PACKAGE_DOWNLOAD.search(line):
            state["downloaded"] += 1
        elif match := PACKAGE_INSTALL.match(line):
            state["installed"] = max(state["installed"], int(match.group(1)))
        if line.strip():
            buffer = self.log_view.get_buffer()
            buffer.insert(buffer.get_end_iter(), line[:200] + "\n")
            if buffer.get_line_count() > 400:
                start = buffer.get_start_iter()
                buffer.delete(start, buffer.get_iter_at_line(buffer.get_line_count() - 400)[1])
            self.log_view.scroll_to_iter(buffer.get_end_iter(), 0, False, 0, 1)
        return GLib.SOURCE_REMOVE

    def install_worker(self, confirmed: dict, user: str, passphrase: str, root: str, password: str) -> None:
        deps = self.deps
        state = self.install_state
        # The wipe is the first write. Compare the summary with a fresh scan
        # while the original partition layout is still available. A reading
        # that stops the installation goes to the wizard with the failure.
        observed = None
        try:
            observed = self.protect_medium(deps["rediscover"]())
            support = hardware_support(observed)
            if not installable(support):
                reasons = " ".join(self.problem_text(problem)[0] for problem in support["problems"])
                GLib.idle_add(self.install_failed, self.t["failed_support"].format(reason=reasons), observed)
                return
            target = review_target(confirmed, observed, erase_confirmed=True)
        except (ValueError, OSError):
            GLib.idle_add(self.install_failed, self.t["failed_target"], observed)
            return
        # The bootstrap asks this too, but only after the wipe.
        try:
            deps["idle"]()
        except run.TargetBusy as busy:
            message = self.t["failed_busy" if busy.commands else "failed_mounts"]
            GLib.idle_add(self.install_failed, message.format(commands="; ".join(busy.commands)))
            return
        path = target["target"]
        verified = confirmed
        if state["wipe"]:
            GLib.idle_add(self.set_current, "wipe")
            try:
                deps["wipe"](path, path, expected=confirmed["capabilities"]["storage"]["evidence"])
                self.wrote = True
            except run.TargetChanged:
                GLib.idle_add(self.install_failed, self.t["failed_target"])
                return
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                self.wrote = True  # a failed command may already have written
                GLib.idle_add(self.install_failed, self.t["failed_wipe"].format(reason=error))
                return
        try:
            if state["wipe"]:
                observed = self.protect_medium(deps["rediscover"]())
                verified = plan(observed, PROFILE, "iso", path)
            if review_bootstrap(verified, observed) != target:
                raise ValueError("The selected disk changed after the wipe.")
        except (ValueError, OSError) as error:
            GLib.idle_add(self.install_failed, self.t["failed_plan"].format(reason=error))
            return
        self.wrote = True
        GLib.idle_add(self.set_current, "check-privileges")

        def on_exit(code):
            if code != 0:
                # The bootstrap has released what it recorded as its own.
                # Anything else still mounted or open is not this run's.
                GLib.idle_add(self.install_failed, None)
                return
            GLib.idle_add(self.set_current, "finish")
            try:
                state["warnings"] = deps["finalize"](user, log_path=installer.log_path, lang=self.lang)
            except (OSError, ValueError, subprocess.SubprocessError):
                state["warnings"] = ["repository_failed"]
            if not deps["release"]():
                state["warnings"].append("release_failed")
            # bootctl leaves the firmware alone inside arch-chroot: make the
            # new disk a boot entry, first in the order.
            if deps["boot_entry"](path) is None:
                state["warnings"].append("boot_entry_failed")
            GLib.idle_add(self.install_done, user)

        installer = deps["installer"](verified, path, user, passphrase, root, password,
                                      self.on_event, self.on_line, on_exit)
        installer.start()

    def set_current(self, name):
        self.install_state["current"] = name
        return GLib.SOURCE_REMOVE

    def result_page(self, name, icon_name, css, title, body):
        old = self.stack.get_child_by_name(name)
        if old is not None:
            self.stack.remove(old)
        scroller, column = self.page(None)
        column.set_halign(Gtk.Align.CENTER)
        column.set_valign(Gtk.Align.CENTER)
        column.add_css_class("wz-result")
        if icon_name:
            column.append(icon(icon_name, 72, css))
        else:
            column.append(guardian(104))
        column.append(label(title, "wz-hero-title", xalign=0.5))
        if body:
            column.append(label(body, "wz-hero-body", xalign=0.5, chars=64))
        self.stack.add_named(scroller, name)
        return column

    def install_done(self, user):
        self.step_rows[-1][0].remove_css_class("current")
        self.step_rows[-1][0].add_css_class("done")
        self.step_rows[-1][1].set_text("✓")
        column = self.result_page("done", None, "", self.t["done_title"], self.t["done_body"])
        steps = self.card()
        automatic = not {"repository_failed", "repository_missing", "home_missing"} & set(
            self.install_state["warnings"])
        for index, text in enumerate(self.t["done_steps" if automatic else "done_steps_manual"], start=1):
            row = Gtk.Box(spacing=px(14))
            row.add_css_class("wz-row")
            row.append(label(str(index), "wz-step-num", "wz-done-num", wrap=False, xalign=0.5))
            row.append(label(text.format(user=user), "wz-row-text"))
            steps.append(row)
        column.append(steps)
        for key in self.install_state["warnings"]:
            column.append(label(self.t[key], "wz-warning-text", xalign=0.5))
        restart = Gtk.Button(label=self.t["restart_now"], halign=Gtk.Align.CENTER)
        restart.add_css_class("wz-primary")
        disk = self.disk_path

        def restart_now(_button):
            # Once, the firmware starts the new disk even with the stick in.
            self.deps["boot_next"](disk)
            subprocess.run(["systemctl", "reboot"], check=False)

        restart.connect("clicked", restart_now)
        column.append(restart)
        self.stack.set_visible_child_name("done")
        return GLib.SOURCE_REMOVE

    def install_failed(self, message, observed=None):
        self.installing = False
        if observed is not None:
            # What the worker read counts from here on: on a computer it
            # found unsupported no disk is eligible, whatever was read before.
            self.observed = observed
        state = self.install_state
        phase = self.current_phase()
        body = message or self.t["failed_body"].format(phase=self.t["phases"].get(phase, phase).lower())
        column = self.result_page("failed", "dialog-error-symbolic", "wz-failed-icon",
                                  self.t["failed_title"], body)
        buffer = self.log_view.get_buffer() if hasattr(self, "log_view") else None
        if buffer is not None and buffer.get_char_count():
            tail = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False).splitlines()[-8:]
            log = label("\n".join(tail), "wz-log-tail")
            log.set_selectable(True)
            column.append(log)
        retry = Gtk.Button(label=self.t["retry"], halign=Gtk.Align.CENTER)
        retry.add_css_class("wz-primary")

        def reopen(observed):
            if observed is None:
                retry.set_sensitive(True)
            else:
                self.go(STEPS.index("disk"))

        def again(_button):
            # The disk step opens from the new reading, never before it.
            self.disk_path = None
            self.confirmed_plan = None
            retry.set_sensitive(False)
            self.refresh_disks(rediscover=True, then=reopen)

        retry.connect("clicked", again)
        column.append(retry)
        state["error"] = body
        self.stack.set_visible_child_name("failed")
        return GLib.SOURCE_REMOVE


def screen_scale(display):
    """1 for a 1366x768 screen, in quarter steps from 0.75 (1024x768) up to 2:
    the live session has no output scaling of its own."""
    monitors = display.get_monitors()
    if monitors.get_n_items() == 0:
        return 1.0
    geometry = monitors.get_item(0).get_geometry()
    ratio = min(geometry.height / 768, geometry.width / 1366)
    return max(0.75, min(2.0, int(ratio * 4) / 4))


def install_css(display):
    text = Path(__file__).with_suffix(".css").read_text()
    if SCALE != 1.0:
        text = re.sub(r"(?<![\w.#])(\d+(?:\.\d+)?)px", lambda m: f"{float(m.group(1)) * SCALE:g}px", text)
    css = Gtk.CssProvider()
    css.load_from_string(text)
    Gtk.StyleContext.add_provider_for_display(display, css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)


def launch(observed, **dependencies):
    if not Gtk.init_check() or Gdk.Display.get_default() is None:
        raise OSError("Cannot open a Wayland or X11 display.")
    settings = Gtk.Settings.get_default()
    if settings is not None:
        settings.set_property("gtk-application-prefer-dark-theme", True)
    global SCALE
    SCALE = screen_scale(Gdk.Display.get_default())
    install_css(Gdk.Display.get_default())
    application = Gtk.Application(application_id="org.doppiari.Custosphera.Installer")
    application.connect("activate", lambda app: Wizard(app, observed, **dependencies).present())
    return application.run([])
