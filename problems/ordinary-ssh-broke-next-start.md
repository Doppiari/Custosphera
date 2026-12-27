# An ordinary ssh to a Machine broke its next start

Author: [importriri](https://github.com/importriri).

Status: corrected in source and covered by the guest inventory contract. The
physical check on the Nitro is pending.

## Symptom

On the Nitro, 2026-11-24, after a plain `ssh` to a Machine's address, the
Machine's next start failed at `Refuse duplicate SSH pins for the selected
address`.

## Root cause

The publisher pinned the Machine's Ed25519 key into the operator's own
`~/.ssh/known_hosts`. OpenSSH writes there too: with `UpdateHostKeys`, on by
default, a client that has authenticated a server also stores the server's
other host keys. The file then held `ssh-rsa` and `ecdsa` lines for the
address, and the publisher rightly refuses more than one entry, because it
cannot tell which old one to keep.

The refusal was correct; the shared file was not.

## Fix

The pins live in `~/.ssh/hyperlab_known_hosts`, which only
`vm-guest-inventory.yml` writes. The published record names it in
`UserKnownHostsFile`, and OpenSSH turns `UpdateHostKeys` off when that option
is set, so neither a plain `ssh` nor one that uses the record adds to it.
`guest-close-access.yml` and the Verify action read the same file. All
refusals stay as they were, inside that file.

The operator's `~/.ssh/known_hosts` is neither required nor written. When it
has entries for the address, the publisher says that they are not used and how
to remove them.

## Regression proof

`tests/guest_inventory_contract.py` publishes with Ed25519, RSA and ECDSA
entries for the address in the operator's file, clear and hashed: the file
keeps its bytes, strict SSH reaches the current boot and refuses the previous
one, whose key is in that file. `ssh -G` with the record's options shows the
pin file and `updatehostkeys false`.
