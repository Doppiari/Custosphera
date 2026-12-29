# ADR 0059 - Record the remaining visible name migration

Status: Proposed.

The owner requires Custosphera across current product surfaces, including the
installer, Ly, guest, native and fallback shell surfaces, generated files and
current documentation. The inventory below is the migration baseline. Keep
existing saved session choices readable while migrating internal identifiers,
keep Hyprland as the fresh default, and preserve Sway as the second choice.
Follow the [naming and appearance acceptance rows](../roadmap.md#naming-sessions-and-appearance).
Ly accent selection is a separate installer preference with per-laptop
suggestions, a free choice of colour and persistence after reboot and upgrade.
Its storage and renderer must remain independent of Sphere identity and
enforcement.

## Context

QML-owned shell labels and CLI help/version read the shared product identity.
Other visible surfaces still display the previous name, including reasons
supplied to the native Machines pane by its bridge. They are visible product
surfaces, not internal identifiers. Their migration needs their deployment
and runtime readers to consume the shared identity as well.

The product documentation contract forbade every old product word except the
history sentence. That also rejected an accurate description of the session
labels actually installed in Ly. Replacing those labels with generic prose
hid an unfinished migration and made the README less useful at login.

## Decision

Proposed: retain the existing surfaces inventoried below for now and list
each one in an open release-roadmap item. Keep the physical presentation
gate open. The software checkbox covers QML-owned labels/titles, CLI
help/version and application names in the three host theme, keyboard and
fallback-bar notification helpers. It excludes bridge-provided reasons,
operation terminals, lock and guest login labels, helper diagnostics, vault dialogs,
guest notifications and CLI runtime diagnostics; the visible migration remains
incomplete.

Read the CLI identity only while formatting help or executing `--version`.
Invalid display input refuses those presentations with exit 2 and no fallback
name. It must not block command dispatch, including `panic engage`, `panic
status` or `panic restore`: emergency stop cannot depend on a cosmetic file.
The bounded ASCII identity grammar remains unchanged. A proposed spelling
outside it refuses help/version, shell identity, focus and host notifications
until the readers are updated together; it does not disable CLI operations.
Product identity is display input, not a policy authority.

Keep the same byte grammar and path refusals in every reader. Python preserves
line endings with `newline=""`; Bash uses a function-local `LC_ALL=C` so ranges
do not widen under a language locale. The shell replaces its unguarded
FileView identity read with the existing compositor adapter's fixed,
read-only `product-identity` route. That route accepts no arguments or paths,
needs no active compositor, and reuses the focus reader's leaf/parent,
regular-file and readable-mode checks. Its internal `--document` mode returns
the exact validated bytes, including their original line ending. Every Bash
reader retains the same function body; notification/focus callers keep the
name-only result. Explicit mode bits are intended to refuse zero-mode files
even when the execution identity could otherwise read them; that behavior is
not verified here. Normal-user fixtures cannot distinguish this guard from
the kernel's permission refusal. QML retains its grammar and publishes identity
only after a successful normal bridge exit. Failed startup or reading leaves
identity empty. This adds one short-lived bridge process at shell startup and
no deployment path. QML
still cannot start an interpreter or bypass the existing provenance bridge.
No reader supplies a default name. The shared fixture table checks LF, CRLF,
no newline, lone CR, accented words, malformed/duplicate fields, extra lines,
NUL bytes, long fields and missing, unreadable, nonregular or redirected paths.
Bash runs the table under C and every installed UTF-8 locale. The contract
requires at least one non-C UTF-8 locale whose unguarded Bash ranges accept
an accented word; C/C.utf8 alone refuses verification rather than hiding
an unexercised widening case.

## Host login and saved sessions

The Host login title is `Custosphera` and the initial information line is
`by Doppiari`. The two entries are `Custosphera Hyprland` and `Custosphera Sway`.
The product test checks the static defaults, entry names, comments and README
against `tools/product.yml`. Login has no new runtime dependency on this file.
The only old product prose allowed in the README is the history sentence.

Ly 1.4.1 saves each user's numeric session position. In a flat directory,
atomic replacement of the two desktop files inverted their enumeration in
an isolated upgrade. The role now reads the old order before staging the
two entries in separate private directories. It stores that order explicitly
in `custom_sessions`. Later applies use this setting even if the old directory
order changes. The old flat entries remain outside discovery. Both public
and private entries keep their filenames, desktop identifiers and controller
commands. The broader [namespace transition](0062-sfere-namespace-and-release-transition.md)
remains a separate proposal.

A fresh catalog puts Hyprland first. Only the initial seed may create
`save.txt`, with `force: false`. An unknown or duplicate setting, a stock
catalog with saved preferences, an incomplete managed flat catalog or an
unexpected private entry stops migration before the discovery switch.
See the [desktop guide](../desktop.md#ly-login-appearance) for the limits
of the isolated rehearsal and the outstanding physical checks.

## The networks view

Sfere names only the networks view: the spheres are the networks Custosphera
guards. It is a view, not the product. The shell says it in the first
workspace tab, in the view's heading, in the map action of the product glyph
and in the window title `Custosphera · Sfere`. These are QML literals, and the
product contract lists each one and refuses the word in any other QML string.
The product name still never comes from a QML literal.

## Deferred surface inventory

These surfaces remain from the inventory at `db7c99b` and follow-up checks.
The contract requires each known file in the open roadmap item. Add further
discoveries to both records before closing the physical presentation gate.

- `hyperlab-control-center.desktop`: application name and keywords under
  `roles/host_desktop_sway/files/`.
- `privatestack-hyperlab-domains.py`: retained GTK Control Center title.
- `waybar.jsonc`: fallback brand and compact drawer tooltip.
- `privatestack-swaybar-status.py`: native recovery-bar brand.
- `privatestack-theme.sh`: product-wallpaper mode tooltips.
- `privatestack-controls.sh`: rofi title, entries and matching dispatch.
  These five files are under `roles/host_desktop_sway/files/`.
- `privatestack-machine-actions.py`: one bridge refusal reason under
  `roles/host_desktop_common/files/`, `invalid HyperLab checkout`. The
  command-line refusal prefix also retains the previous name. The five
  refusals about a Machine's definition that the native Machines pane
  displayed were rewritten in plain words on 2026-12-27 and no longer carry
  it.
- `privatestack-operation.py`: terminal title, reviewed-operation transcript
  header and completion text under `roles/host_desktop_common/files/`.
- `hyperlab-vault-confirm.py`: vault confirmation dialog title under
  `roles/host_vault/files/`.
- `hyperlab-clipboard-receive.py`: guest clipboard notification application
  name and refusal prefix under `roles/guest_desktop_hyprland/files/`.
- `hardware.py`: runtime reasons from `hyperlabctl doctor --hardware` under
  `tools/hyperlabctl/hyperlabctl/`, including UEFI, IOMMU, GPU, memory and
  Secure Boot diagnostics.
- `hyprlock.conf.j2`: the host lock wordmark `HyperLab` and subtitle `Platform`
  under `roles/host_desktop_hyprland/templates/`. Its deployment and label
  reader were initially deferred. The approved Guardian design replaces
  those two labels with the sleeping Guardian and preserves the lock controls.
  Since 2026-12-29 the lock shows the current name: one label under the date
  holds the `name` of `tools/product.yml`, written in the template and held
  equal to that value by the product contract. Seeing it on a locked screen
  is a physical check.
- `privatestack-shell-actions.py`: stderr carried through ShellActions into
  Diagnostics operation details under `roles/host_desktop_common/files/`.
  ShellSurfaces also retains it in failure-OSD state; the OSD displays
  `Failed` rather than the full reason:
  `HyperLab: rejected arguments for fixed action:`,
  `HyperLab: rejected unknown shell action:`,
  `HyperLab: rejected invalid argument for action:`,
  `HyperLab: rejected an application outside the reviewed catalogue or not installed:`,
  and `HyperLab: rejected unavailable or untrusted target:`.
- `privatestack-machine-provision.py`: provisioning refused, cancelled and
  stopped stderr under `roles/host_desktop_common/files/`.
- `hyperlab-gaming-mode.py`: the Gaming Mode `--help` description under
  `roles/host_gaming_mode/files/`.
- `privatestack-hyperlab-session.sh`: the manager-did-not-stop refusal under
  `roles/host_desktop_sway/files/`.
- `hyperlab-desk.py`: the guest lock-label fallback `HyperLab Workstation`
  and the desk-qualified lock label under `roles/guest_desktop_hyprland/files/`.
- `roles/guest_desktop_hyprland/tasks/main.yml`: the guest Ly
  `initial_info_text` value `HyperLab guest workstation`.
- `DesktopLayer.qml` under
  `roles/guest_desktop_hyprland/files/quickshell/hyperlab-workspace/`: guest
  idle-desktop fallback `HYPERLAB WORKSTATION` when no desk is named.
- `hyperlab-hyprland.desktop.j2` under
  `roles/guest_desktop_hyprland/templates/`: guest Ly session name
  `HyperLab Hyprland` and comment
  `Deterministic Hyprland session for the HyperLab VFIO guest`.
- `privatestack-keyboard.sh` under `roles/host_desktop_sway/files/`: stderr
  format `HyperLab: compositor rejected keyboard layout %s (index %s, order %s).`.
- `hyperlab-gaming-mode-root.py` under `roles/host_gaming_mode/files/`:
  argparse description `Root guard for HyperLab Gaming Mode`.
- `ly-guest-login.sh.j2` under `roles/guest_desktop_hyprland/templates/`:
  stderr format `HyperLab: NVIDIA DRM device did not become ready: %s`.

## Evidence and consequences

The product contract requires the exact session-label sentence, every file
in this inventory in the open roadmap item, and this bridge refusal literal
through an AST scan. The same scan checks shell-action stderr prefixes;
the guest lock-label function and guest Ly task data pin the known
lock/login strings. The rendered host hyprlock file is parsed block by
block: its texts hold the current name once, in a label of its own between
the date and the field, and neither `HyperLab`, `Sfere` nor `Platform` in
any case. Parsed host Ly defaults pin
both Host labels to the current identity. Every repository desktop source, including the guest
template, must be inventoried with its parsed Name and Comment. The QML scan
covers the host shell and guest workspace recursively, allowing exactly one
instance of the pinned guest desktop fallback in its existing file. Shell
printf tokens and the root Gaming Mode parser AST pin the additional helper
messages above. Removing an entry or adding another old-name QML string fails.
New help literals naming the old product also fail through an AST check; the two
existing literals rewritten by the CLI formatter are enumerated explicitly.
QML presentation fixtures reject old
names in evaluated text and accessibility attributes; their inert bridge data
does not verify the deferred live refusal messages. Isolated entry-point
fixtures require `panic status` to work with invalid identity while help and
version still refuse it normally.

A later visible migration must update deployment, runtime consumers, the
inventory and these narrow checks together. No Nitro or Predator visual
acceptance follows from these software results.
