# A local relay could leave a guest session labelled Host

Status: corrected in source and covered by the provenance and fullscreen
runtime contracts. Physical acceptance is pending.

## Symptom

A terminal whose own processes were readable could keep a grey Host
indicator while a session arrived through a Unix or loopback TCP relay.
An unconnected datagram socket similarly exposed no remote address. A
fullscreen Host terminal could also keep its previous indicator and hide
the warning ring while a refresh was pending.

## Root cause

A listed socket, an accepted connection's UID and a known executable did
not establish which session reached a window. Even under the same UID a
peer could relay a session, and a viewer executable could be present
before the compositor mapped its window. The status exception admitted
more commands than the shell needed, while the actual Looking Glass
health check's SSH phase had no status binding. A process could disappear
between the initial scan and the Host answer, and a policy table missing a
domain could still clear a peer in that domain.

## Fix

The resolver checks the relevant socket endpoints and rechecks the
process tree before returning Host. A separately mapped surface needs
compositor PID evidence. The operation attachment and the shell's exact
libvirt and SSH observations have explicit bindings. Shell and focus
accent expire the previous Host proof before a refresh waits for a new
one.

## Regression proof

The surface provenance contract exercises same-user relays, a missing
domain policy, an ambiguous viewer, a changing process tree and both
phases of the real status bridge, a browser with its crash helper outside
its tree (Host) and with that helper relaying to a daemon or being an ssh
(Unknown), and the system bus and pulse servers checked by their account
and binary. The fullscreen latency fixture starts
SSH without changing focus and checks that Host expires while the
replacement answer is withheld.
