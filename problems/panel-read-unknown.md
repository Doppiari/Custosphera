# The platform's own panel read Unknown

Author: [importriri](https://github.com/importriri).

Status: corrected in source and covered by the panel identity, Quickshell
runtime and focus accent contracts. The check on the Nitro with the new
resolver applied is pending.

## Symptom

On the Nitro on 2026-12-17 the panel, the main process of
`hyperlab-quickshell.service` (`org.quickshell`), read Unknown when it had
focus: light border, no grey keyboard. The refusal was `pipe-peer-unproven`
in one run and `process-tree-changed` in another.

## Root cause

A window read Host only when the resolver proved that its processes reach no
Machine: a stable process tree, every pipe and socket accounted for, twice,
within one second. The panel is the program that manages the Machines. It
starts short programs all the time (status bridges, libvirt queries), keeps a
connection to libvirt and is the parent of the consoles it opens. Each of them
spoils or fails that proof, and the 2026-12-08 exceptions for its bridges only
brought it to 34 to 38 Host answers in 40. The proof asked the wrong question:
the panel is Host because the host draws it, not because it reaches nothing.

## Fix

A window whose process runs the panel program is judged by the panel's
identity alone ([ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md),
amendment of 2026-12-18): the user manager names that very process the main
process of the installed unit, with no drop-in and no reload pending; the
unit, the program, the installed QML and every file the process runs code
from are root's and writable by nobody else; no loader variable or user
Quickshell configuration takes part. All of it is read again for every
answer. The answer is Host with its own reason, `host-shell-panel`, under the
one-second bound every Host window has; anything missing reads Unknown,
`panel-identity-unproven`. Other windows, the consoles the panel opens
included, keep the proof they had.

## Regression proof

`tests/shell_panel_identity_contract.py` reads the installed panel Host with
busy children and while programs start and end during the answer, without a
scan of the process table; it reads Unknown for a program with the panel's
class and title, quiet or not, a second Quickshell, a user drop-in, a pending reload, a
QML file or library someone else may write, a loader variable, a user
Quickshell configuration and a replaced process; and the SSH terminal, SPICE
console and Looking Glass client the panel opens keep their networks.
