# GPU policy at Machine creation

Status: corrected and software-verified in `tests/gpu_lease_template_contract.py`.

## Repeated keys could grant a GPU lease

A Template fixture declared `gpu_lease: required` followed by
`gpu_lease: optional`. The catalogue accepted it and a VFIO Machine made
from it got the lease. A stored record with both declarations also passed.
An image manifest that declared `standard: false` and then `standard: true`
passed creation and projection. The guest planner refused it only afterwards.

The YAML reader kept the last value of a repeated key. By the time the
factory or registry checked the resulting mapping, the earlier declaration
was gone. A test that built a dictionary also lost that distinction.

The factory and registry now share the safe YAML loader that already
checked generated specs for duplicate keys. Contract 5 writes both
declarations into the YAML text with the valid value last. It checks
conflicting and identical repeats in the Template, both device flags
inside the manifest's `supports` mapping and the stored record. It also
checks projection of a valid record after the manifest changes.

One repeat still passed. A manifest whose `supports` had two YAML merge
keys (`<<`), one bringing in `standard` and the other `vfio`, was accepted
by the catalogue, by creation and by projection, and refused only by the
guest planner. The loader replaces each merge key with what it brings in
before it looks for repeats, and those keys did not overlap. It now counts
the merge keys before it replaces them, also in a mapping that is itself
merged into another.

## A VFIO default could prevent standard creation

A Template fixture offered both devices and defaulted to `vfio` with the
`dev` handoff profile. Choosing `standard` failed with
`standard Machine cannot carry gpu_handoff_profile` even when the caller
left the profile out or passed null.

The factory filled in the default profile independently of the chosen
device. It now applies that default only when it selects `vfio`. The
check for an explicit profile on a standard Machine still applies.

Contract 2 creates both kinds of Machine from that Template. For the
standard choice it checks the null profile, the absence of a lease in
the record and spec, and the planner's standard device and null lease.
It also checks that requesting `dev` with `standard` still fails.

## A missing default profile was read as null

The Template schema requires `defaults.gpu_handoff_profile` and lets it be
null. The factory did not ask for the key: it read a missing one as null,
which is what a Template with a standard default must say. Creation still
stopped, by accident, with a `KeyError` when it filled in the default for
every device. Once the default was read only for `vfio`, a standard Machine
could be made from a Template that the schema refuses.

The factory's review of a Template now requires the key before it reads the
value, so the catalogue and creation refuse the Template whatever device is
asked for. An explicit null is still what a standard default says. Contract 6
removes the key from Templates that default to either device, then puts it
back and makes the same Machine.
