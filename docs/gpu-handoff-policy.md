# GPU handoff policy

The discrete GPU is passed to at most one guest at a time. Once a guest has
used it, the device may carry state that guest wrote. The GPU handoff policy is
the host-owned rule that decides which guest may take the device next in the
same host boot.

This document records the decision and the vocabulary around it. The
implementation lives in `roles/gpu_handoff/files/qemu` (the libvirt hook),
`roles/gpu_handoff/files/xml-preflight.py` (the prepare XML check),
`tools/gpu_handoff_policy.py` (the root-owned managed policy tool) and the
guest planners.

## The ladder

```text
clean  3
dev    2
dirty  1
lab    0
```

Each GPU-capable domain maps to one handoff profile. On the libvirt `prepare`
phase of a mapped domain whose XML carries passthrough, the hook compares the
domain's level with the level recorded in `/run/gpu-handoff/trust` for the
current boot:

- equal or lower: the domain may take the GPU and the recorded level drops to
  its level;
- higher: refused. Only a host reboot clears the record and raises the ceiling
  again.

The level moves only for real passthrough. A mapped domain that starts without
a host device is accepted at any recorded level, even a corrupt one, and
leaves the record as it is: no lock is taken, no level is read or written, no
refusal is recorded and no state directory is created. Its policy must still be
valid: a corrupt or empty rotation, or an unknown profile, refuses it like any
other mapped domain.

`/run` is a tmpfs, so the record never survives a reboot. A missing, redirected,
corrupt or duplicated policy input is a refusal, never a default.

## The state transaction

Reading the recorded level, comparing the request and committing the new level
are one transaction. libvirt may run `prepare` hooks for different domains at
the same time (a manual `virsh start`, autostart), so without serialization a
cleaner request could read a stale level and overwrite a dirtier one committed
in between.

```text
/run/gpu-handoff/            real directory, never a symlink
/run/gpu-handoff/lock        hook-owned flock(2) lock, mode 0600
/run/gpu-handoff/trust       the committed level, mode 0644
/run/gpu-handoff/trust.*     a commit in progress, never read
/run/gpu-handoff/refused     the last ladder refusal, mode 0644, never read by the hook
/run/gpu-handoff/refused.*   a refusal record in progress, never read
```

For a mapped domain whose XML carries passthrough the hook:

1. creates the state directory if needed and refuses one that is a symlink;
2. creates the lock privately if needed, refuses a lock that is a symlink or
   not a regular file, and waits at most 10 s for an exclusive `flock`; any
   failure to create, open or acquire it refuses the start;
3. under the lock, refuses a `trust` that is a symlink, not a regular file,
   unreadable or not a number, and refuses a request above the recorded level;
4. writes the new level to a `mktemp` file in the same directory, makes it
   `0644` (the desktop reads the level without privilege) and renames it over
   `trust`.

Any failure in step 4 exits nonzero and removes the temporary file, and the
previous `trust` stays byte-identical: a failed write can never leave a missing
or truncated level that would authorize a cleaner domain later. HUP, INT and
TERM refuse the start with status 1 at any step. Between the creation of the
temporary file and the moment the hook records it as its own, such a signal is
held and acted on right after, so the file is removed in that window too. The
kernel releases the lock when the hook exits, whether it succeeded, refused,
was interrupted or was killed. A hook killed with `SIGKILL` may leave a
`trust.*` file behind; it is never read, and the next reboot clears it.

When step 3 refuses a request above the recorded level, the hook prints its
reason unchanged and then records it for the desktop, still under the lock:
`domain <name>`, `at <epoch seconds>` and `reason <the printed line>`,
written to a `mktemp` file in the same directory, made `0644` and renamed
over `refused`. A `refused` that is a symlink or not a regular file is left
alone. The refusal stands whether or not it could be recorded; a failure
adds one more line to stderr and the previous record stays byte-identical.
The hook never reads `refused` back, so it cannot influence a decision.
Every other refusal (configuration, XML preflight, the lock, a redirected
or corrupt `trust`) is not recorded: `hyperlabctl` then reports no known
refusal, which is all it knows.

The lock is the hook's own. The managed start's GPU and capacity locks are
directories in `/run/hyperlab-guest-locks`, taken by the playbook around
`virsh start`, GPU first. Like the hook's state they end with the boot, so a
start cut short by a power loss refuses nothing after it; a lock of the
current boot is never replaced, and the refusal names it, its age and how to
release it
([problem](../problems/start-locks-outlived-a-boot.md)). The hook never takes them and the playbook never takes this one,
so a managed start whose hook runs inside them cannot wait on itself. The
managed locks order managed starts; this lock orders every `prepare` that moves
the ladder, managed or not.

The ladder is monotonic per boot by design. It does not try to prove that a GPU
reset removed guest state; it assumes it did not. That is why the decision is a
ladder and not a per-guest allowlist: what matters is the worst code that has
run on the device since boot.

`services` is a network identity, not a rung. A services Machine that needs the
GPU (a local inference service, for example) requests a reviewed handoff profile
explicitly, and its Template must allow that profile.

## Where a domain's profile comes from

```text
/etc/gpu-handoff/domains          static map for checked-in fixtures
/etc/gpu-handoff/domains.d/*.conf one root-owned file per C10 Machine
```

The static map is rendered from `gpu_domain_profiles` in
`group_vars/all/networks.yml`. The managed directory is written only by
`tools/gpu_handoff_policy.py` during a privileged guest lifecycle operation.
The hook merges both surfaces and refuses duplicate domain names, symlinks,
files whose name does not match the domain they describe, and unknown profiles.

The hook never reads the user-owned Machine registry or a VM-spec. Product
intent reaches it only after the privileged tool has written the root-owned
file.

## Prepare XML and reviewed QEMU arguments

Every `prepare` passes the XML that libvirt supplies on stdin through
`/usr/bin/python3 -I /etc/gpu-handoff/xml-preflight.py`, before the hook creates
its state directory or lock or reads the rung. Missing, malformed or oversized
XML, a document type, and a missing, duplicated or mismatched domain name
refuse. This is a structural policy preflight, not a replacement for libvirt's
complete domain schema validation. Other hook phases retain their immediate
success without reading XML or policy.

When it accepts, the preflight prints exactly one word on stdout, after every
check has passed: `passthrough` when the XML contains any `<hostdev>` element,
of any mode or type (PCI, USB, mediated device), or any
`<interface type='hostdev'>`; `none` otherwise. A refusal prints nothing there.
The hook keeps the word to itself and refuses any other answer, for every
domain and before it creates or reads any state. The reviewed Looking Glass
arguments below are not passthrough and do not change the answer. A USB device
moves the ladder too: the reading is conservative on purpose.

A domain absent from both mapping surfaces passes without touching state only
when its XML has no PCI `<hostdev type='pci'>`, hostdev
`<interface type='hostdev'>`, or QEMU namespace extension. Elements and
attributes are parsed, independent of XML quote style, whitespace and attribute
order. The QEMU namespace is identified by its URI,
`http://libvirt.org/schemas/domain/qemu/1.0`, rather than the spelling of a
prefix. An unmapped `-device vfio-pci` extension therefore refuses even when
its namespace prefix is renamed. The domains provider still reports unmapped
PCI hostdev domains as `domains.unguarded_vfio` before a start.

A mapped domain may have no QEMU extension, or exactly the existing Looking
Glass extension in `roles/guest/templates/domain.xml.j2`: one top-level
command-line block with four arguments in this order:

1. `-device`;
2. the template's `ivshmem-plain` object, with id `shmem0` and memdev
   `looking-glass`;
3. `-object`;
4. the template's `memory-backend-file` object, with id `looking-glass`, the
   approved kvmfr path and byte size, and `share:true`.

Argument **values must match the template's literal syntax**; the helper does
not evaluate or execute their contents. Extra or duplicate blocks, arguments,
properties or environment elements, an added device, mismatched ids, path
changes and size drift refuse. A future change to that syntax requires review
and a corresponding preflight change. Rejecting every command-line block
would also reject the reference workstation's Looking Glass device.

`gpu_handoff` installs the helper and `/etc/gpu-handoff/looking-glass.json`
as root:root `0644` below root:root `0755` `/etc/gpu-handoff`, before publishing
the hook as root:root `0755`. The JSON policy derives `device` and `size_bytes`
from the shared `hyperlab_looking_glass_device` and
`hyperlab_looking_glass_shm_mb` configuration in
`group_vars/all/looking-glass.yml`; it never derives limits from incoming XML.
A missing or failed helper, or a missing, redirected, unreadable, writable by
others, wrongly owned, malformed or duplicated transport policy refuses every
prepare. Python runs isolated (`-I`), so neither `PYTHONPATH` nor the
helper's directory can supply a module. There is no runtime import from a
writable checkout and no new third-party Python dependency.

After the normal reviewed host apply, read back the installed artifacts:

```bash
cmp roles/gpu_handoff/files/qemu /etc/libvirt/hooks/qemu
cmp roles/gpu_handoff/files/xml-preflight.py /etc/gpu-handoff/xml-preflight.py
stat -c '%U:%G %a %n' /etc/gpu-handoff /etc/libvirt/hooks/qemu /etc/gpu-handoff/xml-preflight.py /etc/gpu-handoff/looking-glass.json
python -m json.tool /etc/gpu-handoff/looking-glass.json
```

Both comparisons must exit 0. The modes and owners must match those above;
the current shared 1920×1080 configuration renders `device` `/dev/kvmfr0`
and `size_bytes` `67108864`. Check configured values again after any transport
configuration change. These are installation checks, not evidence of a live
Looking Glass start or physical input isolation. The software fixtures in
`tests/arch_dev_vfio_hardware_gate_contract.py` render the real reference
domain and send it through the actual copied hook/helper; `tests/hook.bats`
and `tests/gpu_handoff_xml_contract.py` prove the refusal paths and unchanged
state bytes in temporary directories.

## Authority and limits

Membership in the host's `libvirt` group grants unrestricted system libvirt
access and **root-equivalent host authority**. The host session and this
authority are already trusted. A become password prompt records an explicit
privileged operation; it does not confine what another process in that session
can do through libvirt. This hook guards managed policy and accidental or
unreviewed starts. It does not sandbox a hostile host owner, replace libvirt
authorization, establish a GPU lease or prove GPU reset sanitization.

The prepare preflight reads only the domain XML libvirt passes on stdin. Three
routes to a PCI device stay outside it, and each needs the same libvirt
authority: the `<emulator>` binary a domain names is not inspected, so a
wrapper could add its own arguments; an `<interface type='network'>` is not
resolved to its network's forward mode, so a network that forwards in
`hostdev` mode is not seen as passthrough; and a device attached to a running
domain (`virsh attach-device`) never reaches the hook, because libvirt's qemu
hook has no phase for a hot-plug. A mapped domain whose XML shows no other host
device is answered `none` on the first two routes as well, so the ladder does
not move for it.

The last route is reported, not refused.
`hyperlabctl doctor` reads every
domain's live XML (`virsh dumpxml` without `--inactive`); a document that is
not one `<domain>` with exactly one `<name>` matching the domain asked for is
unreadable. Each domain that is not shut off and holds a PCI hostdev or a
hostdev interface is compared with the policy the hook actually reads: the
installed `/etc/gpu-handoff/domains` and `domains.d`, never the checkout's
`gpu_domain_profiles`, which can differ until the next apply. A holder in
neither is an error naming it (`trust.gpu_outside_policy`), and the trust
section's `ladder_state` becomes `outside-policy`: the shell and
`hyperlabctl trust` then show the GPU state as **unknown, reboot to reset**
instead of the recorded rung, even when the rung itself cannot be read. The
state is `unverified` (`trust.gpu_holders_unverified`, unknown, never clean)
when a domain, the domain list or either installed surface cannot be read,
when both surfaces name the same domain (the hook then refuses every
prepare), or when an unmapped running domain carries a QEMU command-line
extension: the preflight refuses it at prepare, but what it adds to a running
domain cannot be read from the XML, so it is never called a confirmed holder.
`domains.unguarded_vfio` uses the same installed membership. The report lasts
only while the holder runs; nothing records it afterwards
([open record](../problems/gpu-held-outside-the-handoff-policy.md)).

A holder that the installed policy maps is compared with the recorded level.
The hook writes exactly the Machine's own level at a `prepare` with
passthrough, so any other level, higher or lower, or no level at all, means
that the record does not describe this use. It happens when a mapped Machine
starts without a device, which leaves the ladder alone, and receives one by
hot-plug, which the hook does not see. The doctor then names the Machine with
`trust.gpu_outside_policy` and the reason "holds the GPU at a rung the hook
never recorded for it", and the GPU state reads **unknown, reboot to reset**,
as for a holder outside the policy. A Machine hot-plugged while the recorded
level is already its own reads as recorded: that level is the right one for
it. When the level cannot be read, or the holder's profile has no level in
`gpu_trust_levels`, the state is `unverified`, never recorded.

One false alarm is accepted. While a Machine runs with the GPU, a plain
`virsh start` of a second GPU Machine, outside the managed flow, lowers the
recorded level at `prepare` before libvirt refuses the busy device. The first
Machine then holds the GPU at a level that is not its own, and the state reads
unknown, reboot to reset, although the second never used the GPU. A mapped
domain started by hand with only another host device, such as a USB one, has
the same effect, because every host device moves the ladder. The managed start
refuses a second GPU Machine before its `prepare`.

## The ceiling rule

A handoff profile may lower, never raise, the class that a ranked network
identity already implies:

| network_profile | allowed gpu_handoff_profile |
|-----------------|-----------------------------|
| clean           | clean, dev, dirty, lab      |
| dev             | dev, dirty, lab             |
| dirty           | dirty, lab                  |
| lab             | lab                         |
| services        | any profile its Template allows |

The Machine factory, `tools/guest_plan.py` and the root-owned policy tool each
enforce this rule. The root tool enforces it even for a plan that did not come
from the factory, because the `managed-machine` tag on a plan is a provenance
claim, not a boundary. Removing a policy skips the rule so a stale entry can
always be cleaned up. See
[`problems/managed-machine-provenance-claim.md`](../problems/managed-machine-provenance-claim.md).

## Vocabulary

| Field | Where | Meaning |
|-------|-------|---------|
| `network_profile` | Template defaults, Machine, VM-spec | network identity and host-owned provenance |
| `gpu_handoff_profile` | Template allowlist, Machine, VM-spec, libvirt metadata | requested contamination class for GPU handoff |
| `gpu_trust_profile` | provider output | handoff class observed on the root-owned policy surface |
| `gpu_policy_state` | provider output | for a product Machine: `verified`, `missing`, `mismatch`, `metadata-missing`, `unexpected`, `not-required`, or the policy-surface failure `unavailable`, `unsafe`, `collision`; for any other domain: `legacy-static` or `not-configured` |
| `device_capabilities` | Template | the device capabilities a Template offers (plural map) |
| `device_capability` | Machine | the one capability a Machine was created with |
| `device_profile` | VM-spec, guest plan, VFIO planner, root policy payload | the derived compatibility field; the Machine projection sets it from `device_capability` |

`device_profile` is kept in the derived layers on purpose. Renaming it there
would break the existing guest lifecycle without changing what it means.

## Known open work

- The managed policy surface and the unmapped-passthrough refusal have
  contract coverage. On Nitro, `dev-01`, created from `workstation-dev`, has
  its `domains.d` entry and runs with the GPU; the physical acceptance of
  that entry being matched at start, and of an unmapped passthrough domain
  being refused, is still open.
- A boot-scoped GPU lease (a GPU-capable Machine that may also start without
  the GPU) is decided in [ADR 0019](adr/0019-gpu-lease.md). The hook leaves
  the ladder alone for a run without passthrough, and a VM spec with
  `gpu_lease: optional` can be started with the GPU or without it
  (`guest_start_gpu` of `playbooks/vm-start.yml`). Defined without the GPU,
  the Machine keeps its `domains.d` entry, and `gpu_policy_state` compares it
  as for a run with the GPU: `unexpected` is only for a policy beside a
  Machine whose metadata does not say `gpu-lease="without"`. The Templates
  `workstation-dev`, `gaming-clean` and `gaming-dirty` offer the lease; no run
  without the GPU has been tried on hardware.
