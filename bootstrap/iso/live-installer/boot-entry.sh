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
title="Custosphera - installazione (sviluppo, non firmata)"
options="quiet loglevel=3 rd.udev.log_level=3 systemd.show_status=false rd.systemd.show_status=false"
if (( $# == 2 )); then
	title="Custosphera - PROVA, hardware non supportato"
	options+=" custosphera.unsupported=test"
fi
sed -i -E "s/^title .*/title    $title/; s/^(options .*)\$/\1 $options/" "$1"
