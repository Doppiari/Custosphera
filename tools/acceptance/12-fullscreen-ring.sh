#!/usr/bin/env bash
# Group 12: the host ring around a fullscreen window (ADR 0039). Visual: the
# screenshots are reviewed after the run; the operator answers what the eye
# can tell. Nothing here needs root.
export ACCEPTANCE_GROUP=12-fullscreen-ring
# shellcheck source=tools/acceptance/lib.sh disable=SC1091
source "$(dirname "$0")/lib.sh"
acceptance_start

report "Open Looking Glass on dev-01 (hyperlabctl open looking-glass dev-01). This script waits up to 60 s for dev-01's sender to stream to it and asks nothing before."
# The stream first, then the operator, as in group 16: with no client on the
# sender the window shows dev-01's SPICE display, and on 2026-10-06 nobody
# could tell afterwards which of the two the answers were about.
if check "health is ok before the ring checks" health_ok 60; then
    # The default first: the ring comes by itself for about 3 s with its
    # label and goes while the keyboard light tells the network; Super+N
    # brings it back also while the guest viewer holds the keyboard; without
    # the keyboard light it stays, and the setting says why.
    report "Open the Control Center: Fullscreen ring must read A few seconds and Keyboard lighting focused window (change them if not). Close it."
    report "Press SUPER+F on Looking Glass, then answer."
    ask "ring comes by itself" "Did a ring in dev's colour come by itself, labelled dev-01 · Dev at the top of the screen?"
    ask "ring goes by itself" "Within about 5 seconds, did the ring go while the keyboard kept dev's colour?"
    # The keyboard can go dark by itself while nobody types, and the mouse
    # may not wake it (problems/nitro-keyboard-idle-timeout.md).
    report "Press a key, then touch neither keyboard nor mouse for 30 seconds, then press a key."
    ask "ring comes back without input" "Did the ring come back by itself after about 20 seconds, without its label, and go when you pressed the key?"
    report "Press a key, then for 3 minutes use only the mouse and watch the keyboard."
    ask "keyboard stays lit with the mouse alone" "Did the keyboard stay lit in dev's colour all the time?"
    report "Put Looking Glass in captured-input mode, so it holds the keyboard, then press SUPER+N."
    ask "Show networks passes the guest's grab" "Did the ring come back, labelled dev-01 · Dev, and go again after about 4 seconds?"
    # The host asks for its password there too, and a guest can draw the same
    # screen: a network's colour or a ring is a reason not to type it.
    # Once the host is locked nothing here can be read, so when to stop and how
    # to get back are said first.
    report "Before the next step open a second way into the host that you trust and leave it ready: a login on a text console, or an SSH session from another computer."
    report "STOP RULE for the next step. On the lock screen press Shift, look at the keyboard and the screen's edges, then press SUPER+N and look again. If the keyboard shows dev's colour, if any ring is on the screen, or if you cannot tell that it is the host's own lock, do NOT type the password: a guest can draw the same screen. End the desktop session from the second way in and write this step down as failed."
    report "Leave captured-input mode and keep Looking Glass fullscreen. With the keyboard in dev's colour press SUPER+Escape to lock the host, wait 5 seconds and look as the stop rule says. Only if the keyboard shows your own colours and no ring is on the screen, delete anything SUPER+N typed and unlock."
    ask "host lock shows no network" "While the host was locked, did the keyboard show your own colours instead of dev's, with no ring on the screen, also after SUPER+N?"
    ask "guest's colour returns after the unlock" "Within about 5 seconds of unlocking, did the keyboard show dev's colour again?"
    report "Open the Control Center, set Keyboard lighting to off, and close it."
    ask "ring stays without keyboard light" "Within about 30 seconds, is the ring back around the guest, without its label, and does it stay?"
    ask "setting says why the ring stays" "In the Control Center, does Fullscreen ring read Always, for now, with Keyboard lighting is off under it?"
    # The questions and screenshots below look at the ring's colour, so it
    # stays for the rest of this group.
    report "Set Keyboard lighting back to focused window, then set Fullscreen ring to Always (set it back to A few seconds at the end)."
    ask "ring around the fullscreen guest" "Is there a 4 px ring in dev's colour around the screen?"
    screenshot "fullscreen guest with ring"
    ask "clicks reach the guest at the edges" "Do clicks at the screen edges reach the guest?"
    # A plain terminal the host reads through, reaching no Machine, is Host:
    # no ring (operator rule of 2026-11-25, on evidence at most 1 s old).
    report "Now open a plain terminal (foot, not a managed ssh window) and make it fullscreen."
    ask "no ring around the idle fullscreen host terminal" "Is there no ring at all around the idle fullscreen terminal?"
    screenshot "idle fullscreen host terminal without a ring"
    # An ssh waiting on a ProxyCommand that never connects has no proven
    # destination: the ring must come within a second, in the plain text
    # tone of the bar's Not verified (never amber), and persist.
    # Nothing leaves the host.
    report "In that terminal run: ssh -o ProxyCommand='sleep 120' unproven-host   (it waits and never connects). Check the ring within a second of starting it and again after 3 s."
    ask "warning ring around the fullscreen terminal" "Is there a 4 px ring in the plain text colour, not amber and not dev's colour, labelled Not verified, around the fullscreen terminal?"
    screenshot "fullscreen terminal with warning ring"
    # A window that has read Unknown for a while is asked about every 3 s, so
    # the ring may take that long to go.
    report "Press Ctrl+C in the terminal."
    ask "no ring once the unproven ssh ends" "Within about 3 seconds of Ctrl+C, is the ring gone again?"
    # ADR 0039 asks for the ring over a fullscreen SPICE console as well: the
    # host names that window from virt-viewer's registered surface, not from
    # Looking Glass.
    report "Leave fullscreen, close the terminal, close Looking Glass (the console and the client use dev-01's one SPICE server), then open dev-01's console (hyperlabctl open console dev-01) and press SUPER+F on it."
    ask "ring around the fullscreen SPICE console" "Is there a 4 px ring in dev's colour around the fullscreen console?"
    screenshot "fullscreen SPICE console with ring"
    report "Leave fullscreen and close the console."
else
    grep -Fx "$NO_CLIENT" "$EVIDENCE/health-is-ok-before-the-ring-checks.log" | sed 's/^/      /' \
        | tee -a "$REPORT" >&2
    report "STOPPED: dev-01's stream is not healthy, so no question was asked."
fi
rollback "systemctl --user restart hyperlab-quickshell.service   (if the ring covers or flickers)"
rollback "Control Center: Fullscreen ring back to A few seconds, Keyboard lighting back to focused window"
acceptance_end
