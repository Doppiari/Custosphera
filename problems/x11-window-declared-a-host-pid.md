# An X11 window could borrow the PID of a host terminal

Found by review of the detected-transport resolver (ADR 0039, amendment of
2026-11-30), on reading, before it reached Nitro.

- The focus snapshot gave the resolver the compositor's PID for the
  focused window and nothing else about it.
- For an XWayland window that PID is the client's own `_NET_WM_PID`
  property: Hyprland and Sway have no connection credentials for one X11
  client among many behind the same Xwayland server.
- An X11 window forwarded from a guest (`ssh -X` to a dirty Machine) could
  therefore name the PID of a host Foot running a proven SSH session to a
  more trusted Machine, and read that Machine's network. The registered
  path had the same weakness for the PID of a registered viewer.

## Cause

The resolver treated every PID as one the kernel vouches for. Only a
Wayland client's PID comes from its socket.

## Fix

The compositor adapter adds `xwayland` to the focus snapshot, from
Hyprland's `xwayland` field or Sway's `shell`. It fails closed: only
Hyprland's `false` or Sway's `xdg_shell` clears it, and `ShellState`,
`focus_accent.py` and the resolver take a surface without the flag, or
with a null one, as X11. For an X11
surface the resolver consults neither the registry nor detection and
answers Unknown with `transport_refusal: x11-pid-unverifiable`.

## Test

`tests/surface_provenance_contract.py` resolves the PID of a Foot with a
proven SSH session to sid, and of a registered Looking Glass client, with
`xwayland: true`, without the flag and with a null one: each reads
Unknown. `verify_x11_flag` in
`tests/surface_provenance_runtime_binding_contract.py` runs the real adapter
on Hyprland and Sway snapshots with the flag true, false, missing and
malformed. `tests/bar_core_focus_contract.py` feeds the shell a snapshot
without the flag, with it, and with a string, and
`tests/focus_provenance_accent_contract.py` checks what the accent service
forwards. The catalogue in `tests/MUTATIONS.md` records each break.
