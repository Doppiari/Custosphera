#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Custosphera live medium: install the signed GTK payload and open the
# graphical installer as root, with the Italian keyboard layout.
set -euo pipefail
share=/usr/share/custosphera-live-preview
serial() { [[ -c /dev/ttyS0 ]] && echo "$1" > /dev/ttyS0 || true; }
[[ $(findmnt -rn -o FSTYPE --mountpoint /run/archiso/cowspace) == tmpfs ]]
mount -o remount,size=2G /run/archiso/cowspace
serial CUSTOSPHERA_GRAPHICAL_AUTO_START
cat > /run/custosphera-preview-pacman.conf <<'CONF'
[options]
Architecture = auto
SigLevel = Required DatabaseOptional
LocalFileSigLevel = Required
CONF
if [[ ! -e /run/custosphera-payload-installed ]]; then
    pacman --config /run/custosphera-preview-pacman.conf -U --noconfirm --noprogressbar --needed \
        "$share"/packages/*.pkg.tar.zst
    touch /run/custosphera-payload-installed
fi
loadkeys it || true
getent group seat >/dev/null || groupadd --system seat
pgrep -x seatd >/dev/null || { SEATD_VTBOUND=0 seatd -g seat & }
for _ in {1..20}; do [[ -S /run/seatd.sock ]] && break; sleep 1; done
[[ -S /run/seatd.sock ]]
install -d -m0700 /run/user/0
# seatd is not bound to a VT, so the kernel console would still receive the
# keystrokes typed into the installer: tty1's root shell would run them. Stop
# that shell and park the console on an unused VT with its keyboard off.
release_console() {
    systemctl stop getty@tty1.service || true
    chvt 7
    python3 -c 'import fcntl, os
fd = os.open("/dev/tty7", os.O_RDWR | os.O_NOCTTY)
fcntl.ioctl(fd, 0x4B45, 4)  # KDSKBMODE K_OFF
fcntl.ioctl(fd, 0x4B3A, 1)  # KDSETMODE KD_GRAPHICS'
}
restore_console() {
    python3 -c 'import fcntl, os
fd = os.open("/dev/tty7", os.O_RDWR | os.O_NOCTTY)
fcntl.ioctl(fd, 0x4B3A, 0)  # KD_TEXT
fcntl.ioctl(fd, 0x4B45, 3)  # K_UNICODE' || true
    chvt 1 || true
    systemctl start getty@tty1.service || true
}
release_console
trap restore_console EXIT
# A closed window opens again; three crashes in a row hand the screen back
# to the root console.
failures=0
while (( failures < 3 )); do
    env CUSTOSPHERA_LIVE=1 LIBSEAT_BACKEND=seatd WLR_RENDERER=pixman GDK_BACKEND=wayland \
        GSK_RENDERER=cairo XDG_RUNTIME_DIR=/run/user/0 XKB_DEFAULT_LAYOUT=it LANG=it_IT.UTF-8 \
        dbus-run-session -- cage -- python3 -B "$share/tools/installation_plan.py" --installer &
    child=$!
    for _ in {1..20}; do
        if [[ -S /run/user/0/wayland-0 ]]; then serial CUSTOSPHERA_GRAPHICAL_AUTO_WAYLAND; break; fi
        kill -0 "$child" 2>/dev/null || break
        sleep 1
    done
    if wait "$child"; then failures=0; else failures=$((failures + 1)); fi
    serial "CUSTOSPHERA_GRAPHICAL_EXIT_$failures"
    sleep 1
done
