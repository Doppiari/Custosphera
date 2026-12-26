# Development installer medium

This medium is for installing on the team's own laptops until the official
ISO carries the graphical installer in its profile. It is not signed, so it
starts only with Secure Boot off.

`build` extends a reviewed live root with:

- the 132 reviewed GTK packages and their detached signatures, which the live
  system installs with `SigLevel = Required` before anything runs;
- the bootstrap, the installer and the planner tools;
- a bundle of this repository at the commit that was built;
- what the installer needs to recognise a supported laptop before it touches a
  disk: the hardware probe's own rule, and the host profiles of
  `group_vars/all/hardware.yml` exported as JSON (`platform-files.py`).
  The build compares both sources with the regular files in the commit
  named by the bundle's HEAD and branch. Missing files, conflicting
  revisions or uncommitted changes to either input stop the build
  before the matching rule runs. So does a bundle that cannot be cloned by
  itself, because it is cut short or needs an object it does not carry: it
  is cloned into an empty repository, and the two files are read there. The
  image writer (`embed-payload.py`)
  then reads the bundle once, clones it again, derives both files from the revision
  it holds, and stops when a staged file differs, is reached through a
  link or has a second name: the image carries the bytes it derived and
  the bundle bytes it read;
- device firmware from Arch's `linux-firmware` split packages, each checked
  with `pacman-key --verify` before it is unpacked: Wi-Fi (`intel`,
  `realtek`, `mediatek`, `atheros`, `broadcom`), AMD graphics (`amdgpu`)
  and `whence`, whose `WHENCE` file states the vendors' terms. The reviewed
  live root has no firmware at all, and without it most laptop Wi-Fi cards
  never appear, so the installer would only ever see a cable.

```
build BASE.pseudo BASE.iso PACKAGES-DIR OUT-DIR FIRMWARE-DIR [--unsupported-test]
```

FIRMWARE-DIR holds exactly one version of each of those seven packages with
its `.sig`; pacman's cache (`/var/cache/pacman/pkg`) of an up-to-date Arch
machine has them. They add about 270 MB. The medium is for the team's own
machines: carrying firmware here does not settle its redistribution terms
for a published ISO (U2 in
[third-party-licences.md](../../docs/third-party-licences.md)).

It also renames the boot menu entry to Custosphera and starts the kernel
quietly, so the screen goes from the menu to the installer. The entry lives
in the EFI partition appended to the image; `esp-file.py` rewrites that one
file inside its existing clusters, so no FAT tool is needed and every other
byte of the partition stays the same.

## Testing in a virtual machine

The installer refuses a computer that is not a
[supported laptop](../../docs/installation-experience.md#supported-computers),
and a virtual machine is not one. To test there, the kernel must start with
`custosphera.unsupported=test`:

- `build … --unsupported-test` makes a medium whose only boot entry carries
  the flag. The entry is named "Custosphera - PROVA, hardware non supportato"
  and the file name says `unsupported-test`. Keep it off sticks meant for a
  real computer. Without `--unsupported-test` the entry never carries the
  flag: the build stops if the entry taken from the ISO already names it, or
  has more or fewer than one `title` and one `options` line;
- on an ordinary medium, press `e` in the boot menu and add the flag to the
  options. It lasts for that start only.

Use 64-bit UEFI with CPU virtualization and an idle, writable internal
disk, for example a VirtIO disk. `lsblk -o TRAN` must print `virtio`,
`nvme`, `sata` or `ata` for it: a disk whose bus reads empty or `usb` is
not offered, with the flag or without. Its attachment must be readable,
with at least 3 GiB left after the EFI partition. Supply the flag as one standalone
argument. A machine started without UEFI, a damaged medium or an
incomplete hardware scan still stops the installation.

Every page then shows the red line "Modalità di prova: hardware non
supportato". The first start on the new disk still runs its own check: name
`host_profile: no-gpu-passthrough` for it, as before.

## What happens at start-up

At start-up `live-install.sh` opens the guided installer
(`installation_plan.py --installer`) full screen under `cage`, as root, with
`CUSTOSPHERA_LIVE=1` and the Italian layout. The graphics card draws it
(Mesa: GLES in cage, GL in GTK) so pages stay fluid on large screens; when
the first start fails within 30 seconds the CPU draws it instead (pixman
and cairo). seatd is not bound to a
VT, so the script stops tty1's root shell and parks the console on tty7 with
its keyboard off: otherwise the keystrokes typed into the installer, the disk
passphrase included, would also reach that shell. If the installer crashes
three times in a row, the console comes back on tty1.

The installation itself is `bootstrap --reviewed-plan PLAN --single-disk`,
fed by the form on standard input (see `tools/installation_run.py`). After
it, the repository is cloned into the new user's home with a first-steps
guide, `PRIMI-PASSI.md`; the first start (`tools/first_boot.py`, copied to
`/usr/local/lib/custosphera-first-boot/` with the packages its window needs)
is enabled, and the target is unmounted. The new disk becomes the first
firmware boot entry, and restarting sets `BootNext` to it.
