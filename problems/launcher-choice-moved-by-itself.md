# The launcher's choice moved by itself

Author: [importriri](https://github.com/importriri).

Status: corrected, software-verified. Not yet looked at on a laptop.

## Symptom

`SUPER + SHIFT + V` lists the running Machines the host clipboard may be sent
to. ADR 0020 says there is no default target, but the first Machine was
highlighted on opening and Enter sent to it at once. A Machine reached with the
arrows could also lose the highlight to another one before Enter, so a copied
password could go to a Machine of another network.

## Cause

The highlight was a position in the list, and three things moved it:

- the inventory is read about every 30 seconds, and each read makes the list
  again even when nothing changed. `onResultsChanged` then put the highlight
  back on the first row;
- a row took the highlight when it became hovered. Qt also reports that when
  the row moves and the pointer does not: with the pointer lying on the list,
  eleven presses of Down reached the sixth row, because each scroll gave the
  highlight to the row now below the pointer. Opening the list under the
  pointer did the same;
- a position means another Machine as soon as one above it stops.

Nothing compared the Machine with what its row had shown when Enter arrived.

A fourth defect was hidden by the first ones. Nested tap handlers all receive
the same tap, so the empty handler of the card never kept a click inside it
from the handler that closes the list. A click on a row closed the list anyway.

## Correction

- The choice is the entry's own identity. The position is computed from it, and
  is none when the entry is not listed. The clipboard list never chooses for
  the operator, neither on opening nor when the chosen Machine leaves.
- A Machine is remembered with the network its row showed when it was chosen.
  If it no longer runs there when Enter is pressed, nothing is sent and the
  notice says "NAME changed, choose again".
- The pointer chooses a row only when it moves inside it. When a row and the
  pointer meet, the shell only notes where the pointer is. Comparing with the
  last place seen over a row was not enough: nothing follows the pointer off
  the rows, so one that had come to rest on the foot of the card looked as if
  it had moved when a longer list brought a row under it. The first report
  after an opening is never a movement either, because the pointer may have
  moved while the list was closed. In the clipboard list a click sends only to
  the row already chosen, otherwise it chooses it.
- The outside handler looks at where the click was.
- The notice keeps its own words while it fades. Before, a failed or unanswered
  send read "Sent to NAME" for the last tenth of a second.

The other lists still open on their first row and go back to it on typing, but
a refresh keeps the row that was reached.

## What stays open

The check compares with the last inventory the shell read, which can be about
30 seconds old. The bridge checks again that the Machine runs before it sends, but
does not know which network the row showed.

## Regression proof

`tests/host_quickshell_clipboard_contract.py` drives the real components with
key and pointer events. The mutations are in `tests/MUTATIONS.md`.
