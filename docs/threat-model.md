# HyperLab threat model

What HyperLab protects against, what it does not, and where each claim is
checked. HyperLab is a Qubes-inspired compartmentalization on KVM: one
workstation, the operator's laptop, running Machines under KVM with libvirt
and QEMU on Arch Linux. It is not Qubes OS and
does not provide Qubes OS security properties: there is no Xen, no separate
GUI domain, no separate driver domains yet (ADRs 0042 and 0043 propose them
for the network card and the USB controller), no qrexec policy, and the
host's Linux kernel, KVM, QEMU and the host session are all in the trusted
base.

`tests/threat_model_contract.py` keeps this page honest: every open problem
in `problems/` must appear in it, and it may not claim what it says it does
not provide.

## Who is trusted

- **The host and its session** are the control plane. Whoever controls the
  host session controls every Machine; nothing on this page survives a
  compromised host. Membership in the host's `libvirt` group grants
  unrestricted system libvirt access and root-equivalent host authority.
  The become password prompt is an explicit operation step, not a boundary
  confining that authority or other processes in the host session.
- **The operator** decides every crossing: a Machine's creation, privilege
  through the operation window, each clipboard send, each GPU handoff.
- **Guests are not trusted**, the `dirty` and `lab` ones least. A guest's
  own claims, about its name, network, trust or state, are never used.

## What HyperLab protects against

| Threat | How | Where it is checked |
|---|---|---|
| A guest reaching another network's guests | every ordered pair of domains is dropped at the host; `lab` forwards nothing | [`network-flows.md`](network-flows.md), `tests/network_flow_matrix_contract.py` |
| A guest reaching the host's own services or another network's resolver | guest-to-host default deny: only replies, DHCP and DNS to its own gateway | same |
| A guest pretending to be a more trusted Machine on screen | provenance and trust colours come from the host's resolver and the Machine registry, never from the guest | [`hyperlab-shell.md`](hyperlab-shell.md), focused-surface provenance |
| An application window of a Linux Machine claiming another Machine, or another Python program posing as the filter that draws such windows | a window takes the Machine only of the filter process the host registered (kind `guest-app`): the same PID and start time, the installed Python, and exactly the filter's command line with that Machine's own socket; its class, title and application name are never read for it. Nothing starts a filter yet (residual: code running as the operator, which can write the registry) | `tests/guest_app_surface_provenance_contract.py`, [ADR 0041](adr/0041-seamless-guest-applications.md) |
| A guest shown in an unregistered window through an unproven transport or a local relay | Host requires stable process, pipe and socket evidence, revalidated within one second of the request; the bar and fullscreen frame show it only until one second after they asked, re-ask every 500 ms and read Unknown with the reason once it is older; a Host window never moves wallpaper; in focus-trust the keyboard shows Host grey for a window under the same bound, re-asked every 0.5 s; the operator's colours return for a window that reads Unknown, and within one second for one whose changing application name voids every answer, whether a Host window or the empty desktop left the grey; under Hyprland the focused window's border, and every visible window's while Show networks (Super+N) shows them, shows Host grey under the same bound and Unknown without a proof, and the other windows one neutral border (residual: while the accent service is stopped, or the compositor refuses its writes and for up to about two seconds after, the last colours stay); a window that runs a hypervisor, or has open the serial line of one the operator runs, is never Host; a process outside the window that holds one end of its internal pipes or sockets refuses, unless it is a helper the window left to init, which is then inspected like the window's own processes, within a fixed number of processes and steps; an unreadable process of another account refuses when it may have been started from the window (residual: one of the operator's own programs that hands the window's terminal to another account and closes its own copy; a pseudo-terminal that a program other than a hypervisor relays a guest onto, opened in the window; on the keyboard only, another window's network colour, or the grey under a registered process that fails verification, is held while nothing decides about the focused window) | `tests/surface_provenance_contract.py`, `tests/host_quickshell_runtime_contract.py`, `tests/focus_provenance_accent_contract.py` |
| A fullscreen guest drawing a fake host desktop, or a fake host password prompt | the host ring of ADR 0039 shows by itself for three seconds, with the Machine and its network or Not verified in words (the words, never the ring, give way while the launcher, the system panel or a question of the host is open on that output, or on every output while the place of an open one is not known; a question left unanswered behind the guest counts as open, and words whose three seconds end meanwhile do not come back), whenever a window not proven Host becomes fullscreen, gets the focus or changes its answer; it goes afterwards only around a verified guest, and stays around a window the host cannot place or is still checking, whose keyboard shows the operator's own colours and no network, and for as long as the focus-trust keyboard does not follow the focused window (no keyboard, broker unreachable or refusing, another mode or theme, brightness 0, colours something else wrote, no fresh record from the accent service); it comes back after 20 seconds without any input, because a keyboard can go dark by itself when nobody types; in between, a lit keyboard shows the verified guest's network, which the guest cannot change, and the ring stays until the shell reads a confirmation written after the cue began for the same PID, application ID, window ID, X11 flag, Machine and network; Super+N shows the ring around the focused window when it is fullscreen and the border of every visible window that is not, and the compositor takes it also while the guest viewer holds the keyboard or inhibits shortcuts; the host asks for a password in four places, never inside a guest's window: its operation window, `sudo` in a host terminal, the polkit agent's window and the lock screen. None of them shows a Machine's network: in focus-trust the keyboard shows Host grey or the operator's own colours for a focused host window (`sudo` makes its terminal read Not verified), and the operator's own colours within about three seconds while the host is locked, whatever is behind the lock. So, with a focus-trust keyboard that works, a host password is never typed while the keyboard or the ring shows a Machine's network, nor at a lock screen with any ring around it; press a key first, because a dark keyboard lights up with it. That colour is a reason to stop, not a proof of who drew the screen. With the keyboard in another mode (the default is off; system-trust keeps the network that holds the GPU, locked or not) it says nothing about a prompt, and the ring stays around every fullscreen guest instead (residual: a real lock keeps the network's colour while the keyboard's broker refuses the operator's colours, which are offered again at least every five seconds, or while the accent service does not run; a guest can draw the host's lock screen, and nothing but the keyboard's colour, the ring's returns and Super+N tell it from the real one; that a real lock covers the ring and ignores Super+N follows from how the compositor locks and from the key's settings, and was not observed; the sign needs saved keyboard colours that are no network's colour; a fullscreen window without the focus, on a second output, has neither ring nor border, and Super+N adds none; whether a host window that opens while a guest is fullscreen gets the focus, is drawn above it, or waits behind it is left to the compositor and not verified here, so a host prompt can wait unseen while the keys still go to the guest; around a verified guest, between two appearances of the ring nothing host-drawn is on that output, and an operator who does not look at the keyboard can be shown a fake desktop; the Nitro's light goes out without key presses and nothing reports it ([record](../problems/nitro-keyboard-idle-timeout.md)), the pointer counts as input, and its timeout is not known, so with only the mouse in use neither ring nor light may show until a key is pressed; brightness 0 or foreign colours set while a guest keeps the focus are noticed by the shell after up to about 25 s; an accent service that dies without removing its record lets the ring go for up to about 45 s while the keyboard keeps its last colour; when the service replaces itself after an update, the keyboard shows the operator's own colours until the new code has started, and the ring comes back meanwhile only if the shell reads the missing record in those seconds; the setting Always keeps the ring) | `tests/host_quickshell_runtime_contract.py` (scenarios `fullscreen-frame` and `fullscreen-label`), `tests/focus_provenance_accent_contract.py` (`check_covered` for the lock), `tests/host_key_sheet_contract.py` |
| A program, or a guest's window, posing as the platform's own panel to read Host | only a window whose process runs the panel program can read Host as the panel, and only when the user manager names that very process (PID and pidfd identity) the main process of the installed unit, loaded from the reviewed file with no drop-in and no reload pending, in its own cgroup; the unit file, the program, the installed QML and every file the process runs code from belong to root and nobody else may write them; no loader variable or user Quickshell configuration chooses what it loads; all of it is read again for every answer under the one-second bound; a class or title grants nothing: another program showing the panel's class reads Unknown, and so does another Quickshell, and a console the panel opens keeps its own answer (residual: code running as the operator; fonts and themes from the operator's places) | `tests/shell_panel_identity_contract.py`, `tests/host_quickshell_runtime_contract.py`, `tests/focus_provenance_accent_contract.py` |
| A window nobody registered claiming a Machine's network it does not reach, or a more trusted one than it reaches | a window takes a network only from passive host evidence: the real executable, a terminal drawing one surface and running the transport in its foreground with its streams on it, a destination matched against the Machine's runtime inventory, subnet and bridge neighbour (SSH), the live display connection whose accepted socket the domain's own QEMU holds (viewers) or the domain started with the shared-memory device (Looking Glass), both from libvirt records on a path no QEMU can rename entries in, so `Focus: Not verified` on libvirt's layout today; several Machines read the least trusted; unmatched, ambiguous, waiting, proxied, multiplexed or uninspectable sessions, and `virsh console`, read `Focus: Not verified`, never HOST | `tests/surface_provenance_contract.py`, `tests/host_quickshell_runtime_contract.py` (scenario `provenance`), `tests/focus_provenance_accent_contract.py` |
| A dirtier workload running on the GPU before a cleaner one in the same boot | the qemu hook checks prepare XML and reviewed QEMU arguments before enforcing clean → dev → dirty → lab; services use a reviewed class | [ADR 0022](adr/0022-network-trust-and-gpu-policy.md), `tests/hook.bats` |
| A changed or unsealed image becoming a Machine | sealed images are pinned by digest and receipt and verified at every use. A header check refuses an external data file or unplanned backing before any root disk tool opens the image. Only a disposable Machine may name its exact planned qcow2 base. | `tests/sealed_base_use_contract.py`, `tests/qcow2_header_contract.py` |
| Trusting an SSH host key shown on the network | the first key is read through the QEMU Guest Agent and pinned | `tools/guest_host_key.py` |
| A guest running commands through the guest agent | provisioning ends by restricting the agent and checking that `guest-exec` is specifically disabled | `tests/guest_access_close_contract.py` software-verifies the real Ansible conditions on fixtures; the live proof is still required |
| Data leaving or entering a guest silently | no SPICE agent channel, no shared folders, no USB devices or redirection, no SPICE file transfer; host-to-guest clipboard is one explicit action to one Machine | `tests/media_input_contract.py`, [ADR 0020](adr/0020-host-to-guest-clipboard.md) |
| A guest's display and input reachable from the network | SPICE listens only on a UNIX socket or loopback; the domain XML guard refuses any display server elsewhere, and any second one | `tests/graphics_exposure_contract.py` |
| A guest listening to the room | guests have a playback-only sound card and the Looking Glass client denies the microphone | `tests/media_input_contract.py` |
| A guest putting itself to sleep, where the host can neither ask it to shut down nor reach it | every Machine the platform defines switches the ACPI sleep states off, to memory and to disk (residual: one defined earlier still validates, and keeps them until the platform next redefines it, for example at a reconfigure or reset; the domain comparison does not look at this setting, so a later change by hand is not reported either; a guest that idles without an ACPI sleep state is not covered; none of this was observed on a running guest) | `tests/guest_contract.py` |
| A product Machine captured into a Golden Image | the Workbench refuses a domain with a Machine projection | `tests/workbench_contract.py` |
| A Template offering what its class forbids | the review gate at catalogue load and in CI | [ADR 0029](adr/0029-template-review-gate.md) |
| Guest data on an unencrypted disk | the VM store must be a dm-crypt mapping; host swap must be zram or dm-crypt | `tests/bootstrap_storage_contract.py`, `tests/host_swap_contract.py` |
| Another computer, or a Machine, using a host's SSH server (proposed, nothing built: no host listens for SSH today) | as proposed, only a host whose profile declares the laboratory role would listen, never the daily host, behind a door the operator opens and closes at that host's keyboard; it would accept three dedicated keys, one for the laboratory and one for each of the two accounts that receive and hand out copies, from the first host's address on the uplink only, each bound to its own fixed commands with no shell, forward nothing, and keep the laboratory's account and virtual machine without any right on the Machines, services and copies that host keeps (residual, as proposed: whatever holds the first host's address reaches the SSH server before login; whoever controls the first host gains the laboratory's verbs and the two copy operations, so it can add copies until the store's limit refuses new ones and fetch that host's encrypted copies, but not change or erase a copy; a kernel flaw that an unprivileged account can use crosses the separation) | [ADR 0082](adr/0082-laboratory-host-reached-from-the-first-host.md), proposed; no check exists yet |

The guest-access contract evaluates the playbook's actual `failed_when`
conditions with Ansible, using independent guest-exec, sudo and pinned-key
results. Both success and refusal controls must evaluate correctly; missing
or malformed key results must be explicitly rejected by Ansible. Normal
contract discovery also tries weakened conditions in isolated YAML copies.
This proves refusal logic in software, not a guest's access state: the live
closure step must observe an available agent, guest-exec specifically
disabled and the re-read host key matching the pin. An unavailable agent or
timeout fails that proof.

That step covers one boot, and every start of a disposable Machine is a new
one. For each new boot of a disposable Machine that has cloud-init and the
guest agent, managed Start and Power Cycle therefore wait for that boot's
cloud-init to finish without errors, require the agent to enable exactly the
allowlist with `guest-exec` disabled, and then re-pin the SSH host key as
the Machine's owner. When a boot does not prove its agent closed, the
operation force-stops it and fails; if that stop fails too, the message says
so ([ADR 0018](adr/0018-disposable-discards-on-stop.md), amendment,
proposed).
`tests/guest_contract.py` and `tests/guest_inventory_contract.py` prove this
in software; the live proof on a running guest is still required.

## What HyperLab does not protect against

- **A concurrent writer changing a disk after its header check.** The
  reader closes the file before the disk tool opens it again. Lifecycle
  locks coordinate managed operations but cannot prevent another process
  with write access from changing the bytes in between
  ([qcow2 file references](../problems/qcow2-file-references.md)).

- **A hostile host owner or host session with libvirt authority.** The GPU
  hook guards managed policy and accidental or unreviewed starts, including
  passthrough injected through QEMU arguments. It does not sandbox a hostile
  host owner or redesign root authorization. Its software fixtures prove
  refusals and preservation of ladder state, not confinement of that trusted
  authority ([GPU handoff policy](gpu-handoff-policy.md),
  `tests/gpu_handoff_xml_contract.py`).

- **A passthrough device hot-plugged by a host-session actor.** libvirt's
  qemu hook has no phase for a hot-plug, so `virsh attach-device` can give a
  running domain outside the GPU policy a PCI device the ladder never sees,
  and the recorded rung stays cleaner than the GPU's real history. The hook
  cannot refuse it. `hyperlabctl doctor` reads every live domain XML against
  the installed GPU policy the hook reads and reports such a holder as an
  error naming it; the shell then shows the GPU state as unknown, reboot to
  reset, and anything it cannot read as unknown, never as clean. The report lasts only while the holder runs: nothing
  records it afterwards, and only a host reboot resets the GPU
  ([`../problems/gpu-held-outside-the-handoff-policy.md`](../problems/gpu-held-outside-the-handoff-policy.md)).

- **An escape from QEMU.** Every QEMU process runs as the same user with
  no MAC confinement, so code that escapes one Machine's QEMU can open every
  other Machine's disk
  ([`../problems/qemu-processes-share-one-identity.md`](../problems/qemu-processes-share-one-identity.md),
  [ADR 0037](adr/0037-qemu-process-confinement.md), accepted: a shared
  AppArmor profile is built, per-Machine identities are built behind a
  switch that is off, neither is proved yet). An escape
  into the host kernel or KVM defeats everything here.
- **A flaw in what will read a guest's application windows** (not in use
  yet). [ADR 0041](adr/0041-seamless-guest-applications.md) is accepted for
  Linux Machines: a Machine's applications would open as windows on the host.
  That adds one more reader of guest data in the operator's session: Waypipe
  in a cage, then a filter in a cage of its own, which passes only an
  allowlist to the compositor and keeps the clipboard inside the Machine. The
  cages limit a flaw and do not remove it: a guest that took over the filter
  would still hold the compositor's socket, and a flaw in the compositor would
  reach the session, and so every Machine. It was chosen before QEMU
  confinement (ADR 0037) is in force and before the host frame (ADR 0039) is
  accepted on hardware.
- **Hardware side channels** between Machines sharing the CPU, caches and
  memory: HyperLab pins vCPUs for performance, not as a side-channel
  defence.
- **What a GPU keeps across a reset.** The ladder assumes a reset removes
  nothing and orders uses so that does not matter within a boot; it does
  not inspect the GPU's state or firmware.
- **Writes through the guest agent's file calls.** The agent filters by
  call, not by mode: `guest-file-open` can open a file for writing
  ([ADR 0025](adr/0025-host-key-without-agent-file-reads.md), proposed).
- **Keyboard and pointer capture.** Looking Glass input isolation from host
  shortcuts is not yet accepted on hardware
  ([`../problems/looking-glass-input-isolation.md`](../problems/looking-glass-input-isolation.md)).
- **A compromise inside a Machine.** HyperLab contains a Machine; it does
  not protect a Machine from its own software.
- **Upstream supply chain** beyond the pinned checksums of base images and
  the archive keys inside them.
- **A tampered boot before the disk opens.** Secure Boot verifies the boot
  loader and the kernel with HyperLab's own keys, but not the initramfs or
  the kernel command line, and nothing is measured: whoever can write the
  EFI system partition can capture the disk passphrase
  ([ADR 0044](adr/0044-measured-boot.md), proposed).
- **Host drivers parsing outside input.** The host drives the Wi-Fi card
  and the only USB controller itself, outside IOMMU translation
  (`iommu=pt`): a flaw in their drivers or firmware is a flaw in the host
  ([ADR 0042](adr/0042-network-device-machine.md),
  [ADR 0043](adr/0043-usb-controller-machine.md), proposed). USBGuard
  ([ADR 0038](adr/0038-host-usb-device-policy.md), built, not yet applied
  on Nitro) keeps a new USB device's drivers away, but the host kernel
  still enumerates it.
- **Other physical access and firmware attacks.**
- **Host-side intrusion detection.** There is no HIDS or NIDS yet
  ([ADR 0040](adr/0040-security-plane.md), accepted, not built). Once built,
  auditd, AIDE and Suricata detect; they do not prevent. A root compromise
  of the host can stop them and erase what they wrote, so their evidence
  counts only once it has reached the append-only receiver off the host.

## Open problems

Every note in `problems/` still open, security-relevant or not, is listed
here so a reviewer sees them in one place:

- [`qemu-processes-share-one-identity.md`](../problems/qemu-processes-share-one-identity.md) — above.
- [`looking-glass-input-isolation.md`](../problems/looking-glass-input-isolation.md) — above.
- [`gpu-held-outside-the-handoff-policy.md`](../problems/gpu-held-outside-the-handoff-policy.md) — above.
- [`runtime-inventory-self-heal.md`](../problems/runtime-inventory-self-heal.md) —
  an on-demand action can find its ephemeral SSH inventory gone; an unsafe
  inventory is refused, and regenerating a missing one only through the
  authoritative inventory step is still an open gate.
- [`looking-glass-render-jinja-assertion.md`](../problems/looking-glass-render-jinja-assertion.md) —
  a verifier defect in a render gate.
- [`nitro-sense-dkms-provenance.md`](../problems/nitro-sense-dkms-provenance.md) —
  an open investigation into a hardware-driver install record.
- [`bar-core-hidden-under-fullscreen-guest.md`](../problems/bar-core-hidden-under-fullscreen-guest.md) —
  a fullscreen guest covers the host bar's focus answer. The host ring of
  ADR 0039 shows the answer in words for a few seconds, unless the launcher,
  the system panel or a question is open on that output, or on an output the
  shell cannot name. The ring itself does not give way. The Unknown ring
  stays around a window the host cannot place. The keyboard light tells a
  verified guest's network between cues, but without the sphere's shape or a
  hollow Unknown.
