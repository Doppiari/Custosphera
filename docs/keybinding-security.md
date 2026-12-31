# HyperLab keybinding security

Keyboard ownership is a security boundary.

HyperLab deliberately assigns different compositor namespaces to host and
guest systems:

- host Sway and host Hyprland use `SUPER`;
- managed Linux guests use `ALT`;
- Looking Glass retains `RightCtrl` as its transport escape key.

The guest namespace is deliberately different even though Looking Glass
captured-input mode inhibits host shortcuts. Namespace separation remains a
defence-in-depth property for focus transitions, recovery paths and future
transport changes.

Six host keys are taken even while a guest viewer holds the keyboard or
inhibits shortcuts. Five are the laptop's own volume up, volume down, mute,
brightness up and brightness down, pressed alone: the speakers and the panel
belong to the host, and `ALT` with the volume keys still reaches the guest.
The sixth is `SUPER + N`, "Show networks" under Hyprland
([ADR 0077](adr/0077-every-window-wears-its-network.md)). It only shows the
host ring around a focused fullscreen window and the network of every other
visible window on its border, and changes nothing, so a fullscreen guest
cannot keep the operator from asking the host where the focus is. A
fullscreen window without the focus, on a second output, gets neither: it
has no border, and the ring is drawn for the focused window only. Give it
the focus to see whose it is.

## The report key

`SUPER + Print` keeps what the operator sees when something looks wrong
([the shell's description](hyperlab-shell.md)): a photograph of the screen,
one typed line, and what the shell and the colour service said at that
moment. It is a host key like the other three `Print` keys and does not pass
a guest's grab. It reads; it changes nothing on the host and starts nothing
in a Machine.

What it writes stays on the host: one private directory per report under
`~/.local/state/hyperlab/reports/`, never the clipboard, never the network.
The written state names whose the focused window is, in the shell's fixed
words, and never its title. The photograph does show the screen as it was,
so a report is as private as the screen. Escape at the prompt keeps
nothing. Old reports are never deleted for the operator; at 200 the key
refuses and says why.

## Fullscreen history

On 2026-09-04 several transport-oriented fullscreen bindings were explored,
including F11 and modifier/F11 variants. Those experiments were removed after
the input experiments were closed. The guest source was restored to its public
local fullscreen baseline.

The current separation milestone does not revive those rejected experiments.
It moves the guest local compositor namespace from `SUPER` to `ALT`, therefore
guest fullscreen becomes `Alt+F` while host fullscreen remains `Super+F`.

## Complete cheatsheets

The future HyperLab cheatsheet is generated from the binding model rather than
maintained as an independent handwritten list.

"Complete" is scope-sensitive:

- the host operator view may describe the complete authorized host binding set;
- a guest view contains every effective binding authorized for that guest, but
  no host or hypervisor control-plane information.

Guest exposure is default-deny. Guest-facing artifacts may consume only
`guest-local` and explicitly reviewed `transport-safe` entries. Host-only,
privileged, recovery-sensitive and hypervisor-internal entries are forbidden.

The guest view must not reveal host paths, other-domain inventory, host network
topology, privileged routes, VFIO internals, Ly/session internals or unrelated
trust metadata.

A generated cheatsheet must therefore satisfy both correctness and
information-boundary contracts before it can be installed.

The host sheet exists: `SUPER + F1` opens it in the launcher, from
`HostKeys.qml`. `tests/host_key_sheet_contract.py` compares it with the
host Hyprland bindings in both directions, so a host key cannot exist off
the sheet and the sheet cannot promise a key that is not bound. It lists
host keys only; each guest keeps its own sheet on `ALT + H`.
