# The Machines band always read "Host name unknown"

Author: [importriri](https://github.com/importriri).

Status: corrected, software-verified.

## Symptom

The Host row at the top of the Machines page read **Host name unknown ·
reaches every network · …** on every host, the Nitro included, whose name
is `hypervisor-01`. Read on a working desktop, "unknown" looked like a
platform that had failed to start.

## Root cause

The words were a literal in `NetworkBand.qml`. No read the shell made
carried the host's name, so nothing could ever replace them, and the
literal put a failure word where there was no failure, only a missing
source ([the seal's note](sfere-seal-host-name-has-no-source.md)).

The shell may not read kernel files itself: the telemetry contract keeps
`/proc/` and `/sys/` out of QML, and the bridge
`/usr/local/bin/privatestack-telemetry` owns that boundary.

## Fix

The telemetry bridge, which already runs as the user and reads kernel
status files for the shell, adds a `host` reading: the kernel's name from
`/proc/sys/kernel/hostname`. Only an RFC 1123 host name followed by the
kernel's single newline is a name. A missing or unreadable file, non-UTF-8
bytes, the kernel's `(none)`, surrounding whitespace or an invalid label is
reported as unreadable, with no name; nothing is trimmed into one.

`ShellState.qml` checks the same grammar again and exposes `hostName` only
while telemetry is current. The band starts its line with that name
(**hypervisor-01 · reaches every network · …**). Without one, the title
**Host** stands alone and the line starts with **reaches every network**;
no wording says "unknown".

## Regression proof

`tests/host_quickshell_telemetry_contract.py` runs the bridge's reading
over files holding valid and invalid names, a missing file and a
directory. `tests/machine_showcase_contract.py` renders the band with the
fixture's name and then with a missing, null, invalid, numeric, malformed
and stale reading. The breaks and their red checks are in
[the mutation catalogue](../tests/MUTATIONS.md) ("The Machines band names
the host").
