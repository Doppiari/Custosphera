# A power loss during a Machine start refused every later start

Author: [importriri](https://github.com/importriri).

Status: corrected in source for the guest lifecycle and covered by the guest
contract; software-verified. Found by reading the code on 2026-12-15, not
observed on a host. A host that ran the older code needs
[a quiet update](#updating-a-host-that-ran-the-older-code). The image and
service roles still keep their own locks on the store (see
[Not changed here](#not-changed-here)).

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
its path, its age and what to do. A file, a link or a directory that holds
something is not a lock: it is refused too, without a command to remove it,
because `rmdir` is the wrong answer to something nobody here made. Order and
release are unchanged: the Machine's lock, then GPU, then capacity, given
back in reverse.

Validation takes no lock. A dry run (`--check`) does not take the Machine's
own lock, but a dry run of a start does take the GPU and capacity locks for a
short time, because it predicts from the same readings as a real start. Killed
at that point it leaves them behind, as a real start does. The check that
comes before the acquisition of the Machine's lock, and writes nothing, is
what refuses validation and a dry run while another operation holds the
Machine.

The Machine's own lock is now `vm-<machine>.lock`. It was `<machine>.lock`, in
the same directory as the global ones, so a Machine called `capacity`, or one
called `gpu` with the GPU, refused its own start, and one called `registry`
its own creation, whatever was rebooted.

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

`rmdir` removes only an empty directory.

## Updating a host that ran the older code

The older code looks for locks on the store, this one in `/run`, and neither
sees the other's. An operation of the older code still running during the
update would therefore not stop a new one: two starts could take the same GPU
or the same memory. Change the checkout only while nothing runs:

1. Start no Machine operation, from the shell, `hyperlabctl` or a playbook,
   until the update is done, and let the running ones end.
2. List the older code's locks. Go on only when this prints nothing:

   ```bash
   sudo find /var/lib/libvirt/images/hyperlab/state/locks -mindepth 1
   ```

   A line is a lock. While `pgrep -af ansible-playbook` shows a playbook,
   wait for it and list again. When it shows none, the lock was left by a
   killed run or a power loss: remove it with `sudo rmdir` and list again.
3. Update the checkout, and every other checkout that manages Machines on
   this host, before the next operation. Never use two revisions side by side.

Going back to an older revision needs the same care, with
`/run/hyperlab-guest-locks` in place of the store's directory.

## Not changed here

`image-<id>.lock` and `service-<id>.lock` are still taken with `mkdir` in
`state/locks/`. A power loss during an image import or a service backup or
restore leaves one behind. It blocks only that image or service, never a
Machine start.

The Windows workshop role takes `windows-workshop-<id>.lock` the same way, but
where is unresolved: nothing in the repository sets its
`windows_workshop_lock_root` (or `windows_workshop_receipt_root`). Whether a
boot clears that lock depends on the value it is given.

## Regression proof

`tests/guest_contract.py` runs the role's own locked tasks on a plan from the
real planner. It kills Ansible while the start holds its locks, sees the next
starts refused in the same boot, empties `/run` as a boot does and sees the
start succeed, with old locks still on the store. It starts Machines with and
without the GPU, and Machines named like a global lock; it refuses a create
and a reset beside another one and sees that one's lock untouched; it runs the
update's own command over an older start's locks. It validates and dry-runs
a Machine that another operation holds and sees both refused by the lock, and
dry-runs the start of a free one, which holds the GPU and capacity locks while
it reads the host and leaves none. It also plants links, files, filled
directories and writable directories in place of the lock and of its directory.
`tests/guest_order_contract.py` refuses a lifecycle lock taken any other way,
released by an operation that did not take it, or checked after it is taken.
