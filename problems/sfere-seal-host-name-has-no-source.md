# The Sfere seal cannot engrave the host's name

Author: [importriri](https://github.com/importriri).

Status: deferred; the host's label carries words true of every host
([ADR 0069](../docs/adr/0069-sfere-seal.md)).
The page was removed on 2026-12-30, so nothing needs this any more.

## Symptom

The seal's design engraves the host's name on one of the keystone's blades
and repeats it under the word "Host". The shell has no source for that
name, so the seal cannot show it.

## Root cause

`ShellState.qml` reads the product identity, the status bridge, the Machine
and network inventories, GPU ownership and the trust claim. None of them
carries the host's name: `hyperlabctl` knows it (`host_hostname`, or the
system's own name) but no read the shell already runs returns it. The seal
may draw only facts from sources the shell trusts, and a name typed into the
view, or one read from a new file, would be neither.

## What the seal does instead

The label above the keystone says "Host" and "every path passes here",
true of every host, so nothing pretends to know a name it was not given.
The blades, and the words once engraved on them, are no longer drawn
(operator, 2026-11-30), so the label is the only place the name would go.

The Machines band once labelled the same gap **Host name unknown**. It now
shows the name the telemetry bridge reads from the kernel
([the band's note](machines-band-host-name-was-a-literal.md)).

## To close it

The source now exists: the telemetry bridge reports the kernel's name,
validated there and again in `ShellState.qml`, as `hostName`, empty when
unreadable or stale. Pass it to the seal's host label, and have the Sfere
contract compare the label with the fixture's name.
