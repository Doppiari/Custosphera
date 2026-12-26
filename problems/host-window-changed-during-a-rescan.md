# A new command in a Host terminal looked like an outside process

Author: [importriri](https://github.com/importriri).

Status: corrected in source and covered by the surface provenance contract.

## Symptom

In the steady window test the focused terminal lost its Host grey for about
0.4 seconds. Its border went to Unknown and the keyboard went back to the
operator's colours. Both then returned to Host. Delaying a process table
read reproduced that sequence with the refusal `session-outside-window`.

## Root cause

The resolver checks which processes hold the pipes and terminals of a
window. If another process exits before its descriptors can be read, it may
have passed a channel on. The resolver reads the process table and the
descriptors again to find the new holder.

That fresh table could include a command the shell had just started. The
scan still used the old list of processes belonging to the window, so the
command looked like an outsider holding the terminal. The reverse was also
possible in the second look, after the last check of the window's process
tree. A new background child without a terminal could have a connection to
a Machine that the resolver never inspected, and the window still read Host.

## Fix

Before either scan uses the fresh table, `HostLook.again()` checks the
processes under inspection and their children. A changed or missing member
or a new child invalidates the whole proof. The resolver can try again from
the start while the window process is unchanged, under the existing attempt
limit and evidence deadline in
[ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md).

## Regression proof

`check_window_during_rescan()` in `tests/surface_provenance_contract.py`
ends an unrelated process just after the first or second process table read.
A local command must leave the terminal Host and an SSH session must show
its Machine's network. A background child connected to a Machine, an outside
holder of the terminal and a job reparented outside the window must all
refuse Host. The steady window test still runs the service for a minute and
requires every colour to stay put until the session changes.
