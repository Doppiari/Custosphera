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
