# ADR 0007 - Memory is a run-time budget, never a laptop literal

## Context

The two target laptops had different RAM when this was written and both were
expected to be upgraded. One of them since was, from 8 GB to 32 GB, without a
line of guest configuration changing: that upgrade is the evidence for this
decision rather than a footnote to it. A literal guest allocation would have
been either unsafe on the smaller host or wasteful on the larger one, and
would have needed an edit on the day the RAM arrived. VFIO makes the failure sharper: hostdev memory is
pinned, kvmfr is a fixed allocation, and ballooning is not a recovery plan.

A correct decision must account for running domains, per-domain QEMU cost,
capacity reserved for service VMs, and the candidate VM itself. It must also
avoid charging the same service memory twice.

## Decision

### Static consistency and run-time fit are separate

The static validator runs in CI without a hypervisor. It checks only facts
that do not require a host: positive sizes, image floors, device support,
Looking Glass pins and the rule that VFIO cannot opt into overcommit. A green
static result never means that a VM will fit.

The run-time fit check, implemented in M2, reads host memory and live libvirt
state immediately before create/start. It is the only component allowed to
approve capacity.

### Host-profile inputs

Each physical `host_profile` declares:

- `host_reserved_mb`: operating system, page cache and optional cockpit;
- `host_headroom_mb`: RAM to leave available after starting a Machine;
- `qemu_overhead_per_domain_mb`: memory outside each guest allocation;
- `services_reserved_mb`: capacity promised to service VMs even while idle;
- `vfio_fixed_overhead_mb`: kvmfr and the pinned-guest margin;
- `max_auto_memory_mb`: ceiling for one `memory_mb: auto` candidate;
- `standard_overcommit_ratio`: commitment ceiling for standard VMs, normally
  `1.0` and never applied to VFIO.

No profile declares total RAM: `memtotal_mb` is a run-time fact, so the
pool grows on its own after an upgrade. The seven values above are policy and
do not. `max_auto_memory_mb` in particular is a static ceiling, so a machine
that gains RAM keeps handing out the old maximum to one `auto` candidate
until the profile says otherwise. An upgrade is a profile review, not a
no-op.

### Values read from libvirt

At run time the checker records:

- `active_guest_mb`: sum of configured memory for every running domain;
- `active_domain_count`: number of running domains;
- `active_service_mb`: part of `active_guest_mb` belonging to the services
  domain;
- whether any active domain uses VFIO.

The unconsumed service reserve is:

```text
unconsumed_services_mb = max(services_reserved_mb - active_service_mb, 0)
```

Active service VMs are therefore counted once in `active_guest_mb`; only the
unused part of their promise is deducted separately.

### Physical candidate budget

For a candidate VM:

```text
overhead_mb = (active_domain_count + 1) * qemu_overhead_per_domain_mb

base_guest_pool_mb = memtotal_mb
                   - host_reserved_mb
                   - unconsumed_services_mb
                   - overhead_mb
                   - candidate_vfio_overhead_mb

candidate_vfio_overhead_mb = vfio_fixed_overhead_mb for vfio, otherwise 0
physical_remaining_mb = base_guest_pool_mb - active_guest_mb
```

The `+ 1` charges QEMU overhead for the candidate as well as every running
domain. Negative results fail closed.

For VFIO, `physical_remaining_mb` bounds commitments. Overcommit is always
refused, and starting any overcommitted standard VM while a VFIO domain is
running is also refused.

### Standard overcommit

A standard VM may set `memory_overcommit: true`. The ratio lives in the
selected physical host profile, not in prose and not independently in every
spec:

```text
commit_limit_mb = floor(base_guest_pool_mb * standard_overcommit_ratio)
commit_remaining_mb = commit_limit_mb - active_guest_mb
```

The checker uses `commit_remaining_mb` only when the candidate is standard,
it explicitly opts in, no VFIO domain is active, and the ratio is greater
than `1.0`. Otherwise it uses `physical_remaining_mb`.

### Live availability and `auto`

Read `MemAvailable` from the hypervisor at creation and again under the
start locks. Leave 3072 MiB available on either laptop and 2048 MiB on
the host profile without GPU passthrough. Running domains already consume
RAM in this reading, so charge only the new QEMU process and its VFIO cost.
Swap adds no capacity. The live limit applies even with standard overcommit.

```text
available_mb = memavailable_mb - host_headroom_mb
             - qemu_overhead_per_domain_mb - candidate_vfio_overhead_mb
memory_mb: auto -> min(selected_remaining_mb, max_auto_memory_mb, available_mb)
                  rounded down to a multiple of 1024
```

On a shut-off start, the recorded automatic size is also a ceiling. If it
no longer fits, commit the smaller definition and state together, say
both sizes and the limit that decided in the run, and check the new
allocation again before launch.
A start never raises the size. Only the confirmed offline reconfiguration
resolves `auto` again without that ceiling. An explicit size must fit
unchanged. Both must meet `image.min_memory_mb`.

The selected spec alone cannot say that a size was automatic: it can be
edited between two starts. The state receipt records the request
(`memory_request`) at creation and at each confirmed reconfiguration, and
a reset carries the old receipt's value over. A start reduces a Machine
only when both the receipt and the spec say `auto`. A receipt with a fixed
size, or one written before the field existed, is asked for again exactly
as recorded even when the spec now says `auto`: it starts unchanged while
that size fits, above `max_auto_memory_mb` too, and is refused, never made
smaller, when it does not, until a confirmed reconfiguration records
another request.

Every input that decides a size says each thing once. A spec, image
manifest or resource profile file that repeats a mapping key is refused
before any plan is built. The receipt is read by one loader for every
lifecycle operation, without following a link and refusing a repeated key
or an alias, so a receipt cannot say a fixed size and `auto`. The resolver
reads the memory policy from the reviewed host profile file itself, with
the same loader, and refuses it when it differs from the policy the play
holds: two `host_headroom_mb` lines are a refusal, whichever is last. The
hardware report that selects the host profile, for standard and VFIO
Machines alike, and the registered service receipts whose reservations
are kept free are read the same way: a report that names two profiles,
or a service that states its reservation twice, is refused. The
reservations reach the resolver as JSON, where a repeated key is refused
at any depth.

The receipt is first read before the operation holds the Machine's lock.
Under the lock it is read again, and an operation whose receipt changed in
between stops without changing anything: another operation completed
while it waited, and what it decided from is no longer what is recorded.
A start reads the domain's power state again under its locks, and refuses
one that is no longer shut off: another start may have launched it
without changing the receipt. The resolver refuses a candidate that the
live libvirt reading already counts among the active domains.

A missing receipt is an answer only where it establishes that no
transaction exists yet, and then no fact of an earlier read survives it.
After a creation, a disk expansion or a reconfiguration has committed,
the receipt is read back and must exist and record what was committed
(for a reconfiguration, the whole new receipt); otherwise the transaction
fails, and a reconfiguration is rolled back.

Before the first definition change, the saved managed XML must describe
the inactive domain on every managed field and on the whole disk
inventory: a disk only one of them has is a refusal. If the transaction
fails, libvirt gets back the inactive definition captured before the
change, and the managed XML and the receipt get back their saved copies.
The run reports a restoration only once the definition has been read back
successfully and compared with the captured one, and the two files
compared with their copies; otherwise it says that the recovery is
incomplete and that the Machine must not be started. A `--check` start
runs the same transaction up to its prediction, so what would refuse the
reduction refuses the prediction.
The evidence records which limit bound the calculation in
`limiting_factor` (`budget`, `ceiling` or `available`).

A refusal is one sentence that names the limit that decided and the remedy
that moves it, with the numbers that produced it and no path:

- `available`: the request or image minimum, what fits, current
  availability and the host headroom. Close programs on the host.
- `budget`: what is left to promise, what running virtual machines hold
  and what registered services reserve. Stop a virtual machine; when none
  is running, review the service registrations, whose reservations outlive
  every shutdown.
- `ceiling`: where automatic sizing stops for this Machine. Reconfigure it
  or give it a fixed size.
- An explicit size under the image minimum: choose a larger size.

A smaller size is offered only while the image minimum still fits the
deciding limit. When commitments already exceed the pool, the sentence
says that nothing is left; it never prints a negative amount.

## Consequences

- The pool follows MemTotal without an edit; `max_auto_memory_mb` does not,
  so a RAM upgrade is a profile review.
- Service VMs are never counted twice.
- QEMU overhead scales with the number of active domains and includes the
  candidate.
- Standard overcommit is explicit and data-driven; VFIO remains physical-only.
- An automatic Machine created or started on a busy host keeps the smaller
  size on an idle one. It grows back only when the operator reconfigures
  it, never as a side effect of a start.
- A start may change the memory of a domain without the reconfiguration
  confirmation in one case: a size that the receipt and the spec both record as automatic
  and that became smaller, same profile and vCPUs, under the capacity lock.
  A Machine created before the receipt recorded the request needs one
  confirmed reconfiguration before a start may reduce it. The definition is
  rendered again from the current device contract, as in a confirmed
  reconfiguration. The only other redefinition a start makes is the GPU shape
  it was asked for ([ADR 0019](0019-gpu-lease.md)), which never changes the
  size or the receipt.
- The budget shown in diagnostics is still the commitment budget alone. It
  can exceed what a start resolves from live availability.
- CI validates consistency without pretending to validate fit.
- M2 can implement the arithmetic directly without interpreting ambiguous
  prose.
