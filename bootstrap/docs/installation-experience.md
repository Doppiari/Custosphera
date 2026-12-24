# Custosphera installation experience

## Vertical slice

Use Linux with Python 3 and util-linux. The graphical preview uses GTK 4.10+ and PyGObject
and runs directly on Wayland or on an X11 desktop. The CLI works without them.
From a checkout the planner reads the laptop profiles from
`group_vars/all/hardware.yml` and needs PyYAML for that (`python-yaml` on
Arch). Without it no computer is supported: every plan reports
`profiles_unreadable` and every review is refused. The live medium carries
the profiles as JSON and needs no parser. From this checkout:

```bash
python3 -B tools/installation_plan.py --observe
python3 -B tools/installation_plan.py --source iso --profile standard-workstation
python3 -B tools/installation_plan.py --diagnostics
python3 -B tools/installation_plan.py --validate-plan < /path/to/preview.json
bash bootstrap --preflight-plan < /path/to/preview.json
bash bootstrap --preview-partitions < /path/to/preview.json
python3 -B tools/installation_plan.py --gui
python3 -B -m unittest discover -s tests -p test_installation_plan.py
```

Discovery uses read-only EFI variables, sysfs and the lsblk device tree. It
keeps observed CPU, memory, PCI and IOMMU membership, firmware, KVM, peripheral
presence and disk layout facts separate from decisions. The JSON manifest and
plan are versioned at 5. Exported observations omit serial numbers, UUIDs, mount
names, MAC addresses and credentials. Current missing sources include actual
GPU display ownership and reset validation, individual firmware guidance,
Windows installation identification and boot trust. Treat even a disk with an
empty observed layout as unverified. Plans cannot authorize execution.

Both frontends use the same plan function. The GUI adds Italian/English
labels, profile and detected disk choices, a readable plan and explicit JSON
export to a new file. Selecting a disk exposes its observed partitions, sizes,
filesystem types and EFI markers. Active mounts, device mappings and encryption
are called out when observed. RAM disks are omitted from the dedicated disk
list. The kernel attachment sequence is required for installation. It detects
replacement behind the same device path during the same boot.

The planner reads the EFI partition size from `bash installer --describe-storage`.
That read-only command uses the same value as the actual partition operation.
A disk that cannot hold the EFI partition and 3 GiB more, for the partition
tables and the encrypted system, is reported as unsupported. The 3 GiB come
from the 4 GiB disk on which `tests/vm-pipeline-test` builds that layout,
the smallest it has been built on; the test flag never lowers them. For a vacant disk with no observed storage findings,
the graphical preview shows the proposed EFI allocation and the encrypted
Btrfs system partition. Larger disks still need the complete storage and
installation checks.

The GUI re-scans after the destination is chosen and validates the displayed plan
before writing. On drift it updates the preview, clears a changed disk selection
and asks for another review. The previous report stays on disk. Earlier plan
versions need a fresh scan and export. The same check is available through
`--validate-plan`. Export Diagnostics includes the fresh sanitized observation
and plan for local review. The two paths, a clean ISO and existing Arch conversion,
have separate storage boundaries. Advanced isolation, safe graphics, keyboard
layout, network setup, onboarding, checkpoints, diagnostics and recovery
remain implementation gates. Preserve the existing bootstrap runtime.
A future authorized executor must validate the exact disk and refreshed layout
before an irreversible stage and use the existing bootstrap and stage-2 guards.
Start VM-based acceptance with disposable disks. No run through this preview
modifies a target or tries a firmware operation.

**Check bootstrap target** reviews the chosen disk against a fresh scan. The
bootstrap also accepts the exported plan through `--preflight-plan`. Its
entrypoint verifies 64-bit UEFI, then returns a JSON review for an unchanged
dedicated disk with a verified attachment and sufficient space for the
partition layout. The report keeps execution authorization off.
`--preview-partitions` then calls the bootstrap's actual GPT command with
`sgdisk --pretend`, after checking that the attachment sequence still matches.
The result includes the proposed EFI and root partitions. Use an account with
read access to the selected block device for this optional check.

The bootstrap and installer can report progress to a supervising application
through a separate file descriptor. Set `CUSTOSPHERA_INSTALL_EVENTS=1` and
give the process writable descriptor 3. Each JSON line records a stage,
`started`, `completed` or `failed`, and its exit code. The channel omits
arguments and credential input. With `--reviewed-plan`, the terminal checks
the exact disk confirmation and matching LUKS passphrase before rechecking
the selected attachment and partitioning. Add `--single-disk` to keep VM
storage on the root disk and skip the optional second-disk prompt. The
default dry run still governs
execution. A successful `sign-boot-files` stage
describes the boot file operation. Firmware key enrollment remains separate.

The preview also ran under Cage and Wayland as an unprivileged user in a UEFI
guest. The retained development ISO supplied the boot environment and a separate
read-only CD supplied the candidate and packages from the pinned Arch snapshot.
Pacman required valid signatures for all packages. Adding the packages to the
live overlay required more space than the retained media provides by default.
A single optical development image then reached the GTK preview in UEFI
without an interactive login. The test guest's disk image retained its hash.
Graphical execution with explicit disk authorization, stage-2 provisioning and
the installed desktop boot remain open.

## Supported computers

The installer decides whether it supports a computer before any page that
leads to a disk, and again right before the first write. `hardware_support`
in `tools/installation_plan.py` gives the answer and every reason for a
refusal; the plan carries it as the `supported-computer` capability, and
`review_bootstrap` refuses a plan without it. So the terminal's
`--reviewed-plan` path stops before partitioning too. `bootstrap` started
without a plan does not run this check: it stays the expert route. The
plan for converting an existing Arch system applies only the laptop,
processor and memory checks below: its own disk is in use, its Secure Boot
may be on, and that path authorizes nothing. What is
accepted, and what each rule excludes, is recorded in
[ADR 0081](../../docs/adr/0081-installer-supports-reviewed-laptops-only.md)
(proposed).

| Check | Accepted |
| --- | --- |
| Laptop | Exactly one profile of `group_vars/all/hardware.yml` that passes a GPU through has all its `vfio_ids` on the PCI bus, each once |
| Firmware | 64-bit UEFI with Secure Boot off. The new system signs its boot files with its own keys, which the firmware learns only after the installation; an unreadable state is refused |
| Memory | At least 8 GiB as the system sees it (`MemTotal`), the limit `hyperlabctl doctor --hardware` applies. A computer sold with 8 GB shows less and is refused |
| Disk | An internal disk of at least 120 GB (120 × 10⁹ bytes): the 1 GiB EFI partition, the host, and the 100 GiB disk floor of the workstation Template |

The processor must be x86-64 with virtualization enabled. The installer
reads the UEFI width from `fw_platform_size`. It refuses an incomplete PCI
scan even if it already found a matching laptop. Every device needs a
readable vendor and product ID, each in the form `0x` and four hex digits.
A device may sit in a PCI domain above `ffff`, which the kernel writes with
more than four digits.

Only writable, non-removable NVMe, SATA, ATA and VirtIO disks with known
transport and attachment count toward the minimum. The live medium, disks
in use and disks with unknown eligibility cannot satisfy the requirement.
The selected disk must independently meet the minimum. A USB disk, an SD
card or eMMC is never offered, whatever it says about being removable.

The refusal page has two titles. "Questo computer non è supportato" is
shown when at least one reason is a fact about the computer: the laptop,
the firmware mode, Secure Boot on, the processor, too little memory or too
small a disk. When every reason is something the installer could not read
(the UEFI width, the Secure Boot state, the memory size, the PCI devices,
the profile list, its own partition layout, or a free internal disk whose
attachment it can verify) the title is "Non riesco a controllare questo
computer". A supported laptop with its disk still mounted after a failed
attempt, or started from a damaged stick, sees that one. The reasons, the
advice and the absence of any step are the same under both. The page says
that this check wrote nothing, and promises nothing about the data on the
disk: the live session opens the installer again when it exits, and the new
one cannot know whether an earlier one had begun to erase.

The erase checkbox refers to the plan shown on the summary page. A fresh
scan must match that plan before any signature is erased. Confirmation
permits an existing layout, including encrypted data. All other storage
findings block the operation. The final disk listing must still have the
same attachment number, capacity and partition paths, sizes and offsets.
The kernel keeps that number on the whole disk only, so it is read from the
disk's own row, and each partition must name the disk as its parent. A
partition row may repeat the number and may never carry another one. A
test runs this system's `lsblk` over a sysfs tree written that way.
A failed check requires a fresh selection and confirmation. After erasure,
the bootstrap review requires an empty disk with the same attachment,
capacity and EFI allocation.

A storage reading must say each thing once. A repeated key in what `lsblk`
or the installer's own layout answers, or a device path listed twice, makes
the reading unusable, in the planner and in the final listing. One repeat is
accepted, because `lsblk --tree` prints it by itself: a device over several
others (RAID, LVM, bcache) appears, identical, under each of them. Those
disks are in use, so none of them can be chosen; the other disks stay
readable.

Right before the first write the worker also asks the bootstrap's own guard,
`installer --check-idle`, whether a run could start: nothing mounted at or
under `/mnt`, no open `cryptroot` or `cryptvm`, and a mount list that can be
read. The bootstrap repeats that check, but in the guided installer it runs
after the erase. A refusal writes nothing and shows the commands that
release what is in use. The guided installer releases nothing it finds
there, and nothing after a failed bootstrap either: the bootstrap's exit
cleanup undoes what that run recorded as its own.

A disk scan may still be running when the summary opens. When its answer
arrives there, the summary is drawn again from the new reading with the
box empty, so a tick on the screen is always one that counts. The chosen
disk is kept only if the new reading of it is the same in every field
(attachment number, size, partitions, use): any difference, even at the
same path, drops the choice and the tick and opens the disk step with
"Il disco scelto è cambiato: sceglilo di nuovo.". A scan that fails does
the same and lists no disk until a scan succeeds. Passwords and the
passphrase are emptied, in the answers and on the screen, when the
computer is refused and when an installation starts, so Retry asks for
them again.

The laptop rule exists once, in
`roles/hardware_probe/files/host_profiles.py`. `hardware_probe`
runs it through its filters at the first start and the planner loads the
same file. Both open it without following a link and run the bytes they
checked; it is not in `filter_plugins/`, which Ansible loads by name.
The live system has neither Ansible nor a YAML parser, so the image build
copies the rule and exports the profiles as JSON
(`iso/live-installer/platform-files.py`); the image writer derives both
again from the bundle it embeds and refuses staged files that differ. Both
first clone the bundle's bytes into an empty repository of their own, as
the new system does after the erase, and read the policy there. The
rule and data must be regular files under real directories, from one source. Duplicate keys invalidate
the entire policy, including at the first start where the probe checks the
original YAML before accepting the values Ansible loaded. Profiles given
through extra or host variables differ from that file and are refused
there: the installer could not have seen them. A laptop needs
two distinct PCI IDs for its GPU and audio. The explicit no-passthrough
profile must disable passthrough with a boolean and name no IDs.
`tests/installer_hardware_contract.py` at the repository root changes the
profiles and checks that the probe, the planner in a checkout and the planner
on the medium all follow. `tests/installer_refusal_contract.py` beside it
runs the installer's own tests with the platform's checks, apart from the
two that need the artwork an export leaves out.

### The test flag

A virtual machine is never a supported laptop. For tests there, the kernel
command line can carry `custosphera.unsupported=test` as one unquoted
argument. Repetitions, conflicting values and ambiguous quoting disable
the override. Text inside another option's quoted value cannot activate it.

Test mode allows an unknown or incomplete laptop match, Secure Boot on
or unreadable, and known memory or disk sizes below the minimums. An
unreadable Secure Boot state is the one failed reading it waives: test
mode already accepts Secure Boot on. Every
page keeps the red line "Modalità di prova: hardware non supportato".
The plan records `test_override: true`, and so does the review of the
target, with the reasons it waived: those of the computer, and the size of
the reviewed disk when that one is below the minimum beside a larger disk.
Every review mode of the planner, the
one `bootstrap --reviewed-plan` reads its disk from included, then prints
a `TEST MODE` line on stderr that names them; stdout keeps its answer. The profile policy must still be
readable and valid, PCI discovery complete and the processor and 64-bit
UEFI checks successful. A missing memory reading, ambiguous match or
repeated device stops installation, a repeated device also when another
one of the laptop is missing. Repeats are looked for among the devices of
the laptop that matched; when none matched completely, among those of
every laptop in the list. Once one laptop is complete, a
device of another laptop, even twice, changes nothing, as at the first
start. The same disk checks and confirmation
apply, including the 3 GiB beyond the EFI partition. The
[live installer notes](../iso/live-installer/README.md#testing-in-a-virtual-machine)
say how to set the flag. The first start keeps its own check: in a virtual
machine it still needs `host_profile: no-gpu-passthrough`.

## Predator evidence and requirements

The evidence repository records verified component behavior for the RTX 3070
power-management quirk and leaves the full pipeline pending. Use
`arch-hypervisor-lab/hardware/compatibility.yml` and
`problems/gpu-freeze-power-management.md` there. The latter records display
freezes after guest exit and the verified `pcie_port_pm=off` workaround for
that configuration. Preserve the effective kernel-command-line check and
require a recovered host display after guest shutdown. Do not copy all the
historic boot parameters into generic profiles.

[Release gates](release-gates.md) require the same frozen pair as Nitro and
the separately encrypted dedicated VM store. Check both device identities
and keyfile unlock order, measure mount identity and refuse stage-2 writes if
the handoff differs. The existing Bats producer/consumer mutation tests cover
drift. The new planner tests protect observed partitions, encrypted volumes,
unobserved disk paths and unknown firmware facts. Inspect a preservation path
and BitLocker recovery prerequisites separately before any dual-boot claim.

No sanitized record from the inspected sources proves a complete Predator
install or independently reproduces a package download, driver initialization,
or Secure Boot failure from the recent installation attempt. Keep the
reference gates pending. Future diagnostic exports should capture the failed
stage, package-verification status and available recovery path without uploading.

## Upstream reuse matrix

The listed trees were cloned for source inspection. Commit dates are the last
commit in the examined revision, not a maintenance guarantee. Upstream code
was not executed. No new upstream code is copied into the preview.

| Source and examined commit | Licence and inspected behavior | Decision and verification |
| --- | --- | --- |
| [archinstall](https://github.com/archlinux/archinstall) `2c25540ad56b23922b9bbf44320b3154c0ecfd15` (2026-10-03) | GPLv3 text. `archinstall/lib/disk/device_handler.py`, disk menu and partitioning classes inspect block devices and tie partition commands to layouts. These also own actual execution. | Use as reference for disk-tree and installer interaction. Keep the existing bootstrap's destructive boundary. Test mounted/live disk and layout drift against virtual fixtures. |
| [archiso](https://github.com/archlinux/archiso) `8e3ead17e1e5cfde503534d23be918b8787d3dd3` (2026-10-31) | GPLv3 text. `archiso/mkarchiso` and releng provide image assembly, boot modes and live defaults. | Retain the already vendored, origin-tracked profile and pinned pipeline. Verify reproducibility, admission, signing and physical UEFI boot. |
| [Calamares](https://github.com/calamares/calamares) `95aa33fd2f0ea6f081fe604fb84eb829fc806d86` (2025-05-06) | Per-file licensing. The reviewed GPL-3.0-or-later partition view presents the actual partition jobs. Framework contains native partition and job execution. | Reuse the preview and job-sequencing pattern. Compare a future native Qt/QML client with an adapter before choosing distribution UI. The native GTK preview uses the same planner as the CLI. |
| [quickpassthrough](https://github.com/HikariKnight/quickpassthrough) `f8e0ae3a59c8ea34e223afbcbf3289be5a4e073e` (2026-07-11) | MIT, HikariKnight. Go IOMMU helper and asset downloader use release discovery and checksum assets. Its configuration path governs its own GPU binding. | Retain current Custosphera policy. Compare device/topology summaries against read-only source evidence. Avoid new release-time executable downloads in discovery. |
| [AutoVirt](https://github.com/Scrut1ny/AutoVirt) `1721292cfb1a3f729cfde2ff07838d6fada64f04` (2026-11-11) | GPLv3 text. `modules/vfio.sh` inspects IOMMU group membership and rewrites modprobe and bootloader config. | Useful examples for group refusal and recovery tests. Keep the existing reviewed role and selected physical device plan. |
| [single-gpu-passthrough](https://github.com/joeknock90/single-gpu-passthrough) `1be6d0c16e0b160bacb5264178afe1178bd960fc` (2024-01-18) | No root redistribution licence found in the examined tree. Example start/revert scripts detach the host display stack. | Design reference only. Keep host management available, require separate single-GPU acceptance. |
| [risingprism](https://gitlab.com/risingprismtv/single-gpu-passthrough) `fa22cf6c0a5f5aba0c2fbb8c888a6821ad7154d3` (2023-07-07) | GPLv3 text. Startup/teardown hooks stop the display manager, unload drivers and rebind devices. | Treat forced display teardown as a separate risk scenario. No import or default binding. |
| [EndeavourOS development overview](https://github.com/endeavouros-team/EndeavourOS-Development) `e4d43eeef5337fd7122a8a6a4e954de9868bc1d7` (2026-11-26) | Overview and images, no root redistribution licence found in the reviewed tree. Covers live session and online/offline installer choice. | Workflow reference only. Use consistent user-visible installation entry points while preserving independent storage and validation boundaries. |

[Libvirt domain capabilities](https://libvirt.org/formatdomaincaps.html#guest-firmware)
show a firmware implementation and enrolled keys separately. An OVMF loader
being available is insufficient evidence of an enforced guest boot chain.
[Libvirt hostdev configuration](https://libvirt.org/formatdomain.html#host-device-assignment)
addresses physical PCI devices and can detach them when managed. Keep
Custosphera's reviewed physical device selection and ownership checks before
emitting hostdev XML. Confirm real reset and host recovery on qualified hardware.
Before copying any upstream source, verify the exact file notices, copyright
and compatibility.
