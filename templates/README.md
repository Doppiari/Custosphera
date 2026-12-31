# HyperLab machine templates

This directory contains reviewed product Templates / Presets.

The product hierarchy is:

    Golden Image -> Template -> Machine

A Template is checked-in product policy. It is not a running VM and does not
carry runtime observations.

## Published Templates

| Template | Golden Image | Machines it offers |
| --- | --- | --- |
| [`workstation-dev`](workstation-dev.yml) | `arch-dev-20261003` | permanent, VFIO, dev network, GPU class `dev`, the GPU lease, Linux Looking Glass |
| [`workstation-dev-standard`](workstation-dev-standard.yml) | `arch-dev-standard` (placeholder; draft) | permanent, standard device, dev network, no GPU |
| [`workstation-personal`](workstation-personal.yml) | `arch` | permanent, standard device, clean network, no GPU, the personal profile |
| [`server-arch`](server-arch.yml) | `arch` | permanent or disposable, standard device, dev, services or lab network, SSH only |
| [`server-debian`](server-debian.yml) | `debian-server` (not built; draft) | permanent or disposable, standard device, dev, services or lab network, SSH only |
| [`server-fedora`](server-fedora.yml) | `fedora` | permanent or disposable, standard device, dev or lab network, SSH only |
| [`gaming-clean`](gaming-clean.yml) | `arch` | permanent, VFIO, clean network, GPU class `clean`, the GPU lease, Linux Looking Glass, a disk of at least 100 GiB; no game was played on it yet |
| [`gaming-dirty`](gaming-dirty.yml) | `arch` | permanent, VFIO, dirty network, GPU class `dirty`, the GPU lease, Linux Looking Glass, a disk of at least 100 GiB; no game was played on it yet |
| [`svc-jellyfin`](svc-jellyfin.yml) | `debian-server` (not built; draft, [ADR 0031](../docs/adr/0031-service-appliance-templates.md)) | permanent, standard device, services network, the appliance of `service-specs/svc-jellyfin.yml` |
| [`browser-disposable`](browser-disposable.yml) | `arch-browser` (placeholder; draft, [ADR 0030](../docs/adr/0030-disposable-browser-image.md)) | disposable only, standard device, dirty network, no GPU |

`workstation-dev` offers only VFIO Machines: its image carries the
NVIDIA-only session of the workstation it was captured from. It offers no
disposable Machines: its account and rice are applied after the first boot
and a disposable Machine discards everything at every stop. Creating a
Machine from it: [`../docs/first-machine.md`](../docs/first-machine.md).

`workstation-personal` uses the upstream `arch` image and not
`arch-dev-20261003`: that image carries the NVIDIA-only session of a VFIO
workstation and its network list is bound to its receipt, so the desktop is
installed at the first profile pass instead.

`gaming-clean` and `gaming-dirty` use the upstream `arch` image too: the first
profile pass installs the desktop, the NVIDIA driver and the programs, Steam
and Heroic in the first, Lutris and Wine in the second. That image is 2 GiB,
so both Templates set `minimum_disk_gib`, the smallest disk they are useful
with. Balanced and Performance give at least that much, and a custom disk
below it is refused. A Template without the field keeps the sizes its image
gives. The placeholders `arch-gaming-clean` and `arch-gaming-dirty` keep their
ids for a Workbench capture, which would make a creation faster.

The server Templates offer disposable Machines too. Their disk is a libvirt
transient disk, so every stop throws away what the Machine wrote and every
start is a first boot from the sealed image, with new SSH host keys
([ADR 0018](../docs/adr/0018-disposable-discards-on-stop.md)).

Every Template names its `class` (server, workstation, gaming, services or
disposable), and the class bounds the networks, devices, GPU profiles,
lifecycles and Looking Glass it may offer
([ADR 0029](../docs/adr/0029-template-review-gate.md)). A Template outside
its class fails the schema validation and the factory's catalogue.

A draft says what it waits for in `draft_reason`, one sentence that the
catalogue and the Create view show; it goes when the status becomes `ready`.

## GPU lease

A Template may say `gpu_lease: optional`
([ADR 0019](../docs/adr/0019-gpu-lease.md)). A Machine made from it with the
`vfio` device may then run with the GPU or without it: its record carries
`gpu_lease: optional`, and so does the VM spec generated from the record. A
Machine made from the same Template with the `standard` device carries
nothing, and neither does any Machine of a Template without the field, whose
VFIO Machines keep the GPU on every run.

The review gate takes the field only:

- from a `workstation` or a `gaming` Template; a server, services or
  disposable Template is refused;
- beside the `vfio` device capability;
- on a Linux image whose manifest supports both `standard` and `vfio`, since
  a run without the GPU is a standard guest;
- with the value `optional`: any other value is refused, a null included,
  because the key being there is the request.

The schema validation refuses a wrong class, a missing `vfio` device and a
wrong value. The image is compared by the factory's catalogue, which fails
closed on such a Template as on any invalid one.

The factory and registry reject repeated YAML keys in a Template, an image
manifest or a Machine record, even when both values agree. This includes
keys inside a mapping such as `supports.standard`, and a second YAML merge
key (`<<`) in one mapping.

A Machine keeps what its Template offered on the day it was made. A Template
that gains the field later does not give the lease to the Machines it already
has, and a record that carries it with the `standard` device, or with another
value, is refused.

When a Template offers both devices and defaults to `vfio`, choosing
`standard` leaves the Machine's GPU handoff profile null. Supplying a
non-null profile with `standard` is an error.

`defaults.gpu_handoff_profile` must always be there, with an explicit null
when the default device is `standard`. The factory refuses a Template without
the key, whatever device the Machine asks for.

`workstation-dev`, `gaming-clean` and `gaming-dirty` offer the lease, and no
other published Template does. Their Machines are created with the GPU, which
the first profile pass needs. A gaming Machine without it is for downloads and
settings: games need the card.

Checked-in VM specs remain development and hardware fixtures.

runtime       user-created Machine records outside Git

User-created Machine records belong to the user-owned host-side runtime registry, not to
this directory and not to vm-specs/.generated.

## GPU handoff policy

`network_profile` and `gpu_handoff_profile` are separate authorities.

`network_profile` defines the Machine's network identity and therefore its
managed provenance / presentation identity.

`gpu_handoff_profile` is only a reviewed host hardware contamination class for
the existing monotonic GPU handoff policy. It does not rename or reclassify the
Machine's network identity.

For example, a future GPU-accelerated service workload may remain
`network_profile: services` while requesting `gpu_handoff_profile: dev` when
that combination is explicitly allowed by its reviewed Template.

The privileged provisioning path must materialize that requested GPU handoff
policy into the root-owned hook configuration before the Machine may own the
GPU. The user-owned Machine registry is never sufficient authority by itself.

## VM-spec projection

A product Machine may be projected into `vm-specs/.generated/` only as a
derived compatibility adapter for the existing guest planners, Ansible
transactions and libvirt lifecycle.

The generated VM spec is not persistent Machine authority. The Machine record
outside Git remains authoritative for product intent, Template version and
Golden Image digest. The derived adapter carries the pinned Golden Image digest
so a previously generated spec cannot silently follow a later reseal of the
same image identifier.

For VFIO Machines, successful projection is not sufficient authorization to
start the domain. The requested `gpu_handoff_profile` must also be reconciled
through the reviewed privileged host policy before the root-owned qemu hook may
permit GPU ownership.

## Privileged GPU policy materialization

Checked-in hardware fixtures continue to use the reviewed static
`/etc/gpu-handoff/domains` map.

A C10 Machine-derived VFIO spec carries the `managed-machine` tag and an
explicit `gpu_handoff_profile`. During a privileged guest lifecycle operation,
HyperLab materializes that exact request as a root-owned 0644 entry below
`/etc/gpu-handoff/domains.d/`.

The qemu hook merges the static fixture map and this root-owned managed-Machine
surface before applying the monotonic GPU contamination ladder. Duplicate domain
identities, redirected policy files and unknown handoff profiles fail closed.

The user-owned Machine registry and the derived VM spec never write this policy
directly and are not sufficient authorization for physical GPU ownership.

Runtime diagnostics preserve that distinction. `gpu_handoff_profile` is the
requested value carried by managed libvirt metadata, while
`gpu_trust_profile` is published for a product Machine only after the
root-owned `domains.d/<machine>.conf` surface has been observed as safe and
consistent. Missing, unsafe or mismatched root policy fails closed in product
runtime matching and is reported as configuration drift.

## Product Machine inventory

`hyperlabctl machine list` reads only persistent C10 Machine records.
`hyperlabctl machine inventory` overlays matching host-observed runtime facts
onto that product registry.

A libvirt domain does not become a product Machine merely because it exists.
Checked-in fixtures such as `arch-dev-vfio`, and external or otherwise
unregistered domains, remain visible through Diagnostics/raw inventory but are
excluded from the normal Machines workspace.

On a first install with no persistent Machine records, the product inventory is
valid and empty even if fixture domains already exist in libvirt.

Persistent Machine intent never claims observed runtime state or provenance.
Until a matching managed runtime domain is observed, a Machine is presented as
not created, runtime unavailable, or configuration drift with unclassified
provenance.

`hyperlabctl machine create` creates persistent intent only. It does not define
or start a VM. `hyperlabctl machine project` writes the derived legacy VM-spec
adapter as a separate explicit step.
