# Machine inspection could report a free name while libvirt was down

Status: covered by temporary stores and a libvirt stand-in in
`tests/guest_contract.py`. Hardware verification remains open.

## Symptom

With no files for a Machine, an inspection could satisfy
`guest_inspect_expect=clean` even if it could not connect to libvirt.
On a new store the same check could fail before looking for the Machine.
Even a run reporting `changed=0` could leave root-owned Python bytecode
in the checkout.

## Cause and fix

`virsh dominfo` can return 1 for an unknown name and for a connection
failure. Before reporting any result, inspection now requires a successful
`virsh list --all --name`. The chosen name must appear exactly once for
a defined domain and zero times for an absent one. A change between reads
can also cause a refusal. Inspection takes no lock.

The first creation makes the guest management directories after the
store check. Inspection now uses the same check as creation. It accepts
missing management directories, verifies any that exist and still requires
the underlying store layout.

Schema validation imports Python modules from the checkout. The inspection
play sets `PYTHONDONTWRITEBYTECODE=1` so those imports leave no cache files.

## Regression proof

The fixture returns status 1 for both absence and connection failure.
Only confirmed absence passes on an empty store. Conflicting answers
produce no report. A redirected management directory or a missing
mandatory directory stops the run before any libvirt query. The test
compares the stores and a writable checkout before and after the run.
