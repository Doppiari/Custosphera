# Custosphera roadmap

Software verification and hardware evidence are separate. CI can prove that a
repository contract holds; only a named machine can prove that the hardware path
works.

A checked box that reports a hardware observation names its evidence in one
of two forms: `evidence:` and a link to an acceptance receipt in `docs/`, or
the words *operator-observed, unpublished* when the operator saw the result
and no sanitized record of it is published. Either form keeps the date and
the scope of that one observation. Neither is a replay of frozen release
commits or a full-pipeline acceptance; milestone 14 qualifies those.
`tests/docs_contract.py` checks that every such box carries one of the two
forms. It cannot check that the observation happened, or that a receipt is
enough for the claim.

## Current state

- **Repository verification:** guest runtime fixtures support user-installed
  Ansible while keeping their private environment (software-verified;
  [failure and regression](../problems/guest-contract-lost-user-installed-ansible.md)).
  A hosted CI rerun remains pending.
- **Encrypted Arch bootstrap:** validated on Nitro; the frozen release replay is
  still required.
- **Host KVM, networks and VFIO:** live Nitro validation passed.
- **Sway host desktop:** functional and idempotent on Nitro. The corrected drawer
  placement needs one visual recheck after cleanup.
- **Host desktop:** Hyprland is the primary session and Sway the second
  choice. The controlled first launch and the managed Ly/session lifecycle
  have scoped Nitro evidence. The native shell runs in the managed Hyprland
  session, with Sway/Waybar/GTK available for recovery. Physical Ly review
  remains open under [ADR 0059](adr/0059-visible-name-migration-boundary.md).
- **Windows workshop:** the workflow exists; private master evidence stays local.
- **Arch standard guest:** Nitro lifecycle gate passed.
- **Arch VFIO guest:** NVIDIA, kvmfr and Looking Glass video are proven. Final
  session persistence and input checks remain open.
- **Service lifecycle:** software contracts are green; the hardware campaign is
  incomplete.
- **Predator:** profile reviewed; full replay of the frozen Nitro commits is
  pending.

## Release order

1. finish repository cleanup and run the complete software verifiers on the
   clean candidate;
2. keep authorized pre-publication trials separate from qualification.
   Publish the reviewed candidate on `main` only with authorization.
3. review the artifacts and freeze the exact public Custosphera commit and
   media in the [v4 monorepo procedure](release-evidence.md). Resolve the
   open v3 receipt dependency before claiming V1 qualification.
4. follow the ordered campaign on Nitro with the frozen inputs. Include
   `playbooks/v1-host.yml` check/diff, apply and repeat with `changed=0`,
   then the desktop and `arch-dev-vfio` hardware observations.
5. publish sanitized Nitro evidence and compatibility status only after every
   required Nitro gate is green;
6. replay Predator with the same frozen source revision, reviewed media and
   campaign inputs;
7. publish Predator evidence separately;
8. start reusable workstation or golden-image work only after the host release is
   coherent.

## v1 scope and evidence status

v1 keeps milestones 1, 4 (with the two SSH server Templates, `server-debian`
and `server-fedora`), 5, 5b and the Showcase. Each part below is stated at
the level its evidence reaches today. A design, the name of a checked-in test
or work that is not on `main` does not raise it.

- **Reference workstation (1):** the repeated `changed=0` runs and the Guest
  Workspace Shell on `arch-dev-vfio` are operator-observed, unpublished
  (Nitro, 2026-10-03). The pre-login and input gate and the physical audio
  proof are open.
- **Server Templates (4):** `server-fedora` is ready on the sealed upstream
  Fedora 44 image. `server-debian` is a draft until `debian-server`, the
  Debian image with QEMU Guest Agent, is prepared and sealed. A ready
  Template is not an SSH observation: neither server's SSH observation is
  recorded, and both stay open.
- **Plan and Intent (5):** software-verified. `create-plan` reports what the
  factory allows, and one staged `machine create --project` publishes the
  Machine record only after its projection is written
  ([ADR 0017](adr/0017-shell-machine-creation.md), accepted by the operator
  on 2026-11-05; [ADR 0053](adr/0053-withdraw-machine-intent.md), option A
  and guarded manual withdrawal accepted on 2026-11-05; the record names
  the unpublished decision source). Separately, the Plan/Intent transaction
  remediation is software-verified by reviewed regressions for failures
  after publication, incomplete compensation and invalid-spec refusal.
  Nitro refusal tests remain open. Cleanup can be incomplete, and process
  death or power loss can leave owned files that keep the name taken and
  require manual recovery.
- **Create view (5):** implemented in the shell and software-verified
  offscreen. No creation from the shell has been accepted on hardware.
- **Provisioning (5):** the runner, the check of the whole plan before the
  first step and the removal of the password hash file are software-verified
  against inert fixture playbooks. That validation and cleanup end at the
  limits ADR 0017 lists: a writer of the checkout after the checks, SIGKILL.
  A real unit stop, a real `ansible-playbook` run and a Machine provisioned
  from the shell are not observed.
- **Disposable Machines (5):** the libvirt transient disk that discards the
  writes at every stop is software-verified
  ([ADR 0018](adr/0018-disposable-discards-on-stop.md), accepted by the
  operator on 2026-11-05; the record names the unpublished decision source).
  The restricted agent and host-key pin refresh on managed start are
  software-verified. Readiness still requires a fresh seed and the Nitro
  discard/access observations on frozen commits; existing seeds are not
  upgraded by a host apply. No disposable Machine has been proven on hardware.
- **GPU lease (5b):** [ADR 0019](adr/0019-gpu-lease.md) accepted by the
  operator on 2026-11-05: initially `workstation-dev-standard` only, default
  without the dedicated NVIDIA GPU. The record names the unpublished
  decision source. The two shapes, their validation, the choice at start,
  the inventory's reading of a Machine without the GPU, the two starts as
  reviewed host operations and their two rows in the Machines pane are
  software-verified,
  as is what they build on: the shared definition, the ladder and GPU-capable
  services. Since 2026-12-31 `workstation-dev`, `gaming-clean` and
  `gaming-dirty` offer the lease, so a Machine made from one of them from
  then on shows those rows; it is created with the GPU, and a start that
  asks for nothing keeps the defined shape. Looking Glass on a run without
  the GPU is not built: that run is seen on its console. Image readiness,
  Create hardware acceptance and the physical GPU → no-GPU → GPU test remain
  open.
- **Showcase:** the storyboard is written and the read-only demo script is
  software-verified; the lease shot waits for ADR 0019's prerequisites and
  implementation, and the recording and its privacy review are open.
- **Installation and accessibility, Guardian, Interactive Map and repository
  consolidation (14):** added to the V1 checklist by the operator on
  2026-12-05. Every added gate is open. The owner's decisions of 2026-12-08
  make avatar 01 the official logo, bring back the original hooded Guardian
  for wallpapers, lock and overview, set the tagline "Guardian of Spheres." /
  "Custode delle sfere." and merge the map into one Interactive Universe
  ([design manifest](../tools/brand/manifest.yml)).
- **Qualification gap:** the checked-in release order of milestone 14
  (`release/acceptance.v2.yml`) remains historical and cannot qualify v1.
  The separate `release/acceptance.v3.yml` describes the selected scope
  at the time of [ADR 0063](adr/0063-v1-acceptance-campaign.md) (proposed).
  Its CLI and fixtures prepare a pending campaign. V1 qualification also
  requires all four checklist sections added to milestone 14 on 2026-12-05
  and the preserved Sfere acceptance gates from milestones 8 and 11.

The 2026-11-02 capture-session repairs are software-verified: bounded Machine
capability failures retain known causes, GTK recovery ranks share the CLI's
ladder, Networks tiles use measured grid rows, and the system panel opens
the existing host key sheet (see [shell contract](hyperlab-shell.md)). The
installed Nitro bridge's original cause and physical rechecks of all four
observations remain open; this adds no hardware acceptance.

The surfaces that session could not reach are now reachable by script,
software-verified: a navigation-only `navigate` IPC route for every section
of the shell, `tools/docs/capture-shell` for live captures, and offscreen
demo renders from a fixture state file with no session and no running
Machine ([ADR 0072](adr/0072-navigation-ipc-for-captures.md), proposed;
[shell contract](hyperlab-shell.md#documentation-captures)). The live run on
the Nitro is open; the lock screen is still photographed by hand.

Native ladder properties and Python claim validators are now checked
against the configured CLI ladder as well. They still contain literals;
their runtime-source consolidation is deferred in
[ADR 0055](adr/0055-recovery-readback-verification.md).

## Security rules every milestone keeps

These hold for every item below. A change that weakens one is a design
change, reviewed on its own, never a side effect.

1. **The host decides, the guest never claims.** Trust, provenance and GPU
   state are shown only by host-owned surfaces. Nothing a guest paints or
   reports raises its own trust.
2. **Fail closed.** A missing, unreadable, redirected or duplicated policy
   input is a refusal, never a default.
3. **Nothing is adopted implicitly.** A libvirt domain does not become a
   Machine, and a disk does not become a Golden Image, because it exists. Each
   step is an explicit, recorded operator action.
4. **Lower, never raise.** Network identity and the GPU handoff ladder can only
   lower a class within a boot; raising one takes a host reboot.
5. **Cross-boundary data moves only on request.** Clipboard, files and devices
   cross between host and guests, or between guests, only through an explicit,
   one-shot, host-mediated action aimed at one named target.
6. **Least plane.** No guest gets a channel into the hypervisor beyond what its
   Template needs: no shared clipboard, no guest-agent command execution, no
   USB or audio input unless requested.
7. **Evidence before claims.** Software-verified and hardware-accepted are
   separate checkboxes; a milestone closes only with both.

## Machine catalogue

Every VM the platform defines today, where it stands and what it waits on. In
the product model each of them becomes a Template over a sealed Golden Image;
until then the VM specs below are the reviewed definitions.

| VM spec | OS image (manifest) | Network | GPU class | Lifecycle | Today | Next |
|---|---|---|---|---|---|---|
| `arch-dev-vfio` | arch (sealed upstream base) | dev | dev | permanent | NVIDIA, kvmfr, Looking Glass, Workspace Shell accepted on Nitro | pre-login and input gate, audio proof, seal as `workstation-dev` |
| `arch-dev` | arch | dev | none | permanent | Nitro lifecycle gate passed; shared workstation roles | capture as `arch-dev-standard` for `workstation-dev-standard` |
| `arch-gaming-clean` | arch | clean | clean | permanent | profile, playbook, spec (software); the `gaming-clean` Template makes the same Machine from the upstream image, not played on yet | create one on Nitro and play; a capture later, for a faster creation |
| `arch-gaming-dirty` | arch | dirty | dirty | permanent | profile, playbook, spec (software); the `gaming-dirty` Template makes the same Machine from the upstream image, not played on yet | create one on Nitro and play; a capture later, for a faster creation |
| `arch-browser` | arch | dirty | none | permanent (candidate) | profile, playbook, spec (software) | capture as `arch-browser` for `browser-disposable` |
| `debian-dev` | debian-server (not built) | dev | none | permanent | spec only | capture `debian-server`, first boot on the shared roles |
| `fedora-dev` | fedora (sealed upstream base) | dev | none | permanent | spec only | first boot on the shared roles |
| `parrot-disposable` | parrot (not built) | lab | none | disposable | spec only | prepare and seal the Parrot image, prove reset |
| `svc-jellyfin` | debian-server (not built) | services | optional | permanent | service contracts green | service and recovery hardware gates |
| `win11clean-valley` | win11clean (not built) | clean | clean | permanent | Windows workshop flow exists | seal the master, VFIO benchmark |
| `win11dirty-disposable` | win11dirty (not built) | dirty | dirty | disposable | Windows workshop flow exists | seal the master, prove reset |
| `arch-minimal-ssh` | arch | dev | none | test fixture | superseded by the `server-arch` Template (`srv-01`) | retire the fixture domain when no gate uses it |
| future `local-ai` | to decide | services | GPU-capable | permanent | requirement only | needs the GPU lease model below |
| future `gaming-offline` | to decide | lab | lab | permanent | requirement only | Template after the gaming images |

## Platform checklist

The milestones run in dependency order. Each one is software-verified first,
then accepted on Nitro; Predator replays the frozen result.

### 0. Architecture decisions before the product surfaces

- [x] canonical ADR: Image Factory, Golden Image, Template and Machine
      lifecycle; empty Machines on a fresh install; Machine, Desk and Project
      ([ADR 0021](adr/0021-product-lifecycle.md))
- [x] ADR recorded: network trust versus GPU transition policy and
      GPU-capable SERVICES ([ADR 0022](adr/0022-network-trust-and-gpu-policy.md),
      proposed; the policy it records is built and software-verified, see 5b
      and C10)
- [x] the boot-scoped GPU lease design accepted by the operator on
      2026-11-05 ([ADR 0019](adr/0019-gpu-lease.md); initial Template and
      default decided, implementation and prerequisites still open, see 5b)
- [x] ADR: no separate PLAY identity; `gaming-clean`, `gaming-dirty` and
      `gaming-offline` on clean, dirty and lab
      ([ADR 0023](adr/0023-gaming-identities.md), accepted)
- [ ] an independent architecture review that actually reads the
      repository (the earlier attempt could not open it and does not count)
- [x] the reviewer's package: verification, repository map, trust
      boundaries, proposed decisions and the maintainer's questions
      ([`independent-review-package.md`](independent-review-package.md))

### 1. Finish `arch-dev-vfio` (the reference workstation)

- [ ] pre-login display recovery and input isolation accepted
- [ ] physical audio proof
- [x] idempotence: repeated runs of `guest-arch-dev-vfio.yml` report
      `changed=0` (Nitro, 2026-10-03; operator-observed, unpublished; an
      earlier second pass with `changed=0`, Nitro, 2026-08-31, has a
      receipt, evidence: [`nitro-arch-dev-vfio-acceptance-2026-08-31.md`](nitro-arch-dev-vfio-acceptance-2026-08-31.md))
- [x] guest package installs run as one full Arch transaction
      (software-verified)
- [x] Guest Workspace Shell on the guest: Desks, tiling, theme, identity
      wallpaper and key sheet (Nitro, 2026-10-03; operator-observed,
      unpublished)
- [x] the workstation behaviour lives in the shared roles: `arch-dev` is
      the shared roles plus `dev_ide`, and the accelerated playbooks add only
      the GPU, its telemetry and Looking Glass through a closed set of
      variables; `arch-minimal-ssh` is superseded by the `server-arch`
      Template (software-verified)

### 2. Guest Workspace Shell

Details and status: [Guest Workspace Shell](#guest-workspace-shell).

- [x] physical acceptance of the shell, Desk keys, tiling and theme
      (Nitro, 2026-10-03; operator-observed, unpublished)
- [ ] physical acceptance of the launcher, Desks overview, lock and the
      Waybar fallback, one by one
- [x] layer blur behind the islands and panels, through the reviewed Lua
      `hl.layer_rule` form (software-verified)
- [x] `hypridle` DPMS through the reviewed Lua dispatcher form: the host
      adapter only, checked against the Hyprland 0.56.2 source; guests never
      touch display power (software-verified)
- [x] project restore: a project reopens the applications it had, from
      their desktop entries, not only its launch commands; desktop ids only,
      never process arguments (software-verified)
- [x] keybinding sheet in the guest (`ALT+H`), from one `keys.json` that the
      contract checks against the bound keys
- [x] a reviewed Lua form for a gradient active border: the `HL.Gradient`
      table of Hyprland 0.56, executed per theme by the contract
      (software-verified)
- [x] a do-not-disturb mode per Desk, through mako's documented quiet mode
      (software-verified)
- [ ] shell-owned notifications: who owns them is
      [ADR 0027](adr/0027-guest-notification-owner.md), proposed
- [x] per-Desk focus (a quiet Desk for a set time) and opt-in, local time
      tracking per Desk and slot, in the Desk helper (software-verified)
- [x] the status island shows a quiet Desk and a running focus, from the
      helper (software-verified, offscreen runtime contract)
- [x] the time report in the shell: today's time on each Desk card of the
      overview, only while tracking is on (software-verified)
- [x] the same shell on every workstation Template, not only `arch-dev-vfio`:
      the role's default, applied by every workstation Template's profile
      playbook and overridden by none (software-verified)

### 3. Golden Image Workbench and capture (M12, first half)

Decision: [`adr/0015-golden-image-capture.md`](adr/0015-golden-image-capture.md).
Procedure: [`golden-image-workbench.md`](golden-image-workbench.md).

- [x] explicit adoption into a root-owned Workbench registry, read without
      privilege by `hyperlabctl workbench list` (software-verified)
- [x] capture a shut-off disk as a flat copy outside the store; the source is
      only read (software-verified)
- [x] require a standalone qcow2 before capture, derivation and image
      inspection, and check the Workbench copy before generalization
      (`tests/qcow2_header_contract.py`, software-verified)
- [x] generalize the copy offline with `virt-sysprep`, every user account and
      home removed, and refuse on any leftover the scan finds
      (software-verified)
- [x] digest and a local-import manifest for the existing image factory
      (software-verified)
- [x] the first real seal of `arch-dev-vfio` on Nitro, imported and validated
      as `arch-dev-20261003` (Nitro-verified: operator-observed, unpublished;
      the manifest `images/arch-dev-20261003.yml` records the digest)
- [x] **Workbench** section in the shell: start, stop, open and seal a
      candidate, never shown as a product Machine; a product Machine is
      refused at adoption and seal (software-verified)
- [x] build commits and the package list in the image manifest
      ([ADR 0028](adr/0028-image-build-provenance.md), software-verified)
- [x] a sealed image is read-only and verified by digest at every use:
      root:qemu 0440 in the store; a disposable Machine verifies it on every
      operation that opens its overlay, a permanent one is an independent
      clone of a verified base, a derivation checks it first
      (`tests/sealed_base_use_contract.py`, software-verified)
- [x] a sealed workstation image leaves the store for the owner's other
      computer: `image-export.yml` validates it, copies it into a directory,
      reads it back and replaces nothing
      (`tests/image_export_contract.py`, software-verified)
- [ ] `arch-dev-20261003` carried on a stick from Nitro to Predator, imported
      and validated there

### 4. Templates

The [owner's catalogue acceptance rows](#installation-and-operating-system-catalogue)
track the proposed desktop choices and the evidence missing from the
existing catalogue.

Every Template pins one Golden Image digest, one network identity and the GPU
profiles it allows; the ceiling rule applies.

| Template | Network | GPU | Purpose |
|---|---|---|---|
| `workstation-dev` | dev | dev | everyday development, the Workspace Shell |
| `workstation-personal` | clean | none | the operator's own accounts (bank, SPID, mail, password manager) |
| `gaming-clean` | clean | clean | official stores with real accounts: Steam, Epic, GOG; nothing else installed |
| `gaming-dirty` | dirty | dirty | modded games and third-party launchers; never the store accounts |
| `gaming-offline` | lab (no internet) | lab | untrusted or cracked software, offline |
| `browser-disposable` | dirty | none | throwaway browsing, reset on shutdown |
| `services` | services | per Template | appliances such as Jellyfin |

The catalogue is a matrix of ready combinations, each a few clicks from a
Machine. Every Template still pins one sealed image:

| Kind | Arch | Debian | Fedora | GPU | Desktop |
|---|---|---|---|---|---|
| server (SSH only) | `server-arch` | `server-debian` | `server-fedora` | no | no |
| workstation | `workstation-dev`, `workstation-dev-standard`, `workstation-personal` | later | later | yes / no | Workspace Shell |
| gaming | `gaming-clean`, `gaming-dirty` | | | yes | Workspace Shell |
| services | `svc-*` | `svc-*` | | per Template | no |
| disposable | `browser-disposable` | | | no | minimal |

`server-arch`, `server-fedora`, `workstation-personal`, `gaming-clean` and
`gaming-dirty` need no Workbench capture: they use the sealed upstream cloud
images with cloud-init. `server-debian` does: the
upstream Debian image has no QEMU Guest Agent, so it waits, as a draft, for
the `debian-server` capture. At creation the operator chooses name, network
and resources (profile or custom RAM, vCPUs and disk) within what the
Template allows.

Store accounts live only in `gaming-clean`. A modded or offline game never
shares a disk, a network or a Machine with an account that owns purchases.
Within one boot the GPU goes clean → dev → dirty → lab, never back up.

- [x] first published Template, `workstation-dev`, pinned to the sealed image
      `arch-dev-20261003` (software-verified)
- [x] first Machine, `dev-01`, created from `workstation-dev` on Nitro, the
      rice applied by the dev profile playbook, second pass `changed=0`,
      Looking Glass, Desks, host provenance and trust colours (Nitro-verified:
      operator-observed, unpublished)
- [x] `ALT+SHIFT+W` in the guest changes only the wallpaper, with a short
      fade, instead of reloading the session (software-verified)
- [x] Arch rice profiles `dev`, `gaming-clean` and `gaming-dirty` on one set
      of roles, with their playbooks and VM specs (software-verified)
- [x] `server-arch`: SSH-only Machines from the sealed upstream Arch image,
      standard device, dev, services or lab network (software-verified)
- [x] `srv-01` from `server-arch` created and reached over SSH on Nitro
      (Nitro-verified: operator-observed, unpublished)
- [x] Debian 13 and Fedora 44 cloud images pinned from downloads verified on
      Nitro against the official checksums; `server-debian` and
      `server-fedora` published as drafts (recorded 2026-10-04;
      operator-observed, unpublished)
- [x] Debian 13 and Fedora 44 images prepared, validated and sealed on
      Nitro (recorded 2026-10-04; operator-observed, unpublished); at that
      point both server Templates were marked ready. Only `server-fedora`
      is ready now: the next item returned `server-debian` to a draft
- [x] a manifest's QEMU Guest Agent claim is checked inside the image,
      read-only, before it is sealed or validated; the upstream Debian
      genericcloud has no agent, so `server-debian` is a draft again
      (software-verified)
- [ ] `debian-server`: the Debian cloud image captured through the
      Workbench with QEMU Guest Agent, generalized, scanned and sealed;
      `server-debian` ready on it
- [x] the Workbench derives an image offline from a sealed base with a
      reviewed package list, scans apt and dpkg residues and requires the
      agent to start by itself ([ADR 0026](adr/0026-offline-derived-images.md),
      software-verified)
- [ ] a Machine from `server-debian` and one from `server-fedora` reached
      over SSH on Nitro
- [x] every new Linux Machine, server or workstation, starts in the host's
      time zone from cloud-init (software-verified)
- [x] the Machine account is in its distribution's polkit administrator
      group (`wheel`, or `sudo` on Debian), so polkit never asks for root
      (software-verified)
- [ ] `workstation-dev-standard` from a Workbench capture of `arch-dev`
- [x] its draft Template and the placeholder manifest that reserves
      `arch-dev-standard`; the Workbench replaces only such a placeholder
      (software-verified)

The initial lease choice in [ADR 0019](adr/0019-gpu-lease.md) keeps
`workstation-dev-standard` draft, with `standard: true` and `vfio: false`.
Its capture, sealing and readiness remain open; acceptance of a future
optional lease does not make the Template runnable with the GPU.

- [x] `workstation-personal`, the Template for the operator's own accounts:
      clean network, standard device, no GPU, on the upstream `arch` image,
      with its `personal` profile and `playbooks/guest-arch-personal.yml`
      (software-verified)
- [ ] a Machine from `workstation-personal` created and used on Nitro
- [x] Linux `gaming-clean` and `gaming-dirty` Templates, first as drafts,
      with the placeholder manifests that reserve their Workbench captures
      and their reviewed profile playbooks (software-verified)
- [x] `gaming-clean` ready on the upstream `arch` image, with a disk of at
      least 100 GiB in every size (`minimum_disk_gib`); it can be created and
      was not played on yet (software-verified)
- [ ] a Machine from `gaming-clean` created on Nitro and played on; the memory
      it gets on the 16 GB laptop written down
- [x] `gaming-dirty` ready the same way, on `dirty` only; it can be created
      and was not played on yet (software-verified)
- [ ] a Machine from `gaming-dirty` created on Nitro and played on, after the
      clean one or after a restart of the computer
- [ ] sealed captures of `arch-gaming-clean` and `arch-gaming-dirty`, for a
      faster creation
- [ ] `gaming-offline` (needs its own rice profile) and the Windows gaming
      Templates, pinned to sealed images of those profiles
- [x] `browser-disposable` draft Template (class disposable, dirty network,
      transient disk) and the `arch-browser` placeholder (software-verified)
- [ ] `browser-disposable` ready: its image built as
      [ADR 0030](adr/0030-disposable-browser-image.md) decides, sealed, and a
      Machine reset on shutdown proven on Nitro
  - [x] its recipe ([ADR 0030](adr/0030-disposable-browser-image.md)
        accepted 2026-12-21: Workbench capture, Firefox): the candidate VM
        spec `arch-browser`, `playbooks/guest-arch-browser.yml` with a
        system account `browser` on a memory-only home, greetd starting
        cage with Firefox, no clipboard agent, the Firefox policies, and
        the [capture session](disposable-browser-capture.md)
        (software-verified)
  - [ ] the capture: built, tried, sealed, imported and validated, then
        the Template ready on the sealed digest
  - [ ] provisioning for a Template whose session is already in the image:
        today the shell refuses `browser-disposable`, ready or not, because
        it has no profile playbook
- [ ] Debian, Fedora and Parrot images prepared and sealed; `debian-dev`,
      `fedora-dev` and `parrot-disposable` proven from them
- [ ] Windows masters sealed through the workshop; `win11clean` and
      `win11dirty` Templates
- [x] `svc-jellyfin` draft Template of the services class (software-verified)
- [ ] `svc-jellyfin` ready: created from the shell as
      [ADR 0031](adr/0031-service-appliance-templates.md) decides, on a sealed
      `debian-server`
- [x] Template review gate: a Template cannot request a network, GPU profile
      or device its class forbids ([ADR 0029](adr/0029-template-review-gate.md),
      software-verified)

### 5. C10 Machine Factory to product

Details: [C10 — Machine Factory](#c10--machine-factory).

- [ ] permanent and disposable Machines created, projected, defined and
      started on Nitro from a Template
  - [x] managed starts check available RAM under the start locks, reduce
        automatic memory when needed and refuse fixed sizes that cannot fit
        ([ADR 0007](adr/0007-memory-budget-policy.md), software-verified)
- [x] disposable Machines discard their writable layer on every stop: a
      libvirt transient disk over the lifecycle overlay; server Templates
      offer them ([ADR 0018](adr/0018-disposable-discards-on-stop.md),
      accepted by the operator on 2026-11-05; software-verified)
  - [x] disposable Linux seeds restore and activate the canonical agent
        restriction on each boot; Start waits for cloud-init and proves
        exec disabled, then Start and Power Cycle refresh the owner's
        strict SSH pin and runtime inventory (ADR 0018 amendment proposed,
        software-verified)
- [ ] a disposable Machine proven on Nitro: a file written in the guest is
      gone after a stop and start, and no temporary overlay is left behind
- [x] Create view in the shell: Template, name, network and resources
      within the Template's limits, provisioned as one durable operation;
      password and become prompt only in the operation window
      ([ADR 0017](adr/0017-shell-machine-creation.md), accepted 2026-11-05;
      software-verified)
  - [x] staged intent and guarded manual withdrawal: `machine create
        --project` under the registry lock compensates only its own record
        and spec after a handled failure, record first, when cleanup
        succeeds; incomplete cleanup reports what stays. Manual
        `machine withdraw` is held by digest, projection, a readable spec
        and the libvirt domain list
        ([ADR 0053](adr/0053-withdraw-machine-intent.md), option A and the
        manual path accepted by the operator on 2026-11-05; unpublished
        decision source in the record; existing software checks)
  - [x] separate Plan/Intent transaction remediation accepted with reviewed
        regression evidence for failure after publication, incomplete
        compensation (including a replacement spec with identical bytes on
        another inode) and invalid-spec refusal
        ([evidence in ADR 0053](adr/0053-withdraw-machine-intent.md#implementation-and-evidence);
        software-verified); manual-recovery limits remain
  - [ ] ADR 0053 refusal tests observed on Nitro: an obstructed generated
        spec leaves no record, and a defined domain prevents withdrawal
  - [x] provisioning prepared for Nitro: the runner accepts exactly
        `privatestack-machine-provision NAME` on NAME's own projection,
        `provision-steps` refuses a spec that is not the record's
        projection with its scalar types, the whole plan, its profile
        bound to the record's Template, and its playbook files are checked
        before the first step, and the hash file is removed after success,
        failure, SIGINT, SIGTERM and SIGHUP, also when the runner is
        stopped while a playbook is slow to end, ignores SIGTERM or is
        still being started, only after that playbook is stopped and reaped
        ([ADR 0017](adr/0017-shell-machine-creation.md), accepted 2026-11-05;
        software-verified within the limits that ADR lists)
  - [x] Machines finished by hand: a Machine without a receipt reads "Setup
        not checked" with one Verify action; a passing Verify records the
        earlier steps as operator-asserted and reads "Setup checked · done
        by hand", never a factory receipt, and a failed check records no
        assertion; access found open offers the reviewed close-access step
        behind its own confirmation; Start and Looking Glass warn, never
        refuse ([ADR 0073 amendment](adr/0073-existing-machine-verification.md),
        proposed; software-verified)
  - [ ] Verify on `sid` from the pane on Nitro, with the administrator
        password, until its card reads "Setup checked · done by hand"
- [ ] Create view accepted on Nitro: a server and a workstation created
      from the shell

### 5b. GPU as a capability and a boot-scoped lease

- [x] several managed VFIO domains may name the GPU in their definitions;
      only the running one owns it, checked under the GPU lock at start
      ([ADR 0016](adr/0016-gpu-shared-definition-running-lease.md),
      software-verified)
- [x] prepare XML is parsed before ladder state is touched; unmapped PCI
      and QEMU extensions refuse, and mapped extensions accept only the
      reviewed Looking Glass argv with host-configured path and size
      (`tests/hook.bats`, `tests/gpu_handoff_xml_contract.py`,
      `tests/arch_dev_vfio_hardware_gate_contract.py`; software-verified).
      The trusted host session's libvirt authority is root-equivalent; the
      hook and become prompt do not confine a hostile host owner.
- [x] a passthrough device held by a running domain outside both GPU policy
      surfaces (a hot-plug the hook never sees) is a `hyperlabctl doctor`
      error naming it, and the shell shows the GPU state as unknown, reboot
      to reset; an unreadable live XML is unknown, never clean
      (`tools/hyperlabctl/tests/test_gpu_holders.py`,
      `tests/host_quickshell_runtime_contract.py`; software-verified). Not
      refused and not remembered after the holder stops
      ([open record](../problems/gpu-held-outside-the-handoff-policy.md))
- [ ] physical check on Nitro: hot-plug the GPU into an unmapped throwaway
      domain and read the doctor report and the shell
- [ ] a Machine declares `gpu_capable`; owning the GPU is a host-owned lease
      for one run, so a dev Machine can start without the GPU and restart
      with it for Blender or CUDA
- [x] the lease decided: [ADR 0019](adr/0019-gpu-lease.md), accepted by the
      operator on 2026-11-05; the record names the unpublished decision
      source. Initially `workstation-dev-standard` only, default without
      the dedicated NVIDIA GPU; other Templates require separate decisions.
      A mode change requires a stopped Machine; one Machine uses the GPU
      at a time, with the existing ladder and refusals.
- [ ] lease implementation after its prerequisites: first
      `workstation-dev-standard` ready, then the Create view accepted on
      Nitro, then the lease, preserving the order agreed on 2026-10-04.
      The image must have a working session on both shapes, and the
      physical GPU → no-GPU → GPU define-then-start test must show Looking
      Glass, SPICE and the ladder level after each run. All remain open;
      the hook's part, the planner, the two rendered shapes, their
      validation, the choice at start, the inventory's reading of a
      Machine without the GPU, the two starts as reviewed host operations,
      their two rows in the Machines pane and the card's GPU line for a run
      without the GPU are software-verified. `workstation-dev`,
      `gaming-clean` and `gaming-dirty` offer the lease (software-verified),
      while `workstation-dev-standard` stays a draft without it. Every other
      Template remains outside the rollout.
- [x] SERVICES Machines may be GPU-capable through a reviewed handoff
      profile; the static rule that excludes them is replaced: a service spec
      names `gpu_handoff_profile` (null by default) and its VM spec must match
      it; the services Template class allows VFIO (software-verified)
- [ ] `local-ai` service Machine (local inference) on that model
- [x] the ladder still guarantees that a lower-trust GPU use never precedes a
      higher-trust use in the same host boot: a services Machine's GPU use is
      a rung like any other, so a cleaner domain after it is refused and it
      is refused after a dirtier use (`tests/hook.bats`, software-verified)

### Showcase: from Golden Image to running Machine

Once 5 and 5b are done on Nitro, a short public demonstration of the
platform, recorded on the host:

- [x] storyboard of 60 to 90 seconds: create a Machine from
      `workstation-dev` in the shell, first boot with the rice, the GPU lease,
      Looking Glass, the Desks, the host frame showing trust and network
      ([`showcase.md`](showcase.md); the lease shot waits for ADR 0019's
      prerequisites and implementation)
- [x] a demo script that runs the steps in order, so the take is clean
      (`tools/showcase/demo.sh`, read-only; it prints a generic privacy
      checklist, never this host's names, paths or addresses, and a failing
      tool only as a fixed reason; software-verified with `sh` as Bash and
      as dash, the CI runner's shell)
- [ ] recording on the host, editing, captions
- [ ] review before publishing: no host name, user name, address or private
      path on screen

### 6. Controlled data crossing

- [x] host → guest clipboard: copy on the host, `SUPER + SHIFT + V`, pick
      the target Machine, the text is delivered once and nowhere else
      ([ADR 0020](adr/0020-host-to-guest-clipboard.md), software-verified)
- [ ] host → guest clipboard accepted on Nitro into a workstation Machine
- [ ] guest → host and guest → guest clipboard through the same host action;
      moving data from a lower trust class to a higher one asks for
      confirmation and is logged ([ADR 0032](adr/0032-guest-clipboard-out.md),
      proposed)
- [ ] file transfer into a guest through a host-mediated drop folder, one file
      set and one target per action ([ADR 0033](adr/0033-file-transfer-drop-folder.md),
      proposed)
- [ ] USB passthrough per Machine through an explicit host action, with a
      host-side device allowlist ([ADR 0034](adr/0034-usb-passthrough.md),
      proposed; no USB device reaches a guest today, `tests/media_input_contract.py`)
- [ ] microphone and camera off by default; on only per Machine and per
      session, with a host indicator while active
      ([ADR 0035](adr/0035-microphone-and-camera.md), proposed); the Looking
      Glass client already denies the microphone
- [x] a PDF rebuilt from its pixels only: the stream reader trusts nothing,
      and a PDF carrying JavaScript, an embedded file, a link and a form comes
      back with the same picture and none of them
      ([ADR 0051](adr/0051-disposable-viewer-and-safe-documents.md), proposed;
      `roles/guest_safe_documents`, `tests/safe_pdf_contract.py`,
      software-verified)
- [ ] the disposable viewer Machine without a network, the host relay and
      `hyperlab-open-disposable` (ADR 0051 steps 2–4)
- [ ] the same seen in the lab host and on Nitro (ADR 0051 hardware test)
- [x] host keybinding cheatsheet that includes the crossing keys:
      `SUPER + F1`, checked against the bindings (software-verified)

### 7. Snapshots, backups and recovery (M12, second half)

Decision pending: [ADR 0036](adr/0036-machine-snapshots-and-backups.md) (proposed).
Five of its six questions are answered; where the paper copies of the second
key are kept is open.

- [ ] snapshots for permanent Machines, from the shell, with retention
- [ ] encrypted backups of Machines, the Machine registry and host
      configuration, to a target that the guests cannot reach
- [ ] restore drill: a Machine restored onto a clean host from a backup
- [ ] Golden Image and Template catalogue backed up with their digests

### 8. VM lifecycle and Control Center (M10, M11)

- [ ] VM lifecycle and Control Center operational and recovery surfaces
      complete (M10 domain manager and M11 shell are implemented; their live
      gates remain)
- [ ] the drawer placement visual recheck on Nitro
      (Nitro, 2026-11-05, operator session of 2026-11-05; operator-observed, unpublished;
      Sway, `main` `1e42308`: the VMs drawer opened at the top-left, immediately
      below Waybar; the session records neither a flush left edge nor two
      converging `host-desktop-sway.yml` applies before it, so the recheck
      stays open)
- [x] reviewed desktop-entry catalogue and app-launch bridge on the host:
      the launcher's Applications group starts only catalogue entries the
      shell action bridge resolves to root-owned desktop files
      (software-verified; also the shell checklist item below)

- [x] Machines shows external domains read-only in a separate Not managed
      group; Machines, Session and Diagnostics count all observed running
      domains, split by product membership; unreadable membership stays
      unknown, and an empty registry retains first-Machine creation guidance
      (Waybar and fallback count every domain and preserve runtime uncertainty;
      non-running active states are counted separately; recovery refuses
      unavailable observations and totals; fallback inventory reads have a
      30-second command budget and match Waybar's 30-second refresh)
      ([ADR 0060](adr/0060-external-machine-visibility.md), software-verified)
- [ ] external visibility and running counts accepted on Nitro and Predator

- [x] native Machines showcase with a keyboard-filterable network band,
      network groups that include Machines awaiting creation on their declared
      network, sphere-free Machine cards and a read-only external group. Polls
      preserve keyboard focus, bridge-backed attachments follow the observed
      owner, and discard wording requires runtime agreement
      (software-verified, [ADR 0071](adr/0071-machines-network-band.md),
      `tests/machine_showcase_contract.py`)
- [ ] Machines showcase accepted on Nitro: compare band values with network
      definitions and cards with the Machine inventory, including selection
      and keyboard navigation

The Sfere page was removed on 2026-12-30: the mark in the bar opens
Machines, which shows the same Machines. The checked boxes for the map, the
seal and its live layer record what was built then. Their open boxes, and
the one for the sphere's shader, which no page runs now, have nothing left
to look at on a laptop; they stay open, and V1 qualification still names
them.

- [x] native Sfere map: neutral host centre, state orbits and angular domain
      sectors, declared network links through the shared opt-in reader, current
      GPU token and boot restrictions, sector counts above 24 and accessible
      navigation into the existing Machine pane (software-verified;
      [ADR 0067](adr/0067-sfere-map.md)); removed with its page
- [ ] Sfere map accepted on Nitro under both compositors, including external
      domains, network/GPU facts and context navigation; then Predator replay
- [x] glass network sphere for the Sfere seal: `NetworkSphere.qml` with a
      shader compiled in the repository (`shaders/sphere.frag.qsb`, manifest
      checked by `verify.sh` level 0j) and a complete still form for the
      software backend and shader errors (software-verified;
      [ADR 0068](adr/0068-compiled-shell-shaders.md),
      `tests/network_sphere_contract.py`)
- [ ] network sphere shader seen on Nitro: glass, engraving, lit core in
      motion and dark core still, at full and half texture scale
- [x] the Sfere seal replaces the map's picture: the host keystone with one
      port per listed network, network spheres lit where a managed Machine
      runs, spokes broken and ports sealed exactly for isolated networks,
      still Machines on their rings, the network panel with gateway and DHCP
      from libvirt, a heartbeat of source freshness and an Ambient motion
      setting (software-verified; [ADR 0069](adr/0069-sfere-seal.md));
      removed with its page
- [ ] Sfere seal accepted on Nitro with the GPU at home and lent: one port
      per real network and lab sealed, lit cores where Machines run, panel
      values equal to `net list` and `virsh net-dumpxml`, the heartbeat
      stopping with the status bridge, Ambient motion off and a low, steady
      integrated GPU load; then Predator replay
- [x] the seal's live layer: running electrons travel their rings at one
      speed, a trail as long as the Machine's CPU load, traffic particles on
      whole spokes, the GPU beam to the holder, the focus wave from the
      provenance answer and a pulse only for a declared rule (none today);
      load and traffic are rates the shell computes from raw counters that
      `machine inventory --json` reads with `virsh domstats`
      (software-verified; [ADR 0070](adr/0070-sfere-seal-live-layer.md));
      the drawing was removed with its page, the rates stay
      (`tests/shell_inventory_rates_contract.py`)
- [ ] the seal's live layer on Nitro: a loaded Machine's electron moves and
      its trail grows, the beam lands on the Machine a GPU handoff names,
      the wave follows focus from a Machine window to the host, every mark
      matching `hyperlabctl` and `virsh domstats`, and a low, steady
      integrated GPU load with the GPU lent; then Predator replay
- [x] `hyperlabctl watch` says what woke it: `wake`, the libvirt `events`
      of the same `virsh event` call (started, stopped with libvirt's
      detail, rebooted, unknown without a domain) and the GPU transaction
      facts `lent`, `returned` and the qemu hook's recorded ladder refusal,
      never inferred from two reads (software-verified;
      `tools/hyperlabctl/tests/test_watch_events.py`, `tests/hook.bats`,
      [the problem note](../problems/watch-event-read-as-heartbeat.md))
- [ ] the stream on Nitro: a reboot, a destroy and a refused GPU start each
      give their line, and a quiet minute gives only heartbeats

### 8a. Test infrastructure

- [x] a nested lab host for host-level tests, made without privilege and
      touching only `hl-lab-*` resources, with its own network in the flow
      matrix ([ADR 0046](adr/0046-nested-lab-host.md), proposed;
      `tools/lab/hl_lab.py`, `tests/hl_lab_contract.py`; software-verified)
- [x] a host profile without GPU passthrough, chosen only by name, so the
      lab host can run the host roles; `auto` still selects `nitro-3060` on
      the Nitro's IDs and refuses an unknown computer
      ([ADR 0052](adr/0052-host-without-gpu-passthrough.md), proposed;
      `roles/hardware_probe/tasks/select.yml`, `tests/render.yml`,
      software-verified)
- [ ] the lab host started on Nitro once the guest isolation with the
      fail-closed catch-all is loaded, installed with `arch-bootstrap`, and
      the host playbooks applied inside

### 8b. Reliability

- [x] every apply reconciles resident shell and recovery code generations as
      the desktop user, including the final unit deployment; clock steps
      cannot hide updates, failed applies retry and paused inspection
      refuses busy children without killing them; inactive surfaces
      stay inactive and an unchanged second apply sends nothing
      ([ADR 0061](adr/0061-resident-desktop-updates.md), proposed;
      `tests/shell_reload_after_apply_contract.py`, software-verified)
- [ ] the same installed on Nitro: changed symbol visible after apply
      without a manual shell restart, recovery manager running the new code,
      then Predator replay
- [x] applications and Machine connections opened from the shell run in
      their own user scopes, so a refresh neither waits for nor ends them;
      a restarted shell lists the open connections with their Machine and
      kind ([ADR 0075](adr/0075-shell-launches-in-their-own-scopes.md),
      proposed; `tests/shell_launch_scope_contract.py`, software-verified)
- [ ] the same on Nitro: a host apply restarts the shell while a Looking
      Glass window opened from it keeps running and the bar still names
      its Machine
- [x] the sphere contract's private Xvfb never takes a display it did not
      name: from :99, skipping any lock or socket name, with no path socket
      of its own, so a `verify.sh` run cannot unlink the session's
      `/tmp/.X11-unix/X0`
      ([problem](../problems/xvfb-took-the-session-display.md);
      `tests/network_sphere_contract.py`, software-verified)
- [ ] the same on Nitro: after several `verify.sh` runs a new X11 client
      still opens on the Hyprland session's Xwayland
- [x] a power loss or a kill during a Machine start blocks no start after
      the next boot: the guest lifecycle's locks live in `/run`, and a lock
      of the current boot refuses with its path, age and remedy
      ([problem](../problems/start-locks-outlived-a-boot.md);
      `tests/guest_contract.py`, `tests/guest_order_contract.py`,
      software-verified)
- [ ] the same on Nitro: a start killed while it holds its locks, the
      refusal read, then a start that works after a reboot
- [x] Looking Glass stream health in the host shell: the guest agent's
      answer, the sender and the stream state on the selected Machine's pane,
      and a capture restart (sender and portals, the guest keeps running)
      ([ADR 0045](adr/0045-looking-glass-stream-health.md), proposed;
      `hyperlabctl looking-glass`, `tools/hyperlabctl/tests/test_looking_glass.py`,
      the runtime contract's stream-health scenario; software-verified)
- [ ] the same accepted on Nitro with the rebuilt sender
- [x] no host suspend while a VFIO Machine holds the GPU: a libvirt hook
      holds a systemd block inhibitor (sleep, idle, suspend and hibernate
      keys, lid) for each running domain with a PCI hostdev
      (`roles/host_sleep_guard`, `tests/host_sleep_guard_contract.py`,
      software-verified)
- [x] a Custosphera host never sleeps: suspend, hibernation, hybrid sleep
      and suspend-then-hibernate are switched off by a file the repository
      writes, and every apply reads logind's refusal back
      (`roles/host_sleep_guard`, `tests/host_sleep_guard_contract.py`,
      software-verified)
- [ ] the same seen on Nitro: Suspend from the shell refused, with and
      without `dev-01` running
- [x] "collect diagnostics": one private archive of a Machine's host and
      guest logs, redacted (keys, passwords, hashes, tokens, emails), with a
      manifest of what was and was not collected (`hyperlabctl diagnostics
      collect`, `tools/hyperlabctl/tests/test_diagnostics.py`,
      software-verified)
- [ ] the same as an action on the Machine pane, and run once on Nitro
      (the **Collect diagnostics** pane action is software-verified through
      the registry, typed bridge, real collector with synthetic sources,
      offscreen pane/state and production transport handlers:
      `tests/host_machine_actions_bridge_contract.py`,
      `tests/host_quickshell_runtime_contract.py`,
      `tests/host_operation_qml_contract.py`; running and host-only scope,
      private local archive path, honest partial counts, process-group cleanup,
      fresh-archive refusal and five-second failed-start settlement; the installed
      Nitro observation is still pending)

- [x] the host keeps its clock right: the base role enables and starts
      `systemd-timesyncd`, a client only, unless the host profile says that
      another client owns the clock, and refuses a computer it cannot
      identify; a clock stepped back neither blocks operations, nor confirms
      one from an old reading, nor makes a stale reading current
      ([problem](../problems/host-clock-was-never-set.md);
      `tests/host_clock_sync_contract.py`,
      `tests/host_operation_lifecycle_contract.py`,
      `tests/host_operation_qml_contract.py`,
      `tests/host_quickshell_runtime_contract.py`, software-verified)

### 9. Network security topology

See the [dynamic Spheres requirements](#dynamic-spheres-and-network-policy)
for owner-managed networks and explicit link permissions.

- [x] frozen allowed-flow matrix between clean, dev, dirty, lab and services
      ([`network-flows.md`](network-flows.md),
      `tests/network_flow_matrix_contract.py`, software-verified)
- [x] `lab` enforced offline at the host, not only by guest configuration:
      no libvirt forward and a host forward drop in both directions
      (software-verified)
- [ ] the three above and the guest-to-host deny applied and observed on
      Nitro
- [x] per-network DNS, with no network able to query another's resolver
      (software-verified)
- [ ] optional per-network VPN egress with a kill switch: if the tunnel
      drops, that network has no internet
- [x] host firewall default deny for guest-to-host traffic, with the reviewed
      exceptions listed: replies, DHCP, DNS to the own gateway
      ([`network-flows.md`](network-flows.md), software-verified)
- [x] a Machine start refused while the isolation table or one of its base
      chains is not in the kernel
      ([`network-flows.md`](network-flows.md#what-fail-closed-covers),
      `tests/lab_isolation_start_guard.bats`,
      `tests/lab_isolation_start_guard_contract.py`, software-verified)
- [ ] that refusal, and a start after the table is loaded again, observed
      with a real Machine

### 10. Hypervisor hardening

- [x] refuse external data files and unplanned backing files before offline
      Machine disk inspection, growth and service backup or restore
      (`tests/qcow2_header_contract.py`, software-verified)
- [ ] create, start, stop and grow a disposable Machine on Nitro with
      the header checks in place
- [ ] sVirt/AppArmor confinement of every QEMU process verified, not assumed:
      verified absent on Nitro (DAC only, one QEMU user for every Machine;
      [`problems/qemu-processes-share-one-identity.md`](../problems/qemu-processes-share-one-identity.md));
      [ADR 0037](adr/0037-qemu-process-confinement.md) accepted, option A2:
      per-Machine DAC identities plus one AppArmor profile for QEMU
- [x] the shared QEMU AppArmor profile (`roles/qemu_apparmor`,
      `tests/qemu_apparmor_contract.py`; compiled by `apparmor_parser`,
      software-verified), starting in complain mode
- [x] per-Machine QEMU identities (ADR 0037 part 2a), behind
      `hyperlab_qemu_identity_mode`, off
      (`tests/qemu_identity_contract.py`, software-verified)
- [x] sealed bases with their own reader group, disposable Machines, and
      the move of existing Machines while shut off (ADR 0037 part 2b,
      same switch, software-verified)
- [ ] both proved in the lab host, then on Nitro, and the profile enforced
- [x] the kernel side of AppArmor prepared: a VFIO boot entry with AppArmor in
      `lsm=`, not the default (`tests/apparmor_boot_contract.py`,
      software-verified)
- [ ] that entry booted and proved on Nitro, then made the default
- [x] QEMU guest agent restricted to the commands HyperLab uses; no guest
      command execution: the last provisioning step writes the allowlist and
      proves `guest-exec` refused from the host (software-verified)
- [x] remove the Machine account's passwordless sudo at the end of its
      first provisioning; later profile passes then ask for the guest
      account's password (decided 2026-10-04): done for every Machine whose
      account has a password (software-verified)
- [ ] the same for server Machines, whose account has no password today
- [x] SPICE channels a Template does not need disabled (clipboard, file
      transfer, USB redirection): no Machine gets the SPICE agent channel or
      USB redirection, and file transfer is off (`tests/media_input_contract.py`,
      software-verified)
- [x] no display server beyond loopback: SPICE only on a UNIX socket or
      loopback, the domain XML guard refusing any SPICE or VNC elsewhere and
      any second display device, and no ready Template projecting the SPICE
      clipboard on (decided 2026-10-05; `tests/graphics_exposure_contract.py`,
      software-verified)
- [x] VM disks at rest on the encrypted host volume only, with swap and
      temporary files of guests never on unencrypted storage: the store
      guard accepts only a dm-crypt source, guest disks, transient overlays
      and their swap and temporary files live in it, and the host refuses
      swap that is not zram or dm-crypt (`tests/bootstrap_storage_contract.py`,
      `tests/host_swap_contract.py`, software-verified)
- [ ] firmware updates through `fwupd`, with a recorded result on Nitro
- [x] host USB device policy so a new device is not trusted automatically
      ([ADR 0038](adr/0038-host-usb-device-policy.md), `roles/host_usbguard`,
      `tests/host_usbguard_contract.py`, software-verified)
- [ ] that policy applied on Nitro, with the internal keyboard and touchpad
      proved unaffected, and a device allowed from the host shell
      (the shell action is built and software-verified: the USB devices view,
      `playbooks/host-usb-allow.yml`, `tests/host_usbguard_contract.py`;
      Nitro acceptance remains)
- [ ] Wi-Fi card in a sys-net Machine through VFIO, with permitted networks
      using it while the Host stays offline by default. Keep the existing
      isolation, reset and explicit local recovery tests, and observe loss
      of sys-net without a direct fallback
      ([ADR 0042](adr/0042-network-device-machine.md), proposed; IOMMU group
      checked: the card is alone in its group)
- [ ] USB controller in a sys-usb Machine, devices handed to Machines through
      an explicit host action <a id="sys-usb-gate"></a>
      ([ADR 0043](adr/0043-usb-controller-machine.md), proposed; one
      controller for every USB device, camera and Bluetooth included)
- [x] the measured boot image builder: one signed multi-profile UKI whose
      profiles mirror the boot entries, with signed PCR 11 policies, behind
      `measured_boot_enabled` (off) (`roles/measured_boot`,
      `tests/measured_boot_contract.py`, software-verified)
- [ ] measured boot: the boot profiles as one signed multi-profile unified
      kernel image measured into PCR 11, TPM2 with a PIN for the root volume,
      a recovery key kept off the host, the type 1 entries removed last
      ([ADR 0044](adr/0044-measured-boot.md), proposed; Secure Boot with
      HyperLab's own keys is already enabled)

### 11. Visual provenance and trust model

- [x] external machines never borrow a domain colour or HOST grey: neutral
      outline, transparent fill, explicit external label; recovery identity
      requires a unique matching reviewed spec; GTK effective styles are
      checked across palettes, hover and selection; native primary-text
      outlines and GTK neutral tokens are checked against every provenance
      colour, including HOST
      ([ADR 0060](adr/0060-external-machine-visibility.md), proposed visual
      rule; software-verified)
- [ ] external visual state accepted on Nitro and Predator

- [x] spheres are Machines: one `MachineSphere.qml` draws every state of
      the table for every domain from the palette alone, with a neutral
      external outline, reduced motion and an accessible name; adopted by
      the bar's focus item
      ([ADR 0064](adr/0064-spheres-are-machines.md), accepted;
      `tests/machine_sphere_contract.py`, software-verified)
- [ ] sphere contact sheet accepted by the operator: each domain told apart
      at 16 px, each state told apart without colour, spheres like the
      reference renders
- [x] the host bar's core follows focus: the domain colour of the Machine
      that owns the focused window, grey for the empty host desktop, hollow with
      `Focus: Not verified` when focus cannot be placed; the labelled segment
      shows `Focus: Host` or the Machine name and network (`Focus: dev-01 · Dev`),
      with a matching sphere, border and wash; mapping from
      host provenance only, never a title; an incomplete domain palette
      makes both signals unrecognised; unsupported inventory states keep the
      domain core and add their state word beside a neutral sphere;
      domain/state words stay unelided for long names, unresolved answers
      carry a word marker, and required items fit the 800-pixel fixtures
      with five occupied workspaces and counted overflow, and when focus recovers
      before the workspace, GPU and inventory sources
      (ADR 0064; `tests/bar_core_focus_contract.py`, software-verified under
      Sway and Hyprland fixtures)
- [ ] the bar core accepted on Nitro under both compositors: focus host →
      Machine A → Machine B → host with two domains, and an unplaceable
      window reads `Focus: Not verified`
- [ ] the bar core while a guest is fullscreen
      ([open record](../problems/bar-core-hidden-under-fullscreen-guest.md))

- [x] terminal domain dots in `vm list`, `machine list`, `net list` and
      `trust`: semantic palette, RGB/indexed colour, confirmed product
      provenance for VM and Machine rows, neutral unresolved rows,
      environment/flag controls and byte-identical pipes and JSON
      ([ADR 0066](adr/0066-terminal-domain-spheres.md), proposed;
      `tests/cli_domain_spheres_contract.py`, software-verified)
- [ ] terminal domain dots accepted on Nitro: all four commands in a
      terminal, then piped through `cat` with no dots or escapes

- [x] generated, text-free `trust-pool-v3` on geometry B: twelve 1672×941
      wallpapers, palette-owned sphere tints with packed literal rejection,
      exact pixel/hash, full negative-space and shared-geometry contracts;
      authority unchanged, v2 retained as rollback
      (software-verified)
- [x] product and dedicated lock wallpapers share the v3 stone/sphere
      materials at all four native output sizes, with neutral cores and a
      quieter lock; lossless PNGs stay within 5 MiB each, and the pool stays at
      its engine-pinned 1672×941 geometry
      (software-verified; [ADR 0058](adr/0058-product-wallpaper-pool-materials.md))
- [ ] product and lock v3 materials accepted on Nitro at 1920×1080 under both
      compositors: sharp detail, neutral sphere, no words or HUD marks
- [ ] product and lock v3 materials Predator replay
- [ ] trust pool v3 accepted on Nitro at 1920×1080 for every identity:
      distinguishable sphere tints, no text, host shell as the only trust signal
- [ ] trust pool v3 Predator replay

- [x] finish the host-owned visual provenance and trust model: every focused
      surface named by the host, including fullscreen guests
      ([ADR 0039](adr/0039-host-frame-around-fullscreen-guests.md): a host
      ring on the overlay layer while a guest is fullscreen, software-verified)
- [x] the host frame visible around a Looking Glass window at all times
      (same ADR, software-verified). **Superseded** by the ADR's amendment
      of 2026-12-18: the ring shows for a few seconds, with Super+N, and for
      as long as the keyboard light cannot tell the network or the setting
      says Always; the entry on the focused window's colour below has the
      current rule
- [ ] the fullscreen ring accepted on Nitro over Looking Glass and the SPICE
      console
- [x] a host window whose processes the host reads and that reaches no
      Machine reads live `Focus: Host`, grey, with no fullscreen ring, on
      evidence at most one second old (operator rule of 2026-11-25 and
      decision of 2026-12-07, ADR 0039 amendment of 2026-12-08). Resolver
      fixtures cover Machines, the become-password prompt, a plain
      terminal and a browser with accounted channels; evidence aged past
      the bound reads Unknown with its reason. An SSH started in a Host
      window takes its network, or Not verified with the ring, within
      one second; in focus-trust the keyboard shows the same Host grey and
      follows within the same second (operator rule of 2026-12-15). Every
      Unknown names its reason; an indeterminate datagram, the observed
      Firefox case, refuses in plain words. A helper a browser leaves to
      init on its pipes is inspected instead of refusing the browser and the
      terminal it was opened from (2026-12-17). Chrome still reads Unknown
      for sockets made inside its sandbox, an open question of the ADR.
      Software-verified by the provenance, Quickshell runtime, bar, live
      binding and focus accent contracts and the offscreen latency fixture.
- [ ] on Nitro, accept live `Focus: Host` for Machines, the become-password
      terminal and a plain terminal. Check an accounted browser and the
      observed Firefox datagram case separately. Test the Machine colour
      for an SSH session from the terminal within one second, on the bar
      and, in focus-trust, on the keyboard (grey on the plain terminal,
      never the colours it had before), and the fullscreen checks in
      group 12. Replay on Predator.
- [x] **superseded** by the amendment of 2026-12-18 to ADR 0077: only the
      focused window wears a colour and there is no halo, as the entry on
      the focused window's colour below says. Was: under Hyprland every open
      window's border keeps the colour of its own
      answer, focused or not: its network, Host grey on a proof less than one
      second old, or the neutral text tone for Unknown; a halo marks the
      focused window; a closed window, a restart or another theme leaves no
      colour behind; the bar, ring and keyboard follow the focused window only
      (operator rule of 2026-11-25,
      [ADR 0077](adr/0077-every-window-wears-its-network.md), proposed).
      Software-verified by the focus accent and compositor adapter contracts
      and the offscreen latency fixture.
- [x] a focused window that keeps its answer keeps its colour, border and
      keyboard, without a gap while it renames itself, other windows are
      proven and programs start and end elsewhere; one Host proof reads each
      process twice instead of five times (about a quarter of the processor
      time, measured on the development host), and none is renewed while the
      session is locked or the panels are off (2026-12-17, ADR 0039 and ADR
      0077). Software-verified by the provenance and focus accent contracts
      and a fixture that runs the service for a minute.
- [x] the platform's own panel reads Host because the host draws it, on an
      identity of its own read again for every answer: the user manager names
      the window's process the main process of the installed panel unit, with no
      drop-in or pending reload, and the unit, the program, the installed QML
      and every file it runs code from are root's alone; no loader variable or
      user Quickshell configuration takes part. Programs showing the panel's
      class, a second Quickshell and changed installations read Unknown; a console the panel opens keeps
      its own network (operator rule of 2026-11-25, ADR 0039 amendment of
      2026-12-18, proposed). Software-verified by the panel identity, Quickshell
      runtime and focus accent contracts.
- [x] only the focused window wears its answer's colour, every other window
      one neutral border, and no window without focus is proven while nothing
      shows its answer; Super+N shows every visible window's own answer for
      four seconds, or until pressed again, also while a guest viewer holds
      the keyboard (on the border, or on the ring of a fullscreen window that
      has the focus; a fullscreen one without it, on a second output, shows
      neither); the fullscreen ring shows by itself for three seconds with
      the Machine and its network or Not verified and a reason (the words,
      never the ring, give way while the launcher, the system panel or a
      question is open on that output, or on every output while the place of
      an open one is not known), in the Unknown tone for Unknown, and stays
      around a window the host cannot place, while a fresh keyboard
      confirmation for that surface, Machine and network is missing or when
      the setting says Always. It comes back after 20 seconds without input.
      The bar's focus item keeps one line. While the host is locked a working
      focus-trust keyboard shows no window's network, so a network's colour at
      a lock screen is a reason not to type a password (operator decision of
      2026-12-17, ADR 0077 and ADR 0039, amendments of 2026-12-18, proposed).
      A lock and unlock over the same guest leaves the ring on until its
      colour is confirmed again (2026-12-22). Software-verified by the focus
      accent, key sheet, Quickshell runtime and bar contracts and the fixture
      that runs the service for a minute.
- [ ] on Nitro, with a console and an SSH session on one network, a viewer and
      an SSH session on another and a plain terminal tiled, only the focused
      border is coloured in every focus order and the others share one
      neutral; Super+N shows all of them, also with Looking Glass fullscreen
      and holding the keyboard, and an SSH started in the plain terminal turns
      its border within one second while they show. The ring over a
      fullscreen Looking Glass window comes for three seconds with its label
      and stays with keyboard lighting off. Record the processor cost. Replay
      on Predator.
- [x] the border and keyboard service runs the code that is in the checkout:
      when its own file changes it checks the new one and replaces itself with
      it within seconds, in the same process and without a new login; every
      border, and a keyboard colour that follows the focus, is given back
      first, the receipts and the operator's saved
      keyboard colours are kept, a file that does not load, or one in a
      checkout the host no longer names, is refused in the journal while the
      running version goes on, the same bytes restart nothing and the apply
      has no task for the service (operator request of 2026-12-15,
      [ADR 0080](adr/0080-border-service-follows-its-own-file.md),
      [shell document](hyperlab-shell.md#the-border-and-keyboard-service-follows-the-checkout)).
      Software-verified by `tests/focus_accent_self_update_contract.py` with
      the real service process over a fake host.
- [ ] on Nitro, after one restart of the border service, a line added to
      `tools/focus_accent.py` in the deployed checkout: the same PID, one
      `code-update` line, the focused border back in its colour within seconds and
      the keyboard as before; a file that does not parse is refused once and
      the focus still moves the keyboard colour. Replay on Predator.
- [ ] study: Looking Glass as the everyday window for Linux Machines without
      a GPU too (the PipeWire sender captures any guest desktop), one kvmfr
      device per running Machine, SPICE kept as recovery only; Windows needs
      a GPU for its capture ([`study-looking-glass-without-gpu.md`](study-looking-glass-without-gpu.md);
      written; its Nitro experiment decides it)
- [x] the Machines band shows the declared networks on a fresh install:
      `host_desktop_common_networks_view_enabled` defaults to `true`, still a
      validated boolean that `false` turns off; the shipped defaults render
      `{"networks_view_enabled": true, "nitro_view_enabled": false,
      "caps_lock_is_super": false}` and the guide's example and commands agree
      with that render
      (software-verified; `tests/host_desktop_common_contract.py`,
      `tests/machine_showcase_contract.py`). When it was built the seal of
      the Sfere page showed them too; that page was removed on 2026-12-30
- [ ] after the host apply with no extra variables, Nitro's seal and
      Machines band show the declared networks. The band can be observed; the
      seal left with the Sfere page on 2026-12-30, so this box stays open like
      the four of [milestone 8](#8-vm-lifecycle-and-control-center-m10-m11)

### 12. Security plane

Decided: [ADR 0040](adr/0040-security-plane.md) (accepted: auditd and AIDE,
Suricata on bridge mirrors, logs shipped off the host).

- [x] host evidence without a command plane: auditd on HyperLab's trust
      points and an hourly file integrity check (`roles/host_audit`,
      `roles/host_integrity`; Arch has no AIDE; software-verified)
- [ ] endpoint HIDS with measured overhead and no hypervisor remote-command
      plane
- [ ] passive NIDS that is never an inline routing dependency (Suricata in a
      Machine on a bridge mirror: Arch has no Suricata package)
- [ ] HyperLab Security Plane correlating endpoint and network evidence, shown
      in Diagnostics
- [ ] host logs shipped as they are written to an append-only receiver off
      the host, with the host journal sealed (forward-secure) and a stale
      shipping state shown in Diagnostics; auditd and AIDE are detection, not
      prevention, and their evidence counts only once it has left the host
- [x] key vault, host side: a relay that passes only identity listing and
      signing to a vault Machine and asks the operator before every
      signature, per Machine and key, with a capped time allowance
      ([ADR 0048](adr/0048-key-vault.md), proposed; `roles/host_vault`,
      `tests/vault_relay_contract.py`, software-verified)
- [x] the vault Machine's domain: `key_vault: vault` plans no interface and
      one vsock device, `key_vault: client` adds the vsock device, and the
      domain XML guard refuses either added to a live domain
      (`tests/key_vault_domain_contract.py`, software-verified)
- [x] the vault's listener (host only, list and sign only) and its first-boot
      key, from its cloud-init alone (`vm-specs/vault.yml`), and a client's
      agent socket (`roles/guest_vault_client`,
      `playbooks/guest-vault-client.yml`; `tests/vault_guest_contract.py`,
      software-verified)
- [ ] the vault created in the lab host and a client signing through the
      relay there
- [ ] the same seen on Nitro: `ssh -T git@github.com` from `dev-01` asks on
      the host, succeeds when allowed, fails when denied or ignored

### 12b. Emergency stop

Proposed: [ADR 0047](adr/0047-emergency-stop.md) (the key is the operator's
to decide).

- [x] explicit `hyperlabctl panic engage` cuts every running Machine's
      network links and then pauses it, recording exactly what it changed;
      the shell shows the stop and restores exactly that after a typed confirmation
      (`hyperlabctl panic`, `tools/hyperlabctl/tests/test_panic.py`,
      `tests/host_quickshell_runtime_contract.py`, software-verified)
- [x] the proposed emergency key is unbound and absent from the host key
      sheet pending the operator's choice; ordinary lock and key-sheet
      access remain (`tests/host_key_sheet_contract.py`, software-verified)
      (Nitro, 2026-11-07, operator session of 2026-11-07; operator-observed, unpublished;
      Hyprland, `main` `1e42308`: former `SUPER+SHIFT+Escape` pressed with all domains
      inactive; emergency status stayed disengaged, with no record)
- [ ] the emergency stop pressed and restored on Nitro, with running, paused
      and VFIO Machines (ADR 0047 hardware test)

### 13. Performance and gaming tuning

Measured with the complete security plane active.

- [ ] CPU pinning and isolation profiles for gaming Templates
- [ ] huge pages and memory policy for GPU guests
- [ ] latency and frame-time benchmarks recorded per Template

### 14. Release qualification and the Doppiari release

- [x] Custosphera display name from one shared repository value: QML-owned shell
      labels/titles and CLI help/version; application names in the host theme,
      keyboard and fallback-bar notification helpers; shared maker byline,
      deployed-file focus and notification identity. Bridge-provided reasons,
      operation terminals, lock and guest login labels, helper diagnostics, vault dialogs,
      guest notifications and CLI runtime diagnostics remain in the open migration
      below. Internal names stay unchanged (`tests/product_display_name_contract.py`,
      software-verified)
- [ ] Finish the visible name migration, including bridge-provided shell text.
      Remaining surfaces include the
      `hyperlab-control-center.desktop` application name/keywords
      and GTK title in `privatestack-hyperlab-domains.py`; Waybar's brand and
      drawer tooltip in `waybar.jsonc`; the native Sway bar brand in
      `privatestack-swaybar-status.py`; wallpaper product tooltips in
      `privatestack-theme.sh`; rofi's title, entries and matching dispatch in
      `privatestack-controls.sh`; the checkout refusal and command-line
      refusal prefix of `privatestack-machine-actions.py`;
      the operation terminal title, transcript header and completion text in
      `privatestack-operation.py`; the vault confirmation dialog title in
      `hyperlab-vault-confirm.py`; guest clipboard notification application name
      and refusal prefix in `hyperlab-clipboard-receive.py`; runtime hardware
      diagnostic reasons from `hyperlabctl doctor --hardware` in `hardware.py`.
      The host lock in `hyprlock.conf.j2` shows the current name under the date
      (software-verified; seeing it locked is a physical check); Diagnostics action stderr in
      `privatestack-shell-actions.py`; provisioning refusal/cancellation/stopping
      stderr in `privatestack-machine-provision.py`; Gaming Mode help in
      `hyperlab-gaming-mode.py`; session shutdown refusal in
      `privatestack-hyperlab-session.sh`; guest lock labels in `hyperlab-desk.py`
      and guest Ly info text in `roles/guest_desktop_hyprland/tasks/main.yml`.
      Host Ly now needs physical checks of the updated labels and both
      saved choices (L1, L1h, L1s and L3). Guest idle fallback in
      `DesktopLayer.qml`: `HYPERLAB WORKSTATION`; guest Ly session in
      `hyperlab-hyprland.desktop.j2`: `HyperLab Hyprland`,
      `Deterministic Hyprland session for the HyperLab VFIO guest`;
      keyboard stderr in `privatestack-keyboard.sh`:
      `HyperLab: compositor rejected keyboard layout %s (index %s, order %s).`;
      root Gaming Mode help in `hyperlab-gaming-mode-root.py`:
      `Root guard for HyperLab Gaming Mode`; guest login stderr in
      `ly-guest-login.sh.j2`: `HyperLab: NVIDIA DRM device did not become ready: %s`.
      The remaining legacy labels come from the inventory at `db7c99b`
      and follow-up checks
      ([ADR 0059](adr/0059-visible-name-migration-boundary.md), proposed).
- [ ] Sfere presentation on Nitro: bar, idle desktop, workspace,
      notification and CLI help; then the frozen Predator replay

- [x] software gate for installed-versus-resident desktop code: state-based
      refresh with clock-step and launch-race checks, retry, check-mode silence
      and immediate unchanged-apply idempotence; symlinked checkout paths retain
      literal observer matching while hashing the resolved resolver;
      inert-process fixtures cover asynchronous stopping with bounded retries
      after resume, exact per-process signal sequences and the actual
      paused busy-child refusal
      (`tests/shell_reload_after_apply_contract.py`, software-verified)
- [ ] installed desktop refresh observed after host apply on Nitro and
      replayed on Predator; see [the shell update contract](hyperlab-shell.md#installed-updates-and-resident-code)
- [x] C10, C11: a read-only readiness check before install and a host
      profile proposal to review (`hyperlabctl doctor --hardware [--profile
      NAME]`, [ADR 0050](adr/0050-hardware-readiness-and-profile.md),
      proposed; `tools/hyperlabctl/tests/test_hardware.py`; run read-only on
      the Nitro on 2026-10-06: every check ok, operator-observed,
      unpublished)
- [ ] the same on the Predator and in the lab host
- [ ] v3 campaign acceptance. Run idempotence, reboot, cold start, recovery
      and hardware gates in the checked-in order of repository-software,
      bootstrap-dry-run, bootstrap-clean-install, storage-handoff,
      host-idempotence, network-isolation, standard-vm-lifecycle,
      vfio-clean-baseline, server-ssh, shell-creation, disposable-lifecycle,
      looking-glass, workstation-access, physical-audio, gpu-lease, showcase,
      vfio-trust-lifecycle, session-recovery, sanitized-publication
      (`release/acceptance.v3.yml`; [ADR 0063](adr/0063-v1-acceptance-campaign.md),
      proposed; v2 remains historical and does not qualify v1)
  - [x] v3 campaign preparation: independent ordered gate/field oracle,
        typed payloads, version-bound plan/evidence/receipt, both-profile CLI
        fixtures and executable synthetic runbook; clean/dev and Showcase
        precede dirty/lab, then reboot/recovery. V3 binds its ordered gates,
        requires typed network refusals and DNS controls, and limits
        descriptive evidence to 1–240 characters of text. Every observation
        stays pending (`tests/release_acceptance_contract.py`,
        `tests/release_probe_contract.py`, `tests/docs_contract.py`,
        software-verified on synthetic campaigns)
  - [x] a passed gate needs every reviewed boolean exactly true on record,
        status and seal; `spice_socket_private` is a typed boolean
        ([`problems/release-pass-with-false-booleans.md`](../problems/release-pass-with-false-booleans.md),
        `tests/release_acceptance_contract.py`,
        `tests/release_probe_contract.py`, software-verified on fixture
        campaigns)
  - [x] host-idempotence measures the v1 host target,
        `playbooks/v1-host.yml`: `lab.yml`, then the managed Hyprland and
        Quickshell sessions staged beside the Sway recovery session, then
        the VFIO sleep guard, each applied once. README, the playbook map
        and the release runbook use it for check/diff and both applies
        (`tests/playbook_topology_contract.py`, which evaluates the staged
        task inputs with the Ansible engine, and `tests/docs_contract.py`;
        software-verified, no apply of this target observed)
  - [ ] the three `playbooks/v1-host.yml` transcripts on the Nitro with a
        second pass at `changed=0`, then a managed Custosphera Hyprland login
        with the shell, managed Sway recovery and the sleep inhibitor held
        by a running VFIO guest
- [ ] V1 qualification review. Review both v3 campaign receipts on the same
      frozen inputs and complete every gate under
      [installation and accessibility](#v1-installation-and-accessibility-gates),
      [repository consolidation](#v1-repository-consolidation),
      [Guardian identity and wallpapers](#v1-guardian-identity-and-wallpapers)
      and [Interactive Map](#v1-interactive-map). Qualification also
      requires the preserved map, network sphere shader, seal and live layer
      acceptance gates in
      [milestone 8](#8-vm-lifecycle-and-control-center-m10-m11), and the
      fresh-defaults seal and Machines band check in
      [milestone 11](#11-visual-provenance-and-trust-model). Each v3 receipt
      covers the 19-gate campaign. Follow the
      [release qualification review](release-evidence.md#9-qualify-v1) and
      link the qualification receipt when checking this review.
- [ ] `arch-bootstrap` frozen at the same campaign; `arch-hypervisor-lab`
      receives only the sanitized evidence
- [x] threat model document: what HyperLab protects against and what it does
      not; no claim of Qubes OS security properties
      ([`threat-model.md`](threat-model.md), `tests/threat_model_contract.py`,
      software-verified)
- [x] `SECURITY.md` (private reporting through GitHub)
- [ ] private vulnerability reporting enabled in the repository settings
      before the release
- [ ] approve the internal-name and repository transition in
      [ADR 0062](adr/0062-sfere-namespace-and-release-transition.md), proposed:
      final CLI/config/unit/path/repository spellings, alias lifetime and
      licence switch date. Keep the image store, Machine registry and
      bootstrap-storage contract at their current canonical paths; stage the
      shell, IPC callers, session targets, wants links and Ly catalogue together
- [ ] execute the decided GPL-3.0-or-later switch for future versions in a
      separate unit after the approved plan and switch date; the operator
      confirmed all five inventoried author identities on 2026-11-09, and only
      a new identity needs confirmation. Resolve third-party source notices,
      unknown image origins and evidence derivations before claiming
      publication clearance; root licence changes do not clear those assets
- [ ] the repositories moved to the Doppiari organisation on 2026-11-16 with
      their names and history kept; what remains is the optional rename inside
      the organisation to the names chosen in ADR 0062, independently of asset
      resolution, code migrations and the licence switch date, with history
      and caller checks after each rename; repair failed callers against each
      existing target before continuing, then complete dependent-reference
      updates, maintenance-session upgrade/reversal and unchanged second apply.
      After the visible name migration above is finished, end with an
      old-name guard whose exact exceptions distinguish canonical
      compatibility state, immutable history and unresolved publication assets;
      asset clearance remains required for a separate release-clearance decision
- [ ] wallpaper and polish, screenshots, video and release documentation
- [ ] sanitized Nitro evidence sealed with the exact public `main` commits
      exercised on hardware; Predator replayed and published separately

The operator decision of 2026-12-05 adds installation and accessibility,
repository consolidation, the Guardian identity and the Interactive Map to
V1. The existing functional and physical gates continue to apply.

#### V1 installation and accessibility gates

The installer design retains Archiso for the bootable ISO. Both install
paths share discovery, configuration validation and planning, including
the signed standalone installer for supported Arch systems. The engine
delegates authorized execution to the existing bootstrap and platform
playbooks. Keep the advanced CLI and recovery paths available, and offer
Fabrisphera as a separately distributed, optional onboarding component.

- [ ] **Unified Installation Engine.** Version discovery observations and
      plans, verify equivalent GUI and CLI behavior, require execution
      authorization and emit structured events.
- [ ] **Hardware Intelligence Engine.** Report observed facts, capability
      outcomes, missing prerequisites, validation level and recommended profiles.
- [ ] **Hardware Compatibility Matrix.** Record the reviewed hardware,
      kernel, firmware and evidence from Nitro and Predator in the existing
      evidence repository. The older 930M and community submissions are later,
      opt-in expansion.
- [ ] **Safe Automatic VFIO Planning.** Extend the existing profile and group
      guards. Keep host display and management available, use standard
      no-passthrough as the baseline and mark single-GPU as experimental.
      Test planner outcomes in fixtures and observe the actual device and
      reset paths in the laptop acceptance gates below.
- [ ] **Graphical Installer.** In Italian and English, exercise a complete
      supported flow, keyboard and screen-reader navigation and safe graphics
      fallback in disposable UEFI.
      The development medium's guided installer shows the target disk and
      requires explicit erase confirmation, runs the reviewed single-disk
      bootstrap and copies the repository to the new user's home. In
      disposable UEFI it completed installation, unlocked with the Italian
      layout and ran platform setup after an explicit VM profile override.
      On a computer that is not a supported laptop it now stops on a page that
      gives the reasons, before any disk page (software-verified); a virtual
      machine needs `custosphera.unsupported=test` on the kernel command line.
      Software checks also cover 64-bit UEFI, incomplete PCI scans and
      refusal before erasure if the confirmed disk or its layout changes; a
      disk that a later scan reads differently, or a scan that fails, asks
      for the disk again (software-verified).
      The test flag leaves these checks in force. What the installer accepts
      is recorded in
      [ADR 0081](adr/0081-installer-supports-reviewed-laptops-only.md)
      (proposed).
      The latest owner observation and pending installed-desktop checks are
      in the [owner acceptance rows](#naming-sessions-and-appearance).
- [ ] **Secure Boot Installation Workflow.** Test firmware prerequisite
      checks and explanations of Windows and BitLocker consequences. Qualify
      the media and installed boot chain separately, with the laptop
      observations below.
- [ ] **Safe Storage Planning.** Require explicit dedicated-disk selection,
      a partition and encryption preview, revalidation and human authorization.
      In disposable UEFI, cover undersized EFI targets, modified plans and the
      two-disk flow. Compare both disk hashes before and after the read-only
      GPT preview.
      Require separate evidence for existing-data preservation and dual boot.
      The planner refuses a disk that cannot hold the bootstrap EFI
      partition. In an isolated UEFI guest it detected the undersized disk,
      refused a modified plan and passed the two-disk storage pipeline
      twice; a later replay preserved an unrelated disk carrying all three
      duplicate GPT labels.
- [ ] **Installation Checkpoints and Recovery.** Test retry and resume for
      idempotence and refuse to repeat destructive steps after an interrupted
      or ambiguous operation.
- [ ] **Diagnostic Export.** From the installer, host and recovery, inspect
      redaction, require an explicit destination and keep export local.
- [ ] **Recovery Center.** Verify safe graphics, minimal fallback, read-only
      inspection and each supported repair independently.
- [ ] **First-Run Experience.** Review health, security, preferences, network,
      audio, updates, backup, initial Machine and optional Fabrisphera.
- [ ] **Machine Factory Usability.** Verify suitable reviewed templates,
      resource recommendations, explicit device and trust controls, progress
      and repair.
- [ ] **Graphical Maintenance and Updates.** Exercise preflight, complete
      Arch upgrades, workload coordination, post-update checks and voluntary
      reboot.
- [ ] **Official ISO Distribution.** Require the ordered software and hardware
      gates, signed release metadata, the complete redistribution record and
      recovery tools before distribution.
- [ ] **Standalone Installer Distribution.** Require a signed artifact for
      supported Arch installations and a safe conversion and inspection boundary.
- [ ] **Nitro Hardware Acceptance.** On Nitro, observe each supported install
      path, repeat cold boots, power cycles and restart, validate the deployed
      system and rehearse recovery. Record device and reset paths and validate
      Secure Boot for the media and installed boot chain separately.
- [ ] **Predator Hardware Acceptance.** On Predator, replay the applicable
      Nitro install and recovery checks on the same frozen commits and media.
      Prove the power quirk takes effect and record the two-disk handoff,
      boot and post-install evidence.
- [ ] **Nontechnical-User Acceptance.** Observe a Windows-only user finding
      the download, creating and booting media, choosing language, keyboard
      and profile, understanding storage, reaching the desktop, creating an
      isolated Machine, finding updates and exporting diagnostics without
      terminal instructions. Link a sanitized observation receipt when
      checking this gate. Record the steps attempted and their outcomes
      without identifying the participant.
- [ ] **Documentation and Video Readiness.** Verify the documentation against
      the demonstrated path after it passes its gates. Keep official
      promotional recording pending usability and privacy review.

Run the discovery and refusal fixtures first, then disposable UEFI installation
and recovery. Check both release artifacts on the supported reference scope,
then run Nitro and Predator on frozen inputs, followed by nontechnical-user and
media readiness. Use the existing [v3 manifest](../release/acceptance.v3.yml)
and [evidence runbook](release-evidence.md). Record installer-specific evidence
as those checks become executable. The existing qualification requirements
continue to apply.
The monorepo adds the [v4 manifest](../release/acceptance.v4.yml), which
takes one Custosphera commit for every component. The
[installation context route](engineering/context.json) names the
implementation and evidence authority.

#### V1 repository consolidation

Nothing in this part moves, renames or archives a repository: each of
those steps is a separate operator action, decided in an ADR first,
together with the repository transition of
[ADR 0062](adr/0062-sfere-namespace-and-release-transition.md) above.

- [ ] **History-preserving monorepo.** `hyperlab-ansible` (the platform),
      `arch-bootstrap` (bootstrap and ISO) and `arch-hypervisor-lab` (the
      independent hardware evidence) kept as separately validated
      components of one repository, with recorded ancestry, verified local
      backups and preserved worktrees.
      The [integration candidate](engineering/monorepo-migration.md)
      contains all three components with their ancestry.
- [ ] **Canonical product workflow.** One roadmap, one coordinated release
      version and one release pipeline with component-aware CI and
      cross-component validation; the standalone Arch and ISO entrypoints
      keep working.
      The candidate ISO builder uses one product commit for both stages,
      and the release proof checks platform, bootstrap and evidence at
      that revision.
- [ ] **Migration software verification.** Replay component checks and a
      disposable UEFI installation and recovery after the move, then verify
      the existing workers. Preserve canonical evidence receipts. Update the
      Fabrisphera import and Media Studio references before an authorized
      cutover, and keep the legacy repositories available until a separate
      archival approval.
- [ ] **Migration hardware acceptance.** Verify the deployed systems on
      Nitro, then replay on Predator with the same frozen inputs. Review
      installation, recovery and the deployed-system checks against the
      consolidated entrypoints. Keep the existing physical gates in force.

#### V1 Guardian identity and wallpapers

- [ ] **Canonical Doppiari identity.** The engineering mark with its central
      ×, the Guardian and the mechanical sphere from the approved design
      source: one manifest, deterministic exports, contrast and small-icon
      checks, guidelines in Italian and English, and the provenance of every
      artwork. The Guardian's part is software-verified: avatar 01 with its
      exact geometry, the installer's copy, the exports and the taglines in
      [`tools/brand/manifest.yml`](../tools/brand/manifest.yml)
      (`tests/brand_identity_contract.py`). The studio mark, the wordmarks
      and the guidelines remain open.
- [ ] **Guardian wallpapers software verification.** The original
      procedural hooded Guardian (owner decision of 2026-12-08; the static
      art staged on 2026-12-05 is superseded, and the candidate now stages
      stills of the original shader, `tests/guardian_wallpaper_contract.py`)
      is the sole official wallpaper family, with a silver host sphere, guest
      colours from the authoritative network definitions, custom colours
      and an explicit rule for a Machine on more than one network. First
      login, restoring the defaults, and retention of the user's choice
      across updates, reconciliation and network changes, covered by
      software tests across the supported desktop configurations. Use the
      wallpaper as a background and the host shell as the source of trust signals.
      The Hyprland candidate stages built-in variants and a neutral
      fallback. An isolated Wayland test drove the real file picker and
      renderer through a network change and a restore, and declared custom
      network colours reach the Map and the guest asset from one definition.
- [ ] **Guardian wallpapers hardware acceptance.** On Nitro, observe first
      login, restoration of the defaults and retention of the user's choice
      through updates, reconciliation and network changes on every supported
      desktop. Replay on Predator with the same frozen inputs.
- [ ] **Host desktop and lock software verification.** The original Guardian
      on the host with optional motion and a static, reduced-motion form.
      Exercise the existing lock in its own tests and verify that it keeps
      session contents private with the new artwork.
      The candidate stages the static host and sleeping assets, keeps the
      existing native lockers and has separate headless rendering evidence.
      Hyprlock shows the product's name under the date; swaylock draws no
      text of its own.
- [ ] **Host desktop and lock hardware acceptance.** On Nitro, observe the
      desktop and independently validate lock privacy with both compositors,
      with the GPU at home and lent. Check motion and reduced motion,
      observe Looking Glass behaviour, and record CPU, GPU and memory.
      Replay on Predator with the same frozen inputs.
- [ ] **Trusted window provenance.** A host-authored badge, avatar 01 with
      the network's colour on its sphere, naming
      the network, the Machine and, where known, the application of
      supported VM windows and seamless applications. It adds to the host
      frame, ring and bar core of milestone 11
      ([ADR 0039](adr/0039-host-frame-around-fullscreen-guests.md),
      [ADR 0064](adr/0064-spheres-are-machines.md)), whose ambiguity and
      spoofing checks stay independent of wallpapers and guest-controlled
      names.
- [ ] **Product and studio surfaces.** The approved identity applied to the
      shell, installer, recovery, onboarding, the GitHub pages, Fabrisphera,
      the studio site and the documentation, with the taglines "Guardian of
      Spheres." and "Custode delle sfere.", Italian and English
      navigation, desktop and mobile rendering, keyboard access and current
      product names verified. Media Studio takes the identity from the
      shared manifest, and recording stays gated. The visible name
      migration and the release documentation box above remain their own
      gates.

#### V1 Interactive Map

- [ ] **Native Interactive Universe overview.** The composition approved
      on 2026-12-08: the original Guardian at the centre as the host, the
      procedural network Spheres around it, one named node per Machine
      outside its Sphere, a separate sys-net
      ([ADR 0042](adr/0042-network-device-machine.md)) above the host and the
      Internet outside the perimeter; Environments, Internet and Host control
      modes; stable identities with a dynamic layout, accessible text, and
      unknown, stale and external inventory shown as such.
- [ ] **Topology and planes.** Internet paths, the implementation status of
      sys-net, uplink identity, permitted and isolated policy and host
      management each covered by its own software checks. Keep management
      and data planes apart. Draw traffic only from real, authorized counters
      and show a packet route only when observed.
      Network details in the shell candidate show fresh interface RX and TX
      rates; those counters do not validate gateway paths.
- [ ] **Navigation and actions.** Pan, zoom, fit, reset, keyboard focus,
      breadcrumbs, search, semantic zoom and a list fallback. Network and
      Machine details reuse the validated management, creation, import and
      clone actions where they exist, and wallpaper preview placeholders
      are labelled as placeholders.
- [ ] **Interactive Map software verification.** Compare map identities and
      facts with `hyperlabctl`, the network definitions and fixture topology
      and counters. Check lifecycle, policy, rapid inventory changes,
      accessibility, the GPU lent and returned, freshness and reduced motion.
- [ ] **Interactive Map hardware acceptance.** On Nitro, compare live map
      identities and facts with `hyperlabctl`, the network definitions and
      observed topology and counters. Observe Internet paths, sys-net
      implementation status, the physical uplink, permitted and isolated
      policy and host management separately. Exercise lifecycle, rapid
      inventory changes, accessibility, GPU lending and return, freshness
      and reduced motion. Review overview, network and Machine captures and
      record CPU, GPU and memory. Replay on Predator with the same frozen
      inputs.

The 2026-12-05 handoff retires the planetary Universe, orbital Guardian
topology, glass Habitat, isometric chamber Atlas and motherboard Atlas, and
the Astral, Geometry and Relic collections. The owner's decisions of
2026-12-08 reject that handoff's cat-like Guardian: avatar 01 is the logo
and the original procedural hooded Guardian of the owner's mockup is the
wallpaper, the lock artwork and the centre of the overview. For future work
the Guardian replaces the Isolation Ring product wallpaper and trust pool
v3, with Contained Planes and v2 as their rollback. The one Interactive
Universe replaces the artwork of the Sfere map, seal and live layer and the
separate transit-map design. Shipped artwork stays documented and available
until its replacement is software-verified. The acceptance boxes of those
surfaces in milestones 8 and 11 stay open pending their observations.
Their technical and security requirements carry over to the replacement.
The [sys-usb gate in milestone 10](#sys-usb-gate) remains in force.

### Later

- **M13 — seamless guest applications:** future work, and never described as
  providing Qubes OS security properties; its shape is
  [ADR 0041](adr/0041-seamless-guest-applications.md), accepted for Linux
  Machines; its filter and the host's answer for the filter's windows are
  built, and nothing starts it. Windows Machines stay proposed.
- Sway native parity acceptance (Sway remains the recovery session)

## Owner requirements and acceptance evidence

The December requirements below refine the existing milestones. Existing V1
gates and campaign fixtures still apply. An item without a prior reference is
marked **missing reference** and recorded here for tracking. Any extension
beyond selected V1 needs an explicit scope decision before entering its
checklist or manifest. Research rows authorize evaluation only.

The scope baseline is public `b4868da`; the local theme candidate starts at
`5b20a09`. The latter's saved bootstrap and monorepo reports are green for
the Guardian fix. The theme edits were still staged and unstaged and have
their own validation. Focused checks cover the source choice catalogue,
reading old selections and the read-only status in both Quickshell panels.
The December 9 development ISO exercised guided
installation, disk boot and first start in UEFI with simulated Wi-Fi and the
named no-passthrough override for the full platform apply. A separate VM
session captured Hyprland and Super+Enter, along with a green border and a
black wallpaper. The owner reported that the Predator reached the installed
platform, with Trust colours, theme selection and Super failing. This is
operator-observed, unpublished evidence for that attempt. Both full-pipeline
rows in the [compatibility matrix](../evidence/hardware/compatibility.yml)
are pending. The [release evidence runbook](release-evidence.md) owns
qualification and evidence review.

### Product experience and priorities

| Requirement | Existing reference | State and dependency | Acceptance evidence or required test |
| --- | --- | --- | --- |
| P1. Visible isolation and explicit transitions | [Security rules](#security-rules-every-milestone-keeps), [visual provenance](#11-visual-provenance-and-trust-model) | Partial; host provenance and crossings have software contracts | Exercise host, unmanaged and Machine windows, and each crossing. Review source, destination and ownership cues. |
| P2. Responsive keyboard-first desktop | [Guest shell](#guest-workspace-shell), [performance](#13-performance-and-gaming-tuning) | Partial; Hyprland/Sway paths exist and the Predator Super report remains open | Measure key-to-action latency and frame pacing. Replay Super, launcher, navigation, focus and recovery on both laptops. |
| P3. Security and recovery take precedence | [Security rules](#security-rules-every-milestone-keeps), [recovery](#7-snapshots-backups-and-recovery-m12-second-half) | Planned acceptance; all existing refusal and recovery gates apply | Exercise stale inputs and unavailable backends. Demonstrate local recovery and review UX changes against the existing boundaries. |
| P4. Owner's daily Nitro workflow | **Missing reference**; tracked here | Missing observed workflow | Observe login, keyboard navigation, Machine start and access, network separation, lock and recovery with the owner on Nitro. Record friction and timings. |
| P5. Qubes and Omarchy are UX references | [ADR 0041](adr/0041-seamless-guest-applications.md) for the Qubes boundary; **missing reference** for the paired UX comparison | Documented intent | Review product, installer and docs copy for accurate capability claims. |

### Dynamic Spheres and network policy

| Requirement | Existing reference | State and dependency | Acceptance evidence or required test |
| --- | --- | --- | --- |
| N1. Create a Sphere | [Topology and navigation](#v1-interactive-map) | Partial; current definitions and reconciliation, native owner action open | Create a network through the UI, reload, and compare persisted state with libvirt and policy. |
| N2. Rename a Sphere | **Missing reference** for rename semantics; [milestone 9](#9-network-security-topology) | Missing; keep stable IDs and existing memberships | Rename with attached Machines and verify IDs, grants and membership survive. |
| N3. Remove a Sphere | [Milestone 9](#9-network-security-topology), [design handoff](engineering/design-handoff.md) | Planned; safe dependency checks open | Refuse removal with active dependants, then remove after authorized detach and verify rules and routes are gone. |
| N4. Edit or remove recommended Spheres | [Design handoff](engineering/design-handoff.md) | Planned; shipped definitions are the baseline | Change and remove a suggested default, then reconcile and reboot without restoring the removed default. |
| N5. Custom colour expresses identity only | [ADR 0022](adr/0022-network-trust-and-gpu-policy.md), [design handoff](engineering/design-handoff.md) | Partial; colour metadata is consumed; editing and policy-invariance replay open | Change colour and check UI, firewall, GPU ceilings and existing grants independently. |
| N6. Attach a Machine within Template policy | [Templates](#4-templates), [ADR 0029](adr/0029-template-review-gate.md) | Software verification exists for allowlists | Accept an offered network and refuse a prohibited one through the real creation/configuration path. |
| N7. Explicit, revocable VM/network/physical-PC links | [Flow matrix](network-flows.md), [service exposure](service-vm-contract.md); **missing reference** for general grants | Partial; one reviewed service exposure pattern | Exercise source, destination, direction and service constraints for each kind of endpoint. Revoke and check both new and established flows. |
| N8. No implicit bridge and default deny | [Flow matrix](network-flows.md), [milestone 9](#9-network-security-topology) | Software-verified for the declared topology; dynamic case open | Probe IPv4/IPv6 across allowed and forbidden paths, an unknown bridge, and after grant revocation and reboot. |

### Protected Host and device ownership

| Requirement | Existing reference | State and dependency | Acceptance evidence or required test |
| --- | --- | --- | --- |
| H1. Host is the control authority and a protected Sphere in the UI | [Security rules](#security-rules-every-milestone-keeps), [Universe topology](#v1-interactive-map) | Partial; host authority exists, protected representation awaits native Universe | Compare real inventory and UI actions. Ensure the Host has no guest lifecycle controls and guests cannot claim Host identity. |
| H2. Host Internet off by default | [ADR 0042](adr/0042-network-device-machine.md) | Planned; amendment replaces the earlier default route assumption | Cold boot; verify absence of Host Internet by route and reachability while local controls still work. |
| H3. USB has no implicit forwarding | [ADR 0034](adr/0034-usb-passthrough.md), [ADR 0038](adr/0038-host-usb-device-policy.md) | Partial. Host admission exists. | Plug in an ungranted device and confirm no guest receives it, including after logout and restart. |
| H3b. Bluetooth has no implicit forwarding | [ADR 0043](adr/0043-usb-controller-machine.md), H7 | Planned. Requires independent Bluetooth detection. | Pair or reconnect a test device without a recipient grant and verify no implicit handoff after restart. |
| H4. Devices are explicitly granted to a named eligible recipient and revoked | [ADRs 0034](adr/0034-usb-passthrough.md), [0043](adr/0043-usb-controller-machine.md) | Planned beyond current host admission; network scope is policy, with a specific consumer where applicable | Grant, reject a second or unauthorized recipient, revoke and verify reset/readback. |
| H5. Dedicated sys-net | [ADR 0042](adr/0042-network-device-machine.md) | Planned; Wi-Fi reset, egress and recovery require physical proof | Confirm actual device owner and transport, DNS and permitted connectivity. |
| H6. Dedicated sys-usb | [ADR 0043](adr/0043-usb-controller-machine.md) | Planned; Nitro's single controller, shared group and reset coverage are blockers | Inspect controller ownership, downstream devices and reset on each laptop, then test one authorized handoff. |
| H7. Dedicated Bluetooth VM where feasible | [ADR 0043](adr/0043-usb-controller-machine.md); **missing reference** for a separate Bluetooth owner proposal | Research; a USB function may share a controller | Prove separation and reset; show an explicit refusal when topology precludes it. |
| H8. Assess IOMMU groups, controllers and downstream devices | [Hardware readiness](adr/0050-hardware-readiness-and-profile.md), [ADRs 0042](adr/0042-network-device-machine.md), [0043](adr/0043-usb-controller-machine.md) | Partial; Nitro topology observations are scoped and dated | Record PCI, groups, controller tree, reset and conflicts on both laptops. Verify unsafe assignments fail with a reason before any claim. |
| H9. Detect Wi-Fi and Bluetooth independently | [ADRs 0042](adr/0042-network-device-machine.md), [0043](adr/0043-usb-controller-machine.md) | Partial; Nitro CNVi and USB Bluetooth were observed separately | Verify detection with both functions present and with either unavailable; compare Predator inventory. |
| H10. Authorized guest online while Host offline | **Missing reference** as an independent test; [ADR 0042](adr/0042-network-device-machine.md) | Planned; needs independent forwarding and management policy | Observe simultaneous allowed guest egress, denied Host egress and denied isolated-Sphere egress. |
| H11. Fail closed on sys-net loss | **Missing reference** as an independent test; [ADR 0042](adr/0042-network-device-machine.md) | Planned; implicit fallback excluded by the amendment | Stop or lose sys-net; check routes, DNS, interface ownership and absence of direct fallback. |
| H12. Local offline recovery | [Recovery gates](#v1-installation-and-accessibility-gates), [ADR 0042](adr/0042-network-device-machine.md) | Partial. Recovery facilities exist. | With sys-net down, sign in locally, inspect and recover control without an Internet route. |
| H12m. Explicit maintenance for signed updates | [ADR 0042](adr/0042-network-device-machine.md) | Planned. Depends on protected Host egress policy. | Authorize a bounded maintenance path, reject invalid updates, verify a signed update and confirm egress closes on completion, failure and reboot. |

### Installation and operating-system catalogue

| Requirement | Existing reference | State and dependency | Acceptance evidence or required test |
| --- | --- | --- | --- |
| I1. Guided install to a usable desktop | [Installation gates](#v1-installation-and-accessibility-gates), [bootstrap](../bootstrap/README.md) | Partial; UEFI VM exercised, Predator usability defects reported | On frozen media replay Wi-Fi, storage review, encryption, unattended platform setup and functional Hyprland. |
| I2. Hardware detection and actionable unsupported paths | [ADR 0050](adr/0050-hardware-readiness-and-profile.md), [hardware matrix](../evidence/hardware/compatibility.yml) | Partial; profile tests and VM auto refusal observed | Compare detected capabilities on both laptops; replay insufficient IOMMU, GPU or storage and inspect the reason and permitted options. |
| I3. Arch headless Server | [Templates](#4-templates) | Implemented; prior scoped Nitro SSH observation | Replay headless boot, pinned SSH and no display services on frozen inputs. |
| I4. Fedora headless Server | [Templates](#4-templates) | Ready Template; Nitro SSH evidence open | Boot the sealed Fedora Server and verify pinned SSH and no desktop. |
| I5. Debian headless Server | [Templates](#4-templates) | Draft; captured base must include the restricted guest agent | Generalize and seal the base, boot and verify pinned SSH and no desktop. |
| I6. Arch graphical Workstation defaults to no dedicated GPU | [ADR 0019](adr/0019-gpu-lease.md), [Templates](#4-templates) | Partial; the standard Template is draft | Seal the standard base and create with the default. Record boot, display backend and no hostdev. |
| I7. Fedora graphical Workstation defaults to no dedicated GPU | [Templates](#4-templates) | Planned later; workstation image and Template open | Create from a sealed base and record boot, display backend and absence of hostdev. |
| I8. Debian graphical Workstation defaults to no dedicated GPU | [Templates](#4-templates) | Planned later; workstation image and Template open | Create from a sealed base and record boot, display backend and absence of hostdev. |
| I9. Creation offers KDE Plasma independent of Host session | **Missing reference**; [Templates](#4-templates) | Missing catalogue option | Create and boot a KDE guest on different host sessions, and verify graphical access. |
| I10. Creation offers GNOME independent of Host session | **Missing reference**; [Templates](#4-templates) | Missing catalogue option | Create and boot a GNOME guest on different host sessions, and verify graphical access. |
| I11. Creation offers Hyprland independent of Host session | [Guest shell](#2-guest-workspace-shell); **missing reference** for chooser | Partial; reference guest exists | Select Hyprland from the catalogue while the Host is in Sway and verify guest access. |
| I12. Creation offers Sway independent of Host session | **Missing reference**; [Templates](#4-templates) | Missing catalogue option | Select Sway while the Host is in Hyprland and verify guest access. |
| I13. Distro × desktop × GPU support matrix | **Missing reference**. Added [Workstation combinations](#workstation-combinations) here alongside [Templates](#4-templates) and the [laptop matrix](../evidence/hardware/compatibility.yml). | Recorded. Per-combination qualification open. | For each row verify guest boot, graphical input and the actual display transport on frozen inputs. |

#### Workstation combinations

These are candidate combinations for the catalogue. They add no V1 gates.
The distribution rows depend on I6–I8 and the guest session on I9–I12.
GPU off is the requested default. GPU on requires a reviewed VFIO path and
an authorized lease. Each row needs its own image digest, product revision,
laptop, Host session, GPU ownership, guest boot and graphical login with
working input. Identify the backend by an observed stream and record recovery
separately. A console screenshot cannot establish Looking Glass. Changing the
Host desktop must leave the chosen guest desktop intact.

| ID | Guest | Desktop | Dedicated GPU | Boot | Graphical access | Effective backend |
| --- | --- | --- | --- | --- | --- | --- |
| I13.01 | Arch | KDE Plasma | Off | Unverified | Unverified | Unverified |
| I13.02 | Arch | KDE Plasma | On | Unverified | Unverified | Unverified |
| I13.03 | Arch | GNOME | Off | Unverified | Unverified | Unverified |
| I13.04 | Arch | GNOME | On | Unverified | Unverified | Unverified |
| I13.05 | Arch | Hyprland | Off | Unverified | Unverified | Unverified |
| I13.06 | Arch | Hyprland | On | Unverified | Unverified | Unverified |
| I13.07 | Arch | Sway | Off | Unverified | Unverified | Unverified |
| I13.08 | Arch | Sway | On | Unverified | Unverified | Unverified |
| I13.09 | Fedora | KDE Plasma | Off | Unverified | Unverified | Unverified |
| I13.10 | Fedora | KDE Plasma | On | Unverified | Unverified | Unverified |
| I13.11 | Fedora | GNOME | Off | Unverified | Unverified | Unverified |
| I13.12 | Fedora | GNOME | On | Unverified | Unverified | Unverified |
| I13.13 | Fedora | Hyprland | Off | Unverified | Unverified | Unverified |
| I13.14 | Fedora | Hyprland | On | Unverified | Unverified | Unverified |
| I13.15 | Fedora | Sway | Off | Unverified | Unverified | Unverified |
| I13.16 | Fedora | Sway | On | Unverified | Unverified | Unverified |
| I13.17 | Debian | KDE Plasma | Off | Unverified | Unverified | Unverified |
| I13.18 | Debian | KDE Plasma | On | Unverified | Unverified | Unverified |
| I13.19 | Debian | GNOME | Off | Unverified | Unverified | Unverified |
| I13.20 | Debian | GNOME | On | Unverified | Unverified | Unverified |
| I13.21 | Debian | Hyprland | Off | Unverified | Unverified | Unverified |
| I13.22 | Debian | Hyprland | On | Unverified | Unverified | Unverified |
| I13.23 | Debian | Sway | Off | Unverified | Unverified | Unverified |
| I13.24 | Debian | Sway | On | Unverified | Unverified | Unverified |

For I13.06 the [earlier Nitro reference](arch-dev-acceleration.md#completion-acceptance)
records boot, Hyprland and real Looking Glass for `arch-dev-vfio`, plus
standalone SPICE recovery. It covers that guest at that time. The new
catalogue path, optional lease cycle and Predator replay are unverified.
I13.05 still depends on the [draft standard Template](../templates/workstation-dev-standard.yml).
For a combination explicitly rejected by hardware or policy, record the
reason and show it as unavailable in the catalogue.

### Templates and Machine lifecycle

| Requirement | Existing reference | State and dependency | Acceptance evidence or required test |
| --- | --- | --- | --- |
| T1. Official Template bases immutable by default | [ADR 0021](adr/0021-product-lifecycle.md), [Template review](adr/0029-template-review-gate.md) | Software-verified design and digest checks | Record the sealed digest before and after VM writes and denied base modification. |
| T2. Custom Template bases immutable by default | [Image provenance](adr/0010-image-provenance-transaction.md), [ADR 0021](adr/0021-product-lifecycle.md) | Partial; sealed-image path exists, owner custom workflow open | Seal a custom version, deny in-place changes and observe separate VM writes. |
| T3. Permanent clone preserves writes | [ADR 0002](adr/0002-lifecycle-disposable-permanent.md), [Factory](#5-c10-machine-factory-to-product) | Partial; existing scoped lifecycle evidence | Boot, write a marker, shut down and boot the same Machine; verify persistence. |
| T4. Disposable clone drops writes | [ADR 0018](adr/0018-disposable-discards-on-stop.md) | Software-verified; fresh seed and physical replay open | Observe normal stop, forced stop and power cycle with marker loss plus unchanged base. |
| T5. Two clones and the base remain independent | [ADR 0021](adr/0021-product-lifecycle.md); **missing reference** for the paired proof | Partial; distinct backing is designed | Record both clone identities and base digest; write on A and compare B and the base, then reverse. |
| T6. Versioned promotion and existing Machine base pin | [ADR 0021](adr/0021-product-lifecycle.md), [ADR 0029](adr/0029-template-review-gate.md) | Software-verified mechanisms; workflow replay open | Promote a second reviewed version, start existing and new Machines, and verify their respective digests. |
| T7. Custom publication strips inherited identity and secrets | [ADRs 0010](adr/0010-image-provenance-transaction.md), [0015](adr/0015-golden-image-capture.md) | Partial; generalization and scanner exist | Seed fixture credentials, keys and machine IDs; prove refusal, clean seal/readback and distinct identities at clone boot. |

### Display, GPU and Windows

| Requirement | Existing reference | State and dependency | Acceptance evidence or required test |
| --- | --- | --- | --- |
| G1. Guided Windows creation with VFIO and shared policy | [Windows workshop](windows-image-workshop.md), [GPU policy](adr/0022-network-trust-and-gpu-policy.md) | Partial; workshop exists, sealed Windows Templates and guided path open | Follow Windows install and creation on an eligible profile, verify network, GPU option and policy refusal. |
| G2. Linux GPU off → on → off with same Machine | [GPU lease](#5b-gpu-as-a-capability-and-a-boot-scoped-lease), [ADR 0019](adr/0019-gpu-lease.md) | Planned on the first authorized standard Template | At each powered-off change verify the same UUID, storage and data; boot and record effective GPU assignment and backend. Keep the existing ordered release sequence as well. |
| G3. Windows GPU off → on → off with same Machine | **Missing reference** for Windows optional lease; [Windows workshop](windows-image-workshop.md) | Missing; Windows build and lease scope unresolved | Repeat the same identity, data, boot and backend proof on Windows separately. |
| G4. Separate SSH action when supported | [Templates](#4-templates), [workstation access gate](release-evidence.md#6-physical-observations-and-pending-prerequisites) | Partial; SSH connection path exists | Inspect actionable labels on Server and Workstation. Verify SSH and display are independently selectable. |
| G5. Separate Looking Glass action when supported | [ADR 0045](adr/0045-looking-glass-stream-health.md), [visual provenance](#11-visual-provenance-and-trust-model) | Partial; standard/unsupported combinations remain open | Verify a Looking Glass-labelled action reaches a measured shared-memory stream, and cannot dispatch to SPICE. |
| G6. Actual Looking Glass on Linux with dedicated GPU | [Reference workstation](#1-finish-arch-dev-vfio-the-reference-workstation) | Prior scoped Nitro video evidence; frozen replay open | Prove real frames, input, kvmfr identity and pre-login recovery on frozen Nitro then Predator. |
| G7. Actual Looking Glass on Linux without dedicated GPU | [Milestone 11](#11-visual-provenance-and-trust-model) | Research; renderer and capture interoperability open | Verify backend provenance and frames on the chosen Linux software path, with sharing controls exercised. |
| G8. Actual Looking Glass on Windows with dedicated GPU | [Windows workshop](windows-image-workshop.md), [Windows evidence](../evidence/configs/virtual-display-windows.md) | Partial; display configuration exists, selected guided combination open | Record Windows Sender/client versions, actual frames and input on the reviewed VFIO image. |
| G9. Actual Looking Glass on Windows without dedicated GPU | [Windows workshop](windows-image-workshop.md); research R1 below | Research; no accepted combination here | Verify matched components and actual shared-memory frames, input and cross-boundary configuration on a no-GPU Windows guest. |
| G10. Display fallback is explicitly named | [ADR 0045](adr/0045-looking-glass-stream-health.md), [ADR 0063](adr/0063-v1-acceptance-campaign.md) | Partial; SPICE is the current fallback for the selected no-GPU gate | Induce missing sender and unavailable display; verify the UI names the actual backend and exposes only supported actions. |
| G11. Linux GPU lease denial | [ADR 0019](adr/0019-gpu-lease.md), [ADR 0022](adr/0022-network-trust-and-gpu-policy.md) | Partial. Shared ownership and refusal checks exist. | Deny a busy GPU and an ineligible profile. Check the original owner, both Linux Machine states and data. |
| G11w. Windows GPU lease denial | [ADR 0019](adr/0019-gpu-lease.md), G3 | Planned. Needs an eligible Windows image and optional lease controls. | Repeat occupied and policy-denied leases on Windows. Verify ownership and boot the unchanged VM without the GPU. |
| G12. Linux display loss and recovery | [ADR 0045](adr/0045-looking-glass-stream-health.md), [release runbook](release-evidence.md#6-physical-observations-and-pending-prerequisites) | Partial. Linux health path exists. | Lose the stream, check explicit recovery console, regain real frames and verify input release. |
| G12w. Windows display loss and recovery | [Windows workshop](windows-image-workshop.md), G3 | Planned. Windows recovery path remains open. | Interrupt the Windows stream, verify the named recovery path and input release, then restore and observe real frames. |
| G13. Keep SSH and display actions distinct | [Machine actions](../roles/host_desktop_common/files/quickshell/hyperlab/MachineActions.qml), [connection buttons](../roles/host_desktop_common/files/quickshell/hyperlab/MachineContextPane.qml) | Implemented in shared QML. Per-backend verification open. | Check each available button independently, including simultaneous access. Refuse a generic Open action that silently changes transport. |

G2 and G3 each require the requested off → on → off run. Keep the existing
[on → off → on gate](release-evidence.md#6-physical-observations-and-pending-prerequisites)
in one Host boot, with the original trust ladder order and evidence. Neither
sequence substitutes for the other.

### Seamless applications and explicit crossings

| Requirement | Existing reference | State and dependency | Acceptance evidence or required test |
| --- | --- | --- | --- |
| A1. Discover only launchable guest apps | **Missing reference** for discovery rules; [ADR 0041](adr/0041-seamless-guest-applications.md) | Planned later; requires a capability/availability contract | Remove an app and disable its backend; verify catalogue withdraws ready state and can launch an available app. |
| A2. Launch one app window without a full desktop | [ADR 0041](adr/0041-seamless-guest-applications.md) | Planned later; mediated and confined backend required | Open one app per supported OS and observe no full desktop session window. |
| A3. Origin badge names Machine and Sphere from Host evidence | [Trusted window provenance](#v1-guardian-identity-and-wallpapers), [ADR 0041](adr/0041-seamless-guest-applications.md) | Partial; existing managed viewers have resolver groundwork | Compare true origin with guest-spoofed title/metadata, external windows and stale evidence. |
| A4. Clipboard action shows source, destination and direction | [Milestone 6](#6-controlled-data-crossing), [ADRs 0020](adr/0020-host-to-guest-clipboard.md), [0032](adr/0032-guest-clipboard-out.md) | Partial; host-to-guest software verification, other directions open | Observe one-shot allowed and denied crossings for all supported directions on the named endpoints. |
| A5. File action shows source, destination and direction | [ADR 0033](adr/0033-file-transfer-drop-folder.md) | Planned; host-mediated guest inbound design | Exercise allowed and refused files and recipient changes, including every advertised direction. |
| A6. No automatic clipboard exchange | [Milestone 6](#6-controlled-data-crossing), [ADR 0041](adr/0041-seamless-guest-applications.md) | Partial. Console and seamless coverage open. | Test clipboard and primary selection in each direction without a grant across every backend, including reconnect. Verify the one-shot action separately. |
| A6f. No automatic file exchange | [Milestone 10](#10-hypervisor-hardening), [ADR 0041](adr/0041-seamless-guest-applications.md) | Partial. SPICE restrictions exist. Other backends and seamless paths remain open. | For each backend and direction, deny drag-and-drop, shared folders and drive redirection without a grant. Confirm one approved transfer grants no further access. |

### Naming, sessions and appearance

| Requirement | Existing reference | State and dependency | Acceptance evidence or required test |
| --- | --- | --- | --- |
| L1. Ly on the Host shows Custosphera | [ADR 0059](adr/0059-visible-name-migration-boundary.md), [milestone 14](#14-release-qualification-and-the-doppiari-release) | Partial. [Isolated Ly](desktop.md#ly-login-appearance) showed Custosphera. The byline was verified in configuration only. | Inspect both lines on a physical console after install and upgrade, including keyboard status warnings. |
| L1h. Hyprland session name and comment | [ADR 0059](adr/0059-visible-name-migration-boundary.md), L3 | Partial. Custosphera Hyprland shown in Ly. Comment and launch route checked in the desktop file. | Verify the entry and log in with the preserved session ID on both laptops. |
| L1s. Sway session name and comment | [ADR 0059](adr/0059-visible-name-migration-boundary.md), L3 | Partial. Custosphera Sway shown in Ly. Comment and recovery route checked in the desktop file. | Verify login as the saved choice and as the recovery session on both laptops. |
| L2. Installer identity | [ADR 0059](adr/0059-visible-name-migration-boundary.md), [bootstrap](../bootstrap/README.md) | Partial. Final image review open. | Inspect the graphical and terminal routes, errors and installed first-steps guide. |
| L2s. Host shell identity | [Milestone 14](#14-release-qualification-and-the-doppiari-release), [identity tests](../tests/product_display_name_contract.py) | Partial. Shared labels covered, recovery surfaces and diagnostics open. | Exercise normal, locked, unavailable and fallback states, including notifications and action errors. |
| L2g. Guest identity | [ADR 0059](adr/0059-visible-name-migration-boundary.md) | Partial. Legacy guest login, desktop and lock labels remain. | Inspect first login, idle, lock, recovery and guest notification text. |
| L2r. Generated display assets and entries | [Design manifest](../tools/brand/manifest.yml), L3 | Partial. Avatar and tagline exist. | Regenerate and scan deployable files for stale display names. Compare saved identifiers and render at target sizes. |
| L2d. Current documentation uses Custosphera | [Milestone 14](#14-release-qualification-and-the-doppiari-release) | Partial. Desktop and theme guides updated. | Review user-facing instructions separately from historical evidence, diagnostic quotations and compatibility paths. |
| L3. Compatible identifier migration and existing Ly choices | [ADR 0059](adr/0059-visible-name-migration-boundary.md), [ADR 0062](adr/0062-sfere-namespace-and-release-transition.md) | Partial. [Catalog contract](../tests/host_ly_managed_sessions_contract.py) and isolated Ly checked both orderings and both choices with unchanged saved data. Namespace changes remain open. | Repeat on Nitro and Predator with saved Hyprland and Sway choices. Check login, restart and fallback. |
| L4. Free Ly colour choice with Nitro red and Predator blue suggestions | **Missing reference**; [installation gates](#v1-installation-and-accessibility-gates) | Missing; current Ly theme is fixed | During install on both profiles verify suggestions, select a third colour and verify it after reboot and upgrade. |
| L5. Ly colour changes leave Sphere identity and policy intact | **Missing reference** as a Ly acceptance check; [ADR 0022](adr/0022-network-trust-and-gpu-policy.md) | Planned; depends on L4 | Compare rendered Sphere identities and enforcement before and after changing Ly colour. |
| L6. Trust Model sole built-in and default, including legacy migration | [Theme system](theme-system.md#migration) | Partial. [Controller tests](../tests/desktop_theme_contract.py) cover all four retired themes and rejected changes. Three headless Sway starts at 640×360 showed Guardian, the migrated Blue personal image and its persistence. Hyprland rendering remains unverified. | Verify fresh login, upgrade and reboot under Hyprland and Sway. Compare the displayed personal image and the saved preference. |
| L7. User themes start empty with explicit Trust-colour modes | [Theme system](theme-system.md#migration) | Partial; manifest types exist; selector and explicit replacement path open | Verify empty user catalogue, kept-theme rendering, cancelled and confirmed replacement, restoration and unchanged policy. |
| L8. Predator Trust colours, Super and Guardian wallpaper on fresh installs | [Visual provenance](#11-visual-provenance-and-trust-model), [Guardian](#v1-guardian-identity-and-wallpapers) | Partial; operator failure report and differences in VM; no frozen Predator replay | Compare both compositors, real host/guest focus, Super shortcuts, live reload and wallpaper after login and reboot. Measure window ownership updates against the owner's one-second bound. |

### Integration research and qualification

| Requirement | Existing reference | State and dependency | Acceptance evidence or required test |
| --- | --- | --- | --- |
| R0. Optional Fabrisphera with explicit bounded authorization | [Installation gates](#v1-installation-and-accessibility-gates), [ADR 0076](adr/0076-one-custosphera-repository.md) | Planned; integration scope and runtime permissions undecided | Verify deny-by-default, per-action approval, revocation and no implicit Host privileges. |
| R1. Looking Glass B8-rc1 for no-GPU Windows | [Milestone 11](#11-visual-provenance-and-trust-model); **missing reference** for this release candidate | Research | Pin Sender, Client and transport versions, test real Windows video and verify opt-in/disabled LGMP or fallback file and clipboard paths. Linux needs its own proof. |
| R2. mkosi for a Fedora Server Image Factory pilot | **Missing reference**; [Image Factory](adr/0021-product-lifecycle.md) | Research | Reproduce and inspect the sealed Fedora Server Image Factory image and verify boot, SSH and provenance. |
| R3. VirtIO-Win | [Windows workshop](windows-image-workshop.md) | Research candidate for the selected guided configuration | Verify revision, signatures, redistribution terms and boot with approved drivers. |
| R4. Waypipe | [ADR 0041](adr/0041-seamless-guest-applications.md) | Accepted for Linux Machines; the filter and the host's answer for its windows are built, nothing starts it, proof open | Isolated Linux single-window trial with restricted client and explicit proof of disabled implicit transfers. |
| R5. WSLg | **Missing reference**; [ADR 0041](adr/0041-seamless-guest-applications.md) | Research | Check applicability to the actual guest/backend and evaluate app, origin and crossing boundaries. |
| R6. WinApps / FreeRDP | [ADR 0041](adr/0041-seamless-guest-applications.md) for RemoteApp; **missing reference** for WinApps | Research | Prove compatible single-app Windows output, host-owned origin, confinement and disabled implicit redirection. |
| R7. qrexec as a policy reference | **Missing reference**; [security rules](#security-rules-every-milestone-keeps) | Research | Compare request, explicit authorization, destination binding, refusal and revocation without importing privileges. |
| R8. Omarchy UX patterns | **Missing reference**; P2 and P5 above | Research | Compare keyboard flows and benchmarks without adopting unreviewed host changes. |
| R9. Cockpit UX patterns | **Missing reference**; [Control Center](#8-vm-lifecycle-and-control-center-m10-m11) | Research | Compare state and recovery affordances with the current shell using the same workflow. |
| R10. restic via an explicit restore path without direct Host USB mount | [ADRs 0036](adr/0036-machine-snapshots-and-backups.md), [0043](adr/0043-usb-controller-machine.md) | Research; destination and controller policy unresolved | Restore to a clean target from a reviewed repository without direct Host USB, and verify readback and unauthorized access refusal. |
| R11. Verify license, provenance and version before reuse | [Licensing audit](engineering/licensing-audit.md), [third-party licenses](third-party-licences.md) | Existing process; candidate reviews open | Record exact upstream version, hash, license and provenance for each proposed reuse; review before adding dependencies. |
| Q1. Review exact artifacts and freeze inputs | [Release runbook](release-evidence.md#1-freeze-the-candidate), [v4 manifest](../release/acceptance.v4.yml) | Gate open | Bind commit, media checksum, profiles and reviewed artifacts; retain software checks as a distinct gate. |
| Q2. Nitro clean install, recovery and replay | [Nitro gate](#v1-installation-and-accessibility-gates), [release runbook](release-evidence.md#8-review-nitro-then-replay-predator) | Pipeline pending | Record signed-media and installed boot checks separately, convergence, cold boot, restart, recovery and the frozen campaign receipt. |
| Q3. Predator clean install and recovery on the same inputs | [Predator gate](#v1-installation-and-accessibility-gates), [release runbook](release-evidence.md#8-review-nitro-then-replay-predator) | Pipeline pending; owner report covers one install attempt | Replay Nitro inputs, observe Predator power/reset and resolve reported defects before sealing a separate receipt. |
| Q4. Windows-familiar user path | [Nontechnical-user gate](#v1-installation-and-accessibility-gates) | Gate open | Observe finding and creating media, clear storage review, desktop login, isolated Machine creation, update discovery and diagnostic export. |

## C10 — Machine Factory

Contract: [`c10-machine-factory-contract.md`](c10-machine-factory-contract.md).
GPU policy: [`gpu-handoff-policy.md`](gpu-handoff-policy.md).

Software-verified:

- [x] Template and Machine record schemas
- [x] Template catalogue with sealed Golden Image digest pins
- [x] user-owned Machine registry (intent and membership only)
- [x] Machine materialization and Machine to VM-spec projection
- [x] network identity separated from GPU handoff policy
- [x] root-owned managed GPU policy surface merged by the qemu hook
- [x] GPU handoff ceiling enforced by factory, planner and root tool
- [x] product Machine CLI and registry-backed inventory
- [x] root GPU-policy observability and remedies
- [x] Diagnostics lists libvirt domains outside the product inventory
- [x] the qemu hook refuses an unmapped domain that carries PCI passthrough
- [x] complete discovered contract suite green

Open before C10 can be used as a product path:

- [x] a captured, generalized and sealed workstation Golden Image, the first
      published Template pinned to it, and a Machine created, projected,
      defined and started from it on Nitro: `arch-dev-20261003`,
      `workstation-dev` and `dev-01` (milestones 3 and 4, Nitro-verified:
      operator-observed, unpublished)
- [ ] the managed `domains.d` policy of a Machine created from a Template
      read back on Nitro and matched by the hook at its start
- [ ] physical proof that the hook refuses an unmapped domain with PCI
      passthrough (software-verified in `tests/hook.bats`)
- [ ] physical acceptance of the product-only Machines workspace and the
      Diagnostics outside-domain list

## Guest Workspace Shell

Reference: [`guest-workspace-shell.md`](guest-workspace-shell.md).

The workstation guest gets its own desktop before it is sealed into the first
Golden Image, so every Machine made from it starts with it.

Software-verified:

- [x] Machine → Desk → Project model; Desk n owns workspaces n*10+1..n*10+9
- [x] `hyperlab-desk` helper with validated, never half-applied configuration
- [x] Quickshell shell: context and status islands, dock, Desks overview,
      launcher, OSD; every readout from a real guest source
- [x] `hyperlab-workstation` theme, palette followed live, generated wallpaper
- [x] hyprlock restyled; the lock stays outside the shell
- [x] every key works without the shell; a failing shell falls back to Waybar
- [x] offscreen runtime contract over the real QML with Quickshell stand-ins

Open:

- [ ] physical acceptance on `arch-dev-vfio`: shell start, keys, overview,
      launcher, lock, theme change, Waybar fallback
- [x] Hyprland layer blur behind the islands (software-verified)

## Decisions and closed milestones

### Linux VFIO PRIMARY display decision

The Nitro hardware campaign fixed the Linux VFIO PRIMARY connection contract:

- `Looking Glass` is the normal user-facing action.
- When the guest is at Ly, HyperLab uses an owned temporary `virt-viewer`
  console for authentication, waits for the reviewed Hyprland capture output,
  closes that temporary console, then opens Looking Glass automatically.
- `Console` remains the explicit standalone `virt-viewer` recovery action.
- `SSH` remains the administrative path.
- The Looking Glass built-in SPICE display fallback is hardware-proven for
  display diagnostics but rejected for PRIMARY authentication because its
  pre-login input path was not reliable enough for the release contract.
- The Linux sender lifetime is bound to Hyprland: closing the host client does
  not end the guest session, while guest logout removes the sender.

This decision is frozen for `arch-dev-vfio` completion. Do not reopen the
single-window built-in fallback experiment unless the remaining input-security
work explicitly requires it.

<!-- HYPERLAB_QUICKSHELL_READONLY_CORE_V1 -->
### HyperLab Shell Phase 2B — read-only core

- [x] physical Quickshell per-screen panel creation (operator-observed,
      unpublished)
- [x] 37px exclusive zone accepted in the physical Hyprland session
      (operator-observed, unpublished)
- [x] event-driven trust transport
- [x] slow RAM/GPU/VM status surface
- [x] native Quickshell clock
- [x] compositor-neutral shared QML boundary
- [x] compositor-neutral workspace data adapter
- [x] theme semantic palette migration
- [x] host telemetry migration
- [x] reviewed interactive HyperLab controls
  - [x] keyboard / wallpaper / Controls session surface
  - [x] HyperLab / trust / VM / audio action routing
- [x] command surface, system panel and OSD in the shared shell
- [x] fixed IPC receivers for compositor keybindings
- [x] quiet idle desktop: the permanently visible cockpit is retired
- [x] native product workspace: Machines, Control Center and Diagnostics in one
      ordinary compositor-managed window
- [x] drawer / Control Center migration: no detached HyperLab route is bound in
      the preferred session
- [x] typed machine operation boundary with backend-derived capabilities
- [x] one shared target-bound confirmation for destructive operations
- [x] HyperLab Platform identity: one circular symbol from rail to lock
  - [x] geometry B: filled arcs with vertical cuts, top/bottom gaps and the
        small glyph form; regenerated desktop/lock family and path/hash
        contracts (software-verified; [ADR 0056](adr/0056-product-symbol-geometry-b.md))
  - [x] native desktop and lock family in the v3 stone and sphere materials,
        sharing one shader with neutral cores and pixel regeneration checks
        (software-verified; [ADR 0058](adr/0058-product-wallpaper-pool-materials.md))
  - [ ] geometry B physical acceptance on Nitro under both compositors
  - [ ] geometry B Predator replay
- [x] physical screenshot and interaction acceptance on Nitro
      (operator-observed, unpublished)
- [x] reviewed focused-surface provenance resolver wired live into the shell
      (software-verified)
- [x] physical Nitro acceptance of live focused-surface provenance
      (operator-observed, unpublished)
- [x] reviewed desktop-entry catalogue and app-launch bridge (milestone 8;
      Rofi stays on `SUPER + D` for applications outside the catalogue)
- [ ] reviewed focused-window targeting (fullscreen/opacity stay compositor
      shortcuts; the shell cannot request them)
- [ ] native Networks and Nitro hardware views behind their feature gates
      (the Create view needs none: it runs the same steps as the CLI)
  - [x] default-off, read-only native Networks page: declared configuration
        and libvirt observation, complete validation, guarded navigation and
        on-demand loading/freshness (`tests/host_quickshell_runtime_contract.py`,
        `tests/host_quickshell_readonly_runtime_contract.py`,
        `tests/host_desktop_common_contract.py`; software-verified with fixtures;
        installed convergence and native-page acceptance
        (Nitro, 2026-11-05, operator session of 2026-11-05; operator-observed, unpublished;
        Hyprland, `main` `1e42308`: enable/disable second applies `changed=0`,
        readbacks, Tab, narrow window, section return and automatic page withdrawal);
        Predator acceptance remains open)
  - [x] default-off, read-only native Nitro observation page: product, fan
        driver settings, battery limiter and four-zone readbacks through the
        fixed client status request, typed validation, guarded navigation and
        freshness (`tests/host_quickshell_runtime_contract.py`,
        `tests/host_quickshell_readonly_runtime_contract.py`,
        `tests/host_desktop_common_contract.py`; software-verified with fixtures;
        installed convergence and the native page observed
        (Nitro, 2026-11-05, operator session of 2026-11-05; operator-observed, unpublished;
        Hyprland, `main` `1e42308`: enable/disable second applies `changed=0`,
        readbacks, Tab, narrow window, section return, page absent after disable);
        Nitro acceptance of automatic withdrawal while the page is open and
        Predator acceptance remain open)
- [ ] visual theme and wallpaper browsers (needs reviewed per-theme palette export)
- [ ] shell-owned notifications (mako remains the reviewed daemon)
- [x] complete keybinding cheatsheet surface: `SUPER + F1`, every host binding
      on the sheet and nothing else (`tests/host_key_sheet_contract.py`;
      the same item as in milestone 6, software-verified)
      (Nitro, 2026-11-05, operator session of 2026-11-05; operator-observed, unpublished;
      Hyprland, `main` `1e42308`: sheet opened and closed, also after host unlock)
- [ ] Sway native parity acceptance (Sway remains the recovery session)
