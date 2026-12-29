# The lab host checker read only part of a definition

Author: [importriri](https://github.com/importriri).

Status: corrected; covered by `tests/hl_lab_stick_contract.py`.

## Symptom

None on a host. A review of the lab's emulated USB sticks gave
`tools/lab/hl_lab_check.py` definitions it should refuse, and it answered
that each had no problem:

- a `qemu:commandline` block with `-drive file=...` and
  `-device usb-storage`, in a saved and in a running definition, with a
  stick's image and with another file;
- a second `<devices>` section holding a passed-through USB device, a USB
  redirection, a stick in a saved definition, or a USB disk on another file;
- a second `<name>`.

Two faults in `tools/lab/hl_lab.py` came out with them. It looked for a
plugged stick in every devices section, so it answered that a stick was
plugged from a section the checker had not read. And it took the lab host
as running when its name was one word of the listing of running domains: a
running domain called `copy of hl-lab-host` passed for a paused lab host,
and beside such a domain the real one was refused.

## Cause

The checker took the first `<devices>` element and the first `<name>`, and
looked only at the elements it has a rule for. A definition can say more
than that. The installed libvirt schema refuses a second devices section
and a second name, but the checker does not validate against it; and the
schema accepts `qemu:commandline`, which libvirt documents as arguments
added to the QEMU process when the domain starts. Until the sticks, every
USB disk was refused wherever the checker looked, so reading part of a
definition only missed what it did not look at. With an exception for two
USB disks, the same gap is a way around the exception.

The listing was split on any whitespace, and a domain name may hold
spaces.

## Fix

The checker refuses a document whose root is not `domain`, a definition
without exactly one name and exactly one devices section, and any element
in QEMU's namespace, anywhere, as
`roles/gpu_handoff/files/xml-preflight.py` does for a Machine without a
reviewed GPU policy. The tool counts whole lines of the listing.

## Regression proof

`tests/hl_lab_stick_contract.py` offers each of those definitions to the
checker, saved and running, and to `stick plug`, `stick unplug` and
`start` through a stand-in for `virsh`: every one is refused before a
call that changes anything. It lists `copy of hl-lab-host` and three
other look-alikes beside a paused lab host, then all of them beside the
running one. Against the previous checker and tool the contract fails on
each. The breaks are in `tests/MUTATIONS.md`.
