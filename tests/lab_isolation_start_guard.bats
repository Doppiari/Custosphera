#!/usr/bin/env bats
# Protocol tests for the libvirt hook that refuses a start while the kernel
# does not hold the isolation table. A stub answers for nft, so the suite
# needs no privilege. The hook is invoked DIRECTLY: the executable bit is
# part of the contract. Its answers were copied from nft 1.1.7.

setup() {
    TESTDIR="$(mktemp -d)"
    HOOK="${TESTDIR}/hook"
    NFT="${TESTDIR}/nft"
    CALLS="${TESTDIR}/calls"
    ANSWER="${TESTDIR}/answer.json"
    install_hook "$(id -u)"
    FORWARD='{"chain": {"family": "inet", "table": "lab_isolation", "name": "forward", "handle": 1, "type": "filter", "hook": "forward", "prio": -10, "policy": "accept"}}'
    INPUT='{"chain": {"family": "inet", "table": "lab_isolation", "name": "input", "handle": 2, "type": "filter", "hook": "input", "prio": -10, "policy": "accept"}}'
    HOME_NETWORK='{"chain": {"family": "inet", "table": "lab_isolation", "name": "home_network", "handle": 4, "type": "filter", "hook": "forward", "prio": -10, "policy": "accept"}}'
    TABLE='{"table": {"family": "inet", "name": "lab_isolation", "handle": 1}}'
    RULE='{"rule": {"family": "inet", "table": "lab_isolation", "chain": "input", "handle": 3, "expr": [{"drop": null}]}}'
}

teardown() {
    rm -rf "${TESTDIR}"
}

# install_hook UID: the shipped hook with one difference, the account that
# counts as the system's libvirt. The suite does not run as root everywhere.
install_hook() {
    python - "${BATS_TEST_DIRNAME}/../roles/lab_isolation/files/lab-isolation-start-guard.py" "${HOOK}" "$1" <<'PYTHON'
import sys
from pathlib import Path
source, hook = Path(sys.argv[1]), Path(sys.argv[2])
text = source.read_text()
if text.count("SYSTEM_UID = 0\n") != 1:
    sys.exit("the hook must set SYSTEM_UID = 0 exactly once")
hook.write_text(text.replace("SYSTEM_UID = 0\n", f"SYSTEM_UID = {sys.argv[3]}\n"))
hook.chmod(source.stat().st_mode)
PYTHON
}

# answer ITEM...: nft succeeds and lists these objects.
answer() {
    local item
    printf '{"nftables": [{"metainfo": {"version": "1.1.7", "json_schema_version": 1}}' > "${ANSWER}"
    for item in "$@"; do
        printf ', %s' "${item}" >> "${ANSWER}"
    done
    printf ']}\n' >> "${ANSWER}"
    stub "/usr/bin/cat '${ANSWER}'"
}

# stub COMMAND: an nft that records its arguments, then runs COMMAND.
stub() {
    printf '#!/bin/bash\nprintf "%%s\\n" "$*" >> "%s"\n%s\n' "${CALLS}" "$1" > "${NFT}"
    chmod 0755 "${NFT}"
}

# start [NFT]: what libvirt runs before a start, with the test's nft.
start() {
    run "${HOOK}" dev-01 prepare begin - "${1:-${NFT}}" <<< "<domain><name>dev-01</name></domain>"
}

# refused WORDS: status 1 and one line that names the Machine and the reason.
refused() {
    [ "${status}" -eq 1 ]
    [ "${#lines[@]}" -eq 1 ]
    [[ "${lines[0]}" == "lab-isolation: refusing to start dev-01: "* ]]
    [[ "${lines[0]}" == *"$1"* ]]
}

@test "the table with its three base chains lets the Machine start, silently" {
    answer "${TABLE}" "${FORWARD}" "${INPUT}" "${HOME_NETWORK}" "${RULE}"
    start
    [ "${status}" -eq 0 ]
    [ -z "${output}" ]
    [ "$(cat "${CALLS}")" = "-j list table inet lab_isolation" ]
}

@test "a missing table refuses the start and says how to load it" {
    stub 'printf "Error: No such file or directory\nlist table inet lab_isolation\n                ^^^^^^^^^^^^^\n" >&2; exit 1'
    start
    refused "No such file or directory"
    [[ "${output}" == *"nft -f /etc/nftables.conf"* ]]
}

@test "a missing chain refuses the start, whichever it is" {
    answer "${TABLE}" "${INPUT}" "${HOME_NETWORK}"
    start
    refused "chain forward"
    answer "${TABLE}" "${FORWARD}" "${HOME_NETWORK}"
    start
    refused "chain input"
    answer "${TABLE}" "${FORWARD}" "${INPUT}"
    start
    refused "chain home_network"
    answer "${TABLE}"
    start
    refused "chain forward"
}

@test "a chain that is not attached to its hook refuses the start" {
    answer "${TABLE}" "${FORWARD}" '{"chain": {"family": "inet", "table": "lab_isolation", "name": "input", "handle": 2}}' "${HOME_NETWORK}"
    start
    refused "chain input"
    answer "${TABLE}" "${INPUT/\"name\": \"input\"/\"name\": \"forward\"}" "${INPUT}" "${HOME_NETWORK}"
    start
    refused "chain forward"
    answer "${TABLE}" "${FORWARD}" "${INPUT}" "${INPUT/\"name\": \"input\"/\"name\": \"home_network\"}"
    start
    refused "chain home_network"
}

@test "an input chain of type nat on the input hook refuses the start" {
    answer "${TABLE}" "${FORWARD}" "${INPUT/filter/nat}" "${HOME_NETWORK}"
    start
    refused "chain input"
}

@test "chains of another table or family do not count" {
    answer "${TABLE}" "${FORWARD}" "${INPUT/lab_isolation/other}" "${HOME_NETWORK}"
    start
    refused "chain input"
    answer "${TABLE}" "${FORWARD}" "${INPUT/inet/ip}" "${HOME_NETWORK}"
    start
    refused "chain input"
}

@test "a chain listed twice in the same words refuses the start" {
    local chain
    for chain in "${FORWARD}" "${INPUT}" "${HOME_NETWORK}"; do
        answer "${TABLE}" "${FORWARD}" "${INPUT}" "${HOME_NETWORK}" "${chain}"
        start
        refused "is listed 2 times"
    done
}

@test "a chain listed twice with different hooks refuses the start, in either order" {
    local other="${HOME_NETWORK/\"hook\": \"forward\"/\"hook\": \"input\"}"
    [ "${other}" != "${HOME_NETWORK}" ]
    answer "${TABLE}" "${FORWARD}" "${INPUT}" "${HOME_NETWORK}" "${other}"
    start
    refused "chain home_network is listed 2 times"
    answer "${TABLE}" "${FORWARD}" "${INPUT}" "${other}" "${HOME_NETWORK}"
    start
    refused "chain home_network is listed 2 times"
}

@test "a dormant table filters nothing and refuses the start" {
    answer '{"table": {"family": "inet", "name": "lab_isolation", "handle": 1, "flags": ["dormant"]}}' "${FORWARD}" "${INPUT}" "${HOME_NETWORK}"
    start
    refused "dormant"
    answer '{"table": {"family": "inet", "name": "lab_isolation", "handle": 1, "flags": "dormant"}}' "${FORWARD}" "${INPUT}" "${HOME_NETWORK}"
    start
    refused "dormant"
}

@test "nft failing refuses the start, even after a complete answer" {
    answer "${TABLE}" "${FORWARD}" "${INPUT}" "${HOME_NETWORK}"
    printf 'exit 3\n' >> "${NFT}"
    start
    refused "status 3"
}

@test "nft missing, or not executable, refuses the start" {
    start "${TESTDIR}/absent"
    refused "nft"
    printf 'data\n' > "${TESTDIR}/plain"
    start "${TESTDIR}/plain"
    refused "nft"
}

@test "an answer that is not the listing refuses the start" {
    local words
    for words in '' 'not json' '[]' '{}' '{"nftables": {}}' '{"nftables": [1, null]}' \
        '{"nftables": [{"table": []}]}' '{"nftables": []}'; do
        printf '%s' "${words}" > "${ANSWER}"
        stub "/usr/bin/cat '${ANSWER}'"
        start
        refused ""
    done
    stub 'printf "\377\376"'
    start
    refused ""
}

@test "an nft that hangs refuses the start" {
    stub 'exec /usr/bin/sleep 60'
    sed -i 's/^NFT_TIMEOUT = 10$/NFT_TIMEOUT = 0.2/' "${HOOK}"
    grep -qx 'NFT_TIMEOUT = 0.2' "${HOOK}"
    start
    refused "did not answer"
}

@test "the environment does not choose the nft that answers" {
    stub 'exit 1'
    mkdir "${TESTDIR}/bin"
    printf '#!/bin/bash\ntouch "%s/decoy"\nexit 0\n' "${TESTDIR}" > "${TESTDIR}/bin/nft"
    chmod 0755 "${TESTDIR}/bin/nft"
    export LAB_ISOLATION_NFT="${TESTDIR}/bin/nft" PATH="${TESTDIR}/bin:${PATH}"
    start
    refused "status 1"
    [ ! -e "${TESTDIR}/decoy" ]
}

@test "every other phase passes without asking the kernel" {
    local phase
    stub 'exit 1'
    for phase in start started stopped release reconnect migrate restore attach; do
        run "${HOOK}" dev-01 "${phase}" begin - "${NFT}" < /dev/null
        [ "${status}" -eq 0 ]
        [ -z "${output}" ]
    done
    [ ! -e "${CALLS}" ]
}

@test "the VMs of a user session, whose libvirt is not root, are left alone" {
    stub 'exit 1'
    install_hook "$(( $(id -u) + 1 ))"
    start
    [ "${status}" -eq 0 ]
    [ -z "${output}" ]
    [ ! -e "${CALLS}" ]
}
