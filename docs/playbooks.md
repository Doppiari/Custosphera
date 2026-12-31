# Playbook map

Use the broad targets for normal reconciliation. Use narrow playbooks only when
one concern needs to be inspected or repaired without touching the rest.

## Main targets

### `playbooks/preflight.yml`

Identifies and validates the laptop profile before boot or PCI policy is
rendered.

```bash
# Detect and validate one reviewed hardware profile without changing the host.
ansible-playbook -K playbooks/preflight.yml
```

### `playbooks/foundation.yml`

Builds the complete headless host target:

1. administrative base;
2. hardware profile;
3. KVM/libvirt;
4. stage-1 storage validation;
5. VFIO-first boot entries;
6. network domains and isolation;
7. GPU handoff policy;
8. HyperLab image-store layout.

The storage validation only reads, and it comes before the first step that
writes below `/boot`. On a disk that the installer did not prepare, the run
stops there, before the boot entries, the default entry and the initramfs
configuration are changed.

Steps 1 to 3 have run by then, and a refused run does not undo them. What they
set up stays in place:

- the administrator account, its sudo rule and its membership of the `libvirt`
  group;
- the kernel settings, the driver blacklist and the pacman options;
- the time client, with the wired-network setting it needs;
- the PCI tools and the record of the selected hardware profile;
- the virtualization packages, their enabled sockets and the Secure Boot
  variable store for Machines.

The kernel settings are loaded at the next start, because the run stopped
before it reloaded them.

```bash
# Preview the complete headless foundation and display the managed diff.
ansible-playbook -K playbooks/foundation.yml --check --diff

# Apply the complete headless foundation.
ansible-playbook -K playbooks/foundation.yml

# Prove immediate idempotence; this pass must report changed=0.
ansible-playbook -K playbooks/foundation.yml
```

On a host that passes no GPU through (the nested lab host), the profile is
named, never guessed (ADR 0052): `-e host_profile=no-gpu-passthrough`. The
VFIO boot entries and the GPU handoff policy are then skipped, and a VFIO
Machine is refused. Without it, an unknown computer stops at
"0 complete matches".

Use this target for a blind host, storage validation or early recovery.

### `playbooks/v1-host.yml`

Builds the v1 host and is the target release convergence measures. It imports
`lab.yml`, then `host-desktop-hyprland.yml` with
`host_desktop_hyprland_session_lifecycle_enabled: true` scoped to that import,
then `host-sleep-guard.yml`. The Hyprland step stages
the Custosphera Hyprland and Custosphera Sway sessions in Ly's private catalog,
their user session targets and the Quickshell shell bound to the Hyprland
session; it starts no compositor or display manager, and Ly starts on
Hyprland until the user saves another choice. Sway stays the second-choice
session.

```bash
# Preview the laboratory, the managed Hyprland sessions and the sleep guard.
ansible-playbook -K playbooks/v1-host.yml --check --diff

# Apply the v1 host target.
ansible-playbook -K playbooks/v1-host.yml

# Prove immediate idempotence; this pass must report changed=0.
ansible-playbook -K playbooks/v1-host.yml
```

Desktop changes in the second pass are failures like any other. USBGuard
(`host-usbguard.yml`), QEMU AppArmor confinement (`qemu-apparmor.yml`),
measured boot (`measured-boot.yml`), the security plane
(`host-security-plane.yml`) and Nitro thermal control (`nitro-sense.yml`) are
not part of this target.

### `playbooks/lab.yml`

Builds the laptop laboratory that `v1-host.yml` starts from.
`playbooks/lab.yml` imports the complete foundation, then adds the local host
Sway cockpit and Looking Glass host transport. The
`host-desktop-sway.yml` and `looking-glass.yml` playbooks remain available for focused
maintenance.

```bash
# Preview foundation, Sway and Looking Glass host transport.
ansible-playbook -K playbooks/lab.yml --check --diff

# Apply the complete laptop target.
ansible-playbook -K playbooks/lab.yml

# Prove immediate idempotence; this pass must report changed=0.
ansible-playbook -K playbooks/lab.yml
```

`lab.yml` deliberately does not create, reset or destroy VMs. Those operations
consume private image state, capacity and exact lifecycle confirmations; they
remain explicit transactions.

## Narrow host reconciliation

- `kvm-host.yml` — base plus headless KVM only. Like the foundation, it
  refuses a computer whose host profile it cannot select.
- `image-store.yml` — validate stage-1 storage and reconcile the empty layout.
- `bootstrap-storage-adopt.yml` — take over a VM store that was already
  validated by hand, without touching the storage itself. It exists so that
  a machine set up before this pipeline does not have to be rebuilt to join
  it.
- `network-domains.yml` — reconcile only the five libvirt networks.
- `host-desktop-sway.yml` — reconcile the Sway cockpit on the physical host only.
- `looking-glass.yml` — reconcile only the host-side Looking Glass transport.
- `host-desktop-hyprland.yml` — reconcile the side-by-side Hyprland
  configuration alone. Run by itself it leaves the managed session lifecycle
  off; `v1-host.yml` is the target that stages it.
- `host-sleep-guard.yml` — write the policy that this host never sleeps
  (`/etc/systemd/sleep.conf.d/90-hyperlab-always-on.conf` switches off
  suspend, hibernation, hybrid sleep and suspend-then-hibernate), then ask
  logind whether it would still sleep, suspend or hibernate and stop unless
  every answer is `na` or `no`: another `sleep.conf` file that sorts later
  would win. Closing the lid, the suspend and hibernate keys and idleness do
  nothing either: `/etc/systemd/logind.conf.d/90-hyperlab-always-on.conf`
  tells logind to ignore them and never to stop an idle session, logind is
  reloaded (never restarted) when that file changed or when it does not obey
  it yet, and the run stops, naming the property, unless logind then reports
  every one of the seven as set. A check mode run asks and reloads nothing.
  It then reconciles the VFIO sleep inhibitor unit and its libvirt hook.
- `host-restart.yml` — write one block into `/etc/libvirt/qemu.conf`, so that
  libvirt asks the running system Machines to shut down when the host powers
  off or reboots, and forces off what still runs after
  `host_restart_shutdown_wait` seconds (120; from 10 to 600). It refuses a
  libvirt older than 12.5.0, a `libvirt-guests.service` that is enabled or
  active, and the same settings elsewhere in that file. It restarts nothing:
  libvirt reads the block when it next starts, in practice at the next boot.
  No broad target includes it yet.
- `host-backup.yml` — install `custosphera-backup`, the command that says
  which Machines have a copy (`sudo custosphera-backup list`). It prints one
  row for every Machine that has a record in the store and one for every other
  libvirt domain. A Machine has no copy, or is never copied by its policy;
  only the Machine of a registered service can show a backup, when the
  service's record and the Machine's own agree, and the row says that it is on
  this same disk and not encrypted. A domain without a record is not a Machine
  of this platform and is named as not covered. The list ends with what is not
  covered at all. `--json` prints the same rows as data. The command only
  reads: it makes, restores and deletes no copy. It ends with status 2, and
  still prints the other rows, when a record cannot be read, when two records
  disagree or when libvirt does not answer. It follows no link on the way to a
  record or to a backup. The playbook needs the image store, and no broad
  target includes it.
- `nitro-sense.yml` — reconcile native Acer Nitro platform profiles or the
  explicitly enabled Linuwu-Sense replacement; it is never part of a broad
  target.
- `host-gaming-mode.yml` — install the measured, opt-in host Gaming Mode
  client and root transaction guard; it does not enable performance policy
  persistently or join a broad host target.

After the narrow playbook lands, wrap exactly one host-side gaming workload:

```bash
hyperlab-gaming-mode run -- looking-glass-client
```

The client asks for normal sudo authorization once, keeps the workload
unprivileged, and keeps a root guard alive through a pipe. Closing the
workload or losing the client closes that pipe and restores the captured EPP
and CPU-set values. `hyperlab-gaming-mode status` is unprivileged;
`hyperlab-gaming-mode recover` is the explicit stale-state recovery path.

These playbooks are maintenance tools, not an alternative installation order.

## Image provenance

- `windows-workshop.yml` records privacy-safe evidence for one Windows master.
- `image-prepare.yml` acquires or imports one image transaction.
- `image-validate.yml` validates an already sealed image without replacing it.
- `image-rereceipt.yml` re-issues the provenance receipt of one sealed
  official cloud image after its manifest policy changed
  ([ADR 0024](adr/0024-rereceipt-after-policy-change.md)).
- `image-export.yml` copies one sealed workstation image, with its manifest
  and a checksum file, into a directory you name, to
  [carry it to your other computer](golden-image-workbench.md#carry-it-to-your-other-computer).

Every image starts in check mode. Public manifests stay `not-built` until the
operator commits reviewed checksum and provenance evidence. Interactive source
builds are documented in [`windows-image-workshop.md`](windows-image-workshop.md)
and [`linux-iso-workshop.md`](linux-iso-workshop.md); virt-manager stops at the
workshop boundary and never owns a managed domain.

A receipt binds the manifest's policy: every field except `status`,
`sha256` and the observed Looking Glass build. Correcting one of those
fields, as when `supports.qemu_guest_agent` was found to be false for Debian,
makes the sealed image fail validation until its receipt is re-issued:

```bash
ansible-playbook -K playbooks/image-rereceipt.yml \
  -e image_factory_manifest=images/debian.yml \
  -e image_factory_confirm_rereceipt=debian
```

It refuses without the exact image id, for an image that is not a sealed
official cloud download, and when the base differs from its pinned digest
or from the vendor's checksum file, which it fetches again. The base is only
read; only the receipt is replaced, and the image is validated against it.

## VM lifecycle

The same playbooks serve standard and VFIO specs:

- `vm-inspect.yml`
- `vm-validate.yml`
- `vm-create.yml`
- `vm-start.yml`
- `vm-shutdown.yml`
- `vm-stop.yml`
- `vm-reset.yml`
- `vm-resize-disk.yml`
- `vm-reconfigure.yml`
- `vm-guest-inventory.yml`
- `vm-destroy.yml`

Pass one VM spec to each of them. To see what an interrupted creation left
behind, run `vm-inspect.yml` with the Machine's generated spec, replacing
`NAME` with the Machine's name. Inspection uses that spec to find the
expected paths even if libvirt never defined the domain.

```bash
# Report what exists without changing the Machine or taking a lock.
ansible-playbook -K playbooks/vm-inspect.yml \
  -e guest_spec=vm-specs/.generated/NAME.yml

# Fail unless all the paths and the domain are absent.
ansible-playbook -K playbooks/vm-inspect.yml \
  -e guest_spec=vm-specs/.generated/NAME.yml -e guest_inspect_expect=clean
```

Inspection works even if the first creation stopped before it made the
guest management directories. It still checks the store layout and refuses
redirected directories. It also checks the domain lookup against libvirt's
list of active and inactive domains. If the list cannot be read or the two
answers disagree, inspection fails before reporting a classification.

The report lists the paths it found and says whether the domain is defined.
`clean` means all those paths and the domain are absent. `complete` means
the expected set is present. The UEFI variable store can still be absent
before the first boot. Any other combination is `partial`. This checks
presence only. Use `vm-validate.yml` to validate a complete Machine.

`guest_inspect_expect` is `clean` or left out. Any other value fails the
run after the report, so a misspelling is never read as a clean result.

This example previews creation from a checked-in spec.

```bash
# Preview one standard guest transaction with a host-local SSH public key.
ansible-playbook -K playbooks/vm-create.yml --check --diff \
  -e guest_spec=vm-specs/debian-dev.yml \
  -e '{"guest_cloud_init_ssh_public_keys":["ssh-ed25519 AAAA..."]}'
```

[`vm-specs/arch-dev.yml`](../vm-specs/arch-dev.yml) is the permanent Arch
development-workstation example. It consumes the same standard lifecycle
engine as every other guest.

Creation remains separate from `lab.yml` because a rerun of the host target must
never imply a workload lifecycle decision.

After a managed Linux guest is running and QEMU Guest Agent is ready,
`vm-guest-inventory.yml` resolves the unique address bound to the committed MAC
inside the selected network and writes a strict, operator-owned inventory below
`/run/user/UID`. Guest playbooks use both repository and runtime inventory so
that checked-in `group_vars/all` remain loaded:

```bash
ansible-playbook -K playbooks/vm-guest-inventory.yml \
  -e guest_spec=vm-specs/arch-dev-vfio.yml

ansible-playbook -i inventory.ini \
  -i /run/user/$UID/arch-dev-vfio.ini \
  playbooks/guest-arch-dev-vfio.yml --check --diff
```

### Resource profiles and automatic memory

`arch-dev` defaults to the reviewed `balanced` profile: 8 GiB and four vCPUs.
The same checked-in spec can select the `heavy` profile, 16 GiB and four vCPUs,
without changing disk, lifecycle, network or device trust:

```bash
ansible-playbook -K playbooks/vm-create.yml \
  -e guest_spec=vm-specs/arch-dev.yml \
  -e guest_resource_profile=heavy \
  -e '{"guest_cloud_init_ssh_public_keys":["ssh-ed25519 AAAA..."]}'
```

The three specs that take the graphics card, `arch-dev-vfio`,
`arch-gaming-clean` and `arch-gaming-dirty`, name no profile and no size.
They ask for `memory_mb: auto` with four vCPUs. The size is chosen when the
Machine is created, and again by each confirmed reconfiguration: the smallest
of three amounts, in whole GiB
([ADR 0007](adr/0007-memory-budget-policy.md)): what the host has not promised
to anything else, the host profile's automatic maximum, and what is available
at that moment less the margin the host keeps for itself. So the same file
creates a 16 GiB Machine on a `nitro-3060` with 32 GB and at least 20224 MiB
available, and on a `predator-3070` with 16 GB one of 8 GiB with 13000 MiB
available and of 9 GiB with 14000.

That size is recorded, and it is a fourth limit of every later start. A start
that finds less room makes the Machine smaller and records the smaller size;
no start makes it larger. A Machine created at 9 GiB while the host was busy
therefore stays at 9 GiB when the host is idle, until the confirmed
`vm-reconfigure.yml` below resolves `auto` again. A host that cannot give the
image its minimum refuses the creation or the start.

`arch-dev-vfio` still has both reviewed profiles for a run that wants a fixed
size: `-e guest_resource_profile=balanced` is 8 GiB and
`-e guest_resource_profile=heavy` is 16 GiB, on any host. A fixed size that
does not fit is refused, as before. The two gaming specs have no reviewed
profile, so a run that names one for them is refused.

The selected profile, or the absence of one, is written into managed VM state.
Validation therefore refuses a later run that silently selects different
resources.

Existing domains change profiles only while shut off through the explicit,
exactly confirmed reconfiguration transaction. It preserves the disk, UUID,
MAC, NVRAM and guest contents, resolves the new RAM allocation against the live
host budget, validates the target XML, and rolls the previous definition back
if the final contract does not validate:

```bash
ansible-playbook -K playbooks/vm-reconfigure.yml \
  -e guest_spec=vm-specs/arch-dev-vfio.yml \
  -e guest_confirm_reconfigure=arch-dev-vfio
```

An `arch-dev-vfio` created while its spec still said `heavy` is recorded with
that profile and a fixed 16 GiB. The spec no longer names it, so every later
lifecycle run without a profile is refused until that command has run once:
it records the Machine without a profile and with the automatic size the host
gives at that moment. To keep the fixed 16 GiB instead, give
`-e guest_resource_profile=heavy` to every lifecycle command for that Machine.

The reconfiguration needs the Machine shut off, and a managed shutdown
validates the recorded profile like every other lifecycle run. A Machine that
is still running is therefore shut down first with the profile it was given:

```bash
ansible-playbook -K playbooks/vm-shutdown.yml \
  -e guest_spec=vm-specs/arch-dev-vfio.yml \
  -e guest_resource_profile=heavy
```

The shell's managed actions (start, shutdown, reboot, forced stop, power cycle
and reset) name the spec and never a profile. A Machine kept at `heavy` is
refused by each of them: it is started and stopped from the command line only.

One redefinition needs no confirmation
([ADR 0007](adr/0007-memory-budget-policy.md)): a managed start that finds
less room than an automatic (`memory_mb: auto`) Machine has recorded reduces
it through this same transaction, with the same profile and vCPUs, and says
both sizes and which limit decided: the memory available now, what other
virtual machines hold or reserve, or the profile's automatic maximum. The
definition is rendered again from the current device contract, but a network
cable unplugged in the saved definition (`virsh domif-setlink --config`)
stays unplugged, here and in the confirmed command above. A start
never raises the size, and a fixed size is refused instead of changed; the
confirmed command above resolves `auto` again. A size the receipt does not
record as automatic counts as fixed, whatever the spec says today. The
`--check` prediction of a start that would reduce a Machine runs this
transaction up to its own prediction, in a private directory under `/run`
that it removes: a pending disk expansion, or a saved definition that is
not the inactive domain's, refuses the prediction as it would the start.
`vm-power-cycle.yml` reaches the same check only after its forced stop: a
fixed-size Machine that no longer fits then stays shut off with the refusal,
and an automatic one can come back smaller.

A managed start, and its `--check` prediction, read the memory available
while holding the capacity start lock and, for a GPU Machine, the GPU start
lock: the empty directories `capacity.lock` and `gpu.lock` in
`/run/hyperlab-guest-locks`, removed when the run ends. So a prediction
writes that much host state. A run killed in between, a prediction included,
leaves a lock behind that refuses later starts until the next reboot, which
clears it. To start again before that, while no start is running, remove it
with `rmdir`, which refuses anything that is not an empty directory.

Disk growth stays a separate irreversible transaction and must run before
resource reconfiguration when both the checked-in disk size and profile change:

```bash
ansible-playbook -K playbooks/vm-resize-disk.yml \
  -e guest_spec=vm-specs/arch-dev-vfio.yml \
  -e guest_resource_profile=balanced \
  -e guest_confirm_resize=arch-dev-vfio
```

The explicit source-profile override keeps disk expansion bound to the
currently committed profile. The subsequent offline reconfiguration commits
the target the run asks for, the spec's automatic size or a profile named
with `-e guest_resource_profile=`, and refreshes the managed device contract.

## Service lifecycle

1. `network-domains.yml` reconciles the five network identities.
2. `service-register.yml` reserves service identity, lease and inactive RAM.
3. `service-validate.yml` checks the committed registration without changing it.
4. `vm-create.yml` creates the registered service VM from its checked-in spec.
5. `jellyfin.yml` configures the reference application inside that guest.
6. `service-backup.yml` and `service-restore.yml` perform offline recovery.
7. `service-delete-backup.yml` removes only one exactly confirmed owned backup.
8. `service-unregister.yml` releases an exactly confirmed inactive service.

Unregister, restore, backup deletion and forced VM actions require exact
confirmations. The reason is ownership: automation may remove only state whose
identity is unambiguous.

## Developer and validation tools

- `guest-arch-hyprland.yml` builds the reusable Arch Hyprland workstation.
- `guest-arch-dev.yml` adds the development stack to that workstation.
- `guest-gpu-nvidia.yml` is the narrow post-passthrough NVIDIA driver target.
- `guest-gaming-telemetry.yml` installs MangoHud, the vkmark Vulkan workload
  and the HyperLab percentile parser without changing performance policy.
- `guest-looking-glass-linux.yml` builds the pinned experimental PipeWire sender
  but never starts or enables it. It applies nothing else (no package upgrade,
  no kernel change), records the built binary's digest in the sender's stamp,
  and refuses a Machine whose running kernel has no build tree.
- `guest-arch-dev-vfio.yml` assembles the full accelerated development guest,
  but refuses to install the driver until an NVIDIA PCI function is visible.
  Its boundary and remaining hardware gates are documented in
  [`arch-dev-acceleration.md`](arch-dev-acceleration.md); the ordered Nitro campaign is in
  [`nitro-arch-dev-vfio-campaign.md`](nitro-arch-dev-vfio-campaign.md).
- `dev.yml` remains a compatibility entrypoint for `guest-arch-dev.yml`.
- `./verify.sh` mirrors the full CI discovery locally.
- `tests/render.yml` verifies generated configuration without touching the host.

The release campaign uses the frozen exact commits documented in
[`roadmap.md`](roadmap.md).

## Private guest wallpaper injection

`guest-visual-assets.yml` is an explicit guest-only transaction. It accepts one
HTTPS bundle URL and its reviewed SHA-256 digest. The controller downloads the
bundle below its runtime directory, copies it into private guest staging,
validates every manifest path and image digest, installs the four theme pools,
and removes both temporary copies even when installation fails.

No wallpaper binary is committed to this repository or retained on the physical
host. The installed guest keeps between one and twenty sequential PNG files per
surface (`01.png` through `20.png`). Every theme must provide separate desktop
and lockscreen content; the generated bootstrap images remain offline fallbacks.

The bundle root contains `guest-wallpapers.v1.yml` and this layout:

```text
wallpapers/<theme>/desktop/NN.png
wallpapers/<theme>/lockscreen/NN.png
```

Apply only after `guest-arch-hyprland.yml` has landed:

```bash
ansible-playbook -i inventory.ini playbooks/guest-visual-assets.yml \
  -e guest_visual_assets_bundle_url=https://assets.example/private.tar.zst \
  -e guest_visual_assets_bundle_sha256=<reviewed-lowercase-sha256>
```
