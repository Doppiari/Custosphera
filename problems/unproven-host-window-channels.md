# A local relay could leave a guest session labelled Host

Status: corrected in source and covered by the provenance and fullscreen
runtime contracts. Physical acceptance is pending.

## Symptom

A terminal whose own processes were readable could keep a grey Host
indicator while a session arrived through a Unix or loopback TCP relay.
An unconnected datagram socket similarly exposed no remote address. A
fullscreen Host terminal could also retain its previous indicator both
before a refresh and while the refresh was pending.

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

The resolver checks the relevant socket endpoints and rechecks their
peers and states along with the process tree. Anonymous pipes need both
ends in that tree, including inspected socket-pair companions and their
descendants. A separate surface needs compositor PID evidence. The
operation attachment uses the installed isolated Python argv and a
duplicate-free record for the runner's initial echo-disabled become
prompt. Verify Existing can relay a guest session and stays Unknown.

Live process-backed Host is withheld as long as a new connection can
start between polls without invalidating the presentation. The
diagnostic Host snapshot remains available.

## Regression proof

The surface provenance contract exercises same-user relays, pipe peers,
companion descendants, a stable inode whose peer changes, the operation
prompt and Verify Existing, and both phases of the real status bridge.
The fullscreen latency fixture starts SSH without changing focus. It
checks that the bar, ring, accent and keyboard baseline already indicate
Unknown before a request is sent and stay that way until the delayed
guest answer arrives.
