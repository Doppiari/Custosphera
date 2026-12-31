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
unless the table and its base chains are there: `forward`, `input` and, since
2026-12-31, `home_network`. Any doubt is a refusal: an `nft` that fails, is
missing, does not answer in ten seconds, or answers something that cannot be
read. So is a chain that the answer lists twice, because the two entries can
contradict each other, and a dormant table, which `nft` still lists with its
chains although none of them filters.

The role runs pending handlers before it checks for running domains. An
older table may still be live when the matrix changes. If a running domain
then stopped the play before the reload, the next run would see a live table
and an unchanged file. The kernel would keep enforcing the old rules.

libvirt looks for hooks when it starts. The role checks for running domains
before changing the hook and again just before restarting libvirt. A domain
can start between the two checks. If the second check refuses the restart,
or the restart fails, the file is in place but libvirt may still be running
without the guard. On its own, the next copy would report no change and
never notify the restart handler.

Before writing the hook the role creates a private file at
`/run/hyperlab-isolation-restart-pending`. While it exists, the role retries
the guarded restart even if the hook is unchanged. The last handler clears
the file after a successful restart. A reboot also clears it and starts
libvirt with the installed hook.

After a late refusal, stop all domains and run the play again before starting
any Machine. For immediate recovery with all domains stopped, the refusal
also gives the command `sudo systemctl restart libvirtd.service`. A manual
restart leaves the file under `/run`, so the next apply in the same boot
will still require all domains to be stopped.

## Regression proof

The bats suite drives the shipped hook with a stub `nft`. The contract runs the
role's own tasks and handlers with Ansible and stubs for `nft`, `virsh` and the
services. With a live table, a changed matrix and a running domain, it
requires the reload before the refusal. It also checks the first install,
the second run without changes and recovery after an early refusal, a late
refusal and a failed restart.
The breaks are in `tests/MUTATIONS.md`.
