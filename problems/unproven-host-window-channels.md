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

A new connection can start between polls without any event. The
operator decided on 2026-12-07 that live Host may rest on evidence at
most one second old (ADR 0039, amendment of 2026-12-08): the resolver
refuses a proof that took longer, and the shell shows a Host answer only
until one second after it asked, re-asking every 500 ms.

## Live finding (2026-12-08)

A read-only probe of the running Machines panel refused it on every
check: two adapter event readers kept a spent heredoc pipe as stdin, the
operator's non-dumpable systemd user manager made every internal pipe
unprovable, and any process ending during the scan spoiled the pipe
proof. The fixtures had every process readable and the process table
still, so none of this showed. The adapter readers now use `/dev/null`
as stdin, the user manager and `(sd-pam)` are bound to the `user@` init
scope, and a scan spoiled by a change is repeated a bounded number of
times. A second probe found scans spoiled by the panel's status bridges
that did not say so: a pipe whose second end was listed late or held by a
child forked after the table was read, a descriptor listing failing as its
process ended, and a zombie child failing the executable read. These now
refuse as `process-tree-changed` and are rescanned. Probe live processes
read-only after changing the proof.

## Review finding (2026-12-08)

Two gaps remained. The operation runner cleared the password phase on the
first forwarded byte, so the operation terminal left Host at the first
keystroke of the become password, the defect first observed on the
Nitro; printable bytes, backspace and delete now keep the phase, and any
other byte clears it before it reaches the terminal. And the session check
found every process the window's terminal controls, but not one that only
holds it: `setsid ssh` typed in a Foot leaves the shell's session and tree
with its standard streams still on the terminal, and the Foot read Host
while it showed a Machine session. The Host proof now refuses when any
process outside the window holds the slave of a master the window holds.

## Regression proof

The surface provenance contract exercises same-user relays, pipe peers,
companion descendants, a stable inode whose peer changes, the operation
prompt and Verify Existing, and both phases of the real status bridge.
The fullscreen latency fixture starts SSH without changing focus in a
terminal that reads Host, holds the next answer back for 1.2 s, and
requires the bar to leave Host and the ring to return within one second
of the request that proved Host, before the answer paints dev. A
resolver fixture ages the evidence past the bound and requires
`host-evidence-stale`. The provenance contract binds the user manager
fixtures and their refusals, the ending and churning processes, and the
compositor adapter contract checks that both event readers hold
`/dev/null` as standard input. It also covers a pipe writer listed after
its reader, a writer forked after the table was read, a pipe descriptor
closing before its flags are read, a listing that fails once, and a
descendant that exits or stays a zombie while its executable is read,
and a `setsid ssh` or an unreadable operator process holding a Foot's
terminal from outside its tree. The operation lifecycle contract types
part of the password, requires the phase to hold, and requires it gone
before the newline enters the terminal.

## Live finding (2026-12-15)

On the Nitro no Foot could read Host, so the keyboard would have kept the
operator's old colours on a plain terminal whatever the presentation did.
The terminal-holder scan of the review finding above refuses an operator
process it cannot read, and `xdg-document-portal` keeps one for the whole
session: `fusermount3`, set-user-ID root, real UID the operator's. The
fixtures had no such process. The probe of 2026-12-08 that read a Foot
as Host predates that scan.

The helper is now bound to its exact argv and mount, its parent daemon's
executable and UIDs, the user manager above it and the portal's unit, and
may stay unread; anything less still refuses. A fixture builds the three
processes and breaks each fact in turn. To see which process refuses a live
window, read the resolver's `other` local at the refusal, and check that the
refusal is raised for that process and not after the bounded rescans ran
out, where `other` is only the last one read. Repeat the live probe after
every change to a whole-host scan.

## Review findings (2026-12-15)

- A question that landed while SSH was still connecting got an Unknown
  answer and was not repeated for 3 s, so the network showed 3 s after the
  connection instead of within one. The latency fixture only ever added an
  SSH that was already connected. It now has a pass that starts in state
  `SYN_SENT`.
- The scan for terminal holders skipped the processes of a separate window
  started below the Foot. With a terminal inside the terminal (`script`), a
  relay to a Machine under that window could write to the inner one while the
  Foot read Host. An SSH client there was already refused by name; any other
  program was not. The fixture uses both.
- The refusals for a process that cannot be read, and for processes that
  never settle, named a holder nobody had found. A wrong reason sends the
  reader to the wrong process, as it would have for `fusermount3`.

## Review findings (2026-12-16)

- The keyboard could hold the Host grey on a Machine's window. The focus
  accent drops every decision that a newer report overtakes, the one that
  removes the grey included, and a new title is a report: a guest that kept
  changing it kept the grey. The fixtures reported the window again only
  between two passes, never during one. The fixture now reports it during
  each resolution and each broker call. A limit on how long something may
  be shown must not depend on the thing that is shown.
- The shell timed its refresh from the answer and its evidence from the
  request, so slow answers made an unchanged Host window flicker. The live
  figures had come from calling the resolver, not from the shell, and could
  not show it. The latency fixture has a pass with five slow answers in a
  row.
- The scans skipped an unreadable process of another account, so
  `su -c 'setsid -f ssh …'` repeated the setsid defect as root. Slice, start
  and parent are readable for every account and say whether the window can
  have started it. The fixture has both sides: processes that must refuse,
  and a root program below another terminal, a system service and a later
  login, which must not.
- A QEMU started by hand, drawing in a window of its own, read Host. Its
  `/dev/kvm`, KVM objects or executable name refuse it now.

## Review findings (2026-12-17)

- The expiry of the keyboard's grey covered the grey a Host window leaves,
  and not the same grey left by the empty desktop. A Machine's terminal
  opened from an empty workspace, its title changing all the time, kept it.
  Every voided case of the fixture started from a Host window. The bound now
  starts from what is on the keyboard, whoever put it there, and the fixture
  starts from the desktop, from a report that lands while the desktop's grey
  is being written, and from a restarted service.
- Each report of an unchanged window dropped its Host answer, so a
  fullscreen terminal flashed the warning ring every 30 s and at each new
  title. A check required the drop for every new report; it now requires it
  for another window, and for the same one that its answer ends with its own
  clock.
- A Unix connection with both ends inside the window was accepted without
  looking for a third holder, which the pipes had had from the start. A rule
  about a channel has to be applied to every kind of channel.
- A serial line of a QEMU started outside the window, opened in a terminal,
  read Host: only masters held by the window were examined.
