#!/usr/bin/env bash
set -euo pipefail

# privatestack-screenshot [full|region] [archive|choose]
#   A picture of the screen among the pictures, and on the clipboard.
#
# privatestack-screenshot report
#   What looks wrong, kept on the host: the picture, one line from the
#   operator and what the shell and the colour service said at that moment,
#   in a directory of their own. Nothing goes to the clipboard and nothing
#   is sent anywhere.

mode="${1:-full}"
choose="${2:-archive}"
runtime_dir="${XDG_RUNTIME_DIR:-/tmp}"

readonly report_limit=200
# Each read of the state may take this long. A program that does not stop
# when it is asked to is killed a second later.
readonly -a bounded=(timeout --kill-after=1 2)
readonly colour_unit=hyperlab-focus-accent.service
# The one place where the host records which checkout it runs.
readonly checkout_pointer="${HYPERLAB_CHECKOUT_POINTER:-/etc/hyperlabctl/checkout}"

tmp=""
staging=""
cleanup() {
    [[ -z ${tmp} ]] || rm -f -- "${tmp}"
    [[ -z ${staging} ]] || rm -rf -- "${staging}"
}
trap cleanup EXIT

usage() {
    printf 'usage: %s [full|region] [archive|choose]\n       %s report\n' "$0" "$0" >&2
    exit 2
}

# One fixed question to the shell. A shell that is missing, or that does
# not answer in time, tells nothing, and the report goes on without it.
ask_shell() {
    "${bounded[@]}" qs -c hyperlab ipc call "$@" </dev/null 2>/dev/null
}

# report.json from what was read. A fact that was not read is not in the
# environment. Only named fields in their fixed shapes are kept: whatever
# else an answer holds, a window title included, is left out, and an answer
# with a field in another shape is written as unknown.
write_report() {
    python3 -I -c '
import json
import os
import re
import sys

UNKNOWN = "unknown"
WORD = "[a-z0-9-]{0,64}"
PAGE = {"workspace": "[a-z-]{0,32}", "form": "[a-z-]{0,32}", "transient": "[a-z-]{0,32}"}
FOCUS = {
    "kind": "host|machine|unknown",
    "identity": "[a-z0-9-]{0,32}",
    "machine": "([A-Za-z0-9][A-Za-z0-9_.-]{0,62})?",
    "state": "loading|resolving|resolved|unresolved|unavailable",
    "reason": WORD,
    "refusal": WORD,
}


def read(name):
    value = os.environ.get(name)
    if value is None:
        return None
    return value.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def fields(name, shapes):
    try:
        answer = json.loads(read(name) or "")
    except ValueError:
        return UNKNOWN
    if not isinstance(answer, dict):
        return UNKNOWN
    kept = {}
    for field, shape in shapes.items():
        value = answer.get(field)
        if not isinstance(value, str) or re.fullmatch(shape, value) is None:
            return UNKNOWN
        kept[field] = value
    return kept


revision = (read("REPORT_REVISION") or "").strip()
colour = read("REPORT_COLOUR")
line = (read("REPORT_LINE") or "").splitlines()[:1]
report = {
    "schema": 1,
    "time": read("REPORT_TIME"),
    "line": line[0].strip()[:500] if line else "",
    "page": fields("REPORT_PAGE", PAGE),
    "revision": revision if re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", revision) else UNKNOWN,
    "focus": fields("REPORT_FOCUS", FOCUS),
    "colour_service": UNKNOWN if colour is None else [row[:1000] for row in colour.splitlines()[-20:]],
}
sys.stdout.buffer.write(json.dumps(report, indent=2, ensure_ascii=False).encode("utf-8") + b"\n")
'
}

report() {
    local state_home="${XDG_STATE_HOME:-}"
    local reports_dir=""
    local -a kept=() facts=()
    local now="" taken="" answer="" checkout="" line="" target=""
    local -i asked=0

    umask 077

    # A state directory that is not an absolute path names no place.
    [[ ${state_home} == /* ]] || state_home="${HOME}/.local/state"
    reports_dir="${state_home}/hyperlab/reports"

    # A reports directory that is redirected, someone else's or not usable
    # is refused, not replaced: the count below would say nothing about it.
    if [[ -L ${reports_dir} ]]; then
        printf 'report: %s is a link\n' "${reports_dir}" >&2
        return 1
    fi
    if [[ -e ${reports_dir} ]]; then
        if [[ ! -d ${reports_dir} || ! -O ${reports_dir} || ! -r ${reports_dir}
              || ! -w ${reports_dir} || ! -x ${reports_dir} ]]; then
            printf 'report: %s is not a directory of this user that can be used\n' "${reports_dir}" >&2
            return 1
        fi
        shopt -s nullglob
        kept=("${reports_dir}"/*/)
        shopt -u nullglob
        # Old reports are the operator's to remove: none is deleted here.
        if (( ${#kept[@]} >= report_limit )); then
            answer="${report_limit} reports are kept in ${reports_dir}."
            answer+=" Remove the ones you no longer need: none is deleted for you."
            rofi -e "${answer}" </dev/null >/dev/null \
                || printf 'report: the limit could not be shown\n' >&2
            printf 'report: %s reports are kept, remove some first\n' "${report_limit}" >&2
            return 1
        fi
    fi

    # The picture first, before anything of this helper is on the screen.
    tmp="$(mktemp --tmpdir="${runtime_dir}" hyperlab-report.XXXXXX.png)" || return 1
    grim "${tmp}" || return 1
    # The report carries this moment, in its file and in its name, however
    # long the line takes to type.
    now="$(date '+%s')" || return 1
    taken="$(date --date="@${now}" --iso-8601=seconds)" || return 1

    # Then the state, before the prompt opens: the prompt takes the focus,
    # and from then on the focused window would be the prompt itself.
    # Every answer is cut to a length that its reader is always handed,
    # whatever the program said: an answer of the shell that was cut is no
    # longer JSON, so it is written as unknown, and the report is kept.
    if answer="$(ask_shell navigate current)"; then
        facts+=("REPORT_PAGE=${answer:0:4096}")
        if answer="$(ask_shell networks focus)"; then
            facts+=("REPORT_FOCUS=${answer:0:4096}")
        fi
    fi
    if answer="$("${bounded[@]}" journalctl --user --unit "${colour_unit}" --lines 20 \
            --output short-iso --no-hostname --no-pager --quiet </dev/null 2>/dev/null)"; then
        # Twenty lines are short; the tail of something else still fits,
        # in characters of any width.
        (( ${#answer} <= 24000 )) || answer="${answer: -24000}"
        facts+=("REPORT_COLOUR=${answer}")
    fi
    if [[ -f ${checkout_pointer} && -r ${checkout_pointer} ]] \
        && checkout="$(head -n 1 -- "${checkout_pointer}")" && [[ ${checkout} == /* ]] \
        && answer="$("${bounded[@]}" git -C "${checkout}" rev-parse --verify HEAD \
            </dev/null 2>/dev/null)"; then
        facts+=("REPORT_REVISION=${answer:0:128}")
    fi

    # One line. Empty is a report. Escape (the prompt ends with 1) drops it,
    # and so does a prompt that could not ask: nothing is kept that the
    # operator did not confirm. The exit trap removes the picture, the only
    # thing written so far.
    line="$(rofi -dmenu -p 'What looks wrong?' </dev/null)" || asked=$?
    if (( asked == 1 )); then
        return 0
    elif (( asked != 0 )); then
        printf 'report: the prompt failed (%d), nothing is kept\n' "${asked}" >&2
        return 1
    fi
    (( ${#line} <= 4096 )) || line="${line:0:4096}"

    mkdir -p -- "${reports_dir}" || return 1
    chmod 0700 -- "${reports_dir}" || return 1
    # Written beside its final place and renamed once, so a directory with
    # a report's name always holds a whole report.
    staging="$(mktemp -d -- "${reports_dir}/.incoming.XXXXXX")" || return 1
    install -m 0600 -- "${tmp}" "${staging}/screen.png" || return 1
    (
        export "${facts[@]}" "REPORT_TIME=${taken}" "REPORT_LINE=${line}"
        write_report
    ) >"${staging}/report.json" || return 1
    chmod 0600 -- "${staging}/report.json" || return 1

    target="${reports_dir}/$(date --date="@${now}" '+%Y%m%d-%H%M%S')" || return 1
    if [[ -e ${target} || -L ${target} ]]; then
        target="${target}-$$"
    fi
    if [[ -e ${target} || -L ${target} ]]; then
        printf 'report: %s is already there\n' "${target}" >&2
        return 1
    fi
    mv -T -- "${staging}" "${target}" || return 1
    staging=""

    # The report is saved whether or not a shell is there to say so.
    ask_shell osd show report >/dev/null || printf 'report: saved, the shell could not say so\n' >&2
    printf '%s\n' "${target}"
}

if [[ ${mode} == report ]]; then
    [[ $# -eq 1 ]] || usage
    report
    exit
fi

pictures_dir="$(xdg-user-dir PICTURES 2>/dev/null || true)"
if [[ -z ${pictures_dir} || ${pictures_dir} != /* ]]; then
    pictures_dir="${HOME}/Pictures"
fi
archive_dir="${pictures_dir}/Screenshots"
mkdir -p -- "${archive_dir}"

tmp="$(mktemp --tmpdir="${runtime_dir}" hyperlab-screenshot.XXXXXX.png)"

case "${mode}" in
    full)
        grim "${tmp}"
        ;;
    region)
        geometry="$(slurp)" || exit 0
        grim -g "${geometry}" "${tmp}"
        ;;
    *)
        usage
        ;;
esac

timestamp="$(date '+%Y%m%d-%H%M%S')"
default_target="${archive_dir}/HyperLab-${timestamp}.png"
if [[ -e ${default_target} ]]; then
    default_target="${archive_dir}/HyperLab-${timestamp}-$$.png"
fi

target="${default_target}"
if [[ ${choose} == choose ]]; then
    target="$(printf '%s\n' "${default_target}" | rofi -dmenu -p 'Save screenshot as')"
    [[ -n ${target} ]] || exit 0
    if [[ ${target} != /* ]]; then
        target="${HOME}/${target}"
    fi
    [[ ${target} == *.png ]] || target="${target}.png"
    mkdir -p -- "$(dirname -- "${target}")"
elif [[ ${choose} != archive ]]; then
    usage
fi

install -m 0600 -- "${tmp}" "${target}"
wl-copy --type image/png <"${tmp}"
printf '%s\n' "${target}"
