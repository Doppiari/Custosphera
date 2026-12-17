# Host grey flashed on a focused window that kept changing its title

Author: [importriri](https://github.com/importriri).

Status: corrected in source and covered by the provenance and focus accent
contracts. The check on the Nitro with the new service applied is pending.

## Symptom

On the Nitro on 2026-12-17 a focused Foot that the resolver read Host every
time it was asked alone did not keep its grey. The service's journal had the
border and the keyboard go `host`, then `expired` or null, then `host` again,
often within one second, next to `host-border-capacity`. The service used 39
to 48% of one core.

## Root cause

A Host grey stands for a proof at most one second old, so the next proof has
to arrive in time. Three things kept it from arriving:

- Every report of the focused window voided the answer under way and the one
  shown. A new title is such a report, and Hyprland sends two for each title.
  The Foot changed its title about once a second and one answer took 240 to
  407 ms, so many proofs were dropped just before they were done.
- A refresh had to finish before the shown proof expired, also when it had
  expired already. That deadline was in the past: the new proof was refused
  as stale and the window was asked about again three seconds later.
- One proof listed the descriptors of every process on the host five times,
  most of them in checks that each made their own list.

A keyboard that alternated between a network's colour and the operator's in
the same journal was most likely something else: no border was written
meanwhile, so the focus was probably moving between two windows that each kept
their answer. The journal does not name the window.

## Fix

A report of the same surface (PID, application name, window, X11 flag) leaves
the answer and its clock alone; it only brings the next question forward, no
sooner than half a second after the last one. An expired proof bounds nothing.
A scan spoiled by an unrelated process leaves the keyboard the proof it has,
as it already did for the border.

A proof makes two looks at the host and lists each process once in each. The
checks share the listing of their look, never that of the other look or of an
earlier answer. The second look is what finds a process that changed during
the proof ([ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md)).

## Regression proof

`tests/surface_provenance_contract.py` counts the process files one answer
reads among 300 other processes, requires two listings of each, no fewer in a
second answer, and a refusal when a process takes a channel of the window
between the looks or between two answers.
`tests/focus_provenance_accent_contract.py` sends 400 title reports in 20 s
and requires no more questions than without them, and runs
`tests/fixtures/steady_host_grey.py`: the real loop, painter and resolver
processes for a minute, in which no colour may move while programs start and
end elsewhere and in the focused terminal.
