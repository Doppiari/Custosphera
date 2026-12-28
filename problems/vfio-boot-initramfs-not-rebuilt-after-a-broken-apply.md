# A failed apply could leave the VFIO default with an old initramfs

Author: [importriri](https://github.com/importriri).

Status: corrected in `roles/vfio_boot` and covered by
`tests/vfio_boot_rebuild_contract.py`. Found by reading the role on
2026-12-25. Hardware verification remains open on Nitro and Predator.

## Symptom

On a first apply the boot menu could select VFIO by default while the
initramfs still lacked the setting that loads the VFIO modules early.
Running the same play again could report no change.

## Cause

Installing `/etc/mkinitcpio.conf.d/10-vfio.conf` notified a handler to
run `mkinitcpio -P` at the end of the play. The role then changed
`loader.conf` and removed the installer's entry. If a later task in
`playbooks/foundation.yml` failed, Ansible dropped the handler. On the
next run the installed file already matched, so the copy had no reason
to notify the handler again. A failed rebuild had the same retry problem.

## Fix

After the copy, the role checks every image named by an active preset.
It runs `mkinitcpio -P` immediately if the copy changed, an image is
missing or older than the drop-in, or a previous rebuild did not finish.
Only then can it change the default and retire the installer's entry.

The existing hooks check reads presets as data. With `--images` it also
lists the image and unified kernel image paths for each name in
`PRESETS`. It refuses paths it cannot determine before the first boot
write. An inactive fallback image does not trigger a rebuild.

The vfat ESP stores modification times in two-second steps. The role
rounds the drop-in time down to the same boundary. An image at that
boundary counts as current, even if it was written a fraction earlier.

A failed command can leave a newly written image. Before the command the
role creates an empty, root-owned marker with mode `0600` at
`/etc/mkinitcpio.conf.d/10-vfio.rebuild`. It falls outside the `*.conf`
pattern and stays until the command succeeds. A retry therefore works
even when all image times look current. Check mode reports the reasons
for a rebuild and leaves the marker and images alone.

## Regression proof

The contract runs the role's rebuild and loader tasks against a temporary
tree. A stand-in records its arguments and the state of the boot entries
at each call. The test cuts one run immediately after the copy and makes
the command fail both before and after writing images. In each case the
next run rebuilds before changing the default, and the following run
reports `changed=0`. The time tests cover both sides of a two-second
boundary and a missing image. See [the mutations](../tests/MUTATIONS.md).

## Not covered

The fixture builds no real initramfs. The role checks timestamps and the
last rebuild result, so it cannot detect incorrect image contents or
undo a partial image write. The nested lab skips the role on its host
without GPU passthrough ([ADR 0052](../docs/adr/0052-host-without-gpu-passthrough.md)).
