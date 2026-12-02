# A window took a Machine's colour before it showed that Machine

Found by review of the first version of the detected-transport resolver
(ADR 0039, amendment of 2026-11-30), on fixtures, before it reached Nitro.

- `virt-viewer --connect qemu:///system --wait srv-tz-01` read services
  while it was still waiting for a stopped Machine: the domain came from
  its arguments.
- `remote-viewer spice+unix://.../arch-dev-vfio.sock` read dev as soon as
  some process listened on that path, connected or not.
- An unregistered Looking Glass client read the one Looking Glass Machine
  with a live SPICE listener, which need not be the domain writing frames
  into the shared-memory device.
- An SSH query run in the background of a Foot, with its output
  redirected, coloured the terminal although the terminal still showed the
  local shell; a process drawing a second surface beside its terminal gave
  both the same colour.
- A policy file with `network_profile` twice read its last value, and an
  unreadable window process was skipped rather than refusing the window.

## Cause

The resolver took what a client was asked to reach, or what was available
to it, for what it showed. A session ID says a process belongs to a
terminal's session, not that its output is on the screen.

## Fix

A viewer is bound only by its live connection: the kernel's Unix socket
table names the server path of the socket's peer, or the viewer's loopback
TCP connection has an accepted end owned by the QEMU user; that endpoint
must be the one libvirt passed the QEMU whose PID its root-owned record
names, for that domain. The exact accepted socket inode must be held by
that process: another process can replace a socket pathname, including
under the same shared UID. Every directory above the root-owned record
must also be root-owned and not group/other writable (or sticky), because
directory ownership permits renaming even files owned by root. Unreadable
server fds or QEMU-owned record directories therefore keep detected
viewers and Looking Glass Unknown, which is the case with libvirt's own
layout today; the registered path remains available. Looking Glass takes the one running domain started
with the device, and its SPICE connection must agree. A terminal transport
must run in the foreground group of the one pseudo-terminal the Foot holds,
with its standard streams on it. A same-session background query with all
streams redirected is excluded, so it does not suppress a proven
foreground SSH session. Every process of the window must be
readable, YAML keys may not repeat, and policy files are read and checked
through one descriptor without following links. `virsh console` reads
Unknown: nothing readable without privilege names the domain it attaches.

## Test

`tests/surface_provenance_contract.py` keeps each viewer's arguments fixed
and reads Unknown while it waits, the Machine while it is connected and
Unknown again once only the connection closes; it moves the device between
domains with the client's descriptor and SPICE connection fixed; it puts a
redirected background SSH query in a Foot's session, gives a Foot a second
master, and reads a duplicated key, a redirected network file and an
inventory replaced between check and read. `check_kernel_socket_table`
reads the live kernel's socket table. The catalogue in `tests/MUTATIONS.md`
records each break turning one of these red.

The replacement-server regressions leave the domain record, command line,
path or port and UID unchanged, moving only the accepted socket away from
the domain process. The record-replacement regression renames an existing
root-owned record and rewrites the process arguments to match, with both
writable and QEMU-owned record directories. A terminal regression puts a
proven foreground SSH session beside a redirected background query and
then makes that query unreadable to confirm that refusal still applies.

## Finding nothing is not proving nothing

A later review noted that an empty detection and a refusal both read
Unknown, so nothing was wrong yet, but a window whose process had
vanished, a disowned SSH session reparented out of the Foot's tree, a
`zellij` client and a `mosh-client` all returned "no transport". A rule
that turns such windows into HOST would have read them grey. Each now
refuses (`window-process-gone`, `session-outside-window`,
`multiplexer-client`, `relayed-session`), and ADR 0039 states that an
empty result is not evidence of HOST. `check_cannot_tell` in
`tests/surface_provenance_contract.py` covers every case, together with an
SSH client holding a second established connection, which reads
`ssh-peer-unproven`.
