# ADR 0041 - Seamless guest applications

Status: accepted for Linux Machines (option A, the operator's decision of
2026-12-25); option B, for Windows Machines, stays proposed. Built so far:
the filter (`tools/guest_app_filter.py`), checked against a fake compositor,
and the host's answer for the windows of a registered filter, checked on
fixtures. Nothing starts or registers a filter yet. HyperLab does not provide
Qubes OS security properties, and seamless applications would not either.

## Context

Today a Machine is a whole desktop: Looking Glass for VFIO Machines, the
SPICE console for the others. Seamless applications would put one guest
application's window on the host desktop, beside host windows and other
Machines' windows. Three rules decide the shape:

- the host names every surface: a guest window must carry its Machine's
  provenance from the host's own knowledge, never from what the guest says;
- data crosses only through an explicit host action: a seamless window must
  not bring a clipboard, drag and drop or file transfer of its own;
- whatever parses the guest's stream on the host is new attack surface on
  the control plane.

## Options

**A. Waypipe over the pinned SSH channel, behind a host filter (chosen for
Linux Machines).** Waypipe carries the Wayland protocol of a guest's
applications to the host, over the SSH channel HyperLab already trusts. Its
host side runs in a cage, and a small filter between it and the compositor,
in a cage of its own, decides what a guest's window may ask for.

**B. RDP RemoteApp for Windows Machines (proposed).** FreeRDP's RAIL mode
shows single Windows applications; the same rules apply: clipboard, drives
and devices off, the client confined and mapped by PID.

**C. Stay with whole desktops.** No new parser on the host; the Machine is
always one window with one frame. This was the recommendation until
2026-12-25, for as long as ADR 0037 and ADR 0039 were not settled.

## Decision

A, now, for Linux Machines. On 2026-12-25 the operator asked for the
application windows without waiting: the terminal, the file manager and the
browser of a Machine first, other applications later. B only if Windows
Machines need it, by a decision of its own. The whole desktop stays
available for every Machine.

### What it costs to go first

The earlier recommendation waited for two records. Both are accepted, and
neither is finished:

- [ADR 0037](0037-qemu-process-confinement.md), QEMU confinement: the
  AppArmor profile and the per-Machine identities are built, the identities
  are behind a switch that is off, and neither is proved in the lab host or
  on hardware.
- [ADR 0039](0039-host-frame-around-fullscreen-guests.md), the host frame:
  built, with its acceptance on the Nitro open and several of its
  amendments still proposed.

Going first has a plain price: **one more reader of guest data in the
operator's session.** Today the viewers read a guest's picture there. With
this decision Waypipe and the filter also read a protocol stream that the
guest writes, and the compositor handles the requests and pictures the
filter lets through. Both programs run in cages, which limit what a flaw
reaches and do not remove the risk. A guest that took over the filter would
still hold the compositor's socket, and could ask it for what the allowlist
refuses, the host clipboard included. A flaw in the compositor is reached
inside the operator's session, which controls every Machine. ADR 0037 would
not help here even when finished, since it confines QEMU and not these
programs. Until ADR 0039 is accepted on hardware, the frame around a
fullscreen application window rests on software checks only.

### The shape

- **One filter per Machine.** The filter is the compositor's only client for
  that Machine's application windows, and it never serves a second Machine.
- **An allowlist.** The filter offers the guest only the Wayland interfaces
  on a reviewed list. One that is not on the list, a new one included, is
  not offered. The compositor's clipboard, primary selection, shortcut
  inhibitor, activation and idle inhibitor are not on it.
- **The clipboard stays inside the Machine.** The filter answers the
  clipboard requests itself, so text copied in one window can be pasted in
  another window of the same Machine. It never hands them to the compositor:
  not to the host, not to another Machine. Text that crosses keeps its own
  explicit actions: [ADR 0020](0020-host-to-guest-clipboard.md) into a
  Machine, [ADR 0032](0032-guest-clipboard-out.md), proposed, out of one.
  A send of ADR 0020 does not reach these windows yet: the filter has no
  entrance for it.
- **No drag and drop**, in either direction and between windows of one
  Machine too.
- **No graphics device.** Waypipe runs with `--no-gpu`, and its cage holds no
  device of the host's graphics card.
- **Waypipe in a cage.** The host side of Waypipe runs in `bwrap` with every
  namespace unshared. Only two sockets reach inside: the one towards the SSH
  channel and the one towards the filter. It never sees the compositor's
  socket.
- **The filter in a cage of its own.** It reads what the guest writes and
  holds the compositor's socket, so it is confined too: every namespace
  unshared, and only the compositor's socket and the one towards Waypipe
  inside. It has no home, no session bus, no network and nothing else of the
  runtime directory. What the trial recorded covers Waypipe's cage only, so
  this one is still to be tried.
- **Origin from the filter's PID.** The compositor sees the filter as the
  process that owns the window. The host registers that PID for the Machine
  when it starts the filter, and the focused-surface resolver answers from
  that registration, as it does for the registered viewers. It is the PID of
  the filter itself, not of the program that builds its cage. Python runs many
  programs, so the resolver also wants the filter's exact command line, with
  the checkout's own script and the Machine's own socket,
  `$XDG_RUNTIME_DIR/custosphera-apps/<Machine>/wayland-0`. A filter that still
  runs on a Python replaced by an update no longer passes, and its windows
  read Unknown until that Machine's applications are closed and opened again.
  The title, the
  application name and the icon come from the guest and prove nothing.

## Measured on 2026-12-25

A trial by hand on the Nitro, with a prototype of the filter that is not part
of the repository. It supports the shape above; it is no hardware acceptance
of a feature, because there is no feature yet.

- Waypipe 0.11.2 on the host and 0.11.3 in the `dev` Machine, over the pinned
  SSH channel, opened kitty, Thunar and Firefox as windows on the host. It
  worked with `--no-gpu`: the client had no graphics device.
- The client ran in `bwrap --unshare-all` with only two sockets.
- A security-context socket is not enough. On one, Hyprland still offered the
  guest these interfaces:

  | Interface | What it would give a guest's window |
  | --- | --- |
  | `wl_data_device_manager` | the clipboard, and drag and drop |
  | `zwp_primary_selection_device_manager_v1` | the primary selection |
  | `zwp_keyboard_shortcuts_inhibit_manager_v1` | a way to switch host shortcuts off |
  | `xdg_activation_v1` | requests to activate a window |
  | `zwp_idle_inhibit_manager_v1` | requests to hold off idle |

- Waypipe has no option that drops them (`waypipe --help`).
- Hiding `wl_data_device_manager` breaks GTK 3. Thunar and Firefox opened
  without a seat (`GDK_IS_SEAT (seat)' failed`), so without a keyboard. This
  is why the filter answers the clipboard itself instead of hiding it.
- With the filter between Waypipe and the compositor, passing an allowlist
  and answering the clipboard inside one Machine, both problems were gone.
- The window's PID is then the filter's, one process per Machine.

## Before it ships

Each later slice proves its part by a test before a Machine's application
opens this way:

- an interface outside the allowlist is neither offered nor bound;
- the clipboard, the primary selection and drag and drop reach neither the
  host nor another Machine, also after a reconnection;
- Waypipe's cage holds its two sockets and nothing else of the operator's
  session;
- the filter does not run outside its cage, and that cage holds its two
  sockets and nothing else: the test fails when a home, a runtime directory
  or a bus is added to it, or when the confinement is removed;
- a window names its Machine from the registered PID, whatever title or
  application name the guest chose, and a filter that nobody registered
  reads Unknown.

Track catalogue discovery, launch readiness, Host-labelled origin and
clipboard/file controls in the [owner acceptance rows](../roadmap.md#seamless-applications-and-explicit-crossings).
Verify transfer refusals for every advertised seamless or console backend,
including clipboard, primary selection, drag-and-drop and redirected storage.
Backends other than A remain research until reviewed and proven for that path.
