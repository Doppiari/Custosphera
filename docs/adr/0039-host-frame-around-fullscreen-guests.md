# ADR 0039 - The host frame around a fullscreen guest window

Status: accepted (2026-10-05, option A) and built in the host shell
(`FullscreenFrame.qml`); its acceptance on Nitro is open.

## Context

Roadmap milestone 11 asks that every focused surface be named by the host,
fullscreen guests included, and that the host frame stay visible around a
Looking Glass window at all times. The resolver already names a surface the
same way whether it is fullscreen or not: it answers for the focused PID and
window. What disappears is the presentation: the host shows provenance as
the focused window's border colour and in the top rail, and a fullscreen
window covers the rail and has no border. A guest that is fullscreen can
therefore draw anything, including a fake host desktop, with nothing
host-drawn on screen to contradict it.

## Options

**A. A host-drawn ring on the overlay layer (recommended).** While the
focused surface is a guest and is fullscreen, the host shell draws a thin
ring in that guest's provenance colour around the output, on the
compositor's overlay layer, above every window, with an empty input region
so it takes no clicks. It is drawn by the host from the resolver's answer,
never by the guest, and it disappears with the fullscreen state or the
focus. It covers a few pixels of the guest's edge.

**B. No true fullscreen for guest windows.** The host fullscreen key
maximizes a guest window instead, keeping its border and the rail. Simpler,
and the frame is the usual one, but games and video lose true fullscreen
and the rail's height.

**C. Leave it.** Rejected: the roadmap asks for the frame at all times.

## Recommendation

A, with the ring's width a design token, so the frame holds in fullscreen
without changing how fullscreen behaves. The ring must be checked on Nitro
over a fullscreen Looking Glass window and over a fullscreen SPICE console.

## Implementation

The compositor adapter adds `fullscreen` to its focus snapshot: Hyprland's
`activewindow` mode 2 (`FSMODE_FULLSCREEN`; 1 is maximized, which keeps the
border and the rail) or a Sway `fullscreen_mode` of 1 or 2, and a
`fullscreen>>` event refreshes it. `ShellState.fullscreenFrame` makes the
ring visible whenever the focused window is fullscreen and the host has not
resolved it as its own: in the resolved guest's provenance colour, and in
the warning colour while it is resolving, unresolved or unavailable (fail
closed). `FullscreenFrame.qml` draws it on the overlay layer of the focused
window's output, ignoring other surfaces' exclusive zones, with no input
region; its width is the design token `fullscreenRing` (4 px).
`tests/host_quickshell_runtime_contract.py` (scenario `fullscreen-frame`)
and `tests/host_hyprland_adapter_contract.py` cover it.

## Acceptance

`tools/acceptance/12-fullscreen-ring.sh` on Nitro, with the shell that
carries `FullscreenFrame.qml` installed: the ring in dev-01's colour around
a fullscreen Looking Glass window, clicks at its edges reaching the guest,
no ring around a fullscreen plain terminal, then the warning ring around it
while an unproven ssh runs in it (see the amendments below: until
2026-11-25 this step asked for no ring, until 2026-12-06 for the warning
ring around the plain terminal), and the ring around dev-01's fullscreen
SPICE console. `tests/acceptance_scripts_contract.py` holds the
script to those steps in that order.

## Amendment: an unregistered window is not the host (2026-11-25)

The implementation above let the resolver name any unregistered process
`HOST` (`unregistered-host-process`), and the ring skipped every window the
host had resolved as its own. A host process does not establish what its
window shows: a plain terminal can hold an ssh session to any Machine, and
virt-manager, spicy or an application nobody anticipated can show any guest.
No list of application ids can decide it. Such a window, fullscreen, drew no
ring at all.

The resolver now answers `unverified-window` (reason `unregistered-window`,
or `window-without-pid` when the compositor gives no PID) for every actual
window without a verified registration: no identity, no wallpaper or RGB.
In the `focus-trust` keyboard mode such a window, and a managed-looking
window whose PID nobody registered, gives the keyboard back the operator's
saved colours, the restore `off` uses, instead of holding the previous
window's trust colour.
Only the empty snapshot, with no PID, app id or window id, is the host
desktop. `ShellState.fullscreenFrame` draws the ring around every fullscreen
window: in the guest's colour only for a resolved guest from
`host-owned-vm-spec`, and in the warning colour for anything else, a plain
terminal included. There is no host exception left, since nothing that
can be fullscreen is the empty desktop. The shell also refuses a `HOST`
answer for a snapshot that names a process or a window.

Software-verified by the `provenance` and `fullscreen-frame` scenarios of
`tests/host_quickshell_runtime_contract.py`, fed with real resolver answers,
by `tests/surface_provenance_contract.py`, and for the keyboard by
`tests/focus_provenance_accent_contract.py`. The Nitro observation of a
fullscreen host terminal without a ring accepted the old rule and does not
accept this one: group 12 now asks for the warning ring around a fullscreen
plain terminal, and must be run again on Nitro and replayed on Predator.

## Amendment: a window that reaches a Machine takes its network (2026-11-30)

Operator rule of 2026-11-25: the host knows every open window and marks it
with the colour of the network it gives access to; SSH and any software
that reaches a VM take that VM's network, however the window was opened.
The amendment above made every unregistered window unverified; this one
lets such a window be named, but only from passive evidence the host
reads itself, never from a name, a title, an app id or a command it runs.

For a focused PID with no registration, the resolver inspects the window's
process in `/proc` (same user only) before it answers `unverified-window`:

- Transports are recognised by the real executable (`/proc/PID/exe`):
  `/usr/bin/ssh`, `/usr/bin/virsh`, `/usr/bin/virt-viewer`,
  `/usr/bin/remote-viewer`, `/usr/local/bin/looking-glass-client`. A
  process called `ssh` with another executable is no transport. The
  window process and every process below it must be readable and the
  operator's own; one that is not (another user, `sudo`) could be any
  transport and refuses the window.
- A terminal transport belongs to the window only when all of this holds:
  the window process is Foot (`/usr/bin/foot`); it holds exactly one
  pseudo-terminal master, the one whose slave is the controlling terminal
  of its one session (the kernel names it in the master's fdinfo,
  `tty-index`), so it draws one surface; the transport runs in that
  terminal's foreground process group with its standard streams on that
  terminal. A background job or a status query with redirected I/O shows
  nothing in the window. A same-session background query with all three
  streams redirected is excluded, so it cannot veto a proven foreground
  session; unreadable siblings and ambiguous attribution still refuse.
  A terminal server or a second master makes the surface ambiguous. A viewer the terminal started maps its own
  surface and is not looked at for the terminal.
- SSH: the client must hold exactly one established TCP connection. Its
  peer must be the `ansible_host` of exactly one Machine's runtime
  inventory (`$XDG_RUNTIME_DIR/<name>.ini`, private to the operator), lie in
  that Machine's network subnet, and appear in the neighbour table on that
  network's bridge with the Machine's MAC. Neither arguments nor SSH
  configuration are read, so an alias resolves and a ProxyCommand,
  ProxyJump, ControlMaster client or active forward does not.
- Viewers (`virt-viewer`, `remote-viewer`) are bound by their live display
  connection, never by the Machine they were asked for: the arguments give
  at most a candidate that must agree. The running domains come from
  libvirt's root-owned PID records (`/run/libvirt/qemu/<name>.pid`), and
  only when no one but root may rename entries anywhere on the record's
  path: every directory from `/` down is root-owned and not writable by
  group or others (or sticky). A root-owned record in a directory the QEMU
  user owns proves nothing, since a compromised QEMU could rename another
  domain's record into place and rewrite its own arguments to match. The
  process a record names must still be the QEMU started for that domain
  (`-name guest=<name>`), and its SPICE endpoint is the one libvirt passed
  it. The viewer's connection is read from the kernel: for a Unix display,
  the peer of a socket the viewer holds is bound at that domain's SPICE
  path (sock_diag, as `ss -x` reads it); for a loopback display, the
  viewer's established connection reaches that domain's SPICE port and its
  accepted end is owned by that QEMU's user. In both cases the accepted
  socket itself must be in that QEMU's descriptor table: a path, a port or
  the shared QEMU user cannot tell the domain from a replacement server.
  Descriptors that cannot be read refuse. A viewer still waiting for its
  Machine, or whose connection closed while it runs, reads Unknown; so do
  displays of two Machines in one viewer.
- With libvirt's own layout this evidence is not available to the
  operator: `/run/libvirt/qemu` belongs to the QEMU user and every QEMU's
  descriptors belong to it too (checked on the development host on
  2026-11-30). An unregistered viewer and an unregistered Looking Glass
  client therefore read Unknown (`domain-record-unsafe`) on such a host;
  the registered `hyperlabctl open` path is unchanged and keeps colouring
  them. No permission or privilege is changed to make detection work.
- Looking Glass: the client holds the shared-memory device, and exactly one
  running domain was started with that device as its memory backend
  (`mem-path` in its QEMU arguments, from the same records). The QEMU's own
  mappings belong to another user and cannot be read. A SPICE connection
  the client holds must reach that same domain.
- `virsh console` reads Unknown: its console stream travels inside the
  libvirt daemon's own socket, and nothing the host can read without
  privilege says which domain it is attached to, or whether it is.
- Every policy input that can grant an identity (Machine specifications,
  the network and Looking Glass files, the runtime inventory, the domain
  records) is read through a descriptor opened without following links,
  checked on that descriptor and re-checked after the read; YAML with a
  duplicated key is refused, and the reported spec digest is of the bytes
  read.

A proven window answers `surface_class: detected-guest`, reason
`detected-transport-resolved`, the transport in `surface_kind` (`ssh`,
`spice-console`, `looking-glass`) and that Machine's network. Sessions to
several Machines read the least trusted network, in the canonical order
clean, dev, services, dirty, lab. Anything unproven keeps the unverified
answer, with only a diagnostic `transport_refusal`: an unmatched or
ambiguous destination, an unconnected session or display, a multiplexer
client (`tmux`, `screen`), a process the host cannot inspect, an ambiguous
surface. None of them reads HOST.

The shell and the accent service re-ask about the unchanged focused window
every 2 s while it reaches a Machine and every 3 s while nobody registered
it, keeping the shown answer until the fresh one arrives; a registered
surface and the empty desktop are not polled. Measured end to end in
`tests/fixtures/surface_exit_latency.py` (run by the Quickshell runtime
contract): with focus unchanged and the shell's own refresh timer running
against the resolver's `stream` command, the bar dropped the identity
1.98 s after the SSH client exited, and the accent service issued its clear
2.00 s after; one resolution itself takes about 14 ms on the development
host. Registered transports keep their path and answers.

Software-verified by `tests/surface_provenance_contract.py` (fake `/proc`
trees, socket tables and domain records for every case above, and the live
kernel's socket table), the `provenance` scenario of
`tests/host_quickshell_runtime_contract.py` with the exit-latency fixture,
`tests/focus_provenance_accent_contract.py` and
`tests/surface_provenance_live_binding_contract.py`. It has not been seen on
Nitro: a plain Foot running `ssh` to srv-tz-01, then to sid, then `exit`.
Every other window nobody registered remains unverified.

### X11 surfaces and what an empty detection means (2026-12-01)

- An X11 client sets its own `_NET_WM_PID`, and that is the PID the
  compositor reports for an XWayland window; a Wayland client's PID comes
  from its connection. A window forwarded from a guest (`ssh -X`) could
  name the PID of a host Foot that runs a proven session, or of a
  registered viewer. The compositor adapter therefore adds `xwayland` to
  the focus snapshot: Hyprland's own `xwayland` field, or Sway's `shell`,
  and only `false` from Hyprland or `xdg_shell` from Sway clears it. The
  shell, the accent service and the resolver itself take a surface without
  the flag, or with a null one, as X11. For an X11 surface the resolver
  uses neither the registry nor detection: it answers Unknown with
  `transport_refusal: x11-pid-unverifiable` (reason
  `registered-process-not-verifiable` when the PID is registered).
- Detection has three outcomes: the proven Machines; a refusal when it
  cannot tell; `[]` when it found no transport it recognises in a window
  whose terminal sessions it fully accounts for. Cannot tell now also
  covers a window process that is gone (`window-process-gone`), a member of
  the window's terminal session outside its process tree, such as a job the
  shell disowned (`session-outside-window`; a pseudo-terminal is the
  controlling terminal of one session only, so the session id finds every
  process it controls, but not a process that only holds it: see the
  2026-12-08 amendment), the multiplexer clients
  `zellij` and `abduco` besides `tmux` and `screen`, and the relays
  `mosh-client`, `systemd-run` and `podman`, whose session runs or reaches
  its peer outside the window's tree (`relayed-session`).
- `[]` is not evidence that a window is the host's own. The table of
  recognised programs is a list, and a program it does not name can still
  reach a Machine. A rule that makes such windows HOST needs its own
  positive proof and may not read `[]` as one.
- Switching sessions inside one Foot (`exit` from a dev session, then
  `ssh` to a dirty Machine) can keep the earlier, more trusted colour until
  the next 2 s refresh. Re-asking on a foreground process group change
  would need an event the kernel does not send for `/proc` state, that is a
  faster poll than the bound above; it is left to a later change.

## Amendment: a host window reads Host (2026-12-06)

Operator rule of 2026-11-25: every host window that reaches no VM reads
Host, in grey, the product's own windows included. On the Nitro (main
`c893fda`, 2026-11-25) the Machines panel (`qs -c hyperlab`), the
reviewed-operation terminal asking for the become password, a plain Foot
and Firefox all answered `unverified-window`, and the bar read Unknown
while the operator typed the become password into the product's own
terminal. This amendment reverses the 2026-11-25 rule that an unregistered
window is never HOST, for a window the host can read through. The operator rule is accepted.

Evidence design status: Proposed, pending acceptance on the Nitro. The
operator accepted the rule above and, on 2026-12-07, live Host on
evidence at most one second old (2026-12-08 amendment below); the proof
described here is the design that carries that decision, not part of it.

The 2026-12-01 note above says an empty detection is not evidence of HOST
and that a rule making such windows HOST needs its own positive proof.
`prove_no_reach()` is that proof. Detection now returns `[]` only after it,
and `resolve()` answers `surface_class: host-native`, reason
`host-process-no-vm-access`, with the PID, for a Wayland surface nobody
registered that detection returned `[]` for. A managed-looking app id
without its registration stays `managed-surface-not-registered`.

The proof snapshots the window's process tree, terminal sessions and open
descriptors. It checks them again before returning Host, including the
focused process's start time. A replaced PID, a new descendant, a changed
descriptor list, a changed socket peer or state under the same inode,
or a process that disappears during the scan leaves the result Unknown.
The next complete scan can establish a new Host snapshot.

Even a descendant with a viewer or Foot executable must be readable. The
resolver can assign its channels to a separate window only when the
compositor reports exactly one distinct Wayland surface for its PID.
Hyprland's clients reply and Sway's tree reply are read over their local
IPC sockets, with the socket peer bound to the corresponding compositor
executable and operator UID. A process using the focused window's
terminal stays in the proof. A missing, ambiguous or changed binding
leaves the parent Unknown.

Every relevant channel must be accounted for. The explicit checks include:

- An address in any of the five reviewed domain subnets, or an IPv6
  link-local address that cannot be assigned to a bridge, is refused.
  Missing or duplicate network policy leaves no basis for accepting a
  peer outside those subnets. The resolver reads policy below the
  canonical configured checkout and still refuses redirected policy files.
- An unconnected datagram socket can send to a Machine without naming a
  remote address. It is refused, as are unresolved or unrecognised
  sockets. A connected UDP DNS exchange is allowed only with the
  reviewed loopback resolver's actual bound socket. Arbitrary loopback
  peers are refused, including services belonging to the operator or root.
- Unix socket membership alone establishes no peer. A connected channel
  must stay within the inspected tree or reach a reviewed endpoint. The
  scan checks the kernel's reciprocal peer inodes and recognises the
  compositor and other desktop services by the process holding the peer
  (the session bus broker; the pipewire binary for both the pipewire and
  the pulse socket, since Arch installs pipewire-pulse as a link to it).
  It also checks the UID of fixed system endpoints: root, or the account
  the service runs as on this host (`dbus` for the system bus on Arch).
  A process outside the tree joined to it only by an anonymous socket
  pair, such as the crash helper Firefox leaves to the init process, is
  read and checked like a process of the window: it must be the
  operator's and no transport. Its descendants, descriptors and sockets
  are included and checked again. A Looking Glass SPICE connection or
  open shared-memory device is refused.
- An anonymous pipe needs readable ends within the inspected processes
  and no observable external holder, other than a helper the window left
  behind (2026-12-17 cases below). Unreadable operator process
  descriptors leave the pipe unproven. Named FIFOs can acquire writers
  independently and are refused, except the end of an inhibitor lock that
  only writes (2026-12-17 cases below).
- The reviewed operation terminal's attach client is bound to the
  private runtime endpoint and running operation record. The process
  holding the peer runs the matching isolated Python invocation in its
  own user unit. Only the initial echo-disabled become prompt from a
  direct reviewed Ansible playbook qualifies. The runner clears that
  phase on any later output, and before forwarding any input byte that
  could submit or end the prompt (Enter, Ctrl-C, Ctrl-D, an escape
  sequence, any byte outside printable ASCII, backspace and delete);
  typing the password keeps it (2026-12-08 amendment). Verify Existing, which
  can relay guest work, never qualifies. Duplicate record fields refuse.
- The Machines shell's local libvirt queries are limited to exact
  status operations. The URI, command and arguments must match, including
  the guest agent's fixed `guest-ping` request. An open libvirt socket
  must lead to the system daemon's reviewed endpoint. The Looking Glass
  status bridge also runs SSH. Only the matching bridge and health
  process can clear the reviewed noninteractive readiness and health
  commands with no forwarding or client configuration. The health script
  is sent as a fixed argument so its digest can be checked. The SSH
  connection must match the Machine's reviewed inventory, and an
  established connection must match the current bridge neighbour.

`ShellState.validProvenance()` accepts a process-backed snapshot only
for the requested Wayland PID. The snapshot disables wallpaper and RGB.
Until the 2026-12-08 amendment, live focus remained Unknown, with the
warning ring in fullscreen and the operator's colours in focus-trust mode.
The empty desktop keeps its separate Host reason.

A socket or process can change after the final scan. Expiring Host
before a 2 s refresh still leaves the entire interval before the refresh
uncovered. Showing Host by application name or by the absence of a
recognised transport would also discard the channel proof. Live Host
requires immediate invalidation from an authoritative access transition
or an explicit operator decision to accept bounded freshness. No such
decision is recorded. Passive polling continues to discover guest
connections but its Host snapshots have no live presentation authority.
The scan does not authenticate content received over public services
or defend against code running as the host operator.

Acceptance group 12 asks for the warning ring in a fullscreen plain
terminal, then in the same terminal when an SSH ProxyCommand starts
without a verifiable connection. The offscreen runtime test requires the
bar, ring and focus accent to remain Unknown from the start of a new SSH
connection, before the next request and during a delayed answer. It
then verifies the Machine colour. The resolver fixtures cover an
accounted browser and refuse indeterminate datagrams. The observed
Firefox case and physical acceptance remain pending.
The 2026-12-08 amendment below replaces the Unknown-only presentation and
its checks with Host on evidence at most one second old.

## Amendment: Host on evidence at most one second old (2026-12-08)

Operator decision of 2026-12-07, answering the open question above: live
Host may rest on bounded freshness of at most one second, "as long as every
open window is recognised correctly; there must be a solid system behind
it". This rules out both alternatives the 2026-12-06 amendment left open:
waiting for an authoritative access-transition event (the host has none
for `/proc` and socket state) and keeping every process-backed window
Unknown. Accepted: the rule and the one-second bound. Proposed, pending
acceptance on the Nitro: the proof that carries them, the 2026-12-06 design
and the changes below, including every exception that lets a process the
operator cannot read stay unread.

- One named bound, `HOST_EVIDENCE_MAX_AGE = 1.0` seconds in
  `tools/surface_provenance.py`, mirrored by `hostEvidenceMaxAgeMs: 1000`
  in `ShellState.qml`; a contract keeps the two equal.
- The resolver answers `host-process-no-vm-access` only when the whole
  proof, its final revalidation of processes, descriptors, socket peers
  and states under the same inodes, namespace and operation bindings
  included, completes within the bound of its first read and of the
  request's arrival on the stream. A slower proof answers Unknown with the
  refusal `host-evidence-stale`.
- The shell starts an evidence clock for each request as it sends it. A
  Host window answer is shown only while the clock of the request that
  produced it runs (it runs out 50 ms early to absorb timer lateness).
  Two clocks alternate, so the shown answer keeps its own clock while the
  next request is out. When it runs out first, the window reads Unknown,
  `host-evidence-expired`, with the warning ring in fullscreen, until a
  fresh answer arrives; an answer that arrives after its own clock ran
  out is never shown as Host.
- A Host window is re-asked every 500 ms (`provenanceRefreshHostMs`, and
  `REFRESH_HOST_SECONDS` in the focus accent). An SSH started in it takes
  its network colour at the next resolution, normally within a second; a
  slow or held answer cannot extend Host past the bound. The offscreen
  fixture holds the answer after SSH starts for 1.2 s and requires the bar
  to leave Host and the ring to return about one second after the request
  that proved Host, before the held answer paints dev.
- A Host window carries no focus accent of its own and never moves
  wallpaper or RGB (`wallpaper_allowed` and `rgb_allowed` stay false), so
  nothing but the bar and the ring presents it (superseded for the
  keyboard by the 2026-12-15 amendment below). Painting the Host grey on
  window borders belongs to the follow-up unit that borders every window
  ([ADR 0077](0077-every-window-wears-its-network.md)).
- Every Unknown answer carries its reason in plain words. The resolver's
  refusals (`transport_refusal`) each have a sentence in
  `ShellState.provenanceRefusals`; an unlisted refusal fails validation,
  and a contract keeps the list equal to the codes the resolver raises.
  The unconnected UDP socket observed in Firefox has its own refusal,
  `datagram-destination-unproven`: "A datagram socket can send to any
  address, so its destinations cannot be proven". It stays refused until
  its destinations can be proven.

A read-only probe of the live Machines panel (`qs -c hyperlab`) on the
development host on 2026-12-08 found that the proof refused it on every
check, so Host would never have shown for the product's own window:

- the compositor adapter's two Hyprland event readers run as
  `python3 - <<heredoc` and kept the spent heredoc pipe as standard input,
  a pipe with no writer anywhere (`pipe-peer-unproven`). They now replace
  it with `/dev/null`;
- the operator's systemd user manager and its `(sd-pam)` helper are not
  dumpable, so the operator cannot read their descriptors, and the pipe
  check refused every window with an internal pipe because of them. They
  are now accepted as holding no window's pipe only when bound to the init
  scope of the operator's `user@` unit, with all four UIDs the operator's,
  the manager's exact argv and init as parent, and the helper's parent
  that manager. Any other unreadable operator process still refuses.
  This rules out an unreadable process that merely claims to be the
  manager (another argv, scope, parent or saved UID). The alternative it
  avoids is refusing every window with an internal pipe, which is every
  browser and the Machines panel;
- a process anywhere on the host that ends during the pipe scan, or a
  child of the window that starts or ends during the proof, spoiled that
  scan. The pipe scan now reads a fresh process table when a process has
  ended (three times at most), and `resolve()` repeats a proof refused
  for such a change (`process-tree-changed`, `socket-state-changed`,
  `descendant-not-inspectable`, `sockets-unreadable`) up to three times
  while the window process itself is unchanged, within the same
  evidence deadline. A replaced window process is never rescanned;
- the panel's short-lived status bridges spoiled scans in ways that did
  not say so: a pipe created or handed to a child between two descriptor
  reads looked one-sided (`pipe-peer-unproven`), a descriptor listing
  failed as its process ended (`descriptors-unreadable`), and an exited
  child, gone or a zombie not yet reaped, failed the executable read
  (`detection-failed`). A one-sided pipe or unreadable pipe flags now read
  the holders' descriptors and the process table again: if a holder's
  descriptors changed or a holder has a child the table did not have, the
  refusal is `process-tree-changed`; otherwise the pipe still refuses. A
  proof error while a descendant has ended is `process-tree-changed`, and
  `descriptors-unreadable` is rescanned. Each rescan is a complete proof,
  so none of this can turn a refusal into Host by itself.

A second probe on 2026-12-08, with the panel's two event-reader stdin
descriptors hidden from the proof as the new adapter closes them (the
installed adapter on the development host predates this change), read the
panel Host on 34-38 of 40 checks, 250 ms apart; every remaining refusal was
a scan spoiled by status-bridge churn three times in a row
(`process-tree-changed`, `descendant-not-inspectable`) or a one-sided pipe
not explained by a change. Six attempts instead of three gained one check
in 40, so the bound stays three. Plain Foot windows read Host in under
100 ms; a Foot running a busy command-line program read Host 18 of 20 times.
The Machines panel can therefore flicker to Unknown, with its reason, for
one refresh in about ten while its bridges run; hardware acceptance on
the Nitro records how often.

Two further cases, from the review of this amendment:

- A terminal held from outside the window. `setsid ssh dev` typed in a
  Foot leaves the shell's session and tree, reparented to init with no
  controlling terminal, but keeps its standard streams on the Foot's
  pseudo-terminal, so the Foot shows a Machine session that the session
  check cannot see. The Host proof now reads every other process for the
  slave of each master the window's processes hold, and refuses
  (`session-outside-window`) when one holds it; an operator process whose
  descriptors cannot be read refuses as it does for pipes. Only the
  terminals the window draws are checked: a window started from another
  terminal keeps that terminal on its standard streams, and refusing it
  would make every program launched from a shell Unknown.
- Typing the become password. The runner cleared the password phase on
  the first forwarded byte, so the operation terminal left Host at the
  first keystroke, the defect the operator observed. Printable ASCII,
  backspace and delete cannot submit or end the prompt and keep the
  phase; any other byte clears it before it reaches the terminal.

Cost: the focused Host window is read twice a second by the shell and by
the focus accent. A terminal window also reads every process's
descriptor list for its pseudo-terminal: the development host measured up
to 400 ms for a busy Foot, inside the bound (what that takes of the shell:
the cases of 2026-12-16 below). The development host measured about 70 ms for Firefox,
so a focused browser costs a noticeable share of one core while it keeps
focus. Hardware acceptance on the Nitro records it. The cases of 2026-12-17
below bring the Foot to about 53 ms.

## Amendment: a Host window turns the keyboard Host grey (2026-12-15)

Operator report from the Nitro, focus-trust mode: on an empty workspace the
keyboard is Host grey, on the workspace with a plain Foot it went back to the
colours it held before focus-trust took over. The 2026-12-08 amendment chose
that restore; the operator calls it a defect and decided the rule. Accepted:
a focused window whose fresh answer is `host-process-no-vm-access` sets the
keyboard to the Host colour of the trust map, as the empty desktop does;
when the window gains VM access the keyboard takes the network colour at the
next resolution, within the one-second bound; a window that reads Unknown
keeps the restore and is never set to Host grey.

A keyboard colour stays until something writes another, unlike the bar,
whose answer runs out on a clock of its own. The design that carries the rule,
proposed pending acceptance on the Nitro with the rest of the proof:

- The focus accent ages an answer from the instant it asked and treats it
  as Host for `HOST_EVIDENCE_MAX_AGE`, one second, a contract keeping the
  value equal to the resolver's. An older answer, or one whose trust,
  metadata or PID disagree, restores the operator's colours; the age is
  checked again just before the write.
- The next question is due 0.5 s after the previous question, not after its
  answer, and the resolver gets the instant the shown proof expires as its
  `evidence_deadline`. A slow host therefore reads Unknown, with the
  operator's colours, instead of stretching the grey.
- Grey shown for a Host window is never held. Where another colour would be
  held (no answer, a registered process that fails verification), the
  operator's colours return.
- The broker writes before checking the result. A missing reply therefore
  voids the last confirmed colour. The service keeps the expiry of a
  possible Host grey and can try again after 0.3 s while the proof lasts.
  Once it expires, further failures wait 2 s between attempts. Other
  colours normally wait 60 s.

`rgb_allowed` stays false in the resolver's answer: it grants a lasting
presentation to consumers that do not keep asking, such as the trust
presentation coordinator. The alternative, setting it true, would have let
them plan Host from a proof that lasts one second. A Host window never moves
the wallpaper; its border turns Host grey under the same one-second bound
since [ADR 0077](0077-every-window-wears-its-network.md).

Limits: a service that is stopped or blocked, or a broker that keeps
failing, leaves the last colour on the keyboard. The keyboard is an
additional signal; the bar and the ring expire without it. A proof spoiled
three times in a row by short-lived processes, which the Machines panel
showed in about one check in ten, still reads Unknown until the next check.

Two findings from a read-only probe of the live session on the Nitro on
2026-12-15, both changed here and proposed like the rest of the proof:

- No Foot could read Host. `xdg-document-portal` keeps `fusermount3`
  running for the whole session to hold its one FUSE mount. It is
  set-user-ID root, so the operator cannot read its descriptors, and both
  whole-host scans (pipes and terminal holders) refuse an operator process
  they cannot read. It may now stay unread, like the user manager, when
  bound by kernel facts: real UID the operator's and the others root, no
  controlling terminal, the exact argv for `/run/user/UID/doc`, and as
  parent a process of the operator's whose executable is
  `/usr/lib/xdg-document-portal` and whose own parent is the user manager,
  both in the portal's unit. Its descriptors came from that daemon, which
  the scans do read. This rules out any other unreadable process, another
  FUSE helper included; the alternative it avoids is that no terminal
  reads Host in a session that uses the document portal. The scans do not
  defend against code running as the operator, as before.
- A spoiled scan cost 3 s of Unknown. The refusals that only say a process
  started or ended during the scan (`process-tree-changed`,
  `socket-state-changed`, `sockets-unreadable`, `descriptors-unreadable`,
  and `host-processes-unsettled` below) are asked again after 500 ms by the
  shell and the focus accent. The window reads Unknown meanwhile.
  `descendant-not-inspectable` can last (`sudo` in a terminal) and keeps
  the 3 s.

Three cases from the review of this amendment:

- A session still connecting. The question after an SSH client starts may
  find it connecting, or not yet in the terminal's foreground, and the
  answer (`ssh-peer-unproven`, `unattributable-session`) left the next one
  to the 3 s period: measured, the bar and the keyboard showed the network
  3.0 s after the connection. A surface that was Host now keeps the Host pace
  for these two refusals until ten seconds after its last Host answer
  (`CONNECTING_SECONDS`, `provenanceConnectingMs`), which covers a connection
  answered by the third TCP retry. The same window reported again, as a new
  title does, keeps that time; another surface ends it. The limit rules out
  asking twice a second for ever about an SSH through a proxy, which never
  proves its peer. The window reads Unknown meanwhile, never Host.
- A reason that claimed too much. An unrelated process that could not be
  read, or others that kept ending during the scan, refused as a holder of
  the terminal or the other end of a pipe, which nobody had found. They are
  now `other-process-unreadable` and `host-processes-unsettled`, and
  `pipe-peer-unproven` says only that the other end cannot be proven.
- An inner terminal held by a separate window. The 2026-12-08 scan left out
  the processes of a separate window started below this one, which account
  for their own channels. A program in the Foot that opens a terminal of its
  own (`script`) draws it on the Foot, and a process connected to a Machine
  below such a window, holding that inner terminal, left the Foot reading
  Host. The scan now reads those processes too. A separate window that only
  inherited the inner terminal on its streams can write there, so it makes
  the outer window Unknown as well; accepting it would have needed a proof
  that it never writes.

After all of these, a Foot running a busy command-line program read Host
on 78 of 80 checks on the Nitro; before, on none of 20. The Machines
panel, probed with the standard input the new adapter no longer holds left
out, read Host on 38 of 40. These are probes of the resolver on live
processes, not acceptance.

Cases from the next review (2026-12-16), changed here and proposed like the
rest of the proof:

- A window that voids its own answers. Every report of the focused window
  makes the focus accent drop what it was doing, and a new title is such a
  report, so a guest that keeps changing the title over SSH kept the last
  grey on the keyboard for as long as it went on. The grey now expires by the
  age of its proof in a step bound to no report: giving the operator's colours
  back is right whatever has focus. It goes 50 ms early, and before a
  resolution that, going by the last one, would end too late. While the
  changes last, the keyboard shows the operator's colours, the bar reads
  Unknown and a fullscreen window has the warning ring. Dropping a report
  that only changes the title was the alternative; it trusts the window to
  have stayed the same, and a guest can change the application name too.
  Limit: one resolution that suddenly takes longer than the last can stretch
  the second by that difference.
- A refresh counted from the answer. The shell asked again 500 ms after the
  last answer, while the evidence ages from the request, so two answers of
  more than about 225 ms left a gap in which an unchanged Host window read
  Unknown and, in fullscreen, flashed the ring. The next request now leaves
  500 ms after the last one, as in the focus accent, and never sooner than
  100 ms after its answer, which keeps a slow host from being asked without
  a pause. Limit: answers slower than about 0.4 s still leave gaps. The
  descriptor and process-table reads of the whole-host scans no longer build
  a path object for each entry, which took about a fifth off one resolution
  of a busy Foot on the development host.
- A holder of another account. The whole-host scans skipped a process they
  could not read when none of its UIDs was the operator's.
  `su -c 'setsid -f ssh dev'` typed in a Foot leaves such an ssh outside the
  window's tree with its streams on the Foot's terminal, the setsid case
  again. The kernel shows every account's controlling terminal, slice, start
  and parent. A process whose controlling terminal the window draws now
  refuses as `session-outside-window`. An unreadable one refuses as
  `other-process-unreadable` unless it cannot come from the window: it runs
  outside the operator's slice, started before the window's process, or has
  a parent that could not have adopted an orphan of the window. Only init,
  the user manager and the window's ancestors could; any other parent started
  it, and is judged in its own turn. Refusing on slice and start alone was
  simpler and is ruled out: every window opened before a program ran as root
  below another terminal, or below a Machine operation, would read Unknown
  while it runs, the Machines panel included. A set-user-ID program that still
  carries the operator's UID is an unreadable operator process and refuses as
  before, wherever it was started. Limit: a program of the
  operator's that hands the window's terminal to another account and then
  closes its own copy; the proof does not defend against code running as the
  operator. A root daemon started from any terminal and left behind makes
  every window opened before it Unknown while it lives.
- A hypervisor in the window. A QEMU the operator starts by hand can draw its
  guest in a window of its own with nothing open but a compositor socket, and
  passed the proof: a guest drawing a fake host desktop, the case this ADR
  exists for. A process of the window that holds `/dev/kvm` or one of the
  kernel's KVM objects, or whose executable is a `qemu-system-*`, now refuses
  as `hypervisor-running`. Limit: another emulator that runs without KVM is an
  ordinary program to the host.

Cases from the next review (2026-12-17), changed here and proposed like the
rest of the proof:

- The empty desktop's grey on a window. The expiry above covered a grey that a
  Host window had left. The empty desktop leaves the same grey with no proof
  that ages, so a window taking its place and voiding every answer kept it for
  as long as it went on. That grey now ages from the first report of a window
  over it. Later reports, of the same window or of another, do not start the
  second again. It ends with the first answer that is presented, so a
  registered process that fails verification still holds the desktop's grey,
  as any colour; no answer at all does not count. A service restarted over
  colours it left cannot tell which they were and treats them as this grey.
  Limit: another window's network colour is still held while the focused
  window voids its answers.
- A Host window reported again. The shell dropped the Host answer at every
  report of the focused window, the 30 s heartbeat and each new title
  included, and a fullscreen terminal flashed the warning ring until the
  resolver answered. A report of the same surface (PID, application name,
  window and X11 flag) now keeps the answer on screen until the clock of the
  request that produced it runs out, as a refresh does, while the new question
  is out. The clock is not started again, so constant reports cannot keep
  Host past the second. Any other answer is still dropped at each report.
- A socket pair also held outside. A Unix connection with both ends inside
  the inspected processes was accepted without asking who else holds an end,
  which the pipe scan does ask. A process outside the window that kept a copy
  could write into it. The pipe scan now looks for both ends of each such
  connection, named or not, and refuses as `unix-peer-unproven`. Treating the
  holder as a companion was the alternative; a companion accounts for its
  own channels, and nothing the fixture or the live windows showed needs it.
- A guest's serial line opened in the window. A QEMU the operator starts
  elsewhere can serve a serial line on a pseudo-terminal (`-serial pty`), and
  a program in a Foot that opens it shows the guest. A terminal whose master
  is outside the window is not refused in general, because every program
  started from another terminal has one. It now refuses as
  `hypervisor-running` when the holder of the master is a hypervisor by the
  rule above. Limits: a program that is not a hypervisor and relays a guest
  onto a pseudo-terminal of its own (`socat`) is not found this way. The
  terminals of system libvirt's Machines belong to another account, so the
  operator cannot open them without privilege.

Cases from the live browsers (Nitro, 2026-12-17), changed here and proposed
like the rest of the proof:

- A helper left behind that only holds the window's pipes. Chrome wraps its
  standard output and error in two pipes, and the two crash handlers it
  leaves to init keep the write ends. A socket pair happened to join them to
  Chrome, so they were already inspected as companions; a helper with nothing
  but the pipes refused the browser and the terminal it was opened from
  (`pipe-peer-unproven`). Such a holder now joins the inspected set together
  with its descendants, and the window reads Host only if that whole set
  passes the proof: the operator's account, no transport, no hypervisor, every
  pipe and socket of its own accounted for, which may lead to a further
  helper. Two kernel facts decide that the window may have left it: init or
  the operator's user manager adopted it, and it did not start before the
  window's process. Any other holder still refuses. The program's name is not
  one of those facts: another program's crash handler has the same one.
  The set stops at 64 processes and four steps from one helper to the next
  (`COMPANION_LIMIT`, `COMPANION_ROUNDS`), and refuses beyond. A fixture with
  that many, each with channels of its own, on a host with 300 other
  processes took about 0.18 s on the development host.
- The terminal answers for the browser it opened. The scan leaves out the
  processes of a separate window only for a viewer or a Foot with a
  Wayland surface of its own, outside the terminal's session. Chrome opened
  from a Foot is neither: it runs in the Foot's session, and what it prints is
  drawn there. A connection of Chrome's to a Machine could be shown in the
  terminal, so the Foot reads Host only if Chrome does. A browser opened
  from the launcher is in no terminal's tree.
- logind's inhibitor lock. This is what refused the live Chrome first: to
  save its state before a shutdown it holds `/run/systemd/inhibit/N.ref`, a
  named FIFO, and every named FIFO refused because another writer could bring
  content in. The window only has the end that writes. It is accepted on four
  facts the kernel gives: that place, root as the owner, no access for anyone
  else, and a descriptor opened for writing only. Nothing can reach the window
  through it, and only root can read the other end, as with the system
  services already accepted. A lock open for reading, or a FIFO that is the
  operator's or stands anywhere else, refuses as before. Leaving it refused
  was the alternative; every program that delays a shutdown would then read
  Unknown, and so would the terminal it was started from.
- What still refuses, on purpose. Chrome makes socket pairs inside its
  sandbox, a network namespace whose Unix sockets the host's table does not
  list, so nothing names their peers (`socket-unaccounted`). For part of the
  time it also held a connected UDP socket, which can still send to any other
  address (`network-peer-unproven`). Firefox has no process
  outside holding its pipe: its crash helper, already inspected, writes to a
  pipe that nobody reads (`pipe-peer-unproven`), and behind that stands the
  unconnected UDP socket (`datagram-destination-unproven`). Both browsers, and
  a terminal either was opened from, therefore still read Unknown. Accepting
  the sandbox's sockets because every socket in that namespace is the window's
  is open: it would replace the peer the kernel names with an inference.

A steady answer and what it costs (Nitro, 2026-12-17), changed here and
proposed like the rest of the proof. On the Nitro a focused Foot that the
resolver reads Host flashed between Host grey and the operator's colours,
border and keyboard, often within a second:

- The window voided its own proofs. Its title changed about once a second,
  which Hyprland reports twice, and the focus accent dropped the running
  answer at each report. With answers of 240 to 407 ms the shown proof ran out
  first. A report of the same surface (PID, application name, window, X11 flag)
  now leaves the answer and its clock alone, as the shell already does, and
  brings the next question forward, no sooner than half a second after the
  last one. This is the alternative ruled out on 2026-12-16 because it
  trusts the window to have stayed the same. It does not need that trust: the
  age of the proof still bounds the grey, an application name still makes
  another surface, and a Host window is asked again within half a second
  whatever its title does. The price: a session that starts just after a
  question waits for the rest of that half second, where a new title used to
  start the question at once. The second still holds.
- A proof that had run out bounded the next one. A refresh had to finish
  before the shown proof expired, also when that had happened already: the new
  proof was refused as stale and the window read Unknown for three more
  seconds. An expired proof now bounds nothing, and a proof that came too late
  after a Host answer is asked for again at the Host pace for ten seconds.
- A spoiled scan took the keyboard's grey. The border already kept a standing
  proof when a process started or ended during the next scan. The keyboard now
  does the same, for what is left of that proof's second.
- The cost. One proof listed the descriptors of every process five times and
  read the executable of every process again for each connection to a desktop
  service. It now makes two looks (`HostLook`). In a look each process is
  listed once and every check reads that listing; the second look starts with
  nothing of the first and makes every check again, so a change between the
  two still refuses. Nothing a look learnt outlives its answer. What is kept
  is the parse of the policy files, by their exact bytes, which every answer
  reads again, and that of addresses and socket names, by their text. Threads
  of the kernel itself are told by the flag the kernel sets on them and are
  not read further: nobody can read them, and each used to be accounted for
  by its slice and start several times.
- A process that ends during a look. It may have passed on what it held, to
  one it started or to one that was read already, so the look reads the
  process table and every process again, three times at most, as before.
  Reading only the processes that are new or changed was tried and ruled out:
  nothing the kernel says of a process shows that it was handed a channel, so
  the window read Host until the next answer. It also gained nothing. On the
  development host, with up to 150 short programs started a second, 15 of
  4000 answers did not settle this way and 11 with the shortcut in the first
  look only; before the shared listings it was 16 of 1200. Such an answer leaves the standing proof
  and is asked for again after 0.1 s.
- A program of the window that ends during a look, together with one
  elsewhere, spoils the scan like any other and is not a failed detection,
  which would have cost the grey for three seconds.

For the same kind of Foot, on the development host with about 330 processes,
one answer went from about 230 ms of processor time to about 53 ms. Without
the shared listings it would be about 102 ms, and with the kernel's threads
read about 98 ms; the kept policy parse and the kept address parses save
about 5 ms each. What is left is the two complete listings themselves, so a
busier host costs more.

Software-verified by `tests/focus_provenance_accent_contract.py`,
`tests/surface_provenance_contract.py`,
`tests/host_quickshell_runtime_contract.py` and, with the real resolver and
the service loop, by `tests/fixtures/surface_exit_latency.py` and
`tests/fixtures/steady_host_grey.py`, which keeps a focused window that
renames itself unchanged for a minute among 300 other processes.

## Amendment: the platform's own panel reads Host (2026-12-18)

Observed on the Nitro on 2026-12-17: the panel, the main process of
`hyperlab-quickshell.service` (`org.quickshell`), read Unknown, with the light
border and without the grey keyboard. The refusal was `pipe-peer-unproven` in
one run and `process-tree-changed` in another. The panel starts short programs
all the time, keeps a connection to libvirt and is the parent of the consoles
it opens. The proof that a window's processes reach no Machine cannot hold
steadily for it, and should not: the panel is the program that manages the
Machines. The operator rule of 2026-11-25 makes the shell's own windows Host.
Proposed, pending acceptance on the Nitro with the rest of the proof: what
Host means for the panel and the identity below.

What Host means here: the host draws this window. It does not mean that the
window reaches no Machine. Text that comes from a guest stays marked inside
it: the diagnostics pane never shows a guest log and says that guest logs are
untrusted content, and the stream row says that its frames are read from the
guest's sender. No page of the panel shows a guest's picture: the installed
QML, checked on this amendment's commit, draws no image or screen copy of a
guest. A page that ever does needs a frame of its own in that guest's colour
around the picture.

The identity. A window whose process runs the panel program (its executable
is `/usr/bin/quickshell`) is decided by `prove_shell_panel()` alone, never by
the process proof. It reads Host, reason `host-shell-panel`, when all of this
holds, read again for every answer:

- The operator's user manager, asked over its Varlink socket
  (`io.systemd.Unit.List`, which only reads), names this process the main
  process of `hyperlab-quickshell.service`: its PID, and the pidfd identity
  that no later process with the same PID shares. The answering process is
  bound by the kernel's socket credentials to the panel's parent, and that
  parent to the user manager by the facts the pipe scan already uses (init
  scope of `user@UID.service`, argv, init as its parent).
- The unit is loaded from `/etc/systemd/user/hyperlab-quickshell.service`
  with no drop-in, no source path, not transient and with nothing waiting for
  a reload (a drop-in written since the last reload counts too); it runs
  exactly `/usr/bin/qs -c hyperlab`; its cgroup is the process's cgroup, below
  the operator's `user@` unit.
- The process runs `/usr/bin/quickshell` with those arguments, all four UIDs
  the operator's, no tracer, the resolver's mount and user namespaces, root
  `/`.
- The unit file, the program and the link that names it, every file and
  directory of `/etc/xdg/quickshell/hyperlab`, and every file the process
  runs code from (each executable mapping of `/proc/PID/maps`, bound by
  inode to the file at its path now) belong to root and nobody else may
  write them, nor any directory above them. A link inside the QML refuses;
  a mapping deleted since it was made refuses.
- No variable of the panel's environment chooses what it loads: none starting
  with `LD_`, `QT_`, `QML`, `QS_` (except the unit's own
  `QS_DISABLE_FILE_WATCHER=1`) or `XDG_CONFIG_`, and `HOME` is the operator's
  home, where Quickshell would find `~/.config/quickshell/hyperlab` or a
  `manifest.conf` first: neither may exist.
- The process is the same one at the end (start time and pidfd identity), and
  all of it finished within the one-second bound and the caller's deadline
  (`host-evidence-stale` otherwise).

Anything missing reads Unknown, refusal `panel-identity-unproven`: "This window
runs the panel program, but not as the panel the host installed". The answer
has the same shape and limits as any Host window's: the bar, the ring, the
border and the keyboard show it under the same one-second clock, it is asked
again every 500 ms, and it moves no wallpaper or RGB.

A console the panel opens has a PID of its own and keeps its own answer: a
managed SSH terminal, a SPICE viewer and a Looking Glass client opened by the
panel take their network as before. Only the panel's own windows are covered.
No window reads Host because of its class or title. The panel's class,
`org.quickshell`, only takes Host away, as the managed app ids do: another
program that shows it reads Unknown (`panel-identity-unproven`) even when its
processes reach nothing, and keeps a network only when the process proof
finds one. A second Quickshell, with another configuration or the panel's
own, reads Unknown.

Alternatives ruled out. Teaching the process proof every bridge and console of
the panel, as on 2026-12-08: the panel read Host on 34 to 38 of 40 checks, and
every program the panel gains would be a new exception. Host by the panel's
class or title: any window can claim them. Falling back to the process proof
when the identity fails: a changed installation of the panel (a user drop-in,
a library from the home directory) would then read Host whenever its programs
happen to be quiet.

Limits. The proof does not defend against code running as the operator, as
before: such code can talk to the panel or the compositor directly. Fonts,
icon themes and the graphics shader cache come from the operator's places
as for any program; the identity covers the code and the QML that decide
what the panel says. After an upgrade of Quickshell, Qt or another library
the running panel maps a deleted file and reads Unknown until it restarts. A
user manager without `io.systemd.Unit.List`, or a kernel without pidfd
identities, leaves the panel Unknown.

Cost: no process table and no socket table. One answer reads a few files of
one process and of its parent, makes one Varlink call, and looks at the
mapped files (about 130) and the installed QML (about 95 entries). A
read-only probe of the live panel on the development host read Host on 40 of
40 checks, 250 ms apart, in about 6 ms each (4 ms of processor time). That
is a probe of the resolver, not acceptance.

Software-verified by `tests/shell_panel_identity_contract.py`, with the shell
and the focus accent in `tests/host_quickshell_runtime_contract.py` and
`tests/focus_provenance_accent_contract.py`.

## Amendment: the ring comes by itself, and stays without the keyboard light (2026-12-18)

This amendment is proposed. The operator's decision of 2026-12-17 asks for the ring in
the same Unknown tone as the bar and the border, for a label, for the ring
to stay while the keyboard light cannot tell the network, and for a setting
that keeps it on. That it shows by itself for a few seconds and then goes is
an addition proposed with it, open until the operator accepts it on the
Nitro, together with the key of
[ADR 0077](0077-every-window-wears-its-network.md).

A ring drawn all the time, in amber for every window the host cannot place,
read as a warning that never ended. Now:

- **By itself, then gone, around a verified guest.** When a window not
  proven Host becomes fullscreen, gets the focus while fullscreen, or changes
  its answer, the ring shows for three seconds with a short label at the top
  of the output: the Machine and its network ("dev-01 · Dev"), or "Not
  verified" with a plain reason. The same window asked again with the same
  answer shows nothing new. The label takes no input either. Only the ring
  of a verified guest goes after those seconds: around a window the host
  cannot place, or one still being checked, it stays without its label,
  because the keyboard then shows the operator's own colours, which name no
  network.
- **The Unknown tone.** A window the host cannot place gets the ring in the
  theme's `text` tone, the colour of Unknown on the bar and on a window
  border, never the warning amber.
- **The keyboard light in between.** In focus-trust the keyboard is set to
  the focused window's network all the time. A guest's ring goes only while
  the accent service confirms that exact surface, Machine and network
  after the cue starts. A surface is the PID, application ID, window ID
  and X11 flag together. Only a repeat of that surface keeps the previous
  answer while the resolver checks again. A new process at the same
  address gets the Unknown ring at once and its own cue on resolution.
  At cue expiry the shell drops any earlier confirmation and reads the
  record again. The ring stays without its label until the read succeeds
  and matches. Either watcher may see the focus first, so the service
  checks a new fullscreen colour again after two seconds, then every ten.
  Before each renewal the service reads the broker again. Brightness 0
  or colours set by another program keep the ring on. The service leaves
  those colours alone until the focused window's answer changes. Without that record, with an
  old or unreadable one, with no keyboard, a broker that cannot be reached
  or does not take the colour, another keyboard mode or another theme, the
  ring stays; so it does while the focused window's colour is wanted and not
  known to be there (`keyboard-behind`: a broker that refuses a write for
  coming too soon, or no answer about the window). In all these cases the ring
  stays as long as the window is fullscreen, and the Appearance page
  says why. There is no way to hide it then.
- **A light that goes out by itself.** Being set to a colour is not being
  lit: the Nitro's keyboard goes dark after a while without a key and keeps
  reporting its colours
  ([record](../../problems/nitro-keyboard-idle-timeout.md)). So
  the ring also comes back, without its label, after 20 seconds without any
  input, and goes with the next one. A viewer that inhibits idling does not
  stop that clock. The Nitro's own timeout is not documented; the one its
  driver documents, for Predator keyboards, is 30 seconds. The compositor
  counts the pointer as input too and does not tell the two apart, so
  somebody who uses only the mouse for longer than the keyboard's timeout has
  neither ring nor light until a key is pressed. That is a known limit, and
  the Always setting closes it.
- **Always, if the operator wants it.** The Appearance page sets the ring to
  stay ("Always") or to show for a few seconds (the default), in
  `~/.config/hyperlab/fullscreen-ring`; unreadable content reads Always.
- **Show networks.** Super+N shows the ring with its label for four seconds,
  then until the next press, for every focused fullscreen window, a proven
  Host window included, in Host grey.

The threat this ring answers is unchanged: a fullscreen guest can draw a
fake host desktop. Around a verified guest, between two appearances of the
ring nothing host-drawn is on that output. The fake is contradicted by the keyboard colour, which does
not follow anything the guest draws, as long as the keyboard is lit; by the
ring coming back the moment the focus or the answer changes, and when nobody
gives any input; and by the key, which the compositor takes even
while the guest viewer holds the keyboard. Where the keyboard cannot say it,
or the host cannot place the window, the ring does not go.

The host never asks for its password inside a guest's window. It asks in
four places, and none of them shows a Machine's network:

| Where the host asks | Keyboard in focus-trust | Ring when fullscreen |
| --- | --- | --- |
| the operation window, a host terminal (`hyperlab-operation`) | Host grey while it reads Host, else the operator's own colours | none while it reads Host, else the Unknown tone |
| `sudo` in a host terminal, as the Gaming Mode command runs it | the operator's own colours: a window with a `sudo` below it reads Not verified | the Unknown tone |
| the polkit agent's window | Host grey while it reads Host, else the operator's own colours | none while it reads Host, else the Unknown tone |
| the lock screen (`hyprlock`, `swaylock`) | the operator's own colours, whatever is behind it | none: the lock covers it |

The lock screen is the easiest to imitate: it fills the output, and the
product's own guests run a themed `hyprlock` too. Until 2026-12-19 the keyboard
kept the network of the window behind the host's lock, so a real lock and one
a fullscreen guest drew looked the same. Now, in focus-trust, the service
gives the operator's own colours back within about three seconds of the
locker starting, also when the panels are off, and the network's colour
returns with the unlock. If the keyboard's broker does not take them, the
service asks again after half a second and then less often, at least every five
seconds, also when it was waiting longer for an earlier refusal. Until the
broker answers, the real lock has the network's colour. The decision depends on no report about the focused
window. The service's record then says that the keyboard does not follow
(`session-locked`), also when no answer about the window behind comes: the ring is on behind the lock, where nobody sees it,
stays if a locker runs without covering the screen, and goes within about
15 seconds of the unlock. The shell does not wait to read that. The lock
helper's notice, or the shell's own lock button, ends every confirmation the
shell holds, and one written up to five seconds after the notice does not
count either: the locker is only starting then, and the service can still
confirm a colour it is about to take away (2026-12-22). So a lock that begins
and ends between two readings shows the ring too, until the service confirms
the guest's colour again. After a lock of a few seconds that can take about
half a minute. Panels that are off without a lock keep the
network's colour.

The rule that follows, for a keyboard in focus-trust that works: never type a
host password while the keyboard or the ring shows a Machine's network, nor
at a lock screen with any ring around it. Such a colour is a reason to stop,
not a proof of who drew the screen: a real lock shows it too while the
broker refuses, or while the accent service does not run. Get back in another
way, such as a text console. Press a key first and look, because a keyboard
that went dark lights up with it. At a lock screen Super+N is a second test: it brings the ring back over a
guest's drawing. That a real lock covers the ring and does not answer the key
(the bind has no `locked` option) was not observed; group 12 asks. In the other
keyboard modes, `off` by default, the keyboard says nothing about a prompt
(in system-trust it keeps the network that holds the GPU, locked or not),
and the ring stays around every fullscreen guest. What remains: a guest can
still draw the lock screen, and only these signs tell; they are weaker if the
operator's own keyboard colours are a network's; while the service replaces
itself after an update the keyboard shows the operator's colours for some
seconds over a guest as well.

The operation window opens floating and asks for the focus
(`focus_on_activate`). Whether that window is drawn above a fullscreen guest, makes the guest
leave fullscreen, or opens behind it without the focus is the compositor's
choice (Hyprland's `misc.on_focus_under_fullscreen`). Nothing sets it here,
and what its default does was not verified; the Nitro check observes it.
When the focus moves to the host window, the keyboard and the ring change to
its own answer. When it does not, they keep the guest's answer while the
host waits behind it, the keys still go to the guest, and a prompt seen then
is the guest's own drawing, under the guest's colour.

Software-verified by `tests/host_quickshell_runtime_contract.py` (scenario
`fullscreen-frame`: the cue and its label, its end, its return with a new
answer, the ring that stays around a window the host cannot place, every
reason the keyboard light does not follow, the return without input, the
setting, the expiry signals of both timers, Show networks, a short lock and
a step back of the host's clock).
The key and the lock notice go through the shell's real receivers there, and
the setting through its real control and file handlers. The keyboard record's
file handlers and the 15-second poll are checked on the source. The service is
covered by `tests/focus_provenance_accent_contract.py` (the keyboard record
and the keyboard while the host is locked). The check under a fullscreen
Looking Glass window on the Nitro remains open.
Acceptance group 12 first asks, under the default setting, whether the ring
comes by itself with its label and goes, whether it comes back when nobody
touches keyboard or mouse, whether the keyboard stays lit while only the
mouse is used, whether Super+N brings it back while
Looking Glass holds the keyboard, whether the host's lock screen over the
guest shows neither its colour nor a ring, and whether the ring stays, with the reason on
the Appearance page, once keyboard lighting is off. Then it sets the ring to
Always before its colour questions, so the ring it asks about and
photographs stays, and asks for the Unknown ring in the plain text tone with
its "Not verified" label, no longer in amber.

## Note: the Host colour goes at once and comes back slowly (2026-12-25)

Observed on the Nitro on 2026-12-22, with a load of 12 to 14 on 8 threads: in
three hours the keyboard was written 617 times, almost always from Host grey
to the operator's colours and back, with nothing changed on screen. The grey
stayed away for a median of 0.9 s and on for a median of 1.4 s. One proof now
and then came later than its second; the grey went in time, which is right,
and returned with the next good proof, which is what flickered.

The one-second bound is unchanged. The return is now slower than the
departure:

- When the Host colour of the focused window goes because a proof is late, the
  keyboard and that window's border get it back only after its proofs have
  come in time, without a gap, for 5 s. Late means that the proof on show ran
  out, that the resolver refused the next one as too old or as spoiled by
  processes that came and went, or that the border gives the grey up because
  the proofs have become too slow to keep it.
- Each further loss doubles the wait: 10 s, 20 s, 40 s at most. After a minute
  without a late proof it is 5 s again. Proofs that are late during a wait
  start its count again and count for that minute, but do not lengthen it.
- The wait belongs to the window (its address and process). Another window
  that takes the focus shows Host at its first good proof. The wait is kept
  while the focus is elsewhere, but its count starts again when the focus
  returns: nobody asked for proofs meanwhile, so nothing says that they held.
  It is dropped when the window closes. A window that waits reads Unknown also
  while the networks are shown.
- It holds back Host and nothing else. A window that reaches a Machine takes
  its network's colour with the first answer that proves it. A lock, panels
  that are off, another theme or a session that began and ended take the grey
  away without a late proof, so it returns at once as before.
- Keyboard and border follow one decision, kept in one place. Either loop can
  see first that a proof is late, and wakes the other.
- The colour goes first. Whether its loss begins a wait depends on whether the
  session is locked, which takes a look at every process. That is done after
  the keyboard and the borders are written, so no grey stays longer for it.
- The journal says each wait once: `host-return-waits`, with its `seconds`.

The asymmetry is safe because the two errors differ. Host shown for a window
that has begun to reach a Machine is a false statement; the operator's own
colours, or Unknown on the border, claim nothing. So the change can only show
Host later, never longer. The price is a Host window that reads Unknown for a
while on a busy host although nothing is wrong with it, while the bar, which
follows its own answers, can already read Host.

Replaying the journal of that evening, a fixed wait of 5 s would have left 147
of the 617 writes, 10 s 87 and 20 s 43. Doubling keeps the wait short after a
single late proof and long on a host that stays busy. Holding the grey through
a late proof is ruled out: it would break the bound.

Software-verified by `tests/focus_provenance_accent_contract.py`
(`check_host_return`). How often the keyboard still changes on a busy Nitro
remains to be observed there.

## Note: keeping host commands readable (2026-12-29)

The fullscreen label yields to the host's launcher, system panel and
confirmation dialog on the same output, so that commands stay readable. The
ring keeps its colour, width and visibility rules. Closing the surface
reveals the label only while its cue or "Show networks" is still active.

When the output of an open surface is not known, the label yields on every
output. A question that waits unanswered behind a fullscreen guest counts as
open too. In both cases words are lost, never the colour (software-verified,
`fullscreen-label` and `fullscreen-label-short` in
`tests/host_quickshell_runtime_contract.py`).
