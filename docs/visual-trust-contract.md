# Visual trust contract

The HyperLab desktop uses color for two different jobs. Theme color identifies
the active visual palette and focus. Trust color identifies a security or
workload domain.

Those meanings must not be collapsed into one signal.

## Trust domains

The current domain colors are:

| Domain | Color |
| --- | --- |
| clean | `#72f2a5` |
| dev | `#5b8cff` |
| services | `#35e4dd` |
| dirty | `#ff9d45` |
| lab | `#b184ff` |

GPU handoff uses the trust ladder:

```text
clean(3) -> dev(2) -> dirty(1) -> lab(0)
```

During one boot the GPU may only move down that ladder. Raising GPU trust
requires a reboot.

`services` is a network/security domain but is not a GPU-handoff rung. UI code
must not infer the GPU ladder from the visual domain list.

## Window focus

Under Hyprland with the trust-model theme, the focused window's border wears
its own answer (operator decision of 2026-12-17,
[ADR 0077](adr/0077-every-window-wears-its-network.md), amendment of
2026-12-18): its network, Host grey for a Host window, or the neutral text
tone when the host cannot place it. Every other window has the theme's
`inactive_border`, one quiet neutral that is the same for all of them and is
neither Host grey nor the Unknown tone. The colour is written for the focused
state only, so the compositor takes it off the moment the focus moves, and
no window changes size. No proof is asked for a window whose answer nothing
shows.

"Show networks", Super+N, puts every visible window's own answer on its
border for four seconds. A second press keeps them visible until the next
press. The focused window keeps the answer the focus loop maintains.
Every other visible window reads Unknown until a fresh answer arrives.
The compositor takes the key even while a guest viewer holds the
keyboard or inhibits shortcuts. A fullscreen window shows
the ring instead, and only when it has the focus: one without the focus, on a
second output, has neither border nor ring.

A fullscreen window has no border and covers the bar. The host ring of
[ADR 0039](adr/0039-host-frame-around-fullscreen-guests.md) shows by itself
for three seconds, with the Machine and its network or `Not verified` in
words, when a window not proven Host becomes fullscreen, gets the focus or
changes its answer, and with Super+N; the focus-trust keyboard tells a
verified guest's network in between. The host keeps the ring visible until
it reads a keyboard confirmation for the current surface, Machine and
network issued after the cue began. Around a window the host cannot place,
while the keyboard light does not follow the focused window, or when the
Appearance setting says Always, the ring stays. It also comes back after 20
seconds without any input, when the keyboard light may have gone out.

Host grey on a border is bound like Host everywhere else: it goes before the
proof behind it is one second old. When the networks show and there are
more Host windows on screen than the host can keep proving, those past the
limit read Unknown, never an old grey. A window on a hidden workspace is not
asked about; its Host grey goes, and comes back with a new answer when it is
shown.

Every other theme, and Sway under any theme, keeps its own neutral borders:
no window border there says anything about a network. The bar, the fullscreen
ring and the keyboard follow the focused window only, everywhere; Super+N is
not bound under Sway.

Compositor limits are part of the contract. Hyprland can apply per-window
active/inactive border overrides; Sway's standard client color classes are
global. The host must not fake a per-window trust border by recoloring every
unfocused client together.

Where Sway cannot express the intended border semantics directly, the trust
signal belongs in an adjacent indicator owned by the HyperLab UI rather than in
a misleading compositor rule.

## The list of windows

`privatestack-compositor-adapter windows-list` says, under Hyprland, which
windows stand on each workspace, the hidden ones included. No surface shows
it yet. It is one line of JSON: `windows`, at most 200 of them, and `omitted`,
how many more there are. Every window has the same fields:

| Field | Value |
| --- | --- |
| `workspace` | The compositor's number; negative for a special workspace. |
| `x`, `y`, `width`, `height` | The part of its own screen the window covers, from 0 to 1, cut at the edges; null when its screen is not known. |
| `state` | `host`, `machine` or `unverified`. |
| `machine`, `network` | The Machine and its network, for `machine` only. |
| `reason` | Why the window is not verified, for `unverified` only. |
| `asked_ms` | Milliseconds from the start of the command to the question about this window; null when it was not answered. |

The answer is the one that colours the borders: the list asks the same
resolver, with the process, the application id, the window address and the
X11 flag, and keeps no rule of its own. A window's title, application id and
text are never in the list, because a Machine can write anything there, and
the title does not reach the resolver either.

Host is bound here as everywhere else. The list stops asking after 0.9
seconds and never says `host` on evidence a second old. A surface that shows
it starts a monotonic clock when it runs the command, not when the list
comes, and takes `host` away when that clock reaches `asked_ms` plus 1000: a
list that is late on its way is then late on the clock too, and one that comes
after that time never shows `host`. The clock starts a little before the
command counts, so Host can end early and never late.

The reason is the resolver's own code, or one of these: `not-read-in-time`
for a window there was no time to ask about, `host-evidence-stale` for a Host
answer that came too late, and `resolver-unavailable` when the resolver is
missing or refuses, when its answer does not hold together, or when the
application id is too long for it to read. Such a window takes no answer away
from the others.

A compositor that fails, does not answer, or answers something else than one
list of windows and one of screens, each named once, gives an error and no
list, within two seconds. Under Sway the verb ends with status 3: the list is not
available there.

## Keyboard RGB

The Nitro keyboard is another output for the same semantic model, but it is not
restricted to trust display.

The control panel is intended to expose several RGB sources:

- Trust: derive colors from HyperLab trust state;
- Theme Sync: derive colors from the active palette;
- Ambient: sample monitor regions and map them to the four keyboard zones;
- Static: one color across all zones;
- Per-zone: four explicit colors;
- Gradient: interpolate a small palette across the zones;
- Load/Temperature: map measured system state to color;
- Audio Reactive: derive color from PipeWire level data.

Hardware-native animated effects remain a separate capability and stay hidden
until their exact WMI path is physically validated.

All modes share brightness and rate policy. Monitor or audio reactive modes must
include smoothing and a bounded update rate because the keyboard path crosses a
reverse-engineered platform WMI interface.

## Source of truth

`tools/palette/palette.yml` owns one top-level semantic domain palette. Theme
variants own appearance tokens only; the renderer merges the same domain tokens
into every generated GTK, Waybar, Rofi, Foot and Sway fragment.

The Control Center consumes those generated tokens instead of carrying a second
set of hexadecimal domain colors. Static domain assets and tests must match the
same semantic values.

Terminal ANSI slots are theme appearance as well. They have their own palette
tokens rather than borrowing `dev`, `lab` or `services`; changing trust policy
must not recolor ordinary terminal ANSI output as a side effect.

Palette-specific theme accents remain separate. Changing the theme must not
silently change what `clean`, `dev`, `dirty` or `lab` mean.

## Host-owned window provenance

Trust identity belongs to the hypervisor, not to the guest. A guest must never
be able to declare itself `clean`, `dev`, `dirty`, `lab` or `services`.

For a managed VM surface, the host resolves the domain identity to its reviewed
VM specification and derives trust identity from `network_profile`. Looking
Glass, SPICE and future seamless-application surfaces inherit that host-owned
provenance. Guest-provided window titles, application IDs and application names
are presentation metadata only and are not authority for trust classification.

`HOST` is the host's own surface: the empty host desktop (the focus
snapshot with no process, application ID or window) or a host window, a
Wayland surface whose processes the host reads and finds reaching no VM,
the product's own windows included (operator rule of 2026-11-25,
[ADR 0039](adr/0039-host-frame-around-fullscreen-guests.md), amendment of
2026-12-06). A host process does not establish what its window shows by
its name (a plain terminal can hold an ssh session to any Machine), so the
host proves it from every process of the window, as below. A window it
cannot read through is an unverified window: no trust identity, no domain
colour, `Focus: Not verified` in the bar, and the ring in the Unknown tone
when fullscreen (same ADR, amendments of 2026-11-25 and 2026-12-18). `HOST` is not a
sixth network domain and must not be represented as `clean`.

A window nobody registered that gives access to a Machine takes that
Machine's network, however it was opened (same ADR, amendment of
2026-11-30): an `ssh` in the foreground of a plain terminal, a viewer
connected to a Machine's display, an unregistered Looking Glass client.
The host proves it from passive evidence only: the real executable of the
process, the one surface the window's terminal draws and the terminal's
foreground job, and a destination matched without running anything (the
SSH client's established peer against the Machine's runtime inventory
address, subnet and bridge neighbour; the display endpoint libvirt gave
the running domain, for a viewer that is connected to it; the domain
started with the shared-memory device, for Looking Glass). A viewer that
is waiting or detached, and `virsh console`, read `Focus: Not verified`. A shared QEMU
user, a socket path or a port cannot establish a domain: display proof
needs the accepted socket in that domain's QEMU descriptor table and a
libvirt PID record on a path only root may rename entries in. Where libvirt
keeps its records in a directory the QEMU user owns, as it does today, an
unregistered viewer or Looking Glass client therefore reads `Focus: Not verified`;
registered transports are unchanged. A background query with all its
streams redirected does not hide a proven foreground SSH session.
Two sessions to Machines on different networks read the least trusted of
them, in the order clean, dev, services, dirty, lab. Anything unproven (an
unmatched or ambiguous destination, a proxy, a multiplexer client, a relay
such as `mosh-client` or `systemd-run`, a session member outside the
window's process tree, a process the host cannot inspect, a terminal server
drawing several windows) stays an unverified window. A positive Host proof
reads a stable process tree, checks its open descriptors against the
complete reviewed network policy, and accounts for
its transports, pipes and local socket peers. Unproven Unix and TCP relays and
datagram sockets with no verifiable destination keep the window Unknown.
The local DNS exchange, the reviewed operation attachment and the
Machines shell's fixed status queries each have their own binding. A
descendant viewer or terminal can own its own channels when the
compositor confirms its separate Wayland surface and it cannot draw on
this window's terminal. An unreadable or gone process, a window without a
PID, and an XWayland surface with a client-declared PID read
`Focus: Not verified`.

A Host window reads `Focus: Host` in grey, with no ring when fullscreen,
on evidence at most one second old (operator decision of 2026-12-07,
ADR 0039 amendment of 2026-12-08). The resolver's whole proof, its final
revalidation included, must finish within one second of the request, and
the shell shows the answer only until one second after it asked. A Host
window is re-asked every 500 ms, so an SSH started in it takes its
network, or reads `Focus: Not verified` with the Unknown ring, within one
second. In focus-trust the keyboard turns the Host grey too, as it does for
the empty desktop, under the same one-second bound (operator rule of
2026-12-15). A Host window never moves wallpaper.

Every window has an explained result: Host, a network, or
`Focus: Not verified` with its reason in plain words (the bar's accessible
description and Diagnostics). The browser case observed on 2026-12-06,
an unconnected UDP socket, reads "A datagram socket can send to any
address, so its destinations cannot be proven" and stays Unknown until
its destinations can be proven.

The canonical visual identities remain:

- `clean`: green;
- `dev`: blue;
- `services`: cyan;
- `dirty`: orange;
- `lab`: violet;
- the empty host desktop and a Host window: neutral grey HOST identity
  with no ring;
- unverified window, or a Host window whose evidence is older than one
  second: neutral outline and `Not verified` in the bar, and the ring in
  the same Unknown tone when fullscreen;
- unclassified machines: neutral outline and transparent fill; `external` for
  a domain outside a readable registry, `unclassified` for a registry Machine
  without a resolved identity, `membership unknown` when the registry is
  unreadable; never a trust-domain colour or the HOST grey identity
  ([ADR 0060](adr/0060-external-machine-visibility.md), Proposed visual rule).

Unreadable product membership cannot imply an external lifecycle. Observed
rows then say `membership unknown` (recovery detail lifecycle `unknown`);
unclassified identities retain the neutral outline and transparent fill
specified by ADR 0060.

The selected appearance theme is independent from those meanings.

### Spheres are Machines

[ADR 0064](adr/0064-spheres-are-machines.md) (accepted, operator decision
2026-11-02) gives these identities one shape. Every Machine is a sphere
tinted with its domain colour; the host is the grey product symbol, drawn on
the host only (product glyph, idle desktop, host wallpaper, lock surface)
and never tinted there. A Machine's state is shape and light, never colour
alone: lit when running, a dark body with a coloured rim when shut off, a
moving arc only while a transition is reported, a dimmed body with a pause
notch when paused or suspended, a dashed ring when disposable, the GPU token
on its ring when it owns the GPU, and the neutral outline above for an
external or unclassified domain. The domain is also written as a word beside
the sphere where space allows. `MachineSphere.qml` is the one drawing every
surface uses. The HOST grey sphere is the host's own: the component draws it
only when its caller marks the sphere as the host, and draws the neutral
outline for any other Machine whose provenance says `host` (a proposed
component choice of the ADR).

The product symbol's arcs and ring carry no trust claim. Its core in the host
bar does: it takes the colour of the Machine that owns the focused window,
and grey only while the host itself has focus, drawn by the host from the
host-owned provenance below, so no guest can fake it (ADR 0064). When focus
cannot be proven to belong to the host or to one Machine (still resolving,
unresolved, unavailable, a stale focus source, or a Machine inventory that
names that Machine in another domain) the core is drawn hollow, an outline
in the neutral text tone, and the focus item beside the bar's readouts says
`Focus: Not verified`. A verified viewer reads `Focus: dev-01 · Dev`, for
example, and the empty host desktop reads `Focus: Host`. The segment draws
the corresponding Machine sphere, host sphere or neutral outline. The
border and wash follow the proven palette identity, with the neutral text
tone for unrecognised focus. The words stay in the primary text tone. Only
the Machine name may elide. Its accessible name keeps the full sentence, and
its accessible description the reason a surface is not verified (a refused
viewer registration, a window nobody registered, a pending request or a
stale focus source). The item takes one line in every state.
The resolver answers for the focused process, independently of its window
title, clipboard and guest-agent data. The matching inventory row confirms
the Machine state. An unsupported state such as `crashed`, or an unconfirmed
state (`state not confirmed`), follows the network on the same line, beside
the neutral sphere (under it on a rail narrower than 1280 pixels). The core and the network word retain the verified identity.
An incomplete domain palette makes both signals unrecognised until the
palette is complete again. On every snapshot, including the unchanged-window
heartbeat, the bar waits for the fresh answer before naming a Machine.
A new colour fades in over the expansion motion token (180 ms),
instantly with reduced motion, and never blends through another hue. The
idle desktop, the wallpapers and the lock surface keep the grey core. A
fullscreen guest covers the bar; the ADR 0039 ring and the focus-trust
keyboard remain, see
[the open record](../problems/bar-core-hidden-under-fullscreen-guest.md).
`tests/bar_core_focus_contract.py` runs the chain from Sway and Hyprland
focus fixtures through the real adapter, shell state and resolver to the
captured bar. The spheres inside guest wallpapers are ambience: a guest
draws its own wallpaper, so they prove nothing. Authority stays with
host-drawn signals, the bar core and, under Hyprland with the trust-model
theme, the window borders. No theme or scheme
changes a sphere colour, the host grey, the bar core or a trust colour. The
one themed tone on a sphere is the neutral outline of an external or
unclassified Machine: it is the appearance text tone, as above, so a theme
may change its shade, and under every appearance it must stay far from the
HOST grey and every domain colour (a proposed component choice of the ADR,
checked by `tests/machine_sphere_contract.py`).

### Trust colours never fade between networks

The frames of a fade from one network's colour to another would show colours
that belong to no network. When the focus moves on the host's Hyprland
desktop, the window borders therefore change in one frame: the host
configuration turns off every compositor animation that blends the colour of
a border, a shadow or a glow
(`tests/host_trust_colour_animation_contract.py`). Shapes may still move:
windows, panels and workspaces keep short animations.

### Focus and keyboard trust indication

Trust-mode keyboard RGB follows the host-resolved provenance of the currently
focused surface. Focusing a managed guest surface selects that surface's trust
identity. The empty host desktop and a Host window select the neutral host
indication. A Host window is asked about again within half a second of the
last request, so when it gains VM access the keyboard takes the network
colour at the next resolution, within one second. While an SSH client is
still connecting the window reads `Focus: Not verified` and keeps that pace
for ten seconds after it last read Host; a connection answered later, or one
in a window that had not read Host, shows its network within about three
seconds. An unregistered,
unresolved window returns the keyboard to the operator's saved colours and
is never painted Host. A surface whose answer is still pending holds the
current colours, and so does a registered process that fails verification,
except that the grey of a Host window is never held: without a fresh proof
the operator's colours return within a second, also when the window keeps
changing its title so that no answer about it counts. The empty desktop's
grey goes within a second of a window's first report in that case too.

The keyboard is an additional physical trust signal, not the source of truth.
Control Center state, Waybar/domain indicators, window/seamless-app markers and
keyboard RGB must derive from the same host-owned classification.

Theme Sync, static, per-zone, gradient, load/temperature and audio-reactive
lighting remain presentation modes. They must not be mistaken for Trust mode.

### GPU trust is related but distinct

The GPU trust ladder controls which reviewed VFIO domain may receive the dGPU
during one host boot. Window provenance describes which security/network domain
owns a visible managed surface.

Machine identity in hyperlabctl follows the same split. A managed guest's
`trust_profile` comes from the `network-profile` the reviewed guest role wrote
from its VM spec into the libvirt metadata, and only while every interface is
attached to that declared network. `gpu_domain_profiles` stays the VFIO gate
(`gpu_trust_profile`): a VFIO guest without an entry is still an error, and a
gate that disagrees with the network identity leaves the guest unclassified
with `domains.trust_conflict`. A GPU gate may name an unmanaged domain for
handoff policy; the CLI still reports that gate as the domain's `trust_profile`
(and `provenance` in `waybar --field vms`), but the shell surfaces ignore it for
every domain outside the Machine registry
([ADR 0060](adr/0060-external-machine-visibility.md)). A domain outside the
registry stays external even with a matching spec, a GPU gate entry or an
attachment to a trust network.

`services` therefore has a visual trust identity while remaining structurally
outside GPU handoff. Visual provenance must not infer GPU eligibility from the
presence of a trust color.

### Seamless application requirement

A future seamless application must carry provenance assigned by a host-owned
launcher/broker from the managed VM identity. The guest may provide an
application name, icon or title, but it cannot choose or override the trust
marker.

A seamless-app feature is not accepted until a user can distinguish host-native
applications from `clean`, `dev`, `services`, `dirty` and `lab` guest
applications through host-controlled visual and physical signals.
