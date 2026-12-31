# ADR 0077 - Every window wears the colour of its network

Status: Proposed

The rule is the operator's (2026-11-25): the host knows every open window
and marks each with a colour, Host grey included. The design below is
proposed until it is accepted on the Nitro. The operator changed the rule on
2026-12-17: only the focused window wears its colour, and one key shows all
of them (amendment below).

## Context

Until now the accent service coloured one border at a time, the focused
window's, and every other window had the theme's inactive border. On the
Nitro on 2026-11-29, with two SSH windows tiled, the one without focus
measured `#28313d` in both focus orders: a window on another network looked
like no window in particular until it was clicked. Three things made one
window simpler than all of them:

- focus itself was shown by the border colour;
- a Host answer is evidence at most one second old
  ([ADR 0039](0039-host-frame-around-fullscreen-guests.md)), so a grey
  border has to be proven again all the time, and a proof costs processor
  time;
- the compositor cannot be asked to forget a window's own border, so every
  window touched needs a receipt and a write back to the theme.

## Decision

Proposed, under Hyprland:

1. **Each border is its own window's answer.** The network of the Machine it
   reaches, Host grey for a proven Host window, and the theme's `text` tone
   for a window the host cannot place, the tone the bar already uses for
   unrecognised focus. Only while the trust-model theme, the one installed,
   is selected. Both of Hyprland's border states, active and inactive,
   get the same colour, so the colour does not depend on focus and moving
   focus writes no border at all.
2. **Focus is a halo.** Hyprland's window shadow draws it around the border,
   in the theme's `active_border` tone for the focused window and
   `inactive_border` for the others, soft and four pixels wide. The
   compositor moves it, so it cannot lag behind or name a wrong window, and
   no window changes size. No new colour is introduced. The halo is part of
   the compositor's configuration and names no network, so it needs no
   service and no receipt.
3. **One list, one painter, one more resolver.** The adapter's
   `windows-watch` publishes every mapped window (address, stable ID, PID,
   application name, XWayland flag, whether it can be on screen) when one
   opens, closes, moves, or comes on screen. A painter thread in the accent
   service owns every border; a separate resolver process answers for the
   windows without focus, through the same `stream` request the shell uses.
   The focused window's answer still comes from the existing loop, and the
   keyboard still follows only that one.
4. **The Host second holds for every grey border.** The grey is taken away
   before the proof behind it is one second old, counted from its request,
   leaving time for the writes themselves. A proof is renewed every 0.5 s.
   One resolver process renews them in turn, so only as many Host windows as
   fit in a proof's second are grey; the rest read Unknown until there is
   room. Which ones does not alternate. The focused window is proven by the
   focus loop and has to fit as well: a slow proof is asked for sooner than
   after 0.5 s, on both paths, then other windows give up their grey for it,
   and one too slow on its own reads Unknown steadily instead of flashing.
   A new title is the same window, so it voids no proof (2026-12-17, below).
5. **Windows that cannot be on screen are not asked about.** A window on a
   hidden workspace is asked as soon as it is shown; a Host one reads Unknown
   until then. While the session is locked or every connected panel is off,
   that is every window: no Host proof is renewed, every grey goes with its
   last proof and comes back with the first one after. Only a focused window
   that reaches a Machine is still asked about, for the keyboard. A window
   that takes the focus meanwhile is asked about once, because only its answer
   says whether it reaches one. (Since 2026-12-19 the keyboard shows no
   window's network while the session is locked, ADR 0039; the answer is
   kept for the unlock.)
6. **Receipts for all of them.** At most 32 windows are owned at a time. A
   receipt is on disk before the first colour of a window is written, and is
   dropped when the window closes. Stopping the service, starting it after a
   crash, or another theme gives every painted border back to the theme. The
   journal of the version before, with one window, is read and migrated.

Sway keeps its neutral border for every window: it can only colour whatever
has focus. The `windows-watch` verb answers 3 there, as the accent verbs do.

## Ruled out

- A dimmer tone of each colour for windows without focus: it adds colours no
  reviewed map holds, and a dimmed Unknown lands nine steps from Host grey.
- A thicker border for the focused window: it moves the content of every
  tiled window at each focus change.
- Painting the focused window from the painter as a mark of focus: two more
  writes for each focus change, and a wrong mark between them.
- Asking about every window in the focus loop: one slow proof would delay the
  focused window's answer and the keyboard.
- A resolver process for each window: the scans read the whole process table,
  and several at once cost several cores for no fresher answer.
- Only making other windows give way to a slow focused one: focusing a busy
  terminal would turn its neighbours Unknown although nothing about them
  changed.
- Grey that outlives its second on a window without focus, or grey for all
  Host windows in slower turns: an SSH started in such a window would keep
  reading Host.
- Leaving Host windows without focus on the theme's border: the rule asks for
  a colour on every one, and Unknown would look like an unpainted window.

## Consequences and evidence

The keyboard, the bar and the fullscreen ring are unchanged. A Host window
without focus costs what the focused one does: a proof twice a second while
it is on screen. Several of them keep one resolver process busy, up to one
core. Several slow Host windows at once, with many processes each, can exceed
what one process renews; those past the limit read Unknown although the bar
reads Host when they get focus. That is the safe side and is reported once
as `host-border-capacity`.

A window that stops being shown and comes back reads Unknown for the length
of one answer before its grey returns. A network colour stays until the next
answer says otherwise (2 s), as on the focused window.

A border stays until something writes another, so the second holds only while
the service runs and the compositor carries out its writes. A refused write
of a border that may be grey is tried again at least every two seconds, so the
grey goes within about two seconds of the compositor answering again. If the
service is killed, the last colours stay until it starts again, which first gives every
border back to the theme. The bar expires without it.

On the Nitro on 2026-12-17 the service used 39 to 48% of one core with two
windows on screen, and a focused Foot that reads Host flashed between grey
and the operator's colours. A title the window changed about once a second
voided each proof before it arrived, and one proof took up to 0.4 s. What was
changed in the proof and in the focus loop is in
[ADR 0039](0039-host-frame-around-fullscreen-guests.md), under the cases of
that day. On one fixture (four windows and 300 other processes, a Host
terminal focused that keeps changing its title, 35 s) the version before the
borders used 19 s of processor time, the first one with them 18 s and its
resolver process another 15 s, and this one 5 s and 5 s. The colours moved 48,
85 and 0 times while nothing about the windows changed. Most of what is left
is one proof twice a second for each Host window on screen.

In the same journal the keyboard alternated between the services colour and
the operator's about every two seconds while no border was written. An answer
that changed would have written that window's border as well, so this was most
likely the focus, going back and forth between the services window and one
that already read Unknown. The contract reproduces that journal by moving the
focus; the journal itself does not name the window.

`tests/fixtures/steady_host_grey.py` runs the service, its painter and the
resolver processes in real time on that fixture, while programs start and end
elsewhere and in the focused terminal: for a minute no border and no keyboard
colour may move, with a Host window focused and with one on a
network, and an SSH started in the Host window then shows within a second.
`tests/focus_provenance_accent_contract.py` runs five windows (a console and
an SSH on services, a Looking Glass on dev, a plain terminal and a window
without a PID) through the real resolver, adapter and painter against a
stand-in compositor, with focus changes, a closed window, a restart, another
theme and an SSH started in the terminal; it also runs random desks under a
fake clock and requires that no grey outlives its proof.
`tests/host_compositor_adapter_behaviour_contract.py` checks the list of
windows and the events that publish it, and
`tests/fixtures/surface_exit_latency.py` that the border of a Host window
takes the network within one second of an SSH starting in it. This is
software verification. The colours, the halo and the processor cost on a
real desktop are the Nitro check in the [roadmap](../roadmap.md).

## Amendment: the colour follows the focus, and one key shows the networks (2026-12-18)

This amendment is proposed. The operator's decision of 2026-12-17 sets points 1, 2, 4
and 5 below; points 3 (the same key for tiled windows) and 6 (the ring by
itself in fullscreen, in [ADR 0039](0039-host-frame-around-fullscreen-guests.md))
are additions proposed with it and stay open until the operator accepts them
on the Nitro.

Every window in its own colour made the desk hard to read: four tiled
windows in four colours, and the focus told only by a soft halo, which the
operator could not find at a glance. It also kept a resolver process proving
every Host window on screen twice a second.

1. **Only the focused window wears its answer.** The network of the Machine
   it reaches, Host grey under the one-second proof, or the Unknown tone.
   Every other window has the theme's inactive border, one quiet neutral
   (`inactive_border`, `#232d3a`) that is the same for all of them and is
   neither Host grey (`#8b949e`) nor the Unknown tone (`#f0f6fc`). The
   colour is written for the focused state only, with the theme's inactive
   tone for the other: when the focus moves, the compositor itself shows
   the neutral at once, and the service gives the border back to the theme
   right after. A colour cannot stay on a window that lost the focus.
   Between an update of the checkout and its apply, the adapter installed
   before this amendment refuses a colour for one state
   ([ADR 0080](0080-border-service-follows-its-own-file.md), point 6). The
   service then writes both states, as before, and takes the colour away with
   the write that follows the focus change, until the apply replaces the
   adapter.
   Between a focus change and the focused window's first answer, that
   window wears the theme's active border (`active_border`, `#d0d7de`), as
   any desktop marks focus. It claims nothing and is not written for the
   purpose: the compositor shows it with the focus. Its lightness is far
   from Host grey (contrast 2.1 to 1) and near the Unknown tone (1.3 to 1),
   which also claims nothing. Writing the Unknown tone there instead would
   put a receipt and a border write ahead of every focus change's answer,
   so the window's real colour would come later and every focus change
   would flash white first.
2. **No proof for a window nobody sees the answer of.** While nothing shows
   the other windows' answers, the painter forgets them and asks the
   resolver process nothing; the process is started the first time it is
   needed and then waits. The focused window is still proven by the focus
   loop, as before, and the keyboard follows it.
3. **"Show networks", Super+N.** The key shows every visible window's own
   answer on both border states for four seconds; pressed again while they
   show, until the next press. An answer is never an old one: every window
   but the focused one is asked again, and wears the Unknown tone until its
   answer comes; so does one that comes back on screen while they show. An
   answer asked for before that and still under way is dropped when it comes,
   also when the window left and came back so fast that the painter reads both
   lists of windows at once: it takes in every list, in order, before it paints.
   Hyprland takes the key also while a guest viewer holds the
   keyboard or inhibits shortcuts (`dont_inhibit`), so a fullscreen guest
   cannot keep it away. Since 2026-12-26 the laptop's volume up, volume down,
   mute, brightness up and brightness down keys pass the same way: the
   speakers and the panel belong to the host, and a guest has nothing of its
   own to change with them when they are pressed alone (a managed Linux guest
   uses Alt with the volume keys, which still reaches it). No other key does.
   A fullscreen window without the focus, on a second output, shows nothing:
   it has no border, and the ring is drawn for the focused window only.
   Super+N runs `privatestack-focus-accent show-networks`, which signals the
   accent service's main process (`SIGUSR1`) and asks the shell to show the
   fullscreen ring. Sway has no per-window colour and no ring, so the key
   is not bound there. The service and the shell each keep the cycle on
   their own four-second clock. A press within a moment of the end of a
   brief show, or a press one of them misses, can put them one step apart:
   the borders held while the ring is off, or the reverse. Either side shows
   only its own fresh answers, never another's, so this never shows a wrong
   colour. A fullscreen window has no border and a tiled one no ring, so
   the gap shows only when a window leaves or enters fullscreen during a
   show, and it closes once the next brief show ends.
4. **The halo goes.** The window shadow is off: the focused window's colour
   is the mark of focus, and the others' one neutral says they have none.
5. **The Host second is unchanged.** Grey on the focused window, and on
   every window while the networks show, never outlives its proof; the
   planner of point 4 above holds for the windows shown.
6. **The keyboard says what the keyboard light does.** The service writes
   `$XDG_RUNTIME_DIR/hyperlab/keyboard-light.json` when the focus or its
   answer changes. A confirmation names the surface, Machine and network.
   The service checks a new fullscreen guest's colour again after two
   seconds and renews the record every ten seconds by reading the colours
   and brightness. A keyboard that could not be reached is asked again after
   a minute, also when no colour is waiting to be written. It removes the
   record on exit. The shell requires a
   fresh match before hiding the fullscreen ring. Missing, unreadable or
   earlier versions of the record keep the ring visible.

Ruled out: dimming the windows without focus (another colour no reviewed map
holds); keeping each window's colour and marking focus with a thicker border
(it moves the content of every tiled window); writing every window's colour
for the inactive state as before and painting the focused one differently
(two writes at each focus change, with a wrong window marked in between); a
separate key for tiled windows and for the ring (two keys for one question).

What changes in the evidence above: four windows on a busy host no longer
keep the resolver process busy. On the fixture of
`tests/fixtures/steady_host_grey.py` with only the focused window shown, the
resolver process is asked about no window at all for a minute; with the
networks held it behaves as before. The colours, the neutral and the key under
a fullscreen Looking Glass window are the Nitro check in the
[roadmap](../roadmap.md).
