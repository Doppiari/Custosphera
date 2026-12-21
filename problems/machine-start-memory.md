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
The fixture journal now answers the same way. A second version used the
cursor alone and called it newer than any fixed window, which is wrong:
a cursor orders entries, it does not limit their age, and the start
command has no time limit. The read now asks for the entries after the
cursor with the stamp the journal gave them on its monotonic clock, and
keeps those at most 60 seconds old by that same clock, read on the host
at that moment. The wall clock is not used: it can step.

## Defects in the first versions of this fix

The first versions of this fix trusted inputs they had not made
unambiguous. Each of these was found by review and corrected:

- The receipt that says whether a size was automatic was parsed by a
  loader that keeps the last of two equal keys, and read before the
  Machine's lock was held. A receipt with `memory_request: 16384` and
  `memory_request: auto` could authorize a reduction, and a start could
  act on a receipt another operation had just replaced. One loader now
  reads the receipt for every lifecycle operation and refuses a repeated
  key, and the receipt is read again under the lock and must be the same
  bytes.
- The host memory policy reached the resolver already parsed, so two
  `host_headroom_mb` lines were whichever came last. The resolver now
  reads the reviewed profile file itself and refuses a repeated key and
  a difference from what it was handed; the static contract refuses the
  repetition on its own.
- A Machine whose receipt records a fixed size, with a spec edited to
  `auto`, was measured against the automatic maximum and refused although
  it fitted. Its recorded size is now asked for as a fixed size.
- A `--check` start predicted a reduction that the real start would have
  refused. The prediction now runs the reduction up to its own prediction.
- The rollback and the disk comparison are described in
  [`domain-xml-guard-missed-second-disk.md`](domain-xml-guard-missed-second-disk.md).

## Regression proof

`tests/guest_memory_contract.py` gives the host 31,918 MiB total, one
4 GiB running guest and 15,000 MiB available. Subtracting 3072 MiB of
headroom, 512 MiB for QEMU and 256 MiB for VFIO leaves 11,160 MiB,
which rounds down to 10 GiB. With 28,000 MiB available the same request
reaches the 16 GiB ceiling. Fixture starts exercise both the committed
definition and its rollback, and distinguish a matching kill from a
different Machine's.
