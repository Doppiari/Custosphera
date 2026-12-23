# The host's lock screen and a guest's copy of it looked the same

Found on 2026-12-19 by reading the code; not observed on a laptop.

## What was wrong

The threat model said that the host asks for a password only in its own
operation window, and only while the keyboard shows the Host colour. The host
also asks on its lock screen, in a terminal that runs `sudo`, and in the
polkit agent's window.

The lock screen mattered most. A fullscreen guest can draw one, and the
product's own guests run the same locker. While the host was locked over a
window that reaches a Machine, the accent service kept that Machine's colour
on the keyboard, because the keyboard can still be seen. Once the fullscreen
ring goes a few seconds after it appeared, the real lock and a drawn one had
the same sign: the guest's colour and no ring. The written rule did not help
either: it would have forbidden unlocking the host.

## Fix

In focus-trust, while `hyprlock` or `swaylock` runs, the service gives the
operator's own keyboard colours back, whatever is behind the lock, and
returns to the focused window's answer after the unlock. Its record for the
shell says `session-locked`, so the fullscreen ring is not let go on the
strength of a keyboard that shows nothing. Panels that are only off keep the
network's colour. The rule is now the other way round, for a keyboard in
focus-trust that works: never type a host password under a Machine's network
colour, nor at a lock screen with a ring
([ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md)).

The first version of this had two holes, found by replaying a broker that
refuses. One refused write left the network's colour on the real lock for a
minute, the wait meant for a keyboard that is not there; the service now asks
again after half a second, and at least every five. After the unlock, or a
change of network, a refused write left the operator's or the old colour on
the keyboard while the record still said that it followed the window, so the
ring could go. The record now says `keyboard-behind` until the colour is
written. Neither makes the colour a proof: it is a reason to stop.

A third was in the shell, closed on 2026-12-22. It reads the record every 15
seconds, so a lock and unlock between two readings left it with the
confirmation from before the lock. If the first write after the unlock was
refused, the guest came back fullscreen with the operator's colours on the
keyboard and no ring. The lock notice, which the shell already got to
close its dialogs, now ends that confirmation. The notice comes before the
locker runs, so a record written in the five seconds after it does not count
either.

## Regression proof

`check_covered` in `tests/focus_provenance_accent_contract.py`: over a window
on `dev` the keyboard shows the operator's colours while locked and `dev`
again after the unlock, also while the window keeps changing its application
name, and while the broker refuses once, stays away, or was away before. Against
the previous service: `locked the keyboard record says (True, 'focus-trust')`.
`check_keyboard_status` refuses the colour of a new network for half a minute.

A check that replays the end of the service,
`tests/focus_accent_self_update_contract.py`, had read the lock state of the
host it ran on. Nothing depended on it until the keyboard did, and then it
failed on a locked workstation; it now brings its own, like the others.

Open: how the real lock looks on the Nitro, and that Super+N does nothing
there. Acceptance group 12 asks both.
