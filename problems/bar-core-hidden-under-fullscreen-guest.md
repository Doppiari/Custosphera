# The bar core is hidden while a guest is fullscreen

Author: [importriri](https://github.com/importriri).

Status: open, recorded only. No change addresses it yet; Nitro and Predator
acceptance of the bar core stays open.

## Symptom

The host bar's core and its focus item answer "where am I typing?" (ADR
0064): the core takes the domain colour of the Machine that owns the focused
window, grey for the host, hollow with the word **Unknown** when focus cannot
be placed. Both live on the host bar. A fullscreen window covers the bar, so
exactly while a guest viewer is fullscreen, the moment a guest could imitate
the host, the bar's answer is not on screen.

## What still holds

The fullscreen frame of
[ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md) is drawn
on the overlay layer above every window. It uses the same focused-surface
provenance (`ShellState.fullscreenFrame` reads
`ShellState.focusedProvenance`), so a fullscreen guest still gets a host-drawn
ring in its domain colour, or the Unknown tone while the surface is
resolving, unresolved or unavailable. A fullscreen window nobody registered,
a plain host terminal included, gets the Unknown ring too. Since 2026-12-18
the ring shows the answer in words for a few seconds ("dev-01 · Dev", "Not
verified" with a reason), and the focus-trust keyboard tells a verified
guest's network in between; around a window the host cannot place, or
without a keyboard light that follows the focused window, the ring stays. It
comes back after 20 seconds without any input, when that light may be out.

## The gap

The ring is still not the bar's answer:

- its label is short and comes for a few seconds; the sphere's shape is not
  drawn there;
- Unknown has no hollow drawing there: the ring uses the Unknown tone, the
  bar's word for it, but not the hollow core.

## Not done here

The change that built the bar core (`tests/bar_core_focus_contract.py`) left
fullscreen out of scope by design. Closing the gap needs a decision on what
the overlay may draw over a fullscreen guest (words, a sphere, a hollow
state) without taking input or reserving space, which belongs with ADR 0039.
