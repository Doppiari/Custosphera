# Custosphera — the shell

The product was called HyperLab before 2026-11.

One long-running Quickshell process owns every Custosphera surface on both
compositors. This document is the design and behaviour contract for those
surfaces. The security boundaries are restated at the end and are not
negotiable by any of the design decisions above them.

## Installed updates and resident code

Every apply compares the installed code generation with a private runtime
checkpoint for the running presentation. `host_desktop_common` checks the
shell after its QML and observer copies, and `host_desktop_sway` checks the
recovery UI after its helper copies. `v1-host.yml` checks the shell again after the
Hyprland component's final unit deployment. A unit-only change therefore
refreshes during that apply; the unchanged second pass sends nothing.
Hyprland continues to stage files without running anything.

The generation hashes paths and contents of all shell sources plus the
installed service unit, every executable in `RESIDENT_OBSERVERS`, and the
validated checkout pointer and its `tools/surface_provenance.py` resolver.
`features.json` already has a live observer and is excluded. The common
check follows its last observer copy; the final v1 check also follows the
Sway status bridge, theme controller and checkout pointer copies. An
observer-only update refreshes its resident readers with the shell. The
recovery generation hashes its Python executable. Checkpoints bind a
successful generation to the kernel boot ID and boot-relative
process identity, without file-date or wall-clock comparisons. Clock steps
cannot hide a new generation. A resident without a checkpoint gets one
conservative refresh even if it already runs the installed code. These
checkpoints live in `/run/user/UID`: the first apply can repeat that refresh
after every login that recreates the runtime directory (normally after the
last logout), and after every reboot. It reports `changed=1` and loses open
surfaces, selection and unsaved forms, or closes the recovery UI, even if no
source changed. Failed applies and failed refreshes leave pending
code discoverable on unchanged retries. Only an actual refresh reports
`changed`; current or absent surfaces report `ok`. A newly opened GTK owner
after an absent-owner checkpoint loads the installed generation.

Quickshell retains `QS_DISABLE_FILE_WATCHER=1`: atomic file replacement does
not make a multi-file directory copy atomic. A reload during copying could
combine incompatible versions. The refresh needs no new IPC receiver in
the old resident. Manually launched shell instances are outside this
managed-service path. [ADR 0061](adr/0061-resident-desktop-updates.md)
records the mechanism and alternatives.

The shell refresh first reloads the user's service definitions and waits
up to ten seconds for busy cgroup children while the shell keeps running
and showing current host trust and provenance. It then pins the main
process with a PID descriptor, sends `SIGSTOP`, checks all its threads
stopped once, and inspects its cgroup and descendants once. An incomplete
stop resumes the shell at once; after 50 ms of running, the live check and
the pause repeat for up to ten seconds before the apply is refused. There
is no sleep or deadline polling during the pause. The real multithreaded
shell's incomplete-stop rate is unmeasured. The shell cannot launch an
application or action after this inspection. Only the
exact read-only status observers in `ShellState.qml` and their own children
may remain. The provenance observer is recognized in both its bridge form
and its exact post-exec resolver form, validated against the checkout
pointer. Workspace and focus watches are included.

Any other child is busy. That includes an operation bridge in flight and a
connection still being checked by the Machine bridge. Applications started
from the launcher and the console, SSH and Looking Glass clients are not
children of the shell's control group: each runs in a user scope of its own
(`hyperlab-app-*.scope`, `hyperlab-conn-*.scope`), so the refresh neither
waits for them nor ends them, and the restarted shell lists the open
connections again ([ADR 0075](adr/0075-shell-launches-in-their-own-scopes.md)).
A connection a shell started before that decision is still its child and
still refused. If a busy child remains after the live wait, the task refuses
without pausing. If one appears only after the pause, the task refuses and
resumes immediately without waiting or killing those children. The refusal
names each busy child by PID and kernel command name (for example
`2575426 ssh`), never its arguments, and the failed task reports
`changed: false`. Close them or let them finish, then reapply. Otherwise it
sends `SIGKILL` to the pinned
main process without resuming it, then waits for the existing `Restart=on-failure`
policy to produce a different active process before recording success.
A normal whole-unit restart could resume the old shell during shutdown and
let it launch a child after inspection. No restart job is sent here. The
journal will show the deliberate signal failure and automatic restart.

An operation already dispatched by `privatestack-operation` runs in its own
`hyperlab-operation-<id>` user unit, outside the shell cgroup. Its bridge
still inside that cgroup is busy. Operation rediscovery is not tested by
this change. If the refresh script is forcibly killed while the shell is
paused, cleanup cannot run: resume the shell before retrying. Normal
refusals and exceptions before termination resume it automatically.

The recovery task queries its GApplication owner without activation. An
unknown or stale owner receives the existing `quit` action and a bounded
wait for the bus name to leave. An absent application is not launched. The
next `hyperlabctl open manager` loads the installed code; `--reload-theme`
only changes the existing interpreter's appearance. Unrelated helper
changes do not retire it. The GTK task does not inspect its children.

A refusal must not leave new code under the old shell
([ADR 0074](adr/0074-refuse-before-shell-code-changes.md)). Before its first
package, directory or file task, `host_desktop_common` predicts, writing
nothing, whether any of its shell-code copies would change: the shell tree,
`product.yml`, every bridge it installs under `/usr/local/bin`, and the
status bridge `privatestack-hyperlab` and the theme controller
`privatestack-theme` that `host_desktop_sway` installs later. If one would,
the refresh script's `quickshell-preflight` runs the same busy test and wait
as the refresh and fails the apply with the same refusal before anything is
copied. An unchanged apply does not inspect the shell and skips the copy of
the shell tree, check mode runs no preflight, and an inactive shell or
absent session passes. Both tasks are tagged `always`, so no tag selection
skips them while untagged bridge copies run.

The refresh after the copies still refuses a child that appeared later.
When it refuses the exact resident its checkpoint recorded for an older
generation, it writes the private record
`$XDG_RUNTIME_DIR/hyperlab-resident-quickshell-outdated.json` (mode 0600,
never through a link) before failing; a successful refresh removes it. The
shell reads that record every 30 seconds. The reading at start is its
baseline; a different record later means the installed desktop is newer
than the running code. Diagnostics then says so in its subtitle and an
Overview row, and the Machine pane's Connect header gives the same advice,
until the shell is replaced. A process without that checkpoint identity is
not judged: after a login or a reboot a refused refresh leaves no record.
An apply that fails after its copies for another reason, before any
refresh ran, leaves none either. In those cases the shell says nothing
about its age and the Machine pane shows the bridge's own failure text.

These tasks refresh presentation only. Open surfaces, selection and
unsaved forms are lost; a visible recovery UI closes. They send no
compositor reload, session logout or Machine lifecycle operation.

The deployment-only script derives the bus from the executing non-root
user's `/run/user/UID`, requiring a user-owned mode-0700 directory and
user-owned unredirected socket. An absent runtime or bus reports no
session. Its locked mode-0600 generation files reject redirection,
hard links, duplicate fields and malformed input. Failed commands,
timeouts, unsafe inputs, busy children and retained GTK owners fail the
apply. GTK authentication and owner queries each have five-second
limits, with a ten-second owner-exit wait. Check mode runs no refresh.
QML reconciliation carries the copy's `hyperlab_provenance` tag.

`tests/shell_reload_after_apply_contract.py` checks the parsed deployment
order, tags and exact final task; every observer and the post-exec
resolver; generation and transport refusals; both directions of clock
correction; zero sleeps or monotonic waits during the pause; immediate
late-child refusal; and queued launches against a real inert paused
subprocess. Real fixtures also force an incomplete first stop sample. Only
that pause-entry refusal is retried, after resume and for at most five
seconds; all other failures propagate. The busy-child fixture requires the
paused inspection and its specific refusal, so an earlier stop refusal
cannot stand in for child-survival evidence. Per-process signal sequences
require resume after each incomplete stop, pinned kill without resume on
launcher success, and resume on busy-child refusal. Installed refresh
retries an incomplete stop only after resuming the shell, within ten
seconds; its replacement stage checks the resumed retry, its bound, and
that changed identities and paused-inspection failures are not retried.
Its isolated Ansible fixture covers a later failure and retry, a failed
refresh and retry, adapter-only and unit-only changes followed immediately
by `changed=0`, already stale residents, unrelated helpers and check mode. This is
software verification; installed Nitro and Predator checks remain open.

### The border and keyboard service follows the checkout

`hyperlab-focus-accent.service` is not one of the residents an apply
refreshes, because the apply does not install its code. Its launcher runs
`tools/focus_accent.py` from the checkout named in
`/etc/hyperlabctl/checkout`, and the service loads the resolver from that
checkout again whenever the resolver's file changes. Its own code it kept for
the whole session: on 2026-12-17 a new keyboard rule did nothing until the
service was restarted by hand
([record](../problems/focus-accent-kept-its-own-code.md)).

The service now follows its own file as well. Every pass of its loop, two
seconds apart at most, compares the file's inode, dates and size with the
last ones it saw. A file that changed and then stayed the same for two
seconds is read. The same bytes written again are the code already running,
and nothing happens. Other bytes are checked in a process of their own with
the file's `validate` command, which must exit 0 and print
`FOCUS_ACCENT=PASS`: half a file can load without reaching its entry point.
The file must still read the same after the check, and the first line of
`/etc/hyperlabctl/checkout` must still name the checkout the service was
started from: after an apply that points the host at another checkout, the
old one is no longer the host's, and its file is not run. A file that fails
either test is named once in the journal (`code-update-refused`, with the
reason `new-source-does-not-load` or `checkout-not-named` and the first
twelve digits of its SHA-256), checked again every minute, and the running
version goes on. A missing or unreadable pointer is a refusal. A new reason
for the same file is named once more.

A file that passes is taken between two passes of the loop, when no decision
is half carried out:

1. the journal says `code-update` with the same twelve digits;
2. in focus-trust the keyboard goes back to the operator's colours, whether
   it showed Host grey or a network, because nobody follows the focus during
   the handover; the service tries for one second, since the broker refuses
   writes that follow each other too closely. In system-trust the colour is
   the host's own claim, which no focus change makes wrong, and it stays;
3. the service stops as it does on `SIGTERM`: the painter ends, every border
   goes back to the theme and the lock is released;
4. the watchers it started are waited for, so none stays a zombie;
5. the process replaces its own image with the new file, started as the
   launcher starts it plus `--handed-over <sha256>`.

A stop that arrives after the first step, a logout for example, does not cut
the others short: the service finishes giving the colours back and ends
there, without starting the new file.

The Show networks key (Super+N) reaches the service as a signal. From the
moment the old code stops listening until the new code listens, the signal is
ignored, across the exec too, so a press at that moment does nothing to the
borders and never ends the service.

The PID stays the same: systemd goes on supervising that process and no
restart job is sent. The new code starts from the receipts on disk, as after
any restart: the windows touched before, and the operator's saved keyboard
colours, which are not captured again from a trust colour. When the file no
longer reads as the digest it was handed over with, the new process cannot
know which bytes it loaded and takes the settled file once more. When the
image cannot be replaced the process ends with a failure and
`Restart=on-failure` starts the launcher.

The service does this itself instead of being restarted by the apply
([ADR 0080](adr/0080-border-service-follows-its-own-file.md), proposed).
Its code changes when the checkout changes, not when the apply runs, and the
resolver it loads from the same checkout already moves at that moment: the
two files belong together. The apply does act in the operator's session for
the shell and the Control Center (the refresh described above), because
their code is a copy the apply installs; this service's code is not, so a
refresh from the apply would come at the wrong moment, before a pull or
long after it. It would also be a second session-crossing path with its own
checkpoint and refusals, one more way for a host apply to fail, and one the
nested lab cannot run, since it has no graphical session. The apply stays
declarative: it copies the unit and the launcher, has no task that acts on
the service, and a second apply reports no change.

What follows from that choice:

- Between a pull and its apply the service runs the pulled code against the
  installed compositor adapter, as a login in that interval always did, but
  now within seconds of every pull. A change to the adapter's verbs therefore
  keeps the form the other side knows for one generation, in both
  directions. No check enforces that rule: the check of a new file does not
  ask the installed adapter anything. A pulled file that needs a verb the
  installed adapter lacks passes the check and then fails while running.
  The colour for the focused state alone is the one case handled and tested:
  an adapter from before refuses that call, the service says
  `accent-one-tone` once and writes the form the old one reads, until the
  apply replaces the adapter. Meanwhile a window that loses the focus goes
  back to the theme with a write of its own, a moment after the focus moved.
- A service started from a checkout older than 2026-12-18 runs code that does
  not look at its own file: the one that was running when this change
  arrived, and one started after the checkout was moved back to an older
  commit. It needs one restart, or the next login. Moving back is itself
  followed: the older file passes the check, does not know the handover's
  argument and ends, and the unit's restart policy starts it through the
  launcher two seconds later.
- Every update gives the borders back to the theme, and in focus-trust the
  keyboard back to the operator's colours, for a moment before the new code
  paints them again. Networks held on by Super+N are no longer shown on the
  borders after it, while the shell keeps its ring until the next press. The
  service removes its record of the keyboard light with the rest, so the ring
  around a fullscreen window can come back until the shell reads the new one.
- The resolver process for the windows without focus, asked only while the
  networks are shown, is started from the same file. While the file in the
  checkout does not load, a resolver process that ended cannot be started
  again, and those windows read Unknown when shown until the file is repaired. The focused window and the keyboard are answered
  inside the service and are not affected.
- A file that loads and then fails while running is not caught by the check:
  the process ends, the borders are on the theme, and the unit's restart
  policy starts the launcher again two seconds later, which runs the same
  file. Until a file that runs is in the checkout, the borders carry no
  trust colour. The keyboard has the operator's colours in focus-trust and
  keeps the colour of the host's claim, as it was, in system-trust. Two
  cases are worse: when the RGB broker did not accept the write within its
  second, the keyboard keeps the last colour of the focus, and a file that
  fails only after it has coloured the keyboard leaves that colour there, as
  any crash of the service does. Whether systemd's start limit ends those
  restarts before then has not been observed; if it does, the unit stays
  failed until it is started again or the next login.

Other processes that live as long as the session and read code from the
checkout:

| Process | Code it reads from the checkout | When that code changes |
| --- | --- | --- |
| The shell's provenance stream, a child of `hyperlab-quickshell.service` | `tools/surface_provenance.py` | The apply replaces it with the shell: the resolver is part of the shell's generation. Between a pull and that apply it answers with the old resolver while the border service already uses the new one. |
| `hyperlabctl watch --field trust`: a child of the shell and, under Sway, of Waybar (both through `privatestack-hyperlab watch trust`), and a child of the border service | `tools/hyperlabctl/` | The same gap, still open. No generation covers these files, so the watcher keeps the code it started with until its parent is replaced for another reason or the session ends. |
| The Control Center | none: its own code is an installed copy, and it runs `hyperlabctl` once per action | No gap: the apply retires a stale owner, as described above. |
| `hypridle`, `hyprpaper`, `mako` | none | Not applicable. |
| Operation units and the scopes of applications and connections | `hyperlabctl`, for one operation | They end with their work. |

`tests/focus_accent_self_update_contract.py` runs the real service process
against a fake compositor adapter, trust watch and RGB broker, replaces its
file and checks the points above, including which of the two processes made
each border and keyboard write. This is software verification; the check on
Nitro is open.

## What the product is

Custosphera is an enterprise virtualization and isolation platform. The
interface has one job: let an operator see and operate machines, configure
the host, and understand what the host actually knows — without ever
implying a guarantee the host has not made.

Three rules shape everything else:

1. **The idle desktop is quiet.** Wallpaper, the rail, and almost nothing
   else. Rich content appears when an operator opens something and goes away
   when they close it.
2. **No fake state.** Unknown, absent, stale, unavailable, refused and failed
   are six different words with six different meanings. Collapsing any of
   them into a value is how an interface starts lying.
3. **Presentation has no operational authority.** Shared QML never calls a
   compositor, a hypervisor, `sudo`, `pkexec`, a device node or a shell. It
   names a reviewed action; something else decides whether to perform it.

## Surfaces

```text
Sfere
  Desktop                  wallpaper + rail, per output
  Top rail                 identity · workspaces | context · clock | host state
  Workspace                one ordinary window, six destinations
    Sfere                  host and Machines, network paths and GPU ownership
    Machines               inventory, and the selected machine
    Control Center         Session · Audio and network · Input and appearance
    Diagnostics            Overview · Isolation and GPU · Inventory · Session
    Workbench              Golden Image candidates, never product Machines
    USB devices            blocked devices, allowed once or always
  Launcher                 Destinations · Machines · Commands
  System panel             quick adjustments (Ambient motion among them),
                           on the summoning output
  OSD                      transient confirmed host feedback
  Confirmation             one target-bound dialog, inside the workspace
  Lock                     hyprlock / swaylock, in the product language
```

The six destinations are **native application destinations**, not renamed
compositor workspace numbers, and they share one compositor-managed window.
It is opened deliberately, it takes keyboard focus like any other
application, the compositor places and stacks it normally, and closing it
returns to the same quiet desktop.

The idle desktop is a bottom-layer surface with an **empty input region**, so
no click is ever intercepted by something invisible.

## The top rail

At full width the rail has three bounded regions:

```text
[symbol Sfere] [workspaces]   [focused surface] | 09:41 Thu 4 Sep |   [focus] [GPU] [net audio battery] [settings]
```

The clock holds the display centre while both side regions still fit beside
it. Below that the rail reduces in a defined order rather than colliding:

1. the focused-surface context elides, then disappears;
2. the date disappears;
3. the wordmark collapses to the symbol;
4. workspace chips fold into a counted overflow.

Time, essential system access and any unavailable-data indication always
survive. Below 820 logical pixels the extra gaps between right-hand controls
collapse to their own padding and the left group uses the smallest spacing.
The workspace capacity reserves the clock's actual measured width and its
gaps before allocating chips, including the extra width of a counted overflow.
The focus item stays visible on narrow rails; only its Machine name may elide,
while its domain and state words remain unelided. If focus recovers while the
other sources are stale, the Host label can wrap below its prefix. A Machine
with unconfirmed state and a refused viewer each need a second line for their
warning. The workspace warning can then wrap at a word boundary so both
readouts fit. The GPU field leaves out its icon there while it starts with
the word GPU, which says the same.

- **Workspace chips** show only what the compositor reported: active,
  occupied or urgent. An empty or unreadable snapshot says
  "Workspaces unavailable" — the rail never invents workspace 1. Activation
  goes through the reviewed `workspace-select` operation. A snapshot older
  than 90 seconds is stale and reads the same, so the adapter's workspace
  and focus watchers re-publish at least every 30 seconds, measured from
  the last snapshot they published. On Hyprland each watcher ignores the
  events it has no use for (title events; for the workspaces also focus
  moving inside one); an ignored event publishes nothing and does not
  postpone that heartbeat, so a busy stream never ages into stale. The focus watcher does publish on every
  active-window event, and a new title of the focused window can cause one:
  it reports the same window again, and the shell and the focus accent ask
  about it afresh.
- **Context** is the compositor's own name for the focused host surface. It
  is host metadata about a host process. It is not a provenance claim and it
  is never the GPU trust tooltip wearing a different label.
- **Focus** and **GPU** are separate fields answering separate questions.
  The focus item and the core of the product symbol answer "where am I
  typing?" from the focused surface's identity as resolved by the host (see
  [Focused-surface provenance](#focused-surface-provenance) and
  [Bar core](#bar-core)). A verified viewer shows its Machine sphere and
  **Focus: dev-01 · Dev**, for example. The grey host sphere and
  **Focus: Host** appear for the empty desktop and for a Host window whose
  evidence is at most one second old. An unverified window, a Host window
  whose evidence has aged past one second or an unresolved managed surface
  reads **Focus: Not verified** with a hollow core and sphere, on one line
  like every other state. The accessible description gives the reason in
  plain words, always. Activating the segment opens Diagnostics with the
  resolver's own answer. Context and focus never merge: Looking Glass can
  appear in the context field while the focus segment names the Machine
  whose viewer it is.
  The GPU entry shows a
  current owner, a retained boot claim, or an unreadable source — and stays
  silent when ownership is known and nothing holds it, because a free GPU at
  idle is not news. When the host reports a domain outside the GPU policy
  holding a passthrough device the hook never saw, the boot claim reads
  **Unknown, reboot to reset** instead of the recorded rung.

## Sfere seal

**Sfere** is the first workspace tab. Clicking the product glyph in the rail,
pressing Enter on it or using its accessible press action opens this view;
so does `qs -c hyperlab ipc call workspace sfere`, for a compositor binding.
The command palette keeps its existing keyboard and IPC routes.

The view is the seal ([ADR 0069](adr/0069-sfere-seal.md)). An engraved seal
lies on the floor in perspective: rings, ticks, a faint chord between every
pair of network places, a pool of light under each network (stronger under
a lit one) and each network's name, subnet and mode along the outer ring.
The host stands above its centre: the containment ring of geometry B, drawn
by `IsolationGlyph` without its blades, its core a glass `NetworkSphere`
(character 0) lit in a luminous grey lifted from the host's provenance grey,
over a glow of the same grey that follows the host's light, and on its ring
one port per network of `hyperlabctl --json net list`, no more and no fewer.
No arcs and no engraved words surround the host (operator, 2026-11-30).

Every listed network is a `NetworkSphere` floating over its place, in its
`dom_<name>` colour and character: clean calm, dev swirling, services
banded, dirty flickering, lab lattice; an unknown network neutral and calm.
Its core is lit when a managed Machine attached to it runs and the Machine
inventory is current, dark otherwise. A spoke joins it to the host from its
own port. An isolated network (`forward` isolated) has a sealed port and a
broken spoke, and only an isolated one does. A spoke is not a proof of
reachability. Under each sphere: "N machines · M running" ("lit: M
running" when lit), "empty" or "isolated · sealed".

Each managed Machine is an electron on a tilted ring around its network's
sphere: bright when running and the inventory is current, hollow otherwise,
on a dashed ring when disposable. Past eight Machines the last ring reads
"+N"; the GPU's holder and the focused Machine always keep a ring. Machines on
no listed network and unmanaged domains are listed outside the seal, bottom
left, with a dashed mark.

The live layer ([ADR 0070](adr/0070-sfere-seal-live-layer.md)) shows only
what is true now. A running Machine's electron travels its ring at one speed
shared by every Machine, whatever its load; any other stands still. Behind it
a tapering trail is as long as its CPU load (0.4 + 1.8 x load radians), and
there is no trail without a load reading. Particles travel a whole spoke both
ways, one more each way for every tenfold of bytes per second; none at rest,
none without a reading, never on a broken spoke. A dotted beam labelled "GPU"
runs from the host to the electron of the Machine GPU ownership names, with a
token beside it; the token sits on the host when the host holds the GPU, and
nothing is drawn when ownership is unknown. Two rings widen round the network
of the Machine the focused-surface provenance names, with a ring round its
electron, or round the host when the host has focus; none when focus is
unrecognised. A rule between two networks would pulse from one through its
port, the host and the other port to the other, with a caption; the flow
matrix allows none, so no pulse is drawn
([`../problems/sfere-seal-rules-have-no-runtime-source.md`](../problems/sfere-seal-rules-have-no-runtime-source.md)).

Load and traffic come from raw counters: `hyperlabctl machine inventory
--json` adds `counters` beside its rows, read with one `virsh domstats --raw
--cpu-total --interface --list-active` on the existing connection: each
running Machine's `cpu_time_ns` and vCPUs, each network's summed `rx_bytes`,
`tx_bytes` and interfaces, and the read's monotonic `sampled_ns`. A
network's traffic is that of every active domain's interfaces on it, managed
or not, placed through each domain's definition (an interface on a bare
bridge counts for the libvirt network that owns the bridge, read with
`net-dumpxml`). A network with no active interface is left out, and an
interface that cannot be placed leaves the networks it may be on out, so
neither reads as "none". ShellState divides two consecutive samples; the
first sample, a counter that fell, a changed vCPU count or interface set, an
empty interface set, a gap over 90 seconds or a failed read give no reading,
never 0. Each Machine's tooltip (on hover, or under the keyboard in
an entered network), card and spoken line say its state, "load N%" or "load
unavailable" while it runs, "holds the GPU" and "has focus" where true; the
tooltip says "address unknown", because the shell has no source for it
([`../problems/sfere-seal-machine-address-has-no-source.md`](../problems/sfere-seal-machine-address-has-no-source.md)).
Under the keystone the host says who holds the GPU and whether it has focus;
the panel gives the selected network's traffic.

A click or Enter selects a network; the panel under the stage shows its
name, subnet, gateway, DHCP range, mode, GPU level and the outbound rule of
`docs/network-flows.md` in words, and its Machines as the Machines view's
cards without spheres. A card opens the existing Machine pane. A second
activation, `+` or "Enter <network>" enters the network; Esc or "← The
whole seal" returns. Tab enters the stage at one network, arrows follow the
seal's order and, inside an entered network, its Machines. A hidden list
gives a screen reader the host's freshness line, every network, every
Machine and everything outside the seal. A readable empty system offers one
Create a Machine action; an unreadable inventory never reads as empty (the
panel says the Machines are unknown), and a
network inventory that is off, failing or stale draws no network and says
why.

From a window of about 1280x720, or half of a 1920x1080 screen, no label of
the host or of a network is drawn over another; the selected network's
details scroll to their end at every size. The words engraved on the floor
are part of the drawing, not labels: a label may stand over them. The seal
keeps its own proportions while its words have room. When two lines at the
same height would meet, the words give way in this order, each step only
when the one before is not enough: the drawing spreads sideways, as far as
the words need and the window allows; "isolated · sealed" takes a line of
its own; the host's "every path passes here" leaves the drawing (the hidden
list keeps it). The freshness line always stays, no text gets smaller and
none is shortened. The panel has up to 36 % of the page, and more only out
of the height the drawing leaves empty. When the details still do not fit
they scroll, by wheel, drag, Page Up and Page Down, and a thin line beside
them says that there is more; another network starts from the top, a refresh
of the same one does not move them. Their column is as wide as the widest
row of any network, so an address stays on one line, and the facts go one
under the other when a card would not fit beside two.

Smaller windows have limits. In one lower than about 640 pixels the smallest
drawing does not fit, and the nearest network's words are cut at the bottom;
a step that would cut more of them is not taken, so there the host's sentence
may go while "isolated · sealed" keeps its line. In one that is also narrower
than about 640 pixels, or when a network stands straight behind the host (an
even number of networks), some words still meet: the drawing whose lines miss
the least room sideways is kept. A card that does not fit beside the details
is reached by dragging the cards sideways.

The host's core beats once for every successful refresh of the network
inventory, the Machine inventory or GPU ownership. When any of them is older
than twice the 30-second poll, failed or off, the core stops and dims and
the host's words say it: "data from 14:02 · Machine inventory not
answering"; otherwise "data current". With reduced motion it never beats.

The atmosphere (the seal's turning rings and ticks, dust, the host's light
rays) never carries state: it takes only the seal's geometry and a clock,
turns once in minutes and stops with reduced motion, a hidden view or the
**Ambient motion** setting off. One 33 ms timer drives the lit cores, the
heartbeat, the atmosphere, the camera and the live layer, and runs only
while the view is shown and something needs it; a locked session does not
stop it yet
([`../problems/sfere-seal-clock-under-session-lock.md`](../problems/sfere-seal-clock-under-session-lock.md)).
Sphere effects drop to `textureScale` 0.5 while the GPU is lent to a
Machine, or once 30 frames in a row miss 50 ms.

Run `python tests/sfere_view_contract.py --renders DIR` to keep the five
1920x1080 fixture captures: no Machines, five networks, thirty Machines,
lab entered, and a stale Machine inventory, and one capture for each small
window it checks, 1280x720, 1366x768 and 945x1037 among them. The contract
executes the real QML with inert transports over the real net list
formatter and the role's libvirt network template. `python tests/sfere_live_layer_contract.py
--renders DIR` does the same for the live layer over two inventory samples
per fixture: no Machines, five networks with focus on dev, thirty Machines
with twelve running, lab entered, and `declared-rule`, which declares a rule
no host has and is a fixture only. Software-verified; installed Quickshell
and Nitro/Predator acceptance remain open.

## Machines

The network band sits above the registry Machines, grouped by network.
Other libvirt domains appear in the final **Not managed · outside Sfere**
group. Both layouts give them a neutral outline and
read-only facts. Diagnostics uses the same raw domain inventory.
[External Machine visibility](adr/0060-external-machine-visibility.md)

The Machines header, Session and Diagnostics use raw libvirt running state,
including external domains and product configuration drift: **0 managed
running · 1 external running**. A failed observation says unavailable and a
stale observation says Last observed. An unreadable domain state makes the
summary Running state unknown. If product membership cannot be read,
known raw domains remain visible read-only and their total running count
names the missing membership. Their group is **Observed domains · membership
unavailable**, their row metadata says **membership unknown**, and the recovery
detail lifecycle is **unknown**. They become Not managed only when a readable
registry establishes that they are outside the product. A readable empty
registry keeps the first-Machine creation guidance even when legacy domains
exist; it mentions Not managed below only when there are domains to show.
If the raw observation fails, the total does not pretend to cover every
domain: it reads **3 managed · other domains unavailable**. A stale registry
read keeps **last observed** with its age beside the count.

Paused, in shutdown, pmsuspended and other known active states remain distinct
from running. Summaries append a separate count, for example **0 managed
running · 0 external running · 1 external active (not running)**. Only shut off
and crashed count as inactive. Without readable membership the activity count
remains visible without a managed/external split. GTK badges show the observed
state instead of calling an active non-running guest STOPPED. Action eligibility
is unchanged.

The sway session's Waybar VM pill shows running/total over every libvirt
domain, from the same raw observation, with each domain and state in its
tooltip. It has no registry membership and therefore no managed/external split.
If any runtime state is unknown, the pill shows **?/total** with an error state
and explains **Running state unknown** in the tooltip, retaining every domain
row and the known total. An unavailable inventory shows **?**. The recovery
reader receives a refusal from `vm list` when the domains provider fails, so
that failure says **Running inventory unavailable**, never zero running.
Recovery Overview also shows **? Detected VMs** on failure, reserving zero for
a readable empty inventory. Other active states add a separate numerator to
the bar, for example **0+1/7**, explained as **1 active (not running)** in the
tooltip. Unknown runtime state takes precedence over these numeric counts.
The automatic Swaybar fallback reads the same CLI payload and displays the
same count. Its inventory refresh interval is 30 seconds, matching the Waybar
VM pill, with a separate 30-second command timeout for the full document
build. Command failure, timeout and malformed JSON show **VM ?**. Installed
read latency still needs measurement on Nitro.

The host line describes the policy in the flow matrix. The host can reach
every network. Guests have DHCP and DNS at their own gateway. Other
guest-initiated access to the host requires a rule. The line starts with
the host's name, the kernel's own, as the telemetry bridge reports it, for
example **hypervisor-01 · reaches every network**. When the bridge cannot
read a valid name, or its reading is no longer current, the title **Host**
stands alone and the line starts with **reaches every network**.
[Allowed network flows](network-flows.md)

With the Networks view enabled (the default), the band shows one card per
declared network in palette order, with its subnet, live gateway and DHCP range,
forwarding mode, configured GPU level and outbound policy. Offline can serve
DHCP at its gateway while having **No route out**. Known NAT networks read
**Internet via NAT** when the reported mode agrees with the flow matrix.
A network absent from the matrix or a mode that conflicts with it shows
**Outbound unknown**. The card still shows the reported mode.

A lit sphere means a registry Machine attached to that network is running.
A dark sphere means it has Machines and none are running. A Machine whose
domain has yet to be created counts once on its declared network and adds
zero to the running count. Its tile reads **Not created**, labels the
declared network and keeps command text in Details. Details show `hyperlabctl machine project <id>` if the
generated spec is missing. With a matching spec and an idle provisioner,
the command starts at domain creation, even if a previous receipt recorded
that step as complete. An unsafe provisioning directory or lock suppresses
the creation command. A conflicting or unreadable spec shows
**Check the definition file of this Machine**.
Sfere keeps the Machine outside the seal until an attachment is observed.

A current card uses its network-coloured outline whenever it has no core.
**No machines** confirms an empty network. If a Machine's interfaces are
unreadable, a card with no known members says **machines unknown**, and an
occupied card shows its known total as a lower bound. Stale and unavailable
inventories show **machines unknown**.
If all unplaced Machines are known to be stopped, the running count on
an occupied network is still exact. The focused card follows its network
through refreshes, including changes to its DHCP range.
Arrow keys move between networks. Enter or a click filters to a network.
Activate the same card again or press Escape to clear the filter. On wide
outputs the band spans the inventory and the selected Machine pane.

Managed cards are grouped by network. Each nonempty group shows
its subnet, mode and count. A Machine with several interfaces can appear
in several groups. The mark and subtle wash on a card still follow its
reviewed provenance. The card shows the name, manifest OS, runtime state,
allocated memory, vCPUs, networks and lifecycle or passthrough
facts. The context header uses the same small mark. Unknown values are
labelled. An observed empty interface list reads **none**. An interface
backed by a bridge uses the network whose libvirt definition names that
bridge. An unreadable or ambiguous mapping leaves the attachment unknown.
The observed interfaces also place a Machine whose runtime shows configuration
drift, on every network they name, when the rest of its metadata matches its
record. Its card retains the drift warning and its action checks still apply.
The discard-at-shutdown footer requires a matching disposable runtime.
Otherwise the footer describes the configured lifecycle and says discard
is unknown.
[ADR 0071](adr/0071-machines-network-band.md)

The final **Not managed · outside Sfere** group is read-only and neutral.
Its cards show observed allocation and interfaces. Filtering a network keeps
external domains with a matching attachment in this group. The network's
activity count covers registry Machines only. The raw domain source
has no manifest OS. If registry membership becomes unavailable, these
rows instead say **membership unknown**.

Large inventories switch to a virtualized list. Each compact row keeps
allocated memory, vCPU and observed networks together on its second line. There is no two-row cap and no self-referential "view all" tile.

Selecting a tile opens the existing machine pane. Tab reaches every product tile; Left/Right
follow tile order, and Up/Down move to the closest column in the preceding
or following drawn row, across network groups. Focus scrolls into view, and
Enter or Space opens the pane. Filtering still applies to both populations.
Every tile has an accessible name; external tiles are read-only groups and
never enter the action tab order. **Selection never starts anything.**
The presentation contract guards the rendered `MachineTile` and dense row
against guest images (including derived and qualified image types), screen
copies and lifecycle calls. The unused former `MachineModule` is absent from
the source and deployment inventory. Existing installations may retain an
unreferenced `MachineModule.qml`: the source-copy task does not prune
destination files.

A readable empty registry shows one **Create a Machine** action beneath the network band, which opens the same Create view as **New Machine** in a
populated inventory. If no domains are present, the filter and layout switch
are hidden. Existing external domains remain below that guidance.
Unavailable inventory and a filter with no matches keep their separate
messages and never become the empty-host view.

`python tests/machine_showcase_contract.py` executes the production QML with
six synthetic Machines across four domains and one external domain, including
real Qt key events. Its optional `--render-dir DIRECTORY` writes native
1440×900 and 1920×1080 captures and a GTK comparison. The four network
fixtures at 1920×1080 cover zero Machines, five networks, thirty Machines
and the isolated network selected.
Only transports are substituted; physical acceptance on Nitro remains open.

### Network names

The shell shows a name for each of the five networks. The name is only for
the screen and for a screen reader:

| Name in the shell | Id |
| --- | --- |
| Trusted | `clean` |
| Dev | `dev` |
| Services | `services` |
| Risky | `dirty` |
| Offline | `lab` |

Commands use the id, and so do specs, bridges, firewall rules and colours:
a Machine made on **Risky** is made with the network `dirty`. The filter of
Machines, the launcher and the map find a network by either word. Any other
declared network is shown by its id as written, so one called `trusted` does
not read Trusted. An identity the shell does not know reads **Unknown**, and
one nobody classified reads **Unclassified**. `Theme.qml` holds the names;
no other file builds one.

### The selected machine

The pane holds a backend identifier, not a copied snapshot, and resolves it
against every new inventory. A machine that disappears keeps its name and
becomes "No longer available" with every operation disabled.

The latest answer to an operation on this Machine also stands in a strip at the
bottom of the pane, under the list and not over it, with at most two lines of
its detail; the **Activity** section at the end of the list has all of it.

Operations are grouped by the decision being made — **Connect**, **Power**,
**Advanced** — and availability is never guessed. The shell asks
`privatestack-machine-actions capabilities NAME`, which re-derives the answer
from the live libvirt inventory, the checked Sfere spec, the strict
runtime SSH inventory and the reviewed action registry. A disabled control
shows the bridge's own reason: *"Looking Glass is turned off for this
Machine"*, *"runtime SSH inventory has the wrong mode"*. For a Machine the
inventory reads as not created the shell asks nothing, because the bridge
answers only for a live domain: every operation is disabled with *"Not
created"*.

The bridge's reasons are written for the person at the pane, one sentence
for one cause under every operation:

| Reason | Cause |
| --- | --- |
| *Start the Machine first* | Console, SSH, Looking Glass, Verify or Close access on a Machine that is shut off or crashed, which **Start** can start |
| *The Machine is not running* | Shut down, Reboot guest, Restart capture or Force stop on a Machine that does not run; and Console, SSH, Looking Glass, Verify or Close access on one that **Start** cannot start (paused, as an emergency stop leaves it, in shutdown, suspended, or in a state that could not be read) |
| *Custosphera does not manage this Machine* | an operation that needs the Machine's spec, on an external domain |
| *This Machine has no fast screen: use the console* | Looking Glass or Restart capture on a Machine without a passed-through GPU |
| *Looking Glass is turned off for this Machine* | the spec has `looking_glass` off |
| *This Machine was not created from a Template* | Verify or Close access on a Machine that is not a product Machine with its generated spec |
| *This Machine has no GPU lease* | Start with the GPU or Start without the GPU on a Machine whose spec has no `gpu_lease` |
| *The GPU is in use by NAME* | Start with the GPU while another domain that is not shut off holds a passed-through device |
| *Who holds the GPU could not be read* | Start with the GPU while a domain that is not shut off could not be read |
| *The GPU trust state is unknown* | Start with the GPU while `hyperlabctl trust` cannot say which levels this boot still reaches |
| *The GPU was used at LEVEL in this boot; PROFILE needs a host restart* | Start with the GPU on a Machine whose GPU profile ranks above the level the GPU was last used at |
| *The GPU profile of this Machine could not be read* | Start with the GPU on a Machine whose spec names no GPU profile the ladder ranks |

What a Machine is comes before whether it runs, so an external domain that
is shut off reads *Custosphera does not manage this Machine* and is never
told to start first. *Start the Machine first* is an instruction, so it is
said only where **Start** is offered: a paused Machine is not told to do
what its own Start row refuses. No reason of the bridge, and no text of the
pane or of a Machine card, says "VFIO", "managed", "spec" or "transport".
That holds for what they show, not only for what they write: `hyperlabctl`
names one check of a verification `Domain matches spec`, and the pane and
the card read that label and say *Machine matches its definition*, in the
list under **Verify** and in the line of a check that failed. The
identifiers do not change: the verbs, the action ids and
`operation-in-progress` are the same. The product is named in that one
sentence as `tools/product.yml` names it, and the bridge contract holds the
two equal.

The Machine pane's Connect header and every disabled action show that cause,
never a generic sentence in its place. Capability failures preserve a
structured backend refusal even when stderr is empty, and distinguish a
nonzero exit, interruption, empty output and invalid data. A bridge that
fails to start is inspected after 5 seconds with bounded existence and
execute-permission probes. It names an absent/unreadable path, a
non-executable file, a failure despite an executable path, or an inspection
failure. Both probes together have a further 5-second bound and show the
installed path. A running capability read has 180 seconds for its sequence of
backend queries, each bounded at 15 seconds. Replacement or clearing cancels
the old bridge process, and a request is spent before publication so a late
callback cannot replace the result. Cancellation does not promise
termination of the bridge's CLI descendants. The installed Nitro failure
observed on 2026-11-02 still needs a readback; these software cases do not
identify its original cause.

A bridge newer than the running shell may answer verbs the shell does not
know. Those verb names are skipped: never stored, offered or shown, and the
known verbs are adopted exactly as without them. A known verb with a
malformed entry, or an answer for another Machine or another phase, still
refuses the whole answer. When the shell knows it is older than the
installed desktop (see [Installed updates and resident
code](#installed-updates-and-resident-code)), the Connect header says *"The
shell is older than the installed desktop: close the Machine connections
opened from the shell, then reapply"* instead of the invalid-data sentence;
a cause the bridge reported is still shown as it is.

For a VFIO guest the bridge reports the console as its *emulated* display,
and the pane labels it **Recovery console**: it is real and useful for boot
and login, but the guest desktop is on its passed-through GPU — Looking Glass
or the physical output. The console stays available; it is never presented
as the guest's desktop.

The bridge reconciles the domain's own managed metadata with the spec
inventory: a managed domain whose spec is unavailable is refused, not
treated as external, and an unreadable domain is neither. Start is offered
only from shut off or crashed. The SSH preflight applies exactly the
validation `hyperlabctl open ssh` enforces.

A Machine whose spec says `gpu_lease: optional` runs with the GPU or without
it ([ADR 0019](adr/0019-gpu-lease.md)). For such a Machine **Power** shows
**Start with the GPU** and **Start without the GPU**, in that order, and no
**Start**; every other Machine shows **Start** as before. The bridge says
which Machine it is, as `machine.gpu_lease` in its capability answer, read
from the spec and never from the domain's last run. Only its own `true` is a
lease, and until it has answered for the selected Machine the pane shows the
one **Start**, disabled like every other row. The two rows are the bridge
verbs `start-gpu` and `start-no-gpu`, which launch the reviewed operations
`vm.managed-start-gpu` and `vm.managed-start-no-gpu`; the shell adopts only
the record of the operation its verb launches. Both need a Machine of ours
with its spec, the lease, and a state **Start** starts from. The plain
`start` verb is still answered for such a Machine and starts the shape it is
defined in.

**Start with the GPU** is also refused while it could not succeed:

- another domain that is not shut off holds a passed-through device:
  running, paused or crashed, ours or not. One defined with the GPU and shut
  off holds nothing;
- a domain that is not shut off could not be read;
- `hyperlabctl --json trust` does not answer with a ladder it trusts, or
  could not be run;
- the Machine's GPU profile, the spec's `gpu_handoff_profile` or else its
  network, is a level this boot no longer reaches.

**Start without the GPU** stays offered in each of those cases. For these
answers the bridge reads the live inventory a second time and the trust
ladder once, and only for a shut-off Machine with the lease: the capability
answer of every other Machine costs what it did. This is advice for the
pane. The start playbook checks the holders again under the GPU lock, and
the qemu hook decides the ladder.

The pane's **GPU** row is the card's own line: `hyperlabctl` writes it from
what the host observes of the domain, never from the guest, and the pane
shows it as it is. The first line that applies is the one shown:

| GPU row | When |
| --- | --- |
| *GPU held* | the host's GPU reading names this Machine as the running holder |
| *GPU assignment unknown* | the Machine's state could not be read |
| *Starts with or without the GPU* | a Machine with the lease that does not run (shut off, crashed, paused, in shutdown or suspended), in whichever shape it is defined |
| *Running without the GPU* | a Machine with the lease that is running, defined without the GPU, with no passed-through device in its live definition |
| *Passthrough configured* | any other Machine whose definition has a passed-through device |
| *No passthrough configured* | any other Machine |

For this row a Machine has the lease when its own definition says so (the
`gpu-lease` word of its metadata, `with` or `without`, which the inventory
publishes as `gpu_lease`); the two starts above ask the spec. A Machine
that does not run is not said to have run in the shape it is defined in: a
start that was refused leaves the Machine defined in the shape that was
asked for, so the definition is not a record of the last run, and nothing
else records one. That line says what the Machine can do, not what it
holds, and not that it can start now: the pane offers the two starts only
from shut off or crashed. A Machine paused or crashed with the GPU may
still hold the device, which the GPU reading names only while it runs. It
reads *Starts with or without the GPU* too, while **Start with the GPU** on
another Machine is still refused with *The GPU is in use by NAME*. A
Machine running with the GPU reads *GPU held*, or *Passthrough configured*
when the GPU reading does not name it. The Machines list and the tiles are
unchanged: their words follow the passed-through device alone, so a run
without the GPU reads **No passthrough** there, and a Machine paused with
the GPU **Passthrough configured**.

The console of a run without the GPU is the Machine's primary display, not
a recovery one: the live definition has no passed-through device, so the
bridge answers `display: primary` and the row is named **Console**. That
run has no Looking Glass device, and its session is reached there
([the session without the GPU](guest-workspace-shell.md#the-session-without-the-gpu)).
The row's words are software-verified
(`tools/hyperlabctl/tests/test_render.py`); no Machine has been started
without its GPU on hardware yet.

The answer is an observation in `ShellState`, not a second model in the
transport: it is accepted only for the outstanding request serial, only if
it names the machine that was asked about, and only if every entry has the
reviewed shape. It is then used only while the inventory it was read against
is current. Console, SSH and Looking Glass each run in their own runner for
the life of the connection, so an open guest display never blocks power
operations or a connection to another machine; a connection that ends is
recorded as *closed*, not *completed*.

Each connection's client runs in its own user scope,
`hyperlab-conn-<Machine>-<verb>-<token>.scope`, and writes its output to
`~/.local/state/hyperlab/<kind>-client-<Machine>.log` rather than to the
shell ([ADR 0075](adr/0075-shell-launches-in-their-own-scopes.md)). A
restarted shell asks the bridge (`privatestack-machine-actions connections`)
which scopes are open and reads the Machine and the verb from each unit
name: the pane shows them connected, refuses a second one and records each
as *closed* when it ends. Only the refresh, which ends the shell with
`SIGKILL`, is covered: a graceful stop or restart of the shell by hand
(`systemctl --user restart hyperlab-quickshell.service`) may still end the
clients its runners started.

For a running Linux Looking Glass guest the bridge also offers **Restart
capture**, and the pane adds a **Stream** section
([ADR 0045](adr/0045-looking-glass-stream-health.md)). It shows what
`privatestack-machine-actions stream-health NAME` answered: whether the guest
agent answers `guest-ping`, whether the sender runs, and the stream state the
sender last logged, as one word (*Frames arriving*, *Stalled*, *Sender
stopped*, *No client*, *Guest not answering*). It is asked when the restart
becomes available and every 15 s while the pane is shown, and accepted only
for the outstanding request. Restart capture stops the sender, restarts the
guest's screen-cast portals and starts the sender again; the guest keeps
running and the Looking Glass window reconnects by itself.

**Force stop** is offered for every running Machine Custosphera manages,
with a passed-through GPU or without: the stop behind it
(`playbooks/vm-stop.yml`) is the same for both, and no decision or problem
note gave a reason for the earlier limit to Machines with the GPU. It is
refused for a Machine that does not run, for an external domain, and for a
Machine whose spec is missing or belongs to another domain. A Machine that
is paused or stuck in shutdown is not *running* and is still not offered it.
For a running Machine without the GPU each capability probe now resolves
this action too, one more registry read bounded at 15 seconds.

What a press loses is said before it is sent, in the shared confirmation:

| Press | Question | Name typed again |
| --- | --- | --- |
| **Shut down** on a disposable Machine | *Shut down NAME? It is a throwaway Machine: everything in it is deleted.* | no |
| **Shut down** on a permanent Machine | none: it is sent at once | |
| **Reboot guest** | none: the guest restarts inside the same QEMU process, so a disposable disk is kept ([ADR 0018](adr/0018-disposable-discards-on-stop.md)) | |
| **Force stop** | *Force stop this machine?* Unsaved guest data is lost; with a passed-through GPU, its devices may need to be attached again; when the inventory could not say whether it has one, *If it has the graphics card, its devices may need to be attached again*; on a disposable Machine, the throwaway sentence too | yes |
| **Close access** | what the step changes in the guest | no |

*is deleted* is said only when the runtime matches the Machine's record, the
same condition as the card's *discarded at shutdown* footer. Otherwise the
words are *may be deleted*. The graphics card is treated the same way: a
Machine whose runtime is not the recorded one is listed from its record,
without what libvirt says of its card, so the question names the devices as
a possibility instead of passing them over. Cancel sends nothing. The typed name is an
interaction safeguard, not a privilege boundary: the reviewed backend
remains the enforcement layer.

The setup check has its own words on the card and in Details: **Setup not
checked** for a Machine with no receipt, **Setup checked · done by hand**
after a Verify that recorded the earlier steps as set up by hand, and
**Setup unknown** for evidence that cannot be read. Start and Looking Glass
stay available on a Machine whose setup is neither finished nor verified,
and their rows say which of three it is: *setup not checked* only when
there is no receipt, *setup not complete* when a run stopped half way or a
check ran and failed, and *setup unknown* when the evidence cannot be read.
"Not verified" is left to the focus segment, where it means a window whose
owner is unknown.
`hyperlabctl machine show` and `machine inventory` keep their own text
(`Not verified yet`, `Verified · set up by hand`, `Provisioning unknown`);
the shell reads the receipt's state, not that text.

**Collect diagnostics**, under **Private diagnostics**, explicitly collects
one local archive for the selected product Machine. Selection, inventory
refresh and capability replies never collect anything. The bridge requires
one registered Machine, its checked spec and a consistent live managed
identity, and rechecks them at execution. External domains, Workbench
candidates and missing, ambiguous or drifting identities are refused.
For an eligible product Machine, each capability probe adds one product
inventory read and one diagnostics registry resolution, each bounded at
15 seconds. These run before the capability answer for all verbs; host
latency has not been measured. Keeping this agreement check makes unavailable diagnostics
visible before a click; execution still repeats the full check.

A running Machine uses the existing host and guest sources through pinned
SSH; a shut-off Machine uses `diagnostics collect NAME --host-only`. The
registry resolves both to fixed JSON CLI argv. Unreachable SSH leaves a
useful **Partial archive**, without changing host-key checks or the guest.
The pane shows the actual new path under
`~/hyperlab-evidence/diagnostics/`, scope, collected and unavailable counts,
and redaction count. Any unavailable source makes the result partial,
including when the collector exits zero. The bridge validates the result
and requires a new, non-symlink, user-owned regular archive with mode 0600
in the private mode-0700 directory; a collision or write failure is a
failure, never a saved result.

Only one collection runs at a time, on its own asynchronous transport.
The collector gets 660 seconds: five host commands at 30 seconds each,
up to 35 seconds for SSH inventory recovery, 5 for resolution, about 32
for bounded SSH readiness, six guest sources at 60 seconds each, and
publication margin. The shell deadline is 750 seconds (12½ minutes),
including identity reads. Timeout settles visibly, asks the bridge to
terminate and reap the collector's process group, then forces bridge
termination after another 5 seconds if needed. Failure and interruption
never claim an archive. A separate five-second startup check settles a
bridge that never runs, without waiting for the collection deadline
([failure and regression](../problems/machine-diagnostics-failed-start-delay.md)).
A running bridge keeps the full collection deadline. Retry is enabled
when cleanup ends. Capability reads, inventory, selection and
console/SSH/Looking Glass connections remain independent.

The immutable request id and Machine bind every result; selecting another
Machine cannot redirect it. Results remain on their Machine for this shell
session, separately from general activity. The pane renders metadata and
paths as plain text. Logs, source contents and collector stderr never enter
the pane, notifications or activity history. The archive stays local and
still needs private review before sharing: redaction is not publication
clearance, and guest logs remain untrusted diagnostic content. There is no
automatic opening, clipboard copy or upload. Behavioral fixtures verify the
software path; installed-shell and physical Nitro/Predator collection remain
separate acceptance gates.
The bounded subprocess and retained lifecycle boundary are proposed in
[ADR 0054](adr/0054-private-machine-diagnostics.md).

### Creating a Machine

**New Machine** in the Machines header replaces the inventory with the
Create view ([ADR 0017](adr/0017-shell-machine-creation.md)). It reads
`privatestack-machine-actions create-plan` each time it opens, and shows
only what the Machine factory allows: the ready Templates, the lifecycles
(permanent, or disposable where the Template allows it, see
[ADR 0018](adr/0018-disposable-discards-on-stop.md)) and networks of the
chosen Template, its resource profiles with what each resolves to, and
for custom resources the limits they are checked against (memory floor of
the image, vCPUs up to the host's, disk at least the sealed image, or the
smallest disk the Template asks for when that is larger). A
Template that cannot be created stays visible, disabled, with the reason.

`ShellState` validates the plan and turns the form into positional values;
the view submits nothing else. The bridge checks the request against the
plan again, records and projects the Machine through `hyperlabctl machine
create --project`, and launches the durable operation `machine.provision`.
A refusal leaves no record behind: the factory writes the spec first and
publishes the record last; when publishing, syncing or reading back the
record fails, it removes the record and then the spec this creation wrote,
so the same request can be sent again. When it cannot remove them, the
refusal says "cleanup incomplete" and names what stays. Its window asks for the
host's become password and, for a workstation, the Machine account's
password; neither passes through the shell. The operation runs exactly
`privatestack-machine-provision NAME`, which refuses a spec that is not
the record's projection and any plan step that is not the reviewed one for
the record's Template before it runs or asks anything; stopping the
operation still removes the password hash file before the runner may kill
the provisioner; a failed step ends the operation `failed`
with the step's exit status and keeps the Machine and its spec, since the
creation itself had succeeded ([first Machine](first-machine.md)). The
guest key is shown only by its fingerprint. Once the operation is dispatched the view closes on the new
Machine, whose pane can reopen the operation window; success is verified
like a start, by a fresh Running observation.

## Confirmation

One reusable dialog, owned by `ShellSurfaces`, living inside the workspace.

- The record is captured whole when the dialog opens and is the record
  executed. Selecting a different machine while it is open cannot redirect
  the operation.
- A question about a Machine shows the Machine's network beside its name,
  with the same mark and word as its card. A name that fills the line
  leaves the network the line below; a question about the host shows none.
- Cancel is default and holds focus. Escape cancels. Opening executes
  nothing.
- It is modal: while it is open the whole workspace behind it is disabled,
  so Tab and Backtab cycle only through the name field, Cancel and the
  confirm button, and no background control answers Enter or a click. A
  replaced record starts from an empty name and Cancel; closing returns
  focus to where it was. The body scrolls inside a bounded card and the
  buttons stay in a fixed footer at any window height.
- Leaving the destination, changing subpage, closing the workspace, opening
  the launcher or system panel, locking the session (on every lock path: the
  shared lock helper notifies the shell), the target changing state or
  disappearing, or a fresh capability answer that no longer offers the
  operation all invalidate it. An identical inventory poll does not.
- Submitting spends it, so a repeated activation cannot submit twice, and the
  captured target is re-checked against the current inventory at submission.

## Control Center

Three standard sections and optional read-only Networks and Nitro sections,
native, replacing the Rofi and GTK control routes entirely.

- **Session** — Lock and Suspend are immediate; Log out, Reboot and Power off
  go through confirmation, and the consequence text names how many machines
  are running when the host knows.
- **Audio and network** — the structured audio level with mute and ±5, and
  the observed network, temperature and battery. No toggle is drawn for
  something the reviewed bridge cannot perform.
- **Input and appearance** — keyboard layout, theme, wallpaper source and
  keyboard lighting (off · system trust · focused window, see
  [theme-system.md](theme-system.md#focus-provenance-accents-and-keyboard-rgb))
  as the reviewed cycling operations, the rail toggle, and the observed
  reduced-motion setting.

Focused-window fullscreen and opacity are shown here, and in the system
panel, as the shortcuts they are, not as buttons. A button would act on
whatever the compositor reports as focused when the queued action runs --
the Control Center itself, or a window focused after the click -- rather than
on a captured target. They stay on `SUPER + F` / `SUPER + O` until a
target-bound operation is reviewed, and the shell's action allowlist does not
contain them.

### Declared networks (on by default)

`host_desktop_common_networks_view_enabled` is a standalone boolean, default
`true`: a fresh install shows the declared networks, and `false` turns the
view off. The common desktop role rejects any other type before installing
anything and generates `/etc/xdg/quickshell/hyperlab/features.json`, owned by
root:root with mode 0644, beneath the existing root-owned config directory.
With the shipped defaults it reads:

```json
{"networks_view_enabled": true, "nitro_view_enabled": false, "caps_lock_is_super": false}
```

This small document contains only these three booleans, each at most once;
`nitro_view_enabled` is described [below](#nitro-hardware-readbacks-opt-in).
`caps_lock_is_super` is no setting of its own: it is `true` where the recorded
[hardware profile](hardware-profiles.md#caps-lock-as-super-on-the-predator)
makes Caps Lock a second Super key, and only adds that to the header of the
key sheet. Unreadable, malformed, duplicate-key, extra-key or nonboolean
content disables both views and that note; a missing member disables only its
own. The
running shell watches it: disabling withdraws the tab and returns an open
Networks page to Session, invalidating pending observations. Installation
starts or restarts no shell. The existing stage and recovery contracts still
apply.

When enabled, **Networks** shows every declared network from
`hyperlabctl --json net list`: its [name](#network-names), **Configured subnet**, **Configured
forwarding**, and **Libvirt observation** (`active`, `inactive` or `missing`).
Null configuration values read Unknown. Inactive and missing networks stay
in the list. The Machines band labels the CLI's configured level **GPU level**. Each row also
carries the live definition's `gateway` and `dhcp` range, which `net list`
reads with `virsh net-dumpxml` (never from `group_vars`): a value, `false`
when the definition declares none, `null` when it could not be read. The
Sfere seal and Machines band show them; a missing key or a value of another type refuses the
whole answer. Configuration is
intent, and an active libvirt network does not prove firewall rules, DNS
separation, reachability, a VPN, a host trust claim or a GPU lease. Network
isolation still needs its separate [flow checks](network-flows.md) and
physical acceptance.

`ShellState` owns the one read-only request through
`privatestack-hyperlab network-inventory`, whose fixed command is exactly
`hyperlabctl --json net list`. It reads on opening and on the existing
30-second slow cadence while the enabled Networks page, Sfere workspace or Machines workspace is
open. All three share the same reader and switch. Only one
bridge process may be in flight. Opening or reopening shows **Reading declared
networks** until the first reply or completion deadline, regardless of shell
uptime. A 15-second completion deadline marks an unanswered or failed start
unavailable and signals the bridge process to stop. Closing the last consumer or
disabling also signals that bridge to stop. Cancellation does not terminate the CLI or its
descendants as a process group; a child read can outlive the bridge. Each
flight keeps its request generation through cancellation; hiding, disabling
and reopening cannot publish a previous flight's answer or overlap a retiring
bridge process.

The complete array must validate before any row is published: object rows,
unique valid names, the three known state words, nullable string subnet and
forwarding fields, and bounded row/string lengths. There is no valid-prefix
publication. A valid empty array says **No declared networks**; malformed
JSON, an error object, a bad row, process failure or timeout says **Networks
unavailable**. After the shared 90-second freshness boundary it says
**Networks observation is stale** and withholds current rows. A fresh valid
answer recovers. Read-only cards are reachable with Tab; the shared frame
scrolls the focused card into view on a small window.

Deploy the accepted candidate through the host deployment first, including
the Sway-owned shared status bridge. Applying only `host-desktop-common.yml`
updates the feature document and QML but does not install that bridge. The
default needs no extra variable:

```bash
cat /etc/xdg/quickshell/hyperlab/features.json
privatestack-hyperlab network-inventory
hyperlabctl --json net list
qs -c hyperlab ipc call workspace controls
# Select Networks, compare the observations, use Tab and a small window.
```

Turning the view off and back on uses the common role without changing the
shell's activation policy:

```bash
ansible-playbook -K playbooks/host-desktop-common.yml --extra-vars '{"host_desktop_common_networks_view_enabled": false}'
# Repeat the same command: changed=0 is required on the second pass.
# The Networks tab must disappear, including while open, and the seal says
# the network inventory is off.
ansible-playbook -K playbooks/host-desktop-common.yml
# Repeat: changed=0; the shipped default shows the declared networks again.
```

Software checks are discovered normally in
`tests/host_desktop_common_contract.py`,
`tests/host_quickshell_readonly_runtime_contract.py` and
`tests/host_quickshell_runtime_contract.py`. They execute isolated Ansible
assert/copy fixtures, the real bridge with a tracing inert CLI, and the real
QML state, coordinator and presentation with inert transport. Require the
Qt runtime explicitly with
`HYPERLAB_REQUIRE_QML_RUNTIME=1 python tests/host_quickshell_runtime_contract.py`.
The fixtures cover all three row states, empty/unavailable/stale/recovery,
malformed and duplicate rows, opening after long shell uptime, failed starts,
deadlines, late replies, bridge cancellation on hiding or disabling,
disabling/reopening, keyboard focus and a small viewport. They do not prove
installed Quickshell process ordering, compositor focus or network isolation.
`tests/host_desktop_common_contract.py` also renders the shipped defaults with
no extra variable and holds this section's JSON example and commands to that
render; `tests/sfere_view_contract.py` and `tests/machine_showcase_contract.py`
open the seal and the Machines band from the rendered document.
Nested default/off convergence and physical acceptance on Nitro, then
Predator with the same frozen commits, remain required.

### Nitro hardware readbacks (opt-in)

`host_desktop_common_nitro_view_enabled` is a second standalone boolean,
default `false`, validated by the common role before it installs anything
and written as `nitro_view_enabled` into the same root-owned
`features.json` (root:root, mode 0644). Enabling it installs no driver,
client or broker, starts or restarts no shell or broker, and grants no
hardware action. The page tolerates a host without the Nitro backend: it
says the hardware is unavailable.

When enabled, Control Center gains a **Nitro** section that shows, from the
existing unprivileged client's status request:

- **Product** — the DMI product name the broker reports;
- **Fan driver settings** — the CPU and GPU fan percentages the driver
  holds. They are settings, not a measured RPM, temperature or performance
  figure, and the page says so;
- **Battery charge limiter readback** — on or off as the driver reads it;
- **Four-zone keyboard lighting** — the four static zone colours and the
  keyboard brightness.

Each readback appears only when its capability is the JSON boolean `true`. A
false capability is absence: its runtime value is not read and nothing is
shown in its place, so a false battery capability is never presented as a
disabled limiter and an RGB readback disappears when `per_zone` turns false.
A valid status with no supported capability says **No supported Nitro
readbacks** beside the product. The page shows no firmware effect, per-key
lighting, boot default, saved persistent setting, GPU ownership or trust, and
offers no editable control or Apply action. Nitro writes stay on their
existing reviewed paths, such as the legacy
[Control Board](nitro-control-panel.md), all through the narrow
[broker](nitro-control-backend.md); this page adds none.

`ShellState` owns the one request, `privatestack-hyperlab nitro-status`. The
bridge handles that field before its `hyperlabctl` prerequisite, so a host
without `hyperlabctl` can still read a working client, and runs exactly
`/usr/local/bin/hyperlab-nitro-control status`; extra words are ignored and
nothing in a field or response selects a command, path or write. A missing
client, a nonzero exit or empty output yields one fixed fallback object; the
client's own error text, which carries broker diagnostics, is not forwarded.

Reading follows the Networks transport: on opening and on the 30-second slow
cadence only while the enabled page is visible, one bridge process at most,
**Reading Nitro hardware** until the first reply, a 15-second completion
deadline that marks an unanswered or failed start unavailable and signals
the bridge to stop, and a request generation per flight so a reply after
hiding, disabling, a feature-file reload or reopening is never published.
Cancellation signals the bridge only, not the client as a process group.

A reply longer than 16384 characters (the client's own response bound) is
refused unparsed. Otherwise the whole envelope must validate before anything
is shown: `ok` exactly `true`; a product name of letters, digits, spaces and
`._()+-` up to 64 characters; `fan`, `battery_limiter` and `per_zone`
capabilities as JSON booleans, never coerced from strings or numbers; for
each true capability, `runtime.fan` as `CPU,GPU` percentages 0–100,
`runtime.battery_limiter` as a boolean and `runtime.per_zone` as four
six-digit hex colours and a 0–100 brightness. Any failure, an error object,
a nonzero exit or a timeout says **Nitro hardware unavailable** and shows no
value; there is no valid-prefix publication. After the shared 90-second
freshness boundary the page says **Nitro observation is stale** and
withholds every readback. A fresh valid reply recovers. Readback cards are
reachable with Tab, and disabling the view while the page is open returns to
Session.

Deploy the accepted candidate through the host deployment first, so the
shared status bridge carries the `nitro-status` field, then opt in and
restore with the common role exactly as for Networks:

```bash
ansible-playbook -K playbooks/host-desktop-common.yml --extra-vars '{"host_desktop_common_nitro_view_enabled": true}'
# Repeat the same command: changed=0 is required on the second pass.
cat /etc/xdg/quickshell/hyperlab/features.json
/usr/local/bin/hyperlab-nitro-control status
privatestack-hyperlab nitro-status
qs -c hyperlab ipc call workspace controls
# Select Nitro, compare contemporaneous readbacks, use Tab and a small window.
ansible-playbook -K playbooks/host-desktop-common.yml --extra-vars '{"host_desktop_common_nitro_view_enabled": false}'
# Repeat: changed=0; the Nitro tab must disappear, including while open.
```

The same three contracts cover this view.
`tests/host_desktop_common_contract.py` executes the role's assertions and
document copy for both flags and checks the exact bytes it writes.
`tests/host_quickshell_readonly_runtime_contract.py` executes the real
bridge with tracing inert `hyperlabctl` and Nitro clients: success, absent
`hyperlabctl`, absent client, nonzero client and empty output, with the
exact argv `["status"]` and no other call.
`tests/host_quickshell_runtime_contract.py` runs the real QML with recording
stand-ins for the Nitro process and the feature file and the real deadline
timer: default-off, opt-in, invalid features, missing or false capabilities,
bad types, ranges and colours, unsupported, loading, unavailable, stale,
timeout, failed start, late replies after hiding, disabling or a
feature-file reload, keyboard focus and a small viewport. They do not prove
installed Quickshell process ordering, the broker, the driver or the
hardware. Nested default/opt-in convergence and physical acceptance on Nitro,
then Predator with the same frozen commits, remain required.

## Diagnostics

Read-only, ordered by the questions an operator asks.

- **Overview** — every reviewed source, what it last said and when, plus the
  operations this session actually reported. Dispatch is never completion.
  Start, shutdown, force-stop and reset may be presented as *completed* only
  after fresh backend inventory verifies their distinct expected terminal
  state. Reboot and power-cycle both begin and end in Running, so Running
  alone is never accepted as proof that those lifecycle transitions occurred.
- **Isolation and GPU** — current owner, boot claim, observation age, the
  four-rung handoff ladder (CLEAN 3 · DEV 2 · DIRTY 1 · LAB 0), HOST above it
  as control plane and SERVICES in its own compartment outside the ladder.
  The diagram explains policy; it performs no handoff.
- **Inventory** — whether the inventory can be trusted right now, and the
  per-provenance product counts, plus the same Not managed domains and split
  running counts as Machines, shown only when their sources are known. Missing
  membership uses the same Observed domains heading and unknown row metadata.
- **Session** — the compositor's identity for the focused surface (with its
  PID and window), the resolved provenance with its state, source, domain and
  reason code, host telemetry, and the appearance state including whether the
  provenance colour table is complete.

## Workbench

Golden Image candidates ([ADR 0015](adr/0015-golden-image-capture.md)):
domains adopted to be captured into an image. A candidate is never a product
Machine: its domain appears read-only under Not managed in Machines, and the
Workbench refuses to adopt or seal a product Machine. The view reads the machine bridge's `workbench`
answer (the root-owned registry joined with live state) when it opens, every
15 seconds while it is shown and after each operation; a reading that does
not validate is reported as unavailable, never shown as a list.

Each candidate shows its target image, profile and base, and whether it is a
candidate or captured (with the start of its digest). Start, Shut down and
Console reach it as they reach any domain. **Seal** is offered only for a
shut-off candidate: the bridge checks the registry and the live state again
and hands it to the operation runner, whose window asks for the password and
runs `playbooks/workbench-seal.yml`. The seal is verified only when a fresh
Workbench reading shows the candidate captured; a shut-off domain is never
taken as proof. Import, validation and release stay in the terminal, with the
commands the seal prints.

## USB devices

The host blocks every USB device its policy does not name
([ADR 0038](adr/0038-host-usb-device-policy.md)). This view lists the
devices the kernel reports, blocked ones first, each with its name,
`vendor:product` id, port and what it presents (storage, video, keyboard or
mouse...). It reads the machine bridge's `usb` answer, itself
`hyperlabctl usb list` over `/sys/bus/usb/devices` without privilege, when it
opens and every 15 seconds while it is shown; a reading that does not
validate is reported as unavailable, never shown as a list.

**Allow once** lets a blocked device in until it is unplugged; **Allow
always** also appends a rule for it to the USBGuard policy. Both are offered
only for a blocked device that presents no keyboard or mouse: a disabled
action says why, and a device that presents one is allowed only from a
terminal (`sudo usbguard allow-device <id>`), after checking it. The bridge
reads the device list again and refuses the same cases, then hands
`usb:PORT:SCOPE:VVVV:PPPP` to the operation runner, whose window asks for the
password and runs `playbooks/host-usb-allow.yml`. The vendor:product id shown
on the card travels with the allow, so a different device plugged into the
same port meanwhile is refused by the bridge and again by the playbook. As
root, that playbook checks sysfs and USBGuard again: exactly one blocked
device at that port, with that id, no keyboard or mouse interface, then
`usbguard allow-device` (with `-p` for always), then reads the kernel's
authorization back. The allow is verified only when a fresh USB reading
shows that device authorized at that port.

## Emergency stop

Engage explicitly from the host CLI with `hyperlabctl panic engage`
([ADR 0047](adr/0047-emergency-stop.md), Proposed): every running Machine has
its network links set down, then is paused, and what was changed is recorded
privately. Inspect it with `hyperlabctl panic status`. No emergency shortcut
is bound in Hyprland (checked by executing its configuration) or in Sway (at
this revision, unchecked), nor advertised on the host key sheet;
`SUPER+SHIFT+Escape` is an unbound proposal pending the operator's key choice.
A later, separately authorized binding must add its matching sheet row too.
The physical stop/restore campaign remains open.

The shell reads that record through the machine bridge's `panic-status` every 5
seconds. While it exists, the top rail shows **Emergency stop** (it opens
Machines) and the workspace shows, above every destination, "Emergency stop:
Machines paused, networks cut" with how many Machines and links it changed.
An unreadable record never clears it. **Restore** opens the shared
confirmation, which asks for the word `restore` typed; the bridge then runs
`hyperlabctl panic restore --confirm`, which reconnects and resumes exactly
what the stop changed. A partial restore keeps the stop shown with what
failed, and Restore again retries only that. The shell cannot engage the
stop. CLI restore is also available as `hyperlabctl panic restore --confirm`;
without `--confirm` it refuses. Status and Restore remain available for a
record created explicitly from the CLI, independently of any shortcut.

## Fullscreen frame

A fullscreen window covers the rail and has no border, so the usual frame
disappears exactly when a guest could imitate the host. While the focused
window is fullscreen, the shell draws a ring around that window's output on
the overlay layer, above every window
([ADR 0039](adr/0039-host-frame-around-fullscreen-guests.md)): in the
network colour of a verified guest viewer, or in the Unknown tone (the
theme's `text`, as on the bar and on a window border) for a surface still
resolving, unresolved or unavailable. A Host window gets no ring while its
evidence is at most one second old, and the Unknown ring once it is older
(ADR 0039, amendment of 2026-12-08).

The ring shows by itself for three seconds, with a label at the top of the
output ("dev-01 · Dev", or "Not verified" and a plain reason), when a
window not proven Host becomes fullscreen, gets the focus while fullscreen
or changes its answer (amendment of 2026-12-18). The reason comes from
the host's list of explanations, such as an SSH destination it cannot
prove. An invalid or unavailable answer gets a generic explanation.
A new title or the 30-second heartbeat leaves the cue alone when the
answer stays the same. A change of process, application ID, window ID or
X11 flag starts a new check with the Unknown ring.

After three seconds the label goes. The ring stays until the host can
place the guest and the keyboard confirms its colour. At that point the
shell needs a reading for this window, Machine and network written after
the cue began. It reads `$XDG_RUNTIME_DIR/hyperlab/keyboard-light.json`
when the cue ends and every fifteen seconds, so a confirmation that comes
later than the cue's end leaves the ring on for up to fifteen seconds more.
The accent service checks a new fullscreen colour again after two seconds,
then every ten seconds. The ring stays if the record is missing, unreadable or older
than 30 seconds. If the service dies without removing its record, the
ring returns within about 45 seconds. A correction of the host's clock
backwards does not make a record that nobody renews young again: the shell
measures its age on its own clock. After such a correction the ring may stay
longer, by at most the size of the correction.

Before each renewal the service reads the keyboard again. The ring stays
at brightness 0, when another program has changed the colours or while
the broker has yet to confirm a write. A record that contradicts itself
or repeats a field counts as unreadable. A keyboard can also go dark by
itself when nobody types, and nothing reports that, so the ring comes
back after 20 seconds without any input, also while a viewer inhibits idling,
and goes with the next input. Pointer movement counts as input, though it may
not wake the light: with only the mouse in use, neither may show. While the
host is locked the keyboard does not follow either, and the lock notice ends
the confirmation the shell holds, so the ring is there after the unlock, also
of a short lock. It can stay for up to about 15 seconds, or half a minute
after a lock of only a few seconds. Control Center, Appearance, "Fullscreen ring" sets a few seconds
(the default) or Always (`~/.config/hyperlab/fullscreen-ring`), and says
why the ring stays when the keyboard cannot let it go.

"Show networks", Super+N (`qs -c hyperlab ipc call networks show`, through
`privatestack-focus-accent show-networks`), shows the ring and its label
for four seconds, a Host window's in Host grey; pressed again while they
show, until the next press. The same key shows every visible window's network
on the borders; a fullscreen window without the focus, on a second output, has
neither border nor ring. The ring and its label take no input and reserve no space; a
guest cannot draw over them or turn them off.

While the system panel (quick settings), launcher (including search) or a
confirmation dialog is open, the shell hides the label on that output so
commands stay readable. The ring keeps its usual colour, width and timing.
The bar keeps the focused window's name. Closing the surface reveals the
label only if the three-second cue or "Show networks" is still active.

The panel and launcher use the output that opened them. A question follows
the workspace window, even when focus moves elsewhere. If the shell cannot
locate an open surface, it hides the label on every output until it can.
Register new command surfaces in `ShellSurfaces.commandSurfaceOutputs`.
Each fullscreen frame checks its own output through `ShellState`.

## Durable machine operations

Managed start, shutdown, reboot, force stop, power cycle and reset run through
`privatestack-operation`, never through QML or a terminal:

- `launch` re-resolves the allowlisted action from the checkout, refuses a
  second non-final operation for the same machine under one lock, writes a
  private record (`$XDG_RUNTIME_DIR/hyperlab/operations/<id>.json`, 0600) and
  starts `hyperlab-operation-<id>` as a transient user unit.
- The unit runs `privatestack-operation run <id>`, which owns a private PTY as
  Ansible's controlling terminal and relays it over a 0600, same-uid socket.
- Foot runs separately in `hyperlab-view-<id>-*` as `attach <id>`, an observer.
  Closing it detaches and never signals the operation. The Machine pane's
  *Open operation window* (bridge verb `operation-view`) reattaches, replaying
  recent output, for example to answer a pending become prompt.
- Records move `requested → dispatched → running → succeeded | failed |
  interrupted`. `interrupted` means the unit itself stopped (for example
  `systemctl --user stop`) or was found inactive before reaching a result.
- Runner `succeeded` means the reviewed backend command exited successfully;
  it is not automatically proof of every lifecycle transition. The shell
  reconciles start, shutdown, force-stop and reset against a fresh distinct
  backend state. Reboot and power-cycle deliberately become `unverified` in
  presentation after execution succeeds because both start and finish in
  Running; a future typed backend transition receipt may strengthen that
  status without making QML a lifecycle authority.
- A state is fresh when its reading came after the shell saw the operation
  end, and it counts for a minute of elapsed time. The order is the one the
  shell saw, not the dates, because the host's clock may be corrected
  backwards meanwhile. An end first seen with a date in the future is
  `unverified`.
- The shell polls `operations` every 2 s. A shell restart rehydrates from the
  records, and a record-less active unit refuses new lifecycle requests.

The historical independent review for this design is recorded in
[`c9-independent-review-2026-09-27.md`](c9-independent-review-2026-09-27.md).

## Focused-surface provenance

`ShellState` turns every focus snapshot from the compositor adapter into one
numbered request to `privatestack-surface-provenance stream`, a read-only
bridge to the reviewed resolver (`tools/surface_provenance.py`) in the
repository checkout. The request carries the PID, app id and window id; the
window title never leaves the adapter.

- Only the answer to the latest request is accepted. A different surface
  drops the previous identity immediately, so a guest identity never stays
  attached to the window that replaced it. Even an identical PID/window
  tuple clears its answer until revalidated, to avoid cached PID reuse.
- Every answer is shape-checked before presentation: a guest identity must
  agree with its `network_profile`, come from `host-owned-vm-spec`, name a
  domain and answer for the focused PID; a reason outside the resolver's
  vocabulary invalidates the answer.
- The empty snapshot has no PID, app ID or window ID and reads
  `Focus: Host` (reason `no-focused-client`). A Wayland PID whose
  processes pass the Host scan reads `Focus: Host`
  (`host-process-no-vm-access`) on evidence at most one second old; see
  [Host windows and bounded freshness](#host-windows-and-bounded-freshness).
  The platform's own panel reads `Focus: Host` on its identity instead
  (`host-shell-panel`), under the same bound; see
  [The panel's own windows](#the-panels-own-windows).
  The shell checks that the answer belongs to that Wayland PID.
  On Sway a focused empty workspace reported by node ID still reads
  `Focus: Not verified`.
- Every unresolved answer carries its reason in plain words: the
  resolver's refusal (`transport_refusal`) selects a sentence from
  `ShellState.provenanceRefusals`, and an unlisted refusal invalidates the
  answer.
- The resolver re-reads the per-user registry for every request. An
  untrusted registry, a resolver error, an unanswered request (3 seconds)
  or a stopped resolver is *unavailable*; none of them becomes HOST. The
  watchdog kills only its owned resolver process; focus churn cannot extend
  the deadline. The resolver restarts after 2 seconds with a new request for
  the current surface. Completed or cancelled requests cannot answer again.
- Provenance is re-resolved on every focus event and on the adapter's
  30-second heartbeat, which bounds how long specification drift or a
  vanished process can go unnoticed on a surface that keeps focus.


### Narrow Nitro deployment and physical acceptance — PASS

The focused-surface provenance path is now physically accepted on Nitro in
addition to its source and contract verification.

The accepted runtime evidence covers the security-relevant boundaries rather
than trusting application labels:

- a reviewed managed Looking Glass surface for `arch-dev-vfio` resolves to
  `DEV` from the host-owned VM specification;
- the reviewed managed SSH surface resolves to `DEV`;
- an ordinary unregistered Foot terminal resolved as `HOST` (the rule at
  the time; it is now an unverified window, and this observation does not
  accept the change: see below);
- a Foot window spoofing the managed SSH application id and title but lacking
  the reviewed registration fails closed as `Unresolved`;
- rapid switching between host-native and managed guest surfaces does not
  retain stale guest provenance;
- guest titles and application ids alone do not establish trust.

The managed SSH route is registered as surface kind `ssh`, with `/usr/bin/foot`
as its reviewed executable. `ShellState` accepts `ssh` only as one of the
reviewed managed-surface kinds and still requires a valid resolver answer
correlated to the focused PID/window request.

The spoof test is especially important: a window using
`hyperlab-managed-ssh` and an SSH-looking title without a matching reviewed
registration produced `managed-surface-not-registered`, no guest trust, and
the shell presented `Unresolved`. This preserves the fail-closed boundary.

The Nitro deployment was intentionally narrow. The provenance bridge and
shared shell source were deployed without changing VM trust, GPU ownership,
network policy or guest metadata authority. Provenance remains host-owned and
is re-resolved on focus changes.

Classification:

`C9_C_MANAGED_SURFACE_PROVENANCE=PHYSICAL_PASS`

The deterministic coverage in
`tests/surface_provenance_live_binding_contract.py` and
`tests/managed_ssh_surface_provenance_contract.py` remains the regression
boundary for this behavior.

### Unregistered windows are unverified — pending reacceptance

A window with neither a verified registration, an attributable transport
nor a fresh Host proof (see
[Host windows and bounded freshness](#host-windows-and-bounded-freshness))
has no live focus identity. The bar reads `Focus: Not verified`, with the
reason in its accessible description. The Unknown ring appears when
fullscreen and focus-trust restores the operator's colours.
The surface provenance, live binding, Quickshell runtime, bar,
presentation coordinator and focus accent contracts exercise these
states. Nitro and Predator acceptance remains pending.

### Windows that reach a Machine take its network — pending Nitro

A window nobody registered still takes a Machine's network when the
resolver proves, without running anything, that it reaches that Machine
([ADR 0039](adr/0039-host-frame-around-fullscreen-guests.md), amendment of
2026-11-30): `ssh` in the foreground of a one-window Foot (peer matched
against the Machine's runtime inventory, subnet and bridge neighbour, so
an alias works), a `virt-viewer` or `remote-viewer` while it is connected
to a running Machine's SPICE display (the socket peer or loopback port
libvirt gave that domain's QEMU, never the Machine named in its
arguments), and a Looking Glass client holding the device that exactly one
running domain was started with. Both need evidence no QEMU can forge: a
libvirt PID record on a path only root may rename entries in, and, for a
viewer, the accepted display socket in that domain's own QEMU descriptor
table. With libvirt's layout (`/run/libvirt/qemu` owned by the QEMU user,
QEMU descriptors unreadable by the operator) neither is available, so on
such a host an unregistered viewer or Looking Glass client reads `Focus: Not verified`
today and only the registered `hyperlabctl open` path colours them. A
background SSH query with all its streams redirected is left out, so it
does not hide the foreground session. A viewer still waiting, or detached, reads
`Focus: Not verified`. An unregistered `virsh console` also reads `Focus: Not verified`: its stream
travels inside the libvirt daemon's socket, which says nothing the host
can read about the domain. A proven transport answers
`surface_class: detected-guest` with reason `detected-transport-resolved`;
`ShellState.validProvenance()` accepts it like a registered guest, with its
own reason and transport kinds (`ssh`, `spice-console`, `looking-glass`;
`serial-console` stays accepted for the class but no detection produces
it), so the bar core, the focus item, the window border, the
fullscreen ring and `focus-trust` keyboard RGB show that network. Several
Machines in one window read the least trusted network; anything unproven
reads `Focus: Not verified` as before, with a `transport_refusal` diagnostic in the
resolver answer (for example `destination-unmatched`, `ssh-peer-unproven`,
`multiplexer-client`, `relayed-session`, `session-outside-window`,
`descendant-not-inspectable`, `shared-process`). Finding no transport is
not proof that a window is the host's own: the recognised programs are a
list (ADR 0039). The host-window rule below adds the proof it needs.

The focus snapshot carries `xwayland`, from Hyprland's `xwayland` field or
Sway's `shell`; only a compositor that says the surface is a Wayland one
clears it, and `ShellState`, `focus_accent.py` and the resolver take a
surface without the flag as X11. An X11 client declares its own PID
(`_NET_WM_PID`), so the resolver uses neither the registry nor detection
for an X11 surface and answers as an unverified window, with
`transport_refusal: x11-pid-unverifiable`.

A session can start or end while its window keeps focus. The shell and
accent service refresh a detected guest after 2 s, a Host window after
500 ms and an unverified window after 3 s, or after 500 ms when the answer
only says that processes started or ended during the scan. Registered
surfaces and the empty desktop use focus events.

An SSH client that is starting or connecting names no Machine yet
(`unattributable-session`, `ssh-peer-unproven`). A window that was Host keeps
the 500 ms for `provenanceConnectingMs`, ten seconds after its last Host
answer, so the network shows within a second of the connection. A new title
reports the same window again and does not end that time; another window
does. Afterwards the 3 s apply: an SSH through a proxy, which never proves
its peer, is not asked about twice a second for ever, and a connection that
takes longer than ten seconds, or starts in a window that had not read Host,
shows its network up to about three seconds late. It never reads Host
meanwhile.

`tests/fixtures/surface_exit_latency.py` starts a fresh SSH session in
an already focused fullscreen terminal that reads Host after an earlier
session exits. It holds the next answer back for 1.2 s and requires the
bar to leave Host and the Unknown ring to return within one second of the
request that proved Host, before the answer paints dev. The accent service
turns the keyboard and that window's border Host grey, then paints both dev
within one second of SSH starting. A second pass asks
while the SSH client is still connecting and requires all three to show dev
within one second of the connection.

### The border of the focused window, and Show networks

Operator decision of 2026-12-17
([ADR 0077](adr/0077-every-window-wears-its-network.md), amendment of
2026-12-18): under Hyprland with the trust-model theme the focused window
wears the colour of its own answer. A window that reaches a Machine shows
that network, a Host window Host grey, any other the neutral text tone the
bar uses for `Focus: Not verified`. Every other window has the theme's
inactive border, one quiet neutral for all of them; the colour is written
for the focused state only, so the compositor takes it off as soon as the
focus moves. No window has a halo.

"Show networks", Super+N, puts every visible window's own answer on both
border states for four seconds. Press again to keep them visible until the
next press. The key leaves the focused window's regular checks running.
Its answer stays in place. The other visible windows read Unknown until
each gets a fresh answer. Hyprland takes the key even while a guest viewer
holds the keyboard or inhibits shortcuts (`dont_inhibit`). Five other keys
pass the same way: volume up, volume down, mute, brightness up and
brightness down. The speakers and the panel belong to the host, and a guest
has nothing of its own to change with them when they are pressed alone: a
managed Linux guest uses Alt with the volume keys, which still reaches it. No
other host key passes. A fullscreen window shows the ring only if it has the
focus. Sway does not bind Show networks.

`focus_accent.py` paints them, not the shell. While the networks show, it
asks about a window without focus when it opens, comes on screen or
changes, and then at the periods above; otherwise it asks about none of
them, and its resolver process waits. A Host border loses its grey before
its proof is one second old, as the bar does. Several Host windows on screen
share one resolver process: when their proofs take longer than a second
altogether, some read Unknown. A window on a hidden workspace is not asked
about until it is shown. The bar core, the focus item, the fullscreen ring
and the keyboard keep following the focused window only. Other themes and
Sway keep their neutral borders. See
[theme-system.md](theme-system.md#focus-provenance-accents-and-keyboard-rgb).

A title decides nothing, so a window that keeps renaming itself keeps its
colour: the accent service asks about it no more often than every half second
and voids no answer. While the session is locked or every panel is off it
renews no Host proof, because no window can be seen; a window that takes the
focus then is asked about once. Locked, it also gives the operator's own
keyboard colours back in focus-trust, so that a network's colour at a lock
screen is a reason not to type a password there. The shell keeps its own pace then.

### Host windows and bounded freshness

Operator rule of 2026-11-25 ([ADR 0039](adr/0039-host-frame-around-fullscreen-guests.md),
amendment of 2026-12-06): a host window that reaches no VM reads Host, in
grey, the product's own windows included. On 2026-11-25 the Machines panel,
the reviewed-operation terminal asking for the become password, a plain
Foot and Firefox all read `Focus: Not verified`, so the bar said Unknown
while the operator typed a password into the product's own terminal.

The resolver answers `surface_class: host-native`, reason
`host-process-no-vm-access`, for a Wayland PID only after a stable process
and channel scan accounts for the window's descriptors. Unknown covers
disappearing or replaced processes, unverified local socket peers,
unconnected datagrams, unsupported sockets and an incomplete network
policy. The resolver can assign a readable descendant to a separate
window when the compositor proves its distinct Wayland surface and the
process is outside the focused window's terminal. A helper outside the
tree joined to it only by an anonymous socket pair (Firefox's crash helper),
or by a pipe of the window's when init or the user manager adopted it and it
is no older than the window (Chrome's crash handlers), is checked with its
descendants like the window's own processes: at most 64 processes and four
steps from one helper to the next.

A browser holding an unconnected UDP socket reads Unknown, as the proof
requires: such a socket can send to a Machine without naming it. On the
development host on 2026-12-06 the running Firefox held one (`0.0.0.0`,
state 07) in its main process; a plain Foot with no relay read Host. Its
refusal is `datagram-destination-unproven`, and the bar's reason says "A
datagram socket can send to any address, so its destinations cannot be
proven". It stays refused until its destinations can be proven.
On 2026-12-17 Chrome read Unknown on the same host for socket pairs made
inside its sandbox, which the host's socket table does not list
(`socket-unaccounted`), and for part of the time for a connected UDP socket
(`network-peer-unproven`). A terminal answers for a browser opened from it,
which runs in its session; one opened from the launcher leaves every terminal
alone.

The Machines panel's status queries use reviewed system-libvirt commands
and the fixed, noninteractive Looking Glass health probe. The
reviewed-operation terminal binds its attach socket to the runner's user
unit and to the record for the initial echo-disabled become prompt. The
terminal keeps reading Host while the password is typed: printable
characters, backspace and delete keep that phase, and the runner clears it
on any output and before forwarding Enter or any other byte that could
submit or end the prompt. A process outside the window that holds its
terminal (`setsid ssh` typed in a Foot) makes it Unknown
(`session-outside-window`), and so does a separate window started from a
terminal inside this one (`script`) that still holds that inner terminal. A
process that cannot be read, the operator's or one of another account that
the window may have started (`su -c 'setsid -f ssh …'`), or others that never
settle during the scan, make it Unknown with a reason of their own
(`other-process-unreadable`, `host-processes-unsettled`): nobody was found
holding anything. A program already running as root below another terminal,
or below a Machine operation, does not. A window that runs a hypervisor of
its own, such as a QEMU started by hand, shows a guest and reads Unknown
(`hypervisor-running`), and so does a window with such a QEMU's serial line
(`-serial pty`) open. A process outside the window that holds one end of a
socket connection between the window's own processes makes it Unknown
(`unix-peer-unproven`), and so does one that holds a pipe and is not such a
helper (`pipe-peer-unproven`). A named FIFO open in the window does too,
except the end of a logind inhibitor lock that only writes: root owns it and
nobody else can open it. Verify Existing relays guest
work and remains Unknown. The resolver fixtures cover a
plain terminal and an accounted browser. The observed Firefox datagram
refusal still needs hardware acceptance separately from the accounted
fixture.

Operator decision of 2026-12-07 (ADR 0039, amendment of 2026-12-08): live
Host rests on evidence at most one second old.

- The resolver's bound is `HOST_EVIDENCE_MAX_AGE = 1.0`. The whole proof,
  its final revalidation of processes, descriptors and socket peers and
  states included, must finish within it, counted from the request's
  arrival; otherwise the answer is Unknown, `host-evidence-stale`.
- The shell starts an evidence clock for every request it sends and
  re-asks a Host window 500 ms after the last request, or 100 ms after its
  answer when that comes later. Answers that take up to about 0.4 s keep a
  Host window steady; slower ones leave gaps in which it reads Unknown. The
  Host answer is shown only while its own request's clock runs; when it runs
  out first the window reads `Focus: Not verified` (`host-evidence-expired`)
  with the Unknown ring in fullscreen, until a fresh answer arrives. An
  answer that arrives after its clock ran out is never shown as Host. A new
  report of the same window asks again and leaves both the answer and its
  clock alone.
- An SSH started in a Host window therefore takes its network, or reads
  Unknown, within one second. The offscreen fixture holds the answer
  after SSH starts for 1.2 s and requires the bar to leave Host about one
  second after the request that proved it.
- The focus accent re-asks a Host window every 0.5 s, sooner when its proof
  takes long, and paints gained VM access at the next resolution. A Host
  window never moves wallpaper. In `focus-trust` the keyboard turns the Host
  grey, as for the empty desktop, and keeps it only while a proof less than
  one second old stands, also while a window that keeps changing its
  application name voids the answers; the empty desktop's grey gives way
  within a second of the first report of a window in the same way (operator
  rule of 2026-12-15;
  [theme-system.md](theme-system.md#focus-provenance-accents-and-keyboard-rgb)).
- The live Machines panel needed three more facts (ADR 0039, amendment of
  2026-12-08): the adapter's Hyprland event readers drop their spent
  heredoc stdin, the operator's non-dumpable systemd user manager and its
  `(sd-pam)` helper are bound to their `user@` init scope instead of
  refusing every internal pipe, and a proof spoiled by a process starting
  or ending during the scan is repeated (three times at most) while the
  window process is unchanged.
- A proof looks at the host twice and refuses when the looks differ. In each
  look every process's descriptors are listed once, for all the checks, and
  nothing is kept for the next answer (ADR 0039, 2026-12-17). On the
  development host one answer for a plain Foot went from about 230 ms of
  processor time to about 53 ms.
- The document portal's set-user-ID `fusermount3`, which the operator cannot
  read and which runs for the whole session, is bound to its daemon, unit
  and one mount instead of refusing every terminal (ADR 0039, amendment of
  2026-12-15).

### The panel's own windows

The panel starts short programs all the time, keeps a connection to libvirt
and is the parent of the consoles it opens, so the scan above cannot hold
steadily for it; on the Nitro on 2026-12-17 it read Unknown with the light
border. Its windows read Host because the host draws them
([ADR 0039](adr/0039-host-frame-around-fullscreen-guests.md), amendment of
2026-12-18, proposed), not because they reach no Machine. A window whose
process runs `/usr/bin/quickshell` is judged by the panel's identity alone,
read again for every answer:

- the user manager, asked over its Varlink socket, names this very process
  (PID and pidfd identity) the main process of `hyperlab-quickshell.service`,
  loaded from `/etc/systemd/user/` with no drop-in and no reload pending, and
  running `/usr/bin/qs -c hyperlab` in the process's own cgroup;
- the unit file, the program, every file of `/etc/xdg/quickshell/hyperlab`
  and every file the process runs code from belong to root, and nobody else
  may write them or a directory above them;
- no `LD_`, `QT_`, `QML`, `QS_` or `XDG_CONFIG_` variable (apart from the
  unit's `QS_DISABLE_FILE_WATCHER=1`), no `~/.config/quickshell/hyperlab` and
  no Quickshell `manifest.conf` choose what it loads.

Anything missing reads `Focus: Not verified` with the refusal
`panel-identity-unproven`. A console the panel opens keeps its own answer,
and no window reads Host because of its class or title; another program
showing the panel's class, and another Quickshell, read Unknown. One answer costs a few file reads and one call to the user
manager, about 6 ms on the development host, and no scan of other processes.
The panel shows no guest's picture; guest logs never enter it.

## Launcher

Results are grouped **Destinations**, **Machines**, **Applications**, **Commands**. An empty
query favours navigation and reviewed commands; machines appear once an
operator asks for them, so opening the palette never lists two hundred rows
before the three destinations.

Dispatch is per kind: a destination goes to `ShellSurfaces`, a machine
selects an identifier, and only a reviewed command identifier reaches the
action bridge. Aliases such as "workstation controls" resolve to the
destination they mean instead of producing duplicate rows. The query never
becomes executable text.

`SUPER + F1` opens the launcher as the **host key sheet**: every host
binding from `HostKeys.qml`, searchable, read-only; a row runs nothing. The
system panel's **All host shortcuts** row opens the same sheet on its
summoning output and closes the panel, without maintaining another list.

`SUPER + SHIFT + V` opens the launcher in **Send the host clipboard to**
mode ([ADR 0020](adr/0020-host-to-guest-clipboard.md)): only running
Machines, each with its host-resolved provenance, no destinations and no
commands, and no default target. Return sends once to the highlighted
Machine; Escape sends nothing. No row is highlighted until the operator
chooses one, the choice is that Machine and not its place in the list, and it
is sent to only while it still runs, as the shell last read it, on the network
its row showed when it was chosen. That reading can be about 30 seconds old.
The shell only names the Machine:
`MachineActions` asks the bridge's `clipboard` verb, which reads the host
clipboard and pipes it over the pinned SSH channel. The OSD shows *Sending…*
and then *Sent to* the Machine and its network, or that it failed, never the
text.

`SUPER + Print` keeps a **report of what looks wrong**, for a fault that is
gone by the time it is described: a colour that keeps changing, a rail that
says Host, then Unknown, then Host. `privatestack-screenshot report`:

1. photographs the screen, before anything of its own is on it;
2. reads the state of that moment: the open page
   (`qs -c hyperlab ipc call navigate current`), whose the focused window is
   as the rail says it (`qs -c hyperlab ipc call networks focus`), the last
   20 journal lines of `hyperlab-focus-accent.service`, and the commit of the
   checkout that `/etc/hyperlabctl/checkout` names;
3. only then asks one line, **What looks wrong?**, in the Rofi prompt that
   `CTRL + Print` uses. The prompt takes the focus, so read any later the
   focused window would be the prompt. An empty line is a report. Escape
   drops it, and so does a prompt that could not open: nothing is left
   behind, not even an empty directory.

Each report is one directory, named after its time, under
`${XDG_STATE_HOME:-~/.local/state}/hyperlab/reports/`, mode 0700, with two
files of mode 0600 (an `XDG_STATE_HOME` that is not an absolute path is
ignored, as that rule asks):

- `screen.png`, the photograph;
- `report.json`: `time`, `line`, `page` (`workspace`, `form`, `transient`,
  as `navigate current` names them), `revision`, `focus` (`kind`,
  `identity`, `machine`, `state`, `reason`, `refusal`) and
  `colour_service`, the journal lines without the host's name.

Whatever could not be read is the word `unknown` in its place: a session
without the shell, or with one that does not answer within two seconds,
still saves the photograph, the line and the rest. A program that does not
stop when its two seconds are over is killed a second later, and an answer
far longer than the read it should be is cut before it is looked at, so it
is `unknown` too: neither can cost a report whose line is already typed.
`revision` is the commit
the checkout is at, which is what the tools that run from it execute; files
that an apply copies, the shell's among them, are as new as the last apply.

`networks focus` answers with the six fields above and nothing else: the
kind is `host`, `machine` or `unknown`, the state and the reason are the
resolver's reviewed words. The window's title, application, id and process
are not in it, and the helper keeps only fields it knows, each in its fixed
shape, so a title cannot reach `report.json` through an answer that grew.
The photograph shows what the screen showed, titles included: that is what
it is for, and it is why a report is never copied to the clipboard and
never sent anywhere. It stays in that directory until the operator removes
it.

At most 200 reports are kept. With 200 there, the key says so, photographs
nothing and deletes nothing: which ones to remove is the operator's choice.
Once a report is in place the OSD says *Report saved*.

Host applications come from a **reviewed catalogue**: `APPLICATIONS` in
`privatestack-shell-actions` lists desktop entry ids (today `foot` and
`nemo`, both already bound to host keys). The bridge's `applications`
answer lists the ones installed by a package, as regular root-owned files
the session cannot change, with their name and icon; once a query is typed
the launcher shows them under **Applications**. Choosing one sends only its
id; the bridge checks it against the catalogue again and runs `gio launch`
on the desktop entry's path in a user scope of its own
(`hyperlab-app-<id>-<token>.scope`), outside the shell's control group: the
application stays in that scope, or, for a D-Bus activatable entry or one
already running, wherever the session bus or the running instance placed
it. The output of what `gio` starts goes to
`~/.local/state/hyperlab/application-<id>.log`
([ADR 0075](adr/0075-shell-launches-in-their-own-scopes.md)). Adding an
application is a reviewed edit of that list. Rofi stays on `SUPER + D` as a
transitional launcher for anything outside the catalogue, with no Sfere
route.

## Documentation captures

Every surface can be reached and captured without a pointer, input
simulation, a started Machine or the bridges
([ADR 0072](adr/0072-navigation-ipc-for-captures.md)).

**Navigation IPC.** The `navigate` target of `ShellIpc.qml` opens any
section of the navigation model by a fixed route id:

| Route | Surface |
| --- | --- |
| `sfere`, `machines`, `workbench`, `devices` | the destination |
| `create` | the Create form inside Machines |
| `controls-session`, `controls-audio`, `controls-appearance` | Control Center sections |
| `controls-networks`, `controls-nitro` | the switchable pages, `unavailable` while switched off |
| `diagnostics-overview`, `diagnostics-isolation`, `diagnostics-inventory`, `diagnostics-session` | Diagnostics sections |
| `launcher`, `clipboard`, `keys` | the palette, the clipboard chooser, the host key sheet |
| `panel` | the system panel |
| `desktop` | the idle desktop: the workspace and transients closed |

```sh
qs -c hyperlab ipc call navigate routes            # every route id
qs -c hyperlab ipc call navigate open controls-audio
qs -c hyperlab ipc call navigate machine dev-desk  # select a Machine by name
qs -c hyperlab ipc call navigate openOn panel HDMI-A-1
qs -c hyperlab ipc call navigate current           # where the shell is, as JSON
```

`open` answers the route id once the coordinator shows it, `unavailable`
for a switched-off page, `busy` for Machines while a creation in flight
keeps the Create form up, and `refused` for anything else. `machine`
answers `selected NAME` only for a Machine of the current inventory, so a
Machine named like a refusal cannot pass for one, and `busy` under an
in-flight form. `openOn` opens the launcher modes or the panel on a named
live output. `busy` and a refusal change nothing. `current` reports the
open workspace route (`create` for the form), whether the Create form is
up at all, even behind another destination, the open transient and its
output, the selected Machine and the rail; the Machines view reports the
form to the coordinator as `createFormOpen`. GPU ownership has no page of
its own: it is
`diagnostics-isolation` and the Sfere view. The target is navigation only.
It calls the coordinator's open, close and select functions and nothing
else, never asks the compositor for a raise or a slot, and withdraws an
armed confirmation the same way a click on a destination does. `create`
shows the form and creates nothing; `machines` hides the form again unless
a creation is in flight. `documentation_capture_contract.py` checks the
coverage of the navigation model, the calls each route can reach, every
production receiver of the signals and property changes they cause (in
any shell file, the root included) and every route at runtime.

**Live captures.** `tools/docs/capture-shell DIR` lists the routes, switches
to the highest empty compositor slot, shows the rail and takes one `grim`
capture of the focused output per route (`shell-<route>.png`; with
`--machine NAME` also the selected Machine), skipping switched-off pages.
Before every capture it reads the compositor again and stops if the slot
or the focused output is no longer the one it chose. It refuses to start
while the Create form is up, because the walk would discard its draft,
and stops on a `busy` answer. At the end, on failure too, it puts back the
open view, the selected Machine, the open transient on its own output,
the rail and the slot. The shell has no
do-not-disturb of its own and the script leaves the notification daemon
alone, so every capture is checked by eye before it is published. Hyprland
blocks capture while the session is locked; `grim` is given 20 seconds.

**Demo renders.** `tools/docs/capture-shell --demo DIR` needs no session:
`tools/docs/render_demo.py` runs the offscreen production-QML harness of
`tests/host_quickshell_runtime_contract.py` with the fixture state file
`tests/fixtures/documentation-demo.json` (five Machines, one per domain, two
running, a GPU owner and a disposable one) and fixture answers for every
bridge, and reaches each surface through the real `navigate` routes. It
writes `demo-<route>`, `demo-machine-<name>` and `demo-bar-<focus>` (host,
each domain, Unknown) at 1920x1080 and, with the same layout at twice the
pixel density, at 3840x2160, over the Isolation Ring wallpaper. The lock
surface is `hyprlock` or `swaylock`, not shell QML, so it has no demo
render. The boot claim shown beside the GPU owner is the owner's domain at
its configured level in `gpu_trust_levels`, as a handoff records it
([`gpu-handoff-policy.md`](gpu-handoff-policy.md)), and the scene checks the
two together. DIR must be new or empty, a real directory with no symlink
in its last component (trailing slashes included) and outside the
repository; a directory that cannot be listed is refused.

## Design system

`Tokens.qml` owns geometry, type and motion. `Theme.qml` owns colour. No file
between them invents a margin, a radius or a hue.

- **Spacing** 4 / 8 / 12 / 16 / 20 / 24 / 32 / 48.
- **Radius** card 6, control 8, window 10, surface 12.
- **Type** Adwaita Sans for names, navigation and prose; JetBrains Mono for
  identifiers, values and shortcuts. 12 / 13 / 14 / 16 / 18 / 20 / 24.
  Nothing essential renders below 13. Every label except the bar's workspace
  message is a whole number of pixels high: a text of one line stands in the
  middle of its height, and a text that may wrap has lines 1.3 times the
  font's own.
- **Motion** hover 100, workspace 140, entry 160, exit 120, expand 180 ms,
  OutCubic. Reduced motion is a real host setting read from
  `~/.config/hyperlab/reduced-motion`, and every duration collapses to zero
  when it is on. There is no animation that implies progress. The only
  ambient loop is the Sfere seal's atmosphere (its turning rings, dust and
  light rays), which never carries state: the **Ambient motion** row of the
  System panel writes `~/.config/hyperlab/ambient-motion` (`1` on, `0`
  off), and the shell reads it back like reduced motion. An absent file
  means on; `0` or `false` off, `1` or `true` on; any other content, or a
  file that cannot be read, off.
- **Motion of the compositor** the host's Hyprland configuration uses the
  same lengths and the same curve, written as a bezier: windows, panels and
  everything not named here 160 ms (`global`), a closing window or panel 120
  (`windowsOut`, `layersOut`, `fadeOut`), a workspace slide 140
  (`workspaces`). Without them Hyprland's built-in 800 ms applied. Four
  leaves are off, because each blends one colour into another around a
  window: `border`, `borderangle`, `fadeShadow` and, where Hyprland has it,
  `fadeGlow`. The border therefore takes the colour of the newly focused
  window's network in one frame. Hyprland does not follow the
  reduced-motion setting yet.
  `tests/host_trust_colour_animation_contract.py` runs the configuration and
  compares its lengths with `Tokens.qml`.
- **Breakpoints** are capacities, not monitor models: ≥1600 full, 1100–1599
  compact navigation, 760–1099 one region at a time, <760 single column.

Activation lives in three primitives — `ShellControl`, `PanelRow` and
`ShellCard`. Each takes keyboard focus, activates on Return or Space, refuses
activation while disabled or busy, carries an accessible name and explains
why it is unavailable. A raw pointer handler anywhere else is a named
exception in the interactive-controls contract.

### Colour

Three systems meet in `Theme.qml` and stay separate.

| System | Where it may appear |
| --- | --- |
| Appearance | every surface, boundary, fill and text tone |
| Provenance | labelled provenance markers, Machine spheres, provenance group headers, the explicit trust diagram |
| Status | operational warning and error, as text and shape |

Provenance colours are fixed identity, immutable across every appearance, and
published by the theme registry as `dom_*`:

| Identity | Colour | Role |
| --- | --- | --- |
| HOST | `#8b949e` | control plane, above the ladder, never a rung |
| CLEAN | `#72f2a5` | rung 3 |
| DEV | `#5b8cff` | rung 2 |
| SERVICES | `#35e4dd` | outside the GPU handoff entirely |
| DIRTY | `#ff9d45` | rung 1 |
| LAB | `#b184ff` | rung 0 |

Selection, focus, ordinary controls, successful operations and generic
readouts stay neutral. Focus is one shared neutral ring everywhere, because
focus is not a security claim. An identity outside the reviewed set, or an
incomplete colour table, resolves to neutral text — never to a borrowed
colour.

### Identity

One geometry family: geometry B, the operator's 2026-11-01 choice
([ADR 0056](adr/0056-product-symbol-geometry-b.md)). Two filled annulus
segments have straight vertical cuts and gaps at top and bottom around a
closed ring and filled core. `IsolationGlyph.qml` uses an outer radius of
0.46 times its size, draws the arcs between 0.685 R and R outside |x| <
0.41 R, the ring at 0.555 R with a 0.057 R stroke (minimum 1 px), and the
core at 0.413 R. Below 33 units it omits the ring and enlarges the core to
0.435 R, including the 18-unit rail and 24-unit idle desktop.

The existing `size`, `stroke`, `core` and `strokeScale` properties remain:
`strokeScale` scales the arc thickness inward and the ring stroke while
keeping the outer radius and cuts fixed. `tools/wallpaper/render_isolation_ring.py`
renders the full form as engraved relief at wallpaper scale from the same
constants, checked by `tests/product_symbol_geometry_contract.py`.
"Custosphera" is the wordmark and "by Doppiari" the byline; neither is a trust
claim. There is no second logo. Software verification does not close physical
Nitro acceptance under both compositors or Predator replay.

### Icons

One drawing means one thing: Lock, Suspend, Reboot, Log out and Power off each
have their own glyph, the same one wherever the action appears, and the power
sign is left for power off, start and the state "off".

### Machines

The bar's focus item uses the Machine sphere defined by ADR 0064. In the
Machines workspace, still spheres represent networks and a neutral sphere
identifies the host. Machine cards use small marks. [ADR 0064](adr/0064-spheres-are-machines.md),
[ADR 0071](adr/0071-machines-network-band.md)

`MachineSphere.qml` draws a Machine wherever a Machine sphere is used. Its inputs are `domain`, `state`,
`disposable`, `gpuOwner`, `size`, `machineName` and `isHost`, with the
shell's `theme` and `tokens`. The ADR's operator decision fixes the table
below; how the component reads it (the outline tone, the libvirt words, the
reserved HOST grey) is the ADR's proposed part:

| State | Drawing |
| --- | --- |
| running | lit sphere in the domain colour |
| shut off, `shutoff` | dark but filled sphere in its own darkened hue, always brighter than the ground, only its rim lit in the domain colour |
| starting, stopping, `in shutdown` | dark sphere with an arc on its ring, clockwise for starting, counter-clockwise for stopping, moving only while the transition is reported and still under reduced motion |
| paused, suspended, `pmsuspended` | dimmed sphere with two cuts through its top |
| disposable | dashed ring around the sphere, with any state |
| owns the GPU | a chip docked on the ring at the right, with any state |
| external, unclassified, any other word | solid neutral outline in the appearance text tone, no fill |
| domain `host` without `isHost`, `isHost` with another domain, or a domain not in lower case (`Host`, `Dev`) | the same neutral outline, word `unclassified`: the HOST grey sphere is the host's own |

The sphere is lit from the upper left with a small highlight and draws
nothing beyond its own edge, from 12 to 256 pixels. Domain, light and the
pause cuts hold at every size; the disposable dashes and the GPU token are
promised only from 32 pixels, so a surface drawing a smaller sphere writes
`disposable` and `GPU` beside it. Its accessible name reads
`dev-01, dev, running`, extended with `disposable` and `owns the GPU`;
`domainWord` is the word a surface writes beside it: the domain, `external`
for an external domain, `unclassified` when no identity resolved. A Machine
in a state outside the table (`crashed`, `unknown`) is drawn as the outline
with its domain still in the accessible name; a surface writes the state
word beside it, because the outline alone reads as external. The
component reads nothing from the host and has no pointer handler: it changes
only when its caller reports a state the bridge, GPU ownership or inventory
confirmed. The arcs and ring of the product symbol still carry no claim; its
core in the host bar does (below).

### Network spheres

A network is a glass sphere with an energy core: the sphere of the Sfere
seal. `NetworkSphere.qml` draws one; the seal uses it for every network and
for the host's core. Its inputs:

| Property | Meaning |
| --- | --- |
| `colour` | the network's palette colour, required; the component names no colour |
| `character` | the core's texture: 0 host (silver), 1 calm (clean), 2 swirling (dev), 3 banded (services), 4 flickering (dirty), 5 lattice (lab) |
| `lit` | 0..1, how much runs inside; anything else reads as 0 or 1 |
| `selected` | a brighter rim |
| `lightDirection` | where the light comes from, x right and y up; upper left by default |
| `time` | the caller's clock in seconds; the component runs no timer |
| `turn` | a fixed turn of the engraving, so neighbours differ |
| `forceStill` | draw the still form |
| `textureScale` | 0.5 renders the shader into a half-size layer; any other value is full size |

The item is a square about 2.4 sphere radii wide, so the halo fits. It draws
a glass rim with fresnel and iridescence, engraved latitude and longitude, a
specular highlight toward the light, a soft halo that fades to nothing at
the item's edge, and the core: bright and moving with `time` when lit,
desaturated, dim and still when dark. A dark sphere ignores `time`
altogether, core and engraving, so a parent can pass one clock to every
sphere.

`textureScale` 0.5 is a hook for crowded views, not a default. Measured on
Mesa llvmpipe (6 lit spheres of 144 pixels, `time` advanced at 30 per
second for 60 s): 10.4 s of CPU at full size, 15.2 s with the half-size
layer, because Qt rendered two frames for every change once a layer was
enabled (3637 frames instead of 1820; the same with a `ShaderEffectSource`
and with either render loop). Measure on the GPU before a view uses it.

Where Qt renders through RHI the sphere runs `shaders/sphere.frag.qsb` in a
`ShaderEffect`. The shader source is `shaders/sphere.frag`, Vulkan-style GLSL
440 with one std140 uniform block: `qt_Matrix`, `qt_Opacity`, `time`, `lit`,
`character`, `turn`, `selected`, `radiusShare`, `pixelRadius` (for the
antialiased edge, since GLSL 100 es has no derivatives), `colour` and
`light`. The engraving's turn is not called `rotation`: a `ShaderEffect`
property of that name would be `Item.rotation` and turn the whole item.
Every tint derives from `colour`; the only other colour constants are white
light, a grey glass floor (`GLASS_FLOOR`, so a dark colour still reads as
glass), the luminance weights of the dark core (`LUMINANCE`) and the
iridescence phase; the contract refuses any other constant `vec3`.

`tools/build-shaders.sh` compiles every shader and records
`shaders/SHADERS.sha256` ([ADR 0068](adr/0068-compiled-shell-shaders.md));
the role installs the `.qsb` and the host compiles nothing. After editing a
shader:

```bash
tools/build-shaders.sh            # needs qsb from qt6-shadertools
tools/build-shaders.sh --check    # the manifest part of verify.sh level 0j
```

`--check` rebuilds with whatever `qsb` it finds (`HYPERLAB_QSB`, then
`PATH`, then `HYPERLAB_QT_BINDIR`, by default `/usr/lib/qt6/bin`) and
requires the committed bytes. With a `qsb` other than the recorded one it
says which made them (`byte-identical with qsb X (recorded with qsb Y)`), or
refuses and asks for `tools/build-shaders.sh` to be run with that `qsb` and
the result committed. Only without any `qsb` does it skip the rebuild, and
it says so.

The sphere draws its still form, `SphereStill.qml`, under the software
backend, when the effect reports an error (a missing or broken `.qsb`), for
a character outside the six and when `forceStill` is set; `stillReason`
says which (`software`, `shader-error`, `unknown-character`, `forced`).
The still form is QtQuick Shapes and gradients: halo, glass body, engraving,
rim, a lit or dark core in the colour, the highlight, and the character as a
small fixed pattern (a heart, one ring, a swirl, three bands, five sparks, a
lattice), so the network stays recognisable with no motion. A character
outside the six draws a dark core with no pattern. The shell's runtime
contracts render with the software backend, so their captures show the
still form.

`tests/network_sphere_contract.py` checks the manifest and its refusals,
the components' sources (no colour literal, constructor or name, no timer or
animation, the reviewed uniform block, `time` read once behind the lit
gate), a software sheet of the six characters lit and dark at 48, 96 and 192
pixels, and, where Xvfb is installed, the same sheet through OpenGL on Mesa
llvmpipe with the shader, the fallbacks and the lit gate. `--sheet` and
`--rhi-sheet` write the sheets. That Xvfb never chooses its own display: the
contract names one from :99 that has no lock file and no entry in
`/tmp/.X11-unix`, and starts the server with `-nolisten unix`, so it only
has an abstract socket and cannot take or unlink the session's `X0`
([`xvfb-took-the-session-display.md`](../problems/xvfb-took-the-session-display.md)).
A stand-in Xvfb checks those arguments everywhere. Where Xvfb and `bwrap`
are installed, a sandbox with a stand-in Xwayland on :0 checks the real
server. `verify.sh` level 0j runs the whole contract and prints its
verdicts, so the log says whether the rebuild, the private display sandbox
and the RHI render ran or why they were skipped. The nested lab host installs
`qsb` but not Xvfb, so there the RHI part reports its skip
([`rhi-render-offscreen-was-software.md`](../problems/rhi-render-offscreen-was-software.md)).
The shader's look on the Nitro's GPU is a hardware check.

### Bar core

In the host bar, and only there, the core of the product symbol follows
focus (ADR 0064). `ShellState.focusedMachine` derives the identity from
`focusedProvenance` and uses the Machine inventory for the state the sphere
draws. The bar combines that answer with domain palette availability to
present one of three answers:

| Answer | When | Core | Focus item |
| --- | --- | --- | --- |
| host | the resolver named the empty desktop, or a window whose processes it read and which reaches no Machine, on evidence less than a second old; both host-native | filled, HOST grey | host sphere, `Focus: Host` |
| machine | the resolver named one reviewed guest identity from the host-owned VM spec of a registered viewer | filled, the domain colour | the Machine's sphere, `Focus: dev-01 · Dev` |
| unknown | a window the resolver cannot read through (no PID, X11, a process it cannot read, an unattributed transport), loading, resolving, unresolved, unavailable, a stale focus source, an inventory that names the Machine in another domain, or an incomplete domain palette | hollow outline in the text tone | neutral outline, `Focus: Not verified` |

The segment uses the same palette identity as the glyph core. Its border
uses the tone at 50% opacity and its wash at 10%. For focus not verified
both use the neutral text tone. Keyboard focus retains the control's focus
ring. The accessible name gives the full sentence, for example
`Focus: dev-01 on network Dev`, even when the visible name elides.

The mapping is the one the window borders use: the resolver
(`tools/surface_provenance.py`) answers for the focused PID, app id and
window id, verified against the per-user viewer registry and the reviewed
spec; the title, clipboard and guest-agent data never enter. Every focus
snapshot resets the segment to `Focus: Not verified` until the resolver
answers again, except that a Host window reported again keeps `Focus: Host`
until its evidence is one second old. That includes re-validation of the same
window on the adapter's 30-second heartbeat (counted from the last focus
snapshot, never postponed by events the Hyprland watcher ignores) and Sway
window events such as title changes. The duration of the hollow core and the change in segment width
depend on resolver latency. A Machine never stays on the window that
replaced it. Every state takes one line (a rail narrower than 1280 pixels
may put the answer under its key): a pending request and an unresolved
answer both read `Focus: Not verified`, and the accessible description says
which.

Inventory confirms the Machine's state. If the inventory is stale or the
Machine is unlisted, the proven network stays visible, the sphere becomes
a neutral outline and `state not confirmed` follows the network on the
same line (under it on a rail narrower than 1280 pixels). A reported state
outside the sphere's vocabulary, such as `crashed`, appears there instead. Inventory updates alone can clear or change it. If the inventory
places the Machine in another domain, the bar shows `Focus: Not verified`.
A missing `dom_*` palette key gives the same presentation for both Machine
and host focus. Restoring the complete palette restores the current answer;
this presentation check leaves the resolver's answer intact in Diagnostics.

The segment updates immediately. A new core colour fades in from transparent
over `motionExpand`, never through another hue. Revalidating the same colour
restores it immediately. Reduced motion makes every core change instant.
`IsolationGlyph.qml` accepts a `core` colour and `coreHollow`;
`IdentityMark.qml` forwards both, with the primary text tone and a filled
core as defaults for every other surface. The idle desktop, wallpapers and
lock surface keep the grey core. A fullscreen guest covers the bar
([open record](../problems/bar-core-hidden-under-fullscreen-guest.md)).
`tests/bar_core_focus_contract.py` checks five fixture states (host
terminal, dev viewer, dirty viewer, unmapped window, stale source) under
Sway and Hyprland through the real adapter, shell state, resolver and bar,
on captured pixels, plus `crashed` and `unknown` inventory states with a
neutral sphere, a visible state word and the retained domain core. A
31-character services Machine exercises crashed, unlisted and stale inventory;
the contract reads the domain label's actual truncation and painted bounds.
It checks for foreground text pixels inside the Machine name in each capture
and requires short fixture names to fit in full.
Every case also renders at 800, 1280 and 1920 pixels and checks the focus
item, clock, identity, workspaces, GPU, system readouts and settings for
containment and overlap, and that the focus item keeps one line from 1280
pixels up (at 800 the answer may go under its key, or the state under the
answer). The clock
leaves the centre when half of it would overlap the wider side. After every
source goes stale, the fixture refreshes only focus and provenance for Host,
the 31-character Machine and a refused viewer.
Software-verified; Nitro acceptance under both
compositors stays open.

## The status stream: what woke it

The shell's trust source is `hyperlabctl watch --field trust`, one JSON line
per wake-up. Every line keeps the pill payload of `hyperlabctl waybar` and
adds three keys, for every field (`summary`, `trust`, `ram`, `gpu`, `vms`):

- `wake`: `start` for the first line, `heartbeat` when `virsh event`
  timed out with no event, `event` when it returned one.
- `events`: what that same `virsh event --all` call printed, in order;
  empty on `start` and `heartbeat`. Each entry is
  `{"kind", "domain", "event", "detail"}`. `kind` is `started`, `stopped`
  (shut off, including destroyed: libvirt's detail, such as `Destroyed`
  or `Shutdown`, stays in `detail`), `rebooted`, `other` or `unknown`.
  `domain` is the name the libvirt line delimits, as data; it is null for
  `unknown` and for `other` events whose free text cannot delimit a name.
  A line that matches no virsh format is `unknown`, with no guessed kind
  or domain.
- `gpu_transaction`: `facts`, a list of `lent`
  (`{"fact", "domain", "devices"}`) and `returned`
  (`{"fact", "domain", "detail", "drivers"}`), and `refused`.
  A start lends the GPU only when the read after its event finds that
  domain holding the passthrough functions; a stop returns it only when
  the read before its event found that domain holding them, and `drivers`
  are the host drivers read after it. `refused` is `{"state": "none"}`,
  `{"state": "recorded", "domain", "at", "reason"}` with the line the qemu
  hook printed when it refused a start on the trust ladder, or
  `{"state": "unknown", "message"}` when that record cannot be trusted.

Real lines from `tools/hyperlabctl/tests/test_watch_events.py`, trimmed to
the added keys:

```json
{"wake": "event", "events": [{"kind": "rebooted", "domain": "win11clean-valley", "event": "reboot", "detail": null}], "gpu_transaction": {"facts": [], "refused": {"state": "none"}}}
{"wake": "heartbeat", "events": [], "gpu_transaction": {"facts": [], "refused": {"state": "none"}}}
```

No fact is inferred from two reads that differ: a heartbeat whose read
finds a new GPU owner still carries no event and no fact. The stream stays
blocking: a refused start wakes nothing by itself, and its record is read
at the next wake-up. Events that occur while a line is being built, between
two `virsh event` calls, are not reported; the next read still shows their
effect, without an event. The current QML reads only the pill keys and the
trust projection; the new keys are there for the seal's lifecycle motion.

## Security boundaries

These do not change for any visual reason.

- Host modifier `SUPER`; managed guest modifier `ALT`; Looking Glass escape
  `KEY_RIGHTCTRL`. `F11`, `Ctrl+F` and `Ctrl+Alt+F11` are never guest
  fullscreen routes.
- Shared QML never executes `hyprctl`, `swaymsg`, `virsh`, `sudo`, `pkexec`,
  an arbitrary shell, hardware or sysfs controls, or hypervisor internals.
- No command is concatenated from presentation data. Two shapes cross the
  host action boundary: a fixed identifier resolved to an immutable argument
  vector the bridge owns, and one reviewed parameterised operation
  (`workspace-select`) whose only argument is an integer slot validated on
  both sides.
- `ShellState` is the only file that reads host runtime data. `ShellSurfaces`
  owns where the product is, never what the host is.
- The lock screen shows no Machine name, guest content or provenance.
  The candidate uses the sleeping Guardian with a static graphite ground.
  Hyprlock draws a fixed-size symbol. Swaylock uses a dedicated fitted
  background and falls back to solid graphite if the asset is missing.
  Both authenticate through the existing locker.
- Native confirmation is an interaction safeguard. A same-session caller can
  reach the user action bridge without it, so the reviewed backend remains
  the privilege boundary.

## GTK recovery readbacks

The recovery GPU page, Networks detail and Create inspector read ranks from
`status.trust.ladder`, published by the same `TrustProvider` as
`hyperlabctl trust`: `gpu_trust_levels` in `group_vars/all/networks.yml`.
An unavailable or invalid ladder produces Unknown/unavailable. Services is
outside the ladder; the owner marker follows a reported GPU handoff profile,
never a network-derived class. Networks uses measured grid rows so CSS
minimums and taller content cannot overlap adjacent segments.

The four capture-session repairs are software-verified by
`machine_capability_transport_contract.py`, `recovery_gpu_ladder_contract.py`,
`recovery_network_layout_contract.py` and `system_panel_key_sheet_contract.py`
in `tests/`. The bridge check uses real isolated Quickshell processes with
inert executables. The recovery checks use actual GTK widgets on a private
Broadway display, provided by `gtk4-broadwayd` from GTK 4, with GTK
introspection. Both display sockets stay in a temporary runtime directory;
no browser, TCP listener or physical session is needed. The allocation
entrypoint runs with Xvfb absent from PATH. These checks do not prove the
installed Nitro bridge cause or its compositor's focus and placement.

`gpu_ladder_parity_contract.py` evaluates the native ladder properties and
compares them and both Python claim validators with the configured CLI
ladder. These native consumers retain literal ranks; their runtime-source
migration is deferred in [ADR 0055](adr/0055-recovery-readback-verification.md).
A changed configuration therefore requires updating those literals and
passing parity verification before deployment.

## Related documents

- [`desktop.md`](desktop.md) — the compositor sessions and their bindings.
- [`theme-system.md`](theme-system.md) — the theme registry and provenance.
- [`wallpaper-art-direction.md`](wallpaper-art-direction.md) — the identity
  asset family.
- [`keybinding-security.md`](keybinding-security.md) — the input ownership
  boundary.

The recovery Machines surface reads the same registry-backed `machine
inventory` alongside `vm list` and `compose list`. It uses registry names for
grouping and count splits; stale product metadata never adopts a domain.
Only a registry Machine can receive a domain colour, and only with a unique
spec and matching observed managed provenance and interfaces; unknown networks
never fall back to DEV, and a domain outside the registry stays external even
with a matching (for example generated) spec. Unclassified rows use the
proposed outline. Their word is **external** for a domain outside the registry
and **unclassified** for a registry Machine whose identity does not resolve.
The Networks page counts attachment, not identity: each segment counts every
domain with an interface on its network and lists them in its detail, outlined
when they lack that segment's identity.
**Shut down** on an external domain is existing recovery behaviour, resolved
as `vm.stop` and kept unchanged; whether it is intended there awaits the
operator's decision. The native read-only group does not offer it. See
[the defect analysis](../problems/external-machines-hidden-and-coloured.md).
