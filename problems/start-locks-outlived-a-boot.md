# A power loss during a Machine start refused every later start

Author: [importriri](https://github.com/importriri).

Status: corrected in source for the guest lifecycle and covered by the guest
contract; software-verified. Found by reading the code on 2026-12-15, not
observed on a host. The image, service and Windows workshop roles still keep
their own locks on the store (see [Not changed here](#not-changed-here)).

## Symptom

Cut the power, or kill Ansible, between the moment a managed start takes its
locks and the moment it gives them back. From then on every managed start of
a GPU Machine fails at `Acquire the global GPU start lock`, and every other
one at `Acquire the global start-capacity lock`, with
`mkdir: cannot create directory ... File exists`. Rebooting does not help.
The Machine that was starting also refuses every other operation, because
its own operation lock stayed behind too.

## Cause

A lifecycle lock is a directory: `mkdir` takes it, and `rmdir` in an `always`
section gives it back. Nothing runs `always` after a power loss. The
directories were in `state/locks/` on the image store, which a reboot keeps,
so the lock of a process that no longer existed stayed valid forever. Create
and Reset had the same defect through `registry.lock`.

## Fix

The plan puts the four locks of the guest lifecycle (the Machine's own,
`registry`, `capacity` and `gpu`) in `/run/hyperlab-guest-locks`. `/run` is
emptied by every boot, so a lock ends with the boot that took it.

Recording the boot ID inside a lock on the store was the other option. It
needs code that decides a lock is stale and replaces it, and two starts can
both decide that. With `/run` nothing ever replaces a lock.

`roles/guest/files/guest-lock.py` takes them. It makes the directory with mode
`0700` and refuses one that is a link, belongs to another account or can be
written by others; then one `mkdir` takes the lock. A held lock refuses with
its path, its age and what to do. Order and release are unchanged: the
Machine's lock, then GPU, then capacity, given back in reverse.

A lock is not the record of an interrupted operation, so losing it at a boot
hides nothing. An interrupted resize keeps its `resize_pending` marker, an
interrupted create, reset or destroy is a partial transaction, and an
interrupted reconfigure no longer matches its committed XML and state. The
next operation on the Machine reads those, with or without the lock.

## A lock left in the same boot

Killing Ansible without a reboot still leaves its locks, and they still
refuse: nothing can tell a killed run from a slow one safely. When no managed
operation is running, release the lock the message names:

```bash
sudo rmdir /run/hyperlab-guest-locks/gpu.lock
```

`rmdir` removes only an empty directory. Locks that a run before this change
left in `state/locks/` on the store are ignored; `gpu.lock`, `capacity.lock`,
`registry.lock` and `<machine>.lock` there can be removed the same way.

## Not changed here

`image-<id>.lock`, `service-<id>.lock` and `windows-workshop-<id>.lock` are
still taken with `mkdir` in `state/locks/`. A power loss during an image
import, a service backup or restore, or a workshop receipt leaves one behind.
It blocks only that image, service or workshop, never a Machine start.

## Regression proof

`tests/guest_contract.py` runs the role's own locked tasks on a plan from the
real planner. It kills Ansible while the start holds its locks, sees the next
starts refused in the same boot, empties `/run` as a boot does and sees the
start succeed, with old locks still on the store. It also plants links, files
and writable directories in place of the lock and of its directory.
`tests/guest_order_contract.py` refuses a lifecycle lock taken any other way.
