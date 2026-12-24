# The browser's memory-only home could still reach the sealed image

Author: [importriri](https://github.com/importriri).

Status: corrected in source and covered by the disposable browser recipe
contract. The image has not been built yet, so no sealed image was affected;
the check on the candidate VM is pending.

## Symptom

None was observed: this was found by reading, before the first capture. The
recipe said that nothing the browser session writes reaches the candidate's
disk, and the capture guide asks the operator to open a page before the seal
because of it.

## Root cause

The home of the `browser` account is a tmpfs, but a tmpfs is memory, and
memory has two ways to the disk:

- the official Arch cloud image is built with a 512 MiB swap file,
  `/swap/swapfile`, enabled in `/etc/fstab`. Under memory pressure both the
  tmpfs and the browser's own memory can be written to it;
- `systemd-coredump` writes the memory of a crashed process to
  `/var/lib/systemd/coredump`.

`virt-sysprep`'s default operations delete `/var/tmp`, `/tmp` and the
journal, but neither the swap file's contents nor that directory, and the
leftover scan looks at neither.

## Fix

The home is mounted with `noswap`, the slice of the account has
`MemorySwapMax=0`, and the image stores and processes no core dump
(`Storage=none` with `ProcessSizeMax=0`: with `Storage=none` alone the dump
is still written while it is processed). The swap file itself stays for the
rest of the system. The recipe now claims only what holds: the profile, the
cache and the downloads stay off the disk, and what the account writes
elsewhere is deleted by the seal.

## Regression proof

The `2 installation` check of `tests/guest_disposable_browser_contract.py`
parses the rendered mount, slice and core dump configuration; removing any
of the four settings turns it red.
