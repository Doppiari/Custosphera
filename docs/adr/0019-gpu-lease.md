# ADR 0019 - A GPU-capable Machine leases the GPU for one run

Status: accepted (2026-11-05, operator's decision). Amended on 2026-12-31:
`workstation-dev` offers the lease
([amendment](#amendment-2026-12-31-workstation-dev-offers-the-lease)), and so
do `gaming-clean` and `gaming-dirty` ([Decision](#decision)).

The decision is recorded in the operator's private notes
(operator-observed, unpublished), in the 2026-11-05 task entry for ADR 0019
and its initial GPU choices, and Nitro session step 11 at 19:31. The
operator accepted the design read at `main` commit
`1e42308a863180590fc9b2a209b41227978b8a4f`: the initial optional lease is
for `workstation-dev-standard` only, with a default start without the
dedicated NVIDIA GPU. Other Templates require separate future decisions.
This records design acceptance without adding implementation or hardware
evidence.

The prerequisite order agreed on 2026-10-04 remains: first
`workstation-dev-standard`, then the Create view proven on Nitro, then the
lease. That historical agreement set the order; the 2026-11-05 decision
settles the initial Template and default. Implementation still waits for
the open preconditions below.

## Context

[ADR 0016](0016-gpu-shared-definition-running-lease.md) lets several managed
VFIO domains name the GPU while only the running one owns it. Every VFIO
Machine still always starts with the GPU: its definition carries the
`<hostdev>` functions, the kvmfr device for Looking Glass and the fixed
SPICE port. Roadmap milestone 5b asks for more: a development Machine that
starts without the GPU for everyday work and restarts with it for Blender
or CUDA, and services Machines that may use the GPU through a reviewed
handoff profile.

libvirt starts a persistent domain only with its persistent definition, and
neither the NVIDIA functions nor the kvmfr ivshmem device can be hot-plugged
reliably into a running guest. Owning the GPU is therefore a property of one
run, fixed when that run starts.

## Decision

- **Initial scope and default.** Only `workstation-dev-standard` is selected
  for the initial optional lease, and its default start will be without
  the dedicated NVIDIA GPU. A different mode is selected only while the
  Machine is stopped; only one Machine uses the GPU at a time. Other
  workstation and services Templates remain future design space, outside
  this initial rollout and subject to separate decisions and Template
  review. 2026-12-31: `gaming-clean` and `gaming-dirty` offer the lease too.
  On 2026-12-26 the operator asked that every Machine that may hold the GPU
  can also be started without it, chosen at start (operator-observed,
  unpublished). As with `workstation-dev`, their Machines are created with
  the GPU, and one made before this change keeps it on every run.
- **Capability.** A Template may offer `gpu_lease: optional` beside the
  existing `vfio` device capability. A Machine created with it is
  GPU-capable: it may run with the GPU or without it. A Machine without it
  keeps today's behaviour, the GPU on every run.
- **Two reviewed shapes.** The guest planner renders two domain definitions
  for a GPU-capable Machine: the VFIO shape of today, and a standard shape
  with no `<hostdev>`, no kvmfr device and an emulated display. The lease
  mode is recorded in the HyperLab domain metadata.
- **Start chooses.** A managed start takes `gpu: with | without`. Under the
  global GPU lock and the capacity lock, with the domain shut off, it
  defines the chosen shape, re-runs the existing ownership and ladder checks
  for a run with the GPU, and starts. The definition left behind is the
  shape that was last asked for: the shape of the last run, unless the
  start was refused or failed after the definition, which leaves the chosen
  shape defined and never run. A start never edits a running domain.
- **Validation accepts exactly two shapes.** The managed XML contract
  compares a GPU-capable domain against both reviewed shapes and accepts
  only an exact match with one of them, reporting which; any other drift is
  still refused.
- **The ladder sees only real GPU use.** The qemu hook lowers the recorded
  level only when the domain XML it receives carries PCI passthrough. A
  mapped Machine starting without the GPU leaves the ladder untouched; an
  unmapped domain with passthrough is still refused. The ladder still
  guarantees that a lower-trust GPU use never precedes a higher-trust use in
  the same boot.
- **Services.** A services Machine may be GPU-capable only through a
  handoff profile its Template allows; the static rule that excludes
  services from the GPU is replaced by that Template review. This generic
  support does not select any services Template for the initial lease.
- **The shell** shows the lease: Start offers *with GPU* and *without GPU*
  for a GPU-capable Machine, and the card states which one the current run
  has, from the domain observed by the host, never from the guest.

### Amendment (2026-12-31): `workstation-dev` offers the lease

On 2026-12-01 the operator extended the lease to the Templates of the
Machines they run with the GPU, and let its software be built and tested
before the preconditions below are met on hardware. The source is the
operator's private notes (operator-observed, unpublished).
[`workstation-dev`](../../templates/workstation-dev.yml) is the first such
Template and now says `gpu_lease: optional`. This amends "Initial scope and
default" for that Template alone:

- Its Machines do not start without the GPU by default. A Machine is created
  with the GPU, because the profile its provisioning applies refuses to
  install the NVIDIA driver while no NVIDIA function is visible in the guest.
  A start that asks for nothing keeps the shape the Machine is defined in.
  The Machines pane has no such start for these Machines: it always asks,
  with the GPU or without it.
- A Machine made from it before this change has no lease and keeps the GPU
  on every run. There is no migration.
- `workstation-dev-standard` stays the Template selected on 2026-11-05, a
  draft without the `vfio` device, and the v1 release gate still names it.
- Every other Template still needs its own decision, and so does another
  default for `workstation-dev`. The two gaming Templates have theirs, under
  "Initial scope and default".
- A run without the GPU has no Looking Glass device: its desktop is reached
  on the Machine's console.

## Preconditions before implementation

1. An image that has a working session on both shapes. The sealed
   `arch-dev-20261003` carries an NVIDIA-only session; a GPU-less run would
   have no desktop. `workstation-dev-standard`, captured from `arch-dev`,
   is the first candidate. The role's part is built (software-verified in
   `tests/guest_login_without_gpu_contract.py`): the login hook of an
   NVIDIA session starts the session on the emulated display when the
   guest's PCI bus has no NVIDIA display function, and waits for the card
   as before when it has one. No sealed image carries that hook: a
   `workstation-dev` or gaming Machine gets it from its profile pass. No run
   without the GPU has shown a desktop on hardware: the precondition stays open.
2. A Nitro test of the define-then-start sequence with the real NVIDIA
   functions: GPU run, GPU-less run, GPU run again in one boot, Looking
   Glass on the GPU run, SPICE on the GPU-less run, and the ladder level
   after each.
3. The Create view accepted on Nitro, after `workstation-dev-standard`
   readiness and before the lease, as the agreed order requires.

The initial Template and default are decided on 2026-11-05, not an open
precondition. None of the image, Create acceptance or physical transition
preconditions above is completed by that decision.

## Implementation status

- Built: the hook's part (software-verified in `tests/hook.bats` and
  `tests/gpu_handoff_xml_contract.py`). A mapped domain whose prepare XML
  carries no host device leaves the ladder untouched; any `<hostdev>`, PCI or
  not, and any hostdev interface is ranked as before.
- Built: the spec key, the planner and the two rendered shapes
  (software-verified in `tests/gpu_lease_shapes_contract.py`). A VM spec may
  say `gpu_lease: optional`; the planner accepts it only for a `vfio` spec on
  a Linux image that supports both devices. The domain template then renders
  the shape named by `guest_gpu_render`, or else the one validation found the
  Machine in, or else `with`; the metadata says which in `gpu-lease`:
  - `with` is the VFIO shape of today;
  - `without` is the same Machine without the GPU functions, without the
    Looking Glass command line and without the CPU pinning. The pinning goes
    so that a run without the GPU is never bound to the cores reviewed for
    the Machine that holds it. Nothing reserves those cores: the host's
    scheduler may still place the unpinned run on them. Everything else
    stays as reviewed for this Machine: the inputs, the SPICE socket, the
    emulated VGA, the memory and the absent balloon.
- Built: managed XML validation (software-verified in
  `tests/gpu_lease_validation_contract.py`). Every lifecycle operation
  compares a GPU-capable Machine with both reviewed shapes in the fields
  the platform manages, refuses a difference from both in any of those and
  names the shape the Machine holds. For these Machines the fields include
  host devices of every kind and whether there is CPU pinning: the vCPU,
  emulator and I/O thread pins, the I/O thread, the disk's use of it and the
  topology. Not compared: which cores the pinning names and the values of
  the topology, the guest's sleep settings (`<pm>`), and whatever else
  libvirt keeps in the document. Contracts older than the current one (the DAC pin, the SPICE
  sound, the playback-only codec, the Machine's own QEMU identity) are
  recognised only in the shape with the GPU. Whatever redefines the Machine
  afterwards (a reconfiguration, the smaller allocation of a start, a reset)
  keeps the shape it holds; a new Machine is created with the GPU.
- Built: the choice at start (software-verified in
  `tests/gpu_lease_start_contract.py`,
  `tests/gpu_lease_start_refusals_contract.py` and the task order in
  `tests/guest_order_contract.py`). `playbooks/vm-start.yml` takes
  `guest_start_gpu`, `with` or `without`:
  - before either shape can be defined, the device planner reads the
    hardware report and the reviewed host profiles, refusing duplicate
    keys and links. The selected profile's PCI IDs and CPU pinning must
    agree with the values supplied by the play;
  - on a shut-off Machine in the other shape, the start holds the GPU lock and
    the capacity lock, reads the power state again and defines the chosen
    shape through the reviewed offline reconfiguration. That transaction
    restores the previous definition when anything in it fails, and also when
    libvirt then holds the other reviewed shape. The receipt keeps its
    values. A smaller automatic allocation in the same start keeps the shape;
  - before a definition with the GPU is written, a domain HyperLab does not
    manage must not name the same functions, running or not (ADR 0016);
  - the check that no other running Machine has the GPU or its Looking Glass
    device follows, and only for a run with the GPU. When it refuses, the
    Machine stays defined with the GPU, as it was asked. A prediction makes
    the same check on the definition it would write;
  - a running Machine is never changed. An explicit choice must match both
    the shape seen before any lock check and the one Start observes when
    it validates again. Neither case acquires a lock, including the lock
    for publishing a disposable Machine's new SSH identity;
  - without a choice the start runs the defined shape: the one the Machine
    last ran or was last asked for. Power Cycle, the start after a creation
    and every other operation always do this. A choice given to one of them is
    refused before it writes, locks or stops anything.
- Built: how the inventory reads the Machine (software-verified in
  `tests/c10_gpu_policy_observability_contract.py`,
  `tests/c10_machine_cli_product_inventory_contract.py` and
  `tests/host_machine_actions_bridge_contract.py`). `hyperlabctl` reads
  `gpu-lease` from the live metadata and publishes it as `gpu_lease` in
  `vm list --json`: `with`, `without`, or null for any other value and for a
  domain it could not read. A product Machine whose metadata says `vfio` and
  `without`, and that holds no PCI host device, has its root-owned policy
  compared as a Machine with the GPU has:
  - with the policy it asked for it is `verified`, so the product inventory
    shows it as its record's Machine and its diagnostics can be collected;
  - with no policy or another one, the doctor reports the policy as
    unverified and the inventory shows drift, as for a run with the GPU;
  - without that word, a policy beside a Machine that holds no host device
    is still a leftover the doctor asks to remove, and diagnostics refuse a
    GPU-capable Machine without its GPU.

  Not compared: the lease of the record with the one in the metadata. A
  Machine without a host device is not a GPU holder, so the ladder and the
  memory budget count it as any other.
- Built: the two starts as reviewed host operations (software-verified in
  `tests/m3_cockpit_contract.py`,
  `tests/host_operation_lifecycle_contract.py`,
  `tests/surface_provenance_contract.py` and
  `tests/host_operation_qml_contract.py`). The action registry has
  `vm.managed-start-gpu` and `vm.managed-start-no-gpu`: the managed start with
  `guest_start_gpu=with` or `without`. The choice belongs to the action; no
  caller passes it. The operation launcher accepts both and holds them on the
  Machine with every other operation, so one Machine never has two unfinished
  starts, whichever of the three actions each used. Their terminal is proven
  a host window while it asks for the become password, as the managed
  start's is, and the shell's tracker reads each as a Start, verified by a
  fresh reading that shows the Machine running. `vm.managed-start` is
  unchanged and starts the defined shape.
- Built: the two starts in the Machines pane (software-verified in
  `tests/host_machine_actions_bridge_contract.py`,
  `tests/host_quickshell_runtime_contract.py` and
  `tests/host_operation_qml_contract.py`). For a Machine whose spec has the
  lease, **Power** shows **Start with the GPU** and **Start without the
  GPU** and no **Start**; every other Machine shows **Start**. The shell's
  bridge answers the verbs `start-gpu` and `start-no-gpu`, which launch
  `vm.managed-start-gpu` and `vm.managed-start-no-gpu`, for a shut-off
  Machine of ours with the lease:
  - the start with the GPU is refused, with the reason on the row, while
    another domain that is not shut off holds a passed-through device or
    could not be read, while `hyperlabctl trust` does not answer with a
    ladder it trusts, and while the Machine's GPU profile is a level this
    boot no longer reaches. The start without the GPU stays offered;
  - this is advice for the pane, read without privilege. The playbook
    checks the holders again under the GPU lock and the hook decides the
    ladder, so a refusal the bridge did not foresee still stops the start;
  - a Machine without the lease is refused both verbs and costs no extra
    reading. `start` is unchanged and starts the defined shape.
- Built: the card's GPU line (software-verified in
  `tools/hyperlabctl/tests/test_render.py`). For a domain whose metadata
  carries the lease, `hyperlabctl` words the line from the domain the host
  observes: *Running without the GPU* for a running Machine defined without
  it that holds no host device, and *Starts with or without the GPU* for
  one that does not run, in any other state that was read and in either
  shape, since a refused start leaves the shape that was asked for and
  nothing records the last run. The holder named by the GPU reading and an
  unread state are still said first, a run with the GPU reads as before,
  and the list and tile words are unchanged.
- Built: the offers of `workstation-dev`, `gaming-clean` and `gaming-dirty`
  (software-verified in `tests/c10_published_template_contract.py`). A `vfio`
  Machine made from one of them records the lease, its spec and its plan
  carry it, its first definition is the shape with the GPU, and its
  provisioning steps are those of the same Machine without the lease. No
  other Template offers it.
- Not built: Looking Glass on a run without the GPU. The Sway cockpit starts
  the defined shape; the Sway command palette lists the two actions with
  every other privileged one and only shows their command. Every VFIO
  Machine, one with the lease included, is still created with the GPU.
- Activation: a Machine made from one of those three Templates since that
  Template offers the lease, or one whose hand-written spec has the lease, started
  from the Machines pane or with `guest_start_gpu`. The selected
  [`workstation-dev-standard` Template](../../templates/workstation-dev-standard.yml)
  remains `draft`, with `standard: true` and `vfio: false`. This decision
  neither promotes it nor makes it runnable in both shapes.
- The preconditions above still hold for any Template that offers the lease:
  the change of shape has not been tried on hardware. The existing trust
  ladder, ownership checks and fail-closed refusals remain.

## Consequences

- The domain definition changes between starts, so `virsh dumpxml
  --inactive` shows the shape that was last asked for. That is the last
  run's shape, or the shape of a start that was refused or failed after
  the definition: it is not evidence that the Machine ran in that shape,
  and nothing records the last run. Diagnostics reports the lease mode from
  the metadata.
- A crash between define and start leaves a valid reviewed shape defined,
  which validation accepts and the next start replaces.
- `local-ai` and other GPU services remain future possibilities on the same
  rules, requiring separate decisions beyond the initial rollout.
