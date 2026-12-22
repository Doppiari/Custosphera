# A VM of the user session asked for a password when it stopped

Author: [importriri](https://github.com/importriri).

Status: corrected in source and covered by the sleep guard contract. Seeing
no prompt on a laptop is still to be checked by hand.

## Symptom

On 2026-12-19, at 17:53 and 17:59, two small test VMs defined in
`qemu:///session` stopped. Each time the desktop showed a polkit prompt:
"Authentication is required to stop
'hyperlab-vfio-inhibit@<domain>.service'". Neither VM held a GPU and the unit
was not loaded.

## Root cause

The sleep guard is a libvirt hook. It starts a unit that keeps the host awake
when a Machine with a passed-through PCI device starts, and stops it when
libvirt releases the domain. Two assumptions were wrong:

- On `release` it ran `systemctl stop` for every domain, whether or not the
  unit had ever been started. As root that did nothing and went unnoticed.
- It took for granted that it runs as root. libvirt also runs the hook for
  the VMs of a user session, as that user, and systemd asks polkit before it
  lets a user stop a system unit, even one that is not loaded.

## Fix

- The hook does nothing for an account other than root. Only the system's
  libvirt starts or stops the inhibitor.
- On `release` the hook asks `systemctl is-active` about that domain's unit.
  It stops the unit only if the command succeeds and returns a single
  `active` line. A failed query, an empty, malformed or repeated answer,
  or a unit still in `activating` leaves the unit untouched.

What happens on `started` is unchanged for the system's Machines.

## Regression proof

`tests/host_sleep_guard_contract.py` runs the script entry point with a
chosen account and records the commands. It checks the exact start, query
and stop arguments for two domains and verifies that an unconfirmed release
runs only the query. An ordinary account runs no command in either phase,
with or without dry-run. A separate process also runs the hook as an
ordinary account. The breaks are in `tests/MUTATIONS.md`.
