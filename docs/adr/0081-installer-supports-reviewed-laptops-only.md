# ADR 0081 - The installer supports reviewed laptops and internal disks only

Status: Proposed

## Context

Until 2026-12-20 the guided installer partitioned, encrypted and installed
on any UEFI computer, and the first start then refused the ones that match
no host profile
([record](../../bootstrap/problems/installer-erased-before-knowing-the-computer.md)).
The operator decided on 2026-12-20 that the installer checks the computer
first and erases nothing on one it does not support.

[ADR 0006](0006-hardware-profile-source-of-truth.md) makes `host_profiles`
in `group_vars/all/hardware.yml` the list of laptops the platform
configures, and [ADR 0052](0052-host-without-gpu-passthrough.md) adds a
profile without GPU passthrough that is chosen by name only. Neither says
what the installer accepts, and making the installer use the same list
needed four choices the request did not spell out. Each of them refuses
something that used to pass.

## Decision

Proposed:

1. **One rule and one list, read where they were reviewed.** The matching
   rule is `roles/hardware_probe/files/host_profiles.py`. The
   first start runs it through the role's filters, which read it as the
   installer does and never from `filter_plugins/` (Ansible loads that by
   name); the installer loads the same file, from
   a checkout or from the copy the live medium carries together with the
   profiles exported as JSON. Rule and profiles must be regular files with
   one name, under real directories, from one source. At the first start
   `host_profiles` must equal the file of the checkout: a list given through
   extra or host variables is refused. *Rules out:* supporting a laptop by
   passing its profile on the command line, and a checkout whose
   `hardware.yml` is a link.
2. **A laptop profile is two distinct PCI IDs.** A profile that passes a GPU
   through names exactly the GPU and its audio function; the profile
   without passthrough says `gpu_passthrough: false` and names none. A
   duplicate key anywhere in the file invalidates all of it. *Rules out:* a
   GPU with a third function (USB controller, UCSI) handed to a Machine by
   listing it in `vfio_ids`, until the shape is widened by a later decision.
3. **Only internal disks are offered.** A disk counts, and can be chosen,
   when `lsblk` reports the transport `nvme`, `sata`, `ata` or `virtio` and
   the disk is writable, not removable, not the live medium, idle, and has a
   readable attachment number. *Rules out:* installing to a USB disk, an SD
   card or eMMC, and to any disk whose bus `lsblk` leaves empty.
4. **The test flag waives compatibility, and one failed reading only.**
   With `custosphera.unsupported=test` on the kernel command line the
   installer goes on despite an unknown or incomplete laptop match, Secure
   Boot on, and memory or disk below the minimum, with a red line on every
   page and, on the `--reviewed-plan` route, a TEST MODE line on the
   terminal that names what it waived. The one failed reading it also waives is an unreadable Secure Boot
   state: test mode already accepts Secure Boot on, so a state that is
   either on or off asks nothing more of it. It never waives a start
   without 64-bit UEFI, a processor without x86-64 or virtualization, an
   unreadable profile list, an incomplete PCI scan, an ambiguous match, a
   repeated device of the laptop that matched or, when none matched
   completely, of any laptop in the list (also beside a missing device),
   an unreadable memory size, or the disk checks, among them 3 GiB for the partition tables and the
   encrypted system after the EFI partition. *Rules out:* a BIOS-started
   test machine, and using the flag to get past a damaged medium.

The minimums are 8 GiB of memory as the system sees it, the limit
`hyperlabctl doctor --hardware` already applies, and an internal disk of
120 GB. `bootstrap` started without a plan keeps no such check: it remains
the expert route, as the bootstrap threat model says.

## Ruled out

- **A second copy of the PCI IDs in the installer.** The two checks would
  drift, and the computer the installer accepts could be the one the first
  start refuses after the disk is gone.
- **A YAML parser on the live medium.** The medium would carry one more
  package only to read two profiles; the build exports them as JSON and
  refuses when rule or profiles differ from the bundled commit.
- **Accepting any disk that is not removable.** USB enclosures commonly
  report themselves as fixed disks. The bus is the only reading that tells
  them from the laptop's own disk.
- **Letting the flag waive everything.** A test machine with an unreadable
  policy or without UEFI would install something no supported laptop ever
  runs, and the test would prove nothing about them.

## Consequences and evidence

A computer that is not a reviewed laptop sees one page with the reasons and
no path to a disk. A reviewed laptop whose check could not be completed (a
disk in use, an unreadable firmware value, a damaged medium) sees the same
page under a title that does not call it unsupported. Adding a laptop is a
change to `hardware.yml` in the repository and a new medium; nothing on a
running host or on a command line widens the list. An installation to an
external disk is not possible through the guided installer. The plan for
converting an existing Arch system is judged on the laptop, the processor
and the memory only: its own disk is in use, its Secure Boot may be on, and
that path authorizes nothing.

`tests/installer_hardware_contract.py` changes the profiles in a disposable
checkout and asks the real probe, and the planner and the guided installer
in a checkout and on the medium; `tests/installer_refusal_contract.py` runs the installer's
own tests, in which any call that partitions, formats or encrypts from the
refusal page fails. The mutations are catalogued in `tests/MUTATIONS.md`.
This is software verification. No medium was built or started for it: the
page on a real unsupported computer, the same medium going on on Nitro and
the bus its internal disk reports are hardware checks, and the Graphical
Installer box of `docs/roadmap.md` stays open.
