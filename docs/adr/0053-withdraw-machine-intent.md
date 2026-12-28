# ADR 0053 - A Machine is created in one staged step, and withdrawn only by its digest

Status: accepted (2026-11-05, operator's decision).

The decision is recorded in the operator's private notes
(operator-observed, unpublished), in the 2026-11-05 task entry for ADR 0053
and Nitro session step 11 at 20:01. The operator accepted the design read
at `main` commit `1e42308a863180590fc9b2a209b41227978b8a4f`: option A and
the guarded manual withdrawal path below. This records design acceptance
without adding evidence for handled failures, incomplete compensation or
physical refusal tests. The separate implementation evidence is recorded
below.

## Context

ADR 0017 says a refused creation leaves no record behind. The bridge has to
record a Machine (`hyperlabctl machine create`, which writes the record) and
project it (`machine project`, which writes the generated spec). When the
projection refuses after the record was written, the record has to go, or a
retry is refused with "already exists" for a Machine the shell was told was
not created.

The registry is the only source of product membership
(`tools/hyperlabctl/README.md`): a libvirt domain without a record is not a
product Machine. A command that removes records can therefore take a live
domain out of the product if it is not held to the Machine's state.

## Options

**A. Stage the creation, publish the record last (accepted for the
shell).** `machine create --project`, under the registry lock, checks that
the name is free, writes the generated spec, and only then publishes the
record. When the record cannot be published, it removes the spec it wrote,
and only while that file is still the one it wrote, with its bytes. The
publication is not the end of the step: the record is synced, read back and
its digest compared with the one published. The publication names its
file before `os.link`, so a failure there, a handled cancellation
included, undoes the record this step published (same inode, same bytes)
under the same lock,
and only then the spec, so the undo never leaves a record without its
spec. When the undo cannot finish, the refusal says "cleanup incomplete"
and names what stays; bytes this step did not write are kept. A creation
killed between the two writes leaves a spec without a record, and the next
request for that name is refused with "already exists" by the spec. None
of this is atomic across process death or power loss.

**B. Two calls, and withdraw the record when `project` refuses.** This was
the first implementation. It needs a command that removes a published
record, and that command must refuse whenever it cannot prove the record is
only intent: a projection equal to the record's, a libvirt domain with its
name, a domain list it cannot read. Each of those refusals then left the
record behind after a refused creation. Rejected for the shell.

**C. Check what `project` would refuse before calling `create`.** The
bridge would copy the projection's rules and could still be overtaken
between the check and the write. Rejected.

## Withdraw stays, for the manual path

`docs/first-machine.md` keeps `create` and `project` as two commands, and
there a refused `project` leaves intent behind. `machine create` reports
the SHA-256 of the record it stored, and `machine withdraw ID
--record-sha256 DIGEST` removes the record only while:

- its stored bytes still have that digest, so a record written or changed
  by anything else is not removed in its place;
- no generated spec equal to its projection exists, and a spec that
  cannot be read as exactly one YAML mapping (a link, not a regular file,
  unreadable, malformed, several documents, a repeated key), or a
  generated directory that is a link, even a dangling one, is a refusal,
  never taken for an absent or a stale one;
- the libvirt domain list, read at that moment, has no domain with its
  name, and the list could be read at all.

The digest names a record; it is not an authorization: anyone who can read
the record can compute it. What protects a Machine that went further is the
projection and domain checks, which do not depend on who calls.

`create`, `project` and `withdraw` hold an exclusive lock on the registry
(`$XDG_STATE_HOME/hyperlab/machines/.lock`) across their checks and writes.
A lock that stays held for five seconds is a refusal, not a wait without
end.

## Decision

Option A for the shell, with compensation limited to this attempt's own
record and spec under the registry lock, and `withdraw` as above for the
manual path. Acceptance authorizes no removal of an existing Machine,
disk, domain, registry entry or generated spec as part of recording this
decision.

## What this does not cover

- Removing a Machine that has a domain. That is `vm-destroy.yml` and the
  domain's own lifecycle; `withdraw` refuses it.
- Operation records of `machine.provision`. A creation that reached the
  operation runner has a projected spec, which `withdraw` already refuses.
- A record and spec left by an interrupted provisioning, with no domain,
  and a spec left by a creation killed between its two writes: nothing in
  the shell removes them yet. By hand, `hyperlabctl compose delete NAME
  --confirm NAME` removes the spec and then `machine withdraw` the record;
  both refuse while a domain with that name exists.

## Implementation and evidence

- Existing software: `machine create --project` and the guarded
  `machine withdraw ID --record-sha256 DIGEST` path are implemented in
  [`machine_registry.py`](../../tools/hyperlabctl/hyperlabctl/machine_registry.py)
  and [`machine.py`](../../tools/hyperlabctl/hyperlabctl/commands/machine.py).
- Transaction remediation: software-verified, separately from the design
  acceptance. Commits `4f9f39e` and `3928a58` compensate failures after real
  record publication, including sync, read-back, digest and handled
  cancellation failures, under the registry lock. The executing
  [`staged-create contract`](../../tests/c10_machine_create_plan_contract.py)
  runs the real bridge and CLI with an inert operation recorder: successful
  compensation restores the snapshots and launches no operation; incomplete
  compensation reports what stays, preserves replacement files and keeps
  the spec when record withdrawal did not complete. The library path is
  exercised by
  [`c10_machine_registry_contract.py`](../../tests/c10_machine_registry_contract.py)
  and the bridge handoff by
  [`host_machine_actions_bridge_contract.py`](../../tests/host_machine_actions_bridge_contract.py).
- Refusal and regression evidence: `4eef639` makes malformed,
  multiple-document and duplicate-key specs refuse withdrawal with record
  and spec unchanged, exercised by the staged-create contract. `173a1d9`
  makes that contract and
  [`c10_machine_creation_plan_contract.py`](../../tests/c10_machine_creation_plan_contract.py)
  assert the exact independently computed guest-key fingerprint.
  `516f30e` adds the staged-create case that preserves another spec inode
  with identical bytes after real publication. The reviewed
  [mutation evidence](../../tests/MUTATIONS.md#the-creation-plan-agrees-with-the-factory-a-refused-creation-keeps-nothing)
  records red and restored-green results for publication compensation and
  cleanup order, and for malformed and duplicate-key refusal; the
  [replacement-inode mutation](../../tests/MUTATIONS.md#rollback-keeps-a-replacement-spec-with-identical-bytes)
  turns digest-only cleanup red specifically for removing the replacement.
- Guarded removal once the domain is gone: `hyperlabctl machine forget NAME
  --confirm NAME` replaces the two commands given by hand under "What this
  does not cover", for a record and spec whose domain libvirt no longer
  lists. Under the registry lock and the Machine's provisioning lock it
  removes the runtime inventory, the generated spec, the record (through
  the same digest-bound withdrawal, after the same two checks, read again
  once the spec is removed) and the receipt, in that order. The
  provisioning logs are kept, as decided on 2026-12-19: it then moves them
  to `provisioning/deleted/`, named with the Machine and the UTC time of
  the command, never over a file that is there, and removes the Machine's
  lock last, while it holds it. Because that lock can now go, the
  provisioner and every `hyperlabctl` command that takes it compare the
  file they hold with the one at its path once they hold it, and refuse
  when it was removed or replaced meanwhile: a run that waited for the
  lock of a Machine being forgotten starts nothing. `forget` refuses while
  a domain has the name or the list cannot be read, while a run holds the
  Machine's lock, while the receipt cannot be read, while a log or
  `provisioning/deleted/` is not a private file or directory of this user,
  and while the receipt of this
  record says the creation stopped in step 1: the image store, which it
  cannot see, may then hold part of the Machine. `withdraw` and
  `compose delete` are unchanged. Software-verified by the `forget`
  cases of the
  [staged-create contract](../../tests/c10_machine_create_plan_contract.py),
  with the breaks in the
  [mutation evidence](../../tests/MUTATIONS.md#forget-removes-what-names-a-machine-whose-domain-is-gone)
  and, for the logs and the lock, in
  [its second part](../../tests/MUTATIONS.md#forget-keeps-the-logs-under-deleted-and-leaves-no-lock);
  the steps by hand are in
  [Deleting a Machine](../first-machine.md#deleting-a-machine). Not yet run
  on Nitro. A spec left by a creation killed between its two writes has no
  record, so `forget` does not find it: `compose delete` still removes it.
- Activation: on request — the shell's creation runs the staged step
  through the bridge, and withdrawal runs only when the operator calls it.
  Nothing in the shell removes the record and spec an interrupted
  provisioning leaves; by hand `machine forget` does, once no domain has the
  name, unless the provisioning stopped in step 1.
- Still open: Nitro refusal tests and hardware Create acceptance. The
  software regressions do not establish that cleanup always succeeds.
  Stale owned files can keep a name taken and require manual recovery;
  the process-death and power-loss limits above remain.

## Hardware tests (open)

The following Nitro refusal tests remain unobserved. The design decision
adds no hardware evidence and authorizes no test on existing Machine state.

On Nitro, as the user, with the bridge installed:
`privatestack-machine-actions create server-arch NAME permanent dev balanced`
with a directory in the way at `vm-specs/.generated/NAME.yml` is refused
with "already exists", and `hyperlabctl machine show NAME` fails: no record.
For a Machine with a defined domain, move its generated spec aside, run
`hyperlabctl machine withdraw NAME --record-sha256` with the record's
`sha256sum`, then move the spec back: refused with "a libvirt domain named
NAME exists", and `hyperlabctl machine show NAME` still answers.
