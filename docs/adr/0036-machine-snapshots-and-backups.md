# ADR 0036 - Snapshots and encrypted backups of Machines

Status: proposed. The operator chooses before a Machine is copied by itself,
and before data leaves this laptop; local work the operator starts by hand
may be built first, as [ADR 0048](0048-key-vault.md) was. Five of the six
questions below were answered on 2026-12-23; where the paper key is kept (D5)
and the decision on the second host
([ADR 0082](0082-laboratory-host-reached-from-the-first-host.md)) are open.
Nothing here is built: today only registered services have backups, offline,
local and unencrypted (`docs/service-vm-contract.md`).

## Context

Roadmap milestone 7 asks for snapshots of permanent Machines, encrypted
backups that the guests cannot reach, a restore drill and the image catalogue
backed up. [Research row R10](../roadmap.md#integration-research-and-qualification)
keeps restic and asks for a restore that mounts no USB device on the Host.
Four facts constrain the answer:

- a permanent Machine's disk must stay an independent qcow2 with no backing
  file: validation refuses anything else (`tests/sealed_base_use_contract.py`);
- a VFIO Machine cannot be snapshotted live with its device state;
- the service backups already prove one pattern: an offline, independent
  qcow2 copy, checked, then committed atomically under a lock;
- every Machine's disk is in one image store on one physical disk, and so are
  the service backups (`snapshots/services`), with no encryption of their own.

## Two parts with different jobs

Neither exists yet. The **kept state** of a stopped Machine undoes a mistake,
such as a bad update. It sits beside the Machine and shares its blocks, so it
does not survive a broken disk. It is no backup.

The **history** is an encrypted restic repository: the kept states of
permanent Machines, the Machine registry, the platform's host configuration,
the service backups and the folders of D3. Every other copy is made from it
(`restic copy`), never from a Machine: what travels is already encrypted.

## How a state is kept

With the Machine shut off and its lifecycle lock held, the host makes a Btrfs
clone of the disk and copies the UEFI variables, the state receipt, the
domain description and, where the Machine has them, the cloud-init seed and
the virtual TPM state: all that the guest role requires of a complete Machine
(`roles/guest/tasks/inspect.yml`). A kept TPM state goes back only to the
Machine it came from. Each source is read again after the copy; if anything
moved, or the Machine is no longer off, the whole state is thrown away.

It lives in a folder of its own, root's alone, not under `snapshots/`, which
the shared QEMU group may enter and list
(`roles/image_store/defaults/main.yml`); that folder amends the layout of
[ADR 0001](0001-image-store-layout.md). It is on the store's file system and
carries its NOCOW attribute: in a scratch folder (2026-12-28) Btrfs refused
to clone a NOCOW file into a folder without the attribute, and cloned it into
one that had it. A clone of a disk in the store itself has not been tried. A
retention count per Machine drops the oldest; ADR 0082 names it as this
record's snapshot option A. Going back keeps the current disk until the kept
one is in place, as service restore does
([ADR 0011](0011-service-registration-and-offline-recovery.md)).

The earlier text chose a full `qemu-img convert`. That costs the whole disk
in space and time for every state, and makes a root process parse a file that
a guest wrote. A clone copies no data and parses nothing, and the kept disk
is still an independent qcow2: the sharing is below the file. libvirt
external snapshots (a backing chain) and qcow2 internal ones (inside the disk
they protect) stay refused.

## Destinations

**A. A local history, then the laboratory laptop over SSH, append-only
(recommended).** The history would be kept on this laptop and sent once a
day to the second laptop, through the receiving account of ADR 0082 with the
forced command `rclone serve restic --stdio --append-only`. It survives a
mistake, a broken disk and one stolen laptop; not a fire, nor losing both.

**B. A USB disk.** It survives a broken disk, and a fire only when kept
elsewhere. The host mounts a USB device for it, which R10 asks to avoid and
[ADR 0043](0043-usb-controller-machine.md) would take away, and a disk that
is plugged in can be erased by the host that fills it.

**C. A cloud account through a Machine.** A Machine uploads the encrypted
essentials with a credential that adds and cannot delete; the host holds no
cloud credential. It survives a fire. It costs an account, a third party that
sees sizes and times, and one more crossing to design. D4 adds it after A.
What the essentials are is not defined yet.

## What each copy survives

| Copy | Mistake | Broken disk | Stolen laptop | Fire | Hijacked host |
|---|---|---|---|---|---|
| Kept state | yes | no | no | no | no |
| Local history | yes | no | no | no | no |
| Laboratory laptop (A) | yes | yes | yes, one of the two | no | earlier copies stay |
| USB disk (B) | yes | yes | if kept apart | if kept elsewhere | only while unplugged |
| Cloud essentials (C) | essentials | essentials | essentials | essentials | earlier copies stay |

Until the essentials are defined, the last row promises no Machine's disk.

## Who can delete history

Append-only would protect the copies on the laboratory laptop from this host:
whoever controls this laptop can add copies there until the store's limit,
and cannot change or erase one. It does not protect them from the laboratory
laptop itself, nor from somebody who is root on both. The local history has
no such protection: root here deletes it. On the laboratory laptop an old
copy goes only by the operator's hand at that keyboard: restic's
documentation warns that pruning an append-only repository by count lets the
sender push good snapshots out, and ADR 0082 (point 7) says what a retention
must prove first.

## Keys

A restic repository takes several keys. The daily one would be a random
password in a root-only file on this laptop, left out of the history. The
second would exist only on paper, drawn at random with at least 128 bits of
chance in it. The laboratory laptop would hold neither. A hijacked host reads
the daily password and so the whole history: the encryption is against the
other computer and a thief, not against this host. A store counts as a backup
only after the paper alone has opened it, on a clean target, with
`restic check --read-data`. That proves the store, not a restore: the
milestone's drill, a Machine brought back on a clean host from the history
and the paper alone, is still required.

## What is left out, said openly

- **Golden Images and the Template catalogue.** The catalogue is in the
  repository, and an image from a pinned upstream source can be fetched
  again. A captured or hand-built image (`source_type: local`) is not made
  again with the same digest: until the milestone's fourth line is built, a
  broken disk loses it, and a Template pinned to it has nothing to start
  from. Permanent Machines already made from it keep their own disks.
- **Disposable Machines.** Their disks are discarded at every stop.
- **The key vault.** Its key is made inside it and never leaves it (ADR 0048);
  a copy would be a second place for that key. A lost vault is a new key.
- **Domains that are not platform Machines**, the nested lab host included:
  nothing is adopted implicitly.

The key of libvirt's secret store does not move to another computer either:
`virt-secret-init-encryption.service` seals it to the TPM of the computer
that made it. A copy of the lab host started on another laptop (2026-12-24)
stopped `libvirtd` at "Failed to unseal secret using TPM2" until that key was
made again. A host restored elsewhere needs the same step and loses any
libvirt secret it stored; the platform stores none.

## Rule 5

Rule 5 lets data cross a boundary only on request, one action for one target.
A daily copy to another host is not that: it is a standing permission. The
operator gives it once, by answering D1, and takes it back by closing the
door of ADR 0082 or stopping the daily run. Nothing else crosses under it.

## Answers

The operator answered five closed questions on 2026-12-23, each with the
option this record recommended. D5 is still a question.

- **D1, when the copy runs:** by itself once a day on mains power
  (**chosen**), weekly, or only when asked.
- **D2, a history on this laptop too:** yes (**chosen**), or no.
- **D3, the operator's own files:** only chosen folders (**chosen**), the
  whole home, or none.
- **D4, the copy outside the house:** encrypted essentials in a cloud account
  whose key cannot delete, after the copy between the laptops works
  (**chosen**), a USB stick kept elsewhere, or later.
- **D5, the paper:** two copies in two places (**recommended**), two at home,
  or one. Open.
- **D6, who administers the laboratory laptop:** only the operator at its own
  keyboard (**chosen**), or also this host.

## Conditions before data leaves this laptop

1. Machine locks that end with the boot, in force on the host; the guest
   lifecycle has them in source
   ([write-up](../../problems/start-locks-outlived-a-boot.md)).
2. No Machine can reach the home network, from any `virbr*` bridge.
3. The decision on the second host (ADR 0082) accepted, with D6.
4. restic at least 0.20.0 and rclone at least 1.76.1, the versions Arch
   ships on 2026-12-28; an older one is refused.
5. The lab tests of the append-only channel passed: the receiving account
   adds a copy and refuses a deletion, an overwrite and a prune.

## What local work may go first

Keeping a state, going back to it and the local history need only the first
condition. The operator starts each by hand: nothing runs by itself and
nothing leaves this laptop.
