# Custosphera by Doppiari — encrypted host installer

[Licensing](LICENSING.md) · [Names and logos](TRADEMARKS.md)

[Development entry point](DEVELOPMENT.md)

![lint](https://github.com/Doppiari/Custosphera/actions/workflows/bootstrap-component.yml/badge.svg)

A minimal, test-driven Arch Linux bootstrap written in Bash.

**Target stack:** LUKS2/argon2id · Btrfs subvolumes · systemd-boot ·
`sd-encrypt` mkinitcpio hooks · Secure Boot keys through `sbctl` ·
`linux-hardened` · zram, with no swap partition.

**The host it produces:** TTY only: no GPU driver, Bluetooth or desktop. Its
first job is to fetch
the platform at the root of
[Custosphera](https://github.com/Doppiari/Custosphera) and become the
hypervisor lab. `iwd`, `systemd-networkd`,
`systemd-resolved`, Git and Ansible are installed and enabled before hand-off.

> **Status: Nitro host path validated; release evidence still pending.** The
> complete local verifier, disposable two-loop-device storage gate and
> bootstrap-to-stage-2 host path have been exercised on the Nitro 5. A stable
> release still requires frozen clean-install evidence on Nitro and Predator.

## Entrypoints

`bootstrap` is the complete public entrypoint. It runs the tested `installer`
engine and then verifies the mounted VM store and writes the versioned stage-2
contract. Invoke it explicitly with Bash so the command is independent of the
checkout's executable-bit preservation. `installer` remains an internal,
sourceable engine for fine-grained unit tests; using it directly omits the final
Ansible hand-off contract.

### Graphical installation

On the [development medium](iso/live-installer/README.md) the guided
installer (`tools/installation_plan.py --installer`, GTK 4, Italian and
English) opens full screen as root with `CUSTOSPHERA_LIVE=1`. Before any step it checks
that this is a computer Custosphera supports: one of the laptops in
`group_vars/all/hardware.yml`, recognised by the same rule as the first
start, with 64-bit UEFI, Secure Boot off, virtualization enabled and the
[minimum memory and disk](docs/installation-experience.md#supported-computers).
On any other computer it shows one page, "Questo computer non è supportato",
with the reasons and what to do, and no step that leads to a disk. When it
could only not finish a check, for example because the disk is in use, the
same page is titled "Non riesco a controllare questo computer". On a
supported one a sidebar shows six steps:

1. **Welcome**: language, and the UEFI, virtualization and memory checks.
2. **Connection**: the Internet state, refreshed every few seconds, and the
   Wi-Fi networks iwd sees, strongest first, with signal, lock and the
   connected one. It switches a turned-off adapter on (`rfkill`, iwd
   `Powered`), asks a password only for the chosen network and forgets it if
   the connection fails.
3. **Disk**: every internal disk with model, size, bus and what it holds
   (empty, Windows, Linux, encrypted data). Mounted disks and the installer's
   own stick cannot be chosen, nor can a disk below the minimum.
4. **Account and encryption**: user name, password (also root's unless
   chosen otherwise) and the disk passphrase, printable ASCII and at least 8
   characters because the start-up prompt reads it through the console
   keymap, with a strength guide.
5. **Summary**: what will happen, a warning naming the disk, and a box to
   tick ("everything on this disk will be erased") that enables Install.
6. **Installation** checks the computer and the confirmed disk's attachment,
   capacity and partitions again. A change requires a new selection and
   confirmation. If the disk holds data, the installer erases it and
   verifies that the same disk is now empty. Then
   `bootstrap --reviewed-plan PLAN --single-disk` runs with the answers on
   standard input, never in an argument or the environment. Progress follows
   the stage events on descriptor 3 and pacman's package counts. At the end
   the repository is cloned into the new user's `~/Custosphera`, a Wi-Fi
   network joined here is copied to the new system, the first start is left
   enabled (below) and the target is unmounted. The untracked
   `group_vars/all/zz-local-identity.yml` names that checkout for the desktop
   roles (their default is the reference laptop's path) and, when the
   repository names another administrator, the chosen account. `bootctl install` leaves the
   firmware's variables alone inside `arch-chroot`, so the installer adds the
   "Custosphera" boot entry (the signed `systemd-boot` on the new ESP) first
   in `BootOrder`, and **Restart now** sets the one-time `BootNext` to it:
   the stick can stay plugged in.
7. **First start** (`tools/first_boot.py`, `custosphera-first-boot.service`):
   after the disk passphrase it waits for the network, then runs
   `preflight.yml`, `v1-host.yml` and `v1-host.yml` again as root from
   `~/Custosphera`, full screen under `cage` with the phases, the current
   task and the log, and restarts into the Hyprland login (Sway stays the
   second choice). A failure shows Ansible's reason with **Try again** and
   **Go to login**, and runs again at the next start until it succeeds; the
   log is `/var/log/custosphera-first-boot.log`. Without a window the
   progress is printed on tty1. `~/PRIMI-PASSI.md` repeats the manual
   commands.

The layout is drawn for 1366x768 and scales from 0.75 to 2 with the screen,
because the live session has no output scaling of its own.

The planner (`--gui`) stays a read-only review of firmware, virtualization
and disks on any desktop. The account step creates the user in `wheel` with a
sudo rule checked by `visudo`; on the terminal route, root's password is still
asked interactively. `tools/installation_run.py` holds the execution path,
`tools/installation_wizard.py` the guided pages;
`tests/test_installation_run.py` drives the first against a fake bootstrap and
`tests/test_installation_wizard.py` covers the iwd client and the
presentation rules. `tests/test_installation_support.py` covers which
computers are accepted, and `tests/test_installation_refusal.py` presses
every button of the refusal page and fails on any call that could write to a
disk.

## Safety principles

- `DRY_RUN=1` is the default. Partitioning uses `sgdisk --pretend` and writes
  nothing until the operator explicitly sets `DRY_RUN=0`.
- On the terminal routes (`bootstrap`, `bootstrap --reviewed-plan`) every
  selected disk requires the full device path to be retyped. The guided
  installer asks instead for the tick on its summary, which names the disk,
  and types the path back to the bootstrap itself. The live Archiso medium
  is refused.
- The primary disk is removed from the optional VM-disk menu; it cannot be
  selected twice.
- Partitions are resolved through GPT partlabels, never by concatenating
  `sda1`/`nvme0n1p1` names.
- A two-disk installation is accepted only after `cryptvm` is mounted at the
  libvirt image path, Btrfs filesystem root `/` is observed and the empty
  directory carries `+C`.
- The stage-2 contract is written only after those post-conditions pass.
- The disposable two-loop gate reaps stale state only after proving that a
  mapper belongs to one of its `/tmp/bootstrap-{root,vm}.*` sparse fixtures.
  Any other existing `cryptroot` or `cryptvm` is refused and never closed.
- A teardown failure is visible and fails the gate; cleanup is part of the
  release contract rather than a best-effort courtesy.

## Primary disk layout

```text
ARCH_ESP    1 GiB       EFI System Partition → /boot
ARCH_ROOT   remainder   LUKS2 cryptroot → Btrfs
```

Inside `cryptroot`:

```text
@             /                         root and pacman database
@home         /home                     user data
@snapshots    /.snapshots               snapshot namespace
@var_log      /var/log                  survives root rollback
@var_cache    /var/cache                package and application cache
@var_tmp      /var/tmp                  persistent temporary data
@vm           /var/lib/libvirt/images   empty +C inheritance source
```

Btrfs mount options are filesystem-wide, so the project does not claim a
per-subvolume `nodatacow` option. The enforceable VM-image contract is `chattr
+C` while the target is empty, before any qcow2 exists.

## Optional dedicated VM disk

With two disks, the second selected disk is completely dedicated to VM state:

1. GPT is replaced by one `ARCH_VM` partition;
2. the partition becomes LUKS2 mapper `cryptvm`;
3. a random key is stored inside encrypted root at
   `/etc/cryptsetup-keys.d/cryptvm.key`, mode `0400`;
4. `/etc/crypttab` binds `cryptvm` to the LUKS UUID and keyfile;
5. a fresh Btrfs filesystem is mounted at `/var/lib/libvirt/images`;
6. the root-side `@vm` fstab line is removed and replaced by `cryptvm`;
7. mapper, filesystem root, Btrfs, `+C` and emptiness are verified;
8. `/etc/privatestack/bootstrap-storage.yml` records the hand-off.

The root-side `@vm` remains empty and unmounted as a fallback. All HyperLab
content created later below `/var/lib/libvirt/images/hyperlab` therefore lives
on the dedicated encrypted disk: bases, permanent/disposable VM disks,
cloud-init, NVRAM, TPM state, snapshots, exports and service backups.

The contract is deliberately small and non-secret:

```yaml
schema_version: 1
vm_store:
  topology: dedicated-disk
  mountpoint: /var/lib/libvirt/images
  mapper: /dev/mapper/cryptvm
  fstype: btrfs
  subvolume: null
  require_nocow: true
  root_partlabel: ARCH_ROOT
  vm_partlabel: ARCH_VM
```

A single-disk installation writes the same schema with `topology: single-disk`,
mapper `/dev/mapper/cryptroot`, `subvolume: "@vm"` and `vm_partlabel: null`.

## Usage

```bash
# Inspect the complete installation plan without writing partition tables.
sudo bash bootstrap

# Apply the printed plan; this erases every explicitly confirmed target disk.
sudo env DRY_RUN=0 bash bootstrap
```

The dry run is interactive too. It asks which disk to use, for the disk
path typed back, for the root LUKS passphrase twice and, when another disk
exists, whether to dedicate it to VM storage, so that the
matching check, the one step a rehearsal can prove, is proven before a slow
real format. It never uses the passphrase and writes nothing: the only
external commands it runs are `sgdisk --pretend` and `cryptsetup --help`
(plus `cryptsetup isLuks` on an existing partition), besides read-only
probes such as `lsblk`, `findmnt` and `ping`. At its exit, the installer
and the wrapper unmount, one mount point at a time, and close only what the
same run mounted or opened, and say what they could not release; a dry run
unmounts and closes nothing. Any run, the dry run included, refuses to
start while `/mnt` or a `cryptroot`/`cryptvm` mapper is already in use, and
names the commands that release them. `sgdisk --pretend` cannot
simulate `--zap-all`, so on a disk that already holds a partition table
the printed plan shows the old partitions, sgdisk ends with "Error
encountered; not saving changes", and the dry run stops there with
"sgdisk (pretend) failed" and a non-zero exit; on a blank disk it shows the
new layout.

The real run asks, in this order (`main` in `installer`):

1. the target disk (`check_disk`);
2. the disk path typed back (`confirm_wipe`);
3. the root LUKS passphrase, twice (`encrypt_root`);
4. when another disk exists, whether to dedicate it to VM storage
   (`check_disk` again, `0` skips), and for a chosen disk its path typed
   back (`confirm_wipe`);
5. the root password of the new system, twice (`passwd` in
   `configure_system`).

The dry run asks 1 to 4 and only announces 5. Secure Boot key enrollment
remains a manual firmware step after the generated assets are reviewed.

## First boot

```bash
# Connect the new host to Wi-Fi; wired DHCP needs no iwctl command.
iwctl station wlan0 connect "YOUR-SSID"

# Verify local networking, DNS resolution and internet reachability.
ping -c1 archlinux.org

# Fetch the stage-2 automation.
git clone https://github.com/Doppiari/Custosphera hyperlab-ansible

# Enter the repository root so every relative contract path resolves correctly.
cd hyperlab-ansible

# Install the exact Ansible collections declared by stage 2.
ansible-galaxy collection install -r collections/requirements.yml

# Detect the matching hardware profile without changing the host.
ansible-playbook -K playbooks/preflight.yml

# Preview the complete host target and show the managed diff.
ansible-playbook -K playbooks/lab.yml --check --diff

# Reconcile the complete host target.
ansible-playbook -K playbooks/lab.yml

# Prove idempotence; this pass must report changed=0.
ansible-playbook -K playbooks/lab.yml

# Run the complete Stage 2 software verifier.
./verify.sh
```

The preflight validates the bootstrap contract before any HyperLab image or VM
state is created. `lab.yml` then reconciles the headless foundation, Sway, VFIO
and the Looking Glass host side. The second real apply must report `changed=0`.
Image import and VM lifecycle operations remain explicit because they create or
destroy private workload state.

## Verification

Hosted CI and local verification use the same entrypoint:

```bash
# Run syntax, lint, Bats and real sparse-file LUKS2 verification, as a
# normal user: nothing in it needs root or calls sudo.
bash verify.sh
```

That command discovers every shipped shell path and runs Bash syntax,
ShellCheck, all Bats contracts and the real sparse-file LUKS2 header gate.

The remaining storage test deliberately needs an Arch-capable throwaway VM with
device-mapper, udev and mount support:

```bash
# Exercise the destructive storage path only on two disposable loop devices.
sudo VM_TEST=1 bash tests/vm-pipeline-test
```

It uses two sparse loop devices and proves:

- root and VM LUKS2 headers;
- GPT partlabels and mapper identities;
- Btrfs root subvolumes and ESP mount;
- `+C` inheritance without a false `nodatacow` mount-option claim;
- VM-key mode `0400`;
- crypttab/fstab adoption of `cryptvm`;
- exact mounted source `/dev/mapper/cryptvm` and filesystem root `/`;
- safe reruns after a verified stale test fixture;
- final stage-2 storage contract;
- complete teardown with no mapper or loop state hidden behind ignored errors.

`test-installer` remains a narrower disposable-loop partitioning harness; it is
not a substitute for the complete two-disk gate.

Release procedure: [`docs/release-gates.md`](docs/release-gates.md).
The installer image design remains Proposed:
[`docs/adr/0001-iso-build-and-distribution.md`](docs/adr/0001-iso-build-and-distribution.md)
defines its payload, admission and signing gates. The [development profile
and interfaces](iso/README.md) are software-verified; the explicit two-build
and UEFI VM gate is separate from CI. No package is admitted and no
production key or public download exists. Physical qualification remains
pending, and the upstream live-medium route above remains available.
The local development gate produced two real images at
`a68529ba116eff385c8a545e88e72ba6e3f3284e`: their package manifests match,
their [image mismatch is diagnosed](problems/iso-build-cache-and-timestamps.md),
and the first passed a no-write UEFI VM smoke test. This is software-verified
only; both images remain unsigned and ineligible for release.
Offline regression checks also cover the exact live root shell, boot paths,
permissions and build refusals; comparison binds notices and tool versions,
and signing requires successful verification and signature-policy records.
Interesting tooling failures are indexed under
[`problems/README.md`](problems/README.md).

## Roadmap

- [x] preflight, destructive gates and stable disk selection;
- [x] LUKS2 root and Btrfs subvolume layout;
- [x] headless base, networking, systemd-boot, hardened kernel and zram;
- [x] Secure Boot key generation/signing with manual enrollment;
- [x] optional encrypted dedicated VM disk;
- [x] verified stage-2 storage contract for single- and two-disk layouts;
- [x] one local/hosted verification entrypoint;
- [x] unsigned development image interfaces and real build/UEFI VM gate, software-verified;
- [ ] physical installer-image boot on Nitro and Predator;
- [x] two-loop-device release gate implemented;
- [x] safe rerun and visible teardown contract implemented;
- [x] complete two-loop-device PASS evidence from the disposable Arch VM;
- [x] Nitro bootstrap-to-stage-2 host-path evidence;
- [ ] Nitro clean-install evidence on the frozen release candidate;
- [ ] Predator clean-install and portability evidence on the same candidate.

## Project context

Bootstrap builds the encrypted base. The [platform root](../README.md)
reconciles the host and manages Machine and service lifecycle.
The [evidence component](../evidence/README.md) records architecture and
sanitized hardware observations.

## Security and contributing

- [`SECURITY.md`](SECURITY.md): how to report a vulnerability privately,
  and what never to send.
- [`docs/threat-model.md`](docs/threat-model.md): what the installer
  protects, what it trusts and what it does not do; Secure Boot enrollment
  is manual and the initramfs is not signed.
- [`CONTRIBUTING.md`](CONTRIBUTING.md): set-up, verification, the
  throwaway-VM rule for the destructive gates, and source and rights
  information.

## Author

[importriri](https://github.com/importriri) is the author and maintainer.

## License

Original work here is available under [GPL-3.0-or-later](LICENSE), as in the
rest of the Custosphera repository; see [`LICENSING.md`](LICENSING.md).

The origin of every tracked file and the licences of everything the
installer fetches: [`docs/third-party-licences.md`](docs/third-party-licences.md).
