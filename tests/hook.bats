#!/usr/bin/env bats
# Protocol tests for the gpu_handoff qemu hook. The hook is invoked
# DIRECTLY (not via bash): the executable bit is part of the contract.

setup() {
    TESTDIR="$(mktemp -d)"
    export GPU_HANDOFF_ROTATION="${TESTDIR}/rotation"
    export GPU_HANDOFF_DOMAINS="${TESTDIR}/domains"
    export GPU_HANDOFF_MANAGED_DIR="${TESTDIR}/domains.d"
    export GPU_HANDOFF_STATE_DIR="${TESTDIR}/state"
    mkdir -m 0755 "${GPU_HANDOFF_MANAGED_DIR}"
    SOURCE_HOOK="${BATS_TEST_DIRNAME}/../roles/gpu_handoff/files/qemu"
    HOOK="${TESTDIR}/qemu"
    export XML_HELPER="${TESTDIR}/xml-preflight.py"
    export XML_POLICY="${TESTDIR}/looking-glass.json"
    # Only installed paths and the fixture's uid differ from production.
    python - "${SOURCE_HOOK}" "${HOOK}" "${XML_HELPER}" "${XML_POLICY}" <<'PYTHON'
import os
import sys
from pathlib import Path
source, hook, helper, policy = map(Path, sys.argv[1:])
# A literal that is not substituted would make the copy run the installed
# helper or policy instead of this tree's: refuse to set up rather than run.
text = source.read_text()
for installed in ('/etc/gpu-handoff/xml-preflight.py', '/etc/gpu-handoff/looking-glass.json'):
    if text.count(installed) != 1:
        sys.exit(f'hook must name {installed} exactly once')
hook.write_text(text.replace('/etc/gpu-handoff/xml-preflight.py', str(helper))
                .replace('/etc/gpu-handoff/looking-glass.json', str(policy)))
helper_source = (source.parent / 'xml-preflight.py').read_text()
if helper_source.count('POLICY_OWNER = 0') != 1:
    sys.exit('helper must set POLICY_OWNER = 0 exactly once')
helper.write_text(helper_source.replace('POLICY_OWNER = 0', f'POLICY_OWNER = {os.getuid()}'))
hook.chmod(source.stat().st_mode)
PYTHON
    printf '%s\n' '{"device":"/dev/kvmfr0","size_bytes":67108864}' > "${XML_POLICY}"
    chmod 0644 "${XML_POLICY}"
    cat > "${GPU_HANDOFF_ROTATION}" <<EOF
# network trust
clean 3
dev 2
dirty 1
lab 0
EOF
    cat > "${GPU_HANDOFF_DOMAINS}" <<EOF
# exact-libvirt-domain network-profile
win11clean-valley clean
arch-dev-vfio dev
win11dirty-disposable dirty
win11lab-test lab
EOF
    # Every prepare receives representative libvirt XML, including races
    # and utility-failure cases.
    PLAIN_XML="${TESTDIR}/plain.xml"
    cat > "${PLAIN_XML}" <<EOF
<domain type='kvm'><name>svc-jellyfin</name><devices>
<disk type='file' device='disk'/><interface type='network'/>
</devices></domain>
EOF
    PCI_XML="${TESTDIR}/pci.xml"
    cat > "${PCI_XML}" <<EOF
<domain type='kvm'><name>rogue-vfio</name><devices>
<hostdev mode='subsystem' type='pci' managed='yes'>
<source><address domain='0x0000' bus='0x01' slot='0x00' function='0x0'/></source>
</hostdev></devices></domain>
EOF
    NIC_XML="${TESTDIR}/nic.xml"
    cat > "${NIC_XML}" <<EOF
<domain type='kvm'><name>rogue-nic</name><devices>
<interface type="hostdev" managed="yes"><source/></interface>
</devices></domain>
EOF
    local name
    for name in win11clean-valley arch-dev-vfio win11dirty-disposable win11lab-test services-workload-01; do
        sed "s/rogue-vfio/${name}/" "${PCI_XML}" > "${TESTDIR}/${name}.xml"
    done
    cp "${PLAIN_XML}" "${TESTDIR}/svc-jellyfin.xml"
    sed 's/svc-jellyfin/clean/' "${PLAIN_XML}" > "${TESTDIR}/clean.xml"
    # Failure injection replaces one utility on PATH. chmod alone is no
    # injection: the battery also runs as root.
    FAKE_BIN="${TESTDIR}/bin"
    mkdir "${FAKE_BIN}"
    REAL_FLOCK="$(command -v flock)"
    REAL_MKTEMP="$(command -v mktemp)"
    export REAL_FLOCK REAL_MKTEMP HOOK
    BACKGROUND_PIDS=()
    EVENT_LOG=()
    declare -gA REPORT_FD=()
}

teardown() {
    local pid
    for pid in "${BACKGROUND_PIDS[@]}"; do
        kill "${pid}" 2>/dev/null || :
    done
    rm -rf "${TESTDIR}"
}

state() {
    cat "${GPU_HANDOFF_STATE_DIR}/trust"
}

# Record a complete committed rung and a byte copy to compare against.
seed_state() {
    mkdir -p "${GPU_HANDOFF_STATE_DIR}"
    printf '%s\n' "$1" > "${GPU_HANDOFF_STATE_DIR}/trust"
    cp "${GPU_HANDOFF_STATE_DIR}/trust" "${TESTDIR}/trust.before"
}

# Replace one utility for the hook: fake <name> <bash body>.
fake() {
    printf '#!/usr/bin/env bash\n%s\n' "$2" > "${FAKE_BIN}/$1"
    chmod 0755 "${FAKE_BIN}/$1"
}

run_hook_with_fakes() {
    run env PATH="${FAKE_BIN}:${PATH}" "${HOOK}" "$@" < "${TESTDIR}/$1.xml"
}

temp_files() {
    find "${GPU_HANDOFF_STATE_DIR}" -mindepth 1 -name 'trust.*' | wc -l
}

# Barrier utilities for the concurrency tests. They observe and pause the
# hook; the lock itself is the real flock(2) on the hook's own lock file.
# flock reports whether the lock was free or held by the other request,
# then runs the real flock with the hook's arguments. mktemp is the first
# step of the commit, after the previous rung was read: a request started
# with BARRIER_HOLD=1 waits there until the test opens the gate.
make_barriers() {
    EVENTS="${TESTDIR}/events"
    GATE="${TESTDIR}/gate"
    mkfifo "${EVENTS}" "${GATE}"
    export BARRIER_EVENTS="${EVENTS}" BARRIER_GATE="${GATE}"
    # Read-write opens never block on a FIFO and keep both ends alive.
    exec {events_fd}<>"${EVENTS}"
    exec {gate_fd}<>"${GATE}"
    # shellcheck disable=SC2016 # expanded by the fake, not here
    fake flock '
fd="${*: -1}"
if "${REAL_FLOCK}" -n -x "${fd}"; then seen=free; else seen=contended; fi
printf "lock %s %s\n" "${seen}" "${BARRIER_ROLE}" > "${BARRIER_EVENTS}"
exec "${REAL_FLOCK}" "$@"'
    # shellcheck disable=SC2016 # expanded by the fake, not here
    fake mktemp '
printf "commit %s\n" "${BARRIER_ROLE}" > "${BARRIER_EVENTS}"
if [[ "${BARRIER_HOLD:-}" == 1 ]]; then
    read -r -t 20 _ < "${BARRIER_GATE}" || exit 1
fi
exec "${REAL_MKTEMP}" "$@"'
}

# The GPU profile each race role requests.
declare -gA ROLE_DOMAIN=(
    [clean]=win11clean-valley
    [dev]=arch-dev-vfio
    [dirty]=win11dirty-disposable
)

# Start one prepare in the background. When the hook exits it reports
# "exit <role>" at once, then waits for its own report gate before
# reporting "done <role> <status>", so the test decides the order in which
# completions arrive.
start_prepare() {
    local role="$1" hold="$2" report_fd
    mkfifo "${TESTDIR}/report-${role}"
    exec {report_fd}<>"${TESTDIR}/report-${role}"
    REPORT_FD[${role}]="${report_fd}"
    {
        local rc=0
        env PATH="${FAKE_BIN}:${PATH}" BARRIER_ROLE="${role}" \
            BARRIER_HOLD="${hold}" timeout 30 "${HOOK}" "${ROLE_DOMAIN[${role}]}" prepare \
            < "${TESTDIR}/${ROLE_DOMAIN[${role}]}.xml" > "${TESTDIR}/${role}.out" 2>&1 || rc=$?
        printf 'exit %s\n' "${role}" > "${EVENTS}"
        read -r -t 20 _ < "${TESTDIR}/report-${role}" || rc="${rc}-unreleased"
        printf 'done %s %s\n' "${role}" "${rc}" > "${EVENTS}"
    } 3>&- &
    BACKGROUND_PIDS+=("$!")
}

# take_event [--keep] <regex>: the first event not yet taken that matches,
# in arrival order, reading more within a bound when none has arrived yet.
# Events that do not match stay for a later take. --keep leaves the match
# in place: it only waits for the arrival.
take_event() {
    local keep=0 pattern line i=0
    if [[ "$1" == --keep ]]; then
        keep=1
        shift
    fi
    pattern="$1"
    while :; do
        for (( ; i < ${#EVENT_LOG[@]}; i++ )); do
            if [[ "${EVENT_LOG[i]}" =~ ${pattern} ]]; then
                AWAITED="${EVENT_LOG[i]}"
                if (( keep == 0 )); then
                    EVENT_LOG=("${EVENT_LOG[@]:0:i}" "${EVENT_LOG[@]:i+1}")
                fi
                return 0
            fi
        done
        if ! read -r -t 20 -u "${events_fd}" line; then
            echo "no event matching '${pattern}' within the bound; untaken: ${EVENT_LOG[*]}" >&2
            return 1
        fi
        EVENT_LOG+=("${line}")
    done
}

# Release the completion reports one at a time, each only after the
# previous one has arrived: they arrive exactly in the order given.
report_in_order() {
    local role
    for role in "$@"; do
        printf 'go\n' >&"${REPORT_FD[${role}]}"
        take_event --keep "^done ${role} "
    done
}

# race <held> <waiting> <held status> <waiting status> <report order...>
# <held> reads the rung and stops before its commit. <waiting> is started
# only then; the test goes on once it is seen waiting on the lock, or
# finished (which only happens if nothing serializes them). Then <held>
# commits, both complete, and their reports arrive in the order given.
race() {
    local held="$1" waiting="$2" held_status="$3" waiting_status="$4"
    shift 4
    make_barriers
    start_prepare "${held}" 1
    take_event "^commit ${held}$"

    start_prepare "${waiting}" 0
    take_event "^(lock contended ${waiting}|exit ${waiting})$"
    WAITING_SEEN="${AWAITED}"

    printf 'go\n' >&"${gate_fd}"
    report_in_order "$@"
    take_event "^done ${held} "
    [ "${AWAITED}" = "done ${held} ${held_status}" ]
    take_event "^done ${waiting} "
    [ "${AWAITED}" = "done ${waiting} ${waiting_status}" ]
}

@test "the hook file itself carries the executable bit (the 100644 trap)" {
    [ -x "${SOURCE_HOOK}" ]
    [ -x "${HOOK}" ]
}

@test "first reviewed GPU domain is allowed and records network trust" {
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 0 ]
    [ "$(state)" = "3" ]
}

@test "the reviewed Linux VFIO candidate records dev trust" {
    run "${HOOK}" arch-dev-vfio prepare < "${TESTDIR}/arch-dev-vfio.xml"
    [ "$status" -eq 0 ]
    [ "$(state)" = "2" ]
}

@test "downgrade is allowed across exact domains (clean -> dirty)" {
    "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    run "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    [ "$status" -eq 0 ]
    [ "$(state)" = "1" ]
}

@test "lateral restart at the same trust is allowed" {
    "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    run "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    [ "$status" -eq 0 ]
    [ "$(state)" = "1" ]
}

@test "upgrade is refused and leaves state untouched (dirty -> clean)" {
    "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *REFUSING* ]]
    [ "$(state)" = "1" ]
}

@test "lab can start first when explicitly reviewed" {
    run "${HOOK}" win11lab-test prepare < "${TESTDIR}/win11lab-test.xml"
    [ "$status" -eq 0 ]
    [ "$(state)" = "0" ]
}

@test "after lab every cleaner reviewed GPU domain is refused until reboot" {
    "${HOOK}" win11lab-test prepare < "${TESTDIR}/win11lab-test.xml"
    run "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    [ "$status" -eq 1 ]
}

@test "a reboot (state dir gone) reopens the ladder" {
    "${HOOK}" win11lab-test prepare < "${TESTDIR}/win11lab-test.xml"
    rm -rf "${GPU_HANDOFF_STATE_DIR}"
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 0 ]
    [ "$(state)" = "3" ]
}

@test "corrupt state refuses reviewed GPU domains" {
    mkdir -p "${GPU_HANDOFF_STATE_DIR}"
    echo garbage > "${GPU_HANDOFF_STATE_DIR}/trust"
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 1 ]
}

@test "corrupt rotation refuses a reviewed GPU domain" {
    echo "clean banana" > "${GPU_HANDOFF_ROTATION}"
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 1 ]
}

@test "missing rotation refuses before membership decisions" {
    rm -f "${GPU_HANDOFF_ROTATION}"
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 1 ]
}

@test "empty rotation is a broken config" {
    : > "${GPU_HANDOFF_ROTATION}"
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 1 ]
}

@test "missing domain allowlist fails closed even for a service VM" {
    rm -f "${GPU_HANDOFF_DOMAINS}"
    run "${HOOK}" svc-jellyfin prepare < "${TESTDIR}/svc-jellyfin.xml"
    [ "$status" -eq 1 ]
}

@test "an unknown profile in the exact allowlist is refused" {
    echo "win11clean-valley unknown" > "${GPU_HANDOFF_DOMAINS}"
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *"unknown profile"* ]]
}

@test "an unlisted service domain passes while GPU trust is held" {
    "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    run "${HOOK}" svc-jellyfin prepare < "${PLAIN_XML}"
    [ "$status" -eq 0 ]
    [ "$(state)" = "3" ]
}

@test "an unlisted service domain passes with no state and creates none" {
    run "${HOOK}" svc-jellyfin prepare < "${PLAIN_XML}"
    [ "$status" -eq 0 ]
    [ ! -e "${GPU_HANDOFF_STATE_DIR}/trust" ]
}

@test "network profile names alone are not GPU domain names" {
    run "${HOOK}" clean prepare < "${TESTDIR}/clean.xml"
    [ "$status" -eq 0 ]
    [ ! -e "${GPU_HANDOFF_STATE_DIR}/trust" ]
}

@test "an unlisted domain with PCI passthrough is refused and records nothing" {
    run "${HOOK}" rogue-vfio prepare < "${PCI_XML}"
    [ "$status" -eq 1 ]
    [[ "$output" == *"PCI passthrough without a reviewed GPU handoff policy"* ]]
    [ ! -e "${GPU_HANDOFF_STATE_DIR}/trust" ]
}

@test "an unlisted domain cannot take PCI passthrough while trust is held" {
    "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    run "${HOOK}" rogue-vfio prepare < "${PCI_XML}"
    [ "$status" -eq 1 ]
    [ "$(state)" = "1" ]
}

@test "an unlisted domain with a hostdev network interface is refused" {
    run "${HOOK}" rogue-nic prepare < "${NIC_XML}"
    [ "$status" -eq 1 ]
}

@test "an unlisted domain without domain XML fails closed" {
    run "${HOOK}" svc-jellyfin prepare < /dev/null
    [ "$status" -eq 1 ]
    [ ! -e "${GPU_HANDOFF_STATE_DIR}/trust" ]
}

@test "non-prepare phases pass instantly even for an upgrade" {
    "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    run "${HOOK}" win11clean-valley started
    [ "$status" -eq 0 ]
    [ "$(state)" = "1" ]
}

@test "a C10 managed SERVICES Machine may use reviewed dev GPU handoff" {
    printf 'services-workload-01 dev\n' \
        > "${GPU_HANDOFF_MANAGED_DIR}/services-workload-01.conf"
    chmod 0644 "${GPU_HANDOFF_MANAGED_DIR}/services-workload-01.conf"

    run "${HOOK}" services-workload-01 prepare < "${TESTDIR}/services-workload-01.xml"
    [ "$status" -eq 0 ]
    [ "$(state)" = "2" ]
}

@test "a SERVICES Machine's GPU use is a rung: a cleaner domain after it is refused" {
    printf 'services-workload-01 dev\n' \
        > "${GPU_HANDOFF_MANAGED_DIR}/services-workload-01.conf"
    chmod 0644 "${GPU_HANDOFF_MANAGED_DIR}/services-workload-01.conf"

    "${HOOK}" services-workload-01 prepare < "${TESTDIR}/services-workload-01.xml"
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *REFUSING* ]]
    [ "$(state)" = "2" ]
}

@test "a SERVICES Machine cannot raise the ladder after a dirtier use" {
    printf 'services-workload-01 dev\n' \
        > "${GPU_HANDOFF_MANAGED_DIR}/services-workload-01.conf"
    chmod 0644 "${GPU_HANDOFF_MANAGED_DIR}/services-workload-01.conf"

    "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    run "${HOOK}" services-workload-01 prepare < "${TESTDIR}/services-workload-01.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *REFUSING* ]]
    [ "$(state)" = "1" ]
}

@test "duplicate static and managed domain policy fails closed" {
    printf 'arch-dev-vfio dev\n' \
        > "${GPU_HANDOFF_MANAGED_DIR}/arch-dev-vfio.conf"
    chmod 0644 "${GPU_HANDOFF_MANAGED_DIR}/arch-dev-vfio.conf"

    run "${HOOK}" arch-dev-vfio prepare < "${TESTDIR}/arch-dev-vfio.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *"duplicate domain"* ]]
}

@test "a redirected managed Machine policy fails closed" {
    printf 'services-workload-01 dev\n' > "${TESTDIR}/redirected"
    ln -s "${TESTDIR}/redirected" \
        "${GPU_HANDOFF_MANAGED_DIR}/services-workload-01.conf"

    run "${HOOK}" services-workload-01 prepare < "${TESTDIR}/services-workload-01.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *"unsafe managed policy"* ]]
}

@test "a managed policy filename must match its exact domain" {
    printf 'other-machine dev\n' \
        > "${GPU_HANDOFF_MANAGED_DIR}/services-workload-01.conf"
    chmod 0644 "${GPU_HANDOFF_MANAGED_DIR}/services-workload-01.conf"

    run "${HOOK}" services-workload-01 prepare < "${TESTDIR}/services-workload-01.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *"expected services-workload-01"* ]]
}

@test "missing managed policy directory fails closed" {
    rm -rf "${GPU_HANDOFF_MANAGED_DIR}"

    run "${HOOK}" svc-jellyfin prepare < "${TESTDIR}/svc-jellyfin.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *"missing or redirected"* ]]
}

# --- the state transaction: lock, read, compare, atomic commit ---------------

@test "the lock is created private and the published rung stays world-readable" {
    run "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    [ "$status" -eq 0 ]
    [ "$(stat -c %a "${GPU_HANDOFF_STATE_DIR}/lock")" = "600" ]
    [ "$(stat -c %a "${GPU_HANDOFF_STATE_DIR}/trust")" = "644" ]
    [ "$(temp_files)" -eq 0 ]
}

@test "a failed lock acquisition refuses and leaves the rung byte-identical" {
    seed_state 3
    fake flock 'exit 1'
    run_hook_with_fakes win11dirty-disposable prepare
    [ "$status" -eq 1 ]
    [[ "$output" == *"cannot lock"* ]]
    cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
}

@test "a failed lock acquisition on a fresh boot records nothing" {
    fake flock 'exit 1'
    run_hook_with_fakes win11clean-valley prepare
    [ "$status" -eq 1 ]
    [ ! -e "${GPU_HANDOFF_STATE_DIR}/trust" ]
}

@test "a redirected lock is refused and its target is not created" {
    mkdir -p "${GPU_HANDOFF_STATE_DIR}"
    ln -s "${TESTDIR}/victim" "${GPU_HANDOFF_STATE_DIR}/lock"
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *"lock"*"redirected"* ]]
    [ ! -e "${TESTDIR}/victim" ]
    [ ! -e "${GPU_HANDOFF_STATE_DIR}/trust" ]
}

@test "a lock that is not a regular file is refused" {
    mkdir -p "${GPU_HANDOFF_STATE_DIR}/lock"
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 1 ]
    [ ! -e "${GPU_HANDOFF_STATE_DIR}/trust" ]
}

@test "a redirected state directory is refused and nothing is written there" {
    mkdir "${TESTDIR}/elsewhere"
    ln -s "${TESTDIR}/elsewhere" "${GPU_HANDOFF_STATE_DIR}"
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *"redirected"* ]]
    [ -z "$(ls -A "${TESTDIR}/elsewhere")" ]
}

@test "a redirected trust file is refused and neither it nor its target changes" {
    mkdir -p "${GPU_HANDOFF_STATE_DIR}"
    printf '3\n' > "${TESTDIR}/elsewhere"
    ln -s "${TESTDIR}/elsewhere" "${GPU_HANDOFF_STATE_DIR}/trust"
    run "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *"redirected"* ]]
    [ -L "${GPU_HANDOFF_STATE_DIR}/trust" ]
    [ "$(cat "${TESTDIR}/elsewhere")" = "3" ]
    [ "$(temp_files)" -eq 0 ]
}

@test "a trust path that is not a regular file is refused" {
    mkdir -p "${GPU_HANDOFF_STATE_DIR}/trust"
    run "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    [ "$status" -eq 1 ]
    [ -d "${GPU_HANDOFF_STATE_DIR}/trust" ]
    [ -z "$(ls -A "${GPU_HANDOFF_STATE_DIR}/trust")" ]
}

@test "a failed temporary file creation refuses and leaves the rung byte-identical" {
    seed_state 3
    fake mktemp 'exit 1'
    run_hook_with_fakes win11dirty-disposable prepare
    [ "$status" -eq 1 ]
    [[ "$output" == *"cannot create a temporary state file"* ]]
    cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
}

@test "a temporary file outside the state directory is refused and kept" {
    seed_state 3
    : > "${TESTDIR}/foreign"
    fake mktemp "echo '${TESTDIR}/foreign'"
    run_hook_with_fakes win11dirty-disposable prepare
    [ "$status" -eq 1 ]
    cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
    [ -e "${TESTDIR}/foreign" ]
    [ ! -s "${TESTDIR}/foreign" ]
}

# A real short write: the file-size limit binds root too, and an ignored
# SIGXFSZ turns it into an EFBIG write error inside the hook.
@test "a failed rung write refuses, keeps the old rung and leaves no temporary file" {
    seed_state 3
    # shellcheck disable=SC2016 # expanded by the inner shell
    run bash -c 'trap "" XFSZ; ulimit -f 0; exec "$@"' _ \
        "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *"cannot write"* ]]
    cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
    [ "$(temp_files)" -eq 0 ]
}

@test "a failed first rung write records no state that could authorize a start" {
    # shellcheck disable=SC2016 # expanded by the inner shell
    run bash -c 'trap "" XFSZ; ulimit -f 0; exec "$@"' _ \
        "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    [ "$status" -eq 1 ]
    [ ! -e "${GPU_HANDOFF_STATE_DIR}/trust" ]
    [ "$(temp_files)" -eq 0 ]
}

@test "a failed rename refuses, keeps the old rung and leaves no temporary file" {
    seed_state 3
    fake mv 'exit 1'
    run_hook_with_fakes win11dirty-disposable prepare
    [ "$status" -eq 1 ]
    [[ "$output" == *"cannot publish"* ]]
    cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
    [ "$(temp_files)" -eq 0 ]
}

@test "an interrupted commit refuses, removes its temporary file and releases the lock" {
    seed_state 3
    # shellcheck disable=SC2016 # expanded by the fake
    fake mv 'kill -TERM "${PPID}"; exit 1'
    run_hook_with_fakes win11dirty-disposable prepare
    [ "$status" -eq 1 ]
    cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
    [ "$(temp_files)" -eq 0 ]

    rm "${FAKE_BIN}/mv"
    run timeout 30 "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    [ "$status" -eq 0 ]
    [ "$(state)" = "1" ]
}

@test "an interruption while taking the lock refuses and records nothing" {
    seed_state 3
    # shellcheck disable=SC2016 # expanded by the fake
    fake flock 'kill -TERM "${PPID}"; exec "${REAL_FLOCK}" "$@"'
    run_hook_with_fakes win11dirty-disposable prepare
    [ "$status" -eq 1 ]
    cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
    [ "$(temp_files)" -eq 0 ]

    rm "${FAKE_BIN}/flock"
    run timeout 30 "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    [ "$status" -eq 0 ]
    [ "$(state)" = "1" ]
}

# The step itself succeeds: only the signal can stop the commit here.
@test "an interruption during a successful commit step still refuses" {
    seed_state 3
    REAL_CHMOD="$(command -v chmod)"
    export REAL_CHMOD
    # shellcheck disable=SC2016 # expanded by the fake
    fake chmod 'kill -TERM "${PPID}"; exec "${REAL_CHMOD}" "$@"'
    run_hook_with_fakes win11dirty-disposable prepare
    [ "$status" -eq 1 ]
    cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
    [ "$(temp_files)" -eq 0 ]
}

# The signal lands after the real temporary file exists and before the
# command that created it has returned its name to the hook. The fake sends
# it to the outermost process running the hook, never to a subshell.
@test "a signal while the temporary file is created removes it and refuses" {
    seed_state 3
    fake mktemp "$(cat <<'FAKE'
path="$("${REAL_MKTEMP}" "$@")" || exit 1
hook_pid="${PPID}"
parent_of() {
    local _pid _comm _state ppid _rest
    read -r _pid _comm _state ppid _rest < "/proc/$1/stat"
    printf '%s\n' "${ppid}"
}
runs_hook() {
    tr '\0' '\n' < "/proc/$1/cmdline" | grep -Fxq -- "${HOOK}"
}
runs_hook "${hook_pid}" || exit 1
while runs_hook "$(parent_of "${hook_pid}")"; do
    hook_pid="$(parent_of "${hook_pid}")"
done
kill -TERM "${hook_pid}"
printf '%s\n' "${path}"
FAKE
)"
    run_hook_with_fakes win11dirty-disposable prepare
    [ "$status" -eq 1 ]
    [[ "$output" == *"interrupted while creating"* ]]
    cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
    [ "$(temp_files)" -eq 0 ]

    rm "${FAKE_BIN}/mktemp"
    run timeout 30 "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    [ "$status" -eq 0 ]
    [ "$(state)" = "1" ]
}

@test "a killed hook releases the lock and keeps the old rung" {
    seed_state 3
    # shellcheck disable=SC2016 # expanded by the fake
    fake mv 'kill -KILL "${PPID}"; exit 1'
    run_hook_with_fakes win11dirty-disposable prepare
    [ "$status" -ne 0 ]
    cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"

    rm "${FAKE_BIN}/mv"
    run timeout 30 "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    [ "$status" -eq 0 ]
    [ "$(state)" = "1" ]
}

# The old race: the cleaner request reads the fresh-boot state, the dirtier
# one commits, and the cleaner one then overwrites it with a higher rung.
# Each race runs twice, with the completion reports arriving in both orders.
@test "concurrent prepares on a fresh boot: a stale clean commit cannot overwrite dirty (clean reports first)" {
    race clean dirty 0 0 clean dirty
    [ "$(state)" = "1" ]
    [ "${WAITING_SEEN}" = "lock contended dirty" ]
    [ "$(temp_files)" -eq 0 ]
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *REFUSING* ]]
    [ "$(state)" = "1" ]
}

@test "concurrent prepares on a fresh boot: a stale clean commit cannot overwrite dirty (dirty reports first)" {
    race clean dirty 0 0 dirty clean
    [ "$(state)" = "1" ]
    [ "${WAITING_SEEN}" = "lock contended dirty" ]
    [ "$(temp_files)" -eq 0 ]
}

@test "concurrent prepares on a fresh boot: clean waiting on a dirty commit is refused (dirty reports first)" {
    race dirty clean 0 1 dirty clean
    grep -q REFUSING "${TESTDIR}/clean.out"
    [ "$(state)" = "1" ]
    [ "${WAITING_SEEN}" = "lock contended clean" ]
    [ "$(temp_files)" -eq 0 ]
}

@test "concurrent prepares on a fresh boot: clean waiting on a dirty commit is refused (clean reports first)" {
    race dirty clean 0 1 clean dirty
    [ "$(state)" = "1" ]
    [ "${WAITING_SEEN}" = "lock contended clean" ]
}

# The same races over a committed rung: the lock must also hold when the
# previous rung exists, not only when the first one is being created.
@test "concurrent prepares over rung 3: a stale dev commit cannot overwrite dirty" {
    seed_state 3
    race dev dirty 0 0 dirty dev
    [ "$(state)" = "1" ]
    [ "${WAITING_SEEN}" = "lock contended dirty" ]
    [ "$(temp_files)" -eq 0 ]
    run "${HOOK}" arch-dev-vfio prepare < "${TESTDIR}/arch-dev-vfio.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *REFUSING* ]]
    [ "$(state)" = "1" ]
}

@test "concurrent prepares over rung 3: dev waiting on a dirty commit is refused" {
    seed_state 3
    race dirty dev 0 1 dev dirty
    grep -q REFUSING "${TESTDIR}/dev.out"
    [ "$(state)" = "1" ]
    [ "${WAITING_SEEN}" = "lock contended dev" ]
    [ "$(temp_files)" -eq 0 ]
    run "${HOOK}" arch-dev-vfio prepare < "${TESTDIR}/arch-dev-vfio.xml"
    [ "$status" -eq 1 ]
    [ "$(state)" = "1" ]
}

# --- XML preflight: it must refuse before even creating the state directory --

@test "an unmapped renamed QEMU namespace cannot inject vfio-pci" {
    local rung
    for rung in absent 2; do
        if [[ "${rung}" != absent ]]; then seed_state "${rung}"; fi
        run "${HOOK}" rogue-vfio prepare <<'XML'
<domain xmlns:extra='http://libvirt.org/schemas/domain/qemu/1.0' type="kvm">
<name>rogue-vfio</name><devices/>
<extra:commandline><extra:arg value='-device'/>
<extra:arg value="vfio-pci,host=01:00.0"/></extra:commandline></domain>
XML
        [ "$status" -eq 1 ]
        [[ "$output" == *"QEMU command-line without a reviewed GPU handoff policy"* ]]
        if [[ "${rung}" == absent ]]; then
            [ ! -e "${GPU_HANDOFF_STATE_DIR}" ]
        else
            cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
        fi
    done
}

@test "unmapped PCI and hostdev interfaces are parsed across whitespace and quote order" {
    local device rung
    for device in "<hostdev managed='yes' type = 'pci' mode='subsystem'/>" \
                  '<interface managed="yes" type = "hostdev"/>'; do
        for rung in absent 2; do
            rm -rf "${GPU_HANDOFF_STATE_DIR}"
            if [[ "${rung}" != absent ]]; then seed_state "${rung}"; fi
            run "${HOOK}" rogue-vfio prepare <<XML
<domain type='kvm'><name>rogue-vfio</name><devices>${device}</devices></domain>
XML
            [ "$status" -eq 1 ]
            [[ "$output" == *"PCI passthrough without a reviewed GPU handoff policy"* ]]
            if [[ "${rung}" == absent ]]; then
                [ ! -e "${GPU_HANDOFF_STATE_DIR}" ]
            else
                cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
            fi
        done
    done
}

@test "missing or malformed XML refuses mapped prepares before ladder mutation" {
    local xml rung
    for xml in '' '<domain>' '<domain/><domain/>'; do
        for rung in absent 3; do
            rm -rf "${GPU_HANDOFF_STATE_DIR}"
            if [[ "${rung}" != absent ]]; then seed_state "${rung}"; fi
            run "${HOOK}" arch-dev-vfio prepare <<< "${xml}"
            [ "$status" -eq 1 ]
            [[ "$output" == *"invalid domain XML"* ]]
            if [[ "${rung}" == absent ]]; then
                [ ! -e "${GPU_HANDOFF_STATE_DIR}" ]
            else
                cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
            fi
        done
    done
}

@test "a missing or failed installed XML helper refuses before ladder mutation" {
    local rung
    for rung in absent 3; do
        if [[ "${rung}" != absent ]]; then seed_state "${rung}"; fi
        rm -f "${XML_HELPER}"
        run "${HOOK}" arch-dev-vfio prepare < "${TESTDIR}/arch-dev-vfio.xml"
        [ "$status" -eq 1 ]
        [[ "$output" == *"XML preflight"* ]]
        printf 'raise SystemExit(9)\n' > "${XML_HELPER}"
        run "${HOOK}" arch-dev-vfio prepare < "${TESTDIR}/arch-dev-vfio.xml"
        [ "$status" -eq 1 ]
        [[ "$output" == *"XML preflight"* ]]
        if [[ "${rung}" == absent ]]; then
            [ ! -e "${GPU_HANDOFF_STATE_DIR}" ]
        else
            cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
        fi
    done
}

# --- Real passthrough: only a run that receives a device moves the ladder ---

# mapped_xml <domain> [device XML]: a mapped domain with those devices only.
mapped_xml() {
    printf "<domain type='kvm'><name>%s</name><devices>\n" "$1"
    printf "<disk type='file' device='disk'/><interface type='network'/>\n"
    printf '%s</devices></domain>\n' "${2:-}"
}

# The seeded rung is byte-identical and nothing else was created beside it.
only_seeded_rung() {
    cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
    [ "$(ls -A "${GPU_HANDOFF_STATE_DIR}")" = "trust" ]
}

@test "a mapped domain without passthrough leaves any recorded rung untouched" {
    local rung
    mapped_xml win11clean-valley > "${TESTDIR}/without.xml"
    # 1 would refuse this domain's level and garbage refuses every ranked start.
    for rung in 3 1 0 garbage; do
        rm -rf "${GPU_HANDOFF_STATE_DIR}"
        seed_state "${rung}"
        run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/without.xml"
        [ "$status" -eq 0 ]
        [ -z "$output" ]
        only_seeded_rung
    done
    # A dirtier domain does not lower the rung either.
    mapped_xml win11lab-test > "${TESTDIR}/without.xml"
    rm -rf "${GPU_HANDOFF_STATE_DIR}"
    seed_state 3
    run "${HOOK}" win11lab-test prepare < "${TESTDIR}/without.xml"
    [ "$status" -eq 0 ]
    [ -z "$output" ]
    only_seeded_rung
}

@test "a mapped domain without passthrough creates no ladder state on a fresh boot" {
    mapped_xml win11clean-valley > "${TESTDIR}/without.xml"
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/without.xml"
    [ "$status" -eq 0 ]
    [ -z "$output" ]
    [ ! -e "${GPU_HANDOFF_STATE_DIR}" ]
}

@test "every kind of host device on a mapped domain is ranked or refused" {
    local device
    for device in "<hostdev mode='subsystem' type='pci' managed='yes'/>" \
                  "<hostdev mode='subsystem' type='usb'/>" \
                  "<hostdev mode='subsystem' type='mdev' model='vfio-pci'/>" \
                  "<hostdev mode='capabilities' type='misc'/>" \
                  "<hostdev/>" \
                  '<interface managed="yes" type = "hostdev"/>'; do
        echo "device: ${device}"
        mapped_xml arch-dev-vfio "${device}" > "${TESTDIR}/with.xml"
        rm -rf "${GPU_HANDOFF_STATE_DIR}"
        run "${HOOK}" arch-dev-vfio prepare < "${TESTDIR}/with.xml"
        [ "$status" -eq 0 ]
        [ -z "$output" ]
        [ "$(state)" = "2" ]

        rm -rf "${GPU_HANDOFF_STATE_DIR}"
        seed_state 1
        run "${HOOK}" arch-dev-vfio prepare < "${TESTDIR}/with.xml"
        [ "$status" -eq 1 ]
        [[ "$output" == *REFUSING* ]]
        cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
        [ -f "${GPU_HANDOFF_STATE_DIR}/refused" ]
    done
}

@test "a mapped domain without passthrough is still refused by a broken rotation or profile" {
    local broken reason
    mapped_xml win11clean-valley > "${TESTDIR}/without.xml"
    cp "${GPU_HANDOFF_ROTATION}" "${TESTDIR}/rotation.good"
    seed_state 3
    for broken in corrupt duplicate empty unknown; do
        echo "broken: ${broken}"
        cp "${TESTDIR}/rotation.good" "${GPU_HANDOFF_ROTATION}"
        case "${broken}" in
            corrupt) echo "lab banana" >> "${GPU_HANDOFF_ROTATION}"; reason="corrupt rotation line" ;;
            duplicate) echo "clean 3" >> "${GPU_HANDOFF_ROTATION}"; reason="duplicate handoff profile" ;;
            empty) : > "${GPU_HANDOFF_ROTATION}"; reason="no valid entries" ;;
            unknown) echo "win11clean-valley unknown" > "${GPU_HANDOFF_DOMAINS}"; reason="unknown profile" ;;
        esac
        run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/without.xml"
        [ "$status" -eq 1 ]
        [[ "$output" == *"${reason}"* ]]
        only_seeded_rung
    done
}

# answer_with <exit status> <text>: a helper that prints exactly that text.
answer_with() {
    python3 -I - "$1" "$2" > "${XML_HELPER}" <<'PYTHON'
import sys
print(f"import sys\nsys.stdout.write({sys.argv[2]!r})\nraise SystemExit({int(sys.argv[1])})")
PYTHON
}

@test "an XML helper that succeeds with any other answer refuses before the ladder" {
    local answer domain
    # The two real answers work through the same substitution.
    seed_state 3
    answer_with 0 $'none\n'
    run "${HOOK}" arch-dev-vfio prepare < "${TESTDIR}/arch-dev-vfio.xml"
    [ "$status" -eq 0 ]
    only_seeded_rung
    answer_with 0 $'passthrough\n'
    run "${HOOK}" arch-dev-vfio prepare < "${TESTDIR}/arch-dev-vfio.xml"
    [ "$status" -eq 0 ]
    [ "$(state)" = "2" ]

    for answer in '' $'\n' $'None\n' $'none passthrough\n' $'passthrough yes\n' \
                  $'none \n' $' none\n' $'none\nnone\n' $'passthrough\nnone\n' $'*\n'; do
        for domain in arch-dev-vfio svc-jellyfin; do
            printf 'domain: %s answer: %q\n' "${domain}" "${answer}"
            answer_with 0 "${answer}"
            rm -rf "${GPU_HANDOFF_STATE_DIR}"
            run "${HOOK}" "${domain}" prepare < "${TESTDIR}/${domain}.xml"
            [ "$status" -eq 1 ]
            [[ "$output" == *"XML preflight gave no valid passthrough answer"* ]]
            [ ! -e "${GPU_HANDOFF_STATE_DIR}" ]
        done
        seed_state 3
        run "${HOOK}" arch-dev-vfio prepare < "${TESTDIR}/arch-dev-vfio.xml"
        [ "$status" -eq 1 ]
        only_seeded_rung
    done
}

@test "an XML helper that fails after a valid answer still refuses before the ladder" {
    local answer
    for answer in $'none\n' $'passthrough\n'; do
        answer_with 9 "${answer}"
        run "${HOOK}" arch-dev-vfio prepare < "${TESTDIR}/arch-dev-vfio.xml"
        [ "$status" -eq 1 ]
        [[ "$output" == *"XML preflight failed"* ]]
        [ ! -e "${GPU_HANDOFF_STATE_DIR}" ]
    done
}

# --- The refusal record: what the desktop reads about a refused start -------

refusal() {
    printf '%s\n' "${GPU_HANDOFF_STATE_DIR}/refused"
}

refusal_temp_files() {
    find "${GPU_HANDOFF_STATE_DIR}" -mindepth 1 -name 'refused.*' | wc -l
}

# The record as hyperlabctl reads it: state, domain and reason, one per line.
read_record() {
    python3 -I - "${BATS_TEST_DIRNAME}/../tools/hyperlabctl" "$1" <<'PYTHON'
import os
import sys
sys.path.insert(0, sys.argv[1])
from hyperlabctl.providers.gpu import read_refusal
record = read_refusal(sys.argv[2], expected_uid=os.getuid())
print(record["state"])
print(record.get("domain"))
print(record.get("reason"))
PYTHON
}

@test "a refused start records its domain and the reason it printed, and keeps the rung" {
    seed_state 1
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 1 ]
    cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
    local printed
    printed="$(grep -F REFUSING <<< "${output}")"
    [ "${printed}" = "gpu-handoff: REFUSING win11clean-valley (clean/3): GPU held at trust 1; trust only rises through a reboot" ]
    mapfile -t lines < "$(refusal)"
    [ "${#lines[@]}" -eq 3 ]
    [ "${lines[0]}" = "domain win11clean-valley" ]
    [[ "${lines[1]}" =~ ^at\ [0-9]+$ ]]
    [ "${lines[2]}" = "reason ${printed}" ]
    [ "$(stat -c %a "$(refusal)")" = "644" ]
    [ "$(refusal_temp_files)" -eq 0 ]
    run read_record "$(refusal)"
    [ "$status" -eq 0 ]
    [ "${lines[0]}" = "recorded" ]
    [ "${lines[1]}" = "win11clean-valley" ]
    [ "${lines[2]}" = "${printed}" ]
}

@test "an allowed start records no refusal and leaves the last one as it was" {
    run "${HOOK}" win11dirty-disposable prepare < "${TESTDIR}/win11dirty-disposable.xml"
    [ "$status" -eq 0 ]
    [ ! -e "$(refusal)" ]
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 1 ]
    cp "$(refusal)" "${TESTDIR}/record.before"
    run "${HOOK}" win11lab-test prepare < "${TESTDIR}/win11lab-test.xml"
    [ "$status" -eq 0 ]
    [ "$(state)" = "0" ]
    cmp "${TESTDIR}/record.before" "$(refusal)"
}

@test "a refusal is never written through a redirected record, and the start is still refused" {
    seed_state 1
    : > "${TESTDIR}/victim"
    ln -s "${TESTDIR}/victim" "$(refusal)"
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *REFUSING* ]]
    [[ "$output" == *"could not be recorded"* ]]
    [ -L "$(refusal)" ]
    [ ! -s "${TESTDIR}/victim" ]
    cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
    [ "$(refusal_temp_files)" -eq 0 ]
}

@test "a refusal record path that is not a regular file is left alone" {
    seed_state 1
    mkdir "$(refusal)"
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *"could not be recorded"* ]]
    [ -d "$(refusal)" ]
    [ -z "$(ls -A "$(refusal)")" ]
    cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
}

@test "a redirected state directory receives no refusal record" {
    mkdir "${TESTDIR}/elsewhere"
    printf '1\n' > "${TESTDIR}/elsewhere/trust"
    ln -s "${TESTDIR}/elsewhere" "${GPU_HANDOFF_STATE_DIR}"
    run "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *"redirected"* ]]
    [ ! -e "${TESTDIR}/elsewhere/refused" ]
    [ "$(cat "${TESTDIR}/elsewhere/trust")" = "1" ]
}

# A real short write, as for the rung: the old record stays whole.
@test "a failed refusal write keeps the previous record whole and leaves no temporary file" {
    seed_state 1
    "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml" || :
    cp "$(refusal)" "${TESTDIR}/record.before"
    # shellcheck disable=SC2016 # expanded by the inner shell
    run bash -c 'trap "" XFSZ; ulimit -f 0; exec "$@"' _ \
        "${HOOK}" arch-dev-vfio prepare < "${TESTDIR}/arch-dev-vfio.xml"
    [ "$status" -eq 1 ]
    [[ "$output" == *REFUSING* ]]
    [[ "$output" == *"could not be recorded"* ]]
    cmp "${TESTDIR}/record.before" "$(refusal)"
    cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
    [ "$(refusal_temp_files)" -eq 0 ]
}

@test "a failed refusal rename keeps the previous record and leaves no temporary file" {
    seed_state 1
    "${HOOK}" win11clean-valley prepare < "${TESTDIR}/win11clean-valley.xml" || :
    cp "$(refusal)" "${TESTDIR}/record.before"
    fake mv 'exit 1'
    run_hook_with_fakes arch-dev-vfio prepare
    [ "$status" -eq 1 ]
    [[ "$output" == *"could not be recorded"* ]]
    cmp "${TESTDIR}/record.before" "$(refusal)"
    cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
    [ "$(refusal_temp_files)" -eq 0 ]
}

@test "a signal while the refusal is recorded removes its temporary file and still refuses" {
    seed_state 1
    REAL_CHMOD="$(command -v chmod)"
    export REAL_CHMOD
    # shellcheck disable=SC2016 # expanded by the fake
    fake chmod 'kill -TERM "${PPID}"; exec "${REAL_CHMOD}" "$@"'
    run_hook_with_fakes win11clean-valley prepare
    [ "$status" -eq 1 ]
    [ ! -e "$(refusal)" ]
    [ "$(refusal_temp_files)" -eq 0 ]
    cmp "${TESTDIR}/trust.before" "${GPU_HANDOFF_STATE_DIR}/trust"
}
