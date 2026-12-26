# Custosphera theme system

Custosphera separates declarative desktop appearance from host-owned provenance.

## Ownership

A theme may own:

- Quickshell presentation;
- GTK presentation;
- Rofi presentation;
- terminal appearance;
- lockscreen appearance;
- wallpaper policy;
- keyboard RGB policy.

Themes do not own security classification.

Trust identity remains host-owned. A guest cannot select `clean`, `dev`,
`services`, `dirty` or `lab` for itself.

## Keyboard RGB

Keyboard RGB is a first-class theme output.

On hardware exposing the validated Nitro four-zone interface, theme RGB reaches
the keyboard only through `/usr/local/bin/hyperlab-nitro-control`.

Themes and Quickshell must never write sysfs directly and must never gain a
generic privileged execution primitive.

`trust-model` derives RGB colours from host-owned trust provenance.

Ordinary themes may use Theme Sync or another reviewed presentation mode. If a
machine has no compatible RGB device, the rest of the theme still applies.

## Terminals

The host presentation target is Foot.

The managed Hyprland workstation guest presentation target is Kitty.

The theme engine therefore needs adapters for both instead of forcing one
terminal onto both environments.

## Migration

The Trust Model candidate ships one default, `trust-model`. A saved Green,
Violet, Blue or Red selection resolves to Trust Model. An update keeps the
old identifier until session startup. The wallpaper controller remembers
its personal image directory before saving the new theme. It uses the old
index and keeps personal images in place. A fresh install starts on the
Guardian and uses `wallpapers/personal/trust-model/` for personal assets.

The wallpaper control cycles Guardian, Trust pool and Personal when images
are available. A saved Personal choice with missing images falls back to the
Trust pool and retains the preference. A failed request to change source
leaves the previous preference and image index intact. Upgrades retire only
the named system wallpaper pools and keep unrelated directories.
Hyprland restores the selected image
through its wallpaper service at login. Sway restores it through the session
startup script. Both use the same controller and compositor adapter.

A saved choice is valid when the settings file holds exactly one of
`public`, `personal` and `product`, followed by at most one newline, and
when neither the file nor its `hyperlab` folder is a link. Anything else, a
second line or a file that cannot be read included, shows the Guardian and
is left as it is. Only the controller knows where the file is, with
`XDG_CONFIG_HOME` set or without: the shell runs
`privatestack-theme mode-get`, which prints the word and changes nothing,
and shows Unknown when that command refuses. Every change of the wallpaper
holds one lock from reading the choice to saving it, so a restart of the
wallpaper service cannot put back an image older than the last choice.

The manifest declares `trust.colours` as `kept` or `replaced`. Trust Model
uses `kept`. Future user themes are an empty catalogue at install time.
A future selector must label the two kinds, require explicit confirmation
before activating a theme that replaces provenance colours, and let the user
return directly to Trust Model. Trusted textual identity, the underlying
classification and enforcement stay host-owned in either mode. The declaration
exists in source previews. A replacement-colour activation path is still open.
Until an independent provenance cue has been verified across supported
surfaces, keep the canonical colours active.

## Canonical visual assets

`themes/assets/hyperlab-symbols-v1/` is the first canonical Custosphera visual
asset set.

Its ten PNG files are pinned byte-for-byte by SHA256. The images replace the
legacy visual library, but their trust-domain roles are intentionally not
inferred from filename, dominant colour or appearance.

`trust-model` may consume the set only after its semantic mapping has been
explicitly reviewed.

## Trust Model visual contract

`trust-model` uses a restrained near-black appearance. Generic focus,
telemetry and ordinary controls remain neutral; canonical trust colours are
reserved for actual provenance indicators.

The canonical identities are:

- host: neutral grey `#8b949e` — the control plane, above the GPU ladder and
  never a rung on it;
- unclassified: no colour at all, drawn as a dashed neutral outline so it can
  never be mistaken for HOST or for an identity;
- clean: green `#72f2a5` — rung 3;
- dev: blue `#5b8cff` — rung 2;
- services: cyan `#35e4dd` — outside the GPU handoff entirely;
- dirty: orange `#ff9d45` — rung 1;
- lab: violet `#b184ff` — rung 0.

Trust Model publishes all six as `dom_*`. The same values apply to themes
declared as keeping provenance colours.
`tools/palette/audit_palette.py` holds the five trust domains apart by hue and
checks HOST only for readability, because HOST carries no hue claim.

A provenance marker never travels alone: the shell always pairs it with its
word, so provenance is legible without relying on colour vision. An identity
outside this set, or an incomplete `dom_*` table, resolves to neutral text —
never to a borrowed colour. Diagnostics reports an incomplete table rather than
letting the shell quietly invent one.

Machine cards pair a provenance mark with its word. The still spheres above
them represent networks. [Machines network band](adr/0071-machines-network-band.md)

The bar uses `MachineSphere.qml` to draw a focused Machine in its domain
colour. [Machine spheres](adr/0064-spheres-are-machines.md)

Its colours come only from `provenanceColor()` and the
appearance text tone, so a theme or scheme never changes a classified sphere,
the host grey or the bar core. The exception is the neutral outline of an
external or unclassified Machine: it is the appearance text tone, so its
shade follows the theme, and under every appearance it must stay at least
48 levels in some channel from the HOST grey and every domain colour, or
`tests/machine_sphere_contract.py` refuses the theme (a proposed component
choice of the ADR). Inside a sphere that outline is solid, because a dashed
ring there means disposable; the 8-pixel provenance marker keeps its dashed
outline.

The focused host-owned provenance drives Trust-mode keyboard RGB. On the Nitro
four-zone backend every zone carries the same canonical identity colour. The
empty desktop (nothing has focus) and a Host window, a plain terminal that
reaches no Machine for example, turn the keyboard to the neutral host
indication. A window the host cannot place, a managed-looking viewer nobody
registered included, never receives a colour of its own: in `focus-trust` the
keyboard gets the operator's saved colours back (see the mode table below).
Of the windows the resolver has answered, only a registered process that
fails verification holds the current colours.

The keyboard remains an output, never a source of security state.

The trust wallpaper set is `trust-pool-v3`: twelve wordless images generated
by `tools/wallpaper/render_trust_pool.py` from geometry B and the canonical
palette domains. The manifest explicitly maps each pair to its identity.
Filenames and image colours never become trust authority. `hyperlab-trust-v2`
stays unchanged as reviewed rollback material and is no longer deployed by
default; the unrelated `hyperlab-symbols-v1` semantic assignment stays pending.

Product mode uses the static host Guardian in the current candidate.
The lock uses dedicated sleeping Guardian artwork and a graphite fallback.
These assets carry no provenance. See
[`wallpaper-art-direction.md`](wallpaper-art-direction.md).

## Theme compiler

`tools/theme_render.py` compiles a declarative theme into the formats consumed
by Custosphera.

The Trust Model currently renders:

- Quickshell semantic JSON;
- GTK and Waybar colour fragments;
- Rofi tokens;
- Foot host colours;
- Kitty guest colours;
- Hyprland and Sway compositor tokens;
- lockscreen colours;
- the four-zone keyboard RGB identity map.

Generated files live under `themes/<theme>/rendered/` and must reproduce
deterministically from the theme source.

The generated preview is not a security source of truth and does not activate
the theme. It exists only for visual review before runtime deployment.

## Trust wallpaper rotation engine

`tools/trust_wallpaper_engine.py` is a pure presentation planner.

It receives an already host-resolved trust identity and the reviewed
`trust-pool-v3` pool and returns the wallpaper/RGB presentation plan.

It does not discover trust itself and it performs no compositor, hardware or
privileged mutation.

The candidate pool rotates on 30-minute boundaries, but only inside the current
trust identity. A trust transition selects the destination trust pool
immediately.

Wallpaper variants may change while trust remains constant. Keyboard RGB does
not follow the wallpaper variant: all four zones continue to represent the
canonical host-owned trust identity.

The focused-surface provenance resolver and runtime application bridge are
separate gates. This separation prevents the old boot/GPU trust claim or
guest-controlled window metadata from accidentally becoming visual trust
authority.

## Focused-surface provenance

Trust Model presentation follows host-resolved focused-surface provenance.

A managed graphical guest surface is resolved through this chain:

`focused host PID -> Custosphera launcher registration -> managed VM name ->
reviewed vm-spec -> network_profile -> trust identity`.

The resolver verifies process start time as well as the approved host executable,
so a recycled PID cannot inherit an old guest identity. The VM specification is
also pinned by SHA256 for the lifetime of a registration; specification drift
invalidates that presentation provenance rather than silently changing trust.

Guest-controlled title text, application names and other presentation metadata
never assign trust.

The empty desktop (a focus snapshot with no PID, app id or window id)
resolves to neutral `HOST`. A stable Wayland process scan makes a window
read `HOST` on evidence at most one second old; it leaves the wallpaper as
it is and, in `focus-trust`, turns the keyboard Host grey
([ADR 0039](adr/0039-host-frame-around-fullscreen-guests.md),
amendments of 2026-12-06, 2026-12-08 and 2026-12-15). A process running on the host does not establish the
provenance of what its window shows by its name, so a window with neither a
verified registration, nor a proven active transport, nor that proof is an
unverified window (`unregistered-window`): no trust identity, no wallpaper
or keyboard RGB, whatever its app id or title.
No list of app ids could decide otherwise. A surface that looks like a managed
transport but lacks valid host registration is `unresolved` as well; neither
may drive wallpaper or keyboard RGB until host provenance is recovered. The
one exception is proof, not a name: a window nobody registered whose process
provably reaches one product Machine (an SSH session in the foreground of
its terminal, a viewer connected to the Machine's display, a Looking Glass
client on the device one running domain holds) resolves as `detected-guest` with
that Machine's network, and drives wallpaper and keyboard RGB like a
registered guest ([ADR 0039](adr/0039-host-frame-around-fullscreen-guests.md),
amendment of 2026-11-30).

The resolver remains read-only. Its `stream` mode answers one correlated
request per line for the shell; see the live chain in
[`hyperlab-shell.md`](hyperlab-shell.md#focused-surface-provenance).

A surface that looks like a managed transport but reports no PID is also
`unresolved`: without a process identity no registration can be verified. Any
other PID-less snapshot that still names an app id or a window is an
unverified window (`window-without-pid`); it is not the empty desktop.

## Managed surface runtime binding

Custosphera launchers publish managed graphical provenance before replacing
themselves with the reviewed graphical client.

Because exec preserves the process ID and process start time, the runtime
registry binds a host process identity to a managed VM without trusting guest
window titles or application labels.

The per-user registry lives under
`$XDG_RUNTIME_DIR/hyperlab/surface-provenance.json`. Its directory is 0700 and
the registry is 0600. Writes are atomic, stale process identities are pruned and
each registration pins the reviewed VM specification by SHA256.

The shared compositor adapter exposes additive `focused-window-json` and
`focused-window-watch` primitives. The original `focused-window` API remains
unchanged.

The compositor provides the focused host PID, and whether the surface is an
XWayland one. A Wayland client's PID comes from its connection; an X11
client declares its own, so the resolver gives an X11 surface no identity.
The host-owned provenance resolver remains the authority that maps a PID to
VM specification, `network_profile` and trust identity.

## Read-only trust presentation coordinator

`tools/trust_presentation_coordinator.py` joins the focused-surface provenance
resolver to the trust wallpaper planner without applying either wallpaper or
keyboard RGB.

The coordinator consumes one PID-bearing surface snapshot or an event stream,
resolves the host-owned trust identity, and emits a presentation plan containing
the wallpaper that would be selected and the four RGB values that would be
requested.

The empty desktop maps to neutral `HOST`. Resolved managed guest surfaces map
through their reviewed VM specification and `network_profile`.

An unverified window, or a managed-looking surface whose provenance cannot be
verified, enters `hold`: neither wallpaper nor RGB receives a requested value.
This is intentionally different from silently treating an unregistered window
or an unresolved guest as HOST.

Guest-controlled title and application metadata remain non-authoritative.

The coordinator itself contains no compositor calls, hardware calls, privilege
boundary or filesystem writes. A later actuator gate may consume only reviewed
`planned` output.

## Focus provenance accents and keyboard RGB

`hyperlab-focus-accent.service` (wanted by the graphical session, so it runs
under Hyprland and Sway alike) mirrors existing authority onto presentation.
It decides no identity:

- each window's identity comes from the reviewed surface provenance
  resolver, exactly as for the rail badge;
- the host trust claim comes from `hyperlabctl watch --field trust`,
  validated at its canonical rung;
- colours come only from the rendered trust-model map
  (`hyperlab-rgb-map.json`), itself pinned to the canonical trust colours.

**Borders.** The focused window's border takes the colour of its own answer
([ADR 0077](adr/0077-every-window-wears-its-network.md), amendment of
2026-12-18): its network, Host grey for a Host window, or the theme's `text`
tone when the host cannot place it. It is written for the focused state,
with the theme's `inactive_border` for the other, so when the focus moves
the compositor shows the neutral at once and the service then gives the
border back to the theme. Every window without focus has that one neutral,
the same for all of them. The colour is bound to that one window through
the compositor adapter (`focus-accent-set WINDOW ACTIVE STABLE [INACTIVE]`),
so an identity can never follow focus onto another window. The window
shadow is off: there is no halo. Sway can only colour whatever is focused,
so it reports accents as unsupported and keeps its neutral border rather
than risk showing one window's identity on the next.

"Show networks", Super+N (`privatestack-focus-accent show-networks`, which
sends `SIGUSR1` to the service's main process and asks the shell for the
fullscreen ring of the focused window), gives every visible window its own
answer on both border states for four seconds. A second press keeps them
visible until the next press. The focus loop continues to supply the
focused window's answer. The other visible windows start at Unknown and
are asked again, including windows that return during the show.

The adapter's `windows-watch` lists every window when one opens, closes,
moves or comes on screen. A painter thread owns all the borders. While the
networks show, one resolver process answers for the windows without focus,
at the same periods as for the focused one: 0.5 s for a Host window, 2 s for
one that reaches a Machine, 3 s for one the host cannot place; otherwise it
is asked about none of them. Windows that cannot be on screen
are asked about when they are shown. Host grey goes before its proof is one
second old. One process renews the proofs in turn; Host windows past what
fits in a second read Unknown, and the service reports
`host-border-capacity` once. The focused window's proof comes from the focus
loop: when it takes long, the loop asks again sooner than after 0.5 s, so that
the border neither outlives its proof nor alternates.

The service records an `accent` event each time it writes a trust border.
An initial Unknown border reads `pending`. If a Host proof arrives but
does not fit, that border needs no further write and the general
`host-border-capacity` event explains why. When a network colour gives way
to Unknown for the same reason, the new write records `capacity` with no
identity. A grey removed because the proof ran out reads `expired`. A Host
window whose colour went for a late proof waits for its return, 5 s of proofs
in time or longer: the service says so once as `host-return-waits`, with its
`seconds`, and a border written meanwhile reads `waiting`.
Keyboard and bar keep following the focused window only.

The service also says whether the keyboard colour follows the focused window
in `$XDG_RUNTIME_DIR/hyperlab/keyboard-light.json`. Schema 2 adds `surface`
(PID, application ID, window ID and X11 flag, in order), `machine` and
`network` to `follows`, `reason` and `written_at`. Only a confirmation
written after the cue began for that exact guest lets the ring go. A
title change leaves the surface key intact. The service publishes a new
answer at once, checks a fullscreen guest's colour again after two seconds,
then renews every ten seconds. It removes the record on exit.
The shell keeps the fullscreen ring on while that record is missing, old or
says no: `rgb-mode-off`, `rgb-mode-system-trust`, `theme-not-trust-model`,
`keyboard-state-unsafe`, `keyboard-unavailable`, `keyboard-unwritable`,
`keyboard-dark` (brightness 0) or `keyboard-changed` (the live colours are
not the ones the service wrote). The last two come from reading the broker
again before each renewal while a network is focused, so a change made
elsewhere is noticed within ten seconds; the service does not write over it.
`session-locked` is the reason while the host is locked, and
`keyboard-behind` while the focused window's colour is wanted and not known to
be on the keyboard: the broker refused it, for being asked too soon for
example, or no answer about the window came. The shell also shows this
reason while waiting for a matching confirmation. It requires `follows`
with the reason `focus-trust` and takes a record with a field written
twice, or with a `follows` that its reason contradicts, as unreadable.
The record cannot say whether the light is lit at this moment.

While the session is locked (`hyprlock` or `swaylock` runs) or every connected
panel is off, the service renews no Host proof: the grey borders and a grey
keyboard go with their last proof and come back with the first one after. Only
a focused window that reaches a Machine is still asked about: with the panels
off the keyboard keeps its colour. A window that takes the focus meanwhile
is asked about once, to find out whether it reaches one.

Locked, with the panels on or off, the keyboard shows the operator's own
colours in focus-trust within about three seconds, and the focused window's
network again after the unlock. A broker that does not take them is asked again
after half a second, then less often, at least every five seconds; until it
does, the network's colour stays on the real lock. The host's lock screen asks for
a password and a fullscreen guest can draw the same screen, so a network's
colour there is a reason not to type one, whoever drew it
([ADR 0039](adr/0039-host-frame-around-fullscreen-guests.md)). In `off` and
`system-trust` the lock changes nothing.

Borders are coloured only under `trust-model`. Other themes receive their own
appearance border, never a provenance colour. Cleanup does not read the live
`general:col.active_border`: the theme selection file changes before the
compositor reload, which can be deferred. The high-level focus actuator instead reads the selected
theme's root-owned palette under `/usr/share/hyperlab/palettes`. It supplies an
explicit validated colour to the adapter; the adapter owns only IPC translation
and contains no theme selection or palette policy.

The installed Nitro Hyprland 0.56.2 build
`efb50993780079460b0cbed1363e2166a2de1d9f` was probed on a disposable Foot on
2026-09-26. `hyprctl setprop address:WINDOW activebordercolor -1` returned
`unknown request`. The exact Lua candidate was:

```lua
hl.dsp.window.set_prop({
    prop = "active_border_color", value = "-1", window = "address:WINDOW"
})
```

It returned `ok` and `getprop ... active_border_color` became `0deg`, but the
rendered border remained DEV blue after changing the global border to
`#123456`. Thus neither that sentinel nor `unset` is used for cleanup. The
[matching upstream implementation](https://github.com/hyprwm/Hyprland/blob/efb50993780079460b0cbed1363e2166a2de1d9f/src/config/shared/actions/ConfigActions.cpp#L756)
assigns an empty gradient override; it does not remove this override.

The fallback explicitly paints the intended theme border. A second disposable
Foot probe verified Green → Trust Model → Violet → Trust Model as
`ff7ee787` → `ffd0d7de` → `ff9d6cff` → `ffd0d7de`, including captured border
pixels. The original global `ffd0d7de 0deg` was restored after the sentinel
probe and remained unchanged throughout the fallback probe. No service or
configuration was deployed by these probes.

Because fallback painting is not a native reset, the actuator retains cleanup
receipts for its previously touched windows and synchronizes those exact windows
on subsequent theme changes. The policy-free `window-identities-json` adapter
snapshot supplies current addresses and compositor stable IDs. Before repaint,
closed or reused-address receipts are pruned; writes target `stableid:` rather
than a recyclable address. At most 32 windows hold a receipt. If all 32 are
live, a new window keeps the theme's border until one of them closes; live
cleanup ownership is never silently evicted. A receipt is on disk before the
window's first colour is written. Starting the service, stopping it, or
another theme writes the theme's border back on every painted window.
Without a readable palette no new colour is written until the file changes;
a write the compositor refuses is tried again after half a second, then
after twice as long each time, up to 60 seconds. A border that may still show
Host grey, one an earlier run of the service left included, is tried again at
least every 2 seconds, as the keyboard is. Receipts contain
no trust identity and are valid only for the recorded backend and compositor
instance; a new instance drops them without IPC. Sway cleanup exit 3 is terminal.
This synchronization requires the presentation service to be running; it also
runs when that service restarts in the same compositor instance.

**Keyboard RGB** follows `~/.config/hyperlab/rgb-mode`, set through the theme
controller (`privatestack-theme rgb-mode-toggle`, or *Keyboard lighting* in
the Control Center):

| Mode | Keyboard follows |
|---|---|
| `off` (default) | restore saved operator zones, then release RGB ownership |
| `system-trust` | the host trust claim; an unclaimed GPU is HOST |
| `focus-trust` | the resolved identity of the focused surface, Host grey for a Host window; the saved operator zones for a window the host cannot place |

RGB is only driven while the trust-model theme is active, is written with
runtime scope through `hyperlab-nitro-control` (never persistent), keeps the
operator's current brightness, and respects the broker's rate limit. An
answer still pending, an invalid claim or an unavailable broker holds the
current colours. In `focus-trust` a Host window
(`host-process-no-vm-access`) sets the Host colour exactly as the empty
desktop does. Its proof counts for one second from the request: the service
asks again after 0.5 s, sooner when a proof takes long, and the next proof
must finish before the shown one expires. A new title is the same window: it
voids no answer and at most brings the next question forward, never sooner
than 0.5 s after the last one. A scan that a process starting or ending
spoiled says nothing about the window, so the shown proof stands for what is
left of its second and the question is asked again after 0.1 s. When the
Host colour goes because a proof is late, the keyboard and the border get it
back together, only after the proofs have come in time for 5 s, and for up to
40 s when it keeps happening
([ADR 0039](adr/0039-host-frame-around-fullscreen-guests.md), note of
2026-12-25). When the
window gains VM access the keyboard takes the network colour at that
resolution; while an SSH client is still
connecting it shows the operator's zones and the service keeps asking at that
pace for ten seconds. The grey is never held past its
proof, and that limit does not depend on the window's answers: a window that
keeps changing its application name voids each of them, and the operator's
zones return all the same. They stay until the changes pause long enough for
one resolution. The empty desktop's grey does not age
while nothing has focus; from the first report of a window it has the same
second, unless an answer about the window is presented first. Another
window's network colour has no such limit and stays until an answer counts.
An older or inconsistent answer, no
answer, or a registered process that fails verification gives the operator's saved zones back, and a write
the broker refused while the grey is shown is tried again after 2 s instead
of 60 s. A stopped service, or a broker that keeps failing, cannot change the
keyboard; the bar and the fullscreen ring expire on their own clock.

In `focus-trust` a window nobody registered that the host cannot read
through names no domain: an unverified window (`unregistered-window`, `window-without-pid`, a
terminal the host cannot read through included) or a managed-looking one
without a registration
(`managed-surface-not-registered`, `managed-surface-without-pid`). Its border
shows Unknown, and the keyboard gets the
operator's saved zones back through the same restore that `off` uses, which
also releases RGB ownership; the next resolved surface captures them again.
A registered process that fails verification (start time, executable or
spec) holds the current colours, the empty desktop's grey included and a Host
window's grey excepted. `system-trust` keeps following the host
claim whatever has focus.

Window cleanup metadata remains in the private runtime Custosphera directory.
The session manager must already have created the user-owned `XDG_RUNTIME_DIR`;
the actuator creates only its `hyperlab` child, mode 0700. The window journal
contains schema, backend, exact compositor instance, the painted addresses and
bounded address-to-stable-ID cleanup receipts. The earlier schema, with one
painted window, is read and migrated. Invalid journals are quarantined without using any
address from them.

RGB ownership is separate:
`$XDG_STATE_HOME/hyperlab/focus-accent/focus-accent-rgb.json` (default
`~/.local/state/hyperlab/focus-accent/focus-accent-rgb.json`). The directory is 0700 and the
atomically replaced file is 0600. The shared `hyperlab` parent may remain 0755;
its mode is not changed. A validated legacy same-boot baseline is migrated into
the private child before removing the old file; invalid legacy state still blocks
recapture. It contains only schema, the kernel boot ID,
four original operator zones and an ownership boolean. It survives logout
without linger. Same-boot restarts reuse the original baseline; a different boot
ID discards ownership without restoring old hardware state. Restores always read
current live brightness and use the Nitro broker's runtime scope.

Unsafe/malformed RGB records are renamed to the deterministic `.invalid`
quarantine entry without following symlinks. A quarantine entry keeps RGB in a
structured `rgb-degraded` hold across restarts; borders continue independently.
Unsafe directories disable writes rather than manufacturing replacement state.
Recovery is deliberate: stop the presentation service, set mode `off`, establish
known manual operator zones through the reviewed Nitro controls, then remove the
quarantined RGB entry from the private state directory and restart the service.
Do not remove quarantine merely to resume automatic lighting: current hardware
colours may still be the previous managed trust colour.

These probes prove the reset limitation and fallback rendering, with one
coloured window. The focused window's colour, the neutral of the others and
Show networks are software-verified only. Nitro physical
acceptance of the C9.4 focused-provenance interaction is also complete: rapid
HOST↔DEV focus switching updated the reviewed border/RGB presentation correctly,
and operator RGB restore passed. Logout/login remains part of broader session and
release qualification rather than an open C9.4 focus-accent defect.

## Shell visual roles

The Custosphera Shell derives every surface tone from the reviewed palette
instead of introducing colours of its own: hairlines, control fills, dim and
ghost text, the rail scrim and floating surfaces are the palette foreground
or base at fixed alphas (`Theme.qml`). A theme therefore restyles the whole
shell — rail, desktop, launcher, panel, OSD — by changing the palette alone.

Theme palette and trust palette remain separate. `provenanceColor()` is the
only path to a trust colour and it is used only by provenance indicators
(machine beacons, Machine spheres, ladder rings, the rail badge under an
explicit host claim).
Switching a theme never changes what a provenance colour means, and the
shell backdrop and lock surface carry no trust colour at all.

The Quickshell system panel and Control Center show Trust Model as a status.
The wallpaper action remains available. The source preview interface below
supplies palette data for review before a future theme browser can consume it.

## Source runtime palette summaries

From a source checkout, run:

```bash
python tools/theme_registry.py --repo . palette-summaries --json
```

This read-only command describes the source palette artifacts that
`roles/host_desktop_sway/tasks/palette.yml` installs. It does not inspect the
installed palette pool, active user files or the running session. It cannot
select a theme or change wallpapers, keyboard RGB or compositor state.

The runtime choices and the declarative registry both ship `trust-model`.
Its manifest has status `scaffold` and selector visibility `false`.
`validate` and `list --json` describe the manifest. A runtime preview is
for review of source values only. Asset provenance remains a separate review.

Successful stdout contains exactly one JSON document followed by a newline:

| Field | Version 1 meaning |
| --- | --- |
| `version` | Integer `1` |
| `scope` | `source-runtime-presets` |
| `presets` | Rows sorted lexically by `id` |
| Row `id`, `label` | Runtime option id and its source label |
| Row `source_kind` | `declarative` |
| Row `manifest_status`, `manifest_visible` | Validated manifest status and selector boolean |
| Row `trust_colours` | `kept` or `replaced` from the manifest |
| Row `appearance` | Exactly `base`, `mantle`, `surface`, `overlay`, `text`, `subtext`, `accent`, `accent2`, `ok`, `warn`, `bad` |

Each appearance value is a six-digit `#RRGGBB` string. Source letter case is
preserved. There are no other row fields: commands, paths, URLs, current
selection and trust identities are absent. Repeated runs over the same
inputs produce identical bytes, independent of runtime option ordering.

The requested ids come from `desktop_palette.options` within
`tools/choices/choices.yml`, checked for set agreement with
`desktop_palette_options` in `group_vars/all/choices.yml`. Neither a directory
scan nor the current default adds a preset. Missing data never falls back to
another appearance.

| Source | Used for |
| --- | --- |
| `tools/palette/palette.yml` | The canonical six `domains` values |
| `themes/trust-model/theme.yml` | Trust Model label, status and selector visibility, through the existing manifest validator |
| `themes/trust-model/rendered/hyperlab-palette-quickshell.json` | Trust Model appearance values |

These JSON artifacts map to `/usr/share/hyperlab/palettes/<id>/` when the
desktop role installs them. The export reads the artifacts above, rather
than reconstructing colours from renderer source. Every full JSON palette
must have its own `name`, exactly the eleven appearance and six `dom_*`
keys, valid colour strings, and domain values equal to `palette.yml`.
Domain colours are validated and then omitted from the preview; appearance
never becomes provenance authority.

All inputs are validated before success bytes are printed. Invalid or
duplicate ids, disagreeing option sets, duplicate YAML/JSON mapping keys,
YAML aliases, malformed documents, invalid labels/manifests, missing,
unreadable or non-regular files and symlinked input descendants are refusals.
The supplied repository root is resolved once; the command accepts a root
alias, but opens input descendants without following symlinks, including
directory components. Files with no read permission bits are refused even
when the caller could bypass those permissions. Ordinary input failures
return exit `1`, empty stdout and a diagnostic beginning
`HyperLab theme registry:` on stderr. Argument errors retain exit `2`.

One open descriptor anchors the resolved repository root for the whole
preview; each input is opened relative to that descriptor. Parser failures
including invalid YAML dates, oversized JSON integers and excessive nesting
also produce the ordinary refusal diagnostic without a traceback.

`python tests/theme_registry_contract.py` exercises the real CLI with
temporary independent inputs, per-preset expectations, an unlisted manifest,
malformed inputs and byte/entry snapshots proving no writes in those runs.
The contract checks that the installer deploys the rendered Trust Model
palette once and omits the retired variants. A second fixture theme exercises
the `replaced` declaration without installing it. A separate check verifies
that the CLI opens the resolved repository root exactly once.

The palette-export prerequisite requires successful verification and review;
it does not close the roadmap's visual theme and wallpaper browser checkbox.
The native browser, its interactions and Nitro/Predator acceptance remain
future work.
