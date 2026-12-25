# Missing observations in the Machines network band

Author: [importriri](https://github.com/importriri).

## What can be missing

An unreadable libvirt definition gives unknown gateway and DHCP values.
A readable definition can explicitly have no gateway or no DHCP range.
A null forwarding mode leaves both mode and outbound policy unknown.
The network inventory can be off, loading, stale or unavailable.

A Machine with unreadable interfaces could belong to any network. Its
absence from the confirmed set cannot establish an empty network. Raw
domains can also lack memory, vCPU or attachment information. Their source
contains no reviewed image-manifest OS. The native shell previously
discarded even the allocations that the raw source did provide.

## Display

Keep absent facts unknown. Pass through positive integer allocations for
external domains. The read-only group keeps its neutral identity even when
an observed interface belongs to a product network. The earlier provenance
filter hid every external domain. With an attachment filter, that would
hide domains on the selected network. Match the raw attachment while
retaining the separate group and managed-only band counts.

An incomplete inventory shows confirmed counts as lower bounds. When the
facts justify neither a lit nor a dark core, a current card still draws its
network-coloured outline. Its caption distinguishes uncertainty from a
confirmed empty network. Stale inventory withholds the core and labels the
counts unknown. The host name has a separate
[source gap](sfere-seal-host-name-has-no-source.md).

## A Machine with no domain

One Dev Machine had a generated spec but no libvirt domain. Inventory
returned the same null attachments used for unreadable interfaces. Clean,
Dirty and Lab lost their outlines, and Dev and Services showed lower bounds.
The readable domain list established absence, and the registry already held
the network used to project the spec. Inventory now returns that network
with a declared source. Dev includes the Machine only in its total. The
tile shows **Not created** and wraps the declared network heading within
its column. The operator can project a missing spec or provision a matching
one. The attachment check in Sfere excludes declarations so an absent
domain stays outside the seal.

A sequence used as a YAML key, an impossible date or a malformed explicitly
tagged timestamp in one generated spec could abort inventory for every
Machine. The spec reader reports the parse failure on that Machine. A finished receipt or a failure after domain
creation could also hide or skip the required create step after the domain
disappeared. The Machine pane keeps the receipt history and offers the command from
step one when the projection matches and the provisioning lock is idle.

A FIFO at the lock path could stall inventory before it checked the file
type. Inventory opens the lock in nonblocking mode and validates the open
descriptor. A missing lock permits creation. An unsafe state directory or
a lock that fails the provisioner's ownership, type or mode checks leaves
the lock state unknown and suppresses the command.

## Bridge-backed interfaces

A libvirt interface can name a bridge directly. Comparing that string
with a network name hid external attachments and misplaced registered
Machines. The domain reader keeps the source type. The same network XML
map used for traffic counters supplies bridge ownership for display. An
unreadable definition or duplicate owner leaves the mapping unknown.
A matching set of product metadata can establish the observed attachment
while the existing runtime check still reports configuration drift.

## Two networks

The inventory published the attachment of a drifted Machine only when every
interface was on the recorded network, and only for bridge sources. A Dev
Machine with a second interface on Lab therefore read **unknown**, although
both networks had been observed. The question "does this runtime prove the
recorded identity" had also decided what could be shown. The inventory now
publishes every observed network when the rest of the metadata matches. The
row still reports configuration drift, stays unclassified and gains no
action. One interface that cannot be placed keeps the whole list unknown.

## When the observed facts disagree

The disposable footer previously used the registry lifecycle even on a
configuration-drift row. A permanent runtime could therefore promise to
discard writes. Both layouts now require the inventory to confirm a
present, matching runtime before showing that promise.

Malformed shell attachment arrays also remain unknown. A valid empty
array still establishes the absence of attachments.

An unplaced stopped Machine had made the running count unknown everywhere.
The band now evaluates uncertainty about running separately from uncertainty
about the total. It also compares the reported mode with the reviewed
outbound policy. A NAT mode alone had advertised internet access on networks
with no matching policy.

The compact external layout hid the observed allocation, attachment and
read-only footer once a large inventory selected it automatically. Its two
lines now show those facts. Network polls had also replaced the focused
delegate. The band keeps a delegate for each retained network name while
its displayed facts change.

## Regression

The showcase contract exercises null interfaces, absent facts, stale reads,
a disabled reader, a multi-homed Machine and an external allocation.
[Machine showcase contract](../tests/machine_showcase_contract.py)
