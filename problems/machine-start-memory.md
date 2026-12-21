# A GPU Machine exhausted host memory on first boot

Status: corrected in source and software-verified. A start under load on
Nitro still needs a hardware check.

## Symptom

On 2026-12-20 a VFIO Machine reached a 16 GiB memory peak on Nitro.
After 29 seconds the kernel killed QEMU. The start kept polling libvirt
and reported only that the domain was shut off. Its definition still
requested 16 GiB.

## Root cause

The host budget deducted a fixed reserve and the commitments to other
Machines from total RAM. Programs on the desktop used much more than
the reserve. VFIO pins the guest's RAM at startup, so swap could not
supply the missing capacity. The next start would have treated the
recorded automatic size as a fixed request.

## Fix

The host also checks how much RAM is available at start. It keeps a
margin for the host and charges the new Machine's overhead. A smaller
automatic allocation goes through the same offline definition, state
update and rollback as a resource change. A fixed request that cannot
fit fails before QEMU starts, and the refusal names what is in the way:
programs on the host, or memory other virtual machines already hold. A
reduced Machine keeps its smaller size until it is reconfigured, and
the run says both sizes. If the start command fails or the domain shuts
off afterwards, the role reads the libvirt reason and the kernel
messages logged since a journal cursor taken just before the start, for
an out-of-memory kill in that Machine's scope. A kill left in the
journal by an earlier attempt of the same name is never blamed.

A first version bounded that read with `--since=-1min` as well as the
cursor. systemd 261 refuses the two options together ("Please specify
only one of --since=, --cursor=, --cursor-file=, and --after-cursor="),
so every read would have failed and no kill would ever have been named.
The fixture journal now answers the same way, and the cursor alone
bounds the read: it is newer than any fixed window.

## Regression proof

`tests/guest_memory_contract.py` gives the host 31,918 MiB total, one
4 GiB running guest and 15,000 MiB available. Subtracting 3072 MiB of
headroom, 512 MiB for QEMU and 256 MiB for VFIO leaves 11,160 MiB,
which rounds down to 10 GiB. With 28,000 MiB available the same request
reaches the 16 GiB ceiling. Fixture starts exercise both the committed
definition and its rollback, and distinguish a matching kill from a
different Machine's.
