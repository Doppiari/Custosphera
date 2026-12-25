# A Machine could start while the isolation table was not loaded

Author: [importriri](https://github.com/importriri).

Status: corrected in source; covered by `tests/lab_isolation_start_guard.bats`
and `tests/lab_isolation_start_guard_contract.py`. A refused start of a real
Machine is still to be seen. Found by review, not by an incident.

## Symptom

None reported. `docs/network-flows.md` said that both isolation chains fail
closed. That was true only for an undeclared bridge, with the table loaded.

## Cause

Both chains of `inet lab_isolation` have the policy accept and drop what a
guest may not reach. They cannot drop by policy: they see all of the host's
traffic, not only the guests'. So when the table is not in the kernel, because
its unit failed or was stopped (on Arch its stop action empties the whole
ruleset), nothing is dropped and every guest reaches the host.

The role asked the kernel for the table only when the playbook ran. Nothing
asked again before a Machine started.

## Fix

A libvirt hook in `qemu.d` asks the kernel before each start and refuses it
unless the table and its two base chains are there. Any doubt is a refusal: an
`nft` that fails, is missing, does not answer in ten seconds, or answers
something that cannot be read. So is a dormant table, which `nft` still lists
with both chains although none of them filters.

The role installs the hook after it has loaded the ruleset. libvirt looks for
hooks when it starts, so the first install restarts it, and only with no
domain running.

A refusal must not come after the file is written: the next run would find the
file in place, report no change and never restart libvirt, and the hook would
look installed while nothing ran it. So the role asks for running domains
first and writes the file only when there are none.

## Regression proof

The bats suite drives the shipped hook with a stub `nft`. The contract runs the
role's own tasks with Ansible against a stub `virsh`: first install, second run
without changes, refusal with a domain running, and the restart in the run
after that refusal. The breaks are in `tests/MUTATIONS.md`.
