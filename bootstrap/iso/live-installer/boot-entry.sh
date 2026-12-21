#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Name the boot menu entry Custosphera and start the kernel quietly, so the
# screen goes from the menu to the installer without boot messages.
#
#   boot-entry.sh ENTRY [--unsupported-test]
#
# --unsupported-test is for a virtual machine's medium: the installer then
# goes on on a computer it does not support, and says so in red on every page.
set -euo pipefail
(( $# == 1 )) || [[ $# -eq 2 && $2 == --unsupported-test ]] || {
	echo "usage: boot-entry.sh ENTRY [--unsupported-test]" >&2
	exit 2
}
# The entry must come in clean: one title line and one options line that the
# substitution below rewrites, and no test option yet. Otherwise an ordinary
# medium could inherit the option under an ordinary title.
mapfile -t lines < "$1" || exit 1
titles=0 option_lines=0
for line in "${lines[@]}"; do
	read -r key _ <<< "$line"
	if [[ $key == title ]]; then
		[[ $line == "title "* ]] || { echo "boot-entry.sh: unexpected title line in $1" >&2; exit 1; }
		(( ++titles ))
	elif [[ $key == options ]]; then
		[[ $line == "options "* ]] || { echo "boot-entry.sh: unexpected options line in $1" >&2; exit 1; }
		(( ++option_lines ))
	fi
	[[ $line != *custosphera.unsupported* ]] || {
		echo "boot-entry.sh: $1 already names the test option" >&2
		exit 1
	}
done
(( titles == 1 && option_lines == 1 )) || {
	echo "boot-entry.sh: $1 needs exactly one title and one options line" >&2
	exit 1
}
title="Custosphera - installazione (sviluppo, non firmata)"
options="quiet loglevel=3 rd.udev.log_level=3 systemd.show_status=false rd.systemd.show_status=false"
if (( $# == 2 )); then
	title="Custosphera - PROVA, hardware non supportato"
	options+=" custosphera.unsupported=test"
fi
sed -i -E "s/^title .*/title    $title/; s/^(options .*)\$/\1 $options/" "$1"
