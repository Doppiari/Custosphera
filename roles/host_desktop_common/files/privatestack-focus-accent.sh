#!/usr/bin/env bash
set -euo pipefail

# HyperLab focus provenance accent and trust RGB actuator.
#
#   privatestack-focus-accent run
#   privatestack-focus-accent show-networks
#
# run: runs the reviewed actuator from the HyperLab checkout, the same
# checkout whose resolver and rendered trust-model map it reads, then
# replaces itself with it so systemd supervises exactly one process. The
# actuator decides no identity: it mirrors the resolver onto the focused
# window's border and, when enabled, the resolver or the host trust claim
# onto the keyboard RGB.
#
# show-networks: the "Show networks" key. It tells the running actuator to
# put every visible window's answer on its border, and the shell to draw
# the fullscreen ring. Neither is given a value: each answers from its own
# reading of the host.

readonly pointer=/etc/hyperlabctl/checkout
readonly python=/usr/bin/python3
readonly unit=hyperlab-focus-accent.service

usage() {
    printf 'usage: privatestack-focus-accent run|show-networks\n' >&2
    exit 2
}

show_networks() {
    local failed=0
    # The service's main process only: its resolver children know no key.
    if ! /usr/bin/systemctl --user kill --kill-whom=main --signal=SIGUSR1 "${unit}"; then
        printf 'focus accent: the window borders could not be told\n' >&2
        failed=1
    fi
    if ! /usr/bin/qs -c hyperlab ipc call networks show; then
        printf 'focus accent: the shell could not be told\n' >&2
        failed=1
    fi
    return "${failed}"
}

[[ $# -eq 1 && ( $1 == run || $1 == show-networks ) ]] || usage

if [[ $1 == show-networks ]]; then
    show_networks
    exit
fi

if [[ ! -r ${pointer} ]]; then
    printf 'focus accent: %s is missing\n' "${pointer}" >&2
    exit 3
fi

checkout="$(head -n 1 "${pointer}")"
readonly checkout
readonly actuator="${checkout}/tools/focus_accent.py"

if [[ ${checkout} != /* || ! -f ${actuator} ]]; then
    printf 'focus accent: no reviewed actuator in the checkout\n' >&2
    exit 3
fi

# The key may be pressed while the actuator starts: until it listens, the
# signal is ignored, never the end of it. An ignored signal stays ignored
# across exec.
trap '' USR1

# -I ignores PYTHON* variables and the user site; -B keeps the checkout free
# of bytecode written on behalf of the session.
exec "${python}" -I -B "${actuator}" --repo "${checkout}" run
