# MUTATIONS.md - the firing range

A test that has never been seen red proves nothing. Every invariant in
this repo earned its place by catching a deliberate breakage before it
was frozen. This is the catalog: for each mutation, the exact command
that breaks the repo, the check that MUST turn red, and the restore.

Replaying one is step 6 of the pre-push ritual:

1. **Predict** which check dies - say it before running anything.
2. Apply the Break command.
3. `./verify.sh` - it must FAIL, where you predicted.
4. Restore. `./verify.sh` - all green again.

Restores assume git (`git checkout -- <file>`, which also restores the
executable bit). Before the first commit, keep a plain copy instead
(`cp <file> /tmp/bak`) - and after restoring the hook that way, re-run
`chmod +x` (the first bats test will remind you if you forget).

The original twenty-six were executed and caught during the build. New
cross-repository contract mutations are listed below and should be replayed as
the hardware-profile pipeline is validated. Replay at least one before every
push.

## roles/base + the shared contract

### 1. Strict rp_filter
- Break: `sed -i 's/net.ipv4.conf.all.rp_filter = 2/net.ipv4.conf.all.rp_filter = 1/' roles/base/files/99-hardening.conf`
- Red: render suite, "A hardening invariant broke" - five bridges need
  loose mode; strict drops legitimate asymmetric paths.
- Restore: `git checkout -- roles/base/files/99-hardening.conf`

### 2. Broken sudoers drop-in
- Break: `printf '%%wheel ALL=(ALL:ALL NOPASSWD ALL\n' > roles/base/files/10-wheel`
- Red: render suite - the real judge (`visudo -cf`) rejects the file.
- Restore: `git checkout -- roles/base/files/10-wheel`

### 3. services joins the GPU rotation
- Break: `sed -i 's/^  lab: 0$/  lab: 0\n  services: 2/' group_vars/all/networks.yml`
- Red: render suite - contract invariants ("services never joins it").
- Restore: `git checkout -- group_vars/all/networks.yml`

## roles/kvm_host

### 4. qemu-desktop sneaks into the package list
- Break: `sed -i 's/^  - qemu-base$/  - qemu-desktop/' roles/kvm_host/defaults/main.yml`
- Red: render suite - kvm_host invariants. Structural check: the YAML
  is parsed and the actual list inspected, so comments cannot trip it
  (they did once - see the A2 review).
- Restore: `git checkout -- roles/kvm_host/defaults/main.yml`

## roles/vfio_boot

### 5. Backslash continuation in a boot entry
- Break: `sed -i 's|^options zswap.enabled=0$|options zswap.enabled=0 \\|' roles/vfio_boot/templates/entry.conf.j2`
- Red: render suite - boot entry invariants. The Boot Loader Spec has
  no continuations: the loader drops the orphan line silently and the
  machine still boots, missing parameters.
- Restore: `git checkout -- roles/vfio_boot/templates/entry.conf.j2`

### 6. cryptdevice instead of rd.luks.name
- Break: `sed -i 's|rd.luks.name={{ vfio_boot_luks_uuid }}={{ luks_mapper_name }}|cryptdevice=UUID={{ vfio_boot_luks_uuid }}:{{ luks_mapper_name }}|' roles/vfio_boot/templates/entry.conf.j2`
- Red: render suite - wrong initramfs dialect; sd-encrypt would ignore
  it in silence and park the boot in the initramfs.
- Restore: `git checkout -- roles/vfio_boot/templates/entry.conf.j2`

### 7. Duplicate kernel parameter key
- Break: `sed -i 's|"nvidia-drm.modeset=1 modprobe.blacklist=nouveau"|"nvidia-drm.modeset=1 modprobe.blacklist=nouveau rw"|' roles/vfio_boot/defaults/main.yml`
- Red: render suite - duplicate-key detection (`rw` already lives on
  the contract-composed root line).
- Restore: `git checkout -- roles/vfio_boot/defaults/main.yml`

## roles/network_domains

### 8. The lab receives a forward element
- Break: `sed -i "s|{% if item.forward == 'nat' %}|{% if true %}|" roles/network_domains/templates/net.xml.j2`
- Red: render suite - the strict boolean equivalence
  (isolated <=> no `<forward>` at all).
- Restore: `git checkout -- roles/network_domains/templates/net.xml.j2`

### 9. Truncated XML
- Break: `sed -i 's|</network>||' roles/network_domains/templates/net.xml.j2`
- Red: render suite - the real judge (python `ET.parse`) dies with a
  ParseError before any assert is even reached.
- Restore: `git checkout -- roles/network_domains/templates/net.xml.j2`

## roles/lab_isolation

### 10. flush ruleset as a real directive
- Break: `sed -i 's|^flush table inet lab_isolation$|flush ruleset|' roles/lab_isolation/templates/lab-isolation.nft.j2`
- Red: render suite - matrix invariants. **Note:** `nft -c` BLESSES
  this mutation (valid syntax); only the anchored semantic pin catches
  it. This single mutation justifies the whole level-2 layer.
- Restore: `git checkout -- roles/lab_isolation/templates/lab-isolation.nft.j2`

### 11. Halved deny matrix
- Break: `sed -i 's|{% if a.name != b.name %}|{% if a.name < b.name %}|' roles/lab_isolation/templates/lab-isolation.nft.j2`
- Red: render suite - pair count no longer equals n*(n-1).
- Restore: `git checkout -- roles/lab_isolation/templates/lab-isolation.nft.j2`

### 12. restart instead of reload
- Break: `sed -i 's|state: reloaded|state: restarted|' roles/lab_isolation/handlers/main.yml`
- Red: render suite - reload-only pin (on Arch the unit's stop action
  flushes the whole ruleset: a restart wipes libvirt's NAT).
- Restore: `git checkout -- roles/lab_isolation/handlers/main.yml`

## roles/gpu_handoff

### 13. Inverted trust ladder
- Break: `sed -i 's/trust > current/trust < current/' roles/gpu_handoff/files/qemu`
- Red: bats - three tests at once (downgrade, lateral, upgrade-refused).
- Restore: `git checkout -- roles/gpu_handoff/files/qemu`

### 14. Phase guard removed
- Break: `sed -i '/== "prepare"/d' roles/gpu_handoff/files/qemu`
- Red: bats - "non-prepare phases pass instantly, even for an upgrade".
- Restore: `git checkout -- roles/gpu_handoff/files/qemu`

### 15. services rendered into the rotation
- Break: `sed -i 's/{% endfor %}/{% endfor %}\nservices 2/' roles/gpu_handoff/templates/rotation.j2`
- Red: render suite - rotation invariants ("services never joins it",
  and the line count no longer matches the contract map).
- Restore: `git checkout -- roles/gpu_handoff/templates/rotation.j2`

## roles/host_desktop_sway - the cockpit rice

### 16. Helper deployed 0644
- Break: `sed -i '0,/mode: "0755"/s//mode: "0644"/' roles/host_desktop_sway/tasks/main.yml`
- Red: render suite, "A rice invariant broke" - a config file copied 0644
  is inert, a SCRIPT copied 0644 is a silent no-op: waybar shows an empty
  module and nothing anywhere says why.
- Restore: `git checkout -- roles/host_desktop_sway/tasks/main.yml`

### 17. rofi launcher theme points at a name nobody deploys
- Break: `sed -i 's/@theme "rofi-launcher.rasi"/@theme "launcher.rasi"/' roles/host_desktop_sway/files/rofi-config.rasi`
- Red: `rofi_theme_contract.py` - the launcher must replace the stock theme
  with the exact file deployed by the desktop role. Replacing `@theme` with
  `@import` is also refused because it brought back the light fallback rows
  and broke Mod+D on the Nitro.
- Restore: `git checkout -- roles/host_desktop_sway/files/rofi-config.rasi`

### 17a. rofi selection follows the mouse again
- Break: `sed -i 's/hover-select:        false/hover-select:        true/' roles/host_desktop_sway/files/rofi-config.rasi`
- Red: `rofi_theme_contract.py` - keyboard selection must stay stable instead
  of jumping whenever the pointer crosses a row.
- Restore: `git checkout -- roles/host_desktop_sway/files/rofi-config.rasi`

### 18. Backdrop path drift
- Break: `sed -i 's#backgrounds/privatestack/mocha#backgrounds/mocha#' roles/host_desktop_sway/files/sway.config`
- Red: render suite, "A rice invariant broke" - one wallpaper, three
  files that name it (copy task, sway.config, swaylock.conf). Two out of
  three agreeing is a black desktop or a black lock screen.
- Restore: `git checkout -- roles/host_desktop_sway/files/sway.config`

### 19. cava emits levels the bridge cannot map
- Break: `sed -i 's/ascii_max_range = 7/ascii_max_range = 15/' roles/host_desktop_sway/files/cava-waybar.conf`
- Red: render suite, "A rice invariant broke" - the bridge script maps
  0-7 onto the eighth-block glyphs; raise the range and the extra levels
  reach waybar as bare digits.
- Restore: `git checkout -- roles/host_desktop_sway/files/cava-waybar.conf`

### 20. The old launcher comes back
- Break: `sed -i 's/^  - rofi$/  - rofi\n  - fuzzel/' roles/host_desktop_sway/defaults/main.yml`
- Red: render suite, "A cockpit invariant broke" - one launcher, and it
  is the one the sway binding and the power menu actually call. The same
  assertion refuses `rofi-wayland`: rofi 2.0 Provides/Replaces it, pacman
  resolves that but `pacman -Q` does not, so the module would report
  changed on every run forever.
- Restore: `git checkout -- roles/host_desktop_sway/defaults/main.yml`

## roles/looking_glass

### 21. Frame geometry moved, shared memory left behind
- Break: `sed -i "s/^looking_glass_width: 1920$/looking_glass_width: 3840/" roles/looking_glass/defaults/main.yml`
- Red: render suite - Looking Glass invariants (the sizing formula now
  yields 64 MiB). The coupling is the point: the guest XML ivshmem size
  has to move with it, so the test refuses to let the geometry change
  quietly on one side only.
- Restore: `git checkout -- roles/looking_glass/defaults/main.yml`

### 22. udev retrigger dropped
- Break: `sed -i '/--action=change/d' roles/looking_glass/handlers/main.yml`
- Red: render suite - Looking Glass invariants. `udevadm control --reload`
  on its own applies to devices that appear *later*; the kvmfr node
  already exists, so without the synthetic change event the rule is a
  no-op and QEMU or the client is left with EACCES.
- Restore: `git checkout -- roles/looking_glass/handlers/main.yml`

### 23. X11 back in the client
- Break: `sed -i 's/-DENABLE_X11=no/-DENABLE_X11=yes/' roles/looking_glass/tasks/main.yml`
- Red: render suite - Looking Glass invariants. Same contract as the
  cockpit: the whole path is Wayland, and a client that can still fall
  back to X11 lets that rot silently.
- Restore: `git checkout -- roles/looking_glass/tasks/main.yml`

### 24. window_type goes back to being a regex
- Break: `sed -i 's/^for_window \[window_type="dialog"\].*$/for_window [window_type="dialog|menu"]/; /^for_window \[window_type="menu"\]/d' roles/host_desktop_sway/files/sway.config`
- Red: render suite, "A rice invariant broke" - the line above it takes a
  regex (`window_role`), this one does not: sway matches `window_type`
  with `strcasecmp` against a fixed list, an unknown value leaves the
  criteria empty, and sway refuses the whole line at startup with
  "Criteria is empty". Caught on hardware first; this is the check that
  keeps it caught.
- Restore: `git checkout -- roles/host_desktop_sway/files/sway.config`

### 25. The stamp directory is never declared
- Break: delete the `Own the stamp directory` task from
  `roles/looking_glass/tasks/main.yml`
- Red: render suite - Looking Glass invariants. `copy` does not create
  parent directories and upstream `make install` does not create
  `/usr/local/share/looking-glass`, so the run compiles the whole client
  and then dies on the last task - the stamp, which is the idempotency.
  The next run recompiles from scratch, forever.
- Restore: `git checkout -- roles/looking_glass/tasks/main.yml`

### 26. A top-level fact creeps back in
- Break: `sed -i "s/ansible_facts\['processor_vcpus'\]/ansible_processor_vcpus/" roles/looking_glass/tasks/main.yml`
- Red: render suite - Looking Glass invariants. `INJECT_FACTS_AS_VARS`
  defaults to true today and is deprecated: at ansible-core 2.24 the
  top-level name stops existing and `make -j` silently falls back to the
  default. A deprecation warning is a dated bug report.
- Restore: `git checkout -- roles/looking_glass/tasks/main.yml`

## Hardware and reconciliation contracts

### 27. Predator profile loses the HDMI-audio function
- Break: `sed -i '/10de:228b/d' group_vars/all/hardware.yml`
- Red: static contract, "predator-3070 must bind GPU and HDMI audio".
- Restore: `git checkout -- group_vars/all/hardware.yml`

### 28. Persistent network drift is no longer read
- Break: `sed -i 's/net-dumpxml --inactive/net-dumpxml/' roles/network_domains/tasks/main.yml`
- Red: static contract, "network drift must compare persistent XML".
- Restore: `git checkout -- roles/network_domains/tasks/main.yml`

### 29. Existing libvirt networks stop receiving persistent XML updates
- Break: replace the `virsh net-define` command in
  `roles/network_domains/tasks/main.yml` with `community.libvirt.virt_net`
  using `command: define`.
- Red: static contract, "network reconciliation must update persistent XML with virsh net-define".
- Restore: `git checkout -- roles/network_domains/tasks/main.yml`

### 30. Looking Glass comments regress to hash markers
- Break: `sed -i '1s/^;/#/' roles/looking_glass/templates/client.ini.j2`
- Red: static contract, "Looking Glass B7 comments must use semicolons".
- Restore: `git checkout -- roles/looking_glass/templates/client.ini.j2`

### 31. kvmfr unload failures are ignored again
- Break: `sed -i 's/failed_when: looking_glass_unload.rc != 0/failed_when: false/' roles/looking_glass/handlers/main.yml`
- Red: static contract, "kvmfr resize must fail when unload fails".
- Restore: `git checkout -- roles/looking_glass/handlers/main.yml`

### 32. Nitro gate starts prompting for every Ansible invocation again
- Break: add `-K` back to an `ansible-playbook` command in
  `run-nitro-m9-cockpit-gate.sh`.
- Red: Nitro gate contract, "ansible-playbook -K" must remain absent.
- Restore: `git checkout -- run-nitro-m9-cockpit-gate.sh`

## Image store (M2)

Run each mutation from a clean tree, execute the named test, then restore the
file before trying the next mutation. The important property is not the number
of mutations; it is that each safety claim has a test capable of becoming red.

### 51. A write enters pre-write validation
- Break: append an `ansible.builtin.file` task to
  `roles/image_store/tasks/validate.yml`.
- Red: `python tests/image_store_contract.py` — `validate.yml` is read-only and
  has no exemption for the module most likely to create a directory by mistake.

### 52. A new shell-out bypasses the exact allowlist
- Break: add any `ansible.builtin.command` task, or change an allowlisted
  executable to `/bin/true`.
- Red: structural contract — no shell is permitted and command is limited to
  `/usr/bin/readlink`, `/usr/bin/test` and `/usr/bin/lsattr`, all using `argv`
  with `changed_when: false`.

### 53. Canonicalisation is removed
- Break: remove the `readlink -m` task from `validate.yml`.
- Red: structural contract and refusal `ancestor-symlink`.

### 54. A mount-boundary post-check disappears
- Break: remove `stat.dev` from the post-creation assertion in `main.yml`.
- Red: structural contract — device IDs must be checked before and after the
  create window.

### 55. An unresolved libvirt build default is accepted
- Break: remove `Refuse unresolved runtime identities` from `identity.yml`.
- Red: refusal `unresolved-runtime-identity` and the structural sentinel check.

### 56. A missing administrator identity passes getent
- Break: select on result `failed` after leaving `failed_when: false` on the
  getent loop.
- Red: refusal `nonexistent-administrator` and the structural check requiring
  the getent fact map to be inspected.

### 57. swtpm is collapsed into the QEMU identity
- Break: change the `tpm` layout entry from `access: swtpm` to `access: qemu`.
- Red: structural contract — the emulator has a separate runtime identity and
  TPM state must not become readable by the QEMU group by accident.

### 58. A QEMU path loses group traversal
- Break: change `disposable` to `0700` or `access: admin`.
- Red: structural mode/access checks. The hardware run also executes
  `/usr/bin/test -x` as the effective QEMU user.

### 59. The runtime traversal proof is removed
- Break: delete `Verify each non-root runtime identity can traverse its
  directories`.
- Red: structural contract — existence of an account/group does not prove
  supplementary membership or parent traversal.

### 60. A layout override removes a required directory
- Break: delete the runtime assertion against
  `hyperlab_required_directories`.
- Red: refusal `missing-required-directory`.

### 61. A layout stops being a list of mappings
- Break: remove either staged type assertion in `validate.yml`.
- Red: refusals `layout-not-list` or `layout-non-mapping`.

### 62. An unquoted mode reaches later filters
- Break: set a mode to YAML integer `493` or remove the quoted-mode check.
- Red: structural contract and refusal `mode-unquoted-integer`, without a
  traceback.

### 63. Capacity planning becomes a mkdir refusal
- Break: replace the capacity `debug` task with an `assert` on
  `size_available`.
- Red: structural contract. M2 creates empty directories; import is where a
  hard space check belongs.

### 64. The derived capacity plan is lowered
- Break: set `image_store_capacity_plan_gib: 40`.
- Red: structural contract recomputes the minimum from `images/*.yml`.

### 65. A C in the path is mistaken for the NOCOW flag
- Break: parse the full `lsattr` line rather than its first field.
- Red: refusal suite evaluates the real shared NOCOW task with an uppercase C
  only in the pathname.

### 66. NOCOW is applied rather than observed
- Break: replace `/usr/bin/lsattr` with `chattr +C`.
- Red: exact command allowlist and forbidden-operation scan.

### 67. The post-condition stops verifying the resulting layout
- Break: remove any of `stat.pw_name`, `stat.gr_name`, `stat.mode` or `stat.dev`
  from `main.yml`.
- Red: structural contract.

### 68. The store leaves the brick graph
- Break: change `image_store: [kvm_host]` to `image_store: []`.
- Red: both static and image-store structural contracts.

### 69. The scoped playbook pulls in another brick
- Break: add `network_domains` to `playbooks/image-store.yml`.
- Red: structural contract — a directory-layout play must not reconfigure the
  lab bundle.

### 70. Local verification stops discovering brick tests
- Break: remove the `tests/*_contract.py` or `tests/*-refusals.yml` block from
  `verify.sh`.
- Red: `tests/static_contract.py`. This closes the old omission failure where
  the battery could print ALL GREEN without running the new test family.

### 71. Check mode pretends predicted directories already exist
- Break: remove the `when: not ansible_check_mode` guard from the real
  post-condition block or the layout-manifest task.
- Red: `python tests/image_store_contract.py`; on hardware, a first
  `playbooks/image-store.yml --check --diff` against an absent store must finish
  without trying to stat, traverse or copy into directories that check mode did
  not create.

### 72. NOCOW is checked only after the first write
- Break: move `Read NOCOW attribute from the nearest existing store ancestor`
  below `Create each store directory individually`.
- Red: `python tests/image_store_contract.py` — the inheritance source must be a
  pre-write refusal, while the created root is independently verified on the
  real pass.

### 73. The bar execs a helper the role does not deploy
- Break: point any `custom/hyperlab*` `exec` at a path that is not in the
  desktop role's `/usr/local/bin` copy loop.
- Red: the cockpit control invariants - `render_hyper_execs` must be a subset of
  what the role actually installs, or the module silently shows nothing.

### 74. A cockpit module polls faster than 15 seconds
- Break: lower any `interval` on a `custom/hyperlab*` module.
- Red: the minimum interval assertion. Each poll is a process spawn; the signal
  is the fast path, the interval is only the safety net for changes made
  outside the CLI.

### 75. The collapsed pill is no longer the trust level
- Break: reorder `group/hyperlab.modules` so `custom/hyperlab` is not first.
- Red: the drawer's first child is the always-visible one, and trust is the
  single lab fact that cannot be recovered by looking at anything else.

### 76. The CLI and the bar disagree about the refresh signal
- Break: change `WAYBAR_SIGNAL` in `tools/hyperlabctl/hyperlabctl/operations.py`
  without changing `signal` in `waybar.jsonc`.
- Red: the invariant reads the number out of the Python source and compares it
  with the one in the bar config. Drift here is invisible at runtime: the bar
  just stops updating after an action, and nothing errors.

### 77. A cockpit click reaches something other than the palette or the panel
- Break: point an `on-click` at any other command.
- Red: the allowed-clicks difference. The bar is a session surface with no
  password to give, so what it can launch is a closed list.

### 78. The palette runs a privileged action instead of handing it over
- Break: remove the `privileged == yes` branch from
  `privatestack-hyperlab-palette.sh`.
- Red: the palette invariant. That branch is the only thing keeping a sudo
  prompt off a mouse click.

### 79. The checkout pointer lands executable
- Break: set `/etc/hyperlabctl/checkout` to mode `0755`.
- Red: the pointer is data the wrapper reads, not something anyone runs. It is
  asserted 0644 exactly so it cannot drift into the executable class by
  copy-paste from the helper task above it.

### 80. The collapsed cockpit pill goes back to polling
- Break: replace the collapsed module's `exec ... watch` and `restart-interval`
  with a plain `interval`.
- Red: the collapsed module must be a stream. Polling is a process spawn on a
  timer; blocking on `virsh event` costs nothing while nothing happens and
  redraws the instant a domain moves.

### 81. The drawer loses a pill
- Break: remove one entry from `group/hyperlab.modules`.
- Red: the drawer is asserted at exactly three pills behind the collapsed one.
  A silently missing pill looks identical to a pill whose script is failing.

### 82. The CLI wrapper leaves the helper loop
- Break: remove `hyperlabctl-wrapper.sh` from the `/usr/local/bin` copy loop.
- Red: the bar execs `/usr/local/bin/hyperlabctl` through its helper. Without
  the wrapper every pill falls back to "hyperlabctl is not installed", which
  looks exactly like a broken CLI rather than a missing deploy.

### 83. A second copy task installs into /usr/local/bin with the wrong mode
- Break: add any second `ansible.builtin.copy` targeting `/usr/local/bin` with
  a mode other than `0755`.
- Red: the existing rice invariant, which compares the whole list of bin modes
  rather than checking one. This is the reason the new helpers were added to
  the loop that was already there instead of getting a task of their own - a
  second task would have turned that list into `['0755', '0755']` and broken
  CI on push.

### 84. An offered action references a playbook that is not in the checkout
- Break: set any action's `requires` to `None` while its command still names a
  playbook this checkout does not have.
- Red: `tests/hyperlabctl_contract.py`. The palette is generated from the
  registry, so an action that cannot run is an action the operator will pick
  and watch fail.

## Optional Acer Nitro platform driver

### 85. Out-of-tree replacement becomes the default
- Break: `sed -i 's/^nitro_sense_out_of_tree_enabled: false$/nitro_sense_out_of_tree_enabled: true/' roles/nitro_sense/defaults/main.yml`
- Red: render suite, "A Nitro Sense invariant broke". A reverse-engineered
  platform driver must never replace a sufficient in-tree driver implicitly.
- Restore: `git checkout -- roles/nitro_sense/defaults/main.yml`

### 86. Generic kernel headers replace hardened headers
- Break: `sed -i 's/^  - linux-hardened-headers$/  - linux-headers/' roles/nitro_sense/defaults/main.yml`
- Red: render suite, "A Nitro Sense invariant broke". Stage 1 boots
  `linux-hardened`; a successful package transaction for another kernel is not
  a build proof for the running host.
- Restore: `git checkout -- roles/nitro_sense/defaults/main.yml`

### 87. Rollback no longer restores acer_wmi
- Break: `sed -i 's/name: "{{ nitro_sense_in_tree_module_name }}"/name: broken_in_tree_driver/' roles/nitro_sense/tasks/rollback.yml`
- Red: render suite, "A Nitro Sense invariant broke". Removing the replacement
  without restoring the in-tree platform driver can leave function keys and
  radio controls unavailable.
- Restore: `git checkout -- roles/nitro_sense/tasks/rollback.yml`

### 88. The Nitro fan path is guessed
- Break: `sed -i 's#/nitro_sense/fan_speed#/nitro_sense/fan_curve#' roles/nitro_sense/defaults/main.yml`
- Red: render suite, "A Nitro Sense invariant broke". Only the exact node
  documented by the pinned upstream source may receive a WMI-backed write.
- Restore: `git checkout -- roles/nitro_sense/defaults/main.yml`

## roles/guest_gpu_nvidia

### 89. The persistent DRM alias becomes a volatile card number
- Break: `sed -i 's#/dev/dri/privatestack-nvidia#/dev/dri/card1#' roles/guest_gpu_nvidia/defaults/main.yml`
- Red: render suite, "A guest NVIDIA invariant broke". DRM card numbers may
  change across boots; Hyprland must consume the udev alias bound to the passed
  display controller's PCI identity.
- Restore: `git checkout -- roles/guest_gpu_nvidia/defaults/main.yml`

### 90. The NVIDIA PCI parser regains YAML-level double escaping
- Break: replace `[.]` with `\\.` and `[ ]+` with `\\s+` in
  `roles/guest_gpu_nvidia/tasks/main.yml`.
- Red: `tests/guest_gpu_nvidia_contract.py`. The test evaluates the pattern
  literals loaded from the role against the Nitro PCI probe and must still
  select only `0000:05:00.0`, never its NVIDIA audio function.
- Restore: `git checkout -- roles/guest_gpu_nvidia/tasks/main.yml`

## roles/guest_looking_glass_linux

### 91. The headless sender asks for an invisible portal selection again
- Break: `sed -i '/custom_picker_binary/d' roles/guest_looking_glass_linux/templates/xdph.conf.j2`
- Red: `tests/looking_glass_linux_contract.py` and the render suite. The
  experimental sender runs on an output that SPICE cannot display, so an
  interactive XDPH picker is a deadlock rather than a useful consent surface.
- Restore: `git checkout -- roles/guest_looking_glass_linux/templates/xdph.conf.j2`


## Cockpit and M3 integration

These mutations pin the boundary between the desktop role, the shell surface
and the M3 lifecycle. They are cross-file contracts, so
`tests/hyperlabctl_contract.py` or `tests/m3_cockpit_contract.py` is the expected
red check.

### Cockpit command strings regain shell execution
- Break: replace `subprocess.call(argv)` with
  `subprocess.call(" ".join(argv), shell=True)` in
  `roles/host_desktop_sway/files/privatestack-hyperlab-palette.sh`.
- Red: `tests/hyperlabctl_contract.py`, "the palette executes validated JSON argv".
- Restore: `git checkout -- roles/host_desktop_sway/files/privatestack-hyperlab-palette.sh`

### Completion executes a mutable checkout as root
- Break: delete `become_user: "{{ admin_user }}"` from the completion task in
  `roles/host_desktop_sway/tasks/main.yml`.
- Red: `tests/hyperlabctl_contract.py`, "completion runs as the admin user".
- Restore: `git checkout -- roles/host_desktop_sway/tasks/main.yml`

### Completion becomes a shell command
- Break: replace the completion task's `argv:` block with a `cmd:` string.
- Red: `tests/hyperlabctl_contract.py`, "completion uses argv rather than a shell command".
- Restore: `git checkout -- roles/host_desktop_sway/tasks/main.yml`

### Managed-domain metadata drifts from the cockpit parser
- Break: change the `xmlns:hyperlab` URI in
  `roles/guest/templates/domain.xml.j2`.
- Red: `tests/m3_cockpit_contract.py`.
- Restore: `git checkout -- roles/guest/templates/domain.xml.j2`

### A managed action bypasses its lifecycle playbook
- Break: point `vm.managed-start` in `tools/hyperlabctl/hyperlabctl/registry.py`
  at `hyperlabctl vm start {domain}` and mark it unprivileged.
- Red: `tests/m3_cockpit_contract.py`.
- Restore: `git checkout -- tools/hyperlabctl/hyperlabctl/registry.py`

### The split QEMU SPICE audio module disappears
- Break: remove `qemu-audio-spice` from `guest_required_packages` in
  `group_vars/all/guest.yml`.
- Red: `tests/static_contract.py` and `tests/contract_mutations.py`. Libvirt
  emits `-audiodev driver=spice` for the managed SPICE display, so Arch's
  separately packaged `audio-spice.so` is a hard runtime dependency.
- Restore: `git checkout -- group_vars/all/guest.yml`

### A SPICE domain loses its guest sound device

- Break: delete the `<sound model="ich9">` block from
  `roles/guest/templates/domain.xml.j2`.
- Red: `tests/static_contract.py` and `tests/contract_mutations.py`, "managed
  SPICE domains must expose an ICH9 playback-only sound device".
- Restore: `git checkout -- roles/guest/templates/domain.xml.j2`

### A managed disk regains libvirt DAC relabel
- Break: remove `<seclabel model="dac" relabel="no"/>` from the primary disk
  source in `roles/guest/templates/domain.xml.j2`.
- Red: `tests/static_contract.py`, `tests/contract_mutations.py` and
  `tests/guest_contract.py`. A disposable start would otherwise let libvirt
  change the sealed backing image from `root:<qemu-group>` to the QEMU user and
  leave it that way after shutdown.
- Restore: `git checkout -- roles/guest/templates/domain.xml.j2`

### Runtime guest inventory allocates an SSH pseudo-TTY

- Break: remove `'ansible_ssh_use_tty=false',` from
  `playbooks/vm-guest-inventory.yml`.
- Red: `tests/guest_inventory_contract.py` and
  `tests/contract_mutations.py`, "runtime guest inventory must disable SSH
  pseudo-TTY allocation". Allocating a pseudo-TTY allows terminal-control
  output from the privilege-escalation session to appear after Ansible module
  JSON and corrupt the module protocol boundary.
- Restore: `git checkout -- playbooks/vm-guest-inventory.yml`

## Schema and asset contracts

### A domain cube SVG is renamed or deleted
- Break: `mv roles/host_desktop_sway/files/domain-lab.svg /tmp/`
- Red: `tools/shell-tests/test_design.py`, "every domain icon has its source
  asset", reporting `no source SVG for: lab`. The five-domain block used to
  build a path and discard it, so a missing cube stayed green here and showed
  up only as a broken icon in the running Control Center.
- Restore: `mv /tmp/domain-lab.svg roles/host_desktop_sway/files/`

### A domain icon path drifts from the deployed location
- Break: change any `icon` value in `DOMAIN_META` inside
  `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Red: `tools/shell-tests/test_design.py`, "every domain icon points at the
  deployed cube path". The desktop role copies to
  `/usr/share/icons/hyperlab/domains/<id>.svg`; the manager must agree.
- Restore: `git checkout -- roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`

### The VM spec schema stops accepting `auto` memory
- Break: change `memory_mb` from `int_or_auto` to `int` in
  `schemas/vm-spec.v1.yml`.
- Red: `tests/static_contract.py`, "VM spec memory must stay resolvable from
  the live host budget". Every spec ships `memory_mb: auto` so that the host
  budget of ADR 0007 decides; a plain `int` would silently retire that policy.
- Restore: `git checkout -- schemas/vm-spec.v1.yml`

### The VM spec schema gains a third lifecycle or device profile
- Break: add `golden` to the `lifecycle` enum in `schemas/vm-spec.v1.yml`.
- Red: `tests/static_contract.py`, "VM spec schema must enumerate exactly the
  two lifecycles". ADR 0002 and ADR 0009 both depend on the pairs staying
  closed; the schema file was previously parsed but never inspected.
- Restore: `git checkout -- schemas/vm-spec.v1.yml`

## Cross-repository ownership

### The evidence status comes back into the ansible profile
- Break: add `status: component-verified` under any entry of `host_profiles`
  in `group_vars/all/hardware.yml`.
- Red: `tests/static_contract.py`, "must not carry an evidence status", and
  `tests/cross_repo_contract.py` when a sibling checkout is present. ADR 0006
  says a repository cannot certify itself; the field sat there for weeks
  because nothing enforced the decision the ADR had already taken.
- Restore: `git checkout -- group_vars/all/hardware.yml`

### The two repositories disagree on a VFIO ID
- Break: change one ID in `arch-hypervisor-lab/hardware/compatibility.yml`.
- Red: `tests/cross_repo_contract.py`, "VFIO IDs disagree", listing both
  sides. Without a sibling checkout this check skips loudly and says so
  instead of reporting a pass.
- Restore: `git checkout -- hardware/compatibility.yml` in the other repo.

### The dedicated cross-repo job loses its sibling
- Break: run `CROSS_REPO_REQUIRED=1 python tests/cross_repo_contract.py /tmp/absent`.
- Red: the check fails instead of skipping. A single-repo clone may skip; the
  job that exists to compare the pair may not.

### Looking Glass captured-input compatibility patch

- Break: replace the grabbed-aware press gate in
  `roles/looking_glass/files/client-captured-button-press.patch` with the
  upstream `!g_cursor.inView` gate.
- Red: `tests/looking_glass_client_input_contract.py` and
  `tests/contract_mutations.py`. The production client must retain the
  hardware-proven behavior without diagnostic logging, and the build stamp
  must bind the installed binary to the exact reviewed patch bytes.

### Looking Glass KVMFR reload guard

Mutation: remove the runtime-size condition from the KVMFR unload task.

Expected failure: the static contract rejects an unconditional KVMFR unload.
The role must compare the live device size through the versioned ioctl probe,
resolve the module for the running kernel, and refuse live device users before a
real resize.

### Performance/security regression guard

- Break: add `mitigations=off` to the VFIO boot profile in
  `roles/vfio_boot/defaults/main.yml`.
- Red: `tests/performance_security_contract.py` rejects performance settings
  that lower the host security floor.
- Restore: remove the injected token and rerun the contract.

### vfio_boot asks for the mode the ESP keeps

`problems/vfio-boot-modes-on-vfat-esp.md`. Each one turns
`tests/vfio_boot_esp_mode_contract.py` red with the message shown.

- Break: put `mode: "0644"` back on `Install the boot profiles` in
  `roles/vfio_boot/tasks/main.yml`.
  Red: "'Install the boot profiles' writes /boot/loader/entries/{{ item.file }}
  with a fixed mode '0644', not the one the ESP keeps".
- Break: in `tools/esp_file_mode.py`, answer `wanted` on vfat instead of
  `vfat_mode(options)`.
  Red: "the mode decided for the Nitro's ESP (fmask=0022) is not the 0755
  its files read".
- Break: drop the group-or-others write refusal in `decide()`.
  Red: "the tool accepted fmask=0000, which lets everyone write a boot entry".
- Break: drop the dmask refusal in `vfat_mode()`.
  Red: "the tool accepted dmask=0000, which lets everyone create or replace
  a boot entry".
- Break: take dmask as 0022 when the vfat mount does not show one.
  Red: "the tool accepted a vfat mount without dmask".
- Break: remove `vfio_boot_loader_file_mode is string` from the role's
  shape assertion.
  Red: "vfio_boot does not refuse a decided mode that is not a 0NNN string".
- Break: accept any `uid`/`gid` in `vfat_mode()`.
  Red: "the tool accepted a vfat mount whose files belong to uid 1000, not root".
- Break: remove `/boot/loader` from the findmnt loop.
  Red: "vfio_boot does not inspect /boot/loader, where it writes".
- Break: remove `check_mode: false` from the findmnt task.
  Red: "... only reads, but does not run in check mode, so --check --diff
  cannot compare the mode".
- Break: pass only the first findmnt document to the tool
  (`| first` instead of `| list | to_json`).
  Red: "the tool does not read every findmnt document the role collected".
- Restore: `git checkout -- roles/vfio_boot/tasks/main.yml tools/esp_file_mode.py`.

### Execute the ESP decision wiring under Ansible

The entries above preserve the original structural observations. The expanded
`tests/vfio_boot_esp_mode_contract.py` runs the production task objects before
its textual role guards. Runtime observations below were red, then restored
green, using this command from the repository root. Each mutation uses a fresh
disposable copy, backs up its target, invokes the unchanged discovered
entrypoint, restores the saved bytes and repeats all normal/check cases.
No production file in the source checkout is modified.

```bash
python - <<'PY'
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

root = Path.cwd()
entrypoint = 'tests/vfio_boot_esp_mode_contract.py'
role = 'roles/vfio_boot/tasks/main.yml'
tool = 'tools/esp_file_mode.py'
files = [entrypoint, role, tool, 'roles/vfio_boot/defaults/main.yml']
mutations = [
    ('stdin-first', role, '| list | to_json', '| first',
     'runtime vfat (normal): unexpected executed tasks'),
    ('fixed-fact', role, '"{{ vfio_boot_esp_mode.stdout }}"', '"0644"',
     'runtime vfat (normal): unexpected task results'),
    ('skip-check-probes', role,
     '  register: vfio_boot_esp_mounts\n  changed_when: false\n  check_mode: false',
     '  register: vfio_boot_esp_mounts\n  changed_when: false',
     'runtime vfat (--check): unexpected executed tasks'),
    ('one-directory', role, '    - /boot/loader\n', '',
     'runtime vfat (normal): findmnt call trace'),
    ('missing-overrides', entrypoint,
     '"--extra-vars", f"@{overrides}", str(play_path)]', 'str(play_path)]',
     'isolated dependency guard failed before commands'),
    ('crashed-refusal', tool, '        return 2\n', '        raise RuntimeError(str(exc))\n',
     'runtime unsafe-dmask (normal): expected deliberate refusal'),
    ('unsafe-selection', role, '  register: vfio_boot_esp_mounts\n',
     '  notify: Unexpected handler\n  register: vfio_boot_esp_mounts\n',
     'unsafe decision task selection'),
    ('changed-probe', role,
     '  register: vfio_boot_esp_mounts\n  changed_when: false\n  check_mode: false',
     '  register: vfio_boot_esp_mounts\n  check_mode: false',
     'runtime vfat (normal): recap changed is not 0'),
    ('duplicate-key', 'roles/vfio_boot/defaults/main.yml',
     'vfio_boot_file_mode: "0644"',
     'vfio_boot_file_mode: "0644"\nvfio_boot_file_mode: "0644"',
     'duplicate YAML keys'),
    ('private-user-site', entrypoint, ' "PYTHONUSERBASE": site.getuserbase(),', '',
     'the runtime child resolves the user site'),
]
mutations = [mutation for mutation in mutations if not sys.argv[1:] or mutation[0] in sys.argv[1:]]
assert mutations
for name, relative, before, after, diagnostic in mutations:
    with tempfile.TemporaryDirectory(prefix='esp-mode-mutation-') as temporary:
        workspace = Path(temporary)
        for relative_source in files:
            destination = workspace / relative_source
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / relative_source, destination)
        target = workspace / relative
        backup = workspace / 'original'
        shutil.copy2(target, backup)
        original = target.read_text(encoding='utf-8')
        assert original.count(before) == 1, name
        try:
            target.write_text(original.replace(before, after, 1), encoding='utf-8')
            result = subprocess.run([sys.executable, entrypoint], cwd=workspace,
                                    capture_output=True, text=True, timeout=180, check=False)
            print(f'{name}: mutated exit {result.returncode}', flush=True)
            print(result.stdout + result.stderr, flush=True)
            assert result.returncode != 0 and diagnostic in result.stderr, name
            if name == 'skip-check-probes':
                assert 'runtime different-options (normal): deliberate rc=2 refusal' in result.stdout
        finally:
            shutil.copy2(backup, target)
            restored = subprocess.run([sys.executable, entrypoint], cwd=workspace,
                                      capture_output=True, text=True, timeout=180, check=False)
            print(f'{name}: restored exit {restored.returncode}', flush=True)
            print(restored.stdout + restored.stderr, flush=True)
            assert restored.returncode == 0, name
PY
```

| Mutation | Specific observed red check | Restored result |
| --- | --- | --- |
| `stdin-first` | Normal vfat stops at `Decide the file mode the ESP keeps`, tool rc 2, `esp_file_mode: stdin must be a non-empty JSON list`; no publication or success assertion. | Exit 0, all twelve runtime cases and original tool/role checks pass. |
| `fixed-fact` | Normal vfat reaches `Verify the executed ESP mode fact` and fails `vfio_boot_loader_file_mode == '0755'`; the source shape assertion alone accepts the wrong string `0644`. | Exit 0, vfat publishes string `0755` in both modes. |
| `skip-check-probes` | All six normal cases pass as the positive control. Check-mode vfat skips the real probe task, then the decision task returns rc 2, `esp_file_mode: a findmnt document is not valid JSON: Expecting value: line 1 column 1 (char 0)`. | Exit 0, both probes execute in normal and check mode. |
| `one-directory` | Normal vfat finishes its fact assertion, but the trace has only `['-J', '-T', '/boot/loader/entries', '-o', 'TARGET,FSTYPE,OPTIONS']`, missing the `/boot/loader` call. | Exit 0, exactly both reviewed argv calls in every case. |
| `missing-overrides` | The initial `Verify isolated ESP fixture dependencies` assertion fails on the repository root before either command runs. | Exit 0, effective paths point to the temporary fake and the real repository tool. |
| `crashed-refusal` | `runtime unsafe-dmask (normal): expected deliberate refusal` rejects tool rc 1 and its traceback at the decision task, even though Ansible itself exits 2. | Exit 0, deliberate tool rc 2 and exact diagnostic in both modes. |
| `unsafe-selection` | `unsafe decision task selection` refuses the added `notify` before executing Ansible. | Exit 0, only the four reviewed task objects are selected. |
| `changed-probe` | Removing the probe's `changed_when: false` completes the fact assertion but fails `runtime vfat (normal): recap changed is not 0`, with actual changed=1. | Exit 0, changed=0 in every normal/check case. |
| `duplicate-key` | Repeating the default mode key fails `duplicate YAML keys` before executing Ansible. | Exit 0, the unambiguous real defaults load successfully. |
| `private-user-site` | Dropping `PYTHONUSERBASE` from the child environment fails `the runtime child resolves the user site` before any play runs: with HOME private, the child's user site moves under the temporary directory, where a `pip install --user` ansible (as in CI) cannot be imported. | Exit 0, the child resolves the parent's user site. |

Every restored invocation also checks ext4 default string `0644`, ext4 custom
string `0600`, unsafe `dmask=0000`, different targets and different options,
in both modes. Successful cases have zero changes and six OK tasks (fixture
path guard, four production tasks, expected-fact assertion); deliberate
refusals have two OK tasks and one failed decision, no skipped, unreachable,
rescued or ignored tasks. The standalone tool's original refusal helper and
cases remain unchanged; the stricter rc/diagnostic proof applies to the new
Ansible refusal scenarios.

### The sender-identity contract depends on the local zone

`problems/acceptance-contract-depended-on-the-local-zone.md`.

- Break: in `check_sender_identity()` of
  `tests/acceptance_scripts_contract.py`, set
  `since = time.mktime(time.strptime("2026-10-06 22:30:00", "%Y-%m-%d %H:%M:%S"))`.
- Red: `tests/acceptance_scripts_contract.py`, "a sender of this build was
  refused (TZ=UTC0)", in any zone the contract itself runs in.
- Break: remove the `time.tzset()` inside the zone loop (not the one in
  `finally`).
  Red: "TZ=<zone> is not in effect", for the first zone that is not the
  machine's own (observed: "TZ=UTC0 is not in effect: +0200, not +0000").
- Restore: `git checkout -- tests/acceptance_scripts_contract.py`.

### Sender start lines need an explicit UTC offset

`problems/acceptance-contract-depended-on-the-local-zone.md`, follow-up.

Observed in temporary copies of `tools/acceptance/sender_identity.py`, with
unchanged copies of its two expected-pin YAML files. Before each break,
the source was saved with `shutil.copyfile(source, backup)`; restoration
used `shutil.copyfile(backup, target)`. The loaded contract's `DIR` pointed
only at that temporary fixture. No production test override was added.

The checks were `check_sender_identity_timestamps()` and
`check_sender_identity_cli()` from `tests/acceptance_scripts_contract.py`,
with `TZ` and `time.tzset()` set to each existing `SENDER_ZONES` entry and
the effective offset checked. Each of the following turned red in all
four zones, then green after restoring the saved bytes (including all 88
CLI cases through file and standard input):

| Break in the temporary judge | Observed red |
| --- | --- |
| Replace the parse/offset-guard/conversion block with `when = datetime.fromisoformat(started).timestamp()` | `timezone-free start: expected timestamp verdict False`; CLI incorrectly exits 0. |
| Replace the guard's `raise ValueError(...)` with `started_at = started_at.replace(tzinfo=timezone.utc)` and import `timezone` | The same timezone-free refusal fails; CLI incorrectly exits 0. |
| Replace `when = started_at.timestamp()` with `when = started_at.replace(tzinfo=timezone.utc).timestamp()` and import `timezone` | `negative offset: expected timestamp verdict True`; CLI incorrectly exits 1. |
| Replace `when >= since` with `when > since` | `inclusive boundary: expected timestamp verdict True`; CLI incorrectly exits 1. |
| Replace `when >= since` with `True` | `one second stale: expected timestamp verdict False`; CLI incorrectly exits 0. |
| Replace `except ValueError:` with `except TypeError:` (CLI check) | Exit 1 with a traceback fails `the CLI did not return ordinary findings`. |

Before the fix, `TZ=UTC0 python tests/acceptance_scripts_contract.py` also
failed on `timezone-free start` in the normal discovered zone loop. After
the fix it printed `Acceptance scripts contract: OK`.

### The showcase script keeps host values off the take

`problems/showcase-demo-showed-host-values-on-camera.md` and
`problems/showcase-name-pattern-checked-three-characters.md`. Each break
goes into `tools/showcase/demo.sh` and turns `tests/showcase_contract.py`
red with the message shown. The fixture's stubs and environment carry the
sentinel `zq7x` and the address `203.0.113.77`.

- Break: put the old block back after the generic checklist (host name
  from `/proc/sys/kernel/hostname`, `id -un`, `${HOME}`, `ip -4 -o addr`),
  or any one of its four prints alone.
  Red: "walkthrough: a private sentinel (zq7x) reached stdout" (for the
  address print alone: "(203.0.113.77) reached stdout").
- Break: print `${HOME}` or `$(id -un)` with `>&2`.
  Red: "walkthrough: a private sentinel (zq7x) reached stderr".
- Break: read the host name with the `read` builtin from
  `/proc/sys/kernel/hostname` and print it. No stub can answer a builtin.
  Red: "the showcase script reads a host file: /proc/" (the source check,
  not the fixture).
- Break: drop `2>&1` from `shell_ipc` or from the preflight `qs` call,
  drop `2>/dev/null` from the inventory call, or drop `2>&1` from
  `open looking-glass`.
  Red: "walkthrough: a private sentinel (zq7x) reached stderr".
- Break: drop `2>/dev/null` after the inventory parser.
  Red: "unreadable inventory: stderr is not the one reason 'the Machine
  inventory is not readable'" (the traceback carries no sentinel; the
  one-line rule catches it).
- Break: remove the `*[!a-z0-9-]*` refusal.
  Red: "name ['x;id']: exit status 1, not 2".
- Break: remove the 31-character limit.
  Red: "name ['aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa']: exit status 1, not 2".
- Break: read an unreadable preflight inventory as absent
  (`|| state=absent`).
  Red: "failed inventory: the take went on".
- Break: remove the `already exists` refusal.
  Red: "duplicate Machine: exit status 0, not 1".
- Break: remove the 900-second bound of `wait_running`.
  Red: "Machine never running: stderr is not the one reason 'demo-01 is
  not running after 15 minutes'" (the fixture's `sleep` gives up after
  1000 seconds).
- Break: drop `>/dev/null 2>&1` from `sleep 5` (the fixture's `sleep`
  answers with sentinels on both streams).
  Red: "walkthrough: a private sentinel (zq7x) reached stdout".
- Break: drop the `|| { ...; fail ...; }` after `sleep 5`.
  Red: "sleep failing during the wait: stderr is not the one reason 'the
  wait for demo-01 was interrupted'".
- Break: drop `sleep` from the preflight tool loop.
  Red: "without sleep: stderr is not the one reason 'sleep is not
  installed'".
- Break: delete the `wait "${viewer}" ... || fail` line of
  `check_looking_glass`.
  Red: "Looking Glass failing during shot 5: exit status 0, not 1".
- Break: delete the `check_looking_glass` before the last `shell_ipc`.
  Red: "Looking Glass failing during shot 6: exit status 0, not 1".
- Break: delete the `kill -0` test, so the script waits for the client.
  Red: "Looking Glass failing during shot 6: the script did not finish
  within 120 seconds" (that stub ends only at shot 6's prompt; the case
  takes the full 120 seconds). The lingering-client case alone is red too:
  "Looking Glass client still running: the script waited for the client to
  end" (its stub sleeps 20 seconds).
- Break: print `${PWD}` before shot 1, or `$0` on stderr. The fixture runs
  the script by its full path from a checkout inside the sentinel home.
  Red: "walkthrough: a private sentinel (zq7x) reached stdout" (stderr
  for `$0`).
- Break: add `sudo -n true` before shot 1.
  Red: "walkthrough: the script ran a privileged or lifecycle tool:
  [['sudo', '-n', 'true']]".
- Break: add `hyperlabctl machine delete "${name}"` before the last
  `shell_ipc`.
  Red: "walkthrough: hyperlabctl was asked for ['machine', 'delete',
  'demo-01']".
- Restore: `git checkout -- tools/showcase/demo.sh`.

### The showcase fixture tells an exited client from a reaped one

`problems/showcase-contract-waited-for-reaping.md`. Each break goes into
`exited()` or `client_pid()` in `tests/showcase_contract.py` and turns
`python tests/showcase_contract.py` red with the message shown before the
take runs, whatever `sh` is. To replay the Looking Glass breaks above
under dash, put a directory whose `sh` links to dash first in `PATH`;
they are red under dash as under Bash.

- Break: replace the body of `exited()` with
  `return not Path(f"/proc/{pid}").exists()` (the check CI timed out on
  under dash).
  Red: "exit predicate: an exited, unreaped child counts as running".
- Break: replace the body of `exited()` with `return True`.
  Red: "exit predicate: a live child counts as exited".
- Break: drop the `require` on `<proc>/self/stat`, so a missing proc
  filesystem reads as every process gone.
  Red: "exit predicate: a missing proc filesystem counts as an exit".
- Break: in `client_pid()`, return `None` instead of refusing a line that
  is not a PID.
  Red: "client PID: '\n' was not refused".
- Break: in `client_pid()`, accept a file without its newline
  (`if not text:` for `if not text.endswith("\n"):`).
  Red: "... open-pid does not hold a PID: '12'".
- Break: put the first parser back in `exited()`, which split the line at
  its last `") "` and read the next word as the state.
  Red: "exit predicate: '7) Z\n' was not refused".
- Break: in `STAT_LINE`, accept any number of fields after the state
  (`(?: -?[0-9]+)*` for `(?: -?[0-9]+){49,}`).
  Red: "exit predicate: '7 (sh) Z\n' was not refused".
- Break: in `STAT_LINE`, accept a line with fewer than 49 fields after the
  state (`{1,}` for `{49,}`).
  Red: "exit predicate: '7 (sh) Z 1 -20 0 ... 0\n' was not refused" (48
  numbers).
- Break: in `STAT_LINE`, make the opening parenthesis optional (`\(?` for
  `\(`).
  Red: "exit predicate: '7 sh) Z 1 -20 0 ... 0\n' was not refused".
- Break: in `client_pid()`, read the file a second time for the result
  (`return int(path.read_text())`).
  Red: "client PID: '12\n' was read 2 times, not once".
- Restore: `git checkout -- tests/showcase_contract.py`.

Permission-denied read regression (observed on a disposable copy of
`tests/showcase_contract.py`, with unchanged copies of `tools/showcase/demo.sh`,
`docs/showcase.md` and
`roles/host_desktop_common/files/quickshell/hyperlab/ShellIpc.qml`):

- Break: change only `except (FileNotFoundError, ProcessLookupError):` to
  `except (FileNotFoundError, ProcessLookupError, PermissionError):` in
  `exited()` (insert the 17 bytes `, PermissionError`). Run
  `python tests/showcase_contract.py` from the disposable fixture root.
  Before this regression, that mutation stayed green: exit 0,
  "Showcase contract: OK"; the directory-read refusal did not catch it.
  With the regression, red (exit 1): "exit predicate: a denied stat read
  returned True instead of propagating PermissionError". The real
  `self/stat` file was present and the double had recorded exactly the
  intended PID stat read before that assertion failed. The new case
  requires the injected exception itself, rather than any refusal or a
  boolean result, and the double is passed only to that call.
- Restore: copy the saved intact contract over the disposable fixture's
  `tests/showcase_contract.py`, confirm the bytes with `cmp`, then rerun
  `python tests/showcase_contract.py`: green (exit 0), "Showcase contract:
  OK". The whole contract passes, including missing-PID, directory-read,
  malformed-line, live/zombie/reaped, single-read PID and walkthrough
  controls. The working predicate and production files were never changed.

### The showcase take keeps the chosen Machine

`tests/showcase_contract.py` completes the take twice: for `demo-01`
beside an unrelated running `other-01`, and for `v1-showcase` beside an
unrelated `demo-01` that is already running while `v1-showcase` goes from
absent to creating to running. Each break goes into
`tools/showcase/demo.sh` of a throwaway copy of the files the contract
reads (`tests/showcase_contract.py`, `tools/showcase/demo.sh`,
`docs/showcase.md` and `ShellIpc.qml`, at their repository paths); run
the copy's `tests/showcase_contract.py`. Every break below passes the
`demo-01` take and the contract as it was before the second take.

- Break: add `name=demo-01` after the 31-character limit.
  Red: "walkthrough v1-showcase: shot 2 does not give the chosen Machine
  name v1-showcase", followed by the script's own refusal "demo: demo-01
  already exists; pick a new name for a clean take".
- Break: open `demo-01` instead of `"${name}"` in the `open looking-glass`
  line.
  Red: "walkthrough v1-showcase: hyperlabctl was asked for ['open',
  'looking-glass', 'demo-01']" (every shot completes).
- Break: give `name demo-01,` instead of `name ${name},` in shot 2.
  Red: "walkthrough v1-showcase: shot 2 does not give the chosen Machine
  name v1-showcase".
- Break: in `wait_running`, ask `state_of demo-01` instead of
  `state_of "$1"`.
  Red: "walkthrough v1-showcase: shot 3 did not wait for the inventory to
  show v1-showcase running" (the wait ends on the unrelated running
  Machine at once, without a sleep).
- Restore: copy the intact `demo.sh` back; the copy's contract prints
  "Showcase contract: OK".

### A release gate passes only with every reviewed boolean true

`problems/release-pass-with-false-booleans.md`. The breaks go into
`tools/release_acceptance.py` (M1-M7) or `tools/release_probe.py`
(M8-M9). Run `python tests/release_acceptance_contract.py` and
`python tests/release_probe_contract.py`; they build temporary fixture
campaigns only. The red message is the first one each contract prints.

- M1. Break: in `validate_gate_payload`, replace
  `value is True or not complete,` with `True,`.
  Red: acceptance contract, "repository-software.clean_worktrees=false
  was recorded as a pass" (record) and "status accepted an edited pass
  with repository-software.clean_worktrees=false" (status and seal).
- M2. Break: delete `"spice_socket_private",` from `BOOL_FIELDS`.
  Red: acceptance contract, "tool booleans differ from the reviewed
  manifest booleans: missing=['spice_socket_private'] extra=[]", "pass
  gate looking-glass accepted spice_socket_private='true'" and the record
  and edited-evidence cases for `looking-glass`; probe contract, "field
  spice_socket_private is not a reviewed boolean".
- M3. Break: check truth only on record. Replace
  `value is True or not complete,` with `True,` and, after
  `validate_gate_payload(planned, payload, ...)` in `record_gate`, add a
  loop over `BOOL_FIELDS & set(payload)` that requires `payload[field] is
  True or status_value != "pass"`.
  Red: "status accepted an edited pass with
  repository-software.clean_worktrees=false". The record case stays
  green, as it should: `record_gate` still checks the incoming payload
  itself. Only the read paths lose the guard, which is what this break
  is meant to show.
- M4. Break: `isinstance(value, bool),` becomes
  `isinstance(value, (bool, int, str)),`.
  Red: "pass clean_worktrees='true': passed evidence gate
  repository-software field clean_worktrees must be true" (the refusal
  names truth instead of the type); in a failed gate the text is
  accepted.
- M5. Break: `"ready_to_seal": True,` in `status_report`.
  Red: "a pending campaign is ready to seal" and "a campaign failed at
  repository-software is ready to seal".
- M6. Break: `value is True or not complete,` becomes `value is True,`.
  Red: "a failed gate cannot hold repository-software.clean_worktrees=false"
  and "repository-software.clean_worktrees=false refused in a failed gate".
- M7. Break: add `"loopback_spice",` back to `BOOL_FIELDS`.
  Red: "tool booleans differ from the reviewed manifest booleans:
  missing=[] extra=['loopback_spice']"; probe contract, "gate looking-glass
  fields differ: missing=[] extra=['loopback_spice']".
- M8. Break: in `build_payload`, delete the `require(field not in
  BOOL_FIELDS, ...)` line of the `--value` loop.
  Red: probe contract, "boolean text was accepted", "boolean field
  clean_worktrees needs --true or --false" and "--value
  spice_socket_private=true was accepted".
- M9. Break: in the `--false` loop of `build_payload`,
  `set_once(field, False)` becomes `set_once(field, True)`.
  Red: probe contract, "--false clean_worktrees did not give false".
- Restore: `git checkout -- tools/release_acceptance.py tools/release_probe.py`.

### The creation plan agrees with the factory; a refused creation keeps nothing

`problems/machine-create-kept-record-after-projection-refused.md`. Each one
turns the named contract red with the message shown.

- Break: in `creation_plan()` of
  `tools/hyperlabctl/hyperlabctl/machine_provision.py`, set
  `profiles[profile] = {"memory_mb": "auto", "vcpus": 4, "disk_gib": 20}`
  instead of calling `_resource_values`.
  Red: `tests/c10_machine_create_plan_contract.py`, "workstation-dev/balanced:
  the plan differs from the record create writes".
- Break: in `_resource_values()` of `machine_factory.py`, compare a custom
  memory request with `MEMORY_FLOOR_MB` instead of
  `limits["memory_mb_min"]`, which comes from `custom_limits`.
  Red: `tests/c10_machine_create_plan_contract.py`, "server-arch: the
  factory accepted memory_mb=2047, below the plan's limit".
- Break: in `create()` of
  `roles/host_desktop_common/files/privatestack-machine-actions.py`, drop
  `command.append("--project")` and call `machine project NAME` after the
  creation, as two calls.
  Red: `tests/c10_machine_create_plan_contract.py`, "a refused projection
  left a record on a fresh registry: ['.lock', 'srv-01.yml']";
  `tests/host_machine_actions_bridge_contract.py`, "an unconfirmed creation
  went on: {} -> 'crashed: ... unexpected hyperlabctl call ('machine',
  'project', 'srv-a')'".
- Break: in `_undo_creation()` of `commands/machine.py`, replace the call
  to `_remove_staged_spec()` with `reason = None`.
  Red: `tests/c10_machine_create_plan_contract.py`, "['link']: a creation
  refused with no record left a record or spec behind".
- Break: in `MachineCommand._create()`, pass `None` instead of the
  announced publication to `_undo_creation()`, so the record the real
  `os.link` published is not undone.
  Red: `tests/c10_machine_create_plan_contract.py`, "['fsync']: a creation
  refused with the record published left a record or spec behind".
- Break: in `create_machine()` of `machine_registry.py`, replace the call
  to `withdraw_published()` with `left = None`.
  Red: `tests/c10_machine_registry_contract.py`, "a creation refused after
  its publication left its record behind". (The create-plan contract stays
  green: the CLI calls `publish_machine()`, not `create_machine()`.)
- Break: in `_undo_creation()`, change `if left:` before "is kept, since
  the record's withdrawal did not complete" to `if False:`, so the spec is
  removed although the record stays.
  Red: `tests/c10_machine_create_plan_contract.py`, "['fsync',
  'unlink-record']: the spec was removed".
- Break: in `withdraw_published()`, replace the regular-file and inode
  condition with `False`.
  Red: `tests/c10_machine_create_plan_contract.py`, "['fsync',
  'copy-record']: an unfinished undo was not reported as such".
- Break: in `withdraw_published()`, append `and False` to the digest
  comparison.
  Red: `tests/c10_machine_create_plan_contract.py`, "['fsync',
  'rewrite-record']: an unfinished undo was not reported as such".
- Break: in `_remove_staged_spec()`, append `and False` to
  `_identify(path) != staged`.
  Red: `tests/c10_machine_create_plan_contract.py`, "['fsync',
  'replace-spec']: an unfinished undo was not reported as such".
- Break: in `MachineCommand._create()`, replace
  `with registry_lock(create=True):` with `with contextlib.nullcontext():`.
  Red: `tests/c10_machine_create_plan_contract.py`, "['link']: a removal
  ran without the registry lock"; with `check_withdraw` run on its own,
  "a staged creation did not wait for the registry lock".
- Break: in the bridge's `create()`, drop the comparison of the answer's
  `spec` with `vm-specs/.generated/NAME.yml`.
  Red: `tests/host_machine_actions_bridge_contract.py`, "an unconfirmed
  creation went on".
- Break: let the bridge's `TOKEN` start with a dash
  (`^[a-z0-9-][a-z0-9-]{0,63}$`).
  Red: `tests/host_machine_actions_bridge_contract.py`, "an option-like value
  at position 4 reached hyperlabctl".
- Break: drop the early `NUMBER` check in the bridge's `create()`, so the
  custom values are checked only after the plan is read.
  Red: `tests/host_machine_actions_bridge_contract.py`, "an option-like value
  at position 7 reached hyperlabctl".
- Break: in `guest_key()` of `machine_provision.py`, let the type check
  pass `ssh-rsa` (`if kind not in ("ssh-ed25519", "ssh-rsa"):`).
  Red: `tests/c10_machine_create_plan_contract.py`, "rsa key refused for
  the wrong reason" (the shape check still refuses it, without naming the
  type).
- Break: in `guest_key()`, count only the non-blank lines again
  (`[line for line in text.splitlines() if line.strip()]`).
  Red: `tests/c10_machine_create_plan_contract.py`, "leading blank key
  accepted".
- Break: in `withdraw_machine()` of `machine_registry.py`, skip the digest
  comparison.
  Red: `tests/c10_machine_create_plan_contract.py`, "withdraw with digest
  '000...000': 0".
- Break: in `MachineCommand._withdraw()`, compare the generated spec with
  the projection by `is` instead of `==`.
  Red: `tests/c10_machine_create_plan_contract.py`, "withdraw removed a
  projected Machine".
- Break: in `MachineCommand._withdraw()`, remove the `domain_names(ctx)`
  check.
  Red: `tests/c10_machine_create_plan_contract.py`, "withdraw removed a
  record whose domain exists".
- Break: in `MachineCommand._withdraw()`, replace `with registry_lock():`
  with `with contextlib.nullcontext():` (and import `contextlib`).
  Red: `tests/c10_machine_create_plan_contract.py`, "withdraw did not wait
  for the registry lock".
- Break: the same in `MachineCommand._project()`.
  Red: `tests/c10_machine_create_plan_contract.py`, "project did not wait
  for the registry lock".
- Break: in `guest_key()` of `machine_provision.py`, return
  `"fingerprint": "SHA256:wrong"`.
  Red: `tests/c10_machine_creation_plan_contract.py`, "guest key not
  reported"; `tests/c10_machine_create_plan_contract.py`, "a valid guest
  key was not accepted". Both compute the expected fingerprint of their
  synthetic key themselves.
- Break: in `MachineCommand._withdraw()`, catch `ContractError` from
  `read_generated_spec()` and set `existing = None`.
  Red: `tests/c10_machine_create_plan_contract.py`, "withdraw went on with
  a malformed spec: 0".
- Break: in `read_generated_spec()` of `machine_factory.py`, load with
  `yaml.SafeLoader` instead of `_UniqueKeyLoader`.
  Red: `tests/c10_machine_create_plan_contract.py`, "withdraw went on with
  a duplicate key spec: 0".
- Break: in `MachineCommand._create()`, catch `Exception` instead of
  `BaseException` around the publication.
  Red: `tests/c10_machine_create_plan_contract.py`,
  "['interrupt-after-link']: a creation refused with the record published
  left a record or spec behind (record kept: True, spec kept: True)".
- Break: the same in `create_machine()` of `machine_registry.py`.
  Red: `tests/c10_machine_registry_contract.py`, "a cancellation after the
  publication escaped create_machine(); record left: True".
- Break: in `publish_machine()`, delete the `announce(publication)` call
  before `os.link`, so the caller learns of the publication only once it
  returns.
  Red: `tests/c10_machine_create_plan_contract.py`, "['fsync']: a creation
  refused with the record published left a record or spec behind (record
  kept: True, spec kept: False)"; `tests/c10_machine_registry_contract.py`,
  "a creation refused after its publication left its record behind".
- Break: in `create_machine()`, replace `with registry_lock(...)` with
  `with contextlib.nullcontext():`.
  Red: `tests/c10_machine_registry_contract.py`, "a library rollback
  removed a record without the registry lock"; with
  `verify_library_creation_locked` run on its own, "create_machine()
  published while another process held the registry lock".
- Break: in `read_generated_spec()` of `machine_factory.py`, replace
  `if not stat.S_ISDIR(info.st_mode):` with `if False:`.
  Red: `tests/c10_machine_create_plan_contract.py`, "withdraw went on
  through a dangling generated directory link".
- Break: in `MachineCommand._create()`, replace
  `if digest != published.sha256:` with `if False:`.
  Red: `tests/c10_machine_create_plan_contract.py`, "['wrong-digest']: a
  creation refused with the record published left a record or spec behind
  (record kept: True, spec kept: True): launched".
- Restore: copy the broken file back from the copy taken before the break.

### Public content stays free of process wording and a local login

`tests/public_repository_process_hygiene_contract.py` and a local
assertion playbook. The breaks were made in a temporary copy of the
tree: the files of `git ls-files -c -o --exclude-standard` copied to a
new directory, which then gets `git init`, so the contract discovers
every file there as untracked. The playbook runs from that copy with
`-i inventory.ini` on `localhost` through the local connection, gathers
no facts and asserts `hostvars['svc-jellyfin']['ansible_user']` equals
the expected name and `admin_user`; it never contacts the service VM.
It runs three times: with the repository setting, and with
`-e admin_user=svcproofa` and `-e admin_user=svcproofb` (the positive
controls, green on the intact tree). `ansible-inventory --host
svc-jellyfin` shows only the unrendered `{{ admin_user }}`, which is
why the value is asserted in a play. The red message is the one the
contract prints.

The playbook observes one host variable, `ansible_user`, after
rendering; "effective user" in the entries below means that value. It is
not the SSH login. The SSH connection plugin reads its `remote_user`
option from the variables `ansible_user` and `ansible_ssh_user`, in that
order, and when both are set the later one in that list,
`ansible_ssh_user`, is chosen. The playbook never asks the plugin, so it
cannot see a competing alias. For M7 the choice was resolved separately,
with the installed Ansible 2.21.4 and no connection: in a temporary copy
made the same way, `PlaybookCLI` parsed `-i inventory.ini` and the `-e`
overrides and built the inventory and variables. A play for
`svc-jellyfin` and a task that never ran gave the task variables. The
`ssh` plugin, chosen by the task's connection keyword, was loaded but
never connected. It received the rendered variables through
`_resolve_option_variables` and `set_options`, as the task executor
passes them, and `get_option_and_origin('remote_user')` returned the
login and its source. Process spawns and socket connects were trapped
during resolution and none happened. On the intact inventory it returned
`svcproofa` and `svcproofb` for the two overrides and the configured
`admin_user` without one, each from `var: ansible_user`.

- M1. Break: put "outside the restricted" and, on the next line, the
  removed two-word phrase back at the end of the introductory note of
  `docs/c9-independent-review-2026-09-27.md`.
  Red: "FAIL public process metadata:
  docs/c9-independent-review-2026-09-27.md:11". The playbook stays
  green: it does not read the document.
- M2. Break: the `svc-jellyfin` line of `inventory.ini` gets back the
  literal `ansible_user=` of the configured name.
  Red: "FAIL public connection identity: inventory.ini:5: connection
  user is not the admin_user setting"; playbook red for both overrides
  (the effective user stays the literal).
- M3. Break: `ansible_user=svcliteral`, an unrelated synthetic name.
  Red: the same contract message; playbook red in all three runs.
- M4. Break: delete `ansible_user="{{ admin_user }}"` from the line.
  Red: "inventory.ini:5: svc-jellyfin sets its connection user 0
  times"; playbook red in all three runs (no `ansible_user`).
- M5. Break: `ansible_user="{{ 'NAME' }}"`, a quoted constant.
  Red: "inventory.ini:5: connection user does not parse". The INI
  plugin evaluates that value as a set inside a set and rejects the
  whole inventory, so the playbook is red in all three runs. Before the
  contract caught `TypeError` here it stopped with a traceback.
- M5b. Break: `ansible_user="{{ 'NAME' | string }}"`, a constant the
  plugin accepts.
  Red: "connection user is not the admin_user setting"; playbook red
  for both overrides.
- M6. Break: `ansible_user="{{ guest_cloud_init_user }}"`.
  Red: the same contract message; playbook red for both overrides.
- M7. Break: a `[services:vars]` section with
  `ansible_ssh_user=svcliteral` before `[jellyfin]`.
  Red: "inventory.ini:8: connection user is not the admin_user
  setting". The playbook stays green in all three runs because the
  rendered `ansible_user` is unchanged; it does not show the SSH login.
  The SSH plugin's resolution picks the group alias: `svcliteral` from
  `var: ansible_ssh_user`, with `-e admin_user=svcproofa` and in the
  other two runs. Only the contract catches M7. With the injected alias
  removed, the contract is green, the playbook is green three times and
  the resolution is `svcproofa` and `svcproofb` again.
- M8. Break: uncomment the `devbox` line and add
  `ansible_user=svcliteral`.
  Red: "inventory.ini:13: connection user is not the admin_user
  setting". Playbook green, as it reads only `svc-jellyfin`.
- M9. Break: a second identical `svc-jellyfin` line in `[services]`.
  Red: "inventory.ini:0: svc-jellyfin is defined 2 times in
  [services]". Playbook green.
- M10. Break: append a second `ansible_user="{{ admin_user }}"` to the
  line.
  Red: "inventory.ini:5: svc-jellyfin sets its connection user 2
  times". Playbook green: both assignments carry the same value.
- M11. Break: move `inventory.ini` away.
  Red: "inventory.ini:0: inventory is unreadable"; playbook red in all
  three runs.
- M12. Break: append `[extra:children]`, then `[jellyfin] # connection
  identity` and `svc-jellyfin ansible_user=svcliteral`.
  Red: "inventory.ini:16: connection user is not the admin_user
  setting"; playbook red in all three runs (the later line wins, the
  effective user is the literal). Before the contract took the plugin's
  section expression, which allows a trailing `#` comment, it read the
  commented header as a line of `[extra:children]`, skipped the host
  line after it and stayed green.
- M13. Positive control: `[services]` becomes `[services] # service
  VMs`. Contract and playbook stay green. Before the same fix the
  contract refused it with "svc-jellyfin is defined 0 times in
  [services]".
- M14. Break: append `[extra:children]` and
  `svc-jellyfin ansible_user=svcliteral`.
  Red: "inventory.ini:15: child group line does not parse". The plugin
  refuses the inventory with "Expected group name"; the playbook stays
  green only because the hosts read before that line remain loaded.
- M15. Break: `[jellyfin]` becomes `[jellyfin] ; connection identity`
  (the plugin's header comment is `#` only).
  Red: "inventory.ini:7: host variable is not key=value" and
  "svc-jellyfin is defined 2 times in [services]". Playbook green.
- M16. Break: append `[jellyfin:hostz]` and
  `svc-jellyfin ansible_user=svcliteral`.
  Red: "inventory.ini:14: section type is unknown" and "inventory.ini:15:
  connection user is not the admin_user setting". Playbook green for the
  same reason as M14: the plugin refuses the inventory with "Section
  [jellyfin:hostz] has unknown type: hostz" after the hosts above it.
- Restore: copy the broken file back from the intact tree; the contract
  prints "Public repository process hygiene contract: OK" and the three
  playbook runs pass again.

### Machine provisioning runs the reviewed plan on the exact projection

`tests/host_machine_provision_contract.py`,
`tests/c10_machine_creation_plan_contract.py`,
`tests/host_operation_lifecycle_contract.py` and
`tests/host_operation_integration_contract.py`. Each break was made in
the working tree with a copy of the file kept aside, the named contract
run (`python tests/<contract>.py`), the copy put back and the contract
run again green. The red message is the one the contract prints.

- M1. Break: in `resolve()` of `privatestack-operation.py`, accept any
  argv whose first element is the provisioner (`argv[:1] ==
  [PROVISION]`).
  Red (lifecycle): "the runner accepted a provisioning command with
  extra argument".
- M2. Break: accept any two-element argv starting with the provisioner,
  whatever the name.
  Red (lifecycle): "the runner accepted a provisioning command with
  another Machine".
- M3. Break: the registry's `machine.provision` command back to
  `privatestack-machine-provision --spec {spec} {domain}` (absolute).
  Red (lifecycle): the first `resolve()` raises
  "invalid-reviewed-command".
- M4. Break: in `provision_steps()`, `if not same_document(stored,
  project_vm_spec(root, record)):` becomes `if False:`.
  Red (creation plan): "projection case memory: accepted what must be
  refused (differs from the projection)"; red (provisioner, real CLI):
  "the provisioner ran with an edited spec (memory)", three playbooks
  called.
- M5. Break: drop `and spec_hash == record["spec_digest"]` from the
  run-time check in `run()`.
  Red (lifecycle): "drifted spec ran", the child the runner tried to
  start after the spec changed.
- M6. Break: check the playbook files in the step loop of `main()`
  instead of in `steps_for()`.
  Red (provisioner): "a plan with a missing final playbook ran or
  asked", four playbooks called and the password asked before the
  refusal.
- M7. Break: check every playbook file but the last
  (`for step in steps[:-1]:`).
  Red (provisioner): "a plan with a missing final playbook ran or
  asked", all five called.
- M8. Break: `CANCELLING = (signal.SIGHUP,)`, no SIGTERM handler.
  Red (provisioner, real PTY): "the hash file outlived SIGTERM".
- M9. Break: `CANCELLING = (signal.SIGTERM,)`, no SIGHUP handler.
  Red (provisioner, real PTY): "the hash file outlived SIGHUP".
- M10. Break: `provision_steps()` no longer appends `profile-second`.
  Red (creation plan): "steps: ['create-domain', 'inventory',
  'profile-first', 'close-access']".
- M11. Break: `provision_steps()` no longer appends `close-access`.
  Red (creation plan): "server steps differ from docs/first-machine.md".
- M12. Break: a step only has to start with its reviewed argv
  (`argv[:len(expected)] == expected`).
  Red (provisioner): "tampered steps (host privilege) ran or asked".
- M13. Break: drop the `gaming-dirty` entry from the provisioner's
  `PROFILE_PLAYBOOKS`.
  Red (provisioner): "the provisioner's reviewed profiles differ from
  hyperlabctl's table".
- M14. Break: `run_step()` catches `ZeroDivisionError` instead of
  `BaseException`, so a cancelled run does not stop its playbook.
  Red (provisioner, real PTY): "the running playbook outlived SIGINT".
  The first version of the contract stayed green: the provisioner leads
  the terminal's session, so its exit hangs the terminal up and the
  recording playbook died of SIGHUP. The held playbook now ignores
  SIGHUP and records the SIGTERM it gets, with the hash file still
  present.
- M15. Break: in `resolve()`, drop the requirement that the spec is
  `vm-specs/.generated/NAME.yml`.
  Red (lifecycle): "unsafe request accepted" (a checked-in spec).
- M16. Break: the provisioner's `if rc != 0:` becomes `if False:`.
  Red (provisioner): "a failed profile pass did not stop"; red
  (integration, real bridge, runner and provisioner): "a failed
  provisioning reported success".
- M1-M16 were run again on the tree that carries the three review fixes
  below, with the same breaks (M4 and M13 on the code as it now reads)
  and the same red messages.
- M17. Break: in `run()` of `privatestack-operation.py`, the stopped
  command's wait back to `child.wait(timeout=3)` for every action.
  Red (integration, real runner and provisioner, the first profile pass
  ignoring the hangup and taking five seconds to end): "the hash file
  outlived the stopped operation"; red (lifecycle): "stop deadlines
  changed".
- M18. Break: `PROVISION_STOP_GRACE = 3`.
  Red (integration): "the hash file outlived the stopped operation"; red
  (lifecycle): "the runner may kill the provisioner before it removes the
  hash file: 3 s for 10 s".
- M19. Break: in the provisioner's signal handler (`cancel()` then,
  `Stop.handle()` now), drop the early return for a signal that is not
  the first, so every later signal raises again.
  Red (provisioner, real PTY, SIGHUP, SIGTERM and SIGINT sent while the
  cancelled playbook takes two seconds to end): "the hash file outlived
  repeated signals".
- M20. Break: in `provision_steps()`, back to plain equality, `if stored
  != project_vm_spec(root, record):`.
  Red (creation plan): "projection case boolean for integer: accepted
  what must be refused (differs from the projection)"; red (provisioner,
  real CLI): "the provisioner ran with an edited spec (float memory)".
  The contracts stop at their first red case; `vcpus true for 1` on the
  one-vCPU Machine follows in both.
- M21. Break: after the step ids are checked in `steps_for()`, take the
  profile from the plan again (`profile = plan["steps"][2]["argv"][5]`
  for a workstation).
  Red (provisioner): "tampered steps (another Template's profile) ran or
  asked".
- M22. Break: in `mapped_profile()`, drop `record.get("id") == machine`.
  Red (provisioner): "a plan with another Machine's record ran or asked".
- M1-M22 were run again on the tree that also starts each playbook
  inside `Stop.deferred()`, with the same red messages.
- M23. Break: `run_step()` back to its earlier form, `child =
  subprocess.Popen(...)` before the `try` and no deferral.
  Red (integration, the stop delivered inside `Popen()` of the first
  profile pass): "the playbook was not stopped and reaped before its hash
  file was removed", the observer showing the playbook still sleeping
  (`S`) when the file was removed and no reap of it.
- M24. Break: the provisioner's `child.kill()` after `PLAYBOOK_GRACE`
  becomes `pass`.
  Red (integration, a playbook that ignores the hangup and SIGTERM): "the
  hash file outlived the stopped operation"; the provisioner waits on the
  playbook until the runner kills it after `PROVISION_STOP_GRACE`.
- M25. Break: drop the `child.wait()` that follows `child.kill()`.
  Red (integration, the same playbook): "the playbook was not stopped and
  reaped before its hash file was removed"; the killed playbook still has
  a `/proc` entry when the file is removed.
- M26. Break: start the playbook under `held()` (the ending signals
  blocked in the kernel) instead of `Stop.deferred()`.
  Red (integration, cooperative case): "the playbook started with SIGHUP
  blocked or ignored"; the mask survives `exec`, so restoring the
  provisioner's own does not reach the playbook.
- M27. Break: `Stop.deferred()` no longer raises the signal it noted.
  Red (integration, the stop inside `Popen()`): "the hash file outlived
  the stopped operation"; the run goes on waiting on the playbook.
- M28. Break: `run_step()` cleans up without checking that a playbook was
  started (`if True:` for `if child is not None:`).
  Red (provisioner, real PTY, the first profile pass cannot be started):
  "a playbook that could not be started was not refused"; the cleanup
  fails on `None` and the run ends with a traceback instead of status 2.
- Restore: the copy goes back; the four contracts print their OK line.

### The GPU ladder state is committed without its transaction

`problems/gpu-ladder-state-write-fail-open.md`. Each break is one edit of
`roles/gpu_handoff/files/qemu`; the red check is `bats tests/hook.bats`.
The six "concurrent prepares" tests are called the races below: four on a
fresh boot, two over rung 3.

- Break: ignore the write status
  (`if ! { printf '%s\n' "${trust}" > "${temp}" || :; }; then`).
  Red: "a failed rung write refuses, keeps the old rung and leaves no
  temporary file" and "a failed first rung write records no state that
  could authorize a start" (the empty temporary file is published).
- Break: ignore the rename status (`|| :` after the `mv -f -T`).
  Red: "a failed rename refuses, keeps the old rung and leaves no
  temporary file".
- Break: ignore the `mktemp` status (`|| :` inside the substitution).
  Red: "a failed temporary file creation refuses and leaves the rung
  byte-identical" (the path check still refuses, but too late to say why).
- Break: replace the `flock -x -w` condition with `false`.
  Red: all six races; "concurrent prepares on a fresh boot: a stale clean
  commit cannot overwrite dirty" fails on `[ "$(state)" = "1" ]`, the
  stale clean commit having left rung 3. Also both "failed lock
  acquisition" tests and "an interruption while taking the lock refuses
  and records nothing".
- Break: insert `flock -u "${lock_fd}"` before the trust file is read.
  Red: all six races, again on rung 3 for the fresh-boot clean/dirty one.
- Break: insert
  `if [[ -e "${STATE_FILE}" ]]; then flock -u "${lock_fd}"; fi` there
  instead, so the lock holds only while the first rung is created.
  Red: the two races over rung 3; "a stale dev commit cannot overwrite
  dirty" fails on `[ "$(state)" = "1" ]` with rung 2, and in "dev waiting
  on a dirty commit is refused" dev is accepted. The four fresh-boot races
  stay green: they never see an existing rung.
- Break: write the rung straight to `"${STATE_FILE}"` and drop the `mv`.
  Red: twelve tests, among them the two write-failure tests (the old rung
  is truncated), the rename, interrupt and kill tests and the races.
- Break: drop `-L "${STATE_FILE}" ||` from the trust file check.
  Red: "a redirected trust file is refused and neither it nor its target
  changes".
- Break: drop `-L "${LOCK_FILE}" ||` from the first lock check.
  Red: "a redirected lock is refused and its target is not created".
- Break: drop `umask 077 &&` from the lock creation.
  Red: "the lock is created private and the published rung stays
  world-readable".
- Break: drop the `chmod 0644` (`if false; then`).
  Red: the same mode test, and "an interruption during a successful commit
  step still refuses" (its signal came from `chmod`).
- Break: disable the temporary path check (`if false && [[ ...`).
  Red: "a temporary file outside the state directory is refused and kept".
- Break: drop the first `trap 'exit 1' HUP INT TERM`, before `mkdir`.
  Red: "an interruption while taking the lock refuses and records nothing",
  on the status only: Bash still runs the EXIT trap on a fatal TERM, but
  exits 143, not 1.
- Break: drop `trap 'pending_signal=1' HUP INT TERM`.
  Red: "a signal while the temporary file is created removes it and
  refuses": the hook exits before it owns the file and leaves it behind.
- Break: drop the `trap 'exit 1' HUP INT TERM` after `owned_temp`, so the
  signal stays held for the rest of the commit.
  Red: "an interruption during a successful commit step still refuses":
  the hook publishes rung 1 and exits 0.
- Restore: `git checkout -- roles/gpu_handoff/files/qemu`.

### CI executes the local shell, palette and choices checks

`problems/ci-skipped-shell-palette-and-choices.md`.
`python tests/ci_verify_parity_contract.py` is the red check below. Run
`python tests/contract_mutations.py CiVerifyParityMutationTests` to replay the
breaks automatically on temporary copies of the two entrypoints. Each test
requires the named behavioral or structural refusal; a surviving mutation is a
failure. The baseline with every stub passing must be green, and each of the
six stubs is independently made to fail in both paths. The actual suites run
separately; successful stub runs do not certify their implementations.

The test method names below follow
`python tests/contract_mutations.py CiVerifyParityMutationTests.`; append the
method to that prefix to replay one mutation. Copy the input files before a
manual break and restore those copies afterward.

| Test method | Break in the temporary copy | Required red diagnostic |
| --- | --- | --- |
| `test_ci_shell_step_kept_only_as_its_name_and_a_comment` | Replace the shell step's run command with a comment and echo of that command; keep the display name. | `CI did not run sh tools/shell-tests/run.sh` |
| `test_ci_shell_check_behind_an_unreachable_branch` | Put the shell command inside `if false; then ...; fi`. | Same missing shell invocation |
| `test_ci_shell_check_moved_into_the_toolchain_step` | Move the shell check into the excluded installation step. | Same missing shell invocation |
| `test_ci_drops_any_palette_or_choices_command` | Remove each of the five 0g commands separately. | `CI did not run` followed by the exact removed argv |
| `test_a_required_command_may_not_run_twice` | Duplicate the palette invocation in either entrypoint. | That path `ran` the command `2 times` |
| `test_ci_palette_argument_changes` | Change `tools/palette/palette.yml` to `tools/palette/palette.yaml`. | Missing original palette argv and unexpected changed argv |
| `test_ci_surfaces_argument_changes` | Change the surfaces argument from `themes` to `roles/host_desktop_sway/files`. | Missing original surfaces argv and unexpected changed argv |
| `test_matching_wrong_arguments_in_both_paths_are_refused` | Change the palette argument in both entrypoints. | Missing original palette argv despite matching execution lists |
| `test_ci_palette_step_may_not_continue_on_error` | Add `continue-on-error: true` to the palette step. | Step `sets 'continue-on-error'` |
| `test_ci_shell_step_may_not_wait_for_a_manual_event` | Add `if: github.event_name == 'workflow_dispatch'` to the shell step. | Step `sets 'if'` |
| `test_ci_validation_job_may_not_be_optional` | Add `continue-on-error: true` to `validate`. | Job `sets 'continue-on-error'` |
| `test_ci_must_still_run_on_pull_requests` | Remove the pull-request trigger. | `CI must run on every push and every pull request, unfiltered` |
| `test_ci_discarded_status_hides_a_failure` | Append `|| true` to the consistency check. | `CI succeeded while` that check `failed` |
| `test_ci_discards_a_failed_child_status` | Background the shell check and discard `wait`'s result. | `CI succeeded while sh tools/shell-tests/run.sh failed` |
| `test_ci_pipe_to_tee_hides_a_failure` | Pipe the shell check to `tee` under the default shell without pipefail. | Same masked shell failure |
| `test_ci_later_success_hides_a_failure` | Use `set +e` before the palette check and append `echo done` after the last command. | `CI succeeded while` the palette check `failed` |
| `test_ci_six_checks_after_a_failing_step_are_skipped` | Move the shell and palette/choices steps back after the discovered structural contracts step. | `CI skipped` the six checks `when python 'tests/*_contract.py' failed` |
| `test_verify_discarded_status_hides_a_failure` | Replace `run python3 tools/choices/choices.py check` with an unchecked command and discarded status. | `verify.sh exited 0 while` that check `failed` |
| `test_verify_drops_the_shell_check` | Remove the local shell check. | `CI and verify.sh run different tool checks` |
| `test_verify_gains_a_check_ci_does_not_run` | Add a stubbed invocation of a nonexistent extra palette script locally. | Same divergent execution diagnostic |
| `test_ci_duplicate_yaml_key_is_refused` | Duplicate the shell step's `run` key. | `duplicate YAML key` |
| `test_ci_duplicate_step_id_is_refused` | Give the shell step the existing `structural_contracts` id. | `duplicate step id` |
| `test_redirected_entrypoints_are_refused` | Replace either entrypoint with a symlink to an identical copy. | `entrypoint must be a regular, unredirected file` |
| `test_ci_unmodelled_shell_is_refused` | Supply a YAML mapping as the shell setting. | `uses shell` with a refusal, without a traceback |

All listed breaks were observed red on temporary copies and restored green.
Before the input validation fix, duplicate keys, duplicate step ids and both
redirected files stayed green, and the malformed shell raised TypeError; the
new mutation tests exposed these gaps and now pass. The six steps first sat
after the structural contracts step: with every other stub made to fail in
turn, `ruff`, `ansible-lint`, the syntax check and the contract loop each
skipped all six, and moving the steps right after the toolchain turned that
check green. The earlier committed CI
workflow, with only its toolchain id added for the fixture, was also observed
red for all six missing invocations, then green after restoring the new steps.

### verify.sh runs the unprivileged render invariants without sudo

`python tests/verify_render_selection_contract.py` is the red check below. It
runs the shipped `verify.sh` in a temporary checkout where every tool it calls,
`sudo` included, is a recording stub, with stdin redirected and stdout either a
pipe or a terminal, since the render suite is invoked from one place for each.
Its cases are a run without any credential (passing, with a failing render
suite, with a failing `ruff`), a supplied password file (passing, failing),
passwordless sudo (passing, failing) and a supplied file that is missing or,
when not run as root, mode 0. Run
`python tests/contract_mutations.py VerifyRenderSelectionMutationTests` to
replay the breaks automatically on a temporary copy of `verify.sh`; append the
method name to that prefix to replay one. The stubs do not certify the render
suite itself: `ansible-playbook -i inventory.ini tests/render.yml` still has to
pass with credentials.

| Test method | Break in the temporary copy | Required red diagnostic |
| --- | --- | --- |
| `test_no_credentials_returns_before_the_render_suite` | Put back `fail=1` and `return` in place of the partial selection. | `partial success (pipe): render suite ran [], expected` the `--skip-tags privileged` argv |
| `test_partial_run_must_skip_only_the_privileged_tag` | Set `render_select=()` in the no-credential branch. | `partial success (pipe): render suite ran` the argv without `--skip-tags privileged` |
| `test_full_runs_may_not_skip_the_judge` | Default `render_select` to `--skip-tags privileged`, or add it to the password-file or the passwordless branch only. | `full success with a supplied file` or `passwordless full success` `render suite ran` an argv with `--skip-tags privileged` |
| `test_partial_render_failure_may_not_be_swallowed` | Call the pipe-mode render suite without `run`, or drop `fail=1` after the terminal-mode `FAIL`. | `partial render failure (pipe)` or `(terminal)`: `verdict ['VERIFICATION INCOMPLETE ...']` |
| `test_partial_success_may_not_print_all_green` | Drop `render_judge_missing` from the ALL GREEN condition. | `partial success (pipe): verdict ['ALL GREEN - ready to commit.']`, with `verify.sh exited 0, expected 1` |
| `test_failure_may_not_be_reported_as_the_missing_judge` | Test `render_judge_missing` before `fail` in the verdict. | `partial run with a lint failure (pipe): verdict ['VERIFICATION INCOMPLETE ...']` |
| `test_partial_run_must_name_the_missing_judge` | Drop the `NOT RUN` line of level 2b. | `partial success (pipe): level 2b reports the nft -c judge as not run 0 times, expected 1` |
| `test_unreadable_supplied_file_may_not_fall_back` | Test the configured file with `-r` instead of `-n`, so an unreadable one falls through. | `supplied file missing (pipe): render suite ran` the `--skip-tags privileged` argv, and `sudo ran ['sudo -n true'], expected []` |

All listed breaks were also made by hand on `verify.sh` from a saved copy:
each turned the contract red with the diagnostic above (between 4 and 20
errors), and restoring the copy turned it green. Before the change, the
contract was red only for the three no-credential cases, in both stdout modes:
the render suite was not run, the verdict was `VERIFICATION FAILED` and no
`NOT RUN` line was printed. Every full-credential case was already green.

### Roadmap hardware claims and ADR status lines name their evidence

`python tests/docs_contract.py` is the red check below. It parses every
checkbox entry of `docs/roadmap.md`, continuation lines included, and every
numbered entry of `docs/adr/README.md`. Each break was made on the real file
from a copy in a scratch directory, observed red with the message below,
then the copy was put back and the contract was green again. No broken
entry was kept. The contract proves that a claim carries a reference of the
right shape, not that the observation happened or that a receipt is enough.

| # | Break | Required red diagnostic |
| --- | --- | --- |
| D1 | Delete the `Status:` line of ADR 0018. | `0018-disposable-discards-on-stop.md has 0 Status lines, not one` |
| D2 | `srv-01` entry: `(Nitro-verified: operator-observed, unpublished)` becomes `(Nitro-verified)`; every other entry keeps its qualification. | `roadmap line N: checked hardware claim names neither an evidence: receipt nor 'operator-observed, unpublished'`, N being the `srv-01` line |
| D3 | Guest Workspace Shell entry of milestone 1: delete its continuation line `unpublished)`, so only `operator-observed,` is left. | The same message for that entry's first line: the qualification is read across the line break |
| D4 | The `evidence:` target of the `guest-arch-dev-vfio.yml` idempotence entry becomes a receipt name that does not exist. | `evidence target '...-2026-08-30.md' is not an existing file` |
| D5 | The same target becomes `../../../../../../../../etc/passwd`. | `evidence target ... escapes the repository` |
| D6 | The same target becomes `/etc/passwd`. | `evidence target '/etc/passwd' is not a relative path inside the repository` |
| D7 | The same target becomes `hyperlab-shell.md`, a guide that describes a physical acceptance. | `evidence target 'hyperlab-shell.md' is not an acceptance receipt in docs/` |
| D8 | The same target becomes `../tests/docs_contract.py`, a software contract. | The same `is not an acceptance receipt in docs/` message |
| D9 | The ADR index entry of 0017 loses its leading `accepted:`. | `ADR index entry of 0017-shell-machine-creation.md does not open with its status 'accepted'` |
| D10 | ADR 0022: `Status: proposed.` becomes `Status: decided.` | `0022-network-trust-and-gpu-policy.md: unrecognized status line 'Status: decided. ...'` |
| D11 | ADR 0017: add `Status: accepted.` below `## Context`. | `0017-shell-machine-creation.md has 2 Status lines, not one` |
| D12 | `- [x] physical Quickshell per-screen panel creation` becomes `- [X] ...`. | `roadmap line N: unknown checkbox mark [X]` |
| D13 | ADR 0018: insert a paragraph between the title and the `Status:` line. | `0018-disposable-discards-on-stop.md: the Status line is not right below the title` |

D4 to D8 break the one entry that has a receipt. That entry also says
`operator-observed, unpublished` for its later run, and it still fails: a
bad `evidence:` target is refused whatever else the entry says. Restore:
`git checkout -- docs/roadmap.md docs/adr/`.

Blank lines keep a checkbox's context for a later indented paragraph. The
paragraph regression in `tests/docs_contract.py` covers empty and space-only
blank lines, further continuation paragraphs, and boundaries formed by an
unindented paragraph, a heading or an ordinary list item. A later checked
observation keeps its own qualification; it cannot qualify the earlier one.
The regression initially failed with `unqualified second-paragraph hardware
claim was accepted`.

| # | Break | Required red diagnostic |
| --- | --- | --- |
| D14 | Move the Guest Workspace Shell entry's existing Nitro observation to a second indented paragraph, then remove only its `operator-observed, unpublished` qualification. All other observations stay qualified. | `roadmap line 181: checked hardware claim names neither an evidence: receipt nor 'operator-observed, unpublished'` |
| D15 | In `checkbox_entries`, reset the active indentation at a blank line, restoring the old paragraph boundary behavior. | `unqualified second-paragraph hardware claim was accepted` |

For D14, the existing observation with its qualification in the second
paragraph was green before removing the qualification. D14 and D15 then
turned the full documentation contract red with the diagnostics above;
restoring each file from its saved copy, checking identical bytes, and
rerunning the contract was green. Neither mutation stayed green. These
formatting checks add no observation or hardware evidence.

A gate is listed once. To compare tasks, the documentation contract drops
recognized evidence annotations, collapses whitespace and folds case. It
counts unordered and ordered task markers and skips fenced examples. The
fixtures refuse repeated gate text and require evidence for each new V1
hardware gate. The release rehearsal seals both synthetic 19-gate campaigns.
Separate fixtures check the runbook decision table and the roadmap's
qualification checkbox. Each break below was observed red after saving a
copy of the file. The predicted check passed after restoring that file
byte-for-byte.

| # | Break | Required red diagnostic |
| --- | --- | --- |
| D16 | Insert a second `- [ ] external visual state accepted on Nitro and Predator` just before `### 12. Security plane`. | `roadmap line 915: duplicate roadmap entry of line 823` (the original milestone 11 entry) |
| D17 | Append the Interactive Map software verification entry again before `### Later`, joined on one line. | `duplicate roadmap entry` pointing to the original Map software gate |
| D18 | In `check_roadmap_unique_entries`, replace `key not in first` with `True`. | `duplicate entry fixture verbatim was accepted` |
| D19 | In `entry_key`, drop `.casefold()`. | `duplicate entry fixture case was accepted` |
| D20 | Repeat D16 with `[x]` and append `(operator-observed, unpublished)` to the copy. | Evidence validation accepts the form, then uniqueness points to the original at line 823. |
| D21 | Repeat D16 with `[x]` and append `; evidence: [receipt](nitro-arch-dev-vfio-acceptance-2026-08-31.md)`. | Evidence validation accepts the form, then uniqueness points to the original at line 823. |
| D22 | Repeat D16 with the `* [ ]` marker. | The duplicate points to the original at line 823. |
| D23 | Place the D16 copy inside a tilde-fenced example, then remove both fence markers. | With the fence removed, the task is counted and the duplicate points to line 823. |
| D24 | In turn, tick Migration, Guardian wallpapers, Host desktop and lock, and Interactive Map hardware acceptance without evidence. | Each tick fails with `checked hardware claim names neither an evidence: receipt nor 'operator-observed, unpublished'`. |
| D25 | In the runbook decision table, replace the outcome for sealed campaigns with a section pending with `Qualified`. | `V1 qualification with Sealed, Any section pending, Any state, Any state must be Pending` |
| D26 | Remove the Interactive Map link from the runbook's qualification review. | `V1 qualification must reference each roadmap section and both preserved milestones once` |
| D27 | In `roadmap_prose`, recognize opening fences only at depths up to three spaces. | A nested fenced copy is treated as a task and the duplicate check points to the original. |
| D28 | In `checkbox_entries`, allow uppercase `X` again. | `expected 'roadmap line 1: unknown checkbox mark [X]', but the roadmap was accepted` |
| D29 | In `roadmap_prose`, skip fenced lines even after the list item ends. | The nested fence fixture fails to report `roadmap line 3: checked hardware claim`. |
| D30 | In `roadmap_prose`, remove the end-of-file check for an open fence. | `expected 'roadmap line 1: unclosed code fence', but the roadmap was accepted` |
| D31 | Remove the installation and accessibility heading from the roadmap. | `expected one heading for V1 installation and accessibility gates, found 0` |
| D32 | Remove the installation and accessibility link from runbook section 9. | `V1 qualification must reference each roadmap section and both preserved milestones once` |
| D33 | Tick only the V1 qualification review checkbox in the roadmap. | `checked V1 qualification review: v3 campaign acceptance is pending` |
| D34 | Remove the campaign-completion check from `check_v1_qualification_roadmap`. | The review-only fixture reports the unexpected refusal for a pending section instead of the pending campaign. |
| D35 | Bypass the pending gate check for each V1 section in turn. | That section's fixture reports `checked V1 qualification was accepted`. |
| D36 | In the qualification roadmap check, return successfully when there is no receipt link. | `no receipt: checked V1 qualification was accepted` |
| D37 | Accept every receipt link without validating the target in `receipt_targets`. | The missing-target fixture expects the path refusal and reports the unexpected unreadable-record refusal. |
| D38 | Match only lowercase `on` in `HARDWARE_CLAIM`. | `Nitro Hardware Acceptance: accepted a checked gate without evidence` |
| D39 | Include fenced headings in `v1_roadmap_sections`. | `expected one heading for V1 installation and accessibility gates, found 2` in the fixture. |
| D40 | In turn, tick Nitro Hardware Acceptance and Predator Hardware Acceptance in the roadmap without evidence. | Each tick fails with `checked hardware claim names neither an evidence: receipt nor 'operator-observed, unpublished'`. |
| D41 | In `roadmap_prose`, let any indentation open a fence inside a list item. | The fixture reports that it accepted a roadmap that must refuse the hardware claim on line 5. |
| D42 | Allow a closing fence more than three spaces past the content column. | The valid nested example ends early and the fixture reports a checked hardware claim on line 5. |
| D43 | Use all the spaces after a list marker as its padding when the marker has five spaces. | The valid fence after the indented code is lost and the fixture reports a checked hardware claim on line 4. |
| D44 | Bypass the pending gate check for the Nitro seal in `check_v1_qualification_roadmap`. | `Sfere seal accepted on Nitro: checked V1 qualification was accepted` |
| D45 | In a complete qualification fixture, untick the Nitro seal or remove its gate. | `pending preserved gate: Sfere seal accepted on Nitro` or `expected one preserved gate Sfere seal accepted on Nitro, found 0` |
| D46 | Set the runbook outcome to `Qualified` with a preserved gate pending. | `V1 qualification with Sealed, Complete, Any gate pending, Any state must be Pending` |
| D47 | Set the runbook outcome to `Qualified` with the qualification record pending. | `V1 qualification with Sealed, Complete, Complete, Pending must be Pending` |
| D48 | Remove the runbook link to the preserved gates in milestone 11. | `V1 qualification must reference each roadmap section and both preserved milestones once` |
| D49 | Link the historical Nitro receipt. Separately, break the valid fixture by removing the Predator digest, using identical digests, supplying an invalid commit, dropping or duplicating the preserved evidence index entry, repeating the evidence link, using a symlink, or making the record invalid UTF-8. | The qualification check respectively refuses the record title, required digest fields, repeated digest, commit format, evidence index, link count, redirected receipt, or unreadable record. |
| D50 | Delete, move outside its section, or duplicate the Nontechnical-User Acceptance gate with different descriptive text. | The gate check reports the missing label, the required installation section, or two occurrences of the label. |
| D51 | Check only Nontechnical-User Acceptance, first without evidence and then with only the unpublished marker. | `checked Nontechnical-User Acceptance needs an observation receipt`. A linked observation receipt passes. |
| D52 | Remove a named visual retirement, break the direct link to the sys-usb gate, or check that gate in the handoff comparison. | The comparison with the approved visual directions detects the missing name or link, or finds the sys-usb gate checked. |

An earlier D17 attempt appended the unpublished annotation and stayed green.
D20 repeats that case against the evidence-independent comparison and goes
red. With both fences present, the D23 example passes in the paired fixture.

### Rollback keeps a replacement spec with identical bytes

`tests/c10_machine_create_plan_contract.py` runs the real staged creation
through the bridge and CLI. The `copy-spec` fault runs after the real
`os.link` publication, before the injected directory-fsync failure. It
allocates the replacement while the original still exists and records
both files independently with `lstat`, exact bytes and SHA-256. The case
requires different device/inode identities, identical bytes and digests,
removal of this creation's record under the registry lock, preservation of
the replacement's identity and original bytes, `cleanup incomplete`, no
operation launch and unchanged unrelated state. The ordinary fsync failure
still removes the record and unmodified spec; the different-bytes spec
replacement and identical-bytes record replacement cases remain covered.

Break only `_remove_staged_spec` in a disposable copy: compare the digest
component instead of the full device/inode/digest tuple. Run the contract
through its normal main entrypoint. From the repository root, these
commands copy only fixture inputs and code, back up the production file,
apply that single mutation, require the specific preservation failure,
restore from the backup and run the same entrypoint green:

```bash
HL_SPEC_TEST_ROOT=$(mktemp -d) || exit 1
python - "$HL_SPEC_TEST_ROOT/repo" "$HL_SPEC_TEST_ROOT/machine.py.intact" <<'PY' || exit 1
import os
import shutil
import subprocess
import sys
from pathlib import Path

source = Path.cwd()
fixture, backup = (Path(value).resolve() for value in sys.argv[1:])
fixture.mkdir()
for relative in ("tests", "tools", "images", "templates"):
    shutil.copytree(source / relative, fixture / relative,
                    ignore=shutil.ignore_patterns("__pycache__", ".ruff_cache"))
bridge = Path("roles/host_desktop_common/files/privatestack-machine-actions.py")
(fixture / bridge).parent.mkdir(parents=True)
shutil.copy2(source / bridge, fixture / bridge)
target = fixture / "tools/hyperlabctl/hyperlabctl/commands/machine.py"
backup.parent.mkdir(parents=True, exist_ok=True)
shutil.copy2(target, backup)
old = "if _identify(\n            path\n        ) != staged:"
new = "if _identify(\n            path\n        )[2] != staged[2]:"
intact = target.read_text()
assert intact.count(old) == 1
command = [sys.executable, "tests/c10_machine_create_plan_contract.py"]
env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
try:
    target.write_text(intact.replace(old, new))
    red = subprocess.run(command, cwd=fixture, env=env, text=True,
                         capture_output=True, check=False)
    print(f"Digest-only mutation exit: {red.returncode}", flush=True)
    print(red.stdout + red.stderr, flush=True)
    assert red.returncode != 0
    assert "['fsync', 'copy-spec']: the same-bytes replacement spec was removed" in red.stderr
finally:
    shutil.copy2(backup, target)
assert target.read_bytes() == (source / target.relative_to(fixture)).read_bytes()
green = subprocess.run(command, cwd=fixture, env=env, text=True,
                       capture_output=True, check=False)
print(f"Restored full identity exit: {green.returncode}", flush=True)
print(green.stdout + green.stderr, flush=True)
assert green.returncode == 0
PY
rm -r -- "$HL_SPEC_TEST_ROOT" || exit 1
```

Observed red: exit 1, after the fixture's different-inode and equal-byte
and digest assertions passed:
`AssertionError: ['fsync', 'copy-spec']: the same-bytes replacement spec was removed: refused: hyperlabctl: Machine record directory durability is uncertain`.
Restored full tuple comparison: exit 0,
`C10 Machine create-plan and intent contract: OK`.
The working production source was never changed. These are temporary
software fixtures, with no fault injection into an installed registry.

### Guest-access refusal uses the actual Ansible conditions

`python tests/guest_access_close_contract.py` evaluates the real named tasks'
`failed_when` with Ansible's `Templar.evaluate_conditional`, using independent
registered-result fixtures. Only playbook source is trusted as a template;
fixture results remain data. The twenty rows cover guest-exec (including mixed
case and disabled text only in stdout), sudo and the pinned host key. A valid
control must return the expected boolean; missing, truncated or null key data
must instead raise an explicit Ansible error. An evaluation error on a valid
control is a failure, not a refusal control passing.

That discovered contract also runs the six mutations below on temporary copies
of the actual YAML inputs. Clean controls pass before and after each break;
the temporary input is restored from its saved bytes, and the production bytes
must remain identical. `python tests/contract_mutations.py
GuestAccessConditionMutationTests` replays them individually with the same
evaluator. Append the method name below to select one test.

| Test method | Break in temporary YAML | Observed red assertion |
| --- | --- | --- |
| `test_guest_exec_or_changed_to_and` | Replace the guest-exec `or` with `and`. | `guest-exec / successful execution with disabled stderr: expected refusal, got success` and `guest-exec / unavailable agent: expected refusal, got success` |
| `test_guest_exec_constant_false` | Set the guest-exec condition to YAML `false`. | `guest-exec / successful execution: expected refusal, got success` and the unavailable-agent row |
| `test_guest_exec_omits_stderr` | Keep only the guest-exec rc comparison. | `guest-exec / unavailable agent: expected refusal, got success` |
| `test_guest_exec_constant_true` | Set the guest-exec condition to YAML `true`. | `guest-exec / disabled stderr: expected success, got refusal` (also the mixed-case row) |
| `test_sudo_comparison_reversed` | Reverse the sudo rc equality. | `sudo / passwordless success: expected refusal, got success` and `sudo / password required: expected success, got refusal` |
| `test_pinned_lookup_rc_omitted` | Remove the pinned-key lookup rc term. | `pinned key / failed lookup with matching output: expected refusal, got success` |

The or-to-and regression was first observed red against the old contract:
`AssertionError not raised`. The old substring oracle accepted that weakened
input. After replacing only the condition oracles, every listed mutation was
also made in a separate temporary checkout and checked by
`python tests/guest_access_close_contract.py`: exit 1 at the rows above, then
`Guest access close contract: OK` after restoring the saved copy. No mutation
stayed green. Both false success and false refusal are tested.

A further manual break kept only the pinned-key rc comparison. It was red
for `pinned key / mismatched key: expected refusal, got success` and for
`pinned key / missing host-key stdout: expected Ansible rejection, got False`
(also the truncated, null and malformed key-result rows). Restoring the saved
YAML made the contract green. A boolean success cannot replace rejection of
unusable key data.

The same mutation class refuses missing or duplicated named tasks, missing
guards or registers, empty or malformed guards, expression evaluation errors,
missing or unreadable input files, symlinks and duplicate YAML guard keys.
Manual breaks were also observed red for each of these kinds of input, then
restored green. The diagnostics were respectively `expected exactly one named
task, got 0` or `got 2`, `missing failed_when`, `registered result changed`,
`malformed failed_when`, `Ansible rejected a valid control`, `condition input
rejected`, `readable regular file`, `must not be redirected` and `duplicate
YAML key 'failed_when'`.

The existing policy and order checks remain. Separate temporary-copy breaks
of the password-bearing-account guard, visudo validation and become after
NOPASSWD removal were observed red at `NOPASSWD is removed even when the
account has no password`, `the password rule is not validated before NOPASSWD
goes` and `a task after the NOPASSWD removal still needs passwordless become`;
each restored control was green. Preserve literal multiline configuration
strings when serializing these manual fixtures: changing their YAML quoting
can trip an older configuration text check before the intended order check.
This condition proof does not retire other source-text checks, observe live
access or close the disposable Machine's later boots.

## Selected Machine private diagnostics

These mutations execute the real bridge/collector boundary or the real QML
pane, state and production transport handlers with inert process I/O. They
never collect host logs or contact a Machine. The script copies the target
into a disposable fixture, backs it up before breaking it, runs the named
behavioral check red, restores the copy, and runs the same check green. Run
from the repository root; Qt 6 qmlscene is required. No Git restoration is
used and production files are never mutated.
The operation fixture also carries the real runner and provisioner so its
restored run exercises the full provisioning chain.

Expected failures:

| Mutation | Predicted behavioral failure |
| --- | --- |
| `execution-recheck` | `execution recheck allowed a stale capability for external` (and changed identities) |
| `foreign-request` | `foreign diagnostics id was accepted` in the pane/state selection scenario |
| `archive-validation` | `invalid collector result succeeded` for missing, symlink and public archives |
| `partial-count` | `partial collection was hidden` and the unreachable-guest assertion |
| `duplicate-request` | `production diagnostics duplicate guard allowed another launch` |
| `timeout-settlement` | `production timeout left diagnostics permanently busy` |
| `output-redirection` | `redirected output directory reached the collector` |
| `lifecycle-subprocess` | `managed dispatch spawned a child` before any external command runs |
| `collector-reaping` | `collector timeout/interruption did not terminate and reap its process group` |
| `collector-interruption` | `collector interruption handler was not installed` |
| `collector-kill-escalation` | timeout process-group sequence lacks SIGKILL before the final communicate |
| `collector-handler-restore` | `collector did not restore the previous signal handlers` |
| `archive-replay` | `successful JSON reused an archive from before the launch` |
| `module-subprocess`, `main-subprocess`, `class-subprocess` | AST spawners include `<module>` or `launch` outside `collect_diagnostics` |
| `capability-extra-probe` | `diagnostics capability CLI probe cost changed` |
| `startup-settlement` | `failed-to-start diagnostics did not settle at the short bound` |
| `collector-scope` | CLI `guest_manifest_scope`, `guest_archive_scope`, `host_manifest_scope` and `host_archive_scope` |

Exact mutations and checks (every restored run must exit zero):

```bash
python - <<'PY'
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path.cwd()
bridge = Path('roles/host_desktop_common/files/privatestack-machine-actions.py')
qml = Path('roles/host_desktop_common/files/quickshell/hyperlab')
collector = Path('tools/hyperlabctl/hyperlabctl/commands/diagnostics.py')
archive_start = '    fd = os.open(expected, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)\n'
bridge_text = (root / bridge).read_text()
archive_block = bridge_text[bridge_text.index(archive_start):bridge_text.index('    return {"phase": "diagnostics"')]
cases = [
    ('execution-recheck', bridge,
     '    action_id = diagnostics_action(name, machine, spec_row)\n',
     '    action_id = "machine.diagnostics"\n', 'bridge'),
    ('foreign-request', qml / 'ShellState.qml',
     'request === null || request.id !== requestId || request.machine !== machine',
     'request === null || request.machine !== machine', 'pane'),
    ('archive-validation', bridge, archive_block, '', 'bridge'),
    ('partial-count', bridge,
     '"unavailable": len(payload["missing"])', '"unavailable": 0', 'bridge'),
    ('duplicate-request', qml / 'MachineActions.qml',
     'machineActions.diagnosticsBusy || !/^[a-z0-9]', 'false || !/^[a-z0-9]', 'transport'),
    ('timeout-settlement', qml / 'MachineActions.qml',
     '                    machineActions.finishDiagnostics(collectionRunner, -1, 1);',
     '                    return;', 'transport'),
    ('output-redirection', bridge,
     '        if not stat.S_ISDIR(info.st_mode):',
     '        if False:', 'bridge'),
    ('lifecycle-subprocess', bridge,
     '        privileged(action_id, name)\n',
     '        subprocess.Popen(argv)\n        privileged(action_id, name)\n', 'operation'),
    ('collector-reaping', bridge, '            if not completed:', '            if False:', 'bridge'),
    ('collector-interruption', bridge,
     'handlers = {sig: signal.signal(sig, interrupted)',
     'handlers = {sig: signal.getsignal(sig)', 'bridge'),
    ('collector-kill-escalation', bridge,
     'os.killpg(process.pid, signal.SIGKILL)', 'os.killpg(process.pid, signal.SIGTERM)', 'bridge'),
    ('collector-handler-restore', bridge,
     '                signal.signal(sig, handler)', '                pass', 'bridge'),
    ('archive-replay', bridge, ' or expected.name in previous', '', 'bridge'),
    # Guard module and main calls so importing a broken fixture cannot spawn.
    ('module-subprocess', bridge, 'if __name__ == "__main__":',
     'if False:\n    subprocess.Popen(["true"])\n\nif __name__ == "__main__":', 'operation'),
    ('main-subprocess', bridge, 'if __name__ == "__main__":',
     'if __name__ == "__main__":\n    subprocess.Popen(["true"])', 'operation'),
    ('class-subprocess', bridge, 'if __name__ == "__main__":',
     'class FixtureSpawn:\n    def launch(self):\n        subprocess.Popen(["true"])\n\n'
     'if __name__ == "__main__":', 'operation'),
    ('capability-extra-probe', bridge, '        payload = cli_json("machine", "inventory")',
     '        cli_json("machine", "inventory")\n        payload = cli_json("machine", "inventory")', 'bridge'),
    ('startup-settlement', qml / 'MachineActions.qml',
     'if (machineActions.diagnosticsRunner !== collectionRunner',
     'if (true || machineActions.diagnosticsRunner !== collectionRunner', 'transport'),
    ('collector-scope', collector, '"host-and-guest" if with_guest else "host-only"',
     '"host-only" if with_guest else "host-and-guest"', 'cli'),
]
with tempfile.TemporaryDirectory(prefix='hyperlab-diagnostics-mutations-') as temporary:
    fixture = Path(temporary)
    shutil.copytree(root / qml, fixture / qml)
    shutil.copytree(root / 'tools/hyperlabctl/hyperlabctl', fixture / 'tools/hyperlabctl/hyperlabctl',
                    ignore=shutil.ignore_patterns('__pycache__'))
    (fixture / bridge).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(root / bridge, fixture / bridge)
    for name in ('privatestack-operation.py', 'privatestack-machine-provision.py'):
        shutil.copy2(root / bridge.parent / name, fixture / bridge.parent / name)
    for name, relative, old, new, check in cases:
        target = fixture / relative
        backup = fixture / (name + '.backup')
        shutil.copy2(target, backup)
        original = target.read_text()
        assert original.count(old) == 1, (name, 'mutation anchor is not unique')
        if check == 'operation':
            code = ('import host_operation_integration_contract as t; '
                    f't.FILES = __import__("pathlib").Path({str((fixture / bridge).parent)!r}); '
                    't.main()')
        elif check == 'bridge':
            code = ('import host_machine_actions_bridge_contract as t; '
                    f't.BRIDGE = __import__("pathlib").Path({str(fixture / bridge)!r}); '
                    'raise SystemExit(t.main())')
        elif check == 'cli':
            code = 'import harness, test_diagnostics; harness.main([test_diagnostics])'
        else:
            code = ('import host_quickshell_runtime_contract as r; '
                    f'r.QML = __import__("pathlib").Path({str(fixture / qml)!r}); ')
            if check == 'transport':
                code += 'import host_operation_qml_contract as t; t.main()'
            else:
                code += ('p = r.stage(); '
                         's, m = r.scenario_source(1920, 1080, r.machines(6), r.MACHINE_DIAGNOSTICS); '
                         'r.run("/usr/lib/qt6/bin/qmlscene", p, "machine-diagnostics", s, m); '
                         '__import__("shutil").rmtree(p)')
        env = {**os.environ, 'PYTHONPATH': str(root / 'tests'), 'HYPERLAB_REQUIRE_QML_RUNTIME': '1'}
        if check == 'cli':
            env['PYTHONPATH'] = os.pathsep.join((str(fixture / 'tools/hyperlabctl'),
                                               str(root / 'tools/hyperlabctl/tests')))
        try:
            target.write_text(original.replace(old, new))
            red = subprocess.run([sys.executable, '-c', code], env=env, check=False)
            print(name, 'mutated exit', red.returncode, flush=True)
            assert red.returncode != 0, (name, 'mutation stayed green')
        finally:
            shutil.copy2(backup, target)
        green = subprocess.run([sys.executable, '-c', code], env=env, check=False)
        print(name, 'restored exit', green.returncode, flush=True)
        assert green.returncode == 0, (name, 'restoration failed')
PY
```

The malformed/foreign JSON, zero-exit-without-result and interruption cases
are also executed by the normally discovered bridge and production transport
contracts. The archive-validation mutation specifically proves that exit
zero and a plausible manifest cannot substitute for a real private archive.
The replay case returns the same zero-exit JSON and leaves the older archive
untouched. Cleanup cases invoke installed signal handlers without delivering
real signals and assert TERM, bounded communicate, KILL escalation and final
reaping, as well as restoration of previous handlers. Spawn mutations are
inert when imported; the AST scans the entire module and attributes every
call to its innermost enclosing function, including class methods. The CLI
scope case imports a disposable copy of the collector and checks returned
and archived manifests without relying on bridge coverage.
Fixtures prove no installed-shell or Nitro/Predator observation.

## Host emergency key remains unbound

`tests/host_key_sheet_contract.py` renders the production Lua with independent
fixture inputs and executes it with real Lua and inert recording dispatchers.
It rejects panic engagement on every chord before checking sheet parity.
Every bound command is split into simple commands, shell payloads are split
again, and the words after `hyperlabctl` are read by the real hyperlabctl
parser, so global options and shell quoting cannot hide `panic engage`. The
contract first checks that matcher on fixed spellings it must and must not
flag.
Ordinary lock, key sheet and clipboard bindings are positive controls. The
real offscreen launcher must retain those rows, offer no emergency row and
run nothing when a key row is activated.

Run the following from the repository root. All mutations happen in temporary
copies; each original is copied before breaking it and restored from that copy.
Every red run must exit nonzero with the named reason, and every restored run
must pass, including the real QML runtime. No registered command runs.

```bash
python - <<'PY'
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile

root = Path.cwd()
template = Path('roles/host_desktop_hyprland/templates/hyprland.lua.j2')
sheet = Path('roles/host_desktop_common/files/quickshell/hyperlab/HostKeys.qml')
contract = Path('tests/host_key_sheet_contract.py')
old_bind = '''hl.bind(
    main_mod .. " + SHIFT + Escape",
    hl.dsp.exec_cmd(
        "/usr/local/bin/hyperlabctl panic engage"
    )
)
'''
old_row = ('            { "keys": "SUPER+SHIFT+Escape", "does": "Emergency stop: '
           'cut every running Machine\'s network, then pause it; Restore is in the shell" },\n')
lock_bind = '''hl.bind(
    main_mod .. " + Escape",
    hl.dsp.exec_cmd(
        "/usr/local/bin/privatestack-lock"
    )
)
'''
keys_bind = '''hl.bind(
    main_mod .. " + F1",
    hl.dsp.exec_cmd(
        "/usr/bin/qs -c hyperlab ipc call launcher keys"
    )
)
'''
mutations = [
    ('old emergency bind', template, lambda s: s + '\n' + old_bind,
     'production Lua binds panic engage in global: SUPER + SHIFT + Escape'),
    ('different chord', template,
     lambda s: s + '\n' + old_bind.replace('SHIFT + Escape', 'SHIFT + F12'),
     'production Lua binds panic engage in global: SUPER + SHIFT + F12'),
    *[(name, template,
       lambda s, command=command: s + '\n' + old_bind.replace(
           'SHIFT + Escape', 'SHIFT + F12').replace(
               '"/usr/local/bin/hyperlabctl panic engage"', json.dumps(command)),
       'production Lua binds panic engage in global: SUPER + SHIFT + F12')
      for name, command in (
          ('JSON global option', '/usr/local/bin/hyperlabctl --json panic engage'),
          ('no-color global option', '/usr/local/bin/hyperlabctl --no-color panic engage'),
          ('repo global operand', '/usr/local/bin/hyperlabctl --repo fixture panic engage'),
          ('repo global assignment', '/usr/local/bin/hyperlabctl --repo=fixture panic engage'),
          ('interleaved globals',
           '/usr/local/bin/hyperlabctl panic --json --repo fixture engage --no-color'),
          ('sh payload', "sh -c '/usr/local/bin/hyperlabctl panic engage'"),
          ('bash payload', "/usr/bin/bash -c '/usr/local/bin/hyperlabctl --json panic engage'"),
          ('dash payload', "dash -c '/usr/local/bin/hyperlabctl --repo=fixture panic engage'"),
          ('nested shell payload',
           '''sh -c "bash -c '/usr/local/bin/hyperlabctl --no-color panic engage'"'''),
          ('shell command sequence', "sh -c '/usr/local/bin/hyperlabctl --json panic engage; :'"),
      )],
    ('matcher ignores shell payloads', contract,
     lambda s: s.replace('nested.extend(simple_commands(payload, depth + 1))', 'pass'),
     "the panic matcher missed \"sh -c 'true && hyperlabctl --json panic engage; :'\""),
    ('matcher skips global normalization', contract,
     lambda s: s.replace('parse_args(cli._normalize_global_options(list(arguments)))',
                         'parse_args(list(arguments))'),
     "the panic matcher missed 'hyperlabctl panic --no-color engage --repo=/srv/lab'"),
    ('matcher ignores shell operators', contract,
     lambda s: s.replace('if token and set(token) <= OPERATORS:', 'if False:'),
     "the panic matcher missed \"sh -c 'true && hyperlabctl --json panic engage; :'\""),
    ('orphan sheet row', sheet,
     lambda s: s.replace('        { "title": "Session and appearance", "keys": [\n',
                         '        { "title": "Session and appearance", "keys": [\n' + old_row),
     'the sheet promises SUPER+SHIFT+Escape, which is not bound'),
    ('missing lock', template, lambda s: s.replace(lock_bind, ''),
     'production Lua lost SUPER + Escape -> /usr/local/bin/privatestack-lock'),
    ('retargeted lock', template,
     lambda s: s.replace('"/usr/local/bin/privatestack-lock"', '"foot"'),
     'production Lua lost SUPER + Escape -> /usr/local/bin/privatestack-lock'),
    ('missing key sheet', template, lambda s: s.replace(keys_bind, ''),
     'production Lua lost SUPER + F1 -> /usr/bin/qs -c hyperlab ipc call launcher keys'),
    ('Lua syntax error', template, lambda s: s + '\nthis is invalid Lua !\n',
     'production Lua did not execute'),
]
with tempfile.TemporaryDirectory(prefix='hyperlab-key-mutations-') as directory:
    tree = Path(directory)
    for path in (template, Path('tests/host_key_sheet_contract.py'),
                 Path('tests/host_quickshell_runtime_contract.py'),
                 Path('themes/trust-model/rendered/hyperlab-palette-quickshell.json')):
        (tree / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / path, tree / path)
    shutil.copytree(root / sheet.parent, tree / sheet.parent)
    shutil.copytree(root / 'tools/hyperlabctl/hyperlabctl', tree / 'tools/hyperlabctl/hyperlabctl',
                    ignore=shutil.ignore_patterns('__pycache__'))
    backups = tree / 'backups'
    backups.mkdir()
    for path in (template, sheet, contract):
        shutil.copy2(tree / path, backups / path.name)
    for name, path, mutate, expected in mutations:
        target = tree / path
        backup = backups / path.name
        original = backup.read_bytes()
        try:
            broken = mutate(original.decode())
            assert broken.encode() != original, name
            target.write_text(broken)
            red = subprocess.run(
                [sys.executable, str(tree / 'tests/host_key_sheet_contract.py')],
                capture_output=True, text=True, check=False,
                env={**os.environ, 'HYPERLAB_REQUIRE_QML_RUNTIME': '1'},
            )
            assert red.returncode != 0 and expected in red.stdout + red.stderr, (name, red)
        finally:
            shutil.copy2(backup, target)
        green = subprocess.run(
            [sys.executable, str(tree / 'tests/host_key_sheet_contract.py')],
            capture_output=True, text=True, check=False,
            env={**os.environ, 'HYPERLAB_REQUIRE_QML_RUNTIME': '1'},
        )
        assert green.returncode == 0, (name, green)
        print(name + ': red observed; restored green')
PY
```

Observed: all twenty mutations fail with their named reason and return
green following restoration. Before the matcher read the real parser, the
`JSON global option` and `sh payload` mutations failed only on sheet parity,
without the panic diagnostic: the binding itself went unnoticed. With only the old row restored, the real offscreen
scenario also fails with `the real key sheet offered an emergency shortcut`
when run independently of the earlier parity check; the original row was
present for this test before removal. The complete host-key contract then
passes with `HYPERLAB_REQUIRE_QML_RUNTIME=1`.

To exercise the real QML rejection independently of the earlier parity check,
restore the old row only in the staged component, then copy it back and rerun.
Both runs load the same staged path, and copying the original back also
restores its timestamp, so Qt's QML disk cache can serve the broken
component's compiled form to the restored run. That run then fails with the
same emergency-row error although the file is correct. The disk cache stays
off for this snippet:

```bash
QML_DISABLE_DISK_CACHE=1 PYTHONPATH=tests HYPERLAB_REQUIRE_QML_RUNTIME=1 python - <<'PY'
import shutil

import host_key_sheet_contract as keys

runner = shutil.which('qmlscene', path='/usr/lib/qt6/bin') or shutil.which('qmlscene6')
assert runner, 'Qt 6 qmlscene is required'
directory = keys.runtime.stage()
try:
    target = directory / 'HostKeys.qml'
    backup = directory / 'HostKeys.original'
    shutil.copy2(target, backup)
    row = ('            { "keys": "SUPER+SHIFT+Escape", "does": "Emergency stop: '
           'cut every running Machine\'s network, then pause it; Restore is in the shell" },\n')
    original = target.read_text()
    broken = original.replace('        { "title": "Session and appearance", "keys": [\n',
                              '        { "title": "Session and appearance", "keys": [\n' + row)
    assert broken != original
    source, messages = keys.runtime.scenario_source(
        1920, 1080, keys.runtime.machines(4), keys.SCENARIO,
    )
    try:
        target.write_text(broken)
        try:
            keys.runtime.run(runner, directory, 'host-keys-old-row', source, messages)
        except SystemExit as error:
            assert 'the real key sheet offered an emergency shortcut' in str(error), error
            print(str(error))
        else:
            raise AssertionError('the real QML accepted the emergency row')
    finally:
        shutil.copy2(backup, target)
    keys.runtime.run(runner, directory, 'host-keys-restored', source, messages)
finally:
    shutil.rmtree(directory)
PY
```

Observed: the old row fails with the named QML error; the restored component
passes (`runtime scenario OK: host-keys-restored`).


## Guest fullscreen behavioral consolidation

`python tools/hyperlabctl/tests/run.py` discovers the single behavioral module
`tools/hyperlabctl/tests/test_vm_guest_fullscreen.py`. The repository contract
`python tests/hyperlabctl_contract.py` still runs that component suite and
propagates its failures. An injected failing fullscreen assertion was observed
to make the repository contract exit 1; restoring the test returned exit 0.

The shared fixture runs the actual embedded transaction in subprocesses with
real temporary receipts, journals and locks. Its compositor interprets the
actual dispatch selector/action, including an address selector for the identity
mutation. It does not implement transaction success or recovery. Delayed
application workers belong to the parent fixture. Context managers restore
patches, reap children and remove files even after an assertion raises.

Slow-start cases retain the 0.6 s and 1.2 s startup delays. The accumulated-stage
case advances a controlled clock; the held-lock case advances the same clock
on each poll and observes refusal within the 0.2 s budget plus one 0.05 s poll,
while its real holder remains alive until explicit release. The query-timeout
case observes the actual instances, active-window and clients subprocess
timeouts and requires at most 2.0 s for each. Both concurrent cases also delay
the second interpreter by 2.5 s; larger
fixture caps on the first transaction let the handshake decide ordering.
The 10 s subprocess watchdog bounds cleanup, not acceptable startup speed.
All source fault injection uses one helper that compiles the result and refuses
missing or ambiguous targets.

The following independent mutations run the complete fullscreen module through
the ordinary harness. Each must exit 1 with its intended assertion below, then
exit 0 after restoring the saved bytes. Nominal on/off/toggle, maximized modes
and no-dispatch controls run alongside the refusal cases.

| Mutation | Break in disposable copy | Expected red assertion |
| --- | --- | --- |
| `receipt_identity` | Accept another operation id in a terminal receipt. | `terminal_receipt_wrong_operation` |
| `terminal_redispatch` | Ignore the terminal receipt and execute the recorded id again. | `sequential_dispatches` |
| `address_only` | Select the reused address instead of the stable window id. | `address_reuse_before_dispatch_state` |
| `ack_as_completion` | Finalize success before obtaining post-dispatch proof. | `ack_without_proof_status` |
| `stale_launch_budget` | Reuse the timeout from before persisting dispatching. | `persistence_launch_budget_reduced` |
| `lost_rollback_journal` | Remove the journal when the rollback write raises. | `rollback_write_failure_barrier` |
| `injection_uniqueness` | Disable the source-anchor cardinality guard. | `fault_target_missing` (also `fault_target_ambiguous`) |
| `fixture_file_cleanup` | Stop closing the fixture cleanup stack. | `cleanup_files_removed` |
| `stale_version_import` | Add a guarded import from a removed version. | `fullscreen_no_version_import` |
| `cleanup_reaping` | Stop reaping the fixture's child processes. | `cleanup_child_reaped` |
| `patch_restoration` | Detach the patch cleanup stack before yielding. | `patch_restored__run_fullscreen_remote` |
| `duplicate_definition` | Append a second definition of an existing test. | `fullscreen_no_shadowed_tests` |
| `duplicate_family` | Add another discoverable fullscreen module. | `fullscreen_single_discovery_owner` |
| `shared_lock_deadline` | Use only the 3 s lock cap, ignoring the shared transaction deadline. | `normal_start_lock_shared_deadline` (also `slow_start_lock_shared_deadline`) |
| `default_query_cap` | Raise the per-command default cap from 2 s to 7 s. | `instances_query_timeout_cap` (also `activewindow_query_timeout_cap`) |
| `client_query_cap` | Raise the explicit clients-query cap from 0.5 s to 7 s. | `clients_query_timeout_cap` |
| `concurrent_startup_margin` | Restore the first fixture dispatch's 2 s cap while the second interpreter starts slowly. | `test_concurrent_replay_dispatches_once` and `test_synchronous_completion_orders_opposite_request`, both missing the lock-wait handshake |

From the repository root, run this command; it changes only disposable copies,
backs up each target before injection, and restores it before the green run:

```bash
python - <<'PY'
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile

ROOT = Path.cwd()
VM = Path('hyperlabctl/commands/vm.py')
TEST = Path('tests/test_vm_guest_fullscreen.py')
MUTATIONS = [
    ('receipt_identity', VM, [
        ('    if operation_id != expected_operation_id:\n', '    if False:\n'),
    ], 'terminal_receipt_wrong_operation'),
    ('terminal_redispatch', VM, [
        ('    terminal = load_receipt(operation_id, requested)\n', '    terminal = None\n'),
    ], 'sequential_dispatches'),
    ('address_only', VM, [
        ('f\'window = "stableid:{record["stable_id"]}" }})\'', 'f\'window = "address:{record["address"]}" }})\''),
    ], 'address_reuse_before_dispatch_state'),
    ('ack_as_completion', VM, [
        ('def settle_dispatched(record, *, emit_terminal):\n',
         'def settle_dispatched(record, *, emit_terminal):\n    finalize_success(record, 2 if record["desired"] else 0)\n'),
    ], 'ack_without_proof_status'),
    ('stale_launch_budget', VM, [
        ('    record = dict(record)\n    record["phase"] = "dispatching"\n',
         '    previous_timeout = remaining_timeout(DISPATCH_TIMEOUT_SECONDS)\n    record = dict(record)\n    record["phase"] = "dispatching"\n'),
        ('            timeout=dispatch_timeout,\n', '            timeout=previous_timeout,\n'),
    ], 'persistence_launch_budget_reduced'),
    ('lost_rollback_journal', VM, [
        ('except Exception:\n    if current_phase in ("dispatching", "dispatched"):\n        raise SystemExit(75) from None\n',
         'except Exception:\n    if current_phase in ("dispatching", "dispatched"):\n        remove_state(operation_path)\n        raise SystemExit(75) from None\n'),
    ], 'rollback_write_failure_barrier'),
    ('injection_uniqueness', TEST, [
        ('    if count != 1:\n', '    if False:\n'),
    ], 'fault_target_missing'),
    ('cleanup_reaping', TEST, [
        ('            for child in reversed(self.children):\n                _reap(child)\n',
         '            for child in reversed([]):\n                _reap(child)\n'),
    ], 'cleanup_child_reaped'),
    ('patch_restoration', TEST, [
        ('        yield\n\n\ndef _invoke', '        stack.pop_all()\n        yield\n\n\ndef _invoke'),
    ], 'patch_restored__run_fullscreen_remote'),
    ('duplicate_definition', TEST, [], 'fullscreen_no_shadowed_tests'),
    ('duplicate_family', TEST, [], 'fullscreen_single_discovery_owner'),
    ('fixture_file_cleanup', TEST, [
        ('        finally:\n            self.stack.close()\n',
         '        finally:\n            pass\n'),
    ], 'cleanup_files_removed'),
    ('stale_version_import', TEST, [], 'fullscreen_no_version_import'),
    ('shared_lock_deadline', VM, [
        ('lock_deadline = min(\n    transaction_deadline,\n    time.monotonic() + 3.0,\n)\n',
         'lock_deadline = time.monotonic() + 3.0\n'),
    ], 'normal_start_lock_shared_deadline'),
    ('default_query_cap', VM, [
        ('def command(argv, failure_code, timeout=2.0):\n',
         'def command(argv, failure_code, timeout=7.0):\n'),
    ], 'instances_query_timeout_cap'),
    ('client_query_cap', VM, [
        ('def mode_for_target(stable_id, timeout=0.5):\n',
         'def mode_for_target(stable_id, timeout=7.0):\n'),
    ], 'clients_query_timeout_cap'),
    ('concurrent_startup_margin', TEST, [
        ('DISPATCH_TIMEOUT_SECONDS = 60.0', 'DISPATCH_TIMEOUT_SECONDS = 2.0'),
    ], 'test_concurrent_replay_dispatches_once'),
]
RUN = 'import harness, test_vm_guest_fullscreen as tests; harness.main([tests])'

def run(directory):
    result = subprocess.run([sys.executable, '-c', RUN], cwd=directory, text=True, capture_output=True,
                            env={'PATH': '/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE': '1',
                                 'PYTHONPATH': str(directory / 'tests') + ':' + str(directory)}, check=False)
    log = result.stdout + result.stderr
    return result.returncode, log

results = []
for name, relative, changes, expected in MUTATIONS:
    with tempfile.TemporaryDirectory(prefix='fullscreen-mutation-') as temporary:
        directory = Path(temporary)
        shutil.copytree(ROOT / 'tools/hyperlabctl/hyperlabctl', directory / 'hyperlabctl',
                        ignore=shutil.ignore_patterns('__pycache__'))
        (directory / 'tests').mkdir()
        for filename in ('harness.py', 'test_vm_guest_fullscreen.py'):
            shutil.copy2(ROOT / 'tools/hyperlabctl/tests' / filename, directory / 'tests' / filename)
        target = directory / relative
        backup = directory / 'intact.py'
        shutil.copy2(target, backup)
        source = target.read_text()
        for old, new in changes:
            if source.count(old) != 1:
                raise AssertionError((name, 'mutation target not unique', source.count(old), old))
            source = source.replace(old, new, 1)
        extra = None
        if name == 'duplicate_definition':
            source += '\n\ndef test_dispatch_counter_counts_independent_calls() -> None:\n    equals("duplicate_control", 2, 2)\n'
        elif name == 'stale_version_import':
            source += '\nif False:\n    from test_vm_guest_fullscreen_v42 import Guest\n'
        elif name == 'duplicate_family':
            extra = directory / 'tests/test_vm_guest_fullscreen_extra.py'
            extra.write_text('"""Duplicate discovery control."""\n')
        compile(source, str(target), 'exec')
        target.write_text(source)
        red_rc, red_log = run(directory)
        if red_rc != 1 or 'FAIL ' + expected not in red_log:
            raise AssertionError((name, 'intended behavior not detected; see red log', red_rc))
        if name == 'concurrent_startup_margin':
            if ('FAIL test_synchronous_completion_orders_opposite_request' not in red_log
                    or red_log.count('AssertionError: fixture handshake not reached: lock-waiting') != 2):
                raise AssertionError((name, 'both slow-start ordering cases must fail at the handshake', red_log))
        print(name + ': RED ' + expected, flush=True)
        shutil.copy2(backup, target)
        if extra is not None:
            extra.unlink()
        green_rc, green_log = run(directory)
        if green_rc != 0:
            raise AssertionError((name, 'restore failed', green_rc, green_log))
        print(name + ': RESTORED ' + green_log.strip(), flush=True)
        results.append({'mutation': name, 'expected': expected, 'red_rc': red_rc,
                        'green_rc': green_rc, 'green': green_log.strip()})
print(json.dumps(results, indent=2))
PY
```

All seventeen mutations above were observed red at the named assertions. Each
restored module reported `passed 694, failed 0`. Both missing and ambiguous
injection targets were detected; the guarded stale import was refused by the
AST check without executing a missing module. The original 59 test functions
map to behavioral functions and named cases, with successful and no-dispatch
controls retained alongside all distinct refusal and recovery observations.
Before increasing the first transaction's fixture caps, both new 2.5 s
slow-start cases also failed at the missing lock-wait handshake. The lock-cap
mutation recorded about 3 s on the controlled clock; the query-cap mutations
passed 7.0 s to the actual subprocesses. Neither was caught by startup timing
or a cleanup watchdog. An initial command-default mutation stayed green with
a clients-only probe: the clients query passes an explicit 0.5 s cap and does
not use that default. Extending the probe to instances and active-window
queries caught the default mutation; independently changing the explicit
clients cap caught that separate path.


### Palette execution preserves JSON arguments and keeps displayed commands inert

`python tests/hyperlabctl_contract.py` executes the complete current Bash
palette in temporary subprocess fixtures. Only the fixed CLI and Python
assignments are adapted, each exactly once. Rofi and Foot are recording
stand-ins in a private PATH; Foot executes the palette's embedded Python
and prepared-command Bash payloads. The textual resolver points at a
different inert child from the JSON resolver. The expected child arguments
are chosen directly, including an empty argument, spaces, both quote
characters, semicolon, pipe, wildcard and literal substitution/backtick
text. Canaries can appear only under the temporary fixture directory.

The 14 controls cover ordinary success, an ordinary child returning 23,
the background panel, privileged display, cancellation and empty selection
at the action menu and all three target menus, and both resolver refusals.
Each checks the complete CLI/menu/terminal/child trace. Terminal completion
is a recorded handshake after executing and waiting for the payload. A
bounded pipe wait, a dedicated process group and temporary Linux child
subreaper adoption permit killing and reaping descendants on success,
assertion failure and timeout. These are software fixtures, not observations
of an installed desktop or confinement of a trusted session. The separate
Ansible-condition case is outside these fixtures; the wider textual-contract
debt remains open.

Observed with the command below (all old searched-for fragments remain,
including inert comments where the executing line changes):

| Temporary break | Behavioral assertion observed red |
|---|---|
| Ordinary `eval "$command"` instead of `run_argv` | `ordinary: textual destination executed` |
| `subprocess.call(" ".join(argv), shell=True)` | `ordinary: shell evaluation created a canary` |
| Panel `execvp` of Bash with a joined command | `panel: shell evaluation created a canary`, after terminal completion |
| Ordinary `subprocess.call(argv[:-1])` | `ordinary: exact JSON child receipt differs` (no canary needed) |
| Privileged branch falls through to JSON | `privileged display: privileged display executed the JSON destination` |
| Prepared display payload evaluates its positional command | `privileged display: textual destination executed` |
| Ordinary launch replaced with `:` | `ordinary: exact JSON child receipt differs` |
| Panel launch replaced with `:` | `panel: exact JSON child receipt differs` |

Every break was red for the stated assertion; restoring the temporary copy
passed all 14 cases after each break. The normal contract then printed
`palette argv behavior: OK`, `component suite: passed 1701, failed 0` and
`contract: passed 53, failed 0`, exit 0. Source assertions are secondary:
the command below invokes the same behavioral entrypoint directly, without
using their presence or absence as the failure oracle. No production bytes
are changed by the command. A surviving mutation raises an error.

```bash
python - <<'PY'
import importlib.util
from pathlib import Path
import shutil
import tempfile

spec = importlib.util.spec_from_file_location('palette_contract', 'tests/hyperlabctl_contract.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
original = Path('roles/host_desktop_sway/files/privatestack-hyperlab-palette.sh').read_text()
run = '    run_argv "hyperlab: ${id}" "${argv_json}"'
panel = '        open_panel "${argv_json}"'
privileged = '    if [[ ${privileged} == yes ]]; then'
display = next(line for line in original.splitlines() if 'privileged - review' in line)
mutations = {
    'ordinary textual eval': (run, '    eval "$command"\n    # ' + run.strip(),
                              'ordinary: textual destination executed'),
    'ordinary joined shell': ('rc = subprocess.call(argv)',
                              'rc = subprocess.call(" ".join(argv), shell=True)\n# subprocess.call(argv)',
                              'ordinary: shell evaluation created a canary'),
    'panel joined shell': ('os.execvp(argv[0], argv)',
                           'os.execvp("/bin/bash", ["bash", "-c", " ".join(argv)])\n# os.execvp(argv[0], argv)',
                           'panel: shell evaluation created a canary'),
    'ordinary dropped argument': ('rc = subprocess.call(argv)',
                                  'rc = subprocess.call(argv[:-1])\n# subprocess.call(argv)',
                                  'ordinary: exact JSON child receipt differs'),
    'privileged JSON fallthrough': (privileged, '    if [[ no == yes ]]; then',
                                    'privileged display: privileged display executed the JSON destination'),
    'evaluated prepared display': (display,
                                   display.replace('bash -lc "', 'bash -lc "eval \\"\\$1\\"; ', 1),
                                   'privileged display: textual destination executed'),
    'ordinary execution bypass': (run, '    : # ' + run.strip(),
                                   'ordinary: exact JSON child receipt differs'),
    'panel execution bypass': (panel, '        : # ' + panel.strip(),
                                'panel: exact JSON child receipt differs'),
}
with tempfile.TemporaryDirectory(prefix='hyperlab-palette-mutations-') as directory:
    root = Path(directory)
    backup = root / 'palette.clean'
    backup.write_text(original)
    script = root / 'palette.sh'
    for name, (old, new, expected) in mutations.items():
        assert original.count(old) == 1, (name, original.count(old))
        shutil.copyfile(backup, script)
        script.write_text(script.read_text().replace(old, new, 1))
        assert 'subprocess.call(argv)' in script.read_text()
        assert '--json "${resolve_args[@]}"' in script.read_text()
        assert 'eval "$1"' not in script.read_text()
        try:
            module.palette_argv_behavior(script.read_text())
        except AssertionError as exc:
            message = str(exc)
            assert message.startswith(expected), (name, message)
            print('%s: RED: %s' % (name, message.split(': [')[0]), flush=True)
        else:
            raise AssertionError('%s stayed GREEN' % name)
        finally:
            shutil.copyfile(backup, script)
        module.palette_argv_behavior(script.read_text())
        print('%s: restored GREEN (14 cases)' % name, flush=True)
PY
```

### ESP semantic refusals use the deliberate error protocol

`python tests/vfio_boot_esp_mode_contract.py` now requires each existing
semantic refusal to return exactly 2, write exactly empty stdout, and start
stderr with `esp_file_mode: ` followed by a nonblank explanation. A Python
traceback also fails, even after a valid prefix. Each failure identifies the
input case and includes the actual return code, stdout and stderr from the
CLI subprocess. Positive mode cases and structural role checks are retained.
The earlier ESP entries above preserve their historical diagnostic wording;
the messages below describe the strengthened assertions.

Observed with disposable source copies containing the real tool, unchanged
contract entrypoint and role task/default files. Each tool file was backed
up before mutation, restored from that copy after the red run, then checked
again. Every red below is contract exit 1 at `refused()`, and every restoration
is exit 0 with `vfio_boot ESP mode contract: OK` and empty stderr. Production
tool and role files are unchanged. These synthetic CLI runs do not execute
the Ansible tasks or prove convergence of installed boot files.

- Break: remove `require(value is not None, ...)` from `mask()`.
  Before strengthening the helper, this mutation was green: the traceback
  satisfied its loose nonzero-status check. With the new helper, red:
  `the tool did not refuse a vfat mount without fmask: rc=1 stdout=''`,
  ending in `with exit 2`, with actual stderr containing
  `Traceback (most recent call last):` and
  `TypeError: expected string or bytes-like object, got 'NoneType'`.
  This is the first missing-mask case reached; execution stops before the
  missing-dmask case. Restored: green.
- Break: change the `ModeError` handler's return from 2 to 1, preserving
  its diagnostic. Red: `the tool did not refuse fmask=0000, which lets
  everyone write a boot entry: rc=1 stdout=''`, ending in `with exit 2`.
  Actual stderr is `esp_file_mode: files there would read 0777: a user
  other than root could write them` followed by a newline. Restored: green.
- Break: remove `esp_file_mode: ` from the `ModeError` diagnostic,
  preserving exit 2. Red: `the tool broke the refusal diagnostic protocol
  for fmask=0000, which lets everyone write a boot entry: rc=2 stdout=''`.
  Actual stderr is `files there would read 0777: a user other than root
  could write them` followed by a newline. Restored: green.
- Break: print `unexpected output` to stdout in the `ModeError` path,
  preserving exit 2 and the original diagnostic. Red: `the tool wrote to
  stdout while refusing fmask=0000, which lets everyone write a boot
  entry: rc=2 stdout='unexpected output\n'`, with the prefixed diagnostic
  still present in actual stderr. Restored: green.
- Break: replace the `ModeError` explanation with whitespace, preserving
  the prefix and exit 2. Red: `the tool broke the refusal diagnostic
  protocol for fmask=0000, which lets everyone write a boot entry: rc=2
  stdout='' stderr='esp_file_mode:   \n'`. Restored: green.
- Break: append `Traceback (most recent call last):` and a newline to the
  `ModeError` stderr, preserving exit 2, empty stdout and the original
  prefixed explanation. Red: `the tool emitted a traceback while refusing
  fmask=0000, which lets everyone write a boot entry: rc=2 stdout=''`, with
  both the diagnostic and traceback header in actual stderr. Restored: green.

### Native Networks stays gated, read-only and observational

The deployment contract executes the role's actual boolean assertion and copy
content against a disposable destination, parsing the generated JSON. The
read-only runtime contract executes the real bridge in a disposable copy with
an inert tracing CLI. The offscreen runtime contract instantiates the real
state, coordinator, Control Center and shared frame; its Networks scenarios
keep production completion and feature-file handlers with inert transport.
The real deadline Timer remains instantiated; timeout scenarios emit its
triggered signal without waiting for the interval.
Each source was copied before breaking it, restored from that copy and the
same predicted check rerun. All reds below were behavioral or deployment
assertions, with no syntax error or missing tool.

| Mutation | Check | Observed red assertion |
| --- | --- | --- |
| M1: Default off (the default was off until it was turned on; the current form is N1 below) | `host_desktop_common_contract.py` | Networks feature must default to boolean true |
| M2: Accept string false as enabled | QML Networks disabled-page | invalid feature document enabled Networks |
| M3: Remove navigation gate | QML Networks disabled-page | disabled direct Networks navigation succeeded |
| M4: Normalize inactive to active | QML Networks rows/small viewport | inactive network normalized to active |
| M5: Normalize missing to active | QML Networks rows/small viewport | missing network normalized to active |
| M6: Treat error object as empty | QML Networks failures/freshness | malformed Networks inventory accepted |
| M7: Publish valid prefix of duplicate or bad row | QML Networks failures/freshness | malformed Networks inventory accepted |
| M8: Remove freshness guard | QML Networks failures/freshness | stale Networks observation appears current |
| M9b: Remove flight-generation admission guard | QML Networks late-answer | old Networks answer consumed the new request |
| M10: Start network instead of listing | `host_quickshell_readonly_runtime_contract.py` | network inventory exact read-only argv changed: [['net', 'start', 'lab']] |
| M11: Remove single flight admission guard | QML Networks rows/small viewport | overlapping Networks read accepted |
| M12: Leave timed-out request current | QML Networks failures/freshness | late answer after Networks timeout was published |
| M13: Remove array bound | QML Networks failures/freshness | malformed Networks inventory accepted |
| M14: Remove typed subnet check | QML Networks failures/freshness | malformed Networks inventory accepted |
| M15: Remove typed forwarding check | QML Networks failures/freshness | malformed Networks inventory accepted |
| M16: Make read-only cards unreachable with Tab | QML Networks rows/small viewport | Network rows cannot be reached with Tab |
| M17: Serialize a string instead of a boolean | `host_desktop_common_contract.py` | Networks generated document differs: {'networks_view_enabled': 'False'} |
| M18: Change installed feature mode | `host_desktop_common_contract.py` | Networks feature document deployment changed |
| M19: Accept duplicate or extra feature keys | QML Networks disabled-page | invalid feature document enabled Networks |
| M20: Remove subnet length bound | QML Networks failures/freshness | malformed Networks inventory accepted |
| M21: Remove forwarding length bound | QML Networks failures/freshness | malformed Networks inventory accepted |
| M22: Ignore a successful unchanged feature reload | QML Networks disabled-page | successful unchanged feature reload did not restore enablement |
| M23: Remove the keyboard session watcher | `host_quickshell_workspace_theme_contract.py` | session FileView watcher policy changed |
| M24: Remove the feature document watcher | `host_quickshell_workspace_theme_contract.py` | session FileView watcher policy changed |
| M25: Add an appearance theme watcher | `host_quickshell_workspace_theme_contract.py` | session FileView watcher policy changed |
| M26: Remove the feature document path | QML Networks disabled-page | Networks feature file path differs from deployment |
| M27: Disconnect the request completion deadline | QML Networks failures/deadline | Networks timeout did not become unavailable |
| M28: Extend the documented completion deadline | QML Networks disabled-page | Networks completion deadline differs from its documented bound |
| M29: Apply the shared startup-relative loading rule to Networks | QML Networks loading after shell uptime | Networks first read after shell uptime became unavailable |
| M30: Remove bridge cancellation on hide | QML Networks late-answer | Networks hide did not stop its bridge process |
| M31: Cancel on hide but omit cancellation on disable | QML Networks late-answer | Networks disable did not stop its bridge process |
| M32: Add a nested theme FileView watcher | `host_quickshell_workspace_theme_contract.py` | session FileView watcher policy changed |
| M33: Add a compact `watchChanges:true` theme binding | `host_quickshell_workspace_theme_contract.py` | session FileView watcher policy changed |

Every row above was red and then restored green (exit 0). M9b is the
flight-generation admission guard: an old callback must not consume a newer
request even when it cannot publish its own rows.

M29 opens and reopens the real page after 91 seconds of simulated shell
uptime, requiring the visible loading label until a reply or the flight's
own deadline. M30 requires signal 9 immediately after hiding; M31 requires
a new signal when disabling a pending read. These signals address the
bridge process; they do not prove descendant process-group cleanup.

Before the whole-file watcher count was added, M32 **stayed green**: the
named-membership check only inspected top-level blocks at fixed indentation.
After adding a whitespace-independent count of every `watchChanges` binding
alongside that membership check, both M32 and M33 were red as shown above
and restored green. No input watcher was added to the accepted membership.

One additional mutation, M9, **stayed green**: removing only the second
`generation === state.networksGeneration` comparison in `finishNetworks`.
The late-answer scenario still passed because hiding had already cleared
`networksPending`, and the flight-generation admission guard still rejected
callbacks belonging to a different runner. The comparison was restored and
the same scenario passed again. This redundant guard's survival is recorded;
M9b independently proved the essential correlation boundary.

The bridge's M10 mutation executed only the inert CLI. Its recorded argv was
`["net", "start", "lab"]`; the contract required exactly
`["--json", "net", "list"]`. No real network action was invoked.

### Source runtime palette previews preserve the separate theme catalogues

Run `python tests/theme_registry_contract.py`. The contract executes the real
`palette-summaries --json` CLI with independent temporary source trees, isolated
HOME/XDG directories and bytecode disabled. Expected rows come from the input
YAML/JSON files, without importing exporter helpers. Existing declarative
registry assertions remain in the same discovered contract.

The following exporter breaks were made separately in a disposable source copy
containing the unchanged contract, tool and its nine input files. The tool was
saved before each break; restoring identical bytes and rerunning the contract
returned exit 0 and both OK lines after every row below. Each red result was
exit 1 with the stated assertion, without a syntax error, timeout, missing tool
or unrelated registry failure. The invalid-final-row fixture runs first so an
incremental printer fails specifically for partial stdout.

For the diagnostics below, **exact rows** means `preview differs from exact
per-preset sources/metadata`; **unexpected stdout** means `refusal leaked
successful stdout`, qualified by the fixture named in the table.

| Mutation | Break in `tools/theme_registry.py` in the disposable copy | Observed red diagnostic |
| --- | --- | --- |
| P1 | After validation, replace Violet's appearance with Green's JSON values while retaining Violet's id. | Exact rows |
| P2 | Change `sorted(options)` to `sorted(options)[1:]`, dropping Blue. | Exact rows |
| P3 | Iterate the union of runtime options and every `themes/*/theme.yml` parent id. | Exact rows when the valid unlisted ready/visible manifest appears |
| P4 | Replace exported declarative metadata with `ready` and `true`, leaving the real manifest unchanged. | Exact rows |
| P5 | Bypass `unique_json`'s duplicate-key guard. | `duplicate JSON blue`: unexpected stdout |
| P6 | Bypass the `palette["name"] == theme_id` guard. | `invalid blue name`: unexpected stdout |
| P7 | Bypass the comparison of all six domain values with `palette.yml`. | `changed blue dom_host`: unexpected stdout |
| P8 | Remove `os.O_NOFOLLOW` from the input open flags. | `external symlink tools/choices/choices.yml`: unexpected stdout |
| P9 | Print `json.dumps(rows[-1])` after each row is appended. | `invalid last row`: unexpected stdout |
| P10 | Bypass `PreviewLoader`'s duplicate-key guard. | `duplicate YAML tools/choices/choices.yml`: unexpected stdout |
| P11 | Bypass the source/generated option-set equality check. | `option disagreement`: unexpected stdout |
| P12 | Make `valid_colour` accept every value. | `invalid last row`: unexpected stdout |
| P13 | Write `preview-cache` under the requested root before reading inputs. | `palette preview wrote to the input tree or HOME/XDG` |
| P14 | Permit YAML aliases in `PreviewLoader.compose_node`. | `recursive YAML alias`: unexpected stdout |
| P15 | Clear `os.O_NOFOLLOW` only when opening descendant directories. | `redirected palette ancestor`: unexpected stdout |
| P16 | Filter unexpected palette keys out before checking the exact key set. | `extra key blue`: unexpected stdout |
| P17 | Bypass the repeated-runtime-id guard in `valid_ids`. | `duplicate generated id`: unexpected stdout |

P18 removed only the explicit read-permission-bit guard. This mutation
**stayed green** (exit 0), as did its restoration: the unprivileged caller's
kernel still refuses mode-0 inputs at `os.open`. The explicit guard is kept so
that even a caller able to bypass those permissions refuses the same input.
That elevated-caller mutation was not run here.

The normal fixture matrix additionally covers every prescribed file missing,
unreadable, malformed, invalidly encoded, non-mapping and externally symlinked;
invalid/duplicate ids, disagreeing options, missing/extra keys, wrong names,
non-string/invalid colours, all six domain values in every preset, invalid
labels/manifests, redirected ancestors and non-regular inputs. Every refusal
requires exit 1, empty stdout and the registry diagnostic prefix without a
traceback. Byte, entry, mode and symlink-target snapshots remain unchanged on
success and refusal, including external targets and HOME/XDG directories.

Positive controls change only Blue's valid appearance colour, change source
labels and valid manifest metadata, reorder generated options, and remove Blue
from both option catalogues along with its palette file. A complete valid
unlisted manifest adds no row; even malformed unlisted input is not read.
Repeated accepted-source runs emit stable bytes and exactly five distinct
source appearances. None of these checks switches an actual theme or proves
installed state, asset rights, browser behavior or hardware acceptance.

#### Parser failures and repository-root anchoring

The same discovered contract now refuses invalid date-shaped YAML values in
all four YAML inputs, 5000-digit JSON integers in every preset, and excessive
JSON/YAML nesting. Each refusal requires exit 1, empty stdout, the registry
prefix without a traceback, and unchanged input/HOME/XDG snapshots. The
original readers failed these new cases with `wrong refusal diagnostic`.
An audit hook around the real CLI entry point counts opens of the resolved
root path; the original per-input opens failed that assertion.

The following separate mutations used saved disposable source copies and the
unchanged contract. Each red was exit 1 with the assertion shown; restoring
the saved input bytes returned exit 0 and both contract OK lines.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| P19 | Stop converting YAML `ValueError` to `ThemeError`. | `invalid YAML date tools/palette/palette.yml: wrong refusal diagnostic` |
| P20 | Stop converting YAML `RecursionError` to `ThemeError`. | `excessive YAML nesting tools/palette/palette.yml: wrong refusal diagnostic` |
| P21 | Stop converting JSON `ValueError` to `ThemeError`. | `oversized JSON integer blue: wrong refusal diagnostic` |
| P22 | Stop converting JSON `RecursionError` to `ThemeError`. | `excessive JSON nesting blue: wrong refusal diagnostic` |
| P23 | Reopen the resolved root path in each `read_source` call instead of duplicating the shared descriptor. | `preview must open resolved repository root exactly once` |
| P24 | Add Amber to source/generated runtime choices and palette variants, with its own valid JSON, without extending the installer loop. | `legacy runtime presets differ from the installer loop` |

The installer comparison parses the task YAML and the Jinja product list,
then compares that list with the runtime choices classified as legacy by
the palette source. It introduces no additional exporter input or theme list.

P25 changes the row iteration from `options` to `generated_options` after
their required set-equality check. It **stayed green** (exit 0), as did its
restoration: every validated input has the same id set and sorted output
under either iteration. This equivalent mutation is recorded without
weakening the source/generated agreement check. The exporter retains source
options as the requested ids.

### The v1 host target stages the managed lifecycle and drives every apply

`python tests/playbook_topology_contract.py` follows the real imports of
`playbooks/v1-host.yml`. The closure must be `lab.yml`'s, then the
`host_desktop_hyprland` guard and role, then the `host_sleep_guard` guard and
role, each once. Its resolver refuses missing, escaping, absolute, templated,
symlinked, repeated and cyclic imports, duplicate YAML keys and plays it
cannot see into (tasks, or extra keys on an import). A role or file name in a
comment is not in the closure. The Hyprland import must carry exactly
`host_desktop_hyprland_session_lifecycle_enabled: true` as a YAML boolean, and
no other play may set or inherit it. The installed Ansible engine
(`Playbook.load`, `VariableManager.get_vars`, `Templar`) then evaluates the
`when`, loop and arguments of every file-writing task of both roles, with
`ansible_check_mode` false and the fallback palette as the two fixed runtime
results. The Ly catalog, the five Ly discovery lines, both session targets,
the Quickshell unit and its wants link must be staged. The inactive-runtime
and lifecycle-boundary assertions must evaluate true, and the role must hold
no service or command action. The bare `host-desktop-hyprland.yml` import must
fail the same check. `python tests/docs_contract.py` parses the bash blocks of
README's first run and fast path, the playbook map and release section 5 into
argv. All three must run `ansible-playbook -K playbooks/v1-host.yml`, the
first with `--check --diff`.

Each break below was applied to the tracked file from a copy saved outside
the tree. The listed contract exited 1 with the diagnostic shown. Restoring
the copy gave identical bytes and exit 0 (`playbook topology contract: OK (9
tests)` or `documentation contract: OK`). No mutation stayed green.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| V1 | Remove the Hyprland import from `v1-host.yml`. | closure files `['v1-host.yml', 'lab.yml', 'foundation.yml', 'host-sleep-guard.yml']` |
| V2 | Remove the sleep-guard import. | closure files end at `host-desktop-hyprland.yml` |
| V3 | Remove the lifecycle opt-in `vars`. | scoped vars `'host-desktop-hyprland.yml': None` |
| V4 | Quote the opt-in as `"true"`. | scoped vars hold the string `'true'` |
| V5 | Redirect the managed catalog copy to `/etc/ly/sessions/`. | `managed catalog does not receive hyperlab-hyprland.desktop` (and Sway) |
| V6 | Set Ly `waylandsessions` to `/usr/share/wayland-sessions`. | `Ly discovery is not restricted to the managed catalog` |
| V7 | Point only the second release apply back at `playbooks/lab.yml`. | `release-evidence.md '## 5. Host convergence': release host commands are ...` |
| V8 | Drop the repeated-import refusal in the resolver. | `playbooks/repeat.yml was accepted; expected refusal: imported twice` |
| V9 | Drop the symlink refusal in the resolver. | `playbooks/linked.yml was accepted; expected refusal: redirected by a symlink` |
| V10 | Filter Quickshell out of the managed target coupling loop. | `Quickshell is not coupled to the managed Hyprland target` |
| V11 | Redirect the Sway session target destination. | `session target hyperlab-sway-session.target is not staged` |
| V12 | Add `host_desktop_hyprland_runtime_enabled: true` to the import. | scoped vars carry the extra runtime key |
| V13 | Add `host_desktop_hyprland_manage_ly: true` to the import. | scoped vars carry the extra Ly key |
| V14 | Also set the opt-in on the `lab.yml` import. | scoped vars `'lab.yml': {...: True}` |
| V15 | Point only README's fast-path second apply at `lab.yml`. | `README.md '### Fast path after the first boot': release host commands are ...` |
| V16 | Import `host-sleep-guard.yml` twice. | `ImportRefused: host-sleep-guard.yml: imported twice` |
| V17 | Set the role default `host_desktop_hyprland_runtime_enabled: true`. | `'Keep host Hyprland configuration side-by-side and inactive' would fail: ['not host_desktop_hyprland_runtime_enabled']` |
| V18 | Set the role default `host_desktop_hyprland_preserve_sway_fallback: false`. | both the inactive and the lifecycle-boundary assertions `would fail` |

V12 and V13 are refused first by the exact import variables. V17 and V18
reach only the engine-evaluated assertions. This is a software proof of the
task inputs: no task ran, no file was installed and no session was observed.

## Proposed decision inventory in the ADR index

`python tests/docs_contract.py` is the red check below. It derives the
proposed set from every numbered record's own Status line (`Status:` or
`- Status:`, any letter case), then parses the "Proposed decisions and
their code" section of `docs/adr/README.md` entry by entry. Each break was
made on the real file from a copy in a scratch directory, observed red with
the message shown, then the copy was put back and the contract was green
again (exit 0, `documentation contract: OK`). Line numbers are those of the
index at the commit that added the inventory. The contract proves the
inventory's membership, fields, labels and links, not that an entry's
description is true: that is source review.

| # | Break | Observed red diagnostic |
| --- | --- | --- |
| I1 | Delete the 0052 inventory entry; its numbered navigation link stays. | `proposal inventory omits 0052-host-without-gpu-passthrough.md` |
| I2 | Repeat the 0018 entry after itself. | `proposal inventory lists 0018-disposable-discards-on-stop.md twice` |
| I3 | The 0052 entry heading links the accepted `0037-qemu-process-confinement.md` instead. | `proposal inventory lists 0037-qemu-process-confinement.md, whose Status is not proposed` |
| I4 | Delete the Activation field of 0044. | `proposal inventory entry 0044-measured-boot.md (ADR index line 394) lacks Activation` |
| I5 | Delete the Prerequisites field of 0051. | `proposal inventory entry 0051-disposable-viewer-and-safe-documents.md (ADR index line 514) lacks Prerequisites` |
| I6 | The first 0052 source link becomes `../../roles/hardware_probe/tasks/choose.yml`. | `... (ADR index line 528): source link '../../roles/hardware_probe/tasks/choose.yml' is not an existing file` |
| I7 | The same link becomes `../../../../../../../../etc/hostname`, an existing file outside the checkout. | `... source link '../../../../../../../../etc/hostname' escapes the repository` |
| I8 | 0044's Built label becomes `none` while its Activation stays `opt-in`. | `... (ADR index line 394): Built 'none' and Activation 'opt-in' disagree` |
| I9 | 0018's Activation label becomes `live`. | `... (ADR index line 218): Activation does not open with one of none, default, on request, opt-in, not established and a description` |
| I10 | ADR 0052 loses its `Status: proposed.` line. | `proposal inventory lists 0052-host-without-gpu-passthrough.md, whose Status is not proposed` |

Positive controls, each green (exit 0) on the real files: reword 0019's
Built description; ADR 0052's `Status: proposed.` becomes
`STATUS: PROPOSED.`; ADR 0047's `Status: Proposed.` becomes
`status: proposed.`. A first version of the built-in fixtures used those
exact Status words as edit anchors, so the second and third controls went
red with `fixture anchor 'Status: proposed.' is missing`. The fixtures now
read each record's Status line from the tree and choose their members from
the derived set, so a harmless case change or a later accepted record
changes which entries are exercised, not whether the check runs.

The contract also runs its own fixtures in a temporary copy of `docs/adr`
and of every linked source: the unchanged index, added prose and Status
case changes are accepted; removal, duplication, an accepted record in
place of a member, a removed or repeated Status line, a mismatched number,
a malformed or escaping heading, a removed navigation link, each removed
field, an unknown label, a build with `Source: none`, and missing,
escaping, absolute and documentation source links are refused, each with
its own message. These mutations of the contract itself show the fixtures
bite:

| # | Break in `tests/docs_contract.py` | Observed red diagnostic |
| --- | --- | --- |
| I11 | The loop that refuses an omitted member no longer raises. | `inventory mutation entry removed was accepted` |
| I12 | `DECLARED_STATUS` loses `re.IGNORECASE`. | `0001-image-store-layout.md: unrecognized status line '- Status: accepted for M2 static integration'`, from the real tree before the fixtures run |
| I13 | `source_refusal` no longer returns `escapes the repository`. | `inventory mutation source escaping failed for another reason: ValueError: '<tmp>/outside.py' is not in the subpath of '<tmp>/repo'` |
| I14 | The refusal of an entry whose record is not proposed is deleted. | `inventory mutation accepted record substituted failed for another reason: AssertionError: proposal inventory omits 0054-private-machine-diagnostics.md` |

I13 is red through the contract's own code, not an environment error: with
the guard gone, the next step cannot place the escaping file in the
checkout, and the fixture harness reports any exception other than the
expected refusal as a failure. A first harness let that `ValueError`
escape as a bare traceback; it now names it. A first attempt at I13 edited
the identical lines of `evidence_refusal` instead, stayed green because no
roadmap evidence link escapes, and was repeated on `source_refusal`.

The inventory mutations I1–I14 were repeated with the v1 host-command
checks present in the same entrypoint. All fourteen breaks still exited 1
with the diagnostics above (the index line numbers shifted after the
activation-path clarification); all restorations and the three wording
and case controls exited 0. The v1 command check was also exercised in a
disposable fixture containing the real README, playbook map and release
runbook: changing only the second release apply to `playbooks/lab.yml`
failed with `release-evidence.md '## 5. Host convergence': release host
commands are ...`, showing the wrong third argv. Restoring the saved
runbook bytes passed. The normal `python tests/docs_contract.py` entrypoint
retains both sets of fixtures and checks; neither proof replaces the other.

The inventory fixtures also reject a Decision field saying `accepted`
while its record is still proposed, and a source link into a hidden
directory. The latter points at `.github/workflows/ci.yml`, copied from
the repository into each scratch tree, so a missing file cannot account
for the refusal. An unrecognized Status header immediately below a title
must be refused before a record can be treated as having no Status. The
fixtures replace a member's header with `**Status:** proposed.` or
`Status : proposed` and remove its inventory entry. Before the guard was
added, the first fixture failed with `inventory mutation unrecognized
Status '**Status:** proposed.' was accepted`; after the guard, both forms
are refused with the record's name and `unrecognized status line`.

These additional mutations ran in executable copies of the contract, with
the repository root adjusted only for the copy's directory depth. Each
copy was saved before mutation, ran the normal entrypoint against the
repository and its disposable fixtures, exited 1 as shown, then was
restored from the saved bytes and exited 0 (`documentation contract: OK`).
No mutation stayed green.

| # | Break in `tests/docs_contract.py` | Observed red diagnostic |
| --- | --- | --- |
| I15 | Delete the require that Decision opens with proposed. | `inventory mutation Decision accepted was accepted` |
| I16 | Remove only the hidden-directory condition from `source_refusal`, retaining the docs-directory refusal. | `inventory mutation source is hidden was accepted` |
| I17 | Delete the require that rejects an unrecognized Status header before the no-Status return. | `inventory mutation unrecognized Status '**Status:** proposed.' was accepted` |

### Native Nitro view stays gated, read-only and observational

The deployment contract executes the role's two boolean assertions and the
feature document copy against a disposable destination for both flags and
compares the exact bytes written. The read-only runtime contract executes
the real bridge in a disposable copy with inert tracing `hyperlabctl` and
Nitro clients. The offscreen runtime contract instantiates the real state,
coordinator and Control Center; its Nitro scenarios keep the production
command binding, completion and feature-file handlers with recording
stand-ins for the process and the file, and the real deadline Timer, whose
`running` state is observed and whose triggered signal is emitted without
waiting for the interval. Each source was copied before breaking it,
restored from that copy (byte-identical) and the same predicted check rerun.
No mutation called a real client, broker or hardware node.

| Mutation | Check | Observed red assertion |
| --- | --- | --- |
| N1: Default the Nitro flag on | `host_desktop_common_contract.py` | Nitro feature must default to boolean false |
| N2: Skip the boolean assertion for strings and coerce with `bool` | `host_desktop_common_contract.py` | Nitro nonboolean reached installation: 'false' |
| N3: Enable Nitro from `Boolean(parsed.nitro_view_enabled)` | QML Nitro disabled-page | invalid feature document enabled Nitro |
| N4: Let `validSubpage` admit Nitro unconditionally | QML Nitro disabled-page | disabled direct Nitro navigation succeeded |
| N5: Keep the `hyperlabctl` prerequisite before the Nitro branch | `host_quickshell_readonly_runtime_contract.py` | Nitro status exact read-only argv changed: absent hyperlabctl with a working Nitro client: [] |
| N6: Run `battery off` instead of `status` | `host_quickshell_readonly_runtime_contract.py` | Nitro status exact read-only argv changed: success: [['battery', 'off']] |
| N7: Run `fan 100 100` instead of `status` | `host_quickshell_readonly_runtime_contract.py` | Nitro status exact read-only argv changed: success: [['fan', '100', '100']] |
| N8: Read the limiter without its capability | QML Nitro failures | false battery capability shown as an observation |
| N9: Show the limiter card for any snapshot, absent reading as off | QML Nitro failures | false battery capability shown as an observation |
| N10: Keep the previous RGB readback when `per_zone` is false | QML Nitro failures | RGB readback stayed visible after capability loss |
| N11: Drop the boolean type check of the fan capability | QML Nitro failures | malformed Nitro status accepted |
| N12: Accept any integers as fan percentages | QML Nitro failures | malformed Nitro status accepted |
| N13: Accept non-hex zone colours | QML Nitro failures | malformed Nitro status accepted |
| N14: Remove the 16384-character response bound | QML Nitro failures | malformed Nitro status accepted |
| N15: Do not arm the completion deadline | QML Nitro page/small viewport | Nitro request did not arm its completion deadline |
| N16: Remove the freshness boundary | QML Nitro failures | stale Nitro observation appears current |
| N17: Remove the flight-generation admission guard | QML Nitro late-answer | old Nitro answer consumed the new request |
| N18: Do not signal the bridge on hide | QML Nitro late-answer | Nitro hide did not stop its bridge process |
| N19: Remove the single-flight admission guard | QML Nitro page/small viewport | overlapping Nitro read accepted |

Every row above was red and then restored green. N8 changes state
validation and N9 only presentation; both fail the same visible-content
assertion, which runs before the unsupported case.

One additional mutation, N20, **stayed green**, as its Networks counterpart
M9 did: removing only the second `generation === state.nitroGeneration`
comparison in `finishNitro`. Hiding, disabling and a feature-file reload
already clear `nitroPending`, and N17's admission guard rejects callbacks of
another runner. The comparison was restored and the scenario passed again.

The bridge mutations N6 and N7 executed only the inert client, which
recorded its argv; the contract requires exactly `["status"]` and no
`hyperlabctl` call.

### Capture-session capability, recovery layout and key-sheet repairs

The initial regression checks failed on the previous production code:
stdout-only refusal became "The machine bridge did not answer"; the GTK
GPU rungs differed from the CLI; real GTK allocated Clean at y=18 with
height 154 and Services at y=132 with height 154; the system panel had no
key-sheet entry. A separate real Quickshell failed-start probe produced no
capability answer, while its successful-process control returned JSON.

The capability contract executes real Quickshell processes against inert
executables and production validation. Its disposable copy shortens the
start and completion timers. The GTK contracts execute production AST
builders with real widgets on a private X server, using the production CSS
for allocation. The ladder contract executes the real CLI trust command
and provider with controlled inputs, checks the default and a changed
provider ladder, and inspects the GPU rungs, Networks dock and Create
inspector. The key-sheet contract activates the real panel row offscreen.
No host operation or installed bridge is invoked.

Each source was copied before mutation, restored byte-for-byte afterward,
and its predicted check rerun. Every row below was red and restored green;
none stayed green. Check names below are files in `tests/`.

| Mutation | Check | Observed red result |
| --- | --- | --- |
| L1: Replace the provider ladder with a literal reversed rank map | `recovery_gpu_ladder_contract.py` | recovery GPU ladder differs from CLI |
| L2: Substitute `0` for the Networks dock rank | `recovery_gpu_ladder_contract.py` | clean: recovery rank differs from CLI |
| L3: Substitute `0` for the Create inspector rank | `recovery_gpu_ladder_contract.py` | clean: recovery rank differs from CLI |
| L4: Remove integer and unique-rank validation | `recovery_gpu_ladder_contract.py` | unavailable ladder was replaced by invented ranks |
| L5: Resolve the GPU owner's rung from its network | `recovery_gpu_ladder_contract.py` | GPU owner was ranked by its network instead of its handoff profile |
| N1: Restore the old fixed-coordinate Networks builder | `recovery_network_layout_contract.py` | Networks tiles overlap at 760x560: (24, 18, 336, 154), (24, 132, 336, 154) |
| K1: Remove the system panel's host key sheet row | `system_panel_key_sheet_contract.py` | system panel has no available host key sheet entry |
| B1: Do not arm the capability completion deadline | `machine_capability_transport_contract.py` | capability request never answered |
| B2: Do not arm the failed-start deadline | `machine_capability_transport_contract.py` | missing: known cause lost: The machine bridge timed out while reading capabilities |
| B3: Replace the structured refusal with the generic message | `machine_capability_transport_contract.py` | refused: known cause lost: The machine bridge did not answer |
| B4: Do not spend the capability request | `machine_capability_transport_contract.py` | a duplicate callback changed a spent capability result |
| B5: Discard interrupted exit status | `machine_capability_transport_contract.py` | crash: known cause lost: The machine bridge exited with code -1 |
| B6: Do not signal the retiring capability process | `machine_capability_transport_contract.py` | supersede: retiring probe survived or replaced the new answer (the inert replacement detects the surviving process and exits 9) |
| B7: Do not cancel the runner when capabilities are cleared | `machine_capability_transport_contract.py` | clearing capabilities retained a pending runner |
| P1: Restore the Machine pane's fixed "The machine bridge did not answer" Connect header | `host_quickshell_runtime_contract.py` | capabilities-unavailable: "the Connect header hid the bridge's reported cause" |

B4 first failed through the successful-answer check because the duplicate
failure replaced it; after adding an explicit before/after comparison, the
same mutation failed with the more specific diagnostic shown above. Both
runs restored green. GTK allocation covers requested 760×560, 1000×760 and
500×560 viewports plus substantially taller tile content. This does not
accept compositor placement or focus on hardware. A missing and a
non-executable bridge both report failed start: the Quickshell process
interface does not distinguish their causes for the caller, and the text
names both installation and execute-permission checks instead of guessing.

The existing operation QML contract also retains the production capability
component and its timers, replacing only its process transport. Its earlier
inert object exposed just `running`; the whole verifier caught that fixture
mismatch after deadline ownership was added. The adapted lifecycle scenario
passes without removing or relaxing any assertion.

P1 covers the second place the observed text came from. Even with a
known cause in `ShellState`, `MachineContextPane.qml` printed the fixed
generic sentence as its Connect description whenever capabilities were
unavailable. The runtime contract's `capabilities-unavailable` scenario now
reads that header after a stderr failure and after a stdout-only refusal.

## Recovery GTK display prerequisites

The Networks entrypoint runs the actual allocation worker with a PATH
containing only GTK's bundled `gtk4-broadwayd`, plus invalid inherited X11
and Wayland displays. It must run without an undeclared Xvfb dependency.

| Mutation | Check | Observed red result |
| --- | --- | --- |
| D1: Restore the Xvfb-based `run_gtk_worker` | `recovery_network_layout_contract.py` | Xvfb is required for recovery layout allocation |
| N1 repeated on Broadway: restore the old fixed-coordinate Networks builder | `recovery_network_layout_contract.py` | Networks tiles overlap at 760x560: (24, 18, 336, 154), (24, 132, 336, 154) |
| L1 repeated on Broadway: sort GPU rungs in ascending rank order | `recovery_gpu_ladder_contract.py` | recovery GPU ladder differs from CLI |

All three mutations turned red, then green after restoring the saved
source bytes. The backend change preserves real GTK geometry and provider
parity coverage; missing display tools remain a failure.

## Hosted capability runtime

The real capability transport contract still refuses a missing `qs`. With
the system Quickshell hidden from PATH, the hosted workflow's pinned source
build supplies its own executable. The same build commands were executed
locally, using the installed Qt and a private CLI11 dependency prefix;
Ubuntu package installation and hosted execution remain CI acceptance.

| Mutation | Check | Observed red result |
| --- | --- | --- |
| Q1: Remove `cmake --install` from the fixed toolchain, with a fresh runtime prefix and no system `qs` | workflow version smoke, then `machine_capability_transport_contract.py` | `qs: command not found`, then `real Quickshell is required for capability transport` |
| Q2: Change the archive SHA-256 digest | workflow source-build commands | checksum `FAILED`, before configuration or compilation |

Both were red, restored byte-for-byte, then green. Restoring installation
made the real transport scenarios pass using the privately built `qs`,
with the system runtime still hidden. A changed archive is refused.

## Native GPU ladder parity

`gpu_ladder_parity_contract.py` executes `ShellState.gpuLadder` and
`OwnershipInstrument.rungs` under Qt and parses both Python claim maps
with the AST. All four must agree with the real CLI trust JSON generated
from `gpu_trust_levels`. Native literals remain; their migration to a
shared runtime source is explicitly deferred in proposed ADR 0055.

| Mutation | Check | Observed red result |
| --- | --- | --- |
| G1: Reverse OwnershipInstrument's identities and ranks | `gpu_ladder_parity_contract.py` | `OwnershipInstrument.rungs differs from CLI` |
| G2: Reverse ShellState's rank map | same | `ShellState.gpuLadder differs from CLI` |
| G3: Reverse `render.GPU_LADDER` | same | `render.py: GPU_LADDER differs from CLI` |
| G4: Reverse `focus_accent.GPU_LADDER` | same | `focus_accent.py: GPU_LADDER differs from CLI` |
| G5: Reverse the configured authority without updating native consumers | same | `GPU_LADDER differs from CLI` |

Each source was saved before mutation, restored byte-for-byte, then checked
green. G5 proves configuration drift is caught; the installed native
consumers do not yet update dynamically with the provider.

## Failed-start bridge diagnoses

The real capability transport contract now requires distinct diagnoses
after bounded existence and execute-permission probes. It covers a
missing path, a non-executable file, an executable with a missing
interpreter, and an unavailable inspection executable, in addition to the
previous answer, timeout, interruption and cancellation cases.

| Mutation | Check | Observed red result |
| --- | --- | --- |
| S1: Replace the missing/unreadable-path reason with a combined failed-start sentence | `machine_capability_transport_contract.py` | `missing: known cause lost` |
| S2: Replace the non-executable reason with that sentence | same | `denied: known cause lost` |
| S3: Replace the executable-but-failed reason with that sentence | same | `interpreter: known cause lost` |
| S4: Do not restart the short deadline for path inspection | same | `inspection-missing: known cause lost` (total timeout hid inspection failure) |

All four were red, restored byte-for-byte, then green. The operation QML
harness also substitutes the new child Process type while keeping the
production capability component, timers and assertions intact. These
diagnoses do not identify the original installed Nitro failure. The
stdout-only refusal fixture exercises a defensive path; the shipped bridge
also writes its refusal reason to stderr.

## System-panel key-sheet chord

The panel activation scenario compares its displayed chord with HostKeys'
existing key-sheet entry. `host_key_sheet_contract.py` separately retains
the executed compositor binding and bidirectional sheet parity checks.

| Mutation | Check | Observed red result |
| --- | --- | --- |
| K2: Advertise `SUPER + F2` on the key-sheet row | `system_panel_key_sheet_contract.py` | `system panel advertises a different key-sheet chord than HostKeys` |

The mutation was red, restored byte-for-byte, then green at both viewport
sizes and on both output fixtures. It adds no second shortcut list.

## Product symbol geometry B

`product_symbol_geometry_contract.py` instantiates the real QtQuick Shapes
paths at 16, 24, 32, 33, 48, 64 and 128 units, with `strokeScale` values
0, 0.75, 1, 1.25 and 3. It extracts the renderer's literal scene with the
Python AST, reads its evaluated constants and records its actual drawing
commands. Correct but unused constants therefore cannot conceal drift in
the painted ring or core. Qt 6 is required; a missing runtime fails.

The following constant mutations were each executed separately in
`IsolationGlyph.qml` and `render_isolation_ring.py` (16 mutations). The
geometry contract rejected each with `<glyph|renderer>: <name> must be
<expected>`, then passed after exact restoration.

| Property | Break value (original → mutation) |
| --- | --- |
| `radiusRatio` | `0.46` → `0.47` |
| `arcInnerRatio` | `0.685` → `0.686` |
| `cutRatio` | `0.41` → `0` |
| `ringRadiusRatio` | `0.555` → `0.556` |
| `ringStrokeRatio` | `0.057` → `0.058` |
| `coreRadiusRatio` | `0.413` → `0.414` |
| `smallCoreRadiusRatio` | `0.435` → `0.436` |
| `smallThreshold` | `33` → `34` |

These additional mutations were also red, restored byte-for-byte, then
green (33 total, no green survivors). Unless stated otherwise, the check is
`python tests/product_symbol_geometry_contract.py`.

| Mutation | Observed red result |
| --- | --- |
| Change only the glyph cut from `0.41` to `0.4100001` | `glyph: cutRatio must be 0.41` (constants are compared exactly) |
| Delete `readonly property int smallThreshold: 33` from the glyph | `glyph: smallThreshold must be 33` |
| Change `glyph.size < glyph.smallThreshold` to `<=` | `glyph: small variant at 33` |
| Add `capStyle: ShapePath.RoundCap` to the first arc | `glyph: arcs must be filled without caps` |
| In the first `PathLine`, use `glyph.size / 2 - glyph.innerRadius * glyph.cutRatio` for x | `glyph: a cut is not vertical` |
| Remove `* glyph.strokeScale` from the inner-radius expression | `glyph: a cut is not vertical` |
| Remove the `Math.max(glyph.cutOffset, ...)` inner-radius clamp | `glyph: a cut is not vertical` at extreme thickness |
| Remove `Math.max(1, ...)` from the glyph's ring stroke width | `glyph: strokeScale or one-pixel ring minimum` |
| Set the first arc's `fillColor` to `glyph.core` | `glyph: arcs must be filled without caps` |
| Change the first `sweepAngle: 360` to `180` | `glyph: ring/core circle geometry` |
| Change `fillColor: glyph.core` to `"transparent"` | `glyph: ring/core colour` |
| Change the first `PathArc.Counterclockwise` direction to `Clockwise` | `glyph: annulus arc` |
| Replace the default `core: glyph.stroke` binding with `"white"` | `core must follow stroke by default` |
| In `engravedArc`, replace the recess `ctx.fill()` with `ctx.stroke()` | `renderer: relief must fill both arcs, stroke the ring and fill the core` |
| Keep the renderer's core constant but paint `const core = r * 0.15` | `renderer: painted core path differs` |
| Keep the renderer's ring constant but pass `5 * unit` as the painted ring width | `renderer: painted ring stroke` |
| Change the last pixel's red sample in `isolation-ring-1920x1080.png`, keeping a valid PNG | `host_identity_asset_contract.py`: `identity asset changed without review` |

For example, replay the required source cases from the repository root with
this helper. It saves a copy before each mutation, restores in `finally`,
and checks both red and restored green without Git restoration:

```python
from pathlib import Path
import shutil
import subprocess
import tempfile


def exercise(path, before, after):
    with tempfile.TemporaryDirectory(prefix="symbol-mutation-") as tmp:
        backup = Path(tmp) / path.name
        shutil.copyfile(path, backup)
        source = backup.read_text()
        assert before in source
        try:
            path.write_text(source.replace(before, after, 1))
            red = subprocess.run(
                ["python", "tests/product_symbol_geometry_contract.py"], check=False
            )
        finally:
            path.write_bytes(backup.read_bytes())
        assert red.returncode != 0, "mutation stayed green"
        subprocess.run(
            ["python", "tests/product_symbol_geometry_contract.py"], check=True
        )


glyph = Path("roles/host_desktop_common/files/quickshell/hyperlab/IsolationGlyph.qml")
renderer = Path("tools/wallpaper/render_isolation_ring.py")
exercise(glyph, "cutRatio: 0.41", "cutRatio: 0")
exercise(glyph, "    readonly property int smallThreshold: 33\n", "")
exercise(renderer, "ringRadiusRatio: 0.555", "ringRadiusRatio: 0.556")
```

The pixel mutation used the existing non-interlaced 8-bit PNG's final
scanline and final pixel's filtered red byte, incremented modulo 256. No
later red sample depends on that byte, so only that pixel's red channel
changes. Recompressing IDAT and recalculating its CRC preserves a valid PNG;
`python tests/host_identity_asset_contract.py` must reject it. Restore the
saved PNG and require the same command to pass.

## Generated trust pool v3

`trust_pool_v3_generated_contract.py` regenerates all twelve PNGs and their
manifest with Qt's software rasteriser, compares exact bytes and checks the
printed hashes. Its material probe samples the evaluated geometry B scene
and reads real PNG pixels for HOST and DEV in both variants. It checks
sphere clipping, neutral HOST, grey arc/ring material, dark gaps and both
placements. Its AST/source check permits only pixel-buffer painting and
refuses text/font primitives and palette colour literals. Its input fixtures
exercise missing domains, duplicate mappings, invalid colours, missing files
and symlink redirection. Host and guest source paths are parsed as YAML.

For the stage checks below, import the contract and call the named function.
This is the same code that the full contract runs, without repeating twelve
renders for a source, input or deployment failure:

```python
import importlib.util
from pathlib import Path
import tempfile


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


contract = load(Path("tests/trust_pool_v3_generated_contract.py"), "v3_contract")
contract.source_contract()                  # source stage
contract.deployment_contract()              # deployment stage
renderer = load(contract.RENDERER, "v3_renderer")
with tempfile.TemporaryDirectory(prefix="trust-pool-mutation-") as temporary:
    directory = Path(temporary)
    contract.input_contract(renderer, directory)       # input stage
    contract.material_contract(renderer, directory)    # material stage
```

Save copies before each mutation and restore them byte-for-byte afterward.
The checks below were red, then green after restoration. The full generated
contract was rerun after restoring V3-01, V3-02 and V3-17; the same named
stage was rerun for each other source mutation. V3-03 uses
`python tests/trust_wallpaper_engine_contract.py` for both runs.

| Mutation | Check | Observed red result |
| --- | --- | --- |
| V3-01: insert `ctx.fillText("bad", 0, 0)` before painting | full generated contract | `text or reticle primitive in renderer` |
| V3-02: change palette `dom_dev` from `#5b8cff` to `#5b8cfe` without regenerating | full generated contract | `palette/manifest drift: dev` |
| V3-03: set v3 `wallpaper_may_set_trust: true` | engine contract | `trust authority boundary changed` |
| V3-04: add `ctx.moveTo(0, 0); ctx.lineTo(100, 0)` | source | `unexpected Canvas drawing operations` |
| V3-05: assign `ctx.font = "12px sans-serif"` | source | `text or reticle primitive in renderer` |
| V3-06: add an unused `"#5b8cff"` literal to the renderer | source | `hardcoded identity colour: dev` |
| V3-07: change `cutRatio` from `0.41` to `0.42` | material | `geometry B ratios` |
| V3-08: disable the HOST desaturation branch | material | `capture differs from material: host/01` |
| V3-09: replace the sphere's clipped coverage with `1` | material | `capture differs from material: host/01` |
| V3-10: move variant 02 from 75% to 70% of image width | material | `capture differs from material: host/02` |
| V3-11: disable duplicate-key rejection in the YAML loader | input | `accepted duplicate domain` |
| V3-12: check only the palette file's symlink flag, omitting its parents | input | `accepted redirected palette directory` |
| V3-13: revert the guest asset source to v2 | deployment | `guest deploys old pool` |
| V3-14: revert the host wallpaper copy source to v2 | deployment | `host deploys old pool` |
| V3-15: revert the theme asset set to v2 | deployment | `v3 not selected: themes/trust-model/theme.yml` |
| V3-16: omit the explicit dirty rectangle from `putImageData`, then render HOST 01 | material | `capture differs from material: host/01` |
| V3-17: alter the last pixel of LAB 02, preserving a valid PNG, and update its manifest digest | full generated contract | `generated output drift: images/lab/02.png` |
| V3-18: add an unused Python `[91, 140, 255]` colour triple | source | `hardcoded identity RGB: dev` |
| V3-19: replace palette-derived DEV tint with a used Python `0x5b8cff` packed value | full generated contract | `hardcoded packed identity RGB: dev` |
| V3-20: override DEV tint with a used QML `0x5b8cff` packed value | full generated contract | `hardcoded packed identity RGB: dev` |
| V3-21: repeat packed values for all six identities in Python and QML using nine numeric spellings (108 cases) | source | `hardcoded packed identity RGB: <identity>` in every case |

V3-16 saves and restores both the renderer and the captured PNG. With Qt
6.11.2 the shortened call produced a blank capture despite correct material
samples, so this case checks the actual saved image.

V3-17 decompresses IDAT, increments the last scanline's final pixel's filtered
red byte modulo 256, recompresses IDAT and recalculates its CRC. Updating the
manifest hash deliberately makes a hash-only check insufficient: only the
comparison against freshly generated output detects the changed artwork.
Both the PNG and manifest are restored before the green run.

V3-19 replaces the renderer's palette-to-tint list comprehension with:

```python
packed = 0x5b8cff if identity == "dev" else int(colour[1:], 16)
tint = [(packed >> shift) & 255 for shift in (16, 8, 0)]
```

V3-20 separates `tint` from the shader closure's combined `width`, `height`
and `quiet` declaration, then substitutes this QML expression for `art.tint`:

```javascript
const packed = 0x5b8cff;
const tint = art.tint[0] === (packed >> 16)
    ? [(packed >> 16) & 255, (packed >> 8) & 255, packed & 255]
    : art.tint;
```

Both used-constant mutations initially survived the full contract: twelve
exact renders, material samples, palette inputs and deployment checks all
stayed green. The duplicated value still matched the current palette. With
numeric literal checking, both fail before rendering; restoring each returns
the source stage to green. The complete contract passes after restoration.

V3-21 uses each domain's packed value in both substitutions. The nine forms
are hexadecimal, uppercase hexadecimal, decimal, octal, binary, decimal with
digit separators, hexadecimal with digit separators, integral decimal with
`.0`, and exponential notation. All 108 source-stage checks were red, and all
108 restored checks were green. Python values come from the AST; numeric
tokens in QML strings are converted to values before comparison with the
palette. These cases check literal refusal without requiring Qt to execute
every spelling.

### Trust pool runtime, negative space and product geometry

These cases exercise `tests/trust_pool_v3_generated_contract.py`; source and
material stages from V3-01 through V3-21 remain in place. Save the renderer,
product renderer, every affected PNG and `manifest.yml` before each case,
then restore their saved bytes after it. Recompression is an explicit green
control, not an undisclosed surviving artwork mutation. ADR 0057 explains
why compressed-byte equality across runtimes was the wrong requirement.

| ID | Break or control | Check | Observed result |
| --- | --- | --- | --- |
| V3-22 | Decode `images/lab/02.png`, encode the identical RGB scanlines with filter 0 and zlib level 0, update only its manifest SHA-256 | complete generated contract | old check red (`generated output drift`); corrected check green |
| V3-23 | As V3-22, increment the final pixel's red channel by one, encode with zlib level 1, update its manifest SHA-256 | complete generated contract | red: `generated pixel drift: images/lab/02.png`; restored complete check green |
| V3-24 | Insert the arithmetic mark below in `pixel()`, then regenerate the entire versioned pool | complete generated contract | old check green; corrected check red: `non-ground pixel in geometry gap`, `(39, 30)`; restored check green |
| V3-25 | Insert the gap mark below at each of `position = 0.46`, `0.63`, `0.9`; render HOST/01 to a temporary PNG | `png_pixels`, `ground_offsets`, `ground_contract` | three red refusals at `(835, 612)`, `(835, 665)`, `(835, 749)`; each restored check green |
| V3-26 | Change only product renderer `cutRatio: 0.41` to `cutRatio: 0.42` | complete generated contract | old check green; corrected check red: `pool geometry differs from product symbol`; restored geometry and complete check green |
| V3-27 | Append `changed` to `images/lab/02.png` without updating its manifest hash | `pool_manifest` | red: `manifest hash mismatch`; restored hash check green |
| V3-28 | Re-encode the original RGB values as RGBA, set only the final alpha to 254 and update the manifest hash | `png_pixels` | red: `nonopaque capture`; restored opacity check green |
| V3-29 | In temporary copies, corrupt an IDAT CRC, duplicate IEND, truncate IEND or truncate an IDAT payload | `png_pixels` | four red refusals: `invalid PNG CRC`, `invalid PNG structure`, `truncated PNG chunk`, `truncated PNG payload`; each restored decoder green |
| V3-30 | Copy the pool, change only rotation `interval_minutes: 30` to `31`, keep all image hashes correct | compare both `pool_manifest` results | red: `generated manifest policy drift`; restored policy comparison green |

For V3-22/V3-23, reuse `png_pixels(path)` to obtain the entire RGB buffer.
Build each scanline as a zero filter byte followed by `1672 * 3` RGB bytes;
compress their concatenation with `zlib.compress(scanlines, level)`. Write
PNG signature, IHDR (`1672, 941, 8, 2, 0, 0, 0`), IDAT and IEND, computing
each chunk's CRC over its type and payload. For V3-23 increment `rgb[-3]`
modulo 256 before encoding. Replace the original file's SHA-256 with the
new digest in the saved manifest. V3-22 additionally checks normalization
from the committed opaque RGBA format to RGB: all decoded values must agree.
The original red compression control kept RGBA and its existing filters while
changing only zlib compression. The corrected green control additionally
changes to RGB and filter 0. The committed captures exercise PNG filters 1–4;
this control exercises 0.

V3-24 inserts this at the start of `function pixel(x, y) {`:

```javascript
if (x > 30 && x < 90 && Math.abs(y - 40) < 1
        || y > 30 && y < 90 && Math.abs(x - 40) < 1)
    return [200, 200, 200];
```

Run `python3 tools/wallpaper/render_trust_pool.py` before the contract so
all hashes and temporary renders would agree. It must still reject the
mark, which uses no forbidden keyword or extra Canvas call. The full-image
check rejects it before spending time on another regeneration.

V3-25 instead inserts, with one numeric `position` substituted per case:

```javascript
if (Math.abs(x - centreX) < 1
        && Math.abs(y - centreY - radius * position) < 1)
    return [200, 200, 200];
```

Use the renderer's `render()` with the palette's HOST colour, identity
`host`, variant `01` and a temporary output. Decode it with `png_pixels()`
and call `ground_contract(pixels, ground_offsets("01", geometry_contract()),
path)`. These coordinates cover core/ring space, ring/arc space and the
vertical arc cut. Restore the renderer and check the original HOST/01 PNG
after each refusal. V3-28 uses IHDR colour type 6 with 255 alpha everywhere
except the final pixel, while keeping all RGB values identical.

The complete corrected contract also passed with Arch Qt 6.11.2 and Ubuntu
26.04 Qt 6.10.2 packages in an unprivileged Ubuntu Base runtime restricted
to two CPUs. Exact pixels matched for all twelve images. Twelve renders took
79.7 s and 78.8 s respectively; the Ubuntu contract took 111.92 s overall.
The regeneration budget is 600 s, retaining the renderer's 120 s per-image
limit. This evidence does not establish a hosted workflow or hardware gate.

V3-29 changes only the first IDAT chunk's final CRC byte by XOR with 1;
appends a second valid empty IEND chunk; removes the final IEND CRC byte;
or truncates after three of an IDAT chunk's four CRC bytes. Each starts
from its own copied valid PNG and restores it before the green decode.
V3-30 compares the copied and original pools through `pool_manifest`, with
`require(original == copied, "generated manifest policy drift")`, then
restores the saved manifest and requires equality. These temporary-copy
fixtures leave the versioned pool untouched.

## Native product and lock wallpapers with shared v3 materials

ADR 0058 supersedes the wallpaper relief treatment in ADR 0056. The glyph
path checks above remain intact. Wallpaper-only relief command mutations
are replaced by executed native shader masks and saved-pixel checks; the
shared helper now owns the five full-form geometry ratios. Pool source
mutations target that helper where the literal scene formerly lived in
`render_trust_pool.py`. No pool geometry, policy, hash or pixel tolerance
was broadened.

Before extraction, the extended source and identity contracts both failed
with `shared v3 material missing`. After extraction, all twelve pool
renders remained pixel-exact against the unchanged committed images.
The product contract checks all eight native renders, independent pinned
hashes, negative space and every fully covered neutral core pixel. Product
material probes cover all four sizes and both variants, vertical cuts,
circular gaps and captured pixels. Source checks cover the shared helper
and both entry points.

Each mutation below was applied after copying the changed file, rejected
by the named check, restored byte-for-byte and observed green on that same
check. Stage checks are the same functions called by the complete contracts;
they avoid regenerating all native outputs for a source or configuration
failure. The full contracts run again after restoration through verification.
There were 18 red mutations and no surviving broken invariant. P-19 is an
explicit green compression control.

| Mutation | Check | Observed result |
| --- | --- | --- |
| P-01: add `ctx.fillText("bad", 0, 0)` to shared `draw` | pool `source_contract()` | red: `text or reticle primitive in renderer`; restored green |
| P-02: add a `ctx.fillText` expression string in the product entry point | pool `source_contract()` | red: `text or reticle primitive in renderer`; restored green |
| P-03: add a `ctx.fillText` expression string in the pool entry point | pool `source_contract()` | red: `text or reticle primitive in renderer`; restored green |
| P-04: add `ctx.stroke()` to shared `draw` | pool `source_contract()` | red: `unexpected Canvas drawing operations`; restored green |
| P-05: add a `reticle` declaration in shared `draw` | pool `source_contract()` | red: `text or reticle primitive in renderer`; restored green |
| P-06: change product neutral RGB from `(147, 147, 147)` to `(147, 159, 147)` | product executed material probe, `check_renderer` at 1920×1080 | red: `renderer: neutral sphere is tinted`; restored green |
| P-07: disable the pool HOST desaturation branch | pool `material_contract()` | red: `capture differs from material: host/01`; restored green |
| P-08: change shared `cutRatio` from `0.41` to `0.42` | product material probe | red: `renderer: cutRatio must be 0.41`; restored green |
| P-09: change shared `ringRadiusRatio` from `0.555` to `0.556` | product material probe | red: `renderer: ringRadiusRatio must be 0.555`; restored green |
| P-10: change shared `coreRadiusRatio` from `0.413` to `0.414` | product material probe | red: `renderer: coreRadiusRatio must be 0.413`; restored green |
| P-11: map the product 1920×1080 filename to `(1672, 941)` | identity `configuration_contract()` | red: `native output sizes changed`; restored green |
| P-12: replace shared native canvas width with `1672` | product material probe | red: `renderer: mark scale or centre changed`; restored green |
| P-13: remove lock attenuation by changing `0.55` to `1.0` | lock material probe | red: `renderer: lock material attenuation`; restored green |
| P-14: keep output dimensions but pass `(1672, 941)` to the product's shared scene builder | identity `configuration_contract()` | red: `product bypasses shared v3 drawing`; restored green |
| P-15: replace the shared ground's coordinate grain with `Math.random()` | pool `source_contract()` | red: `non-deterministic material input`; restored green |
| P-16: change the last pixel of a copied native product PNG to `(12, 15, 20)`, with valid chunks and CRCs | identity `capture_contract()` against the unchanged original | red: `native generated pixel drift`; restored green |
| P-17: add a grey `(90, 90, 90)` corner pixel at `(2, 2)` in a copied native product PNG | `ground_contract()` with native dimensions and product placement | red: `non-ground pixel in geometry gap`; restored green |
| P-18: tint the copied native product's interior core pixel at `(998, 518)` to `(80, 82, 80)` | identity `neutral_core_contract()` | red: `neutral sphere is tinted`; restored green |
| P-19: encode the original native pixels as opaque RGB with unfiltered scanlines and new compression | identity `capture_contract()` | green: identical decoded pixels, ground and neutral core |

To replay the source stages, import the listed contract with `tests/` and
`tools/wallpaper/` on `sys.path`. For product/lock material stages, load the
production `scene((1920, 1080), variant, output)`, remove its `onPaint`
capture handler, append `RENDERER_CHECK` and execute it with the contract's
`run`; pass its record to `check_renderer`. This is the identical inspection
used for each native size in `main`. Save and restore the source around
one mutation at a time.

P-16 through P-19 use a copied original PNG. Decode its RGB with
`png_pixels(path, (1920, 1080))`, change only the specified pixel, then encode
a complete non-interlaced eight-bit RGB PNG with filter-zero scanlines and
valid CRCs. Restore from the saved copy before checking green. P-16 passes
the original and copied paths to `capture_contract`; P-17 supplies product
placement `(0.52, 0.48, 0.23)` to `ground_offsets`; P-18 passes diameter
`0.46` to `neutral_core_contract`. These fixtures leave committed images
untouched. SHA pinning remains a separate earlier gate in the full identity
contract; the native pixel stages do not depend on a stale hash to detect
artwork changes.

### Layers of weight zero in the wallpaper drawing

The shared drawing skips the arcs' and the ring's grain where both weigh
nothing, which is most of the picture. The committed images and the 120 s
limit per image did not change. Each row changes that one condition,
`arc > 0 || ring > 0`, and was restored from a copy and seen green.

| Mutation | Check | Observed result |
| --- | --- | --- |
| P-20: `arc > 0` | product material probe; identity `capture_contract()` at 1920×1080 | red: `grey ring/stone arc missing at (0.55, 0)`; red: `native generated pixel drift` |
| P-21: `ring > 0` | the same two | red: `grey ring/stone arc missing at (0.72, 0)`; red: `native generated pixel drift` |
| P-22: `arc > 0.5 \|\| ring > 0.5` | the same two | the probe stays green, it samples no soft edge; red: `native generated pixel drift` |

### Lossless native PNG file budget

The two original 4K material captures were 6,930,410 and 6,929,379 bytes.
The new identity size stage failed on the product 4K capture before the
encoding repair. It checks the 5 MiB ceiling independently for committed
assets and every freshly generated PNG. Hash pinning, native dimensions
and exact decoded RGB comparisons remain unchanged.

Qt's shared capture now supplies temporary eight-bit RGB PPM to the product
entry point. That entry point writes unfiltered RGB PNG with zlib level 9;
the pool still uses its original PNG path. The configuration stage intercepts
the shared capture, supplies known RGB pixels and checks the actual encoded
PNG. It also supplies wrong dimensions, a missing byte and an extra byte:
all must be refused before encoding. Before implementation, that stage
failed with `invalid PNG capture` because the old wrapper did not encode RGB.

| Mutation | Check | Observed result |
| --- | --- | --- |
| P-20: insert a valid `tEXt` chunk with 5 MiB of padding before `IEND` in a copied native PNG; retain every pixel and a valid CRC | identity `file_budget_contract()`; independently decode and compare the unchanged RGB | red: `identity PNG exceeds 5 MiB`; restored green |
| P-21: remove the native PPM header and payload-length refusal from the product renderer | identity `configuration_contract()` with invalid RGB captures | red: `product accepted invalid native RGB capture`; restored green |

Both mutated files were copied before modification and restored from their
saved copies. P-20 uses a copy of the 1920×1080 product PNG; build the padding
as PNG `tEXt` type plus `padding\0`, 5 MiB of `x` bytes and its CRC, preceded
by the four-byte payload length. P-21 removes only the condition and its
`unexpected native RGB capture` exception, leaving capture and encoding in
place. No check, size ceiling or pixel requirement is weakened.

## Product display name

`tests/product_display_name_contract.py` tokenizes QML string literals,
executes every discovered CLI help parser and the version banner, parses
Ansible deployment data, records real notification argv, and executes the
production name binding with Quickshell's real read-only process transport. The existing
Qt offscreen harness evaluates the bar, desktop, byline, key-sheet heading
and all six workspace titles at desktop and narrow sizes. Compositor
fixtures execute the real owner-bound focus selector on both backends.
No real compositor, notification service or host action is contacted.

For an individual stage, run from the repository root:

```python
import sys
sys.path.insert(0, "tests")
import product_display_name_contract as contract

contract.qml_strings()                 # QML string tokens, including escapes
contract.cli_contract()                # real parser tree and input refusals
contract.deployment_contract()         # parsed role and config data
contract.docs_contract("Sfere")
contract.notification_contract("Sfere")
contract.reader_contract()             # shared byte/path table, Python and Bash
contract.native_name_contract("Sfere")  # real byte transport, no host observations
contract.shell_contract("Sfere")        # evaluated presentation
contract.focus_contract()               # owner-bound compositor fixtures
```

Save the affected file before each source mutation and restore its exact
bytes afterward. Every red case below was executed separately, then the
same stage passed after restoration. PD-19 is an intentional green control:
a valid new shared value must reach every runtime consumer. Twenty-three broken
invariants were red; no unexpected green survivor occurred.

| ID | Mutation | Stage | Observed result |
| --- | --- | --- | --- |
| PD-01 | Replace the bar's `IdentityMark` text binding with `"HyperLab"` | QML | red: old product display string |
| PD-02 | Put `"HYPERLAB"` in the idle desktop label | QML | red: old product display string |
| PD-03 | Put `"Hyperlab · Control Center"` in a workspace title | QML | red: old product display string |
| PD-04 | Put `"HyperLab"` in the nested key-sheet group data | QML | red: old product display string |
| PD-05 | Hardcode `"Sfere"` in the bar instead of its shared binding | QML | red: product name duplicated outside shared input |
| PD-06 | Return ordinary argparse help without shared product formatting | CLI | red: CLI help uses old product name |
| PD-07 | Remove the product name from the version banner | CLI | red: CLI version banner drift |
| PD-08 | Change parser `prog` to `sferectl` | CLI | red: CLI command name changed |
| PD-09 | Change the configured Quickshell directory name to `sfere` | deployment | red: Quickshell config name changed |
| PD-10 | Change the rail namespace to `sfere-bar` | deployment | red: internal namespace changed |
| PD-11 | Hardcode notification `--app-name` as `HyperLab` | notification | red: wrong notification app name |
| PD-12 | Disable the CLI's file and parent symlink rejection | CLI | red: accepted redirected input |
| PD-13 | Replace strict shell parsing with ordinary JSON parsing and last-key-wins behavior | native name | red: duplicate name published as `B` instead of withheld |
| PD-14 | Restore the old product name in the README heading | docs | red: product heading missing |
| PD-15 | Change the shared byline to `by Someone` | shell | red: product byline drift |
| PD-16 | Put `"\u0048yperLab"` in the bar text | QML | red: decoded old product display string |
| PD-17 | Supply `Sfere` as the shell's invalid-input fallback | native name | red: invalid input published a default identity |
| PD-18 | Change the role's product source to a missing file | deployment | red: shared name not deployed exactly once |
| PD-19 | Change only the canonical name to `Example Name` | CLI, native name, shell, notification, focus | green control: all consumers use the changed value; restored green |
| PD-20 | Restore `HyperLab · ` as the adapter's focus prefix | focus | red: neither backend can focus the renamed workspace |
| PD-21 | Remove the notification banner-format guard | notification | red: notification defaulted after an invalid name read |
| PD-22 | Remove the key-sheet name binding in the launcher | shell | red: key-sheet name binding missing |
| PD-23 | Bypass the keyboard notification helper with a direct old-name notification | notification | red: old notification product string |
| PD-24 | Install the product input after the QML source instead of before it | deployment | red: product input installed after its consumers |

The complete product contract passed after restoring all source mutations.
Input fixtures also refuse missing, unreadable, malformed, duplicate and
redirected CLI input, missing/malformed/duplicate native input, and failed
or malformed CLI banners before notification or focus dispatch in that
initial implementation. The revised deployed-file cases below replace the
banner transport; PD-15 then referred to the QML-local byline. The physical Nitro and Predator presentation gates remain separate.


### Shared deployed identity and presentation regressions

The deployed file now carries both `name` and `byline`. Focus and notification
helpers validate it directly; CLI banners use only their own checkout. The
old PD-21 banner-guard mutation is superseded by PD-40's input-guard mutation.
The byline change that was rejected by PD-15 is now a valid shared-input
control (PD-41); consumer drift is rejected by PD-32. ADR 0059 explains the
narrow installed-session documentation exception and the deferred visible
surfaces, which remain open in the release roadmap.

Each case below was run separately against the revised contract, with exact
source bytes saved before mutation and restored before the green run. All
eighteen negative mutation cases were red and all restorations green. The two
valid shared-value changes stayed green across their listed consumers.

| ID | Mutation | Stage | Observed result |
| --- | --- | --- | --- |
| PD-25 | Read focus identity from `hyperlabctl --version` again | focus | red: stale CLI cannot select the owner's window on either backend; restored green |
| PD-26 | Read theme notification identity from the CLI banner again | notification | red: wrong application name with a stale CLI; restored green |
| PD-27 | Return 1 when the keyboard notification is withheld | operation | red: saved layout incorrectly reports failure; restored green |
| PD-28 | Return 1 when the theme notification is withheld | operation | red: successful theme body incorrectly reports failure; restored green |
| PD-29 | Return 1 after restoring the fallback bar when its notification is withheld | operation | red: restored fallback incorrectly reports failure; restored green |
| PD-30 | Load product identity during CLI module import | CLI entry point | red: missing product input escapes the normal exit-2 refusal boundary; restored green |
| PD-31 | Add an unlisted old-name command help literal | AST help source | red: new old-name help source; restored green |
| PD-32 | Hardcode the QML byline while changing only the shared byline | native FileView and shell | red: native byline differs from the shared input; restored green |
| PD-33 | Add a desktop label containing `"Hyper" + "Lab"` | QML tokens, then shell | tokens green as expected; evaluated desktop scan red; restored green |
| PD-34 | Split the old name in the bar's `Accessible.name` | QML tokens, then shell | tokens green as expected; evaluated accessibility scan red; restored green |
| PD-35 | Split the old name in the launcher's `Accessible.name` | QML tokens, then shell | tokens green as expected; evaluated accessibility scan red; restored green |
| PD-36 | Replace the README's installed session names with generic names | docs | red: README does not name installed sessions; restored green |
| PD-37 | Mark the remaining visible-surface migration complete | deferred inventory | red: visible migration is not open; restored green |
| PD-38 | Change a desktop entry's `Name=` without updating its inventory | parsed desktop entries | red: undocumented session name; restored green |
| PD-39 | Change the Waybar drawer tooltip without updating its inventory | parsed JSONC | red: undocumented fallback brand/tooltip; restored green |
| PD-40 | Bypass the notification reader's document-pattern guard | notification | red: invalid product input causes a notification; restored green |
| PD-41 | Change only the canonical byline to `by Example` | CLI, native FileView, shell, notification, focus | green control: all consumers accept the shared byline; restored green |
| PD-42 | Change only the canonical name to `Example Name` | CLI, native FileView, shell, notification, focus | green control: all consumers use the changed value; restored green |
| PD-43 | Bypass the keyboard helper with a direct old-name notification | notification source and argv | red: old notification product string; restored green |
| PD-44 | Remove the deployed reader's symlink refusal | notification | red: redirected name accepted; restored green |

The notification fixtures cover stale, failing and unavailable CLI stubs plus
missing, nonregular, redirected, malformed and duplicate product documents.
They also reject overlong bylines, NUL bytes and extra document lines. The
operation fixtures execute the real keyboard script and the real theme and
fallback-bar function bodies with inert actuation. No notification is sent
when the name is missing, stderr reports it, and completed operations succeed.
The CLI fixture runs the actual entry point against missing, malformed and
redirected product inputs and requires exit 2, `hyperlabctl:` and no traceback.

### Display-only CLI input and complete deferral inventory

Identity is now loaded only by help/version presentation. The copied real
entry point must run `panic status` against an empty isolated runtime directory
with missing, malformed, duplicate, accented or symlinked identity input.
For each input, root help, nested panic help and version must still refuse
with exit 2, the usual diagnostic and no traceback. No emergency stop is
engaged and no live runtime state is read by these fixtures.

The deferred-surface check requires every inventoried file in ADR 0059 and
specifically in the open roadmap item. An AST scan inventories old-name
`Refused(...)` literals from the machine-action bridge. The Bash-reader
stage compares all four extracted `product_name()` bodies and exercises
parent-directory symlink refusal for each. Notification fixtures also refuse
a redirected parent before dispatch.

Each case below was backed up, mutated, checked red, restored byte-for-byte
and checked green. All seven negative cases failed as predicted; PD-49 was
checked independently through both structure and notification behavior.

| ID | Mutation | Stage | Observed result |
| --- | --- | --- | --- |
| PD-45 | Remove `privatestack-operation.py` from the open roadmap item | deferred inventory | red: operation surface omitted from open roadmap item; restored green |
| PD-46 | Remove one old-name bridge refusal from ADR 0059 | AST refusal inventory | red: bridge refusal omitted from ADR inventory; restored green |
| PD-47 | Read identity in `build_parser()` again | CLI entry point | red: missing display input blocks emergency-stop status dispatch; restored green |
| PD-48 | Change one character in the Waybar reader's document pattern | Bash reader equality | red: product readers differ; restored green |
| PD-49 | Replace the theme reader's parent loop with leaf-only symlink refusal | Bash equality and notification argv | both red: reader drift and notification accepts redirected parent; both restored green |
| PD-50 | Make the same leaf-only change in all four Bash readers | Bash parent refusal | equality stays green as expected, runtime refusal red: adapter reader accepts redirected parent; restored green |
| PD-51 | Add an unlisted old-name `Refused(...)` literal to the machine bridge | AST refusal inventory | red: new old-name bridge refusal outside inventory; restored green |

The display-only behavior supersedes the previous whole-parser refusal;
ADR 0059 explains why emergency stop cannot depend on cosmetic identity.

### Shared reader edges and known deferred surfaces

One byte/path fixture table now drives the CLI reader, all four Bash readers
and the native Quickshell bridge transport. It includes valid LF, CRLF and
no-newline documents, a changed identity, accented words, lone CR, extra lines,
NUL, duplicate/missing/null/long fields, redirected leaves and parents,
nonregular files, missing paths and zero-mode files. Bash runs every case in
C and each installed UTF-8 locale. The native fixture also withholds valid
output from a failed bridge and handles a missing bridge. The fixed adapter
route also runs with an invalid compositor backend and refuses extra arguments.
Document-mode output must preserve the exact validated bytes.

The deferred inventory is known at `233b046`, not exhaustive. Its contract
now checks the host lock template, shell-action stderr, provisioning, Gaming
Mode, session failure and guest lock/Ly files. It parses lock label blocks,
the guest task YAML and the guest lock-label function; an AST scan checks all
five old-name shell-action stderr prefixes.

Each target below was copied before mutation, restored byte-for-byte, and its
stage rerun green. PD-01 was repeated: restoring the old bar label was red.
PD-62 intentionally records a surviving mutation under the unprivileged test
identity; it is not evidence of a root-runtime refusal.

| ID | Mutation | Stage | Observed result |
| --- | --- | --- | --- |
| PD-52 | Remove `hyprlock.conf.j2` from the open roadmap item | deferred inventory | red: lock surface omitted; restored green |
| PD-53 | Remove `privatestack-shell-actions.py` from the open roadmap item | deferred inventory | red: shell-action surface omitted; restored green |
| PD-54 | Add an unlisted old-name `print(..., file=sys.stderr)` to the shell-action bridge | AST stderr inventory | red: new old-name shell stderr outside inventory; restored green |
| PD-55 | Change the deferred host lock subtitle | parsed lock labels | red: host lock labels changed without updating inventory; restored green |
| PD-56 | Change a guest lock-label fallback | guest function AST | red: guest lock labels changed without updating inventory; restored green |
| PD-57 | Change guest Ly `initial_info_text` | parsed task YAML | red: guest Ly text changed without updating inventory; restored green |
| PD-58 | Restore Python universal-newline translation | shared reader table | red: CLI accepts lone CR; restored green |
| PD-59 | Remove the function-local C locale from all four Bash readers | shared reader table | reader equality green as expected; runtime red: accented name accepted under `en_US.utf8`; restored green |
| PD-60 | Remove the adapter identity reader's parent/leaf symlink guard | native shared table | red: redirected identity published; restored green |
| PD-61 | Publish the native child buffer regardless of exit status | native failed-child fixture | red: failed transport published an identity; restored green |
| PD-62 | Remove the explicit readable-mode guard from all four Bash readers | shared reader table, equality and native bridge | green: this user's kernel read still refuses the zero-mode file; restored green; root-runtime behavior not established |
| PD-63 | Add a newline to document-mode output in all four readers | shared document bytes | red: validated identity bytes changed; restored green |
| PD-64 | Detect the compositor before the fixed identity route | native bridge with invalid backend | red: valid identity unavailable without a compositor; restored green |
| PD-65 | Remove the fixed identity route's argument-count guard | real adapter argv | red: caller-supplied path accepted; restored green |

The native bridge cases execute the real adapter while the existing
provenance restrictions remain unchanged. PD-62 kept both reader
equality and every unprivileged refusal case green, because kernel permission
checks still deny the zero-mode document to this user.

### Host login, guest presentation and locale coverage

The deferred inventory baseline is now `db7c99b`. The contract scans both
host and guest QML recursively, with exactly one existing guest idle fallback
pinned to its original file. It parses host Ly defaults and all repository
desktop sources (including the guest template), requiring complete inventory
coverage and exact Name/Comment values. Shell printf formats and the root
Gaming Mode parser description are pinned, as are their documentation entries.

The previous reader fixture passed with locale discovery limited to
C/C.utf8/POSIX. It now refuses that environment and requires a non-C UTF-8
locale whose unguarded Bash ranges actually accept the accented control.
PD-59 was repeated: identical readers without their local C setting still
pass the equality check, but reject parity under `en_US.utf8` by accepting
the accented input. No root execution is claimed: PD-62 remains the recorded
normal-user survivor, and ADR 0059 labels the stronger behavior intended and
unverified.

Each file was copied before mutation and restored byte-for-byte; the extra
desktop source was copied from a saved fixture and removed after the check.
Locale discovery and control mutations use inert executables in a temporary
PATH. All restored stages were green.

| ID | Mutation | Stage | Observed result |
| --- | --- | --- | --- |
| PD-66 | Remove `roles/host_desktop_sway/defaults/main.yml` from the open roadmap item | deferred inventory | red: host login surface omitted; restored green |
| PD-67 | Add `text: "HyperLab"` to guest `UiText.qml` | recursive QML strings | red: old product display string; restored green |
| PD-68 | Copy the allowed `HYPERLAB WORKSTATION` label into guest `UiText.qml` | scoped QML exception | red: old product display string outside its pinned file; restored green |
| PD-69 | Change host Ly `box_title` | parsed defaults YAML | red: deferred host Ly gate text changed; restored green |
| PD-70 | Change the guest desktop template's Name | parsed desktop entries | red: undocumented greeter/application name or comment; restored green |
| PD-71 | Change the guest desktop template's Comment | parsed desktop entries | red: undocumented greeter/application name or comment; restored green |
| PD-72 | Add an unlisted desktop source | desktop inventory coverage | red: inventory differs from repository sources; restored green |
| PD-73 | Change the keyboard compositor-rejection printf format | parsed shell tokens | red: deferred helper printf changed; restored green |
| PD-74 | Change the root Gaming Mode argparse description | parser AST | red: deferred root Gaming Mode help changed; restored green |
| PD-75 | Change the guest NVIDIA readiness printf format | parsed shell tokens | red: deferred helper printf changed; restored green |
| PD-76 | Limit locale discovery to C/C.utf8/POSIX | shared reader table prerequisites | red: non-C UTF-8 locale required; restored green |
| PD-77 | Replace the pinned guest idle fallback | recursive QML strings | red: deferred QML label changed; restored green |
| PD-78 | Remove the guest desktop QML input | QML input coverage | red: host/guest presentation input missing; restored green |
| PD-79 | Discover a language locale but make its unguarded Bash control refuse the accented word | widening control | red: installed language locales do not exercise Bash range widening; restored green |

## External Machine visibility and identity (ADR 0060)

For each mutation, first copy the named target to a private backup and set
`backup` to that copy. Run `python tests/external_machine_visibility_contract.py`
after the break: it must fail for the reason below. Restore with
`cp "$backup" TARGET` and rerun the same check: it must pass. These mutations
were each observed red and restored green, using real QML and GTK builders
with the shared seven-domain fixture. No lifecycle action is executed.

### External 1: Native external identity uses DEV

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml'"'"'); s = p.read_text(); assert s.count('"'"'border.color: stage.theme.textPrimary'"'"') == 1; p.write_text(s.replace('"'"'border.color: stage.theme.textPrimary'"'"', '"'"'border.color: stage.theme.provenanceColor("dev")'"'"', 1))'`
- Red: `native external identity borrowed a colour or fill`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`; the same contract turns green.

### External 2: GTK external identity uses DEV

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'        # other domain (a leftover generated one included) is not review.\n        if not self.model.is_product_domain(domain):\n            return "external"\n'"'"') == 1; p.write_text(s.replace('"'"'        # other domain (a leftover generated one included) is not review.\n        if not self.model.is_product_domain(domain):\n            return "external"\n'"'"', '"'"'        # other domain (a leftover generated one included) is not review.\n        if not self.model.is_product_domain(domain):\n            return "dev"\n'"'"', 1))'`
- Red: `GTK assigned trust without a reviewed spec`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 3: Session omits external running

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/ControlCenterView.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/ControlCenterView.qml'"'"'); s = p.read_text(); assert s.count('"'"'        view.shellState.runningMachinesSummary'"'"') == 1; p.write_text(s.replace('"'"'        view.shellState.runningMachinesSummary'"'"', '"'"'        view.shellState.managedMachinesRunning + " managed running"'"'"', 1))'`
- Red: `Session omitted the external running count`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/ControlCenterView.qml`; the same contract turns green.

### External 4: Machines hides external domains

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml'"'"'); s = p.read_text(); assert s.count('"'"'                    model: stage.filteredOutside'"'"') == 1; p.write_text(s.replace('"'"'                    model: stage.filteredOutside'"'"', '"'"'                    model: []'"'"', 1))'`
- Red: `an external domain is missing from Machines`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`; the same contract turns green.

### External 5: Running totals use only product state

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml'"'"'); s = p.read_text(); assert s.count('"'"'state.observedDomains.filter(row => row.state === "running").length'"'"') == 1; p.write_text(s.replace('"'"'state.observedDomains.filter(row => row.state === "running").length'"'"', '"'"'state.machines.filter(row => row.state === "running").length'"'"', 1))'`
- Red: `running counts omitted or misclassified the external domain`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`; the same contract turns green.

### External 6: Raw inventory accepts duplicate names

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml'"'"'); s = p.read_text(); assert s.count('"'"'            || !state.uniqueMachineNames(parsed.machines)\n        ) {\n            state.observedDomains'"'"') == 1; p.write_text(s.replace('"'"'            || !state.uniqueMachineNames(parsed.machines)\n        ) {\n            state.observedDomains'"'"', '"'"'        ) {\n            state.observedDomains'"'"', 1))'`
- Red: `duplicated raw domain names were accepted`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`; the same contract turns green.

### External 7: Native external row gains activation

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml'"'"'); s = p.read_text(); assert s.count('"'"'                        readonly property string lifecycle: modelData.lifecycle'"'"') == 1; p.write_text(s.replace('"'"'                        readonly property string lifecycle: modelData.lifecycle'"'"', '"'"'                        readonly property string lifecycle: modelData.lifecycle\n                        signal activated()'"'"', 1))'`
- Red: `a native external row acquired an action`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`; the same contract turns green.

### External 8: GTK accepts duplicate specs

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'return matches[0] if len(matches) == 1 else None'"'"') == 1; p.write_text(s.replace('"'"'return matches[0] if len(matches) == 1 else None'"'"', '"'"'return matches[0] if matches else None'"'"', 1))'`
- Red: `GTK accepted duplicate specs`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 9: GTK ignores observed interface drift

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'                and networks and all(network == profile for network in networks)'"'"') == 1; p.write_text(s.replace('"'"'                and networks and all(network == profile for network in networks)'"'"', '"'"'                '"'"', 1))'`
- Red: `GTK classified drifting provenance`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 10: GTK drawer borrows attachment colour

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'        identity = self._domain_for_vm(domain)\n        row.add_css_class'"'"') == 1; p.write_text(s.replace('"'"'        identity = self._domain_for_vm(domain)\n        row.add_css_class'"'"', '"'"'        identity = str(domain.get("network") or "dev")\n        row.add_css_class'"'"', 1))'`
- Red: `GTK drawer lost its external identity`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 11: GTK running inventory omits external

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'if str(item.get("state", "")).lower() == "running"]'"'"') == 1; p.write_text(s.replace('"'"'if str(item.get("state", "")).lower() == "running"]'"'"', '"'"'if str(item.get("state", "")).lower() == "running" and item.get("product_managed") is True]'"'"', 1))'`
- Red: `len(window.model.running_domains) == 1`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 12: GTK external outline gains fill

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'.external-outline {\n    background: transparent;'"'"') == 1; p.write_text(s.replace('"'"'.external-outline {\n    background: transparent;'"'"', '"'"'.external-outline {\n    background: @hl_dom_dev;'"'"', 1))'`
- Red: `GTK filled the external identity`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 13: External lifecycle changes to permanent

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml'"'"'); s = p.read_text(); assert s.count('"'"'                "lifecycle": state.machinesAvailable ? "external" : "unknown"'"'"') == 1; p.write_text(s.replace('"'"'                "lifecycle": state.machinesAvailable ? "external" : "unknown"'"'"', '"'"'                "lifecycle": state.machinesAvailable ? "permanent" : "unknown"'"'"', 1))'`
- Red: `a read-only row has the wrong membership lifecycle`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`; the same contract turns green.

### External 14: Stale counts look current

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml'"'"'); s = p.read_text(); assert s.count('"'"'const prefix = stale ? "Last observed: " : "";'"'"') == 1; p.write_text(s.replace('"'"'const prefix = stale ? "Last observed: " : "";'"'"', '"'"'const prefix = "";'"'"', 1))'`
- Red: `a stale running count was presented as current`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`; the same contract turns green.

### External 15: Empty registry hides raw inventory

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml'"'"'); s = p.read_text(); assert s.count('"'"'    readonly property var outsideDomains: {'"'"') == 1; p.write_text(s.replace('"'"'    readonly property var outsideDomains: {'"'"', '"'"'    readonly property var outsideDomains: {\n        if (state.machines.length === 0) return [];'"'"', 1))'`
- Red: `an empty product registry hid libvirt domains`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`; the same contract turns green.

### External 16: Product inventory accepts duplicate names

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml'"'"'); s = p.read_text(); assert s.count('"'"'            || !state.uniqueMachineNames(parsed.machines)\n        ) {\n            state.machines'"'"') == 1; p.write_text(s.replace('"'"'            || !state.uniqueMachineNames(parsed.machines)\n        ) {\n            state.machines'"'"', '"'"'        ) {\n            state.machines'"'"', 1))'`
- Red: `duplicated product names were accepted`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`; the same contract turns green.

### External 17: Diagnostics omits external running

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/DiagnosticsView.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/DiagnosticsView.qml'"'"'); s = p.read_text(); assert s.count('"'"'                        value: view.shellState.runningMachinesSummary'"'"') == 1; p.write_text(s.replace('"'"'                        value: view.shellState.runningMachinesSummary'"'"', '"'"'                        value: String(view.shellState.managedMachinesRunning)'"'"', 1))'`
- Red: `Diagnostics omitted the external running count`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/DiagnosticsView.qml`; the same contract turns green.

### External 18: GTK trusts orphaned product metadata

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'return names is not None and domain.get("name") in names'"'"') == 1; p.write_text(s.replace('"'"'return names is not None and domain.get("name") in names'"'"', '"'"'return domain.get("product_managed") is True'"'"', 1))'`
- Red: `GTK adopted an orphan metadata flag`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 19: GTK accepts duplicate product names

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'return names if len(names) == len(rows) else None'"'"') == 1; p.write_text(s.replace('"'"'return names if len(names) == len(rows) else None'"'"', '"'"'return names'"'"', 1))'`
- Red: `GTK accepted ambiguous product membership`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 20: GTK misgroups unclassified product Machines

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'(("unclassified" if self._domain_for_vm(vm) == "external"'"'"') == 1; p.write_text(s.replace('"'"'(("unclassified" if self._domain_for_vm(vm) == "external"'"'"', '"'"'(("external" if self._domain_for_vm(vm) == "external"'"'"', 1))'`
- Red: `GTK lost its unclassified product group`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 21: GTK failed runtime read claims zero

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'return "Running inventory unavailable"'"'"') == 1; p.write_text(s.replace('"'"'return "Running inventory unavailable"'"'"', '"'"'return "0 managed running · 0 external running"'"'"', 1))'`
- Red: `window.model.running_summary == "Running inventory unavailable"`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 22: GTK refresh omits product registry

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'"product_inventory": lambda: run_cli_json("machine", "inventory")'"'"') == 1; p.write_text(s.replace('"'"'"product_inventory": lambda: run_cli_json("machine", "inventory")'"'"', '"'"'"product_inventory": lambda: {}'"'"', 1))'`
- Red: `GTK refresh does not read product inventory`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 23: Native failed runtime read claims zero

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml'"'"'); s = p.read_text(); assert s.count('"'"'return "Running inventory unavailable"'"'"') == 1; p.write_text(s.replace('"'"'return "Running inventory unavailable"'"'"', '"'"'return "0 machines running"'"'"', 1))'`
- Red: `an unavailable raw inventory claimed a running count`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`; the same contract turns green.

### External 24: Native counts unreadable runtime state

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml'"'"'); s = p.read_text(); assert s.count('"'"'if (state.observedDomains.some(row => row.state === "unknown"))'"'"') == 1; p.write_text(s.replace('"'"'if (state.observedDomains.some(row => row.state === "unknown"))'"'"', '"'"'if (false)'"'"', 1))'`
- Red: `an unreadable external state claimed a complete running count`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`; the same contract turns green.

### External 25: GTK counts unreadable runtime state

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'if any(item.get("state", "unknown") == "unknown" for item in self.domains):'"'"') == 1; p.write_text(s.replace('"'"'if any(item.get("state", "unknown") == "unknown" for item in self.domains):'"'"', '"'"'if False:'"'"', 1))'`
- Red: `GTK counted an unreadable state as stopped`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 26: GTK labels unreadable state stopped

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'state = text_label("STOPPED" if domain.get("state") == "shut off" else str(domain.get("state") or "unknown").upper(),'"'"') == 1; p.write_text(s.replace('"'"'state = text_label("STOPPED" if domain.get("state") == "shut off" else str(domain.get("state") or "unknown").upper(),'"'"', '"'"'state = text_label("STOPPED" if domain.get("state") in {"shut off", "unknown"} else str(domain.get("state") or "unknown").upper(),'"'"', 1))'`
- Red: `GTK rendered an unreadable state as stopped`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### Membership uncertainty, creation guidance and confirmation coverage

The following mutations use the same backup, check and restore procedure.

### External 27: Native unavailable heading claims Not managed

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml'"'"'); s = p.read_text(); assert s.count('"'"'label: stage.inventoryAvailable\n                        ? "Not managed" : "Observed domains · membership unavailable"'"'"') == 1; p.write_text(s.replace('"'"'label: stage.inventoryAvailable\n                        ? "Not managed" : "Observed domains · membership unavailable"'"'"', '"'"'label: "Not managed"'"'"', 1))'`
- Red: `unavailable membership defaulted to Not managed`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`; the same contract turns green.

### External 28: Native unavailable lifecycle claims external

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml'"'"'); s = p.read_text(); assert s.count('"'"'"lifecycle": state.machinesAvailable ? "external" : "unknown"'"'"') == 1; p.write_text(s.replace('"'"'"lifecycle": state.machinesAvailable ? "external" : "unknown"'"'"', '"'"'"lifecycle": "external"'"'"', 1))'`
- Red: `unavailable membership defaulted to external lifecycle`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`; the same contract turns green.

### External 29: GTK unavailable grouping claims Not managed

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'"unknown" if self.model.product_names is None else\n                            (("unclassified"'"'"') == 1; p.write_text(s.replace('"'"'"unknown" if self.model.product_names is None else\n                            (("unclassified"'"'"', '"'"'"external" if self.model.product_names is None else\n                            (("unclassified"'"'"', 1))'`
- Red: `GTK unavailable membership defaulted to Not managed`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 30: GTK unavailable detail lifecycle claims external

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'if self.model.product_names is None:\n            return "unknown"'"'"') == 1; p.write_text(s.replace('"'"'if self.model.product_names is None:\n            return "unknown"'"'"', '"'"'if self.model.product_names is None:\n            return "external"'"'"', 1))'`
- Red: `GTK unavailable membership defaulted to external detail lifecycle`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 31: GTK external header dot uses DEV

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'dot.add_css_class("domain-dot-%s" % domain_id if domain_id in DOMAIN_META else "external-outline")'"'"') == 1; p.write_text(s.replace('"'"'dot.add_css_class("domain-dot-%s" % domain_id if domain_id in DOMAIN_META else "external-outline")'"'"', '"'"'dot.add_css_class("domain-dot-dev")'"'"', 1))'`
- Red: `GTK external group header borrowed a trust colour`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 32: Power-off consequence omits external running

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/ControlCenterView.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/ControlCenterView.qml'"'"'); s = p.read_text(); assert s.count('"'"'+ "host. " + view.runningSummary;'"'"') == 1; p.write_text(s.replace('"'"'+ "host. " + view.runningSummary;'"'"', '"'"'+ "host. " + view.shellState.managedMachinesRunning + " managed running";'"'"', 1))'`
- Red: `a session confirmation consequence omitted the external running count`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/ControlCenterView.qml`; the same contract turns green.

### External 33: External domains hide first-Machine guidance

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml'"'"'); s = p.read_text(); assert s.count('"'"'visible: stage.inventoryAvailable && stage.shellState.machines.length === 0'"'"') == 1; p.write_text(s.replace('"'"'visible: stage.inventoryAvailable && stage.shellState.machines.length === 0'"'"', '"'"'visible: stage.inventoryAvailable && stage.total === 0'"'"', 1))'`
- Red: `an empty registry with external domains lost first-Machine guidance`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`; the same contract turns green.

### External 34: Empty guidance always claims domains below

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml'"'"'); s = p.read_text(); assert s.count('"'"'+ (stage.shellState.outsideDomains.length > 0\n                            ? " Other libvirt domains appear below as Not managed." : "")'"'"') == 1; p.write_text(s.replace('"'"'+ (stage.shellState.outsideDomains.length > 0\n                            ? " Other libvirt domains appear below as Not managed." : "")'"'"', '"'"'+ " Other libvirt domains appear below as Not managed."'"'"', 1))'`
- Red: `empty guidance claims domains appear below when none exist`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`; the same contract turns green.

### External 35: Native unavailable description claims external

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml'"'"'); s = p.read_text(); assert s.count('"'"'(stage.inventoryAvailable ? "lifecycle external" : "membership unknown")'"'"') == 1; p.write_text(s.replace('"'"'(stage.inventoryAvailable ? "lifecycle external" : "membership unknown")'"'"', '"'"'"lifecycle external"'"'"', 1))'`
- Red: `unavailable group description claimed external membership`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`; the same contract turns green.

### External 36: Native unavailable row caption claims external

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml'"'"'); s = p.read_text(); assert s.count('"'"'(stage.inventoryAvailable ? "external" : "membership unknown")\n                                    + " · "'"'"') == 1; p.write_text(s.replace('"'"'(stage.inventoryAvailable ? "external" : "membership unknown")\n                                    + " · "'"'"', '"'"'"external"\n                                    + " · "'"'"', 1))'`
- Red: `a read-only row has the wrong membership caption`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`; the same contract turns green.

### External 37: GTK unavailable tile caption claims external

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'lifecycle = "membership unknown" if self.model.product_names is None else self._lifecycle_for_vm(domain)'"'"') == 1; p.write_text(s.replace('"'"'lifecycle = "membership unknown" if self.model.product_names is None else self._lifecycle_for_vm(domain)'"'"', '"'"'lifecycle = "external" if self.model.product_names is None else self._lifecycle_for_vm(domain)'"'"', 1))'`
- Red: `GTK unavailable membership defaulted to external row lifecycle`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 38: GTK unavailable drawer caption claims external

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'"membership unknown" if self.model.product_names is None else self._lifecycle_for_vm(domain),'"'"') == 1; p.write_text(s.replace('"'"'"membership unknown" if self.model.product_names is None else self._lifecycle_for_vm(domain),'"'"', '"'"'"external" if self.model.product_names is None else self._lifecycle_for_vm(domain),'"'"', 1))'`
- Red: `GTK unavailable membership defaulted to external row lifecycle`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 39: Diagnostics unavailable heading claims outside product inventory

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/DiagnosticsView.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/DiagnosticsView.qml'"'"'); s = p.read_text(); assert s.count('"'"'label: view.shellState.machinesAvailable\n                    ? "Outside the product inventory" : "Observed domains · membership unavailable"'"'"') == 1; p.write_text(s.replace('"'"'label: view.shellState.machinesAvailable\n                    ? "Outside the product inventory" : "Observed domains · membership unavailable"'"'"', '"'"'label: "Outside the product inventory"'"'"', 1))'`
- Red: `Diagnostics defaulted unavailable membership to outside product inventory`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/DiagnosticsView.qml`; the same contract turns green.

### External 40: Diagnostics infers a kind without membership

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml'"'"'); s = p.read_text(); assert s.count('"'"'        if (!state.machinesAvailable)\n            return "Membership unknown";\n\n'"'"') == 1; p.write_text(s.replace('"'"'        if (!state.machinesAvailable)\n            return "Membership unknown";\n\n'"'"', '"'"''"'"', 1))'`
- Red: `Diagnostics inferred membership without the registry`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`; the same contract turns green.

### Review round: bar, segments, wording and partial totals

The following mutations use the same backup, check and restore procedure.

### External 41: Waybar VM pill reads only the product inventory

- Target: `roles/host_desktop_sway/files/waybar.jsonc`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/waybar.jsonc'"'"'); s = p.read_text(); assert s.count('"'"'"exec": "/usr/local/bin/privatestack-hyperlab diagnostics-domains",'"'"') == 1; p.write_text(s.replace('"'"'"exec": "/usr/local/bin/privatestack-hyperlab diagnostics-domains",'"'"', '"'"'"exec": "/usr/local/bin/privatestack-hyperlab vms",'"'"', 1))'`
- Red: `the VM pill does not read every libvirt domain`. `python tests/hyperlabctl_contract.py`
  also fails: `every pill asks for a field the CLI knows`, because the bridge
  routes `vms` to `machine inventory --json`, and the unprivileged
  `tests/render.yml` invariant on `render_hyper_fields` fails too.
- Restore: `cp "$backup" roles/host_desktop_sway/files/waybar.jsonc`; the same contract turns green.

### External 42: GTK segment counts identity instead of attachment

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'        return [vm for vm in self.model.domains\n                if isinstance(vm.get("networks"), list) and domain_id in vm["networks"]]'"'"') == 1; p.write_text(s.replace('"'"'        return [vm for vm in self.model.domains\n                if isinstance(vm.get("networks"), list) and domain_id in vm["networks"]]'"'"', '"'"'        return [vm for vm in self.model.domains if self._domain_for_vm(vm) == domain_id]'"'"', 1))'`
- Red: `GTK DEV segment lost a domain attached to its network`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 43: GTK segment colours an attached external domain

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'"domain-badge-%s" % identity if identity == domain_id else "external-outline",'"'"') == 1; p.write_text(s.replace('"'"'"domain-badge-%s" % identity if identity == domain_id else "external-outline",'"'"', '"'"'"domain-badge-%s" % domain_id,'"'"', 1))'`
- Red: `GTK DEV segment gave an attached external domain the segment colour`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 44: GTK labels a product Machine external

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'        return "unclassified"\n\n    def _mock_section_header'"'"') == 1; p.write_text(s.replace('"'"'        return "unclassified"\n\n    def _mock_section_header'"'"', '"'"'        return "external"\n\n    def _mock_section_header'"'"', 1))'`
- Red: `GTK called a product Machine external`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 45: GTK colours a non-product domain from a spec

- Target: `roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_sway/files/privatestack-hyperlab-domains.py'"'"'); s = p.read_text(); assert s.count('"'"'        # other domain (a leftover generated one included) is not review.\n        if not self.model.is_product_domain(domain):\n            return "external"\n'"'"') == 1; p.write_text(s.replace('"'"'        # other domain (a leftover generated one included) is not review.\n        if not self.model.is_product_domain(domain):\n            return "external"\n'"'"', '"'"'        # other domain (a leftover generated one included) is not review.\n'"'"', 1))'`
- Red: `GTK coloured a non-product domain`.
- Restore: `cp "$backup" roles/host_desktop_sway/files/privatestack-hyperlab-domains.py`; the same contract turns green.

### External 46: Native external row gains a tap handler

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml'"'"'); s = p.read_text(); assert s.count('"'"'                        border.color: stage.theme.textPrimary\n\n                        Column {'"'"') == 1; p.write_text(s.replace('"'"'                        border.color: stage.theme.textPrimary\n\n                        Column {'"'"', '"'"'                        border.color: stage.theme.textPrimary\n\n                        TapHandler { onTapped: stage.shellSurfaces.selectMachine(modelData.name) }\n\n                        Column {'"'"', 1))'`
- Red: `a native external row acquired an action`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`; the same contract turns green.

### External 47: Machines drops the stale product age

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml'"'"'); s = p.read_text(); assert s.count('"'"'\n        + (stage.inventoryState === "stale"\n            ? " · last observed "\n                + stage.shellState.observedAge(stage.shellState.machinesObservedAt)\n            : "")'"'"') == 1; p.write_text(s.replace('"'"'\n        + (stage.inventoryState === "stale"\n            ? " · last observed "\n                + stage.shellState.observedAge(stage.shellState.machinesObservedAt)\n            : "")'"'"', '"'"''"'"', 1))'`
- Red: `a stale product inventory lost its last observed age`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`; the same contract turns green.

### External 48: Machines presents a partial total as complete

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml'"'"'); s = p.read_text(); assert s.count('"'"': stage.shellState.machines.length + " managed · other domains unavailable")'"'"') == 1; p.write_text(s.replace('"'"': stage.shellState.machines.length + " managed · other domains unavailable")'"'"', '"'"': stage.total + " defined")'"'"', 1))'`
- Red: `Machines presented a partial total as every defined domain`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/MachineStage.qml`; the same contract turns green.

### External 49: Diagnostics presents a partial total as complete

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/DiagnosticsView.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/DiagnosticsView.qml'"'"'); s = p.read_text(); assert s.count('"'"': view.shellState.machines.length + " managed · other domains unavailable"'"'"') == 1; p.write_text(s.replace('"'"': view.shellState.machines.length + " managed · other domains unavailable"'"'"', '"'"': String(view.shellState.machines.length + view.shellState.outsideDomains.length)'"'"', 1))'`
- Red: `Diagnostics presented a partial total as every defined domain`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/DiagnosticsView.qml`; the same contract turns green.

### External 50: Native outside rows keep the CLI provenance

- Target: `roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`.
- Break: `python -c 'from pathlib import Path; p = Path('"'"'roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml'"'"'); s = p.read_text(); assert s.count('"'"'"provenance": "unclassified",'"'"') == 1; p.write_text(s.replace('"'"'"provenance": "unclassified",'"'"', '"'"'"provenance": row.provenance,'"'"', 1))'`
- Red: `a CLI provenance classified a domain outside the registry`.
- Restore: `cp "$backup" roles/host_desktop_common/files/quickshell/hyperlab/ShellState.qml`; the same contract turns green.

### External 51–56: Provider failure, runtime uncertainty and effective GTK styles

Run the block below from the repository root. Each case copies the affected
file before editing it, requires the predicted failure from
`python tests/external_machine_visibility_contract.py`, restores the copy,
and requires the same full contract to pass. No live inventory is consulted.

| ID | Break | Predicted red |
| --- | --- | --- |
| External 51 | Make `vm list` turn an unavailable domains provider into `[]` again | `vm list turned a domains-provider failure into a successful empty inventory` |
| External 52 | Remove Waybar's unknown-state branch | `the VM pill counted an unreadable state as stopped` |
| External 53 | Append `.external-outline { background: @hl_dom_dev; border: 1px solid @hl_dom_dev; }` | `GTK filled the external identity` |
| External 54 | Insert a more specific selected-hover border override before the safe external rule | `GTK external outline borrowed a host or domain colour` |
| External 55 | Append a DEV border-only override for `.external-outline` | `GTK external outline borrowed a host or domain colour` |
| External 56 | Append HOST text colour for `.external-outline` | `GTK external identity borrowed a text colour` |

All six were observed red, then green after restoring the saved source.
External 52 also made `host_quickshell_desktop_cockpit_contract.py` fail with
`unknown machine state became a complete running count`; restoration returned
it to green, including its known-state numeric-count control.
External 53 was first run with the former rule-merging check and stayed green:
that check ignored the separately named outline selector. The effective-style
check now asks GTK for each marker's background, border and text, across the
appearance palettes and normal, hover and selected states. External 54 confirms
that an earlier rule with higher specificity still overrides the later safe
rule. These checks need only the existing GTK introspection and private display;
they add no image-processing dependency.

```python
import ast
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def replace_once(source, old, new):
    assert source.count(old) == 1
    return source.replace(old, new, 1)


def append_css(source, rule):
    assignment = next(node for node in ast.parse(source).body
                      if isinstance(node, ast.Assign) and any(
                          isinstance(target, ast.Name) and target.id == "CSS"
                          for target in node.targets))
    lines = source.splitlines(keepends=True)
    lines.insert(assignment.value.end_lineno - 1, rule + "\n")
    return "".join(lines)


vm = Path("tools/hyperlabctl/hyperlabctl/commands/vm.py")
renderer = Path("tools/hyperlabctl/hyperlabctl/render.py")
gtk = Path("roles/host_desktop_sway/files/privatestack-hyperlab-domains.py")
cases = [
    (51, vm, lambda source: replace_once(source,
        '        domains = document.get("domains")\n'
        '        if not isinstance(domains, list):\n'
        '            raise Unavailable("Machine inventory unavailable; run hyperlabctl doctor")\n',
        '        domains = document.get("domains") or []\n'),
     "vm list turned a domains-provider failure"),
    (52, renderer, lambda source: replace_once(source,
        '        if any(domain["state"] == "unknown" for domain in domains):\n'
        '            text, state = "?/%d" % len(domains), "error"\n'
        '            tooltip += "\\nRunning state unknown"\n', ""),
     "the VM pill counted an unreadable state as stopped"),
    (53, gtk, lambda source: append_css(source,
        ".external-outline { background: @hl_dom_dev; border: 1px solid @hl_dom_dev; }"),
     "GTK filled the external identity"),
    (54, gtk, lambda source: replace_once(source,
        "/* Unclassified external identity:",
        ".vm-tile.vm-domain-external.selected:hover { border-color: @hl_dom_dev; }\n"
        "/* Unclassified external identity:"),
     "GTK external outline borrowed a host or domain colour"),
    (55, gtk, lambda source: append_css(source,
        ".external-outline { border-color: @hl_dom_dev; }"),
     "GTK external outline borrowed a host or domain colour"),
    (56, gtk, lambda source: append_css(source,
        ".external-outline { color: @hl_dom_host; }"),
     "GTK external identity borrowed a text colour"),
]
for number, path, mutate, predicted in cases:
    with tempfile.TemporaryDirectory(prefix="external-machine-mutation-") as directory:
        backup = Path(directory) / path.name
        shutil.copyfile(path, backup)
        try:
            path.write_text(mutate(path.read_text()))
            red = subprocess.run(
                [sys.executable, "tests/external_machine_visibility_contract.py"],
                text=True, capture_output=True, check=False,
            )
            assert red.returncode != 0 and predicted in red.stdout + red.stderr, (
                number, red.stdout, red.stderr,
            )
        finally:
            shutil.copyfile(backup, path)
        subprocess.run(
            [sys.executable, "tests/external_machine_visibility_contract.py"], check=True,
        )
```


### External 57–68: Fallback failure, totals, active states and neutral outlines

The following block uses the same backup, red, restore and green procedure as
External 51–56. All cases were observed red for the stated assertion and green
after restoration. Each runs the whole visibility contract with fake subprocess
results and libvirt facts, real QML and private GTK builders.

| ID | Break | Predicted red |
| --- | --- | --- |
| External 57 | Restore zero for a failed fallback read | `fallback bar turned a failed observation into zero` |
| External 58 | Always count GTK domains after a failed load | `GTK Overview turned a failed inventory into zero Detected VMs` |
| External 59 | Set the green palette's primary text to HOST | `native external outline borrowed a provenance colour including HOST` |
| External 60 | Exclude non-running active domains from native counts | `native summary counted an active external domain as stopped` |
| External 61 | Exclude non-running active domains from GTK counts | `GTK summary counted an active external domain as stopped` |
| External 62 | Remove the active-state Waybar contribution | `Waybar counted an active external domain as stopped` |
| External 63 | Require exactly one matching interface in GTK | `GTK rejected multiple interfaces on the reviewed network` |
| External 64 | Label active tile states STOPPED | `GTK labelled an active domain STOPPED` |
| External 65 | Label active drawer states STOPPED | `GTK labelled an active domain STOPPED` |
| External 66 | Discard a successful shared count in the fallback | `fallback bar lost the shared running/total or uncertainty` |
| External 67 | Accept any matching interface instead of every one | `GTK classified drifting provenance` |
| External 68 | Restore the secondary-text native border | `native external identity borrowed a colour or fill` |

A control changed only the green palette's `subtext` to HOST. The visibility
contract stayed green: external borders now use primary text, so secondary
text no longer controls that identity marker. External 59 mutates the token
the border actually uses, and is red. The contract compares every native
external border with every provenance colour, including HOST, in all palette
variants. The unrelated palette control is not claimed as a killed mutation.

```python
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def replace_once(source, old, new):
    assert source.count(old) == 1, old
    return source.replace(old, new, 1)


gtk = Path('roles/host_desktop_sway/files/privatestack-hyperlab-domains.py')
native = Path('roles/host_desktop_common/files/quickshell/hyperlab')
fallback = Path('roles/host_desktop_sway/files/privatestack-swaybar-status.py')
renderer = Path('tools/hyperlabctl/hyperlabctl/render.py')
cases = [
    (57, fallback, 'except json.JSONDecodeError:\n        return "VM ?"',
     'except json.JSONDecodeError:\n        return "VM 0"',
     'fallback bar turned a failed observation into zero'),
    (58, gtk, 'detected = "?" if any(error.startswith("domains:") for error in self.model.load_errors) else str(len(self.model.domains))',
     'detected = str(len(self.model.domains))',
     'GTK Overview turned a failed inventory into zero Detected VMs'),
    (59, Path('tools/palette/palette.yml'), "text: '#dcf3e4'", "text: '#8b949e'",
     'native external outline borrowed a provenance colour including HOST'),
    (60, native / 'ShellState.qml',
     'const active = row => ["running", "shut off", "crashed", "unknown"].indexOf(row.state) < 0;',
     'const active = row => false;',
     'native summary counted an active external domain as stopped'),
    (61, gtk, 'active = [item for item in self.domains\n                  if item.get("state", "unknown") not in {"running", "shut off", "crashed", "unknown"}]',
     'active = []', 'GTK summary counted an active external domain as stopped'),
    (62, renderer, '        if active:\n            text = "%d+%d/%d" % (len(running), len(active), len(domains))\n            tooltip += "\\n%d active (not running)" % len(active)\n',
     '', 'Waybar counted an active external domain as stopped'),
    (63, gtk, 'and networks and all(network == profile for network in networks)',
     'and networks == [profile]', 'GTK rejected multiple interfaces on the reviewed network'),
    (64, gtk, 'state = text_label("STOPPED" if domain.get("state") == "shut off" else str(domain.get("state") or "unknown").upper(),',
     'state = text_label("RUNNING" if running else "UNKNOWN" if domain.get("state", "unknown") == "unknown" else "STOPPED",',
     'GTK labelled an active domain STOPPED'),
    (65, gtk, '            "STOPPED" if domain.get("state") == "shut off" else str(domain.get("state") or "unknown").upper(),',
     '            "RUNNING" if running else "UNKNOWN" if domain.get("state", "unknown") == "unknown" else "STOPPED",',
     'GTK labelled an active domain STOPPED'),
    (66, fallback, 'return "VM " + payload["text"]', 'return "VM 0"',
     'fallback bar lost the shared running/total or uncertainty'),
    (67, gtk, 'all(network == profile for network in networks)',
     'any(network == profile for network in networks)', 'GTK classified drifting provenance'),
    (68, native / 'MachineStage.qml', 'border.color: stage.theme.textPrimary',
     'border.color: stage.theme.textSecondary', 'native external identity borrowed a colour or fill'),
]
for number, path, old, new, predicted in cases:
    with tempfile.TemporaryDirectory(prefix='external-machine-mutation-') as directory:
        backup = Path(directory) / path.name
        shutil.copyfile(path, backup)
        try:
            path.write_text(replace_once(path.read_text(), old, new))
            red = subprocess.run(
                [sys.executable, 'tests/external_machine_visibility_contract.py'],
                text=True, capture_output=True, check=False,
            )
            assert red.returncode != 0 and predicted in red.stdout + red.stderr, (
                number, red.stdout, red.stderr,
            )
        finally:
            shutil.copyfile(backup, path)
        subprocess.run(
            [sys.executable, 'tests/external_machine_visibility_contract.py'], check=True,
        )
```

### External 69–73: Fallback read budget, cadence and GTK neutral tokens

The fallback VM reader builds the full CLI document. Its command budget is
30 seconds and its refresh interval matches the Waybar VM pill, rather than
using the short timeout and fast polling of cheaper status fields. The GTK
probe also rejects a neutral text token equal to HOST or any domain colour.
It uses the production CSS provider priority above the user theme and verifies
the resolved neutral against the selected appearance.

| ID | Break | Predicted red |
| --- | --- | --- |
| External 69 | Restore the implicit 1.2-second fallback timeout | `fallback bar gives a full inventory read less than 30 seconds` |
| External 70 | Restore the fallback's 5-second inventory refresh | `fallback bar inventory refresh interval differs from Waybar` |
| External 71 | Set one GTK palette's neutral text token to HOST grey | `GTK external neutral token borrowed a host or domain colour` |
| External 72 | Set one GTK palette's neutral text token to DEV blue | `GTK external neutral token borrowed a host or domain colour` |
| External 73 | Load only the first GTK palette on every iteration | `GTK external style probe ignored its appearance palette` |

External 71 stayed green under the old contract. Adding only token comparisons
also stayed green when installed user CSS masked the fixture palettes. After
matching the production provider priority, all five mutations were observed
red for the stated assertion and green after exact restoration. No generated
palette changes are retained. These are fixture and configured-budget checks;
they do not establish live CLI latency or physical colour recognition.

```python
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def replace_once(source, old, new):
    assert source.count(old) == 1, old
    return source.replace(old, new, 1)


fallback = Path('roles/host_desktop_sway/files/privatestack-swaybar-status.py')
palette = Path('roles/host_desktop_sway/files/palette/green/hyperlab-palette-gtk.css')
contract = Path('tests/external_machine_visibility_contract.py')
cases = [
    (69, fallback,
     'run_text(["/usr/local/bin/hyperlabctl", "waybar", "--field", "vms"], timeout=30.0)',
     'run_text(["/usr/local/bin/hyperlabctl", "waybar", "--field", "vms"])',
     'fallback bar gives a full inventory read less than 30 seconds'),
    (70, fallback, 'VMS = TimedValue(30.0, read_vms, "VM ?")',
     'VMS = TimedValue(5.0, read_vms, "VM ?")',
     'fallback bar inventory refresh interval differs from Waybar'),
    (71, palette, '@define-color hl_text #dcf3e4;', '@define-color hl_text #8b949e;',
     'GTK external neutral token borrowed a host or domain colour'),
    (72, palette, '@define-color hl_text #dcf3e4;', '@define-color hl_text #5b8cff;',
     'GTK external neutral token borrowed a host or domain colour'),
    (73, contract, 'provider.load_from_data((palette.read_text() + "\\n" + source).encode())',
     'provider.load_from_data((palettes[0].read_text() + "\\n" + source).encode())',
     'GTK external style probe ignored its appearance palette'),
]
for number, path, old, new, predicted in cases:
    with tempfile.TemporaryDirectory(prefix='external-machine-mutation-') as directory:
        backup = Path(directory) / path.name
        shutil.copyfile(path, backup)
        try:
            path.write_text(replace_once(path.read_text(), old, new))
            red = subprocess.run(
                [sys.executable, 'tests/external_machine_visibility_contract.py'],
                text=True, capture_output=True, check=False,
            )
            assert red.returncode != 0 and predicted in red.stdout + red.stderr, (
                number, red.stdout, red.stderr,
            )
        finally:
            shutil.copyfile(backup, path)
        subprocess.run(
            [sys.executable, 'tests/external_machine_visibility_contract.py'], check=True,
        )
```

### External 74–75: Failed and readable-empty recovery Machines inventories

The provider-failure regression builds the real shared showcase used by the
drawer and overlay. A failed domains read must show an unavailable notice
instead of first-Machine guidance; a readable empty inventory keeps that
guidance. Both mutations were observed red for the predicted assertion and
green after exact restoration.

| ID | Break | Predicted red |
| --- | --- | --- |
| External 74 | Drop the domains-error guard and always show first-Machine guidance | `GTK Machines invited first-Machine creation after a failed inventory read` |
| External 75 | Always show the unavailable notice, even for a readable empty inventory | `GTK Machines lost the readable empty inventory guidance` |

```python
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

path = Path('roles/host_desktop_sway/files/privatestack-hyperlab-domains.py')
old = '''            message = ("Machine inventory unavailable · see Diagnostics"
                       if any(error.startswith("domains:") for error in self.model.load_errors)
                       else "No machines yet. Open Create to build the first one.")'''
cases = [
    (74, '            message = "No machines yet. Open Create to build the first one."',
     'GTK Machines invited first-Machine creation after a failed inventory read'),
    (75, '            message = "Machine inventory unavailable · see Diagnostics"',
     'GTK Machines lost the readable empty inventory guidance'),
]
for number, new, predicted in cases:
    with tempfile.TemporaryDirectory(prefix='external-machine-mutation-') as directory:
        backup = Path(directory) / path.name
        shutil.copyfile(path, backup)
        try:
            source = path.read_text()
            assert source.count(old) == 1, old
            path.write_text(source.replace(old, new, 1))
            red = subprocess.run(
                [sys.executable, 'tests/external_machine_visibility_contract.py'],
                text=True, capture_output=True, check=False,
            )
            assert red.returncode != 0 and predicted in red.stdout + red.stderr, (
                number, red.stdout, red.stderr,
            )
        finally:
            shutil.copyfile(backup, path)
        subprocess.run(
            [sys.executable, 'tests/external_machine_visibility_contract.py'], check=True,
        )
```

## Resident desktop updates after apply

`tests/shell_reload_after_apply_contract.py` parses the deployment wiring,
including the final post-unit reconciliation in `v1-host.yml`. It runs real
unprivileged Ansible copies and generation decisions in temporary fixtures,
without contacting a production host, user manager or desktop bus. It also
uses inert subprocesses to verify pausing, post-inspection launch prevention
and busy-child survival. GTK startup is executed with inert GTK objects to
check that the existing quit action remains connected.

Coverage includes every original observer command and interpreter form,
the provenance resolver's exact post-exec argv and parent, both directions
of clock correction, failed unchanged retries, a unit-only change followed
immediately by `changed=0`, unrelated helpers, check mode and already stale
residents. Invalid session transports and private checkpoints are refused.

For focused mutation replay load the contract with `runpy.run_path()` and
use a fresh `TemporaryDirectory` for every case. `deployment_contract()`
checks tasks and order; `review_regressions(module, directory)` checks the
resolver; `state_contract(module, directory)` checks generations, processes
and cgroups (prepare the resolver fixture with `review_regressions` first);
`checkpoint_contract`, `clock_step_contract` and `replacement_contract`
accept the same module/directory arguments. `refresh_contract(module)`
checks dispatch/failure paths, `runtime_contract(module, directory)` checks
session discovery and `gtk_transport_contract(module)` checks D-Bus.
Here `module` is `load_refresh()`. Save the source before each mutation,
restore exactly, then run the same focused stage green. Run the complete
contract after all sources are restored.

All 43 cases below were red at their focused stage, followed by a green
run with the saved bytes restored. The first V34 attempt survived: the
unsafe-policy test accidentally refused on a missing fake process before
reaching the policy assertion. The fixture was strengthened to provide
that process identity and raise immediately if unsafe policy reaches the
pause. V34 then failed at the intended guard; all cases were rerun. No
survivor is omitted. Checkpoint oversize and JSON-null regressions also
went red before their input refusals were added.

These replace age-based and whole-unit-restart mutations from the earlier
implementation, as explained in ADR 0061: N13's timestamp comparison and
R3/R10's `try-restart` checks describe mechanisms no longer used. Content
comparison, pinned signals, restart-policy checks and failure-before-save
replace them. Existing session, GTK transport and inactive-surface checks
remain in the complete contract.

| ID | Break | Focused stage | Observed red result |
| --- | --- | --- | --- |
| V1 | Reject the post-exec provenance resolver | review | `actual post-exec provenance resolver rejected` |
| V2 | Reject workspace-watch | state | `Shell refresh refused: shell child PIDs [45] are not read-only observers. Finish or close them, then reapply.` |
| V3 | Reject focused-window-watch | state | `Shell refresh refused: shell child PIDs [45] are not read-only observers. Finish or close them, then reapply.` |
| V4 | Accept arbitrary resolver arguments | review | `arbitrary resolver argv accepted` |
| V5 | Accept a resolver parent outside the shell | state | `foreign resolver parent accepted` |
| V6 | Accept duplicated checkout pointer lines | review | `duplicated checkout pointer accepted` |
| V7 | Omit the pinned SIGSTOP | replacement | `signal sequence resumes before termination or fails to resume refusal` |
| V8 | Inspect when only one thread has stopped | replacement | `not all shell threads were stopped before inspection` |
| V9 | Resume the shell before final termination | replacement | `signal sequence resumes before termination or fails to resume refusal` |
| V10 | Omit the final frozen cgroup inspection | replacement | `unsafe refresh sequence` |
| V11 | Omit daemon-reload | replacement | `final inspection did not prevent launches` |
| V12 | Ignore the installed generation | checkpoint | `clock step hides changed source` |
| V13 | Reuse a checkpoint from another boot | checkpoint | `different boot reused checkpoint` |
| V14 | Accept an older process across the checkpoint boundary | checkpoint | `reused PID accepted as recorded resident` |
| V15 | Match a reused PID without its start ticks | checkpoint | `reused PID accepted as recorded resident` |
| V16 | Follow a redirected checkpoint | checkpoint | `redirected checkpoint accepted` |
| V17 | Ignore duplicated checkpoint fields | checkpoint | `invalid checkpoint accepted` |
| V18 | Drop checkpoint locking | checkpoint | `concurrent reconciliation accepted` |
| V19 | Save a generation before refreshing successfully | refresh | `checkpoint was saved before the failed replacement` |
| V20 | Omit the installed unit from the generation | state | `service unit omitted from installed generation` |
| V21 | Ignore installed file contents | state | `service unit omitted from installed generation` |
| V22 | Hash live-watched features as source code | state | `live-watched features trigger shell restart` |
| V23 | Remove final post-unit reconciliation | deployment | `final reconciliation play must contain only the reviewed task` |
| V24 | Reconcile before the final unit deployment | deployment | `unit deployment is not followed by reconciliation` |
| V25 | Replace the final reviewed command | deployment | `final shell reconciliation differs from the reviewed deployment task` |
| V26 | Ignore descendant cgroups | state | `shell cgroup child would be killed` |
| V27 | Accept any direct shell child as an observer | state | `shell cgroup child would be killed` |
| V28 | Refuse a busy shell without bounded waiting | state | `busy shell refused without waiting for short work to finish` |
| V29 | Ignore pending unit daemon reload | refresh | `stale unit cache ignored` |
| V30 | Refresh an inactive service | refresh | `shell generation did not determine refresh` |
| V31 | Activate retirement for an absent GTK owner | refresh | `GTK generation did not determine retirement` |
| V32 | Skip the GTK owner exit wait | refresh | `resident owner retained after quit` |
| V33 | Report success without a new shell identity | replacement | `unchanged resident identity accepted` |
| V34 | Ignore the effective shell restart policy | replacement | `unsafe policy reached pause` |
| V35 | Accept oversized checkpoints | checkpoint | `oversized checkpoint accepted` |
| V36 | Skip the pinned process start identity check | replacement | `changed identity or already stopped shell accepted` |
| V37 | Accept an unreadable or public checkpoint | checkpoint | `public checkpoint accepted` |
| V38 | Accept JSON null as an initial checkpoint | checkpoint | `invalid checkpoint accepted` |
| V39 | Write shell code after its reconciliation | deployment | `shell config write has no subsequent resident-state reconciliation` |
| V40 | Condition reconciliation on changed copies | deployment | `reconciliation must retry unchanged copies and skip check mode` |
| V41 | Drop tagged QML reconciliation | deployment | `a tagged apply can install shell code without reconciliation` |
| V42 | Drop the configured desktop user | deployment | `refresh must run as the configured desktop user` |
| V43 | Treat SIGKILL as a successful service exit | replacement | `unsafe policy reached pause` |

The following earlier catalogue cases still apply. Their recorded outcomes
are from the preceding implementation round; they were not remutated in
this round. Their unmodified checks remain in the complete contract. Other
old cases map to V1-V43 or the retired age/notification/restart mechanisms.

| Earlier ID | Break | Stage | Earlier recorded result |
| --- | --- | --- | --- |
| N2 | Compare a unit path different from the deployed destination | deployment | red: installed freshness does not compare the deployed unit; restored green |
| N7 | Add a command absent from `ShellState.qml` to the observer list | state | red: observer-list equality; restored green |
| R6 | Follow a redirected runtime directory with `stat()` | runtime | red: redirected runtime accepted; restored green |
| R7 | Follow a redirected bus socket with `stat()` | runtime | red: redirected bus accepted; restored green |
| R9 | Remove the service probe's ten-second timeout | state | red: missing timeout in actual argv-call check; restored green |
| R11 | Remove `NO_AUTO_START` from the GTK owner query | GTK transport | red: actual D-Bus flags differ; restored green |
| R12 | Remove the entrypoint's shell dispatch | refresh | red: expected refresh once, called zero times; restored green |
| R13 | Enable the unit's file watcher | deployment | red: partial deployment can trigger a reload; restored green |
| R14 | Omit starting the authentication cancellation timer | GTK transport | red: expected timer start once, called zero times; restored green |

The complete restored contract and the repository battery must also pass.
These software checks do not establish a physical Nitro or Predator refresh.

### Observer generations and a pause without waits

The deployment stage now follows every observer copy through the common,
Sway and final v1 boundaries, and executes generation comparisons against
real temporary observer files and the validated checkout resolver. The
isolated Ansible fixture also changes only the compositor adapter: exactly
one shell refresh, then an immediate `changed=0` apply.

The replacement stage requires the bounded idle wait before pausing, then
one cgroup sample while paused. Instrumented signals forbid both sleep and
monotonic deadline calls between `SIGSTOP` and `SIGKILL`/`SIGCONT`. A child
that appears only after the pause is refused with zero sleeps; incomplete
thread stopping is also refused immediately. The former V8 polling-count
expectation is replaced by a single all-thread inspection and refusal:
ADR 0061 removes all waiting from the paused section. Existing pinned
identity, launch prevention, restart policy and busy-child survival checks
remain.

For these cases, load the contract with `runpy.run_path()` and use the
focused stages described above. Copy the production file before each
mutation, restore its saved bytes, then rerun the same stage. All six
mutations were observed red and then green after exact restoration; none
survived.

| ID | Break | Focused stage | Observed red result |
| --- | --- | --- | --- |
| V44 | Skip `include(Path(executable), executable)` when `executable == COMPOSITOR_ADAPTER` | deployment | `observer executable omitted from installed generation: /usr/local/bin/privatestack-compositor-adapter` |
| V45 | Remove `include(resolver, str(resolver))` from `source_generation` | deployment | `checkout resolver omitted from installed generation` |
| V46 | Move the common-role reconciliation before the compositor adapter copy | deployment | `observer copy has no subsequent resident-state reconciliation: /usr/local/bin/privatestack-compositor-adapter` |
| V47 | Move `require_idle_cgroup(current)` inside `with paused_shell(...)` | replacement | `idle waiting must precede the shell pause` |
| V48 | Insert `time.sleep(0.02)` immediately after the pinned `SIGSTOP` | replacement | `sleep or monotonic wait while the shell is paused` |
| V49 | Keep the paused `busy_members` sample but disable its refusal condition | replacement | `late child or running thread was killed` |

### Symlinked checkout paths

`symlinked_checkout_contract(module, directory)` exercises a checkout symlink
both at the final component and in an ancestor. Generation hashing follows
the resolved checkout; exact observer matching retains the pointer's literal
checkout and resolver arguments. Resolver edits change the generation, while
missing checkouts, missing resolvers, symlinked resolvers and redirected tools
directories remain refused. Existing pointer-file, line-count and argv
refusals are unchanged.

For a focused replay, load the contract with `runpy.run_path()`, create a
fresh `TemporaryDirectory`, and call `symlinked_checkout_contract(load_refresh(),
Path(temporary) / "case")` using the functions from that contract namespace.
The `case` directory must not exist yet. Copy `refresh.py` before each
mutation, restore its saved bytes, then rerun the same focused stage. Each
case below was observed red with the indicated result and green after exact
restoration; none survived. The new stage also failed with the original
strict checkout refusal before the fix.

| ID | Break | Focused stage | Observed red result |
| --- | --- | --- | --- |
| V50 | Restore `or checkout.resolve(strict=True) != checkout` in the absolute-checkout guard | symlinked checkout | `Redirected checkout pointer` |
| V51 | In `provenance_resolver`, use the resolved resolver returned by `provenance_source()` and set `checkout = resolver.parent.parent` for argv matching | symlinked checkout | `literal symlinked checkout observer rejected` |
| V52 | Remove `include(resolver, str(resolver))` from `source_generation` | symlinked checkout | `symlinked checkout resolver omitted from installed generation` |
| V53 | Remove the `resolver.resolve(strict=True) != resolver` refusal | symlinked checkout | `redirected checkout tools directory accepted` |

### Asynchronous stopping in inert-process fixtures

`delayed_stop_contract(module, directory)` forces the first post-SIGSTOP
sample for each real fixture to report a running thread. Before the fixture
fix it reproduced CI's `Shell did not stop every thread; reapply` error.
Installed `paused_shell` still samples once and immediately resumes on
refusal. Only inert fixtures retry that exact entry failure, after cleanup
and within five seconds. They must still complete the real launch-prevention
and paused busy-child checks. Other entry errors and all body errors
propagate, including a body error with the same message as incomplete entry.
`inert_pause_retry_contract()` checks retry scope, identity, deadline and
resume before waiting without real delays.

For replay, load the contract using `runpy.run_path()`. The `delayed` stage
calls `delayed_stop_contract(load_refresh(), Path(temporary))` with a fresh
`TemporaryDirectory`; `retry` calls `inert_pause_retry_contract()`; and
`replacement` calls `replacement_contract(load_refresh(), Path(temporary))`.
The ordinary real-process checks now also have their own
`inert_replacement_contract(module, directory)` stage. Save the file before
each mutation, restore the exact saved bytes and rerun the same focused
stage. Every case below was observed red for the stated behavioral reason
and then green after restoration. No mutation survived. An initial V56 edit
caused a syntax error; the corrected mutation was rerun to obtain the
behavioral failure recorded here.

| ID | Break | Focused stage | Observed red result |
| --- | --- | --- | --- |
| V54 | Replace the launcher's `retry_inert_pause(...)` with direct `module.paused_shell(...)` | delayed | `Shell did not stop every thread; reapply` |
| V55 | Remove the exact-message filter from the retry helper's entry exception handler | retry | `retry swallowed or changed a non-retryable failure` |
| V56 | Move `yield process` inside the helper's retry `try`, after `enter_context`, so body errors reach the retry handler | retry | `retry swallowed or changed a non-retryable failure` |
| V57 | Replace the retry deadline condition with `False` | retry | `retry swallowed or changed a non-retryable failure` |
| V58 | Add `time.sleep(0.01)` immediately after successful `enter_context` | retry | `incomplete stop was not retried to a successful pause` |
| V59 | Replace the busy-child fixture's retry wrapper with its original `pause` callable | delayed | `busy-child fixture refused before its paused cgroup inspection` |
| V60 | Omit the production cleanup's pinned `SIGCONT` | replacement | `paused shell resumed before termination or not resumed on refusal` |
| V61 | Remove the real launcher's `process.terminate()` | delayed | `non-observer appeared after the final inspection` |
| V62 | Send pinned `SIGCONT` immediately after the real launcher's `process.terminate()` (ignore `ProcessLookupError` if it has exited) | delayed | `launcher signal sequence resumed after termination or missed retry cleanup` |
| V63 | Open a PID descriptor for the busy shell and send an extra `SIGCONT` after its paused-child refusal, before checking `samples` | delayed | `busy-child signal sequence did not resume every stop` |

V62 stayed green with the former aggregate `resumes >= 2` assertion. The
exact per-process sequences make it red: every incomplete stop must resume,
the launcher's final stop must end in pinned kill with no resume, and the
busy-child fixture's final stop must resume. Additional genuine incomplete
stops may retry within the existing deadline. Removing the injected signal
restored green.

For V63, mutate a separate source copy and compile it with the original
contract's `__file__` so its repository paths remain unchanged, then call
its `delayed` stage. Restore the exact saved copy and rerun: the extra
busy-shell resume was red, restoration green.

### Resumed retry of an incomplete stop in the installed refresh

The host apply at `971ab67` failed on the installed refresh's single
incomplete-stop refusal. `replace_shell` now retries only `IncompleteStop`
from pause entry, after `paused_shell` resumed the shell, with a 50 ms
delay and a ten-second bound from the first incomplete stop. The
replacement stage's `stop_refresh_case` drives `idle`, `late-busy`,
`late-stop`, `never-stops`, `identity-changed` and `body-incomplete`
through the real `paused_shell` with instrumented signals, a fake clock
that refuses reads and sleeps while the shell is stopped, and exact
signal, sample and delay sequences. The former `not-all-stopped` case
expected a final refusal after one pause; `late-stop` and `never-stops`
replace it, as ADR 0061 now records.

Replay with the `replacement` stage above. Copy `refresh.py` before each
mutation, restore its saved bytes and rerun the same stage. Each case was
red with the stated result and green after restoration; none survived.
Before the fix, the new stage was red with `shell did not refresh after a
complete stop`.

| ID | Break | Focused stage | Observed red result |
| --- | --- | --- | --- |
| V64 | Re-raise at the top of `except IncompleteStop:` in `replace_shell` | replacement | `shell did not refresh after a complete stop` |
| V65 | Replace `elif now >= retry_deadline:` with `elif False:` | replacement | `incomplete stop was retried without a deadline` |
| V66 | Insert `time.sleep(STOP_RETRY_DELAY)` before `paused_shell` raises `IncompleteStop` | replacement | `sleep or monotonic wait while the shell is paused` |
| V67 | Delete the `if entered: raise` guard | replacement | `paused shell resumed before termination or not resumed on refusal` |
| V68 | Move `require_idle_cgroup(current)` above the retry loop | replacement | `every pause needs a live idle inspection and one paused cgroup inspection` |
| V69 | Catch `RuntimeError` instead of `IncompleteStop` in `replace_shell` | replacement | `stopped threads must be checked once per pause without polling` |
| V70 | Set `STOP_RETRY_SECONDS = 1` | replacement | `incomplete stop retry was not bounded by its ten-second deadline` |

### Refusals fail on their exit status and name the busy children

The host apply at `ddb4bd9` was refused for open Machine connections, but
`changed_when` parsed the refusal's empty stdout and Ansible reported a
`from_json` error with `changed: true`. Each refresh task now requires
`rc == 0` before it reads the answer. `describe_children` names busy
children by PID and sanitized, bounded kernel command name in both
refusals. The `ansible` stage runs the injected refresh failure with the
`ansible.posix.json` callback and checks the failed result's fields; the
`state` stage checks named, sanitized and unreadable children; the
`inert` stage checks the named paused refusal of a real child.

Replay with the stages above. `ansible` is `deployment_contract()` then
`ansible_contract(tasks, reconcilers, directory)`; `playbook` is
`python tests/playbook_topology_contract.py`. Copy every mutated file
before each case, restore its saved bytes and rerun the same stage. Each
case was red with the stated result and green after restoration; none
survived. V74 restores all three tasks to the former expression and
replaces the contract's expected expression with that former string, so
only the behavioural Ansible check can fail; its red result is the host's
failed result. Before the fix, the `deployment`, `ansible`, `state` and
`inert` stages were red with the V71, V74, V75 and V78 results.

| ID | Break | Focused stage | Observed red result |
| --- | --- | --- | --- |
| V71 | Restore `(…stdout \| from_json).changed` in the role's shell task | deployment | `only an actual refresh may report changed` |
| V72 | Restore it in the final `v1-host.yml` task | playbook | `ImportRefused: v1-host.yml: play carries ['tasks']` |
| V73 | Restore it in the `host_desktop_sway` GTK task | deployment | `only an actual refresh may report changed` |
| V74 | Restore it in all three tasks, with the former string expected | ansible | `a refused refresh failed on its changed_when instead of its own refusal` (`changed: true`, `changed_when_result` the `from_json` error) |
| V75 | Return `str(pids)` from `describe_children` | state | `busy shell children are not named in the refusal` |
| V76 | Keep every command-name character | state | `busy child names are not sanitized, bounded and marked unreadable` |
| V77 | Drop the `[:NAME_LIMIT]` bound | state | `busy child names are not sanitized, bounded and marked unreadable` |
| V78 | Put bare `{busy}` in the paused refusal | inert | `busy-child fixture refused before its paused cgroup inspection` |

### A refused refresh leaves the shell usable (ADR 0074)

The Nitro apply of `2385e0b` installed new bridges and QML, then refused
the refresh for an open Looking Glass client; the old shell rejected every
capability answer with an unknown verb. `host_desktop_common` now predicts
its shell-code copies in check mode and runs `refresh.py
quickshell-preflight` before its first change. Unknown verbs are skipped.
A refused refresh of the known resident leaves an outdated record that the
shell reports.

Stages of `tests/shell_reload_after_apply_contract.py`, loaded with
`runpy.run_path()` and a fresh `TemporaryDirectory` each: `preflight` is
`preflight_contract(load_refresh())`; `outdated` is
`outdated_record_contract(load_refresh(), directory)`; `deployment` is
`deployment_contract()`; `preflight-ansible` is
`preflight_ansible_contract(read_tasks(COMMON), directory)`, real Ansible
with a real busy child, about 70 seconds. Runtime scenarios of
`tests/host_quickshell_runtime_contract.py` (`capabilities`,
`shell-outdated`) run alone through `stage()`, `scenario_source(1920, 1080,
machines(6), SCENARIO, out="")` and `run(...)`. Copy `tasks/main.yml`,
`refresh.py` and `ShellState.qml` before each case, restore the saved bytes,
compare them and rerun the same stage. Each case was red with the stated
result and green after restoration; none survived. Before the change, the
`preflight`, `outdated` and `deployment` stages were red with a missing
`preflight_quickshell`, a missing `Checkpoint.older` and `the role needs
one shell-code prediction and one busy-shell preflight`.

| ID | Break | Focused stage | Observed red result |
| --- | --- | --- | --- |
| V79 | `validCapabilityAnswer` returns `null` on an unknown verb name instead of skipping it | capabilities | `an unknown verb rejected the whole answer: …` |
| V80 | Drop `typeof entry.available !== "boolean"` | capabilities | `a malformed capability answer was adopted: …` |
| V81 | `applyShellRecord` takes `""` as baseline instead of the first reading | shell-outdated | `the record present at start marked the shell older` |
| V82 | Do not call `mark_outdated` after a refused replacement | outdated | `known: the outdated record does not follow the checkpoint's knowledge` |
| V83 | Do not call `clear_outdated` after a successful refresh | outdated | `known: a successful refresh left the outdated record` |
| V84 | `older` accepts any recorded resident instead of the exact PID and start ticks | outdated | `another process inherited the resident's age` |
| V85 | `preflight_quickshell` skips `require_idle_cgroup` | preflight | `Expected 'require_idle_cgroup' to be called once. Called 0 times.` |
| V86 | Remove the machine-action bridge from the prediction loop | deployment; preflight-ansible | `the prediction does not cover exactly the shell-code copies: {"missing": [["…/roles/host_desktop_common/files/privatestack-machine-actions.py", …]]}`; `a refused apply replaced shell code before refusing: bin/privatestack-machine-actions` |
| V87 | Drop `host_desktop_common_shell_code_plan is changed` from the preflight's `when` | deployment; preflight-ansible | `the preflight must run exactly when shell code would change`; `an unchanged apply inspected the busy shell: …` |
| V88 | Move the preflight after the last copy task | deployment; preflight-ansible | `a task runs before the busy-shell preflight: Install the reviewed shared Quickshell runtime`; `a refused apply replaced shell code before refusing: bin/privatestack-machine-actions` |

The `preflight-ansible` stage finds both tasks by name only, so V86 to V88
fail there on their effect (installed hashes changed or a busy shell
inspected), independently of the order and list checks.

Review follow-up. The status bridge `privatestack-hyperlab`, which the
Sway role installs after this one, was outside the prediction: a change to
it alone with a busy shell skipped the preflight and the later refresh
refused after the copy. The prediction now covers it, the `deployment`
stage requires the predicted set to equal the role's shell-code copies
plus every Sway or Hyprland copy of an executable the shell runs, and
`preflight-ansible` runs the Sway role's own copy as a second role with a
stale status bridge. Both stages were red with the V89 results before the
fix. Both tasks also carry `always`, so `--skip-tags hyperlab_provenance`
cannot skip them while untagged bridge copies run. V86 to V88 were
replayed red and green on the `deployment` stage after this change.

| ID | Break | Focused stage | Observed red result |
| --- | --- | --- | --- |
| V89 | Remove the status bridge item from the prediction loop | deployment; preflight-ansible | `the prediction does not cover exactly the shell-code copies: {"missing": [["…/roles/host_desktop_sway/files/privatestack-hyperlab.sh", "/usr/local/bin/privatestack-hyperlab", "0755", null]], …}`; `a refused apply replaced shell code before refusing: bin/privatestack-hyperlab` |
| V90 | Drop `always` from the preflight's tags | deployment | `a tag selection can copy shell code without the preflight: Refuse a shell code change while the shell has busy children` |
| V91 | Drop `always` from the prediction's tags | deployment | `a tag selection can copy shell code without the preflight: Predict whether this apply changes the running shell's code` |

The prediction is now one call of the role's module `shell_code_plan`, and
the copy of the shell directory runs only when the module names it. V86, V87
and V91 were replayed red on the `deployment` stage of the new task. Stages
of `tests/shell_code_plan_contract.py` are its functions, each with a fresh
directory: `copy_answer_contract` asks the real `ansible.builtin.copy` the
same questions, `failure_contract` makes each read fail,
`redirected_directory_contract` and `module_start_contract` need a few
seconds. Each case below was broken on its own copy of the tree, one break
at a time, and was red with the stated result; the unbroken tree is green in
every stage. None survived.

| ID | Break | Focused stage | Observed red result |
| --- | --- | --- | --- |
| V92 | The mode is not compared | copy_answer_contract | `one mode changed: the answer differs from the copy's ['tree']: …` |
| V93 | The owner is not compared | copy_answer_contract | `another owner: the answer differs from the copy's ['bridge', 'tree']: …` |
| V94 | The group is not compared | copy_answer_contract | `another group: the answer differs from the copy's ['bridge', 'tree']: …` |
| V95 | The destination is looked at, and read, through a link | copy_answer_contract | `a link to the same bytes: the answer differs from the copy's ['tree']: …` |
| V96 | The mode of a directory that holds files is compared | copy_answer_contract | `a directory of files with another mode: the answer differs from the copy's []: …` |
| V97 | The module sets the mode it finds different | copy_answer_contract | `one mode changed: the comparison wrote in the fixture tree` |
| V98 | An error while a destination is read is taken for equal | failure_contract | `an unreadable destination: not a refusal: … "differs": []` |
| V99 | Every error of `lstat` is taken for a missing file | failure_contract | `a destination below a file: not a refusal: …` |
| V100 | An empty list is accepted | failure_contract | `an empty list: not a refusal: … "differs": []` |
| V101 | A link in place of a directory is not a difference | redirected_directory_contract | `a redirected directory passed: …` |
| V102 | The prediction runs in a loop of two | module_start_contract; deployment | `the prediction started 2 modules instead of one: …`; `the shell-code prediction must be one unconditional call of the role's module` |
| V103 | The directory copy is always skipped (`when: false`) | deployment; preflight-ansible | `a shell-code copy has another condition: …`; `the fixture installed no shell code` |
| V104 | The directory copy always runs (no `when`) | deployment; preflight-ansible | `a shell-code copy has another condition: …`; `an unchanged apply copied the shell directory: …` |
| V105 | One bridge is left out of the list | deployment | `the prediction does not cover exactly the shell-code copies: {"missing": [["…/privatestack-operation.py", …]], …}` |

`tests/focus_accent_self_update_contract.py` accepts that one task by its
whole shape. Its `check_deployment` was red for both breaks below.

| ID | Break | Focused stage | Observed red result |
| --- | --- | --- | --- |
| V106 | The prediction also carries a `notify` | check_deployment | `the apply acts on the accent service in 'Predict whether this apply changes the running shell's code': []` |
| V107 | A task restarts `hyperlab-focus-accent.service` | check_deployment | `the apply acts on the accent service in 'Restart the accent service': ['ansible.builtin.systemd']` |

The list now also holds the theme controller, a directory two levels above a
file has its own case, and `directory_for_file_contract` lets the real copy
install over a directory in place of a file. Each break was red on its own
copy of the tree.

| ID | Break | Focused stage | Observed red result |
| --- | --- | --- | --- |
| V108 | A directory that holds files only further below counts as empty | copy_answer_contract | `a directory with a file two levels below and another mode: the answer differs from the copy's []: …` |
| V109 | A directory in place of a file is not a difference | directory_for_file_contract | `a directory in place of a file passed: … "differs": []` |
| V110 | The theme controller is left out of the list | deployment | `the prediction does not cover exactly the shell-code copies: {"missing": [["…/privatestack-theme.sh", …]], …}` |

### The ended shell is still named while it is reaped

The host apply at `33d0c87` failed with `FileNotFoundError` on the `/proc`
entry of the process that systemd still named after the kill. Stages of
`tests/shell_reload_after_apply_contract.py`, loaded as above: `wait` is
`restart_wait_contract(load_refresh())`, `outdated` is
`outdated_record_contract(load_refresh(), directory)`. All six cases change
`refresh.py`; each was red with the stated result and green after the saved
bytes were restored. None survived. Before the fix both stages were red with
the V111 and V116 results.

| ID | Break | Focused stage | Observed red result |
| --- | --- | --- | --- |
| V111 | Re-raise in the wait's `except PROCESS_EXITED:` | wait | `FileNotFoundError: [Errno 2] No such file or directory: '/proc/…'` |
| V112 | Leave `ProcessLookupError` out of `PROCESS_EXITED` | wait; outdated | `one exited process ended the wait: ProcessLookupError(3, 'gone')`; `an exited resident hid the refusal: ProcessLookupError(3, 'gone')` |
| V113 | Set `replaced = True` for an exited process | wait | `an exited shell process was taken for the new one` |
| V114 | Catch `(OSError, RuntimeError)` in the wait | wait | `an unsafe process identity was asked for again: …` |
| V115 | Sleep and `continue` in the wait's `except`, past the deadline check | wait | `the wait for the new shell has no deadline` |
| V116 | Re-raise in the `except PROCESS_EXITED:` around `mark_outdated` | outdated | `an exited resident hid the refusal: FileNotFoundError(2, 'gone')` |

## Disposable boot access and SSH identity (ADR 0018)

All twenty-three mutations below were observed red (exit 1), restored from
plain copies, and observed green (exit 0). These fixtures prove software behavior;
real cloud-init activation and transient-disk cleanup still require Nitro.

Before replaying any one mutation, keep copies below the checkout with a
`.saved` suffix so lint does not discover them as additional task files:

```bash
export MUTATION_BACKUP="$(mktemp -d "$PWD/tests/fixtures/boot-access.XXXXXX")"
python - <<'PY'
import os
from pathlib import Path
import shutil

backup = Path(os.environ["MUTATION_BACKUP"])
for relative in ['playbooks/vm-guest-inventory.yml', 'playbooks/vm-reset.yml', 'playbooks/vm-start.yml', 'roles/guest/defaults/main.yml', 'roles/guest/tasks/main.yml', 'roles/guest/tasks/start.yml', 'roles/guest/templates/user-data.j2']:
    target = backup / (relative + ".saved")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(relative, target)
PY
```

For each case run its Break, then Check (must fail with the stated reason),
then Restore and the same Check (must pass). Do not combine mutations.

### M1. Omit the disposable seed restriction

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('roles/guest/templates/user-data.j2')
s = p.read_text()
old = '  - path: /etc/qemu/qemu-ga.conf\n    owner: root:root\n    permissions: "0644"\n    content: {{ guest_disposable_agent_conf | to_json }}\n'
assert s.count(old) == 1
p.write_text(s.replace(old, '', 1))
PY
```

Check:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import guest_contract as t; t.test_disposable_seed()'
```

Observed red: `disposable seed has no agent restriction`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/roles/guest/templates/user-data.j2.saved" roles/guest/templates/user-data.j2
```

### M2. Omit activation of the seed restriction

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('roles/guest/templates/user-data.j2')
s = p.read_text()
old = '  - [systemctl, restart, qemu-guest-agent.service]\n'
assert s.count(old) == 1
p.write_text(s.replace(old, '', 1))
PY
```

Check:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import guest_contract as t; t.test_disposable_seed()'
```

Observed red: `restriction is never activated`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/roles/guest/templates/user-data.j2.saved" roles/guest/templates/user-data.j2
```

### M3. Accept every nonzero exec probe result

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('roles/guest/tasks/start.yml')
s = p.read_text()
old = "guest_start_exec_probe.rc == 0 or\n        'guest-exec has been disabled' not in (guest_start_exec_probe.stderr | lower)"
assert s.count(old) == 1
p.write_text(s.replace(old, 'guest_start_exec_probe.rc == 0', 1))
PY
```

Check:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import guest_contract as t; t.test_disposable_start_proof()'
```

Observed red: `agent unavailable at the probe: the start succeeded`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/roles/guest/tasks/start.yml.saved" roles/guest/tasks/start.yml
```

### M4. Keep the first pin when runtime inventory already exists

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('playbooks/vm-guest-inventory.yml')
s = p.read_text()
old = '    - name: Pin the guest SSH host key for strict checking\n'
assert s.count(old) == 1
p.write_text(s.replace(old, "    - name: Pin the guest SSH host key for strict checking\n      when: lookup('ansible.builtin.fileglob', guest_inventory_runtime_path ~ '/' ~ guest_inventory_plan.name ~ '.ini') | length == 0\n", 1))
PY
```

Check:

```bash
python tests/guest_inventory_contract.py
```

Observed red: `second boot was not pinned`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/playbooks/vm-guest-inventory.yml.saved" playbooks/vm-guest-inventory.yml
```

### M5. Run the boot action on an already-running target

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('roles/guest/tasks/start.yml')
s = p.read_text()
old = "guest_domain_state == 'shut off'\n         and not ansible_check_mode"
assert s.count(old) == 1
p.write_text(s.replace(old, 'not ansible_check_mode', 1))
PY
```

Check:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import guest_contract as t; t.test_disposable_start_proof()'
```

Observed red: `already running:`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/roles/guest/tasks/start.yml.saved" roles/guest/tasks/start.yml
```

### M6. Run the boot action in check mode

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('roles/guest/tasks/start.yml')
s = p.read_text()
old = '         and not ansible_check_mode\n'
assert s.count(old) == 1
p.write_text(s.replace(old, '', 1))
PY
```

Check:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import guest_contract as t; t.test_disposable_start_proof()'
```

Observed red: `check mode:`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/roles/guest/tasks/start.yml.saved" roles/guest/tasks/start.yml
```

### M7. Skip this boot's cloud-init completion wait

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('roles/guest/tasks/start.yml')
s = p.read_text()
a = s.index("    - name: Wait for this boot's cloud-init")
b = s.index("    - name: Wait until the new boot's agent")
p.write_text(s[:a] + s[b:])
PY
```

Check:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import guest_contract as t; t.test_disposable_start_proof()'
```

Observed red: `restricted base agent can pass readiness`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/roles/guest/tasks/start.yml.saved" roles/guest/tasks/start.yml
```

### M8. Copy the RPC policy into the seed defaults

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('roles/guest/defaults/main.yml')
s = p.read_text()
old = "guest_disposable_agent_rpcs: >-\n  {{ (lookup('ansible.builtin.file', guest_disposable_agent_policy_file)\n      | from_yaml).guest_access_close_agent_rpcs }}\n"
assert s.count(old) == 1
p.write_text(s.replace(old, 'guest_disposable_agent_rpcs: ["guest-sync-delimited", "guest-sync", "guest-ping", "guest-info", "guest-get-host-name", "guest-network-get-interfaces", "guest-shutdown", "guest-file-open", "guest-file-read", "guest-file-close"]\n', 1))
PY
```

Check:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import guest_contract as t; t.test_disposable_seed()'
```

Observed red: `seed keeps an allowlist of its own`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/roles/guest/defaults/main.yml.saved" roles/guest/defaults/main.yml
```

### M9. Permit a widened or narrowed seed policy

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('roles/guest/tasks/main.yml')
s = p.read_text()
old = "      - >-\n        guest_disposable_agent_rpcs ==\n        (lookup('ansible.builtin.file', guest_disposable_agent_policy_file)\n         | from_yaml).guest_access_close_agent_rpcs\n"
assert s.count(old) == 1
p.write_text(s.replace(old, '', 1))
PY
```

Check:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import guest_contract as t; t.check_allowlist_gate(t.close_role_agent_conf()[0])'
```

Observed red: `gate let these allowlists reach a seed: ['widened', 'narrowed']`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/roles/guest/tasks/main.yml.saved" roles/guest/tasks/main.yml
```

### M10. Duplicate write_files in the vault seed

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('roles/guest/templates/user-data.j2')
s = p.read_text()
old = 'runcmd:\n'
assert s.count(old) == 1
p.write_text(s.replace(old, '{% if vault %}\nwrite_files: []\n{% endif %}\nruncmd:\n', 1))
PY
```

Check:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import vault_guest_contract as t; t.check_disposable_vault_seed()'
```

Observed red: `duplicate YAML key`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/roles/guest/templates/user-data.j2.saved" roles/guest/templates/user-data.j2
```

### M11. Omit the public Start inventory publisher

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('playbooks/vm-start.yml')
s = p.read_text()
old = '\n- name: Refresh the SSH identity of the new disposable boot as its owner\n  ansible.builtin.import_playbook: vm-guest-inventory.yml\n  when: guest_start_new_disposable_boot | default(false) | bool\n'
assert s.count(old) == 1
p.write_text(s.replace(old, '', 1))
PY
```

Check:

```bash
python tests/guest_inventory_contract.py
```

Observed red: `vm-start.yml:`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/playbooks/vm-start.yml.saved" playbooks/vm-start.yml
```

### M12. Prove only guest-exec, not the whole allowlist

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('roles/guest/tasks/start.yml')
s = p.read_text()
old = " and\n        ((guest_start_agent_info.stdout | from_json).get('return', {}).get('supported_commands', [])\n         | selectattr('enabled', 'equalto', true)\n         | map(attribute='name') | sort) == (guest_disposable_agent_rpcs | sort)\n"
assert s.count(old) == 1
p.write_text(s.replace(old, '\n', 1))
PY
```

Check:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import guest_contract as t; t.test_disposable_start_proof()'
```

Observed red: `exec blocked elsewhere: guest-exec was tried`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/roles/guest/tasks/start.yml.saved" roles/guest/tasks/start.yml
```

### M13. Leave an unproved disposable boot running

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('roles/guest/tasks/start.yml')
s = p.read_text()
old = '        - name: Force-stop the unproved disposable boot\n          ansible.builtin.command:\n            argv:\n              - "{{ guest_virsh_bin }}"\n              - destroy\n              - "{{ guest_plan.name }}"\n          changed_when: true\n\n'
assert s.count(old) == 1
p.write_text(s.replace(old, '', 1))
PY
```

Check:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import guest_contract as t; t.test_disposable_start_proof()'
```

Observed red: `the open boot was left running`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/roles/guest/tasks/start.yml.saved" roles/guest/tasks/start.yml
```

### M14. Wait for a new disposable boot outside its proof

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('roles/guest/tasks/start.yml')
s = p.read_text()
old = '    - not (guest_start_new_disposable_boot | bool)\n'
assert s.count(old) == 1
p.write_text(s.replace(old, '', 1))
PY
```

Check:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import guest_contract as t; t.test_disposable_start_proof()'
```

Observed red: `waited on outside its proof`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/roles/guest/tasks/start.yml.saved" roles/guest/tasks/start.yml
```

### M15. Report an unproved boot stopped before it is

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('roles/guest/tasks/start.yml')
s = p.read_text()
old = '            guest_start_unproved_stopped: false\n'
assert s.count(old) == 1
p.write_text(s.replace(old, '            guest_start_unproved_stopped: true\n', 1))
PY
```

Check:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import guest_contract as t; t.test_disposable_start_proof()'
```

Observed red: `a boot that could not be stopped was reported stopped`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/roles/guest/tasks/start.yml.saved" roles/guest/tasks/start.yml
```

### M16. Accept a seed policy read from another file

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('roles/guest/tasks/main.yml')
s = p.read_text()
old = "      - >-\n        guest_disposable_agent_policy_file ==\n        guest_repository_root ~ '/roles/guest_access_close/defaults/main.yml'\n"
assert s.count(old) == 1
p.write_text(s.replace(old, '', 1))
PY
```

Check:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import guest_contract as t; t.check_allowlist_gate(t.close_role_agent_conf()[0])'
```

Observed red: `reach a seed: ['redirected policy file']`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/roles/guest/tasks/main.yml.saved" roles/guest/tasks/main.yml
```

### M17. Accept an inventory override of the close policy

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('roles/guest/tasks/main.yml')
s = p.read_text()
old = '      - >-\n        guest_access_close_agent_rpcs is not defined or\n        guest_access_close_agent_rpcs == guest_disposable_agent_rpcs\n'
assert s.count(old) == 1
p.write_text(s.replace(old, '', 1))
PY
```

Check:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import guest_contract as t; t.check_allowlist_gate(t.close_role_agent_conf()[0])'
```

Observed red: `reach a seed: ['inventory override widened', 'inventory override narrowed']`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/roles/guest/tasks/main.yml.saved" roles/guest/tasks/main.yml
```

### M18. Publish inventory from Reset

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('playbooks/vm-reset.yml')
s = p.read_text()
old = '    - guest\n'
assert s.count(old) == 1
p.write_text(s.replace(old, '    - guest\n\n- name: Refresh the inventory\n  ansible.builtin.import_playbook: vm-guest-inventory.yml\n', 1))
PY
```

Check:

```bash
python tests/guest_inventory_contract.py
```

Observed red: `vm-reset.yml imports a playbook`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/playbooks/vm-reset.yml.saved" playbooks/vm-reset.yml
```

### M19. Release the publication lock before the publisher runs

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('roles/guest/tasks/main.yml')
s = p.read_text()
old = '    - name: Hand the publication lock to the owner\'s inventory publisher\n      when:\n        - guest_identity_lock_wanted | bool\n        - guest_start_new_disposable_boot | default(false) | bool\n      ansible.builtin.set_fact:\n        guest_identity_lock_handover: "{{ guest_identity_lock_path }}"\n\n'
assert s.count(old) == 1
p.write_text(s.replace(old, '', 1))
PY
```

Check:

```bash
python tests/guest_inventory_contract.py
```

Observed red: `a power cycle ran while another start was still pinning`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/roles/guest/tasks/main.yml.saved" roles/guest/tasks/main.yml
```

### M20. Start a new boot while another is still being published

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('roles/guest/tasks/main.yml')
s = p.read_text()
old = '    - name: Refuse a new boot while the last one is still being published\n      when: guest_identity_lock_wanted | bool\n      ansible.builtin.assert:\n        that:\n          - guest_identity_lock_acquire.rc == 0\n'
assert s.count(old) == 1
p.write_text(s.replace(old, '    - name: Refuse a new boot while the last one is still being published\n      when: guest_identity_lock_wanted | bool\n      ansible.builtin.assert:\n        that:\n          - true\n', 1))
PY
```

Check:

```bash
python tests/guest_inventory_contract.py
```

Observed red: `a power cycle ran while another start was still pinning`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/roles/guest/tasks/main.yml.saved" roles/guest/tasks/main.yml
```

### M21. Leave the publication lock behind when publication fails

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('playbooks/vm-guest-inventory.yml')
s = p.read_text()
old = '  force_handlers: true\n'
assert s.count(old) == 1
p.write_text(s.replace(old, '', 1))
PY
```

Check:

```bash
python tests/guest_inventory_contract.py
```

Observed red: `left a lock behind`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/playbooks/vm-guest-inventory.yml.saved" playbooks/vm-guest-inventory.yml
```

### M22. Ignore a failed pin replacement

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('playbooks/vm-guest-inventory.yml')
s = p.read_text()
old = '        hash_host: false\n        state: present\n'
assert s.count(old) == 1
p.write_text(s.replace(old, '        hash_host: false\n        state: present\n      failed_when: false\n', 1))
PY
```

Check:

```bash
python tests/guest_inventory_contract.py
```

Observed red: `a start whose pin could not be replaced succeeded`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/playbooks/vm-guest-inventory.yml.saved" playbooks/vm-guest-inventory.yml
```

### M23. Publish on its own while a start holds the lock

Break:

```bash
python - <<'PY'
from pathlib import Path

p = Path('playbooks/vm-guest-inventory.yml')
s = p.read_text()
old = '        that:\n          - guest_inventory_lock_acquire.rc == 0\n'
assert s.count(old) == 1
p.write_text(s.replace(old, '        that:\n          - true\n', 1))
PY
```

Check:

```bash
python tests/guest_inventory_contract.py
```

Observed red: `the publisher ran on its own while a start held the lock`. Restored check: green.

Restore:

```bash
cp "$MUTATION_BACKUP/playbooks/vm-guest-inventory.yml.saved" playbooks/vm-guest-inventory.yml
```

## Shared disposable SSH pins and lock privilege

`tests/guest_inventory_contract.py` now checks the three remaining pin and
publication-lock failures. These are software fixtures: two Machine plans
share one temporary owner home and runtime directory; libvirt replies are
stubbed. Strict SSH uses the existing pipe to `sshd -i`, without a listening
socket. A fixture copy of the installed `known_hosts` module pauses after
building its replacement file and immediately before `atomic_move`. Its
production task arguments, conditions, ordering and handlers are retained.
The race runs managed Start against standalone publication, then reverses
those entry paths. A refused contender retries only its inventory publisher.
Both current keys must work and both stale keys must be rejected afterwards.

Before each mutation, copy its input to a `.saved` file below the checkout.
Change only the named parsed YAML tasks, run the focused check below, restore
from that copy, and run the identical check again. Do not combine mutations.
All four cases were observed red (exit 1) and restored green (exit 0).

| Mutation | Input and break | Focused check | Observed red |
| --- | --- | --- | --- |
| Duplicate pins | In `playbooks/vm-guest-inventory.yml`, remove only `Refuse duplicate SSH pins for the selected address` | `check_duplicate_pins` | `plain: duplicate previous-boot pins were accepted` |
| Shared database serialization | In the same playbook, remove `Acquire the owner's shared SSH pin database lock` and `Refuse a concurrent update of the owner's SSH pins`; its handler is then unnotified | `check_shared_known_hosts_publication` | `a shared database update was lost` |
| Acquisition privilege | In `roles/guest/tasks/main.yml`, delete `become: false` only from `Acquire the owner's publication lock before the new boot` | `check_lock_privilege` | acquisition task `must explicitly declare become: false` |
| Release privilege | In the same role, delete `become: false` only from `Release the publication lock unless the publisher now holds it` | `check_lock_privilege` | release task `must explicitly declare become: false` |

For each table row, substitute its focused function name in this command:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import guest_inventory_contract as t; t.check_duplicate_pins()'
```

The duplicate-pin check preloads two plain old entries, two hashed old entries
and one of each, through managed and standalone publication. Each must fail at
the duplicate assertion, retain the database bytes, publish no inventory and
release acquired locks. The privilege check parses the actual lifecycle
acquisition and release tasks, requiring explicit boolean false independently
of the fixture play's unprivileged execution.

## Refuse incompatible SSH pins before replacement

`tests/guest_inventory_contract.py` also runs `check_replaceable_pins` against
sole RSA and ECDSA pins and Ed25519 entries marked `@cert-authority` or
`@revoked`, each in clear and hashed form. Each must refuse at the
compatibility assertion, leave the database bytes unchanged, publish no
inventory and release both acquired locks. The fixtures hash the host field
before adding a marker, because `ssh-keygen -H` leaves marked entries clear.
Two positive cases refresh ordinary Ed25519 pins, in clear and hashed form;
strict SSH over a pipe accepts the current boot and rejects the old one.

Before the mutation, copy `playbooks/vm-guest-inventory.yml` to a `.saved`
file below the checkout. Remove only the parsed YAML task named
`Refuse SSH pins that cannot be replaced safely`, keeping the duplicate
assertion and both publication locks. Run:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import guest_inventory_contract as t; t.check_replaceable_pins()'
```

Restore the playbook from the saved copy and run the identical check again.

Observed: removing the compatibility assertion exits 1 with
`plain rsa: an incompatible previous-boot pin was accepted`; restoring it
exits 0. The duplicate assertion remains in place during this mutation.

## Qualify the selected v1 with a separate version-3 campaign

These are software fixtures, never a hardware campaign. The v2 file must
remain byte-for-byte unchanged. Run mutations in a disposable copy below the
checkout containing `release/`, the two release tools,
`tools/bootstrap_storage_guard.py`, the three release contracts,
`tests/docs_contract.py`, `docs/release-evidence.md` and ADR 0063. No Git
metadata or real campaign belongs in that copy. Before each break, copy the
indicated input to a separate backup below the checkout. Restore by copying
that backup, compare bytes and rerun the same check. Do not combine breaks.

All V1–V40 cases below were observed red (exit 1) and restored green (exit 0).
Scope and field expectations come from the handwritten version-specific
oracles, never production typing. The exhaustive record matrix runs every
boolean through strings `"true"`, `"false"`, 0 and 1 in both pass and fail
records. The successful controls run both versions and both hardware profiles.
Refused records preserve evidence bytes; refused seals create no receipt.

Focused commands, from the disposable copy:

```bash
python -B -c 'import sys; sys.path.insert(0,"tests"); import release_acceptance_contract as t; t.test_scope_adr_plan_and_complete_storage_mapping(3)'
python -B -c 'import sys; sys.path.insert(0,"tests"); import release_acceptance_contract as t; t.test_reviewed_evidence_classes_match_the_manifest_and_tool_typing(3)'
python -B -c 'import sys; sys.path.insert(0,"tests"); import release_acceptance_contract as t; t.test_status_and_seal_refuse_an_edited_false_pass(3)'
python -B -c 'import sys; sys.path.insert(0,"tests"); import release_acceptance_contract as t; t.test_record_cli_boolean_types_are_strict_and_refusals_preserve_bytes(2)'
python -B -c 'import sys; sys.path.insert(0,"tests"); import release_acceptance_contract as t; t.test_mixed_versions_refuse_without_rewriting_or_receipts(2)'
python -B -c 'import sys; sys.path.insert(0,"tests"); import release_acceptance_contract as t; t.test_campaign_inputs_refuse_duplicates_and_redirection(3)'
python -B -c 'import sys; sys.path.insert(0,"tests"); import release_acceptance_contract as t; t.test_lease_template_is_the_selected_initial_template(3)'
python -B -c 'import sys; sys.path.insert(0,"tests"); import release_acceptance_contract as t; t.test_complete_sanitized_evidence_seals_to_stable_hashes(3)'
python -B -c 'import sys; sys.path.insert(0,"tests"); import release_probe_contract as t; t.test_probe_refuses_another_initial_lease_template()'
python -B -c 'import sys; sys.path.insert(0,"tests"); import docs_contract as t; t.check_v3_release_runbook(t.ROOT)'
```

In the table, the check names refer to those exact functions and arguments.
Every mutation changes only the specified input; expected red means a failed
assertion at that boundary, not an unrelated crash.

| ID | Input and exact break | Focused check | Red observed |
| --- | --- | --- | --- |
| V1 | Parse `release/acceptance.v3.yml`; remove only the gate with id `disposable-lifecycle`, preserving the remaining orders. | `test_scope_adr_plan_and_complete_storage_mapping(3)` | Plan creation refuses `schema_version 3 requires the reviewed v1 gate order`; the independent scope check turns red. |
| V2 | Same file: remove only `gpu-lease`, preserving the remaining orders. | same as V1 | Same reviewed gate-order refusal. |
| V3 | Same file: remove only `fedora_strict_ssh` from `server-ssh.required_evidence`. | `test_reviewed_evidence_classes_match_the_manifest_and_tool_typing(3)` | `server-ssh: reviewed classes ... differ from the manifest`. |
| V4 | Same file: remove only `super_isolated` from `workstation-access.required_evidence`. | same as V3 | `workstation-access: reviewed classes ... differ`. |
| V5 | Same file: remove only `no_guest_microphone` from `physical-audio.required_evidence`. | same as V3 | `physical-audio: reviewed classes ... differ`. |
| V6 | Same file: insert historical `jellyfin-service` and `service-recovery` before publication, renumbering every gate in increments of 10. | same as V1 | Same reviewed gate-order refusal for extra service scope. |
| V7 | `tools/release_acceptance.py`: remove `"gpu_less_ladder_unchanged",` only from `BOOL_FIELDS`. | same as V3 | `tool booleans differ ... missing=['gpu_less_ladder_unchanged']`. |
| V8 | Same tool, in `validate_partial_evidence`: change `complete=status_value == "pass",` to `complete=False,`. Keep record's direct payload validation intact. | `test_status_and_seal_refuse_an_edited_false_pass(3)` | `status accepted an edited pass ... clean_worktrees=false`. Record still refuses false passes: a deliberate control. |
| V9 | Same tool, immediately before `planned = plan["gates"][gate_index]` in `record_gate`: insert `payload = {key: True if value == "true" else value for key, value in payload.items()}`. | `test_record_cli_boolean_types_are_strict_and_refusals_preserve_bytes(2)` | `record pass coerced repository-software.clean_worktrees='true'`. |
| V10 | Same tool, `validate_plan`: delete the explicit plan/manifest version require and replace `require(plan == expected, ...)` with `require(bool(expected), "canonical projection disabled")`. | `test_mixed_versions_refuse_without_rewriting_or_receipts(2)` | Scaffold accepts the v2 plan under v3; the refusal assertion turns red. |
| V11 | `release/acceptance.v3.yml`: set only `allowed_storage_topologies.single-disk.fsroot` to `/wrong`. | same as V1 | Complete mapping differs from independent constants. |
| V12 | `docs/release-evidence.md`: select `acceptance.v2.yml` only in the first real plan command. | `check_v3_release_runbook(t.ROOT)` | `release runbook command does not select v3`. |
| V13 | `tools/release_acceptance.py`: delete only `require(key not in result, f"duplicate JSON key: {key}")`. | `test_campaign_inputs_refuse_duplicates_and_redirection(3)` | Repeated false/true observation is recorded instead of refused. |
| V14 | Same tool: replace `absolute = path.absolute()` in `read_input` with `absolute = path.resolve()`. | same as V13 | A redirected plan is accepted instead of refused. |
| V15 | Same tool: replace the `lease_template` require with `require(True, "lease_template unrestricted")`. | `test_lease_template_is_the_selected_initial_template(3)` | A pass on `workstation-dev` seals instead of refusing the wrong initial Template. |
| V16 | Same tool: delete only `require(key not in result, f"duplicate mapping key: {key}")`. | same as V13 | Duplicate plan schema key is accepted instead of refused. |
| V17 | `tools/release_probe.py`: delete `validate_gate_payload(gate, payload, complete=False, schema_version=manifest["schema_version"])`. | `test_probe_refuses_another_initial_lease_template()` | `probe accepted another initial lease Template`. |
| V18 | Runbook: select v2 only in the fixture's `if python ... seal` pending-refusal command. | same as V12 | The conditional command is parsed and rejected for selecting v2. |
| V19 | `tools/release_acceptance.py`: delete `validate_evidence(plan, evidence)` only in `seal`. | same as V8 | `seal accepted an edited pass ... clean_worktrees=false`; status refusal remains a control. |
| V20 | Same tool, in `seal`, after validation and before hashing: insert `plan = {**plan, "schema_version": 2}`. | `test_complete_sanitized_evidence_seals_to_stable_hashes(3)` | Receipt version differs from the selected campaign version. |
| V21 | `release/acceptance.v3.yml`: delete only `clean_after_dev_refused` from `vfio-trust-lifecycle.required_evidence`. | same as V3 | `vfio-trust-lifecycle: reviewed classes ... differ from the manifest`. |
| V22 | Same gate: delete only `dev_after_dirty_refused`. | same as V3 | Same independent field-oracle refusal. |
| V23 | Same gate: delete only `upward_after_lab_refused`. | same as V3 | Same independent field-oracle refusal. |
| V24 | Same gate: delete only `unmapped_pci_refused`. | same as V3 | Same independent field-oracle refusal. |
| V25 | Same manifest: delete only `lease_runs_same_host_boot` from `gpu-lease.required_evidence`. | same as V3 | `gpu-lease: reviewed classes ... differ from the manifest`. |
| V26 | `tools/release_acceptance.py`: delete only the `require(stat.S_ISREG(os.fstat(handle.fileno()).st_mode), ...)` line in `read_input`. | same as V13 | The FIFO plan receives `release plan root must be a mapping` instead of the required `must be regular` diagnostic; the FIFO assertion turns red. |
| V27 | `release/acceptance.v3.yml`: delete only `cross_domain_refused` from `network-isolation.required_evidence`. | same as V3 | `network-isolation: reviewed classes ... differ from the manifest`. |
| V28 | Same gate: delete only `isolated_lab_refused`. | same as V3 | Same independent field-oracle refusal. |
| V29 | Same gate: delete only `dns_control_reached`. | same as V3 | Same independent field-oracle refusal. |
| V30 | Same gate: delete only `dev_resolver_refused`. | same as V3 | Same independent field-oracle refusal. |
| V31 | Same gate: delete only `host_llmnr_refused`. | same as V3 | Same independent field-oracle refusal. |
| V32 | `tools/release_acceptance.py`: replace `isinstance(value, str) and 1 <= len(value) <= 240` with `not isinstance(value, str) or 1 <= len(value) <= 240`, accepting non-text scalars while retaining string bounds. | `test_descriptive_fields_keep_the_versioned_text_contract(3)` | `v3 pass accepted description repository-software.exact_commits=False`. |
| V33 | Same condition: change only the minimum length from 1 to 0. | same as V32 | The empty description is accepted and the matrix turns red. |
| V34 | Same condition: change only the maximum length from 240 to 241. | same as V32 | The 241-character description is accepted and the matrix turns red. |
| V35 | `tools/release_probe.py`: pass `schema_version=2` to `validate_gate_payload`. | `test_v3_probe_bounds_descriptive_text()` | `v3 probe accepted an oversized description`. |
| V36 | `tools/release_acceptance.py`: pass `schema_version=2` only in the non-pending branch of `validate_partial_evidence`. | same as V32 | The v3 false descriptive value is accepted and the matrix turns red. |
| V37 | Same tool: delete the `if manifest["schema_version"] == 3` block requiring `tuple(ids) == V3_GATE_IDS`. | `test_unsupported_versions_refuse_before_creating_a_plan(3)` | `relabeled v2 gates were accepted as schema_version 3`. |
| V38 | `docs/release-evidence.md`: delete only `set -euo pipefail` from the rehearsal. | same as V12 | `rehearsal continued after a refused record`; the injected real record refusal reaches the subsequent marker. |
| V39 | Same rehearsal: replace the record argv's `"--status", "pass"` with `"--status", "pending"`. | same as V12 | `release runbook fixture failed`; plain `bash -c` stops on the refused record. |
| V40 | `tools/release_acceptance.py`: delete only `cross_domain_refused` from `BOOL_FIELDS`. | same as V3 | `tool booleans differ from the reviewed manifest booleans`. |

V21–V26 were also observed red (exit 1) and restored green (exit 0), each
after saving the input and comparing restored bytes. For V21–V25, delete
the single YAML sequence line named in the table, keeping the other fields
and their order. Each field is independently listed in the oracle and the
production boolean set; the existing exhaustive CLI matrix also exercises
its false-pass refusal at record/status/seal, false failed records, and
string/integer refusal. V26 uses `os.mkfifo` without a writer and requires
exit 2 with `must be regular`, no scaffold output and unchanged plan/evidence
bytes. `O_NONBLOCK` keeps that refusal independent of a FIFO writer.

V27–V40 were observed red (exit 1) and restored green (exit 0) after saving
each input, restoring it by copy and comparing bytes. V27–V31 delete one
YAML sequence line at a time, preserving all other fields. The exhaustive
record/status/seal and probe matrices exercise each new network boolean:
false cannot pass, failed records can retain false, and text/integer
coercions refuse without evidence writes. V32–V36 cover the v3 text type,
both length boundaries and propagation of the selected version; the same
matrix verifies unchanged historical v2 scalar behavior. V37 proves a
well-formed historical gate list cannot acquire the v3 label. V38–V39 run
the pasted block under plain `bash -c`, including an invalid real record
and a marker that must never run afterward. All V1–V26 checks were also
rerun red and restored green with these changes.

The additional exact focused commands, run in the disposable copy, are:

```bash
python -B -c 'import sys; sys.path.insert(0,"tests"); import release_acceptance_contract as t; t.test_descriptive_fields_keep_the_versioned_text_contract(3)'
python -B -c 'import sys; sys.path.insert(0,"tests"); import release_acceptance_contract as t; t.test_record_status_and_seal_refuse_invalid_v3_descriptions(3)'
python -B -c 'import sys; sys.path.insert(0,"tests"); import release_acceptance_contract as t; t.test_unsupported_versions_refuse_before_creating_a_plan(3)'
python -B -c 'import sys; sys.path.insert(0,"tests"); import release_probe_contract as t; t.test_v3_probe_bounds_descriptive_text()'
```

For the parsed-YAML breaks V1–V6 and V11, this is the mutation command used
inside the disposable copy; select one case by its id, then run its focused
check above, restore from the saved file and rerun that check:

```bash
python - V1 <<'PY'
import copy
from pathlib import Path
import sys
import yaml

path = Path("release/acceptance.v3.yml")
manifest = yaml.safe_load(path.read_text())
case = sys.argv[1]
if case in ("V1", "V2"):
    removed = {"V1": "disposable-lifecycle", "V2": "gpu-lease"}[case]
    manifest["gates"] = [gate for gate in manifest["gates"] if gate["id"] != removed]
elif case in ("V3", "V4", "V5"):
    gate_id, field = {
        "V3": ("server-ssh", "fedora_strict_ssh"),
        "V4": ("workstation-access", "super_isolated"),
        "V5": ("physical-audio", "no_guest_microphone"),
    }[case]
    next(gate for gate in manifest["gates"] if gate["id"] == gate_id)["required_evidence"].remove(field)
elif case == "V6":
    historical = yaml.safe_load(Path("release/acceptance.v2.yml").read_text())
    services = [copy.deepcopy(gate) for gate in historical["gates"]
                if gate["id"] in ("jellyfin-service", "service-recovery")]
    manifest["gates"][-1:-1] = services
    for index, gate in enumerate(manifest["gates"], start=1):
        gate["order"] = index * 10
elif case == "V11":
    manifest["allowed_storage_topologies"]["single-disk"]["fsroot"] = "/wrong"
else:
    raise ValueError("select one parsed-YAML mutation")
path.write_text(yaml.safe_dump(manifest, sort_keys=False))
PY
```

Two deliberate control checks also stayed green under their mutations:
V8's `test_record_refuses_a_false_pass_and_keeps_a_false_failure(3)` retains
the incoming record guard, and V9's
`test_boolean_fields_refuse_text_and_integers_in_pass_and_fail(2)` reads
through status rather than record. Their corresponding read-path and new
record CLI detectors were red as listed above. Both controls were green
again after restoration; a control is not mutation coverage.

Full restored checks:

```bash
python tests/release_acceptance_contract.py
python tests/release_probe_contract.py
python tests/release_idempotence_probe_contract.py
python tests/docs_contract.py
```

### Guest runtime fixtures keep user-installed Ansible reachable

`problems/guest-contract-lost-user-installed-ansible.md`.

Red check for every row:

```bash
python tests/guest_runtime_environment_contract.py
```

The contract starts a fresh Python interpreter with a temporary user bin
and Python user site. It executes `guest_contract.playbook_invocation()`
and the selected recording launcher, verifies its real argv and isolated
environment, then removes the launcher and requires a deliberate refusal.
The launcher imports a module that exists only in that temporary user site;
a system Ansible installation cannot satisfy either positive assertion.

Each break below changes `playbook_invocation()` in
`tests/guest_contract.py`. Replay one break at a time from a saved copy and
restore it before the next. The observed runs used a private copy of this
helper, the environment contract and `ansible.cfg`; the restored helper was
also compared byte for byte with the original.

| Mutation | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- |
| `bare-command` | Replace `str(Path(executable).absolute())` in argv with `"ansible-playbook"`. | `guest fixture did not execute the caller's Ansible launcher` | Exit 0, contract OK. |
| `lost-user-base` | Remove `PYTHONUSERBASE` from the child environment. | `No module named 'guest_fixture_dependency'` | Exit 0, contract OK. |
| `missing-executable-guard` | Remove the assertion immediately after `shutil.which`. | `missing launcher did not produce a deliberate refusal` | Exit 0, contract OK. |
| `caller-home` | Set child HOME to `tmp.parent`. | `guest fixture lost its private HOME` | Exit 0, contract OK. |
| `caller-path` | Replace the fixed child PATH with `str(Path(executable).parent)`. | `guest fixture inherited the caller's PATH` | Exit 0, contract OK. |
| `wrong-configuration` | Set `ANSIBLE_CONFIG` to `tmp / 'ansible.cfg'`. | `guest fixture lost its repository Ansible configuration` | Exit 0, contract OK. |
| `shared-temporary-directory` | Set `ANSIBLE_LOCAL_TEMP` to `tmp.parent / 'ansible-local'`. | `guest fixture lost its private Ansible directories` | Exit 0, contract OK. |
| `inherited-caller-settings` | Prepend the caller's environment to the child mapping. | `guest fixture inherited caller configuration` | Exit 0, contract OK. |

All eight deliberate breaks exited 1 with the diagnostic listed, and each
saved-copy restoration exited 0. The first test-first run on the original
helper also failed `bare-command`; resolving only the executable then failed
the user-site import, before preserving `PYTHONUSERBASE` made both pass.
The full guest and inventory contracts continue to execute real Ansible and
the strict SSH proofs with their existing hardware stubs.

## Spheres are Machines

[ADR 0064](../docs/adr/0064-spheres-are-machines.md) gives every Machine one
drawing, `roles/host_desktop_common/files/quickshell/hyperlab/MachineSphere.qml`.
`tests/machine_sphere_contract.py` executes it with the real `Theme.qml` and
`Tokens.qml` under Qt's software rasteriser and reads the captured pixels,
the runtime accessibility properties and the ADR's state table.

Each break changes one file. Replay one at a time from a saved copy, run
`python tests/machine_sphere_contract.py`, restore the copy and run it again.
The ADR break edits `docs/adr/0064-spheres-are-machines.md`,
`theme-text-near-clean` edits
`roles/host_desktop_sway/files/palette/green/hyperlab-palette-quickshell.json`;
every other break edits `MachineSphere.qml`.

| Mutation | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- |
| `hex-literal` | The rim's `ctx.strokeStyle = tone` becomes `"#5b8cff"`. | `colour literal in component` | Exit 0, contract OK. |
| `colour-name` | The rim's `ctx.strokeStyle = tone` becomes `"white"`. | `literal outside the reviewed vocabulary (colour name?): ['white']` | Exit 0, contract OK. |
| `external-host-grey` | The neutral tone `sphere.theme.textPrimary` becomes `sphere.theme.palette.dom_host`. | `neutral outline is not the appearance text tone: host/external/128: (139, 148, 158)` | Exit 0, contract OK. |
| `external-domain-colour` | `tone` takes the domain colour whenever the domain is known (`sphere.knownDomain ?` for `sphere.classified ?`). | `external depends on the domain input at 12` | Exit 0, contract OK. |
| `no-pause-notch` | Delete the two `ctx.clearRect` cuts of the paused drawing. | `missing pause notch: host/12` | Exit 0, contract OK. |
| `no-disposable-ring` | `if (sphere.disposable)` becomes `if (false)`. | `missing disposable ring or GPU token: host/12` | Exit 0, contract OK. |
| `no-gpu-token` | `if (sphere.gpuOwner)` becomes `if (false)`. | `missing disposable ring or GPU token: host/12` | Exit 0, contract OK. |
| `off-lit` | `dim` ignores shut off: `sphere.paused ? 2.6 : 1` for `sphere.paused ? 2.6 : sphere.darkBody`. | `shut off must be a dark sphere: host/12` | Exit 0, contract OK. |
| `frozen-transition` | The arc animation's `running:` becomes `false`. | `motion only while a transition is reported, never with reduced motion: host/starting/32` | Exit 0, contract OK. |
| `no-accessible-name` | `Accessible.name:` becomes an ordinary property. | `accessible name or role: host/running/12` | Exit 0, contract OK. |
| `theme-tinted` | Mix the domain colour with the theme `accent` at 0.9. | `rim is not the palette domain colour: host/running/128` | Exit 0, contract OK. |
| `fail-open-table` | Drop `sphere.theme.provenanceAvailable &&` from `knownDomain`. | `unresolved identity became a filled sphere: dev (isHost False)` | Exit 0, contract OK. |
| `glow-past-edge` | `orbitRatio` 0.43 becomes 0.49. | `drawing escaped the sphere's envelope: host/starting/32` | Exit 0, contract OK. |
| `pointer-handler` | Add `MouseArea { anchors.fill: parent }`. | `a sphere presents confirmed input; it observes, acts and changes state on nothing` | Exit 0, contract OK. |
| `off-unfilled` | The body fill skips shut off: `if (sphere.classified && sphere.drawnState !== "shut off")`. | `a dark sphere keeps a body above the ground: host/shut off/12` | Exit 0, contract OK. |
| `off-near-ground` | `darkBody` 4.5 becomes 9, the darkening of the first version, which left a shut-off body almost on the ground. | `a dark sphere keeps a body above the ground: host/shut off/12` | Exit 0, contract OK. |
| `theme-text-near-clean` | The green appearance's `text` `#dcf3e4` becomes `#72f2a5`, the clean colour. | `external drawn with the HOST grey or a domain colour: green/host/external: (114, 242, 165)` | Exit 0, contract OK. |
| `dashes-solid` | Each dash `ctx.arc(cx, cy, orbit, angle, angle + Math.PI / 12)` becomes a full circle. | `the disposable ring is not dashed: host/64` | Exit 0, contract OK. |
| `gpu-token-centred` | The token's `x = cx + orbit - side` becomes `cx - side / 2`. | `the GPU mark has all but vanished at 16 px: host` (the 16-pixel floor runs first; with that floor removed the 64-pixel placement check reports `the GPU token is not docked on the ring at the right: host/64`) | Exit 0, contract OK. |
| `no-highlight` | The highlight's `if (sphere.lit \|\| sphere.paused)` becomes `if (sphere.paused)`. | `missing specular highlight: host/64` | Exit 0, contract OK. |
| `host-grey-unflagged` | Drop `&& sphere.isHost === (sphere.domain === "host")` from `knownDomain`. | `unresolved identity became a filled sphere: host (isHost False)` | Exit 0, contract OK. |
| `alias-dropped` | Delete the `"in shutdown"` → `"stopping"` line of `drawnState`. | `libvirt state 'in shutdown' does not draw 'stopping': host: dev-01, host, in shutdown` | Exit 0, contract OK. |
| `case-fold-exact` | Drop `sphere.domain === sphere.domain.toLowerCase()` from `knownDomain`, the exact-match comparison of the first version. | `unresolved identity became a filled sphere: Host (isHost False)` | Exit 0, contract OK. |
| `paused-undimmed` | `sphere.paused ? 2.6` becomes `sphere.paused ? 1`. | `paused must be a dimmed sphere: host/12` | Exit 0, contract OK. |
| `gpu-token-vanishing` | The token's `side` becomes 0.8 px below 32 px. | `the GPU mark has all but vanished at 16 px: host` | Exit 0, contract OK. |
| `adr-state-without-drawing` | Add the row `\| crashed \| dark sphere with a cross \|` to the ADR's state table. | `ADR states and drawn cases differ: ['crashed']` | Exit 0, contract OK. |

All twenty-six breaks exited 1 with the diagnostic listed; each restored copy
was byte-identical to the original and exited 0. `theme-tinted` is caught by
the exact 128-pixel rim colour before the per-appearance comparison runs;
that comparison independently refuses any accent-dependent sphere. The first
test-first run refused the missing ADR before the component was rewritten.

## Machines showcase with spheres

The sphere cases below record the former Machines design. For the network
band and current Machine cards, see [Machines network band](#machines-network-band).

`tests/machine_showcase_contract.py` executes the production view with the
real Theme, Tokens, ShellState and selection coordinator. Its six registry
Machines span four domains; the seventh domain is external. Runtime checks
read sphere inputs, allocation and state words, accessibility, neutral
external presentation, geometry, filtering, real Qt key events, the selected
header and empty/unavailable states. The lexer rejects hexadecimal and named
colour literals, including GTK-parsed colour names, and colour constructors.
The optional render output contains native 1440×900 and 1920×1080 captures
and the real GTK showcase built from the same fixture and palette.

For each break, save the named file, change only the described behaviour,
run `python tests/machine_showcase_contract.py`, restore the saved copy and
run it again. The installation break instead runs
`python tests/host_quickshell_shared_shell_contract.py`. Restored files were
compared byte for byte. Most paths are under
`roles/host_desktop_common/files/quickshell/hyperlab/`; the table names the
other two explicitly.

Two first experiments stayed green and led to more precise checks:

| Experiment | Observed result | Explanation and correction |
| --- | --- | --- |
| Remove only MachineTile's local Enter activation. | Exit 0 before the exact-once assertion. | ShellCard already handled Enter. Both handlers together emitted twice; the tile now handles arrows only. The exact-once assertion failed on the duplicated version, and both missing and duplicated shared activation fail below. |
| Add state to the resolver's QtObject roots, checking Theme as the negative case. | Exit 0. | Theme's production root is Scope, so this did not exercise QtObject. The negative check now also resolves the actual QtObject-based Icons; the same mutation fails below. |

| Mutation | File | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- | --- |
| `no-tile-sphere` | `MachineTile.qml` | Remove the MachineSphere block from MachineTile. | `MachineTile must contain one MachineSphere` | Exit 0, contract OK. |
| `literal-colour` | `MachineTile.qml` | Give the tile the literal colour #5b8cff. | `colour literal in MachineTile.qml` | Exit 0, contract OK. |
| `external-domain-wash` | `MachineStage.qml` | Fill an external tile with the DEV palette colour. | `external tile borrowed a domain colour or fill` | Exit 0, contract OK. |
| `reversed-domains` | `MachineStage.qml` | Read the provenance order backwards. | `groups must follow palette order and omit empty domains` | Exit 0, contract OK. |
| `empty-domain-drawn` | `MachineStage.qml` | Draw groups whose row count is zero. | `groups must follow palette order and omit empty domains` | Exit 0, contract OK. |
| `no-gpu-fact` | `MachineTile.qml` | Bind the tile sphere GPU owner input to false. | `tile sphere lost confirmed Machine facts` | Exit 0, contract OK. |
| `no-disposable-fact` | `MachineTile.qml` | Bind the tile sphere disposable input to false. | `tile sphere lost confirmed Machine facts` | Exit 0, contract OK. |
| `no-allocation-line` | `MachineTile.qml` | Replace the allocation label with an empty string. | `tile lost state, name or allocation line` | Exit 0, contract OK. |
| `no-passthrough-word` | `MachineTile.qml` | Remove the configured passthrough wording. | `tile lost passthrough configuration or ownership words` | Exit 0, contract OK. |
| `no-wash` | `MachineTile.qml` | Use the plain raised surface for classified tiles. | `tile has no domain wash` | Exit 0, contract OK. |
| `small-context-sphere` | `MachineContextPane.qml` | Make the context sphere the same size as the tile sphere. | `context header has no matching larger sphere` | Exit 0, contract OK. |
| `no-arrow-navigation` | `MachineStage.qml` | Disconnect the tile navigation signal from the stage. | `Right did not move to the next tile` | Exit 0, contract OK. |
| `no-shared-enter-activation` | `ShellCard.qml` | Remove the activation emission in ShellCard.activate(). | `Enter must activate a tile exactly once` | Exit 0, contract OK. |
| `double-enter-activation` | `MachineTile.qml` | Add a second Return handler in MachineTile. | `Enter must activate a tile exactly once` | Exit 0, contract OK. |
| `filter-disconnected` | `MachineStage.qml` | Make the search field always assign an empty query. | `filter no longer controls the drawn tiles` | Exit 0, contract OK. |
| `empty-host-unreserved` | `MachineStage.qml` | Set the empty host sphere isHost input to false. | `empty registry has no host sphere` | Exit 0, contract OK. |
| `duplicate-empty-create` | `MachineStage.qml` | Keep the header New Machine action visible for an empty registry. | `empty registry must offer one Create a Machine action` | Exit 0, contract OK. |
| `no-accessible-name` | `MachineTile.qml` | Remove the tile accessible name and allocation description. | `tile has no accessible name or keyboard focus` | Exit 0, contract OK. |
| `no-dense-sphere` | `MachineListRow.qml` | Remove the sphere from MachineListRow. | `dense rows lost their spheres` | Exit 0, contract OK. |
| `lost-item-state` | `tests/host_quickshell_qml_wiring_contract.py` | Remove inherited Item.state recognition from the wiring resolver. | `QML wiring lost the inherited Item.state property` | Exit 0, contract OK. |
| `tile-not-installed` | `group_vars/all/host-desktop.yml` | Remove MachineTile.qml from the installed surface file inventory. | `HyperLab shared shell contract: shared shell stage invariant changed: surface_files` | Exit 0, contract OK. |
| `named-colour` | `MachineTile.qml` | Give the tile the named colour steelblue. | `named colour literal in MachineTile.qml` | Exit 0, contract OK. |
| `external-invented-allocation` | `MachineStage.qml` | Replace the external unknown allocation with 8 GiB and 4 vCPU. | `external allocation must remain unknown when the projection omits it` | Exit 0, contract OK. |
| `tile-width-escapes` | `MachineStage.qml` | Make each tile wider than the workspace. | `tile dimensions escape the reviewed range` | Exit 0, contract OK. |
| `overlapping-tiles` | `MachineStage.qml` | Use a negative card gap in the managed Flow. | `Machine tiles overlap` | Exit 0, contract OK. |
| `unavailable-looks-empty` | `MachineStage.qml` | Show the empty host view without requiring available inventory. | `unavailable inventory was presented as empty` | Exit 0, contract OK. |
| `invented-allocation` | `MachineTile.qml` | Turn a missing memory value into 0 GiB. | `missing facts became a classified or plausible default` | Exit 0, contract OK. |
| `state-on-qtobject-caught` | `tests/host_quickshell_qml_wiring_contract.py` | Give QtObject roots the Item.state property in the resolver. | `QML wiring gave a non-Item the Item.state property` | Exit 0, contract OK. |
| `empty-extra-action` | `MachineStage.qml` | Keep the layout switch visible in an actually empty view. | `an empty view must expose only the creation action` | Exit 0, contract OK. |

All twenty-nine deliberate breaks in the final table exited 1, followed by
exit 0 after restoring the saved copy. The first showcase test refused the
existing literal colour; the Item.state regression separately failed before
the resolver correction. The Enter exact-once assertion also failed before
the duplicate handler was removed. These checks establish software behaviour;
Nitro keyboard focus, perceived state light and physical display acceptance
remain open.

### Rendered Machine projection boundary

The cockpit contract parses the host-projection references in `MachineTile`
and the forbidden QML object blocks and lifecycle call tokens in the tile and
dense row. Image types include every name ending in Image and qualified QML
names. The unused former component is removed from the deployment inventory.
Run `python tests/host_quickshell_desktop_cockpit_contract.py` for each break
below, except the inventory mutation, which runs
`python tests/host_quickshell_shared_shell_contract.py`. Save each source before
mutation and restore it before the next check.

| Mutation | File | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- | --- |
| `tile-screencopy` | `MachineTile.qml` | Add `ScreencopyView {}` inside the tile. | `machine module gained backend behavior: ScreencopyView` | Exit 0, contract OK. |
| `tile-image` | `MachineTile.qml` | Add `Image {}` inside the tile. | `machine module gained backend behavior: Image` | Exit 0, contract OK. |
| `tile-animated-image` | `MachineTile.qml` | Add `AnimatedImage {}` inside the tile. | `machine module gained backend behavior: AnimatedImage` | Exit 0, contract OK. |
| `tile-border-image` | `MachineTile.qml` | Add `BorderImage {}` inside the tile. | `machine module gained backend behavior: BorderImage` | Exit 0, contract OK. |
| `dense-icon-image` | `MachineListRow.qml` | Add `IconImage {}` inside the dense row. | `machine module gained backend behavior: IconImage` | Exit 0, contract OK. |
| `tile-qualified-image` | `MachineTile.qml` | Add `QtQuick.Image {}` inside the tile. | `machine module gained backend behavior: Image` | Exit 0, contract OK. |
| `dense-qualified-icon-image` | `MachineListRow.qml` | Add `Quickshell.IconImage {}` inside the dense row. | `machine module gained backend behavior: IconImage` | Exit 0, contract OK. |
| `tile-custom-image` | `MachineTile.qml` | Add `GuestPreviewImage {}` inside the tile. | `machine module gained backend behavior: GuestPreviewImage` | Exit 0, contract OK. |
| `tile-shutdown` | `MachineTile.qml` | Add a `shutdown ()` call. | `machine module gained backend behavior: shutdown(` | Exit 0, contract OK. |
| `tile-destroy` | `MachineTile.qml` | Add a `tile.destroy ()` call. | `machine module gained backend behavior: destroy(` | Exit 0, contract OK. |
| `dense-image` | `MachineListRow.qml` | Add `Image {}` inside the dense row. | `machine module gained backend behavior: Image` | Exit 0, contract OK. |
| `tile-virsh` | `MachineTile.qml` | Add a string property containing the direct hypervisor command `virsh`. | `MachineTile.qml: forbidden virsh` | Exit 0, contract OK. |
| `retired-module-inventory` | `group_vars/all/host-desktop.yml` | Reinsert MachineModule.qml into surface_files. | `shared shell stage invariant changed: surface_files` | Exit 0, contract OK. |

All seven original breaks exited 1 with the listed diagnostic, then 0 after
byte-identical restoration. Before removal, the cockpit contract refused the installed former
component with `unused machine module is still deployed`.
The BorderImage and IconImage mutations initially stayed green: exact-type
matching had lost the former image-subtype refusal. After checking all Image
suffixes, both fail with exit 1 and the listed diagnostic. Qualified and custom
image variants also fail. The six original image/screen-copy/lifecycle breaks
were replayed, along with the direct virsh refusal; each returned 0 after
byte-identical restoration.

### Showcase feedback, header facts and viewport geometry

The executable showcase also selects the shut-off disposable LAB Machine after
the running DEV GPU owner. It checks the exact 7% resting domain mix, real Qt
pointer feedback and selection precedence, external column widths and sphere
padding, a full external row followed by another row, and the complete focused
LAB tile inside the scrolled viewport at both requested sizes.
An additional navigation fixture temporarily adds a second SERVICES tile,
so real Up/Down events can keep column 1 across DEV, SERVICES and LAB.
The single SERVICES tile in the six-Machine fixture would reset focus to
column 0 and could not distinguish nearest-column selection from first-tile
selection. The six-Machine fixture is restored for scrolling and captures.

Save each file, apply one break, run `python tests/machine_showcase_contract.py`,
restore the saved copy and run again. QML paths below are under
`roles/host_desktop_common/files/quickshell/hyperlab/`.

| Mutation | File | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- | --- |
| `header-disposable-fixed` | `MachineContextPane.qml` | Bind the header disposable input to false. | `context header must follow the selected disposable shut-off LAB Machine` | Exit 0, contract OK. |
| `header-domain-fixed` | `MachineContextPane.qml` | Bind the header domain to dev. | `context header must follow the selected disposable shut-off LAB Machine` | Exit 0, contract OK. |
| `header-state-fixed` | `MachineContextPane.qml` | Bind the header state to running. | `context header must follow the selected disposable shut-off LAB Machine` | Exit 0, contract OK. |
| `wash-too-heavy` | `MachineTile.qml` | Increase the resting domain mix from 0.07 to 0.5. | `tile domain wash must remain the subtle seven-percent mix` | Exit 0, contract OK. |
| `no-pointer-feedback` | `MachineTile.qml` | Disable the actionable hover/press colour branch. | `hover must lighten the Machine tile wash` | Exit 0, contract OK. |
| `lost-hover-state` | `ShellCard.qml` | Expose hovered as false instead of the existing handler state. | `real pointer motion must hover the Machine tile` | Exit 0, contract OK. |
| `lost-press-state` | `ShellCard.qml` | Expose pressed as false instead of the existing handler state. | `press must retain Machine tile wash feedback` | Exit 0, contract OK. |
| `lost-selected-feedback` | `MachineTile.qml` | Disable selection's colour branch. | `selected tile feedback must take precedence over hover` | Exit 0, contract OK. |
| `external-width-drift` | `MachineStage.qml` | Divide the external grid width independently instead of reusing cardWidth. | `external and managed grid tile widths must match` | Exit 0, contract OK. |
| `external-inset-drift` | `MachineStage.qml` | Use spaceSm for the external sphere's horizontal inset. | `external sphere inset must align with managed grid tiles` | Exit 0, contract OK. |
| `external-final-column-lost` | `MachineStage.qml` | Omit the external GridView's trailing cell gap from its width. | `external grid must fit the same full columns as managed tiles` | Exit 0, contract OK. |
| `focus-follow-disabled` | `WorkspaceFrame.qml` | Redirect the body FocusFollow to chipStrip. | `arrow focus must scroll the complete LAB tile into the viewport` | Exit 0, contract OK. |
| `no-column-affinity` | `MachineStage.qml` | Drop `Math.abs(point.x - origin.x)` from the focus distance. | `Down must keep the nearest second column across domain groups` | Exit 0, contract OK. |
| `no-up-column-affinity` | `MachineStage.qml` | Use zero for the horizontal distance only for Up. | `Up must keep the nearest second column across domain groups` | Exit 0, contract OK. |

All twelve original breaks exited 1 with the listed diagnostic, followed by
exit 0 after byte-identical restoration. The pointer test first failed before the tile's
hover/press fill was restored. The focused LAB tile starts below the viewport;
an activeFocus flag alone cannot satisfy the visibility assertion.
Removing column affinity initially stayed green because all vertical checks
used column 0. Both new mutations now exit 1 at their respective column-1
assertion, then 0 after byte-identical restoration; the restored contract
passes both requested sizes without changing the production focus algorithm.


## Terminal domain spheres

`python tests/cli_domain_spheres_contract.py` runs the four real CLI views with
isolated provider/registry inputs and terminal/pipe streams. Frozen UTF-8 byte
digests pin the previous pipe output and terminal row bodies; the semantic
palette is also shifted independently of appearance colours.

| Mutation | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- |
| `pipe-colour` | In `tools/hyperlabctl/hyperlabctl/cli.py`, replace the stdout TTY condition with true. | `plain output read product inventory` (the read sentinel now runs before frozen-byte checks) | Exit 0, contract OK. |
| `machine-intent-identity` | In `commands/machine.py`, replace `identities.get(record["id"])` with `record["network_profile"]`. | `domain prefix: ('machine', 'list') row 5` | Exit 0, contract OK. |
| `machine-membership-refusal` | In `commands/machine.py`, catch only `ContractError` during classification. | `unknown membership gained an identity: ('machine', 'list')` | Exit 0, contract OK. |
| `plain-vm-inventory` | In `commands/vm.py`, replace `if args.color:` with `if True:`. | `plain output read product inventory` | Exit 0, contract OK. |
| `plain-machine-inventory` | In `commands/machine.py`, replace `if args.color:` with `if True:`. | `plain output read product inventory` | Exit 0, contract OK. |
| `json-colour-guard` | In `cli.py`, remove `not args.json` from the colour policy; run the CLI component suite. | `FAIL json_dispatch_colour -- expected False, got True` | Exit 0, component suite OK. |

The [component mutation catalogue](../tools/hyperlabctl/MUTATIONS.md#terminal-domain-spheres)
records all 33 breaks, including palette-only colour, RGB/indexed conversion,
option/environment policy, neutral provenance, the four call sites and unsafe
palette inputs. Every final break exited 1 and every restored check exited 0.
The initial green duplicate-key and exact-key replays, their independent-refusal
reason and the added isolating fixtures are recorded there as well.

The plain-output read sentinel raises an assertion if VM or Machine list builds
the additional product inventory on a pipe, suppressed terminal or JSON path.
A separate sentinel forbids domain-palette reads on JSON. This catches extra
reads even if their output would have kept every frozen byte unchanged. The
Machine intent mutation now also proves that runtime drift cannot borrow the
record's requested domain colour. See the
[problem note](../problems/cli-machine-intent-colour.md).

The additional `standalone-import` mutation adds a top-level package-relative
import to `render.py`. The focused component suite fails on
`test_status_renderers_still_support_loading_by_filename` with the original
`ImportError`; its restored source passes. The existing desktop cockpit
contract also passes without changes. See the
[problem note](../problems/cli-render-standalone-import.md).


## GPU prepare XML and reviewed QEMU arguments

The checks run copied hook/helper artifacts in temporary directories, with
only the fixed installed paths and the policy owner's fixture uid substituted.
No live libvirt, GPU or trust state is used. All prepare cases, including the
existing transaction races, supply representative XML. The reference-domain
positive control is rendered by the real guest/VFIO planners and domain
Jinja template in `tests/arch_dev_vfio_hardware_gate_contract.py`.

Each of the following breaks was observed red (exit 1) and its restored
predicted check green (exit 0). No mutation stayed green.

| Case | Invariant broken | Observed red check |
|---|---|---|
| Q1 | Ignore an unmapped QEMU namespace extension | Bats renamed-namespace vfio-pci refusal |
| Q2 | Accept trailing arguments after the reviewed four | XML contract extra argument accepted, state changed |
| Q3 | Inspect only the literal `qemu` prefix | Bats renamed-namespace refusal |
| Q4 | Match ordered hostdev text with no space around `=` | Bats structural PCI/hostdev interface refusal |
| Q5 | Reject every command-line block | Real rendered Looking Glass XML refused |
| Q6 | Ignore helper failure | Bats helper that fails after a valid answer |
| Q7 | Treat malformed XML as success | Bats missing/malformed mapped XML refusal |
| Q8 | Fall back to transport defaults on invalid policy | XML contract invalid/duplicate policy accepted |
| Q9 | Ignore the opened policy inode's owner | XML contract wrong-owner policy accepted |
| Q10 | Install the helper owned by an unprivileged user | Actual task parameter evaluation rejects ownership |
| Q11 | Hard-code policy transport values | Actual policy render ignores changed host configuration |
| Q12 | Ignore a second command-line block | XML contract duplicate block accepted |
| Q13 | Allow a document type and entity substitution | XML contract document type accepted |
| Q14 | Follow the transport policy symlink | XML contract redirected policy accepted |
| Q15 | Ignore the domain XML's name | XML contract name mismatch accepted |
| Q16 | Remove the XML input bound | XML contract oversized document accepted |
| Q17 | Ignore the host-owned policy inside the helper | XML contract configured Looking Glass XML refused |
| Q18 | Run the helper without Python isolation (`-I`) | XML contract shadow `json.py` imported, reviewed XML refused |

The XML contract's argument-drift table also covers changed driver, path,
size, share flag, device/backend ids and extra object properties. Its shape
cases cover empty blocks, unknown attributes/children/text, environment
nodes and orphan namespace elements. Refusals are checked both over existing
trust bytes and before any state directory exists. The policy checks include
missing, malformed, duplicate-key, unreadable, writable and redirected inputs;
installation evaluates root ownership, modes and publication order. These
are software proofs, not hardware acceptance or confinement of a hostile
host owner.

Replay from the repository root on an otherwise idle tree. Each source file
is copied before it is changed and restored in `finally`, including its mode;
no Git restoration is used. Each mutation runs only its predicted check,
then the same check after restoration:

```bash
python - <<'PY'
from pathlib import Path
import shutil
import subprocess
import tempfile

root = Path.cwd()
helper = Path('roles/gpu_handoff/files/xml-preflight.py')
hook = Path('roles/gpu_handoff/files/qemu')
tasks = Path('roles/gpu_handoff/tasks/main.yml')
policy = Path('roles/gpu_handoff/templates/looking-glass.json.j2')
contract = ['python', 'tests/gpu_handoff_xml_contract.py']
mutations = [
    ('Q1-ignore-unmapped-extension', helper,
     [('require(not extensions,', 'require(True,')],
     ['bats', '--filter', 'unmapped renamed', 'tests/hook.bats'], 'not ok 1'),
    ('Q2-allow-extra-arguments', helper,
     [('len(args) == 4', 'len(args) >= 4'),
      ('[node.get("value") for node in args] == expected', '[node.get("value") for node in args][:4] == expected')],
     contract, 'unreviewed QEMU command-line'),
    ('Q3-literal-qemu-prefix', helper,
     [('    if not mapped:\n', '    if b"<qemu:commandline" not in raw:\n        extensions = []\n    if not mapped:\n')],
     ['bats', '--filter', 'unmapped renamed', 'tests/hook.bats'], 'not ok 1'),
    ('Q4-ordered-hostdev-text', helper,
     [('require(not any(node.tag == "hostdev" and node.get("type") == "pci"\n'
       '                        or node.tag == "interface" and node.get("type") == "hostdev"\n'
       '                        for node in root.iter()),',
       '''require(re.search(rb"<hostdev[^>]*type=['\\\"]pci['\\\"]|<interface[^>]*type=['\\\"]hostdev['\\\"]", raw) is None,''')],
     ['bats', '--filter', 'unmapped PCI and', 'tests/hook.bats'], 'not ok 1'),
    ('Q5-reject-all-commandline', helper,
     [('    blocks = root.findall', '    require(False, "unreviewed QEMU command-line")\n    blocks = root.findall')],
     ['python', 'tests/arch_dev_vfio_hardware_gate_contract.py'], 'rendered Looking Glass XML refused'),
    ('Q6-ignore-helper-failure', hook,
     [('    echo "gpu-handoff: XML preflight failed: refusing" >&2\n    exit 1',
       '    echo "gpu-handoff: XML preflight failed: refusing" >&2\n    :')],
     ['bats', '--filter', 'fails after a valid answer', 'tests/hook.bats'], 'not ok 1'),
    ('Q7-ignore-malformed-xml', helper,
     [('        raise Refusal("invalid domain XML: malformed document") from error', '        return')],
     ['bats', '--filter', 'missing or malformed', 'tests/hook.bats'], 'not ok 1'),
    ('Q8-ignore-invalid-policy', helper,
     [('            raise Refusal(f"invalid Looking Glass policy: {error}") from error',
       '            device, size = "/dev/kvmfr0", 67108864')],
     contract, 'invalid Looking Glass policy'),
    ('Q9-ignore-policy-owner', helper,
     [(' and info.st_uid == POLICY_OWNER', '')], contract, 'unsafe Looking Glass policy'),
    ('Q10-user-owned-install', tasks,
     [('    dest: /etc/gpu-handoff/xml-preflight.py\n    owner: root',
       '    dest: /etc/gpu-handoff/xml-preflight.py\n    owner: nobody')],
     contract, 'AssertionError'),
    ('Q11-hardcode-transport-limits', policy,
     [(policy.read_text(), '{"device":"/dev/kvmfr0","size_bytes":67108864}\n')],
     contract, 'transport policy is hard-coded'),
    ('Q12-ignore-duplicate-block', helper,
     [('len(blocks) == 1', 'len(blocks) >= 1'), (' and extensions == [block, *args]', '')],
     contract, 'unreviewed QEMU command-line'),
    ('Q13-allow-document-type', helper,
     [('        raise Refusal("invalid domain XML: document types are not allowed")', '        return')],
     contract, 'invalid domain XML'),
    ('Q14-follow-policy-symlink', helper,
     [('os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK', 'os.O_RDONLY | os.O_NONBLOCK')],
     contract, 'Looking Glass policy'),
    ('Q15-ignore-domain-name', helper,
     [('require(len(names) == 1 and names[0].text == domain,', 'require(True,')],
     contract, 'domain name mismatch'),
    ('Q16-ignore-xml-size-bound', helper,
     [('0 < len(raw) <= MAX_XML_BYTES', '0 < len(raw)'),
      ('sys.stdin.buffer.read(MAX_XML_BYTES + 1)', 'sys.stdin.buffer.read()')],
     contract, 'invalid domain XML'),
    ('Q17-ignore-host-transport-policy', helper,
     [('    expected = [', '    device, size = "/dev/kvmfr0", 67108864\n    expected = [')],
     contract, 'configured Looking Glass XML refused'),
    ('Q18-unisolated-helper', hook,
     [('/usr/bin/python3 -I "${XML_PREFLIGHT}"', '/usr/bin/python3 "${XML_PREFLIGHT}"')],
     contract, 'isolated helper refused reviewed XML'),
]
with tempfile.TemporaryDirectory(prefix="gpu-xml-mutations-") as temporary:
    for name, path, edits, command, reason in mutations:
        backup = Path(temporary) / (name + "-" + path.name)
        shutil.copy2(path, backup)
        mutated = path.read_text()
        for old, new in edits:
            assert mutated.count(old) == 1, (name, old)
            mutated = mutated.replace(old, new, 1)
        try:
            path.write_text(mutated)
            red = subprocess.run(command, text=True, capture_output=True, check=False, timeout=60)
            assert red.returncode != 0 and reason in red.stdout + red.stderr, (name, red)
        finally:
            shutil.copy2(backup, path)
        green = subprocess.run(command, text=True, capture_output=True, check=False, timeout=60)
        assert green.returncode == 0, (name, green)
        print(f"{name}: red; restored green")
PY
```

### Guards another refusal would mask, and the standard Template

Each guard below was correct, but no fixture failed when it alone was
removed: a later edit could have dropped it unnoticed. The XML contract now
has one fixture per guard, and the bats setup refuses to run when a fixed
installed path is not substituted exactly once, so a suite run as root can
never exercise the installed helper or policy instead of this tree's. The
contract also renders a `workstation-dev-standard` Machine (ADR 0019's first
lease Template, default run without the GPU) through the Machine factory,
VM spec projection, guest planner and domain template, and requires the hook
to accept it without creating or changing ladder state. That case is a
positive control; the refusal paths it could hide are Q1, Q4 and Q5.

Each break was observed red (exit 1, with the predicted reason) and the
restored check green (exit 0). No mutation stayed green.

| Case | Invariant broken | Observed red check |
|---|---|---|
| Q19 | Accept more than one `<name>` | XML contract duplicate-name fixture accepted |
| Q20 | Follow a symlinked helper | XML contract redirected helper ran the reviewed XML |
| Q21 | Follow a redirected policy directory | XML contract redirected-directory fixture accepted |
| Q22 | Read a policy of any size | XML contract 4097-byte policy accepted |
| Q23 | Read a non-regular policy | XML contract FIFO policy refused for the wrong reason |
| Q24 | Ignore text after an argument | XML contract tail fixture accepted |
| Q25 | Rename an installed path literal in the hook | Bats setup refuses; every test fails |

Replay from the repository root, as above:

```bash
python - <<'PY'
from pathlib import Path
import shutil
import subprocess
import tempfile

helper = Path('roles/gpu_handoff/files/xml-preflight.py')
hook = Path('roles/gpu_handoff/files/qemu')
contract = ['python', 'tests/gpu_handoff_xml_contract.py']
mutations = [
    ('Q19-allow-duplicate-name', helper,
     [('require(len(names) == 1 and', 'require(len(names) >= 1 and')],
     contract, 'domain name mismatch'),
    ('Q20-follow-helper-symlink', hook,
     [(' || -L "${XML_PREFLIGHT}" ]]', ' ]]')],
     contract, 'XML preflight missing, redirected or unreadable'),
    ('Q21-follow-policy-parent-symlink', helper,
     [('    require(not any(parent.is_symlink() for parent in path.parents),\n'
       '            "unsafe Looking Glass policy: redirected directory")\n', '')],
     contract, 'redirected directory'),
    ('Q22-unbounded-policy', helper,
     [('    require(len(raw) <= 4096, "invalid Looking Glass policy: too large")\n', '')],
     contract, 'too large'),
    ('Q23-accept-non-regular-policy', helper,
     [('require(stat.S_ISREG(info.st_mode) and info.st_uid', 'require(info.st_uid')],
     contract, 'regular file'),
    ('Q24-ignore-argument-tail', helper,
     [('\n                    and not (node.tail or "").strip() for node in args),', ' for node in args),')],
     contract, 'unreviewed QEMU command-line'),
    ('Q25-unchecked-bats-substitution', hook,
     [('/etc/gpu-handoff/looking-glass.json', '/etc/gpu-handoff/looking-glass-policy.json')],
     ['bats', '--filter', 'missing or malformed', 'tests/hook.bats'], 'looking-glass.json exactly once'),
]
with tempfile.TemporaryDirectory(prefix="gpu-xml-mutations-") as temporary:
    for name, path, edits, command, reason in mutations:
        backup = Path(temporary) / (name + "-" + path.name)
        shutil.copy2(path, backup)
        mutated = path.read_text()
        for old, new in edits:
            assert mutated.count(old) == 1, (name, old)
            mutated = mutated.replace(old, new, 1)
        try:
            path.write_text(mutated)
            red = subprocess.run(command, text=True, capture_output=True, check=False, timeout=300)
            assert red.returncode != 0 and reason in red.stdout + red.stderr, (name, red)
        finally:
            shutil.copy2(backup, path)
        green = subprocess.run(command, text=True, capture_output=True, check=False, timeout=300)
        assert green.returncode == 0, (name, green)
        print(f"{name}: red; restored green")
PY
```

### The shell under a GPU held outside the policy

`tests/host_quickshell_runtime_contract.py` feeds the shell a real backend
trust payload (TrustProvider, document build and `waybar_field`, as
`hyperlabctl watch --field trust` publishes it) for a running domain outside
both GPU policy surfaces that holds a PCI hostdev, after a recorded DEV/2
claim. The shell must drop the rung, read **Unknown, reboot to reset** on the
Boot claim row and the rail badge, and not bring a rung back when the next
read fails. Each break was observed red with the predicted message and the
restored contract green.

| Case | Invariant broken | Observed red check |
|---|---|---|
| S1 | ShellState ignores the outside-policy statement | "an outside-policy holder kept the recorded rung" |
| S2 | The Boot claim row keeps its normal text | "an outside-policy holder rendered as" |
| S3 | The rail badge keeps its normal text | "the rail hid an outside-policy holder" |

Replay from the repository root:

```bash
python3 - <<'PY'
from pathlib import Path
import shutil
import subprocess
import tempfile

base = Path('roles/host_desktop_common/files/quickshell/hyperlab')
state, badge, instrument = base / 'ShellState.qml', base / 'GpuBadge.qml', base / 'OwnershipInstrument.qml'
contract = ['python3', 'tests/host_quickshell_runtime_contract.py']
mutations = [
    ('S1-outside-policy-ignored', state,
     [('            && parsed.ladder === "outside-policy"\n', '            && parsed.ladder === "never"\n')],
     'an outside-policy holder kept the recorded rung'),
    ('S2-row-keeps-claim-text', instrument,
     [('                    if (instrument.claimOutsidePolicy)\n                        return "Unknown, reboot to reset";\n\n', '')],
     'an outside-policy holder rendered as'),
    ('S3-rail-quiet', badge,
     [('        if (badge.claimOutsidePolicy)\n            return "Unknown, reboot to reset";\n\n', '')],
     'the rail hid an outside-policy holder'),
]
with tempfile.TemporaryDirectory() as temporary:
    for name, path, edits, reason in mutations:
        backup = Path(temporary) / (name + path.name)
        shutil.copy2(path, backup)
        text = path.read_text()
        for old, new in edits:
            assert text.count(old) == 1, (name, old)
            text = text.replace(old, new, 1)
        try:
            path.write_text(text)
            red = subprocess.run(contract, text=True, capture_output=True, check=False, timeout=900)
            assert red.returncode != 0 and reason in red.stdout + red.stderr, (name, red.stdout[-800:], red.stderr[-800:])
        finally:
            shutil.copy2(backup, path)
        print(f"{name}: red; restored", flush=True)
    green = subprocess.run(contract, text=True, capture_output=True, check=False, timeout=900)
    assert green.returncode == 0, green.stdout[-800:]
    print("restored contract green")
PY
```

### Review: the named holder on the rail and Looking Glass on a product identity

Two cases from the review of the GPU-holder report. The rail badge is now
also checked with the outside domain as the GPU's named owner: the owner
leads and the reboot instruction rides in the qualifier label
(`gpu-badge-claim-qualifier`). The XML contract renders the
`workstation-dev-standard` Machine identity a second time through the same
domain template with its VFIO branch and the reviewed Looking Glass block,
transport from the host policy, and feeds it to the hook under a fixture-only
`domains.d` mapping. That is a guard test, not a lease shape: ADR 0019's
two-shape planner is unbuilt. It is refused while unmapped and accepted, at
rung 2, once mapped.

| Case | Invariant broken | Observed red check |
|---|---|---|
| S4 | The qualifier label is hidden when the GPU has a named owner | "the rail dropped the reboot instruction for a named holder" |
| Q26 | The helper accepts Looking Glass only for the reference domain name | XML contract "product Machine Looking Glass XML refused"; the reference render (`tests/arch_dev_vfio_hardware_gate_contract.py`) and the default-boot case stayed green |

Replay from the repository root:

```bash
python3 - <<'PY'
from pathlib import Path
import shutil
import subprocess
import tempfile

G = Path('roles/host_desktop_common/files/quickshell/hyperlab/GpuBadge.qml')
X = Path('roles/gpu_handoff/files/xml-preflight.py')
mutations = [
    ('S4-qualifier-hidden-when-held', G,
     [('            visible: badge.ownershipLeads && badge.claimProblem\n',
       '            visible: badge.ownershipLeads && badge.claimProblem && !badge.held\n')],
     ['python3', 'tests/host_quickshell_runtime_contract.py'],
     'the rail dropped the reboot instruction for a named holder'),
    ('Q26-looking-glass-for-reference-only', X,
     [('    blocks = root.findall(f"./{{{QEMU}}}commandline")\n',
       '    require(domain == "arch-dev-vfio", "unreviewed QEMU command-line: reference domain only")\n'
       '    blocks = root.findall(f"./{{{QEMU}}}commandline")\n')],
     ['python3', 'tests/gpu_handoff_xml_contract.py'], 'product Machine Looking Glass XML refused'),
]
with tempfile.TemporaryDirectory(prefix="r2-mutations-") as temporary:
    for name, path, edits, command, reason in mutations:
        backup = Path(temporary) / (name + "-" + path.name)
        shutil.copy2(path, backup)
        text = path.read_text()
        for old, new in edits:
            assert text.count(old) == 1, (name, old)
            text = text.replace(old, new, 1)
        try:
            path.write_text(text)
            red = subprocess.run(command, text=True, capture_output=True, check=False, timeout=900)
            out = red.stdout + red.stderr
            assert red.returncode != 0 and reason in out, (name, red.returncode, out[-600:])
            if name.startswith('Q26'):
                # The reference render and the default boot still pass.
                other = subprocess.run(['python3', 'tests/arch_dev_vfio_hardware_gate_contract.py'],
                                       text=True, capture_output=True, check=False, timeout=900)
                assert other.returncode == 0, ('Q26 reference', other.stdout[-600:])
                assert 'rendered workstation-dev-standard refused' not in out, 'Q26 default boot'
        finally:
            shutil.copy2(backup, path)
        green = subprocess.run(command, text=True, capture_output=True, check=False, timeout=900)
        assert green.returncode == 0, (name, 'restored check not green')
        print(f"{name}: red; restored green", flush=True)
PY
```

### Only real passthrough moves the ladder

The preflight answers an accepted domain with one word and the hook ranks a
mapped domain only when that word is `passthrough` (ADR 0019, the hook's part;
[the policy](../docs/gpu-handoff-policy.md)). Run on 2026-12-26. Each break was
observed red with the reason in the replay, and its restored check green.

| Case | Invariant broken | Observed red check |
|---|---|---|
| Q27 | The preflight always answers `passthrough` | Bats: a mapped domain without passthrough moved the rung; XML contract "a run without passthrough moved the rung" |
| Q28 | Only `type='pci'` host devices count | Bats: the USB device was not ranked; with the USB case left out, the mediated device |
| Q29 | A hostdev interface does not count | Bats: the hostdev interface was not ranked |
| Q30 | The hook leaves on `none` before it reads the rotation | Bats: a corrupt rotation accepted |
| Q31 | Any answer other than `passthrough` is read as `none` | Bats: an empty answer accepted |
| Q32 | The hook leaves on `none` after taking the lock | Bats: a fresh boot gained a state directory |
| Q33 | The hook prints the answer | Bats: the accepted start printed output |
| Q34 | The Looking Glass arguments count as passthrough | XML contract "a run without passthrough moved the rung" |
| Q35 | A refusal also prints an answer | XML contract "helper answered 'none\n', not ''" |

Q1 to Q26 were replayed the same day. Only Q6 (ignore helper failure) had
stayed green against its first check: a helper that fails without an answer is
now refused by the answer check too. Its check is now the helper that fails
after a valid answer, which is red on that break.

The replay runs each break in its own copy of the tree, four at a time:

```bash
python - <<'PY'
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
import tempfile

helper = 'roles/gpu_handoff/files/xml-preflight.py'
hook = 'roles/gpu_handoff/files/qemu'
contract = ['python', 'tests/gpu_handoff_xml_contract.py']


def bats(name):
    return ['bats', '--filter', name, 'tests/hook.bats']


answer = '    print("passthrough" if carries_passthrough(root) else "none")\n'
early = '[[ "${xml_answer}" == "passthrough" ]] || exit 0\n'
refuse = '''if [[ "${xml_answer}" != "passthrough" && "${xml_answer}" != "none" ]]; then
    echo "gpu-handoff: XML preflight gave no valid passthrough answer: refusing" >&2
    exit 1
fi
'''
rotation = 'trust=""\nrotation_entries=0\n'
locked = 'if [[ -L "${STATE_FILE}" || ( -e "${STATE_FILE}" && ! -f "${STATE_FILE}" ) ]]; then\n'
devices = '''    return any(node.tag == "hostdev"
               or node.tag == "interface" and node.get("type") == "hostdev"
'''
mutations = [
    ('Q27-always-passthrough', helper, [(answer, '    print("passthrough")\n')],
     bats('leaves any recorded rung'), 'not ok 1'),
    ('Q27-always-passthrough-contract', helper, [(answer, '    print("passthrough")\n')],
     contract, 'a run without passthrough moved the rung'),
    ('Q28-pci-hostdev-only', helper,
     [(devices, devices.replace('"hostdev"\n', '"hostdev" and node.get("type") == "pci"\n', 1))],
     bats('every kind of host device'), "device: <hostdev mode='subsystem' type='usb'/>"),
    ('Q29-ignore-hostdev-interface', helper,
     [(devices, '    return any(node.tag == "hostdev"\n')],
     bats('every kind of host device'), 'device: <interface'),
    ('Q30-exit-before-rotation', hook, [(early, ''), (rotation, early + rotation)],
     bats('broken rotation or profile'), 'broken: corrupt'),
    ('Q31-other-answer-is-none', hook, [(refuse, '')],
     bats('any other answer'), "answer: ''"),
    ('Q32-exit-after-the-lock', hook, [(early, ''), (locked, early + locked)],
     bats('no ladder state on a fresh boot'), 'not ok 1'),
    ('Q33-hook-prints-the-answer', hook, [(refuse, refuse + 'echo "${xml_answer}"\n')],
     bats('leaves any recorded rung'), 'not ok 1'),
    ('Q34-looking-glass-is-passthrough', helper,
     [(answer, answer.replace('carries_passthrough(root)', 'carries_passthrough(root) or b"commandline" in raw'))],
     contract, 'a run without passthrough moved the rung'),
    ('Q35-refusal-with-an-answer', helper,
     [('file=sys.stderr)\n        return 1', 'file=sys.stderr)\n        print("none")\n        return 1')],
     contract, "helper answered 'none\\n', not ''"),
]


def replay(case):
    name, path, edits, command, reason = case
    # Each break lives in its own copy: the working tree is never changed.
    with tempfile.TemporaryDirectory(prefix='gpu-answer-mutations-') as temporary:
        tree = Path(temporary) / 'tree'
        shutil.copytree('.', tree, symlinks=True, ignore=shutil.ignore_patterns('.git'))
        target = tree / path
        original = target.read_text()
        mutated = original
        for old, new in edits:
            assert mutated.count(old) == 1, (name, old)
            mutated = mutated.replace(old, new, 1)
        target.write_text(mutated)
        red = subprocess.run(command, cwd=tree, text=True, capture_output=True, check=False, timeout=300)
        assert red.returncode != 0 and reason in red.stdout + red.stderr, (name, red)
        target.write_text(original)
        green = subprocess.run(command, cwd=tree, text=True, capture_output=True, check=False, timeout=300)
        assert green.returncode == 0, (name, green)
    return f'{name}: red; restored green'


with ThreadPoolExecutor(max_workers=4) as pool:
    for line in pool.map(replay, mutations):
        print(line)
PY
```

## Palette output variant names

The Quickshell writer deliberately includes the current variant in its top-level
JSON `name`. Colour masking and banner normalization left that value intact,
so committed fragments failed structural parity. `verify_output.py` now replaces
only the generated top-level `name` line for that file's own variant. The
comparison marker is unquoted, so an incorrect JSON string value of `"V"`
cannot impersonate the normalized name. Coverage reporting, colour masking and
stray-colour rejection retain their existing behaviour.

`python tests/palette_verify_output_contract.py` copies the committed fragments
to a temporary directory and invokes the real verifier. Unchanged output must
print `OUTPUT: OK`; a wrong name or an extra key in one variant must fail with
`different structure`. Other string fields, nested names and other formats
remain subject to parity, and an out-of-palette colour still fails. The contract
is discovered by the existing `tests/*_contract.py` verification loop.

Save `tools/palette/verify_output.py` before each following break, make only the
listed edit, run the selected test, then copy back the saved source and rerun
that same test. Each command has the form:

```bash
python tests/palette_verify_output_contract.py PaletteVerifyOutputContract.TEST
```

| Mutation | Break in `tools/palette/verify_output.py` | TEST | Observed red / restored green |
| --- | --- | --- | --- |
| `remove-normalization` | Delete the Quickshell filename-guarded name-normalization block. | `test_committed_output_passes` | Exit 1, unchanged output reports Quickshell `different structure`; exit 0 after restoration. |
| `all-variant-names` | Replace the own-variant replacement with a loop over `variants`, replacing each `name` rather than only `variant`. | `test_wrong_variant_name_fails` | Exit 1, another variant's name was accepted; exit 0 after restoration. |
| `quoted-marker` | Change the replacement line's unquoted `V` to `"V"`. | `test_wrong_variant_name_fails` | Exit 1, the literal name `V` was accepted; exit 0 after restoration. |
| `all-formats` | Replace `if filename == "hyperlab-palette-quickshell.json":` with `if True:`. | `test_other_formats_are_not_normalized` | Exit 1, differing names in Rasi were accepted; exit 0 after restoration. |
| `nested-names` | Replace the normalization with `shape = shape.replace(f'"name": "{variant}"', '"name": V')`. | `test_nested_names_are_not_normalized` | Exit 1, differing nested names were accepted; exit 0 after restoration. |
| `discard-structure` | Replace `shapes.append(shape)` with `shapes.append("" if filename == "hyperlab-palette-quickshell.json" else shape)`. | `test_extra_key_in_one_variant_fails` | Exit 1, an extra JSON key was accepted; exit 0 after restoration. |
| `ignore-stray-colours` | Replace `if stray:` with `if False:`. | `test_stray_colour_still_fails` | Exit 1, an out-of-palette colour was accepted; exit 0 after restoration. |

Every listed mutation was observed red and the same check green after
byte-identical restoration. No mutation stayed green. Before the implementation,
the complete seven-test contract failed only on unchanged committed output;
after restoration all seven tests passed.

## The bar core follows focus

[ADR 0064](../docs/adr/0064-spheres-are-machines.md) makes the core of the
product glyph in the host bar a trust indicator. `tests/bar_core_focus_contract.py`
runs Sway and Hyprland focus fixtures through the real compositor adapter,
the real `ShellState` in the runtime harness, the real provenance resolver
and the real bar, then reads the captured pixels of the core and the focus
sphere, the words and the accessible name. Every fixture window carries a
title that names another Machine.

Each break changes one file. Replay one at a time from a saved copy, run
`python tests/bar_core_focus_contract.py`, restore the copy and run it again.
`resolver-reads-title` edits `tools/surface_provenance.py`; every other break
edits a file in `roles/host_desktop_common/files/quickshell/hyperlab/`.

| Mutation | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- |
| `title-mapping` | `ShellState.focusedMachineFor()` first maps any inventory name found in `state.focusPayload.title` to that Machine. | `the focus mapping reads state.focusPayload` | Exit 0, contract OK. |
| `title-kept` | `applyFocusPayload()` keeps the adapter's `title` in `focusPayload`. | `sway: "the focused window title entered shell state"` | Exit 0, contract OK. |
| `resolver-reads-title` | `resolve()` refuses any surface with a non-empty `title`. | `sway/host: the resolver answer follows the title 'dev-01'` | Exit 0, contract OK. |
| `unknown-host-grey` | `HyperLabBar.qml` draws an unplaced focus as a filled core in `provenanceColor("host")` (`coreHollow: false`). | `sway: "a surface still being resolved kept the previous answer"` | Exit 0, contract OK. |
| `unknown-hollow-grey` | The hollow Unknown outline takes `provenanceColor("host")` instead of `textPrimary`. | `sway/unmapped: Unknown is drawn in the host colour: (138, 147, 157)` | Exit 0, contract OK. |
| `unknown-keeps-domain` | The hollow Unknown outline keeps the last proven `coreFill`. | `sway/unmapped: Unknown is drawn in the dirty colour: (253, 156, 68)` | Exit 0, contract OK. |
| `words-without-domain` | `focusedMachine.words` becomes the Machine name alone. | `sway: "an unconfirmed Machine state was drawn, or its domain was lost"` | Exit 0, contract OK. |
| `coloured-words` | `ProvenanceBadge.qml` draws a Machine's words in its domain colour. | `sway/dev: the focus words carry a colour; the sphere and the core do` | Exit 0, contract OK. |
| `fade-ignores-reduced-motion` | Delete the `bar.tokens.reducedMotion` branch of `followCore()`. | none: exit 0 (see below) | Exit 0, contract OK. |
| `fade-fixed-duration` | Delete that branch and set the fade's `duration` to `180` instead of `motionExpand`. | `sway: "reduced motion still faded the core"` | Exit 0, contract OK. |
| `no-fade` | `followCore()` sets `coreLevel` to 1 instead of starting the fade. | `sway: "a new core colour did not fade in"` | Exit 0, contract OK. |
| `contradiction-ignored` | The inventory row that names the Machine in another domain is ignored (`if (false)`). | `sway: "the inventory named another domain and the bar still chose one"` | Exit 0, contract OK. |
| `unresolved-is-host` | `focusedMachineFor()` answers host for an `unresolved` provenance. | `sway/unmapped: the bar placed focus on host` | Exit 0, contract OK. |
| `palette-unchecked` | Remove `theme.provenanceAvailable` from the bar's presentation answer. | `sway: "an incomplete palette left the core and the focus item disagreeing"` | Exit 0, contract OK. |
| `item-reads-shell-answer` | Pass `shellState.focusedMachine` directly to the focus item, bypassing the bar's palette check. | `sway: "an incomplete palette left the core and the focus item disagreeing"` | Exit 0, contract OK. |

Fourteen breaks exited 1 with the diagnostic listed; each restored copy was
byte-identical to the original, and the contract exited 0 after the
restorations. `fade-ignores-reduced-motion` stays green and is equivalent,
not missed: `motionExpand` is already 0 under reduced motion, and a
zero-duration animation lands at once, so the explicit branch is a second
guard. `fade-fixed-duration` removes both guards and is refused.
`unknown-host-grey` is refused by the first focus event, before the pixel
checks, because the core is not hollow while the new surface resolves.
The palette cases remove each `dom_*` key under both host and Machine focus,
check the core, words and accessible name before and after a resolver answer,
and restore the palette without another focus event. The pre-correction bar
failed with the incomplete-palette diagnostic above. Both palette mutations
exited 1, and each byte-identical restoration exited 0.

The inventory-state fixtures also reuse the registered dev viewer with
`crashed` and `unknown`. The core keeps the proven dev colour while the
sphere is an empty neutral outline with a visible state word. Inventory-only
updates and recovery to running need no new focus or resolver answer.
Replay each break below in `ProvenanceBadge.qml`, run the same contract,
restore the saved copy and rerun it.

| Mutation | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- |
| `unsupported-state-word-removed` | Remove the `stateWords` suffix from the visible `words` binding. | `sway: "an unsupported Machine state has no visible state word"` | Exit 0, contract OK. |
| `crashed-normalized-to-running` | Pass `running` to the sphere when `machineState` is `crashed`. | `sway: "an unsupported Machine state was normalized or drawn as supported"` | Exit 0, contract OK. |
| `unconfirmed-state-word-removed` | Replace the `state not confirmed` fallback in `stateWords` with an empty string. | `sway: "an unconfirmed Machine state was drawn, or its domain was lost"` | Exit 0, contract OK. |

All three breaks exited 1. Each saved copy was restored byte-identically,
and the contract exited 0 after each restoration. The expanded contract
failed on the missing state word before the badge correction.

### Painted focus words, unresolved marker and narrow geometry

The focus fixtures include a registered services Machine with a 31-character
name, rendered with crashed, unlisted and stale inventory. The domain/state
label must report `truncated === false`; its painted width and height must fit
inside the badge. Only the name may elide to the right. The unregistered
Looking Glass client keeps `Unknown` and adds a visible `unresolved` marker;
every pending resolver request lacks that marker.

Each of the ten states runs at 1440 and 800 logical pixels under both
compositors. Real item bounds must remain inside the rail and pairwise
separate for identity, workspaces, clock, focus, GPU, system and settings.
The stale-source case also keeps the longer stale GPU and unavailable
workspace readouts. The render option saves all forty captures and their
runtime geometry records.

The long-name cases also use five occupied workspaces, with active workspace
2 and urgent workspace 5 retained. The unlisted and stale-inventory cases at
800 pixels now fold to three visible chips and a counted `+2`; every occupied
workspace is either visible or counted. The clock, focus domain/state words
and required readouts remain separate under both compositor fixtures.

Save each file, make one break, run `python tests/bar_core_focus_contract.py`,
restore the saved copy and rerun the same check. QML paths are under
`roles/host_desktop_common/files/quickshell/hyperlab/`.

| Mutation | File | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- | --- |
| `domain-recombined` | `ProvenanceBadge.qml` | Hide the name label and restore the combined `badge.words` label with bounded width and `ElideMiddle`. | `the painted domain/state words are truncated or escape the focus badge` | Exit 0, contract OK. |
| `unresolved-marker-hidden` | `ProvenanceBadge.qml` | Make the unresolved marker invisible. | `Unknown has no distinct unresolved warning, or shows it for another state` | Exit 0, contract OK. |
| `pending-marked-unresolved` | `ProvenanceBadge.qml` | Show the marker while provenance is resolving too. | `a pending request shows the unresolved warning` | Exit 0, contract OK. |
| `approximate-clock-centre` | `HyperLabBar.qml` | Restore the approximate clock centre based on right-group width and a fixed 40-pixel left reserve. | `sway-800/long-unlisted: provenance-badge overlaps rail-clock on the 800-pixel rail` | Exit 0, contract OK. |
| `narrow-gaps-retained` | `HyperLabBar.qml` | Keep the wide inter-control gaps on narrow rails. | `sway-800/stale: rail-clock overlaps rail-workspaces on the 800-pixel rail` | Exit 0, contract OK. |

All five breaks exited 1 with the listed diagnostic, followed by exit 0 after
each byte-identical restoration. Before correction, the expanded contract
failed separately on the truncated painted label, absent unresolved marker
and narrow overlap. These are software checks; display legibility and real
compositor timing remain hardware acceptance.

An additional capacity mutation exercises the crowded-workspace cases:

| Mutation | File | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- | --- |
| `fixed-workspace-capacity` | `HyperLabBar.qml` | Replace the measured `maximumSlots` binding with `bar.wideRail ? 9 : (bar.mediumRail ? 6 : 4)`. | `sway-800/long-unlisted: rail-clock overlaps rail-workspaces on the 800-pixel rail` | Exit 0, contract OK. |

This break exited 1; its byte-identical restoration exited 0. Before the
capacity correction, the expanded five-workspace test failed with the same
diagnostic. The four captures for long-unlisted and long-stale-inventory at
800 pixels pass the pairwise geometry check under Sway and Hyprland.

The geometry is measured only in the fonts `Tokens.qml` names
([problem](../problems/bar-geometry-measured-in-fallback-fonts.md)). Save
`Tokens.qml`, make one break, run `python tests/bar_core_focus_contract.py`,
restore the saved copy and rerun it.

| Mutation | File | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- | --- |
| `sans-font-substituted` | `Tokens.qml` | `fontSans` names `Inter`, which is not installed. | `sway: "the shell fonts named by Tokens.fontSans and Tokens.fontMono are not installed; the rail geometry would be measured in fallback fonts"` | Exit 0, contract OK. |
| `mono-font-substituted` | `Tokens.qml` | `fontMono` names `JetBrains Mono`, the unpatched family, which is not installed. | the same font refusal | Exit 0, contract OK. |

Both breaks exited 1 and each byte-identical restoration exited 0. The
environment was also broken without editing a file: a local `FONTCONFIG_FILE`
that rejects Adwaita Sans and JetBrainsMono Nerd Font. Before the refusal
existed, that file reproduced the CI diagnostic
`sway-800/stale: rail-clock overlaps rail-workspaces on the 800-pixel rail`.
With Noto as the only fallback, or with only Adwaita Sans kept, it exited 0.
With the refusal, all three fallback sets exit 1 with the font refusal. A
file that loads Ubuntu's `fonts-adwaita-sans` 49.0 and the pinned Nerd Fonts
v3.5.1 archive exits 0, with item bounds identical to the host's.

### Labelled focus segment

Save the QML file before each edit. Run `python tests/bar_core_focus_contract.py`
on the mutated file, restore the saved bytes and repeat. The fixtures send
misleading window titles through both compositor adapters, then capture the
bar with its real resolver answer. The pixel checks sample the border, wash,
sphere, glyph and Machine-name text separately. The accessibility check reads the button's
attached name even when its visible Machine name elides.

| Mutation | Break | Observed failure |
| --- | --- | --- |
| `remember-machine` | In `HyperLabBar.qml`, retain the last answer with kind `machine` and pass it to the badge when the current kind is `unknown`. | The next pending request kept the previous answer. |
| `drop-prefix` | Empty the visible `Focus:` label in `ProvenanceBadge.qml`. | The pending sentence differs from `Focus: unrecognised`. |
| `wrong-network` | Use `provenanceLabel("clean")` for every verified viewer. | The first inventory-state fixture reports `an unsupported Machine state has no visible state word`: its visible sentence no longer equals the fixture sentence. |
| `spoken-name-only` | Remove the network clause from the accessible name. | `sway/dev: accessible name 'Focus: dev-01'`. |
| `no-wash` | Set wash opacity to zero. | Incorrect focus segment wash. |
| `no-rim` | Set border opacity to zero. | Incorrect focus segment border. |
| `literal-wash` | Replace the wash binding with a hex colour. Run `python tests/host_quickshell_workspace_theme_contract.py`. | Shared QML duplicated a palette colour literal. |
| `hidden-outline` | Set the sphere opacity to zero when the kind is `unknown`. | The unmapped sphere has no neutral outline. |
| `nowrap` | Keep the badge grid at two columns even on narrow rails. | At 800 pixels the clock overlaps the stale workspace readout. |
| `unbounded-name` | Give the Machine name its full implicit width. | The long Machine name must elide right without hiding the domain. |
| `ignore-focus-budget` | Give the Host focus answer unlimited width. | After only Host focus refreshes, the clock overlaps the stale workspace warning at 800 pixels. |
| `ignore-machine-budget` | Size the Machine name to the usual name limit without reserving room for stale readouts. | After only the 31-character Machine's focus refreshes, the clock overlaps the workspace warning at 800 pixels. |
| `unwrapped-workspace-warning` | In `WorkspaceStrip.qml`, disable word wrapping for its unavailable message. | The stale workspace warning is truncated or clipped. |
| `self-measured-line-height` | In `WorkspaceStrip.qml`, bind the message's `lineHeight` to `width < implicitWidth ? 1 : 1.3` again. Run the full contract. | `sway`: the workspace message took the wrapped line height although it fits its budget. |
| `self-measured-wrap` | In `WorkspaceStrip.qml`, also size the message with `Math.min(implicitWidth, ...)` instead of the twin. Run the full contract. | The same diagnostic. |
| `short-name-elided` | Limit the name to `tokens.spaceXxl` even when it fits. | The short Machine name is truncated or clipped. |
| `unpainted-name` | Set only the `focus-name` label's opacity to zero. | The managed Machine has no painted foreground inside the name label. Host and unrecognised captures pass. |
| `old-unknown-word` | Make `surfaceLabel` read `Unknown` instead of `unrecognised`. Run `python tests/host_quickshell_runtime_contract.py`. | `provenance`: the rail badge did not say Focus: unrecognised, unresolved, for every window nobody registered. |

Each mutation exited 1. Each byte-identical restoration exited 0 under the
affected check (Sway at 1440 pixels, 800 for the two width cases, the
workspace/theme contract for the literal and the runtime contract for the
old word). The full focus contract exercises
both widths under Sway and Hyprland. The two self-measured breaks exited 0
when only the Sway 800-pixel rail ran. They are red on the 1440-pixel rail,
where both messages fit easily and the text change flips the line height.

## The wiring contract and inherited Item.state

`tests/host_quickshell_qml_wiring_contract.py` recognises `state` through
local inheritance chains ending at `Item`, `Rectangle`, `Text` or `Canvas`
([ADR 0065](../docs/adr/0065-qml-inherited-item-state.md)). A component need
not bind it on its root. `GpuBadge` inherits it through `ShellControl`;
QtObject-based components such as `Icons` do not. Other vocabulary names,
including `icons`, still need a declaration. Runtime contracts check the
actual sphere state values separately.

The table preserves the earlier component-specific rule's results as
historical and records a replay under ADR 0065. The three accepted changes
are valid inherited-property assignments, not missed wiring defects. Replay
one change at a time from a saved copy, run
`python tests/host_quickshell_qml_wiring_contract.py`, restore the copy and
run it again. Every change edits a file in
`roles/host_desktop_common/files/quickshell/hyperlab/`.

| Mutation | Change | Historical result before ADR 0065 | Current observed result | After restoration |
| --- | --- | --- | --- | --- |
| `icons-to-sphere` | `ProvenanceBadge.qml` assigns `icons: badge.icons` to its `MachineSphere`. | Exit 1, stray `icons` on MachineSphere. | Exit 1: `ProvenanceBadge.qml assigns ['icons'] to MachineSphere, which declares no such property`. | Exit 0, contract OK. |
| `sphere-root-unbound` | Delete `state: ""` from the root of `MachineSphere.qml`. | Exit 1, undeclared `state` on MachineSphere. | Exit 0, `OK (56 components)`; Item.state is inherited without a root binding. | Exit 0, contract OK. |
| `state-to-gpu-badge` | `HyperLabBar.qml` assigns `state: "x"` to its `GpuBadge`. | Exit 1, undeclared `state` on GpuBadge. | Exit 0, `OK (56 components)`; GpuBadge inherits Item.state. | Exit 0, contract OK. |
| `unreviewed-root-state` | Bind `state: ""` on `GpuBadge.qml`'s root and assign `state: "x"` to the badge in `HyperLabBar.qml` (two files). | Exit 1 under the component-specific rule. | Exit 0, `OK (56 components)`; the root binding does not change inheritance. | Exit 0, contract OK. |
| `state-to-qtobject` | `shell.qml` assigns `state: "x"` to its QtObject-based `Icons`. | Not run. | Exit 1: `shell.qml assigns ['state'] to Icons, which declares no such property`. | Exit 0, contract OK. |

All five current results match ADR 0065; each byte-identical restoration
exited 0. Historically, a broad rule that counted every root binding also
accepted `unreviewed-root-state`; the later component-specific rule refused
it. Neither historical rule describes today's inherited-property boundary.
Before the original Item.state correction, the unmodified tree itself
failed with an undeclared-state diagnostic on MachineSphere.

## Obsolete render hardware input

`python tests/contract_mutations.py -k obsolete_render_input` discovers four
independent regressions. Each inserts the old argument
`--extra-vars '{"hardware_profiles":{"nitro-3060":{"vfio_ids":["10de:2520","10de:228e"]}}}'`
immediately after the render command in a temporary repository copy. The
static contract inspects `verify.sh`, the parsed CI `run` blocks and the
review package. Only this obsolete input name is forbidden; the actual
`host_profiles` data and render fixtures are unchanged.

Before the guard existed, all four regressions failed because the mutated
input produced no static errors. Adding the guard made the original
entrypoints fail with all three document-specific obsolete-input diagnostics.
Removing the four arguments made the static baseline and all four discovered
regressions pass.

For each replay below, save the clean entrypoint, insert only the old
argument at the named site in a temporary copy, run
`python tests/static_contract.py`, restore the saved bytes and run the same
command again. The standalone script or extracted command block also passed
`bash -n` in every mutated case; no mutated render command was executed.

| Discovered regression | Site | Observed red diagnostic (exit 1) | After byte-identical restoration |
| --- | --- | --- | --- |
| `test_obsolete_render_input_in_local_terminal_branch` | `verify.sh`, the `if ansible-playbook` command | `verify.sh must not pass obsolete hardware_profiles render input` | Exit 0, `static contract: OK`. |
| `test_obsolete_render_input_in_local_captured_branch` | `verify.sh`, the `run ansible-playbook` command | `verify.sh must not pass obsolete hardware_profiles render input` | Exit 0, `static contract: OK`. |
| `test_obsolete_render_input_in_ci` | `.github/workflows/ci.yml`, `render_invariants.run` | `.github/workflows/ci.yml must not pass obsolete hardware_profiles render input` | Exit 0, `static contract: OK`. |
| `test_obsolete_render_input_in_review_command` | `docs/independent-review-package.md`, fenced render command | `docs/independent-review-package.md must not pass obsolete hardware_profiles render input` | Exit 0, `static contract: OK`. |

Each discovered regression requires exactly the listed diagnostic, so an
unrelated failure cannot satisfy it. The existing render-selection contract
initially failed because its exact argv oracle still required the removed
argument. Removing that obsolete expectation restored its green baseline
while retaining exact argv, credential, selection and failure assertions.
The existing missing-privileged-tag mutation also needed its expected
diagnostic updated to the new exact command line. The complete
`python tests/contract_mutations.py` then passed all 67 cases.

## Repository origins under the Doppiari organisation

The repositories moved from the user `importriri` to the organisation
`Doppiari`. The v3 campaign manifest names `Doppiari/hyperlab-ansible` and
`Doppiari/arch-bootstrap` as reviewed origins; the historical v2 manifest
keeps the previous owner `importriri`. GitHub's redirect from the old address is not
accepted as an origin. `tests/release_acceptance_contract.py` holds the
expected owner per version in a handwritten `REPOSITORY_OWNER` oracle,
derives every fixture origin from the manifest `remote` in both the
`https://github.com/<owner>/<repo>.git` and `git@github.com:<owner>/<repo>.git`
forms, and runs a real `repository-proof` that must accept the versioned
owner and refuse the other owner for each repository and each form.

Save the named input to a backup outside the tracked tree before each break,
make only that edit, run the focused check, copy the backup back, compare
bytes and rerun the same check:

```bash
python -B -c 'import sys; sys.path.insert(0,"tests"); import release_acceptance_contract as t; t.test_repository_proof_accepts_only_the_versioned_owner(3)'
python -B -c 'import sys; sys.path.insert(0,"tests"); import release_acceptance_contract as t; t.test_repository_proof_binds_clean_exact_checkouts_and_hashes_logs(3)'
```

| ID | Input and exact break | Focused check | Red observed |
| --- | --- | --- | --- |
| D1 | `release/acceptance.v3.yml`: set only the owner of `repositories.hyperlab_ansible.remote` back to `importriri`. | `test_repository_proof_accepts_only_the_versioned_owner(3)` | `v3 hyperlab_ansible remote is not Doppiari/hyperlab-ansible`. |
| D2 | Same file: set only the owner of `repositories.arch_bootstrap.remote` back to `importriri`. | same as D1 | `v3 arch_bootstrap remote is not Doppiari/arch-bootstrap`. |
| D3 | `tools/release_acceptance.py`: replace `contract["remote"] in remote.removesuffix(".git"),` in the origin require with `True,`. | same as D1 | `v3 accepted hyperlab_ansible origin`, followed by the previous owner's HTTPS origin. |
| D4 | `tests/release_acceptance_contract.py`: in the clean-checkout proof, replace the derived `https_origin(manifest_remote(version, "hyperlab_ansible"))` with a string literal holding the previous owner's HTTPS origin of `hyperlab-ansible`. | `test_repository_proof_binds_clean_exact_checkouts_and_hashes_logs(3)` | `hyperlab_ansible origin differs from Doppiari/hyperlab-ansible`. |

D1–D4 were each observed red (exit 1) and green (exit 0) after
byte-identical restoration. No mutation stayed green. Before the manifest
change the new owner check failed on the unchanged v3 manifest with the D1
diagnostic, and the v2 runs passed throughout. The origin check is a
case-sensitive substring of the origin URL, so a lower-case
`doppiari/...` origin is refused; this section does not change that rule.

## Sfere map sources, geometry and navigation

These breaks were run against the map of ADR 0067. ADR 0069 replaced its
picture with the seal, whose breaks follow in the next section; the map's
`SfereView.qml` lines named below no longer exist.

The map check is `python tests/sfere_view_contract.py`; map-focus uses
`python tests/host_quickshell_focus_navigation_contract.py`. QML filenames below are
under `roles/host_desktop_common/files/quickshell/hyperlab/`. Before each
break, save that file to a separate copy. Make only the named change, run
the check, copy the saved bytes back, compare them and rerun the check.
Never restore from the index over unrelated edits.

The initial contract failed because Sfere was not the first workspace
destination. The small-window fixtures also failed on orbit clearance and
a readout that scrolled out of view before those corrections.

| Mutation | File and break | Observed red diagnostic | Restored |
| --- | --- | --- | --- |
| `undeclared-fixture-pair` | `tests/fixtures/sfere-view.json`: Append `["host", "lab-test", "lab"]` to five-domains links. | fixture contains a pair the network source does not declare | Exit 0, OK. |
| `isolated-link` | `SfereView.qml`: Remove `rows[index].forward === "nat" &&` from the paths predicate. | five-domains checks: "a link is drawn for a pair the network source does not declare" | Exit 0, OK. |
| `domain-radius` | `SfereView.qml`: Multiply the slot orbit by `(slot.entry.sector === "dev" ? 1.2 : 1)`. | five-domains checks: "orbit radius depends on the domain" | Exit 0, OK. |
| `state-orbit` | `SfereView.qml`: Return `entry.sector === "clean"` from inner instead of checking running. | five-domains checks: "orbit radius depends on the domain" | Exit 0, OK. |
| `centre-tint` | `SfereView.qml`: Bind the host core to `provenanceColor("dev")`. | host-alone checks: "the centre is tinted" | Exit 0, OK. |
| `colour-literal` | `SfereView.qml`: Add `property color inventedTone: "red"` on the root. | colour literal in SfereView.qml | Exit 0, OK. |
| `gpu-token` | `SfereView.qml`: Replace `slot.entry.id === view.gpuOwner` with `slot.entry.id === "clean-desk"`. | five-domains checks: "GPU token differs from the ownership source" | Exit 0, OK. |
| `ladder-marks` | `SfereView.qml`: Prepend `false &&` to the needsReboot return expression. | five-domains checks: "ladder mark differs from hyperlabctl trust" | Exit 0, OK. |
| `static-motion` | `SfereView.qml`: Add `NumberAnimation { duration: 10 }` on the root. | the static map gained an animation or a data transport | Exit 0, OK. |
| `collapse-limit` | `SfereView.qml`: Set legibleSpheres to 999 instead of 24. | thirty checks: "collapse lost Machines or drew more than 24 spheres" | Exit 0, OK. |
| `accessible-members` | `SfereView.qml`: Filter lab out of members before building listLines. | five-domains checks: "the screen reader list lost an underlying Machine" | Exit 0, OK. |
| `glyph-route` | `HyperLabBar.qml`: Open machines instead of sfere in onLauncherRequested. | five-domains checks: "the glyph did not open Sfere" | Exit 0, OK. |
| `create-route` | `WorkspaceSurface.qml`: Set machineStage.creating to false in onCreateRequested. | host-alone checks: "Create did not open the existing Create flow" | Exit 0, OK. |
| `map-source-route` | `shell.qml`: Prepend `false &&` to networksMapVisible. | host-alone checks: "opening Sfere did not reuse the enabled Networks reader" | Exit 0, OK. |
| `orbit-clearance` | `SfereView.qml`: Replace the radial-clearance term in neededOuter with zero. | GREEN, exit 0 since each sphere has its own angle (see below). | Exit 0, OK. |
| `orbit-arc-clearance` | `SfereView.qml`: Remove the arc-length term from neededOuter. | twenty-four checks: "spheres overlap" | Exit 0, OK. |
| `focus-centre-tint` | `SfereView.qml`: Bind the host core to the focusedMachine identity when its kind is machine. | five-domains checks: "Machine focus tinted the centre" | Exit 0, OK. |
| `scrolling-readout` | `SfereView.qml`: Subtract scroll.contentX from the fixed legend x binding. | twenty-four checks: "scrolling hid the focused Machine readout" | Exit 0, OK. |
| `pane-route` | `WorkspaceSurface.qml`: set machineStage.creating to true in onMachineRequested. | five-domains checks: "Enter did not open the existing Machine pane" | Exit 0, OK. |
| `plot-height` | `SfereView.qml`: use view.height instead of scroll.height as the minimum sceneHeight. | host-alone checks: "full-size fixture clipped the scene behind the readout" | Exit 0, OK. |
| `map-focus` | `WorkspaceSurface.qml`: pass true instead of false to the map's selectMachine request. | grid-focus: "map selection refocused" | Exit 0, OK. |
| `hover-priority` | `SfereView.qml`: restore unconditional hover-first fallback and make both hover/focus handlers call noteReadout. | five-domains checks: "keyboard focus retained another sphere's hover readout" | Exit 0, OK. |
| `identical-poll` | `SfereView.qml`: bypass adoptLayout's JSON-key guard with `false && key === view.layoutKey`. | five-domains checks: "identical poll moved the readout or the focus" | Exit 0, OK. |
| `forced-reset` | `SfereView.qml`: handle machinesObservedAtChanged by setting slotRepeater.model to an empty array, then restoring view.slots with Qt.callLater. | five-domains checks: "identical poll rebuilt the spheres" | Exit 0, OK. |
| `count-key` | `SfereView.qml`: give groups the machine:group- prefix instead of group:. | key-collision checks: "count sphere key collided with a Machine name" | Exit 0, OK. |
| `shared-angle` | `SfereView.qml`: Give a sector `max(inner, outer)` angles and place each orbit's spheres on its own `(row - 0.5)` fractions, so an outer sphere shares an inner sphere's angle. | twelve-external checks: "a link passes through another sphere" | Exit 0, OK. |
| `heading-clamp` | `SfereView.qml`: Drop the `Math.max`/`Math.min` clamp from the sector heading's y. | twelve-external checks: "a sector heading leaves the view" | Exit 0, OK. |
| `heading-two-lines` | `SfereView.qml`: Set the sector heading Grid to `columns: 1` everywhere. | thirty checks: "a sector heading covers a sphere" | Exit 0, OK. |
| `round-one-heading` | `SfereView.qml`: Both of the two previous breaks together: the round-one heading. | twelve-external checks: "a sector heading leaves the view" | Exit 0, OK. |
| `domain-path` | `SfereView.qml`: Return `view.memberPath([entry.domain])` instead of the entry's attachments. | twelve-external checks: "a link is drawn for a pair the network source does not declare" | Exit 0, OK. |
| `mixed-count` | `SfereView.qml`: Put every non-owner member of a crowded sector in the inner count. | thirty checks: "a count sits on an orbit some of its Machines are not on" | Exit 0, OK. |
| `ipc-sfere` | `ShellIpc.qml`: remove the `workspace sfere` handler. | focus navigation contract: unreviewed openWorkspace routes: {'HyperLabBar.qml': 4, 'ShellIpc.qml': 5, 'ShellSurfaces.qml': 1} | Exit 0, OK. |
| `external-attachment` | `ShellState.qml`: keep `"networks": null` for every outside-domains row. | external-link checks: "map links differ from declared attachments" | Exit 0, OK. |
| `own-name-gap` | `SfereView.qml`: Replace `name.visible` with `false` in the link's fromGap. | twelve-external checks: "a link strikes through its own Machine's name" | Exit 0, OK. |
| `host-word-gap` | `SfereView.qml`: Remove the host-word term from the link's toGap. | five-domains checks: "a link strikes through the host's words" | Exit 0, OK. |
| `host-word-room` | `SfereView.qml`: Remove the host word's height from hostSize. | twelve-external checks: "a declared link is too short to be seen" | Exit 0, OK. |

Thirty-five breaks exited 1 with the named diagnostic; `orbit-clearance`
stayed green. Every one of the thirty-six byte-identical restorations exited
0. The collapse-limit replay guards its secondary count activation so the
missing count cannot mask the primary sphere-count failure. Source checks
refuse colour literals and animations; runtime checks inspect actual drawn
links, radii, host colours, tokens, list entries and navigation. Fixture links
are independently judged against the real net list formatter over repository
network configuration, including the isolated lab network, and from each
row's own attachment: fixture rows attach a dev Machine only to lab, give one
Machine null attachments and another lab plus a NAT network, so a link taken
from the domain is refused.

`orbit-clearance` stays green because two inner and outer spheres no longer
share an angle, and the 260-unit orbit floor already leaves the 32-unit
sphere more than its diameter between the orbits at the top and bottom. The
radial term only adds the 8-unit margin around that; the arc-length term is
what keeps 24 spheres apart in 800x600, and removing it is red. The radial
term stays as a margin, not as a checked invariant.

The identical-poll check keeps the pointer on one sphere and the keyboard
focus on another across a poll that reports the same Machines, then requires
the same readout and focus. Bypassing the layout guard rebuilds the spheres
and loses both, so it is red. A forced delegate reset on every inventory
timestamp is red on the identity check; the scenario then stops on that
recorded failure instead of touching the destroyed spheres. These
observations are software verification only.

## Sfere seal: ports, spokes, heartbeat and atmosphere

The check is `python tests/sfere_view_contract.py`; the geometry B break
also runs `python tests/product_symbol_geometry_contract.py`, the fallback
cards break `python tests/host_quickshell_focus_navigation_contract.py`, and
the two Ambient motion file breaks the `ambient-motion` scenario of
`python tests/host_quickshell_runtime_contract.py`. QML filenames below are
under `roles/host_desktop_common/files/quickshell/hyperlab/`. Before each
break, save the named file to a separate copy; make only the named change,
run the check, copy the saved bytes back, compare them and rerun the check.

The rewritten contract was first red on its layout check, "a network or its
words leave the stage", before the seal's size was solved from the labels'
measured heights.

| Mutation | File and break | Observed red diagnostic | Restored |
| --- | --- | --- | --- |
| `spoke-to-isolated` | `SfereView.qml`: `broken: row.isolated` becomes `broken: false`. | no-machines checks: "sealed port or broken spoke differs from forward isolated" | Exit 0, OK. |
| `invented-port` | `SfereView.qml`: append a `phantom` entry to `ports`. | no-machines checks: "port set differs from the network source" | Exit 0, OK. |
| `blade-ratio` | `IsolationGlyph.qml`: `arcInnerRatio: 0.685` becomes `0.7`. | product symbol: "glyph: arcInnerRatio must be 0.685"; Sfere no-machines checks: "keystone geometry differs from ADR 0056" | Exit 0, OK. |
| `ambient-near-lit` | `SealAmbient.qml`: add a required `litPlaces` input and triple a mote's speed near a lit place; `SfereView.qml` passes the lit places. | the atmosphere gained an input: [..., 'litPlaces', ...] | Exit 0, OK. |
| `stale-beat` | `SfereView.qml`: drop `view.fresh &&` from `beatPending` and `!view.fresh ||` from `updateBeat`. | five-networks checks: "the heart beats with a stale source, or the words do not say so" | Exit 0, OK. |
| `ambient-ignores-reduced` | `SfereView.qml`: drop `&& !view.reduced` from `ambientActive`. | five-networks checks: "reduced motion left something moving" | Exit 0, OK. |
| `ambient-ignores-hidden` | `SfereView.qml`: drop `view.visible &&` from `shown`. | five-networks checks: "a hidden seal kept its clock running" | Exit 0, OK. |
| `lit-without-running` | `SfereView.qml`: `runningCount > 0` becomes `runningCount >= 0` in a network's `lit`. | no-machines checks: "a core is lit where no managed Machine runs, or dark where one does" | Exit 0, OK. |
| `character-keys` | `SfereView.qml`: remove `lab` from `networkCharacters`. | the palette and character tables have different keys | Exit 0, OK. |
| `spoke-colour-literal` | `SealSpoke.qml`: add `property color inventedTone: "red"`. | colour literal in SealSpoke.qml | Exit 0, OK. |
| `second-timer` | `SealAmbient.qml`: add a running 16 ms `Timer`. | the seal must have exactly one timer, at 33 ms | Exit 0, OK. |
| `panel-gateway` | `SfereView.qml`: `gatewayWords` always returns `unknown`. | no-machines checks: "the panel's gateway, DHCP or GPU level differ from net list" | Exit 0, OK. |
| `host-blades-back` | `HostKeystone.qml`: `blades: false` becomes `blades: true` on the glyph. | no-machines checks: "the host keystone draws blades or engraving" | Exit 0, OK. |
| `host-core-provenance-grey` | `HostKeystone.qml`: the core's `colour` becomes `keystone.metal`. | no-machines checks: "the host core is not the luminous grey sphere in the glyph's core" | Exit 0, OK. |
| `host-glow-ignores-light` | `HostKeystone.qml`: the glow's `opacity` becomes `1`. | no-machines checks: "the host glow does not follow the host's light" | Exit 0, OK. |
| `no-fallback-cards` | `SfereView.qml`: the panel's Machines become `[]` when no network is shown. | five-networks checks: "with no network shown, a managed Machine is no longer one card away"; focus navigation: grid-focus: "selectable seal card missing" | Exit 0, OK. |
| `ambient-absent-off` | `ShellState.qml`: an absent `ambient-motion` file sets `ambientMotion` false. | ambient-motion: "ambient-motion file content read wrongly" | Exit 0, OK. |
| `ambient-unknown-on` | `ShellState.qml`: any content but `0` or `false` reads as on. | ambient-motion: "ambient-motion file content read wrongly" | Exit 0, OK. |
| `ambient-faster-front` | `SealAmbient.qml`: a mote's `speed` triples while the sine of its angle exceeds 0.9 (over the front network), using only the inputs it has. | five-networks checks: "a mote's motion depends on where it is" | Exit 0, OK. |
| `whole-spoke-to-isolated` | `SealSpoke.qml`: the line's `strokeColor` ignores `broken`, so a whole spoke is drawn under lab's broken one. | no-machines checks: "the drawn spoke is whole for an isolated network or broken for another" | Exit 0, OK. |
| `port-without-slash` | `HostKeystone.qml`: the slash's `strokeColor` is always clear. | no-machines checks: "the drawn port is open for an isolated network or sealed for another" | Exit 0, OK. |
| `panel-empty-ignores-inventory` | `SfereView.qml`: drop the unreadable-inventory branch of `detail.empty`. | five-networks checks: "an unreadable Machine inventory reads as an empty network in the panel" | Exit 0, OK. |
| `electron-bright-stale` | `SfereView.qml`: a ring's `running` ignores `machinesCurrent`. | stale checks: "an electron is not bright exactly while its Machine runs and the inventory is current" | Exit 0, OK. |

All twenty-one breaks exited 1 with the diagnostic listed, and every
restored copy was byte-identical and exited 0. `ambient-near-lit` is refused
by the source check before any scene runs, because it adds an input. That
check alone is not enough: the seal's geometry already tells the atmosphere
where the front network stands, and `ambient-faster-front` speeds the dust
there without a new input. The runtime check catches it: every mote's `x`
and `y` must be the projection of its place on the seal's unit plane and its
rise, and it must turn at one steady rate and rise at another for ten
simulated minutes, so its motion cannot depend on where it is. The first
version of that runtime check compared each speed near a network with the
largest speed of all, which no speed can exceed, and could not fail.

The isolation breaks act on the drawing, not on the properties the view
passes: the contract reads the `strokeColor` and `fillColor` of the named
ShapePaths of every spoke and port. `spoke-to-isolated` above flips the
property; `whole-spoke-to-isolated` and `port-without-slash` leave it right
and break what is drawn. These observations are software verification
only.

### Seal tick name on the CI runtime

Save `roles/host_desktop_common/files/quickshell/hyperlab/SealAmbient.qml`,
then rename both occurrences of `majorTick` to `long`. On Ubuntu 26.04's
Qt 6.10.2, `python tests/bar_core_focus_contract.py` exits 1 on the Sway
fixture. Qt expects an identifier at the declaration and cannot load
`SealAmbient`. Arch's Qt 6.11.2 accepts the mutation. Restore the saved
file and rerun the same command. Both compositor fixtures pass on Qt 6.10.2.

## The glass network sphere and its compiled shader

The check is `python tests/network_sphere_contract.py`, which `verify.sh`
level 0j runs with its verdicts shown; the manifest part alone is
`python tests/network_sphere_contract.py --manifest`. Files below are under
`roles/host_desktop_common/files/quickshell/hyperlab/` unless named in full.
Before each break, save the named files to a separate copy. When the break
says "rebuilt", run `tools/build-shaders.sh` after the edit, so the manifest
matches and the contract must find the fault elsewhere; then save and
restore `shaders/sphere.frag.qsb` and `shaders/SHADERS.sha256` too. Copy the
saved bytes back, compare them and rerun the check.

The contract was first seen red on the missing `tools/build-shaders.sh`,
before the shader manifest and the components existed.

| Mutation | File and break | Observed red diagnostic | Restored |
| --- | --- | --- | --- |
| `stale-qsb` | `shaders/sphere.frag`: `0.86 + 0.14 * fresnel` becomes `0.85`, not rebuilt. | `--manifest`: the committed shaders do not match their manifest: sphere.frag does not match the manifest | Exit 0, OK. |
| `dark-core-moves` | `shaders/sphere.frag`: `float t = lit > 0.0 ? time : 0.0;` becomes `float t = time;`, rebuilt. | time is read once, behind the lit gate: a dark sphere is still | Exit 0, OK. |
| `dark-gate-opened-in-qml` | `NetworkSphere.qml`: the effect's `lit` becomes `Math.max(0.01, sphere.litLevel)`. | RHI render: a dark sphere moved with time: shader: character 0, lit 0, 48 px | Exit 0, OK. |
| `uniform-renamed` | `shaders/sphere.frag`: the uniform `turn` becomes `rotation` (and its use), rebuilt. | the uniform block is not the reviewed one | Exit 0, OK. |
| `no-software-fallback` | `NetworkSphere.qml`: delete the `GraphicsInfo.Software` line of `stillReason`. | the software backend must choose the still form | Exit 0, OK. |
| `no-shader-error-fallback` | `NetworkSphere.qml`: delete both `status === ShaderEffect.Error` assignments. | RHI render: a missing .qsb must choose the still form | Exit 0, OK. |
| `hex-literal` | `SphereStill.qml`: the bright rim `still.colour` becomes `"#5b8cff"`. | colour literal in SphereStill.qml | Exit 0, OK. |
| `colour-name` | `SphereStill.qml`: the bright rim `still.colour` becomes `"white"`. | literal outside the reviewed vocabulary in SphereStill.qml (colour name?): ['white'] | Exit 0, OK. |
| `colour-constructor` | `SphereStill.qml`: `clear` becomes `Qt.rgba(0, 0, 0, 0)`. | colour constructor bypasses the palette in SphereStill.qml | Exit 0, OK. |
| `own-timer` | `NetworkSphere.qml`: add a `Timer` advancing `sphere.time`. | NetworkSphere.qml runs its own clock; time comes only from its parent | Exit 0, OK. |
| `shared-pattern` | `SphereStill.qml`: the bands also show for character 5 and the lattice never. | one colour: two characters share one drawing at 48 px, lit 1 | Exit 0, OK. |
| `still-ignores-lit` | `NetworkSphere.qml`: the still form's `lit` becomes `1`. | software: lit and dark spheres look the same | Exit 0, OK. |
| `still-blank` | `SphereStill.qml`: add `opacity: 0` on the root. | blank sphere: software: character 0, lit 1, 48 px | Exit 0, OK. |
| `silent-skip` | `tools/build-shaders.sh`: the `rebuild skipped: qsb not found` `printf` becomes `:`. | `--manifest`: without qsb the check must skip the rebuild and say why | Exit 0, OK. |
| `version-gate-restored` | `tools/build-shaders.sh`: when the installed `qsb` is not the recorded one, print `rebuild skipped` and return 0 instead of rebuilding. | `--manifest`: a qsb of another version must rebuild and say which | Exit 0, OK. |
| `rebuild-not-compared` | `tools/build-shaders.sh`: the `! cmp -s` test becomes `false`. | `--manifest`: a qsb of another version that builds other bytes must be refused | Exit 0, OK. |
| `tinted-constant` | `shaders/sphere.frag`: `GLASS_FLOOR` becomes `vec3(0.02, 0.011, 0.011)`, rebuilt. | constant vec3 outside the reviewed list (a tint not from colour?) | Exit 0, OK. |
| `symlink-accepted` | `tools/build-shaders.sh`: `digest` drops `! -L`. | `--manifest`: the shader check accepted a .qsb redirected through a symlink | Exit 0, OK. |
| `private-display-auto-number` | `tests/network_sphere_contract.py`: `PrivateDisplay` goes back to the bare `-displayfd` (no `:{n}`, no `-nolisten unix`) and takes the number Xvfb reports. | Xvfb was started without an explicit display from :99: ['-displayfd', '4', '-nolisten', 'tcp', '-screen', '0', '1600x1200x24']; the sandbox alone: the private display took :0 from the live Xwayland | Exit 0, OK. |
| `private-display-ignores-lock` | `tests/network_sphere_contract.py`: delete the `display_named` skip in `PrivateDisplay`. | a display with a lock or a socket entry was tried: [99, 100, 101]; the sandbox alone: the private display is :99, not :101 | Exit 0, OK. |
| `private-display-unix-socket` | `tests/network_sphere_contract.py`: drop `"-nolisten", "unix"` from the Xvfb arguments. | Xvfb must listen neither on TCP nor on a path socket; the sandbox alone: the private display wrote into /tmp/.X11-unix: ['X0', 'X0_', 'X100', 'X101'] | Exit 0, OK. |
| `private-display-no-retry` | `tests/network_sphere_contract.py`: `if reported == str(number):` becomes `if True:`. | a refused or misreported start must move to a higher display: [101]; the sandbox alone: a second private display is :101, not :102 | Exit 0, OK. |

All twenty-two breaks exited 1 with the diagnostic listed; every restored copy
was byte-identical and exited 0. The four `private-display-*` breaks fail
in the stand-in Xvfb case, which runs on any machine (Xvfb hidden from PATH
too), before any Xvfb of the contract starts on the real `/tmp`. Each is red
in the `bwrap` sandbox as well, run alone with
`bwrap --unshare-net --die-with-parent --dev-bind / / --tmpfs /tmp -- python tests/network_sphere_contract.py --display-sandbox "$(command -v Xvfb)"`;
the private network namespace keeps even a broken server off the session's
abstract sockets. The rebuild breaks are caught by fixtures
that stand in a `qsb` of another version (one writing the committed bytes,
one writing other bytes) and hide every `qsb` from the search, so they turn
red on any machine, with or without Qt Shader Tools. Where a real `qsb` is
installed, a manifest re-recorded over a stale `.qsb` is refused too. `dark-gate-opened-in-qml` and
`no-shader-error-fallback` are caught only by the RHI part, which runs where
Xvfb is installed; without it the contract prints `RHI render skipped` and
the source and manifest checks still hold the shader side. Forcing the
software backend inside the RHI fixture prints `RHI render skipped: Qt chose
graphics API 1, not OpenGL` and exits 0: a still form is never reported as a
shader render. The `stale-qsb` break edits a number on purpose: a comment
compiles to the same bytes, so only the digest sees a comment edit.

## Sfere seal: the live layer

The check is `python tests/sfere_live_layer_contract.py`; the two source
breaks run `python tests/sfere_view_contract.py`. QML filenames below are
under `roles/host_desktop_common/files/quickshell/hyperlab/`. Before each
break, save the named file to a separate copy; make only the named change,
run the check, copy the saved bytes back, compare them and rerun the check.

Run against the tree before the live layer (the parent of the commit that
draws it), the contract is red: "no-machines checks never completed -- an
uncaught runtime error", because ShellState has no `networkRules`,
`machineLoad` or `networkTraffic` and the scene fails on the first of them.

| Mutation | File and break | Observed red diagnostic | Restored |
| --- | --- | --- | --- |
| `speed-from-load` | `SealNetwork.qml`: in `angleOf`, multiply `net.liveTime * net.orbitRate` by `1 + load` when the ring has a load. | five-networks checks: "a running electron's speed is not the one shared speed" | Exit 0, OK. |
| `shut-off-moves` | `SealNetwork.qml`: `angleOf` returns `base + net.liveTime * net.orbitRate` whatever the state. | five-networks checks: "a shut-off electron moved" | Exit 0, OK. |
| `trail-without-load` | `SealNetwork.qml`: `trailSpan` gives a running ring without a load `0.4 + 1.8 * 0`. | thirty checks: "a trail is drawn without a load reading" | Exit 0, OK. |
| `trail-span` | `SealNetwork.qml`: `1.8 * row.load` becomes `1.2 * row.load`. | five-networks checks: "a trail's length is not 0.4 + 1.8 x its Machine's load" | Exit 0, OK. |
| `particles-on-broken` | `SealSpoke.qml`: drop `spoke.broken ? 0 :` from `particleCount`. | thirty checks: "a broken spoke carries traffic" | Exit 0, OK. |
| `particles-unknown` | `SfereView.qml`: `trafficOf` returns `1` instead of `-1` without a reading. | no-machines checks: "particles without a traffic reading" | Exit 0, OK. |
| `pulse-without-rule` | `SfereView.qml`: `pulses` concatenates a `dev` to `services` `ssh` rule to the rules it reads. | no-machines checks: "a rule pulse is drawn without a declared rule" | Exit 0, OK. |
| `invented-rule` | `ShellState.qml`: `networkRules` declares the `dev` to `services` `ssh` rule. | no-machines checks: "ShellState declares a rule the rendered isolation ruleset does not accept, or misses one" | Exit 0, OK. |
| `first-poll-load` | `ShellState.qml`: with no previous sample, `applyCounters` gives every Machine a load of 0. | five-networks checks: "the first poll gave a load or a traffic rate" | Exit 0, OK. |
| `reset-load` | `ShellState.qml`: drop `\|\| now.cpu_time_ns < then.cpu_time_ns` from the load loop. | five-networks checks: "a CPU counter that fell gave a load" | Exit 0, OK. |
| `counters-in-signature` | `ShellState.qml`: the inventory signature is `JSON.stringify([parsed.machines, parsed.counters])`. | no-machines checks: "counters moved the inventory generation" | Exit 0, OK. |
| `beam-wrong-machine` | `SfereView.qml`: `beamEnd` is the electron of the first managed Machine instead of the holder's. | five-networks checks: "the GPU beam does not end on the holder" | Exit 0, OK. |
| `wave-without-machine` | `SfereView.qml`: `focusNetwork` is `0` instead of `-1` when no Machine has focus. | no-machines checks: "host focus has no wave round the host" | Exit 0, OK. |
| `wave-unknown-focus` | `SfereView.qml`: `hostFocused` is also true when the focus kind is `unknown`. | thirty checks: "a focus wave without a recognised focus" | Exit 0, OK. |
| `reduced-moves` | `SfereView.qml`: drop `&& !view.reduced` from `liveMoving`. | no-machines checks: "reduced motion moved the live layer" | Exit 0, OK. |
| `network-colour-literal` | `SealNetwork.qml`: add `property color inventedTone: "red"`. | colour literal in SealNetwork.qml | Exit 0, OK. |
| `electron-animation` | `SealNetwork.qml`: add `NumberAnimation on liveTime { ... loops: Animation.Infinite }`. | SealNetwork.qml gained an animation or a data transport | Exit 0, OK. |
| `electron-drawn-from-load` | `SealNetwork.qml`: `electronAt` adds `liveTime x load` to the angle it draws at, leaving `angleOf` alone. | five-networks checks: "a running electron's speed is not the one shared speed" | Exit 0, OK. |
| `rings-reordered` | `SfereView.qml`: a network with no more Machines than rings sorts them with `ringOrder` (GPU holder and focus first). | five-networks checks: "moving focus or the GPU between Machines moved an electron" | Exit 0, OK. |
| `host-line-padded` | `SfereView.qml`: `hostLine` gains `, data current` before the freshness words. | seal contract, no-machines checks: "the screen reader list lost a network, a Machine or the freshness line"; live contract, no-machines checks: "the host's spoken line does not say who holds the GPU or that it has focus" | Exit 0, OK. |
| `empty-interfaces-quiet` | `ShellState.qml`: drop `now.interfaces.length === 0 \|\|` from the traffic loop. | five-networks checks: "a network with no interface gave a traffic rate" | Exit 0, OK. |
| `rule-unreadable-ignored` | `tests/sfere_live_layer_contract.py`: `declared_rules` skips a forward rule it cannot read instead of refusing. | a forward rule the derivation cannot read was ignored: iifname { "virbr-dev" } oifname "virbr-services" accept | Exit 0, OK. |
| `rule-last-match` | `tests/sfere_live_layer_contract.py`: drop the `break` after the first matching forward rule. | an accept before every drop is not seen as declared | Exit 0, OK. |

All twenty-three breaks exited 1 with the diagnostic listed, and every
restored copy was byte-identical and exited 0. Two were not red at first:

- `electron-animation` stayed green: the seal contract's source check
  matched `NumberAnimation {` but not the property value source form
  `NumberAnimation on liveTime {`. The check now accepts an optional
  `on <property>` before the brace
  ([`problems/sfere-seal-animation-on-property.md`](../problems/sfere-seal-animation-on-property.md)).
- `trail-span` was red, but with "a trail is drawn without a load reading",
  because one check tested both the trail's presence and its length. The two
  are now separate checks, and the length has its own diagnostic.

The last six were added after the first catalogue. `speed-from-load`
breaks `angleOf`, which
both the drawn dot and the contract's mirror property read, so the contract
measured the mirror; it now reads each electron's angle back from the drawn
dot and the drawn ring's tilt, and `electron-drawn-from-load` breaks the
drawing alone. `rings-reordered` restores the first version of the ring
order, where a change of focus or GPU holder swapped two electrons' rings.
`host-line-padded` is red because both contracts now compare the host's
whole spoken line. The two rule breaks act on the contract itself: its
derivation of declared rules follows nft's first match per pair and refuses
a rule it cannot read, and a self-test injects rules to prove it.

`wave-without-machine` is caught by the host-focus scene, which runs first;
`wave-unknown-focus` breaks only the unknown case and is caught there. The
hyperlabctl side of the counters is catalogued in
`tools/hyperlabctl/MUTATIONS.md` ("Raw runtime counters"). These
observations are software verification only.

## Machines network band

Run `python tests/machine_showcase_contract.py` with each break applied
individually. It renders the native view against the network formatter
and the managed and external Machine inventories. The installation case
uses `python tests/host_quickshell_shared_shell_contract.py`. The product-heading
case uses `python tests/external_machine_visibility_contract.py`. The
capture population case uses the showcase contract with `--render-dir DIR`.
Restore the saved file and run the same check again.

| Break | Change | Expected failure |
| --- | --- | --- |
| DHCP off | Replace the live range with **off**. | The displayed DHCP value differs from the source. |
| Stopped lit | Light the core for every occupied network. | The drawn core disagrees with the running count. |
| Filled empty | Fill the empty outline with its network colour. | The empty outline has a nonzero fill alpha. |
| Isolated outbound | Give an isolated network the NAT caption. | The outbound value differs from the isolated fixture. |
| Unsorted band | Reverse the palette comparison. | Drawn entries are out of order. |
| Missing network | Drop the first network before sorting. | The drawn entries omit a declared network. |
| Host flow | Replace the host's gateway restriction with access to any service. | The visible reachability sentence changes. |
| Unlabelled subnet | Omit the subnet label from the accessible name. | The screen reader loses the value's label. |
| Arrow focus | Set the Right key offset to zero. | The next network fails to take focus. |
| Filter toggle | Always filter to the activated name. | A second Enter fails to clear the filter. |
| Guessed membership | Compare the Machine's provenance when filtering its groups. | The multi-homed Machine disappears from an observed network. |
| Group subnet | Replace the group's subnet with **unknown**. | The header differs from the network definition. |
| Tile sphere | Add a MachineSphere to the tile. | A Machine presentation declares a sphere. |
| Tile colour | Use a hexadecimal colour on a Machine label. | The colour-literal check rejects the tile. |
| Footer | Clear the visible footer. | The tile loses the lifecycle or GPU wording. |
| External allocation | Drop the external domain's observed vCPU count. | Its read-only card disagrees with the raw inventory. |
| Unread attachment | Treat absence from the confirmed set as proof of emptiness. | An unreadable attachment produces a false **no machines** caption. |
| Stale light | Accept stale Machine data for computing sphere state. | A stale running Machine lights the band. |
| Constant GPU level | Replace the reported numeric level with 3. | The labelled level differs from the network source. |
| Band not installed | Remove NetworkBand.qml from the installed surface list. | The shared shell installation contract rejects the manifest. |
| Narrow selected band | Size the band to the inventory column when the Machine pane is open. | The band no longer spans the workspace above the pane. |
| Rule height during refresh | Derive the seal label height from its laid-out content height and line count. | Refreshing the shared network source produces a QML height binding loop. |
| Dense allocation | Draw only memory in the compact row while keeping its full accessible name. | The visible row loses labelled vCPU and network facts. |
| Missing product name | Always append the product suffix, including when identity is unreadable. | The external group heading invents a suffix for missing identity. |
| External network filter | Hide every external domain when a network is selected. | The separate read-only card disappears despite its observed attachment. |
| Capture population | Include the extra raw domain in the thirty-Machine render. | The rendered workspace reports 31 domains. |

Each of the 26 breaks failed its contract. Restoring the saved file
byte-for-byte made the same command pass. The rule-height case failed
on the QML binding warning even though the fixture process exited normally.

The same showcase contract exercises poll replies and the compact layout.

| Break | Expected failure |
| --- | --- |
| Ignore the runtime match flags in the grid footer. | A disposable registry record with a permanent runtime promises discard. |
| Ignore the same flags in the dense footer. | The compact drift row promises discard. |
| Use the bridge source verbatim for the attachment. | The Dev filter loses the product row and external row attached through its bridge. |
| Accept a second network claiming the same bridge. | The external attachment acquires a network from an ambiguous map. |
| Use an incomplete total to mark the running count unknown. | Clean and Services lose their exact zero and dark cores in the thirty-Machine fixture. |
| Ignore every unplaced Machine when counting running Machines. | Changing the unplaced Machine to running leaves a false dark core. |
| Give all NAT rows the affirmative outbound caption. | A conflicting Lab row or an unreviewed network advertises internet access. |
| Pass malformed managed attachments through the projection. | Searching a malformed row loses its unknown group or raises a QML exception. |
| Coerce external attachment entries to strings. | A malformed raw interface becomes a named network. |
| Hide the compact external allocation line. | Explicit or automatic list mode loses visible memory, vCPU or network. |
| Replace the network observation on identical replies. | The unchanged poll emits a replacement notification. |
| Clear and repopulate the network delegates on a changed reply. | Dev loses keyboard focus between an arrow and Enter. |

The projected-Machine fixture exercises the CLI JSON and the visible tile
in the same showcase contract.

| Break | Expected failure |
| --- | --- |
| Set `networks` to null for a not-created Machine. | Dev loses its fifth member and the unoccupied cards lose their exact totals. |
| Replace the declared source marker with an observed source. | The JSON contract rejects the source and the tile loses its declared network label. |
| Populate unknown runtime attachments from the registry profile. | The unavailable and unresolved drift fixtures require unknown networks. |
| Gate the outline on a complete, empty inventory. | A current card with unresolved interfaces loses its network outline. |
| Show the missing-receipt warning on the not-created tile. | The tile shows **Provisioning unknown** beside its known state. |
| Hide the reviewed creation command in Details, or put it on the tile. | The projected Machine loses its command in Details, or the visible or accessible tile text exposes the command. |
| Use the observed network label for a declaration. | The tile no longer labels the network as declared. |
| Include declared networks in Sfere's attachment predicate. | Sfere must draw four Dev rings and list `nd` outside. |
| Treat a missing generated spec as matching, or hide the project command. | The unprojected Machine must show its project command first. |
| Fall through to the provisioning command on a conflicting or unreadable spec. | An invalid projection must refuse creation guidance. |
| Narrow each fact column to four pixels. | The declared heading exceeds its column. |
| Let the spec loader propagate TypeError or ValueError. | A sequence key or an invalid date aborts the mixed inventory. |
| Limit generated-spec errors to TypeError, ValueError and YAML errors. | An invalid explicitly tagged timestamp aborts inventory before the healthy tile renders. |
| Remove O_NONBLOCK from the lock open. | Inventory exceeds the five-second deadline on a FIFO with no writer. |
| Drop the lock mode check. | An unlocked mode-0644 file exposes the creation command. |
| Drop only the lock owner check. | An idle mode-0600 lock reporting a foreign UID exposes the creation command for `nd`. |
| Skip the provisioning directory check. | A symlink or mode-0755 directory with a missing lock exposes the creation command. |
| Use the receipt resume command to create an absent domain. | A finished receipt hides the action and a failed second step skips domain creation. |
| Offer the creation command during active provisioning. | Details offer a competing command. |
| Zero the outline width only for incomplete inventory. | An unresolved attachment loses its coloured stroke. |

## The Hyprland watch heartbeat counts from the last snapshot

`tests/host_compositor_adapter_behaviour_contract.py` drives the real
`workspace-watch` and `focused-window-watch` through a fake Hyprland event
socket and a fake `hyprctl`: one ignored `windowtitle` event per second for
11 seconds with a 3-second heartbeat, a quiet stream, a listed event between
two ignored ones, the end of the stream, a missing socket, and a staged copy
whose clock the contract moves back an hour. See
[the problem note](../problems/hyprland-watch-heartbeat-postponed-by-ignored-events.md).

Every break edits
`roles/host_desktop_common/files/privatestack-compositor-adapter.sh`. Replay
one at a time from a saved copy, run
`python tests/host_compositor_adapter_behaviour_contract.py`, restore the copy
byte-for-byte and run it again.

| Mutation | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- |
| pre-change | The adapter before this change: both loops read with a fresh heartbeat timeout after every event. | `workspace-watch: a busy stream of unrelated events postponed the heartbeat (1 snapshots in 11s, expected at least 4)`, and the same for `focused-window-watch` | Exit 0, contract OK. |
| `ws-heartbeat-rearmed-by-ignored-event` | The workspace loop's `case` gains `*) heartbeat_arm ;;`. | `workspace-watch: a busy stream of unrelated events postponed the heartbeat (1 snapshots in 11s, expected at least 4)` | Exit 0, contract OK. |
| `focus-heartbeat-rearmed-by-ignored-event` | The focus loop's `case` gains `*) heartbeat_arm ;;`. | `focused-window-watch: a busy stream of unrelated events postponed the heartbeat (1 snapshots in 11s, expected at least 4)` | Exit 0, contract OK. |
| `ws-snapshot-on-ignored-event` | The workspace loop's `case` gains `*) workspace_publish_hyprland ;;`. | `workspace-watch: unrelated events published snapshots of their own (12 snapshots in 11s)` | Exit 0, contract OK. |
| `focus-snapshot-on-ignored-event` | The focus loop's `case` gains `*) focused_publish_hyprland ;;`. | `focused-window-watch: unrelated events published snapshots of their own (12 snapshots in 11s)` | Exit 0, contract OK. |
| `ws-heartbeat-not-rearmed` | `workspace_publish_hyprland` no longer calls `heartbeat_arm`, so the heartbeat is always due. | `workspace-watch: unrelated events published snapshots of their own (304 snapshots in 11s)` | Exit 0, contract OK. |
| `clock-back-unbounded` | Delete the branch of `heartbeat_wait` that pulls a deadline more than one heartbeat away back to one heartbeat. | `a wall clock moved back stretched the heartbeat: snapshots at ['0.0']` | Exit 0, contract OK. |
| `ws-listed-event-ignored` | Drop `workspace>>` from the workspace loop's listed events. | `workspace-watch: a listed event did not publish at once, or an unrelated one did: snapshots at ['0.1']` | Exit 0, contract OK. |

The pre-change row was observed on the tree before the change with the
busy-stream cases of the contract, before the clock case was added. Each break turned the contract red; restoring the saved adapter
byte-for-byte made the same command pass. The Sway loops are not touched by
any break and their quiet-stream heartbeat case stayed green throughout.

## A provisioning reads finished only when every step ended with 0

`tests/host_machine_provision_contract.py` runs the real provisioner over
inert playbooks and a recording `hyperlabctl`, in-process and on a real PTY,
and reads its receipts with hyperlabctl's own `provisioning_status`. It
fails a step at each place a run can fail, the last one included, sends
SIGINT, SIGTERM, SIGHUP and SIGKILL in the middle of a step, resumes with
`--from`, holds the run lock from outside, damages the receipt, runs the
final verification against a Looking Glass sender stopped at source
selection and one that logged `Capture Start`, and renders the Machines
card offscreen. See
[the problem note](../problems/wizard-provisioning-interrupted.md).

Replay one at a time from a saved copy of the named file, run the named
check (or the whole contract), restore the copy byte-for-byte and run it
again.

| Mutation | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- |
| pre-change | The provisioner before this change, under `check_receipts`. | `a server run that ended with 0 everywhere is not finished: 0 None` | Exit 0, contract OK. |
| `finished-before-last-step` | In `privatestack-machine-provision.py`, write `receipt.end("finished")` when step M-1 ends, before the last step runs. | `SIGTERM in the last step left {... 'state': 'finished' ... 'close-access' ... 'result': 'running' ...}` | Exit 0, contract OK. |
| `missing-receipt-ready` | In `machine_provision.py`, a missing receipt reads `finished` / `Provisioned`. | `a Machine without a receipt reads {'status': 'finished', 'receipt': 'missing', ... 'text': 'Provisioned' ...}` | Exit 0, contract OK. |
| `no-interrupted-write` | The provisioner's signal path no longer calls `receipt.stop(...)`. | `SIGINT was not recorded as an interrupted step 3: {... 'state': 'running' ...}` | Exit 0, contract OK. |
| `running-without-lock` | `provisioning_running` treats every lock file as held. | `a run that died without recording its end reads {... 'receipt': 'running', 'running': True ...}` | Exit 0, contract OK. |
| `digest-ignored` | `provisioning_status` skips the record digest comparison. | `a receipt with another record's digest reads {'status': 'finished' ...}` | Exit 0, contract OK. |
| `stuck-sender-accepted` | `CAPTURED_STREAMS` gains `"unknown"`. | `a sender stopped at source selection passed: {... 'looking_glass': 'captured', 'stream': 'unknown', 'ok': True ...}` | Exit 0, contract OK. |
| `passwordless-sudo-accepted` | `sudo_verdict` reads exit 0 as `refused`. | `sudo answering (0, '') passed the step or went on to Looking Glass: {... 'ok': True ...}` | Exit 0, contract OK. |
| `card-missing-reading-hidden` | In `MachineTile.qml`, a product row without `provisioning` shows nothing. | `provisioning card: "a product Machine without a reading is not unknown"` | Exit 0, contract OK. |
| `resume-past-failed-step` | `resumable` drops `first <= unfinished`. | `['dev-r', '--from', '6'] skipped the failed step: 0 []` | Exit 0, contract OK. |
| `verify-step-dropped` | `provision_steps` no longer appends the `verify` step (`tests/c10_machine_creation_plan_contract.py`). | `steps: ['create-domain', 'inventory', 'profile-first', 'profile-second', 'close-access']` | Exit 0, contract OK. |
| pre-review | The provisioner of the first round, under the dead-run resume case of `check_real_cli`. | `the offered command did not resume a dead run: refused: only a failed or interrupted provisioning can be resumed ...` | Exit 0, contract OK. |
| `dead-run-resume-refused` | The read under the lock calls `resumable(provisioning, steps, first)` without `locked=True`. | `the offered command did not resume a dead run: refused: only a failed or interrupted provisioning can be resumed ...` | Exit 0, contract OK. |
| `lock-reread-removed` | Delete the second `machine_record` and `resumable` under the lock. | `a run that finished before the lock was taken was resumed: 0 [['-i', 'inventory.ini', ..., 'playbooks/guest-close-access.yml']]` | Exit 0, contract OK. |
| `lock-no-retry` | `LOCK_WAIT = 0.0`: the first contention refuses. | `a reader's probe of the lock refused a run: refused: another provisioning of dev-l is running` | Exit 0, contract OK. |
| `resume-hint-unquoted` | `resume_hint` prints `cd {repo}` without `shlex.quote`. | `wrong terminal resume hint: '... cd /tmp/.../check out; $(x)/repo && privatestack-machine-provision srv-q --from 2'` (replayed 2026-11-29; the card no longer shows this command) | Exit 0, contract OK. |

Each break turned its check red with the diagnostic shown (abridged where it
prints a whole receipt); restoring the saved file byte-for-byte made the
whole contract pass again.

## An existing Machine is verified read-only, and the card shows no command

`check_existing` in `tests/host_machine_provision_contract.py` runs the real
`hyperlabctl machine verify-existing` in-process on receiptless workstation
and server records, with `subprocess.run` answering only the reviewed
read-only commands (any other command fails the contract), and reads the
receipt with `provisioning_status`. `check_card` renders the Machines card
offscreen; `tests/host_operation_qml_contract.py`,
`tests/host_operation_lifecycle_contract.py`,
`tests/host_machine_actions_bridge_contract.py` and the
`machine-verification` scenario of `tests/host_quickshell_runtime_contract.py`
cover the operation, the runner, the bridge and the pane. See
[the problem note](../problems/legacy-machine-provisioning-unknown.md) and
[ADR 0073](../docs/adr/0073-existing-machine-verification.md).

Replay one at a time from a saved copy of the named file, run the named
check, restore the copy byte-for-byte and run it again.

| Mutation | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- |
| `server-password-bearing` | Accept P as a server password exception. | `sudo: unexpected exit 0` | Restored, OK. |
| `server-status-unreadable` | Return success when passwd cannot confirm account status. | `sudo-unreadable: unexpected exit 0` | Restored, OK. |
| `legacy-duplex-receipt` | Remove the validator's strict-mode assertion. | `domain-duplex: unexpected exit 0` | Restored, OK. |
| `connection-as-capture` | Drop capture evidence from the provisioning predicate. | `capture-connecting: unexpected exit 0` | Restored, OK. |
| `unchecked-ssh-options` | Accept resolved SSH arguments that differ from the published pin settings. | `connected before verifying the resolved SSH settings` | Restored, OK. |
| `failed-as-verified` | `check_existing_provisioning` in `machine_provision.py` writes `"verified"` whatever the checks said. | `sudo: wrong failed check: {'status': 'unknown', 'receipt': 'unreadable', ...}` (the reader refuses a verified receipt with a failed step) | Exit 0, contract OK. |
| `verified-as-finished` | The same line writes `"finished"` for an all-green verification. | `: unexpected exit 1` | Exit 0, contract OK. |
| `ignore-open-sudo` | `_verify_existing` in `commands/machine.py` ignores the sudo verdict. | `sudo: unexpected exit 0` | Exit 0, contract OK. |
| `ignore-stuck-capture` | The capture check accepts any health report. | `capture: unexpected exit 0` | Exit 0, contract OK. |
| `capture-restart` | The capture check restarts the sender before reading its health. | `restarted capture` | Exit 0, contract OK. |
| `skip-domain-validation` | The domain check ignores the `vm-validate.yml` exit status. | `domain: unexpected exit 0` | Exit 0, contract OK. |
| `ignore-open-agent` | The `guest-exec` refusal is not checked. | `agent: unexpected exit 0` | Exit 0, contract OK. |
| `agent-transport-disabled` | Accept any failure containing "disabled" in place of the guest-exec refusal. | `agent-transport: unexpected exit 0` | Exit 0, contract OK. |
| `agent-exec-only` | Check only that `guest-exec` is disabled, accepting an enabled `guest-file-write`. | `guest-exec reached an agent outside the close-access allow-list` | Exit 0, contract OK. |
| `agent-subset` | Accept a subset of the role defaults' enabled calls. | A reply missing `guest-sync-delimited` was read as a closed agent. | Exit 0, contract OK. |
| `agent-duplicate` | Overwrite duplicate names when parsing the reply. | A reply with two enabled `guest-sync-delimited` entries was read as a closed agent. | Exit 0, contract OK. |
| `record-recheck-removed` | Write the receipt without checking the record digest a second time. | `verification published a receipt after the record changed` | Exit 0, contract OK. |
| `domain-exit-hidden` | Remove the validation exit code from the receipt reason. | `domain validation hid the playbook exit` | Exit 0, contract OK. |
| `absolute-terminal-hint` | Prepend the absolute checkout to the terminal retry hint. | `wrong terminal resume hint` | Exit 0, contract OK. |
| `agent-gate-removed` | `guest-exec` is tried without first reading `guest-info`. | `guest-exec reached an agent that lists it enabled` | Exit 0, contract OK. |
| `enabled-falsy-accepted` | `agent_matches_close_access` reads `enabled` as `bool(...)`, so `0` or a missing value counts as disabled. | The first falsy fixture, `{"name": "guest-file-write", "enabled": 0}` after the allow-list and a disabled `guest-exec`, `was read as a closed agent`. | Exit 0, contract OK. |
| `allow-list-drift` | Add `guest-file-write` to `CLOSE_ACCESS_RPCS` without changing the role defaults. | `the verifier's close-access calls differ from guest_access_close_agent_rpcs` | Exit 0, contract OK. |
| `reverify-verified` | A `verified` receipt may be replaced by a new verification. | `a second verification replaced a successful receipt` | Exit 0, contract OK. |
| `command-on-card` | `MachineTile.qml` shows `provisioning.resume` in a `Text` again. | `provisioning card: "the card exposed the command"` | Exit 0, contract OK. |
| `power-as-proof` | `OperationTracker.qml` settles a verification on a fresh Running reading instead of the `verified` receipt (`host_operation_qml_contract.py`). | `operation-lifecycle: "running power state substituted for verified provisioning"` | Exit 0, contract OK. |
| `bridge-ignores-power` | `choose_action` in `privatestack-machine-actions.py` drops `not running` for `verify-existing` (`host_machine_actions_bridge_contract.py`). | `Verify provisioning was offered to a Machine that is shut off` | Exit 0, contract OK. |
| `runner-any-cli-argv` | `resolve` in `privatestack-operation.py` accepts any argv starting with the CLI for `machine.verify-existing` (`host_operation_lifecycle_contract.py`). | `the runner accepted a verification command with extra argument` | Exit 0, contract OK. |
| `details-without-command` | `MachineContextPane.qml`'s Details show the reading's text without its command (`host_quickshell_runtime_contract.py`). | `machine-verification: "a Machine without a receipt does not read Not verified yet with its command"` (replayed on 2026-12-09 after the wording change; first observed as `verification command is missing from Details`) | Exit 0, contract OK. |
| `legacy-checkout-in-details` | Return a legacy resume hint beginning with `cd ` verbatim in Details. | `machine-verification: "Details exposed the legacy checkout path"` | Exit 0, scenario OK. |

Each break turned its check red with the diagnostic shown; restoring the
saved file byte-for-byte made the check pass again.

## The sender capture harness queues its own initial failure

`tests/looking_glass_sender_capture_contract.py` now queues each failure
before the initial format from the initializing thread, without waiting,
instead of from a producer thread that could still be inside
`pw_loop_invoke` when initialization destroyed the loop. See
[the problem note](../problems/looking-glass-sender-capture-harness-invoke-after-free.md).

The patch breaks edit
`roles/guest_looking_glass_linux/files/pipewire-thread-loop-runtime.patch`
inside one line, so its hunk keeps its length. Replay one at a time from a
saved copy, run `python tests/looking_glass_sender_capture_contract.py`,
restore the copy byte-for-byte and run it again.

| Mutation | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- |
| pre-change | The harness before this change: a producer thread sleeps 100 ms and makes a blocking `pw_loop_invoke`. | Under 16 parallel runs only: `initial-failure-N: '' (exit -11)` in 9 of 96 contract runs (3 per scenario), and exit 139 in 32 of 1500 runs of the `initial-failure-2` harness. A single run usually passes. | 96 of 96 parallel contract runs OK. |
| `initial-wait-ignores-failure` | The initial wait loses `!this->streamFailed`. | `initial-failure-0: the harness itself hung` | Exit 0, contract OK. |
| `initial-failure-accepted` | The check after the initial wait reads `if (this->stop)`. | `initial-failure-0: 'initialization accepted a failure before the first format' (exit 1)` | Exit 0, contract OK. |
| `core-error-not-failure` | `coreErrorCallback` no longer sets `streamFailed`. | `initial-failure-2: the harness itself hung` | Exit 0, contract OK. |

The pre-change row is timing-dependent: it shows a race and goes red only
under load; it is not a per-run check. Each patch break turned the contract
red on the first run; restoring the saved patch made it pass again.

## Unregistered windows stay unverified

A host process does not establish what its window shows by its name, so an
actual window without a verified registration is an unverified window
([ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md),
amendment of 2026-11-25), unless the host reads it through: since the
amendment of 2026-12-06 a Wayland window whose every process the host reads
and finds reaching no Machine is `HOST` too (next sections). The rows below
hold the rule for every window the host cannot read through; the rows
marked 2026-12-06 were rewritten for the new rule and replayed against it.
Each break changes one file. Save a copy, apply
the break, run the listed check, restore the copy byte for byte and run it
again. The QML breaks were replayed against the `provenance` and
`fullscreen-frame` scenarios of `tests/host_quickshell_runtime_contract.py`,
which receive the real resolver's answers from `resolve()`, the `resolve`
command and the `stream` command.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `unregistered-is-host` (2026-12-06) | `resolve()` answers `host_window()` for every unregistered Wayland PID without a managed hint, whatever detection refused (the `refusal is None` test dropped). | `python tests/surface_provenance_contract.py` | `an unregistered host application gained a trusted identity or presentation: {... 'reason': 'host-process-no-vm-access', 'pid': 55001 ...}` |
| `shell-accepts-window-host` (2026-12-06) | `ShellState.validProvenance()` accepts the desktop's `no-focused-client` answer for a snapshot whose app id or window id is set (the two `focusPayload` tests of `desktop` dropped). | runtime `provenance` | `provenance: "a forged answer for an actual window was presented (case " + index + ")"` |
| `pidless-is-desktop` | `empty_snapshot()` answers true for every PID-less snapshot. | `python tests/surface_provenance_contract.py`; `python tests/surface_provenance_live_binding_contract.py`; `python tests/surface_provenance_runtime_binding_contract.py` | `a PID-less window (app id only) gained a trusted identity or presentation`; `a managed-looking surface without a PID resolved`; `hyprland snapshot {"address":"0x5e","class":"foot","title":"HOST"} resolved as no-focused-client, not window-without-pid` (the first replayed on 2026-12-06) |
| `no-ring-for-unverified` | `ShellState.fullscreenFrame` hides the ring for `unregistered-window` and `window-without-pid` (replayed on 2026-12-06 beside the host-window clause). | runtime `fullscreen-frame` | `fullscreen-frame: what + " did not get the warning ring"` |
| `accent-for-unverified` | `focus_accent.focus_identity()` answers `host` for an `unverified-window`. | `python tests/focus_provenance_accent_contract.py` | `foot got an accent in off: {... 'identity': 'host', 'state': 'resolved', ...}` |
| `coordinator-plans-unverified` | `build_plan()` treats an `unverified-window` as resolved HOST with wallpaper and RGB allowed (replayed on 2026-12-06). | `python tests/trust_presentation_coordinator_contract.py` | `the unverified foot window planned presentation: {... 'mode': 'planned', ...}` |
| `group-12-host-ring` (2026-12-08) | Group 12 asks for the amber warning ring around the idle fullscreen plain terminal again, instead of no ring for that Host terminal. | `python tests/acceptance_scripts_contract.py` | `12's steps are missing or out of order: ... group 12-fullscreen-ring: 7 passed, 0 failed, 0 skipped` |
| `group-12-ring-period` (2026-12-16) | `ShellState.qml`: `provenanceRefreshUnverifiedMs: 4000`, longer than the bound in group 12's question after Ctrl+C. | `python tests/acceptance_scripts_contract.py` | `12 wants the ring gone within ['3'] s, sooner than the shell asks again (['4000'] ms)` |
| `unverified-holds-keyboard` (2026-12-15) | `focus_accent.plan()` loses its `unregistered_window()` branch (the restore branch keeps only `host_window`), so focus-trust holds the previous trust colour on a window nobody registered. | `python tests/focus_provenance_accent_contract.py` | `focus-trust did not plan the operator's colours for foot: {... 'action': 'hold', ... 'reason': 'focus-provenance-unresolved'}` |
| `restore-ignored-by-actuator` | `apply_rgb()` treats only `rgb-mode-off` and `theme-not-trust-model` as restoring, not `action == "restore"`. | `python tests/focus_provenance_accent_contract.py` | `foot: the keyboard kept a trust colour instead of the operator's saved colours: []` |
| `unverified-class-dropped` | `UNREGISTERED_REASONS` loses its `unverified-window` entry. | `python tests/focus_provenance_accent_contract.py` | `focus-trust did not plan the operator's colours for foot: {... 'action': 'hold', ...}` |
| `managed-unregistered-holds` | `UNREGISTERED_REASONS` loses its `managed-unresolved` entry. | `python tests/focus_provenance_accent_contract.py` | `focus-trust did not plan the operator's colours for managed-surface-not-registered: {... 'action': 'hold', ...}` |
| `managed-without-pid-holds` | The `managed-unresolved` entry keeps only `managed-surface-not-registered`. | `python tests/focus_provenance_accent_contract.py` | `focus-trust did not plan the operator's colours for managed-surface-without-pid: {... 'action': 'hold', ...}` |
| `registered-failure-restores` | The `managed-unresolved` entry gains `registered-pid-start-time-mismatch`. | `python tests/focus_provenance_accent_contract.py` | `focus-trust did not hold for {... 'reason': 'registered-pid-start-time-mismatch' ...}` |
| `reason-any-class` | `unregistered_window()` accepts a reason of either class for either class. | `python tests/focus_provenance_accent_contract.py` | `focus-trust did not hold for {... 'surface_class': 'managed-unresolved', 'reason': 'unregistered-window' ...}` |
| `unregistered-guard-<field>` | `unregistered_window()` drops one of `trust is None`, `resolved is False` or `guest_metadata_authoritative is False` (three breaks). | `python tests/focus_provenance_accent_contract.py` | `focus-trust did not hold for {...}: {... 'action': 'restore', ...}`, naming the inconsistent answer the dropped check refused |
| `host-native-pid-guard` (2026-12-06) | `ShellState.validProvenance()` drops `value.pid === null` from the desktop's condition, so `no-focused-client` is accepted for a PID. | runtime `provenance` | `provenance: "a forged answer for an actual window was presented (case " + index + ")"` |
| `host-native-guard` | `surface_provenance.host_native()` drops its `require(empty_snapshot(surface), ...)` alone; `resolve()` still checks first. | `python tests/surface_provenance_contract.py` | `host_native() named {'pid': 1, 'app_id': '', 'window_id': ''} HOST: {...}` |

Every break exited 1 with the diagnostic listed. Each restored copy was
byte-identical to the original, and every listed check exited 0 after the
restoration. Before the direct `host_native()` cases were added,
`host-native-guard` stayed green: its only caller checks the snapshot
first. Before the PID-only forged case `[910, "", ""]` was added,
`host-native-pid-guard` stayed green: every forged case with a PID also
carried an app id, which the next clause refused first. Keeping the
`host-owned-vm-spec` source test in `ShellState.fullscreenFrame` has no
mutation: `validProvenance()` lets only a `host-owned-vm-spec` answer
reach `resolved` with a guest identity, so the clause is defence in depth
that no answer the shell accepts can reach.

## Host windows read Host

Operator rule of 2026-11-25: a host window that reaches no VM reads Host
([ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md),
amendment of 2026-12-06). A window must never read Host while any of its
processes reaches a Machine or cannot be read. Replayed on 2026-12-06. Each changed file was
copied back byte for byte and the named check passed again.
`tools/surface_provenance.py` unless named.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `unreadable-descendant-is-host` | Return an empty descriptor list when a listing fails during the Host proof. | `python tests/surface_provenance_contract.py` | A separately mapped viewer with an unreadable child descriptor list gained a trusted identity or presentation. |
| `refusal-is-host` | Return Host even if detection refused the proof. | `python tests/surface_provenance_contract.py` | An unregistered host application gained a trusted identity or presentation. |
| `descendant-reach-unread` | Scan only the window process's channels. | `python tests/surface_provenance_contract.py` | A shell without a controlling terminal gained a trusted identity or presentation. |
| `proof-skipped` | Return an empty detection without running `prove_no_reach()`. | `python tests/surface_provenance_contract.py` | A shell without a controlling terminal gained a trusted identity or presentation. |
| `subnet-peer-ignored` | Accept a remote address in a reviewed Machine subnet. | `python tests/surface_provenance_contract.py` | A fake ssh gained a trusted identity or presentation. |
| `independent-hides-session` | Exclude a viewer's child even when it can write to the window's terminal. | `python tests/surface_provenance_contract.py` | A transport inside a separate viewer gained a trusted identity or presentation. |
| `guess-viewer-surface` | Accept any nonempty list of compositor surfaces for a viewer PID. | `python tests/surface_provenance_contract.py` | A viewer claiming two surfaces gained a trusted identity or presentation. |
| `virsh-console-query` | Treat `virsh console` and `virsh destroy` as reviewed status commands. | `python tests/surface_provenance_contract.py` | The panel running a virsh console gained a trusted identity or presentation. |
| `remote-virsh-uri` | Allow a remote URI in the local virsh exception. | `python tests/surface_provenance_contract.py` | The panel running an unreviewed URI gained a trusted identity or presentation. |
| `unreviewed-agent-payload` | Check the timeout but skip the agent command payload. | `python tests/surface_provenance_contract.py` | The panel running an unreviewed agent request gained a trusted identity or presentation. |
| `virsh-socket-owner-ignored` | Permit a libvirt connection by endpoint name regardless of the peer UID. | `python tests/surface_provenance_contract.py` | The libvirt status command with a substituted socket peer gained a trusted identity or presentation. |
| `reviewed-ssh-is-unaccounted` | Remove the status-only SSH binding. | `python tests/surface_provenance_contract.py` | The panel during SSH health is not a host window. |
| `unreviewed-ssh-command` | Permit an SSH child of the health bridge to run an arbitrary script from stdin. | `python tests/surface_provenance_contract.py` | An SSH child of the bridge without the reviewed status invocation gained a trusted identity or presentation. |
| `display-peer-ignored` | Bypass the Looking Glass SPICE socket test. | `python tests/surface_provenance_contract.py` | The panel with a helper bound to a display socket returned `unix-peer-unproven` instead of `machine-display-connected`. |
| `unix-relay-is-host` | Clear an external Unix peer based solely on its UID. | `python tests/surface_provenance_contract.py` | An external Unix relay gained a trusted identity or presentation. |
| `companions-not-followed` | `prove_no_reach()` takes no socket-pair companions. | `python tests/surface_provenance_contract.py` | A browser with its crash helper outside its tree is not a host window. |
| `companion-sockets-unchecked` | Keep the companion's reciprocal socket pair and skip its other Unix channel into the named daemon. | `python tests/surface_provenance_contract.py` | A browser whose helper is connected to an unreviewed daemon gained a trusted identity or presentation. |
| `companion-transport-accepted` | `window_companions()` (then `socket_pair_companions()`) no longer refuses a companion that is a transport. | `python tests/surface_provenance_contract.py` | A browser paired with an ssh outside its tree gained a trusted identity or presentation. |
| `system-socket-any-account` | A system bus or journal peer is accepted whatever account serves it. | `python tests/surface_provenance_contract.py` | A browser on a system bus socket another account serves gained a trusted identity or presentation. |
| `desktop-service-holder-ignored` | `desktop_peer()` accepts a session endpoint without finding its reviewed server. | `python tests/surface_provenance_contract.py` | A browser on a pulse socket nobody reviewed serves gained a trusted identity or presentation. |
| `same-user-tcp-relay-is-host` | Accept a TCP loopback peer owned by the operator or root. | `python tests/surface_provenance_contract.py` | A local TCP relay gained a trusted identity or presentation. |
| `operation-unit-ignored` | Skip the match between the Unix peer's unit and the operation ID. | `python tests/surface_provenance_contract.py` | An operation socket served outside the matching unit gained a trusted identity or presentation. |
| `unconnected-datagram-is-host` | Clear any Internet socket with an unspecified remote address. | `python tests/surface_provenance_contract.py` | Unconnected datagrams gained a trusted identity or presentation. |
| `loopback-any-protocol` | Refuse all loopback sockets, including the verified UDP DNS exchange. | `python tests/surface_provenance_contract.py` | A browser asking the local resolver is not a host window. |
| `dns-owner-ignored` | Accept a DNS-shaped loopback socket without verifying its listener's UID. | `python tests/surface_provenance_contract.py` | A DNS-shaped connection to an unverified loopback endpoint gained a trusted identity or presentation. |
| `network-domains-may-be-absent` | Accept an empty or partial table of reviewed domain networks. | `python tests/surface_provenance_contract.py` | Incomplete policy gained a trusted identity or presentation. |
| `device-ignored` | Bypass the Looking Glass device test. | `python tests/surface_provenance_contract.py` | The panel with a helper holding the Looking Glass device gained a trusted identity or presentation. |
| `unplaced-socket-accepted` | Accept a socket absent from every readable table. | `python tests/surface_provenance_contract.py` | A browser holding a socket of an unread family gained a trusted identity or presentation. |
| `host-window-gone` | Return an empty detection when the window disappears during the Host proof. | `python tests/surface_provenance_contract.py` | A window gone after fd listing gained a trusted identity or presentation. |
| `literal-checkout-policy` | Read policy through the configured checkout spelling, so the protected file reader rejects a supported checkout symlink. | `python tests/surface_provenance_contract.py` | The panel during guest-agent health is not a host window (`network-table-unavailable`). |
| `window-start-time-ignored` | Ignore the start time in the process table. | `python tests/surface_provenance_contract.py` | A replaced window PID gained a trusted identity or presentation. |
| `late-child-ignored` | Recheck only existing processes and miss new descendants. | `python tests/surface_provenance_contract.py` | A new connected child gained a trusted identity or presentation. |
| `host-window-x11` | Drop the Wayland check for a Host snapshot in ShellState. | Runtime `provenance` | A host-window answer was presented where it does not hold. |
| `host-refresh-two-seconds` (2026-12-08) | `provenanceRefreshHostMs` becomes 2000 in ShellState. | Runtime `provenance` (latency stubbed, see below) | `provenance: "the Host evidence bound is not 1 s with a 500 ms refresh"` |
| `accent-host-not-polled` (2026-12-08) | `REFRESH_HOST_SECONDS` becomes 2.0 in focus accent. | `python tests/focus_provenance_accent_contract.py` | `a host window is not re-asked every 0.5 s, or the desktop is polled` |

### Stable channels and live presentation

Replayed with an isolated copy of each file. Restoring each copy produced
a byte-identical file and a green check. The provenance check is
`python tests/surface_provenance_contract.py`. The latency check is
`python tests/fixtures/surface_exit_latency.py /usr/bin/qmlscene6`.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `isolated-operation-refused` | Reject the installed operation interpreter invocation. | Provenance | The operation terminal asking for the become password is not a host window. |
| `extra-operation-option` | Accept an extra `-B` before the installed operation script after `-I`. | Provenance | Unexpected operation interpreter option on attach gained a trusted identity or presentation. |
| `no-operation-phase` | Use any running lifecycle record as Host evidence. | Provenance | A lifecycle operation after the password prompt gained a trusted identity or presentation. |
| `verify-existing-phase` | Accept a password-phase claim from Verify Existing. | Provenance | Verify Existing with a password-phase claim gained a trusted identity or presentation. |
| `duplicate-operation-id` | Parse an operation record with default JSON key handling. | Provenance | A duplicate operation ID with the matching value last gained a trusted identity or presentation. |
| `no-password-phase` | Disable the runner's publication of the echo-off prompt. | `python tests/host_operation_lifecycle_contract.py` | The echo-off host prompt did not publish its phase. |
| `late-password-phase-clear` | Revoke the prompt after forwarding the first input to the PTY. | `python tests/host_operation_lifecycle_contract.py` | The password phase still held when input entered the PTY. |
| `external-pipe-holder` (replayed 2026-12-17) | Skip external pipe holders while still checking both internal ends. | Provenance | A browser whose pipe a separate window below it holds gained a trusted identity or presentation. |
| `missing-pipe-end` | Permit a pipe with only its read end accounted for. | Provenance | A pipe whose writer cannot be found gained a trusted identity or presentation. |
| `named-fifo-accepted` | Ignore the FIFO type of a named descriptor. | Provenance | A named FIFO with unproven writers gained a trusted identity or presentation. |
| `companion-holder-only` | Read channels on the socket-pair holder alone and retain the full tree for final comparison. | Provenance | A socket-pair helper with a VM-connected child gained a trusted identity or presentation. |
| `unreadable-companion-child-ignored` | Omit companion descendants with unreadable executables. | Provenance | A socket-pair helper with an unreadable child gained a trusted identity or presentation. |
| `late-companion-child-ignored` | Skip the final comparison of companion subtrees. | Provenance | A socket-pair helper gaining a VM-connected child during the proof gained a trusted identity or presentation. |
| `socket-state-ignored` | Keep the first Internet rows while rechecking an unchanged inode. | Provenance | An unchanged socket inode connecting to a VM during the proof gained a trusted identity or presentation. |
| `unix-socket-state-ignored` | Keep the first Unix socket rows while rechecking an unchanged inode. | Provenance | An unchanged Unix socket inode connecting to a relay during the proof gained a trusted identity or presentation. |
| `operation-phase-recheck-ignored` | Skip the final operation endpoint and prompt-phase check. | Provenance | An operation leaving its password phase during the proof gained a trusted identity or presentation. |
| `expired-host-kept` (2026-12-08) | `provenanceEvidenceExpired()` keeps the Host observation when its clock runs out. | Latency | The scene exits 4: the held answer arrived while the bar still read Host after one second. |
| `live-accent-host-snapshot` (replayed 2026-12-08) | Let a Host window answer acquire an accent in `focus_accent.py`. | Latency | `a Host snapshot set an accent` |

The companion-socket replay keeps the reciprocal pair and skips only the
helper's other Unix channel into the named daemon. The benign helper
passed and the daemon case turned red. The first replay of the extra
interpreter option stayed green because its filter ran after an exact
interpreter match had already rejected the test argv. Accepting that
specific extra option at the match turned the regression red. An initial
holder-only replay truncated the tree and caused
`process-tree-changed`; limiting only the channel scan exposed the unsafe
Host result.

Until 2026-12-08 the bar and ring kept a process-backed Host answer
Unknown (`live-bar-host-snapshot`). The operator decision of 2026-12-07
replaced that rule with a one-second evidence bound, and
`expired-host-kept` replaces that row; the next section holds the rest.
The keyboard rule is in "A Host window turns the keyboard Host grey" below.
`live-accent-host-snapshot` was retired on 2026-12-17: a Host window's border
is Host grey since [ADR 0077](../docs/adr/0077-every-window-wears-its-network.md),
and `host-border-without-age` and `host-border-late-expiry` in "Every window
wears the colour of its network" take its place.

The former foreign-owner loopback mutation is now
`same-user-tcp-relay-is-host`; UID alone cannot clear a loopback peer.

The unreadable-descriptor, descendant-channel, relay and freshness rows
exercise the same rule from different points in the proof. Each refuses
Host whenever relevant evidence is missing or shows a Machine.


### Host evidence at most one second old (2026-12-08)

Operator decision of 2026-12-07 ([ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md),
amendment of 2026-12-08): a window reads Host only on evidence at most one
second old, and every Unknown names its reason. Replayed on 2026-12-08 by
a small driver (break one exact string, run the check, copy the file
back, compare byte for byte); every check exited 0 again afterwards.
Provenance is `python tests/surface_provenance_contract.py`; Runtime is
`python tests/host_quickshell_runtime_contract.py`; Latency is
`python tests/fixtures/surface_exit_latency.py /usr/lib/qt6/bin/qmlscene`.
The runtime contract runs the latency fixture before its scenarios, so a
ShellState break that both catch turns it red at the fixture. Those breaks
were replayed a second time with the latency subprocess stubbed, to show
the scenario's own check; the table gives that diagnostic.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `stale-proof-accepted` | `prove_no_reach()` loses its clock check after the final revalidation. | Provenance | `a foot whose proof took 1.001 s gained a trusted identity or presentation` |
| `caller-deadline-ignored` | `detect_transport()` ignores `evidence_deadline`. | Provenance | `a foot proven after its deadline 6999.999 gained a trusted identity or presentation` |
| `stream-deadline-dropped` | `stream_answer()` stops passing the request's deadline. | Provenance | `a stream answer completed 1.2 s after its request gained a trusted identity or presentation` |
| `bound-two-seconds` | `HOST_EVIDENCE_MAX_AGE = 2.0`. | Provenance | `the Host freshness bound is not one second: 2.0` |
| `datagram-reason-generic` | An unconnected UDP socket refuses as `network-peer-unproven` again. | Provenance | `unconnected datagrams: refusal 'network-peer-unproven', not 'datagram-destination-unproven'` |
| `expired-host-kept` | `provenanceEvidenceExpired()` keeps the Host observation. | Runtime `provenance` | `provenance: what + " kept Host on old evidence, or lost its reason"` |
| `late-host-shown` | `applyProvenancePayload()` shows Host for an answer whose clock already ran out (`if (false)`). | Runtime `provenance` | `provenance: what + " kept Host on old evidence, or lost its reason"` (the late answer) |
| `one-evidence-clock` | `startEvidenceClock()` always uses clock A, restarting the shown answer's clock. | Runtime `provenance` | `provenance: "the refresh restarted the shown answer's evidence clock"` |
| `refresh-clock-not-started` | `refreshProvenance()` sends without starting a clock. | Runtime `provenance` | `provenance: "the refresh restarted the shown answer's evidence clock"` |
| `unlisted-refusal-shown` | `validProvenance()` accepts any `transport_refusal`. | Runtime `provenance` | `provenance: "an unlisted refusal was shown: " + refused` |
| `refusal-words-dropped` | An unresolved answer keeps the generic reason instead of its refusal's words. | Runtime `provenance` | `provenance: "a browser's datagram refusal was not explained"` |
| `clock-full-second-late` | Clock A runs for `hostEvidenceMaxAgeMs + 300`. | Latency | `Host held 1.321 s after its request` |
| `clock-interval-unchecked` | Clock B runs for `hostEvidenceMaxAgeMs + 300`. | `python tests/surface_provenance_live_binding_contract.py` | `ShellState shows a Host window answer without its evidence clock` |
| `bar-host-window-unknown` | `validProvenance()` answers a Host window as unresolved again (the old rule). | `python tests/bar_core_focus_contract.py` | `sway: "Unknown has no distinct unresolved warning, or shows it for another state"` (the terminal state) |
| `accent-host-slow` (2026-12-15) | `REFRESH_HOST_SECONDS = 0.9`. | Latency | `SSH in a Host window took 1.225 s to paint dev` |
| `reader-spent-stdin` | The first Hyprland event reader of the compositor adapter keeps its heredoc pipe (`os.dup2(spent, 0)` dropped). | `python tests/host_compositor_adapter_behaviour_contract.py` | `focused-window-watch: the socket reader's standard input is ['pipe:[...]'], not /dev/null` |
| `user-manager-any-argv` | `user_manager()` accepts any argv starting with the manager's executable. | Provenance | `a browser with internal pipes beside an unreadable process posing as the manager gained a trusted identity or presentation` |
| `user-manager-any-scope` | `user_manager()` accepts any cgroup under the operator's user slice. | Provenance | `a browser with internal pipes beside an unreadable process outside the init scope gained a trusted identity or presentation` |
| `user-manager-any-saved-uid` | `user_manager()` checks only the real UID, not all four. The fixture's other saved UID is the operator's plus one, so the break shows when root runs the suite too. | Provenance | `a browser with internal pipes beside a manager with another saved user gained a trusted identity or presentation` |
| `user-manager-any-parent` | `user_manager()` accepts the manager whatever its parent. | Provenance | `a browser with internal pipes beside a manager that init did not start gained a trusted identity or presentation` |
| `vanished-not-rescanned` | A process that ends during the pipe scan is skipped without reading a fresh table. | Provenance | `a browser with internal pipes while other processes never settle gained a trusted identity or presentation` |
| `vanished-refuses` | A process that ends during the pipe scan refuses the pipes again (the behaviour before 2026-12-08). | Provenance | `a browser with internal pipes while another process ends is not a host window` |
| `rescan-replaced-window` | `resolve()` rescans even when the window process changed. | Provenance | `a replaced window PID gained a trusted identity or presentation` |
| `no-rescan` | `DETECTION_ATTEMPTS = 1`. | Provenance | `a new connected child: refusal 'process-tree-changed', not 'machine-network-peer'` |
| `listing-failure-not-rescanned` | `RESCANNED_REFUSALS` loses `descriptors-unreadable`. | Provenance | `a browser whose content process listing failed once is not a host window` |
| `pipe-skew-refuses` | A one-sided pipe refuses as `pipe-peer-unproven` without reading its holders again. | Provenance | `a browser whose pipe writer was listed after its reader is not a host window` |
| `pipe-flags-closed-refuses` | A pipe whose flags cannot be read refuses as `pipe-peer-unproven` without reading its holders again. | Provenance | `a browser whose pipe descriptor closed before its flags were read is not a host window` |
| `late-child-not-checked` | `verify_pipes()` no longer looks for a child forked after the table was read. | Provenance | `a browser whose pipe writer was forked after the table was read is not a host window` |
| `exit-during-read-unexplained` | `detect_transport()` no longer turns a proof error into `process-tree-changed` when a descendant ended. | Provenance | `a browser whose content process exited while its executable was read is not a host window` |
| `zombie-not-ended` | `process_ended()` treats a zombie as running. | Provenance | `a browser whose content process stays a zombie during every scan: refusal 'detection-failed', not 'descendant-not-inspectable'` |
| `terminal-holders-unscanned` | `verify_terminal_holders()` returns before scanning. | Provenance | `a foot whose terminal a setsid ssh outside its tree holds gained a trusted identity or presentation` |
| `terminal-holders-unread-accepted` | An operator process whose descriptors cannot be read is skipped by the terminal scan. | Provenance | `a foot beside an operator process whose descriptors cannot be read gained a trusted identity or presentation` |
| `typing-clears-phase` | The operation runner clears the password phase on every forwarded chunk again. | `python tests/host_operation_lifecycle_contract.py` | `typing printable password bytes ended the password phase` |
| `newline-cleared-after-write` | The runner clears the phase only after writing the chunk that holds the newline. | Lifecycle | `the password phase still held when input entered the PTY` |
| `control-bytes-typed` | `typing_only()` accepts every byte. | Lifecycle | `the password phase still held when input entered the PTY` |

The resolver's clock check before the final revalidation is an early exit
only and has no row: the check after the revalidation decides, and the
contract's `AgedClock` ages the evidence exactly during the revalidation.
Likewise the terminal scan runs twice, before and after the final
revalidation; removing either call alone leaves the other to refuse, so
the row breaks the scan itself.

The two breaks this section must contain, Host for a window with an
unreadable descendant and Host for a window whose descendant reaches a
VM, were replayed again on 2026-12-08 on the final code. The descriptor
listing now feeds the terminal scan as well, so the first check to turn
red changed:

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `unreadable-descendant-is-host` (2026-12-08) | `descriptors()` returns an empty list when a listing fails. | Provenance | `a foot beside an operator process whose descriptors cannot be read gained a trusted identity or presentation` |
| `descendant-reach-unread` (2026-12-08) | The Host proof reads the channels of the window process only (`held` keeps `pid` alone). | Provenance | `a shell without a controlling terminal gained a trusted identity or presentation` |

### A Host window turns the keyboard Host grey (2026-12-15)

Operator rule of 2026-12-15 ([ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md),
amendment of that date): in focus-trust a window proven Host sets the
keyboard to the Host colour, as the empty desktop does; a window that reads
Unknown keeps the restore and is never set to Host. The two
`host-restore-reason` rows replace the row of 2026-12-08 that required a
restore for a Host window. Every break is one exact string in
`tools/focus_accent.py`, replayed on 2026-12-15: save a copy, break, run the
check, copy the file back, compare byte for byte; both checks exited 0 on the
restored file. Delete `tools/__pycache__/focus_accent*` after each break: one
that keeps the file's size, applied within the same second, otherwise runs
the cached bytecode of the previous version and looks green. Accent is
`python tests/focus_provenance_accent_contract.py`; Latency is
`python tests/fixtures/surface_exit_latency.py /usr/lib/qt6/bin/qmlscene`.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `host-restore-reason` (restore for a Host window) | `plan()` never takes its `focus-host-window` branch, so a Host window gets `restore` again. | Accent; Latency | `focus-trust did not set the Host colour for a Host window: {... 'action': 'restore', ...}`; `a Host window did not turn the keyboard Host grey` |
| `host-restore-reason` (Host for an Unknown window) | `plan()` sets the Host zones in the branch that restores for an unregistered window. | Accent | `focus-trust did not plan the operator's colours for foot: {... 'action': 'set', 'identity': 'host', ...}` |
| `keyboard-old-evidence` | `proven_host_window()` drops its `evidence_age` test. | Accent | `a Host answer with evidence one second old was not refused the keyboard: {... 'action': 'set', ...}` |
| `keyboard-age-not-passed` | `present()` gives `plan()` an age of zero. | Accent | `one-second-old Host evidence did not return the operator's colours: ['5b8cff', ...]` |
| `keyboard-write-unchecked` | `apply_rgb()` drops the age check just before the write. | Accent | `Host evidence that expired before the write painted Host: ['8b949e', ...]` |
| `keyboard-bound-two-seconds` | `HOST_EVIDENCE_MAX_AGE = 2.0` in `focus_accent.py`. | Accent | `the keyboard's Host evidence bound is not the resolver's one second` |
| `keyboard-host-any-trust` | `proven_host_window()` drops `trust == "host"`. | Accent | `a Host answer with another trust was not refused the keyboard` |
| `keyboard-host-guest-metadata` | `proven_host_window()` drops `guest_metadata_authoritative is False`. | Accent | `a Host answer with guest metadata was not refused the keyboard` |
| `keyboard-host-without-pid` | `proven_host_window()` drops the PID test. | Accent | `a Host answer with no PID was not refused the keyboard` |
| `host-grey-held` | `apply_rgb()` holds the grey of a Host window like any other colour. | Accent | `no answer kept the Host grey after a refresh: ['8b949e', ...]` |
| `host-grey-only-when-written` | The grey counts as a Host window's only when that window's answer wrote it, not when the empty desktop had. | Accent | `a failed registration kept a Host window's grey: ['8b949e', ...]` |
| `keyboard-deadline-dropped` | The refresh no longer passes the shown proof's expiry to the resolver. | Accent | `the refresh did not have to finish before the shown proof expires: [None, None]` |
| `host-refresh-from-answer` | The refresh of a Host window is due 0.5 s after its answer instead of its request. | Accent | `a Host window is due in 0.5 s, not 0.5 s after its request` |
| `host-grey-minute` | A failed write waits 60 s even while the grey is shown. | Accent | `a failed write left the Host grey on a Machine past one tick` |

The first replay of `accent-host-slow` stayed green for the cached-bytecode
reason above. `keyboard-age-not-passed` and `keyboard-write-unchecked` also
stayed green at first, each hidden by the other; the fixture now starts from
a Machine's colour for the first and ages the proof during the broker's
status answer for the second.

### The document portal's helper and spoiled scans (2026-12-15)

[ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md),
amendment of 2026-12-15: one set-user-ID helper may stay unread, bound by
kernel facts, and a scan spoiled by a starting or ending process is asked
again at the Host pace. Same procedure as above. Provenance is
`python tests/surface_provenance_contract.py`; Accent is
`python tests/focus_provenance_accent_contract.py`; Runtime is
`python tests/host_quickshell_runtime_contract.py`. Each Provenance
diagnostic after the first starts with `a foot beside` and ends with `gained
a trusted identity or presentation`.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `portal-helper-refused` | `accounted_unread()` accepts the user manager only (the behaviour before). | Provenance | `a foot beside the document portal's FUSE helper is not a host window` |
| `any-unread-accepted` | `accounted_unread()` accepts every unreadable operator process. | Provenance | `an operator process whose descriptors cannot be read` |
| `portal-helper-any-uid` | `portal_mount_helper()` drops the helper's UID test. | Provenance | `a FUSE helper that does not run as root` |
| `portal-helper-any-argv` | Only `argv[0]` is compared. | Provenance | `a FUSE helper with another mount point` |
| `portal-helper-any-unit` | The helper's cgroup is not read. | Provenance | `a FUSE helper outside the portal's unit` |
| `portal-helper-terminal` | The `row.tty` test is dropped. | Provenance | `a FUSE helper with a terminal` |
| `portal-daemon-any-unit` | The daemon's cgroup is not read. | Provenance | `a FUSE helper whose daemon is outside its unit` |
| `portal-daemon-any-uid` | The daemon's UIDs are not compared. | Provenance | `a FUSE helper whose daemon uses files as another user` |
| `portal-daemon-any-executable` | The daemon's executable is not compared. | Provenance | `a FUSE helper whose daemon is another program` |
| `portal-daemon-any-parent` | The daemon's parent need not be the user manager. | Provenance | `a FUSE helper whose daemon the user manager did not start` |
| `accent-spoiled-scan-slow` | `refresh_period()` gives a spoiled scan the 3 s period. | Accent | `a window refused for descriptors-unreadable is re-asked every 3.0 s` |
| `accent-lasting-refusal-fast` | `SPOILED_SCANS` gains `descendant-not-inspectable`. | Accent | `the spoiled scans are not the resolver's` |
| `shell-spoiled-scan-slow` | `provenanceRefreshMs` gives a spoiled scan the 3 s period. | Runtime | `provenance: "a window refused for " + refusals[index][0] + " is re-asked every " ...` |
| `shell-lasting-refusal-fast` | `provenanceSpoiledScans` gains `pipe-peer-unproven`. | Runtime | `the shell's spoiled scans are not the resolver's rescanned refusals` |

### Connecting sessions, inner terminals and honest refusals (2026-12-15)

[ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md), the
three review cases of the 2026-12-15 amendment. Same procedure and the same
names for the checks; Latency is
`python tests/fixtures/surface_exit_latency.py /usr/lib/qt6/bin/qmlscene`. The
Runtime contract runs it first, so a break of the shell's pace turns that
contract red there too.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `accent-connecting-slow` | `refresh_period()` ignores `since_host`. | Accent; Latency | `a connecting window is due in 3.0 s`; `the accent took the network 3.013 s and the keyboard 3.014 s after SSH connected` |
| `accent-connecting-for-ever` | `refresh_period()` drops the `CONNECTING_SECONDS` limit. | Accent | `a session that never connects kept the Host pace 60.6 s` |
| `accent-connecting-any-refusal` | Any refusal after Host keeps the Host pace. | Accent | `destination-unmatched 0.6 s after Host is re-asked every 0.5 s` |
| `accent-title-forgets-host` | `on_focus()` forgets Host for the same window too. | Accent | `the same window reported again lost the Host pace` |
| `accent-other-window-inherits` | `on_focus()` keeps Host for another window. | Accent | `a window that was never Host got the Host pace` |
| `shell-connecting-slow` | `provenanceRefreshMs` ignores `provenanceWasHost`. | Latency | `the bar took the network 3.024 s after SSH connected` |
| `shell-connecting-for-ever` | `provenanceConnectingExpired()` does nothing. | Runtime | `provenance: "a session that never connects keeps the Host pace"` |
| `shell-connecting-clock-dropped` | A Host answer no longer starts `provenanceConnectingClock`. | Runtime | `provenance: "a connecting session after Host is not re-asked every 500 ms"` |
| `shell-title-forgets-host` | `requestProvenance()` forgets Host for the same surface too. | Runtime | `provenance: "the same window reported again lost the Host pace"` |
| `shell-other-window-inherits` | `requestProvenance()` keeps Host for another surface. | Runtime | `provenance: "a window refused for " + refusals[index][0] + " is re-asked every " ...` (`ssh-peer-unproven`, which must keep 3 s there) |
| `connecting-rules-disagree` | `provenanceConnectingMs: 20000`. | Runtime | `the shell and the focus accent do not share one rule for a connecting session` |
| `separate-window-terminal-unread` | `verify_terminal_holders()` leaves out every process of the window's tree, as before. | Provenance | `a foot whose inner terminal process 813 of a separate window holds gained a trusted identity or presentation` |
| `unreadable-named-holder` | The terminal scan refuses an unreadable process as `session-outside-window`. | Provenance | `a foot beside an operator process whose descriptors cannot be read: refusal 'session-outside-window', not 'other-process-unreadable'` |
| `unreadable-named-pipe` | The pipe scan refuses an unreadable process as `pipe-peer-unproven`. | Provenance | `refusal 'pipe-peer-unproven', not 'other-process-unreadable'` |
| `unsettled-named-holder` | The terminal scan's last refusal is `session-outside-window`. | Provenance | `a foot while other processes never settle: refusal 'session-outside-window', not 'host-processes-unsettled'` |
| `unsettled-named-pipe` | The pipe scan's last refusal is `pipe-peer-unproven`. | Provenance | `refusal 'pipe-peer-unproven', not 'host-processes-unsettled'` |

An SSH client below the separate window has no row: it is refused by name
(`unattributable-session`) before the scan, so only a program the table does
not name shows the break.

### A grey that expires by its own age (2026-12-16)

[ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md), the
review cases of 2026-12-16. The focused window is reported again during every
resolution and every broker call, with a new title or a new application name,
while a fake clock runs. Same procedure and names as above; every break is in
`tools/focus_accent.py`.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `grey-no-expiry` | `expire_host_grey()` never acts. | Accent | `a window whose title keeps changing, now a Machine, kept ['8b949e', ...] for 5.050 s` (the fixture's limit) |
| `grey-expiry-bound-to-report` | The expiry passes `correlation()` to `apply_rgb()` like any other decision. | Accent | `a window whose title keeps changing, now a Machine, kept ['8b949e', ...] for 5.050 s` |
| `grey-resolution-not-counted` | `host_grey_left()` ignores how long a resolution takes. | Accent | `... kept ['fff00f', ...] for 1.040 s` |
| `grey-loop-oversleeps` | `wait_seconds()` ignores the expiry. | Accent | `... kept ['fff00f', ...] for 1.140 s` |
| `grey-loop-spins` | `wait_seconds()` ignores when the broker may be asked again. | Accent | `the loop waits 0.0 s for a broken broker` |
| `grey-no-margin` | `HOST_GREY_MARGIN_SECONDS = 0.0`. | Accent | `a window whose application name keeps changing, now a Machine, kept ['fff00f', ...] for 1.040 s` |
| `desktop-grey-expires` | The empty desktop does not take the grey over from a Host window. | Accent | `a failed registration over the desktop's grey left ['fff00f', ...]` (2026-12-17; before that fixture, `the empty desktop lost its Host grey, if only for a moment`) |
| `grey-age-from-first-proof` | The grey ages from the first proof instead of the newest. | Accent | `a Host window lost its grey, if only for a moment` |

The last two stayed green at first: the pass that took the grey away set it
again at once, and the fixture looked only at the colour left at its end. It
now also requires that nothing was written.

### Slow answers, other accounts and hypervisors (2026-12-16)

The other review cases of the same ADR amendment, same procedure. The
Provenance breaks are in `tools/surface_provenance.py`, the others in
`ShellState.qml`. Binding is
`python tests/surface_provenance_live_binding_contract.py`. A Provenance
diagnostic that names a process which must refuse ends with `gained a
trusted identity or presentation`.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `host-refresh-from-answer` (shell) | `provenanceRefreshDelayMs` does not subtract what the answer took. | Latency; Runtime | `an unchanged Host window left Host 0.948 s after the first of 2 questions, each answered in 0.35 s` |
| `host-refresh-no-gap` | `provenanceRefreshGapMs: 1`. | Runtime | `provenance: "a Host window answered in " + took[0] + " ms is asked again " ...` |
| `refresh-timer-ignores-delay` | The refresh timer uses `provenanceRefreshHostMs` for every window. | Binding | `ShellState no longer re-asks about the focused surface on a bounded period` |
| `other-account-skipped` | `require_unread_accounted()` accepts every process of another account (the behaviour before). | Provenance | `a foot beside an orphan of another account in the operator's slice` |
| `pipe-other-account-skipped` | The same, in the pipe scan only. | Provenance | `an orphan of another account that may hold its pipe` |
| `other-account-any-slice` | The slice is not compared. | Provenance | `a foot beside a system service started later is not a host window` |
| `other-account-slice-unread` | A slice that cannot be read counts as outside. | Provenance | `a process of another account whose slice cannot be read` |
| `other-account-any-start` | The start is not compared. | Provenance | `a foot beside the login that started the session is not a host window` |
| `other-account-same-tick` | A start in the window's own clock tick counts as earlier. | Provenance | `an orphan of another account started in the window's own clock tick` |
| `other-account-no-lineage` | Every later process in the slice refuses, whatever its parent. | Provenance | `a foot beside a later login of another account is not a host window` |
| `other-account-parent-gone` | A parent missing from the table counts as another program. | Provenance | `a process of another account whose parent is gone` |
| `other-account-manager-adopts` | The user manager does not count as an adopter. | Provenance | `an orphan of another account the user manager adopted` |
| `other-account-launcher-adopts` | The window's ancestors do not count as adopters. | Provenance | `an orphan of another account its own launcher adopted` |
| `controlling-terminal-unread` | The controlling terminal of other processes is not compared. | Provenance | `a process of another account on its terminal` |
| `kvm-unread` | `hypervisor()` looks at the executable only. | Provenance | `a window holding /dev/kvm` |
| `kvm-device-only` | `KVM_OBJECT` matches `/dev/kvm` only. | Provenance | `a window holding anon_inode:kvm-vm` |
| `qemu-unnamed` | `hypervisor()` looks at the descriptors only. | Provenance | `a window running QEMU without KVM` |

An earlier version followed the parents up to a program of the operator's.
Its mutation, stopping at the first parent, stayed green, because that parent
is judged by the same scan; the walk was removed.

### The desktop's grey, repeated reports and ends held outside (2026-12-17)

[ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md), the
review cases of 2026-12-17. Same procedure and names as above. Accent breaks
are in `tools/focus_accent.py`, Provenance breaks in
`tools/surface_provenance.py`, Runtime breaks in `ShellState.qml`. A
Provenance diagnostic that names a window which must refuse ends with `gained
a trusted identity or presentation`.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `desktop-grey-unbounded` | No clock starts when the desktop's grey is on a window (the behaviour before). | Accent | `over the desktop's grey, a Machine whose title keeps changing kept ['8b949e', ...] for 5.200 s` |
| `desktop-grey-clock-restarts` | Every report starts that clock again. | Accent | the same |
| `desktop-grey-known-after-write` | The grey is remembered only after a write nothing overtook. | Accent | `a window reported during the desktop's write kept ['8b949e', ...]` |
| `desktop-grey-forgotten-at-restart` | A new service does not count the colours it finds as a possible grey. | Accent | `after a restart the desktop's grey stayed on a Machine` |
| `desktop-grey-no-answer-holds` | No answer at all ends the clock, like an answer. | Accent | `no answer over the desktop's grey left ['8b949e', ...]` |
| `desktop-grey-answer-keeps-clock` | An answer that holds the colours does not end the clock. | Accent | `a failed registration over the desktop's grey left ['fff00f', ...]` |
| `desktop-grey-any-mode` | The clock also starts outside `focus-trust`. | Accent | `a focused window took the host claim's grey away` |
| `desktop-grey-minute` | A write that fails over the desktop's grey waits 60 s. | Accent | `a failed write left the desktop's grey on a Machine past one tick` |
| `paired-holder-unread` | `verify_pipes()` does not look for the ends of internal Unix connections (the behaviour before). | Provenance | `a browser whose own socket pair an ssh outside holds (peer end)` |
| `paired-scan-needs-pipe` | It looks for them only when the window has a pipe. | Provenance | the same |
| `paired-one-end` | Only one end of each connection is looked for. | Provenance | the same |
| `paired-anonymous-only` | Connections with a named end are left out. | Provenance | `a browser whose own named socket an ssh outside holds` |
| `serial-line-unread` | A hypervisor serving a terminal opened in the window does not refuse (the behaviour before). | Provenance | `a foot with the serial line of a QEMU outside it` |
| `serial-line-needs-own-terminal` | The scan runs only for a window that draws a terminal. | Provenance | `a graphical serial viewer on the line of a QEMU outside it` |
| `serial-line-controlling-unread` | Controlling terminals do not count as opened. | Provenance | `a viewer whose controlling terminal is the line of a QEMU outside it` |
| `serial-line-any-master` | A hypervisor holding any master refuses. | Provenance | `a foot with a terminal another foot draws, beside a QEMU serving another is not a host window` |
| `serial-line-any-program` | Any program holding the master refuses. | Provenance | `a foot with a terminal another foot draws is not a host window` |
| `report-clears-host` | `requestProvenance()` drops the Host answer at every report (the behaviour before). | Runtime | `provenance: what + " did not read Host"` (a Foot reported again); `fullscreen-frame` was red on the code before the change: `what + " took a Host window's reading away"` |
| `report-keeps-any-surface` | The answer is kept whatever surface is reported. | Runtime | `provenance: "a newly focused window kept the previous window's Host answer"` |
| `report-keeps-x11` | The surface key leaves out the X11 flag. | Runtime | `fullscreen-frame: what + " did not get the warning ring"` |
| `report-clock-moved` | The kept answer takes the new request's clock. | Runtime | `provenance: what + " did not read Host"` |
| `report-not-asked` | A repeated report sends no question. | Runtime | `provenance: "a Foot reported again was not asked about again"` |

`serial-line-any-master` stayed green at first: no fixture had both a terminal
opened from elsewhere and a hypervisor serving a different one.

### A browser's helpers on its pipes (2026-12-17)

[ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md), the cases
from the live browsers. Same procedure and names as above; every break is in
`tools/surface_provenance.py` and every check is Provenance. The fixture is
Chrome opened from a Foot, so each case is asked of both windows; the
diagnostics below begin with `google-chrome`, the first one asked. The
`lock-` cases have a browser of their own.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `pipe-holder-not-inspected` | An outside holder the window may have left is accepted without being inspected. | `with a crash handler connected to a Machine gained a trusted identity or presentation` |
| `pipe-holder-by-name` | `left_by_window()` accepts any `chrome_crashpad_handler`. | `with another program's crash handler on its pipes gained a trusted identity or presentation` |
| `pipe-holder-any-parent` | `left_by_window()` does not look at the parent. | `with a crash handler reading a pipe from another program's child: refusal 'machine-network-peer', not 'pipe-peer-unproven'` |
| `pipe-holder-manager-unproven` | The user manager is known by its arguments alone. | `with a crash handler below a false user manager gained a trusted identity or presentation` |
| `pipe-holder-any-age` | `left_by_window()` does not compare the start times. | `with a crash handler older than itself on its pipes gained a trusted identity or presentation` |
| `pipe-holder-children-skipped` | Only the holder is inspected, not its descendants. | `with a crash handler whose child is connected to a Machine: refusal 'process-tree-changed', not 'machine-network-peer'` |
| `helper-pipes-not-followed` | Only the window's own pipes lead to a helper, and the pipe scan lets the others pass. | `with a crash handler reading a pipe from a Machine's client: refusal 'pipe-peer-unproven', not 'machine-network-peer'` |
| `companion-rounds-unbounded` | No limit on the steps from one helper to the next. | `with a chain of 5 helpers gained a trusted identity or presentation` |
| `companion-count-unbounded` | No limit on the processes. | `with 65 processes outside its tree gained a trusted identity or presentation` |
| `companion-rounds-cut-short` | The search stops at the last step without refusing. | None: stays green. |

| `lock-any-fifo` | No named FIFO refuses. | `a browser reading an inhibitor lock gained a trusted identity or presentation` |
| `lock-readable` | `inhibitor_lock()` does not look at how the descriptor was opened. | the same |
| `lock-any-owner` | It does not look at the owner. | `a browser with a FIFO root does not own among the locks gained a trusted identity or presentation` |
| `lock-open-to-others` | It does not look at the mode. | `a browser with an inhibitor lock open to others (620) gained a trusted identity or presentation` |
| `lock-any-place` | It does not look at the path. | `a browser writing another FIFO beside the locks gained a trusted identity or presentation` |
| `lock-refused` | Every named FIFO refuses (the behaviour before). | `a browser with an inhibitor lock is not a host window` |

`companion-rounds-cut-short` stays green because the pipe scan and the socket
check that follow refuse the helper left out, with the same two codes. The
explicit refusal is kept so that the bound does not depend on them.
`pipe-holder-by-name` first stopped at the false user manager, whose hidden
descriptors refused on their own; the fixture's false manager is readable now.

### The platform's own panel (2026-12-18)

[ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md), amendment
of 2026-12-18. Same procedure as above: each break replaces one exact string,
the check is run, the file is copied back and compared. Unless the row says
otherwise the break is in `tools/surface_provenance.py` and the check is
`python tests/shell_panel_identity_contract.py` (Panel). Every diagnostic
below begins with `Custosphera panel identity contract:`, and the ones that
end in `gained a trusted identity or presentation` go on with the answer.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `class-decides` | `resolve()` answers `host_panel()` for any unregistered window of class `org.quickshell`, before any proof. | `the user manager was not asked once for one answer` |
| `class-decides-elsewhere` | The process proof's Host answer is also given to a refused window of class `org.quickshell`. | `a program with the panel's class and title 'Custosphera' gained a trusted identity or presentation` |
| `fallback-to-process-proof` | A refused panel identity falls back to the process proof. | `a new process under the panel's old PID gained a trusted identity or presentation, or another refusal than 'panel-identity-unproven'` (`descendant-not-inspectable`) |
| `class-refusal-dropped` | A window of class `org.quickshell` that is not the proven panel, and reaches no Machine, is no longer refused. | `a quiet program with the panel's class and title 'Custosphera' gained a trusted identity or presentation` (`host-process-no-vm-access`) |
| `managed-hint-dropped` | The proven panel reads Host whatever app id its window shows. | `HyperLab surface provenance contract: the panel showing a managed console's app id gained an identity` (`host-shell-panel`) |
| `owner-unchecked` | `system_owned()` does not look at the owner. | `the panel with a QML file of another account gained a trusted identity or presentation` |
| `mode-unchecked` | It does not look at the mode. | `the panel with a QML file anyone may write gained a trusted identity or presentation` |
| `tree-unchecked` | The installed QML is not walked. | the same |
| `program-link-unchecked` | `/usr/bin/qs` is not required to lead to `/usr/bin/quickshell`. | `the panel whose command names another program gained a trusted identity or presentation` |
| `main-process-unbound` | The user manager's main process is not compared. | `a second qs -c hyperlab outside the unit gained a trusted identity or presentation` |
| `pidfd-unbound` | Only its PID is compared, not its pidfd identity. | `a new process under the panel's old PID gained a trusted identity or presentation` |
| `dropins-ignored` | `DropInPaths` is not looked at. | `the panel under a user drop-in gained a trusted identity or presentation` |
| `reload-ignored` | `NeedDaemonReload` is not looked at. | `the panel under a unit changed on disk since it was loaded gained a trusted identity or presentation` |
| `fragment-unchecked` | `FragmentPath` is not compared. | `the panel under a user unit masking the installed one gained a trusted identity or presentation` |
| `exec-start-unchecked` | `ExecStart` is not compared. | `the panel under another ExecStart gained a trusted identity or presentation` |
| `loadstate-unchecked` | `LoadState` is not compared. | `the panel under a unit whose file is gone gained a trusted identity or presentation` |
| `cgroup-unbound` | The unit's cgroup is not compared with the process's. | `the panel under another cgroup gained a trusted identity or presentation` |
| `peer-unbound` | The answering process is not bound to the panel's parent or the user manager. | `an answer from a process that is not the panel's parent gained a trusted identity or presentation` |
| `peer-any-parent` | Only to the parent: `user_manager()` is not asked. | `an answer from a process outside the manager's scope gained a trusted identity or presentation` |
| `manager-uid-unchecked` | `manager_unit()` does not compare the socket peer's account with the operator's. | `an answer from another account's socket gained a trusted identity or presentation` |
| `loader-env-allowed` | No variable prefix refuses. | `the panel started with LD_LIBRARY_PATH=... gained a trusted identity or presentation` |
| `home-unchecked` | `HOME` is not compared with the operator's home. | `the panel started with HOME=.../home/elsewhere gained a trusted identity or presentation` |
| `user-config-ignored` | `~/.config/quickshell/hyperlab` and `manifest.conf` are allowed. | `the panel with ~/.config/quickshell/hyperlab gained a trusted identity or presentation` |
| `maps-unchecked` | The memory map is not read. | `the panel with a library of another account gained a trusted identity or presentation` |
| `inode-unbound` | A mapped file is not bound by its inode. | `the panel running a library replaced since gained a trusted identity or presentation` |
| `traced-allowed` | `TracerPid` is not looked at. | `the panel as a traced panel gained a trusted identity or presentation` |
| `namespace-unchecked` | The mount and user namespaces are not compared. | `the panel in another mount namespace gained a trusted identity or presentation` |
| `recheck-dropped` | The process is not read again at the end. | `a panel replaced while it was read gained a trusted identity or presentation` |
| `stale-unchecked` | The one-second bound is not checked. | `the panel proven in 1.2 s gained a trusted identity or presentation, or another refusal than 'host-evidence-stale'` |
| `unit-drift` | `roles/host_desktop_hyprland/files/hyperlab-quickshell.service` runs `/usr/bin/qs -c hyperlab -v`. | `the unit runs another program than the resolver proves` |
| `accent-panel-unknown` | `tools/focus_accent.py`: `HOST_WINDOW_REASONS` without `host-shell-panel`. Check: Accent. | `HyperLab focus provenance accent contract: the platform's panel does not turn the keyboard Host grey like a Host window` |
| `shell-panel-unknown` | `ShellState.qml`: `hostWindowReasons` without `host-shell-panel`. Check: `python tests/host_quickshell_runtime_contract.py`. | `HyperLab Quickshell runtime contract: provenance: "the platform's panel did not read Host in its own words"` |

All thirty-two were red. `class-decides` stops at the
first check because the real panel then reads Host without asking the user
manager; `class-decides-elsewhere` is the same rule reached by another
program, and stops at the lookalike.
`resolve()` now reads the window's executable before either proof. Three
earlier breaks of its process-proof path were replayed on the changed code and
were red with the diagnostics catalogued for them: `unregistered-is-host`,
`rescan-replaced-window` and `no-rescan`.
Since the panel's class refuses on any other program, a second Quickshell
reads Unknown even through the process proof, so `fallback-to-process-proof`
now stops later: at a replaced panel process whose children the process proof
cannot read, with that proof's refusal instead of the panel's. With the
class refusal in place, `class-decides`, `class-decides-elsewhere` and
`unregistered-is-host` were replayed and were red with the diagnostics above.

A library below the home (2026-12-25). The case was green only because the walk
up to `/` met `/tmp`, which anyone may write: the fixture called the library
root's. The home is now the operator's in the fixture, and the directories
above the fixture read as root's, mode 755, wherever `TMPDIR` is. The walk to a
domain record gets the same answer for them: where user 0 is not mapped the
console cases stopped at `domain-record-unsafe`, because `/` is not root's there.
The whole contract stops at an earlier case on these breaks, so
`check_home_library()` was run alone; the two in the table above were replayed
on the whole contract as well, with the diagnostics listed there.

| Mutation | Break | Observed red diagnostic of `check_home_library()` |
| --- | --- | --- |
| `owner-unchecked` | As above. | `the panel running a library from the home directory gained a trusted identity or presentation` |
| `maps-unchecked` | As above. | the same |
| `walk-unchecked` | `system_owned()` returns after `path` itself, without the directories above it. | `the panel running a library of root's from the operator's home directory gained a trusted identity or presentation`; the whole contract: `the panel with a configuration root of another account gained a trusted identity or presentation` |

Each was red as the user, in `unshare --user --map-current-user`, with `TMPDIR`
on a directory of mode 755 under the home, and as user 0 of
`unshare --user --map-root-user`; restored, the contract passed.

## Documentation captures: navigation IPC, live walk and demo renders

The check is `python tests/documentation_capture_contract.py`. QML
filenames below are under
`roles/host_desktop_common/files/quickshell/hyperlab/`. Before each break,
save the named file to a separate copy; make only the named change, run the
check, copy the saved bytes back, compare them and rerun the check.

| Mutation | File and break | Observed red diagnostic | Restored |
| --- | --- | --- | --- |
| `route-missing` | `ShellIpc.qml`: delete the `controls-audio` line from `navigationRoutes`. | no IPC route for controls-audio | Exit 0, OK. |
| `section-without-route` | `ShellSurfaces.qml`: add `"gpu"` to the `controls` subpages. | no IPC route for controls-gpu | Exit 0, OK. |
| `machine-action` | `ShellIpc.qml`: `machine()` also calls `ipc.shellSurfaces.requestClipboardSend(wanted, "")`. | navigate.machine: navigation route uses shellSurfaces.requestClipboardSend | Exit 0, OK. |
| `action-object` | `ShellIpc.qml`: declare `required property var machineActions`. | ShellIpc.qml holds more than state, coordinator and theme | Exit 0, OK. |
| `raise` | `ShellIpc.qml`: `enterRoute` passes `true` as the third argument of `openWorkspacePage`. | enterRoute: openWorkspacePage may ask the compositor for a raise | Exit 0, OK. |
| `confirm-reached` | `ShellSurfaces.qml`: `openCreateForm` also calls `surfaces.submitConfirmation()`. | a navigation route reaches ['submitConfirmation'] | Exit 0, OK. |
| `receiver-dispatch-view` | `WorkspaceSurface.qml`: `onCreateFormRequested` also calls `workspace.machineActions.invoke("start", "fixture")`. | WorkspaceSurface.qml: a receiver of createFormRequested calls the action transport's invoke | Exit 0, OK. |
| `receiver-dispatch-root` | `shell.qml`: the coordinator block gains `onCreateFormRequested: open => sharedMachineActions.invoke("start", "fixture")`. | shell.qml: a receiver of createFormRequested calls the action transport's invoke | Exit 0, OK. |
| `form-stays` | `ShellIpc.qml`: `formDown` returns `true` without closing the form. | navigation routes: "machines left the Create form over the inventory" | Exit 0, OK. |
| `busy-unchecked` | `ShellIpc.qml`: `open` no longer brings the form down, or answers `busy`, before Machines. | navigation routes: "machines left the Create form over the inventory" | Exit 0, OK. |
| `in-flight-hidden` | `WorkspaceSurface.qml`: drop the `machineActions.creating` guard from `onCreateFormRequested`. | navigation routes: "Machines or a selection was acknowledged under an in-flight Create form" | Exit 0, OK. |
| `machine-bare-name` | `ShellIpc.qml`: `machine()` answers the bare name. | navigation routes: "machine() did not select and show the named Machine" | Exit 0, OK. |
| `current-drops-output` | `ShellIpc.qml`: `current()` reports an empty transient output. | navigation routes: "openOn did not put the panel on the named output, or current() lost it" | Exit 0, OK. |
| `inside-repo` | `tools/docs/capture-shell`: `inside_repo` matches the repository root only. | a refused directory was created inside the repository | Exit 0, OK. |
| `trailing-slash` | `tools/docs/capture-shell`: strip one trailing slash instead of all of them. | `link-repo//` was not refused (is a symlink): ... resolves somewhere else | Exit 0, OK. |
| `listing-status` | `tools/docs/capture-shell`: `find ... -print -quit \|\| true` inside the substitution. | a directory that cannot be listed was taken for an empty one | Exit 0, OK. |
| `draft-ignored` | `tools/docs/capture-shell`: the Create form preflight compares the form with `never`. | a walk started over an open Create form | Exit 0, OK. |
| `slot-not-rechecked` | `tools/docs/capture-shell`: `capture` no longer calls `on_slot`. | a capture was taken after the focused output changed | Exit 0, OK. |
| `switch-not-checked` | `tools/docs/capture-shell`: no `on_slot` right after the switch to the empty slot. | stays green, see below | Exit 0, OK. |
| `slot-not-restored` | `tools/docs/capture-shell`: `restore` replaces the `workspace-select` of the saved slot with `true`. | the live walk failed: capture-shell: the compositor did not return to slot 2 | Exit 0, OK. |
| `transient-any-output` | `tools/docs/capture-shell`: `restore` reopens the transient with `open` instead of `openOn` its output. | the shell was not put back: ... 'transient': 'panel', 'output': 'eDP-1' ... | Exit 0, OK. |
| `script-accepts-bare` | `tools/docs/capture-shell`: the Machine reply may also be the bare name. | an absent Machine named refused was captured | Exit 0, OK. |
| `demo-drops-unknown` | `tools/docs/render_demo.py`: the scene walks `fixture.focus.slice(0, -1)`. | capture-shell --demo failed: demo renders missing: demo-bar-unknown-1920x1080.png, demo-bar-unknown-3840x2160.png | Exit 0, OK. |
| `claim-clean` | `tools/docs/render_demo.py`: `boot_claim` always claims `clean`. | capture-shell --demo failed: ... demo 1920x1080: "the demo boot claim is not the GPU owner's domain at its configured level" | Exit 0, OK. |
| `fixture-three-running` | `tests/fixtures/documentation-demo.json`: `service-db` is running. | the demo fixture is refused: exactly two Machines must run | Exit 0, OK. |

Twenty-four breaks exited 1 with the diagnostic listed, and every restored
copy was byte-identical and exited 0. `switch-not-checked` stayed green on
purpose: the check right after the switch and the check before every
capture overlap, and with the first removed the second stops the walk on
the same fault, with the same "not slot 9" diagnostic and no `grim` call.
`trailing-slash` is red through the resolved-path check that follows the
symlink test, which names the redirection instead of the symlink.
`busy-unchecked` removes the only step that brings the form down before
Machines, so the form-closure check fires first; the in-flight `busy`
answer itself is pinned by `in-flight-hidden`.

The first run of `inside-repo` left an empty directory under the
repository, which turned the next two runs red for the wrong reason. The
refusal checks now name a child of a test-owned scratch directory that the
contract creates and removes itself, so a directory that already exists in
the worktree is never touched.

The fake session behind the live walk answers from the real route table.
The real Quickshell IPC dispatcher, a real slot switch and real `grim`
output are the operator's run on the Nitro. These observations are
software verification only.

## QML names Qt 6.10 reserves

The check is `python tests/host_quickshell_qml_identifier_contract.py`.
QML filenames below are under
`roles/host_desktop_common/files/quickshell/hyperlab/`. Before each break,
save the named file to a separate copy; make only the named change, run the
check, copy the saved bytes back, compare them and rerun the check.

| Mutation | File and break | Observed red diagnostic | Restored |
| --- | --- | --- | --- |
| `transient-local` | `ShellIpc.qml`: `current()` names its route list `transient` again. | ShellIpc.qml:314 uses `transient`, which Qt 6.10 reserves, as a name | Exit 0, OK. |
| `long-tick` | `SealAmbient.qml`: the major tick flag is `long` again. | SealAmbient.qml:166 uses `long`, which Qt 6.10 reserves, as a name | Exit 0, OK. |
| `signal-parameter-name` | `WorkspaceStrip.qml`: `signal workspaceRequested(int final)`. | WorkspaceStrip.qml:34 uses `final`, which Qt 6.10 reserves, as a name | Exit 0, OK. |
| `property-name-final` | `WorkspaceStrip.qml`: a root `property bool final: false`. | WorkspaceStrip.qml:35 uses `final`, which Qt 6.10 reserves, as a name | Exit 0, OK. |
| `signal-types-dropped` | `tests/host_quickshell_qml_identifier_contract.py`: `type_positions()` scans no signal declaration. | hyperlab-workspace/DeskCard.qml:23 uses `int`, which Qt 6.10 reserves, as a name | Exit 0, OK. |

Every break exited 1 with the diagnostic listed, and every restored copy
was byte-identical and exited 0. `signal-types-dropped` is the control for
the accepted type positions: without it the tree's own `int` signal
parameters are refused, so the allowance is in use and no wider than the
types the shell declares. The contract reads source text only; whether
Qt 6.10.2 parses the shell is checked by CI, which runs that Qt.

## QML names Qt 6.10 reserves in scenes held as text

The check is `python tests/host_quickshell_qml_identifier_contract.py`. Run on
2026-12-25, each break in its own temporary copy of the tree's Python and QML
files. "Scenes" is `tests/host_quickshell_clipboard_contract.py`, and "check" is
the contract itself.

| Mutation | File and break | Observed red diagnostic |
| --- | --- | --- |
| `scene-long` | Scenes: the longest name is `const long` again. | `long` is a name in `const long =  .repeat(63);` |
| `scene-arrow-parameter` | Scenes: `nodes(osd, short => short.text === longest)`. | `short` is a name in that line |
| `scene-destructured` | Scenes: `for (const [presses, name, native] of`. | `native` is a name in that line |
| `scene-function-parameter` | Scenes: `function key(byte)`. | `byte` is a name in that line |
| `scene-property` | Scenes: the `Window` given to `Qt.createQmlObject` gains `property int long: 0`. | `long` is a name in that line |
| `scene-in-a-sum` | Scenes: the same property in the second part of a literal the script joins with `+`. | `long` is a name in `; property int long: 0 }` |
| `python-sum` | Scenes: a Python sum closes a script literal in one part and names `long` in the next. | `long` is a name in the joined line |
| `member-refused` | Check: a member is no longer legal. | `tests/documentation_capture_contract.py`: `transient` is a name in `&& state.transient ===` |
| `returns-nothing` | Check: `embedded_misuses()` returns an empty list. | All 22 bad samples: `is no longer refused` |
| `call-removed` | Check: `embedded_misuses()` is never called. | All 22 bad samples |
| `const-not-seen` | Check: `BINDS_A_NAME` loses its `const`, `let` and `var` line. | 10 samples, `'a' + build('const long = 1;')` first |
| `function-not-seen` | Check: it loses its `function` line. | `function key(long) { }` and the one with a return type |
| `arrow-not-seen` | Check: it loses its `=>` line. | `rows.map((a, long) => 1)` and `rows.map(long => 1)` |
| `catch-not-seen` | Check: it loses its `catch` line. | `try { } catch (long) { }` |
| `property-not-seen` | Check: it loses its `property` line. | 4 samples, the `Qt.createQmlObject` one first |
| `signal-not-seen` | Check: it loses its `signal` line. | `signal long` and `signal moved(int long)` |
| `id-not-seen` | Check: it loses its `id` line. | `Item { id: long }` |
| `literals-not-read` | Check: the literals of the script are not read. | The two `Qt.createQmlObject` samples |
| `literals-not-unescaped` | Check: they are read with their backslashes. | The sample with `objectName: \"a\"` |
| `sums-not-joined` | Check: the parts of a Python sum are read one by one. | `'const a = "' + name + '"; const long = 1;'` |
| `f-strings-not-joined` | Check: the same for an f-string. | `f'const a = "{name}"; const long = 1;'` |
| `unknown-parts-not-read` | Check: a call inside a sum is not searched for texts. | `'a' + build('const long = 1;')` |
| `spread-is-a-member` | Check: `...` counts as the dot of a member. | `const all = [...long];` |
| `types-refused` | Check: a type position is no longer legal. | `tests/acceptance_scripts_contract.py`: `int` is a name in a `property int` line |
| `anything-binds` | Check: every text counts as QML or script. | `bootstrap/iso/live-installer/embed-payload.py`: `package` is a name in a sentence |
| `strings-not-stripped` | Check: strings and comments are not removed. | `tests/bar_core_focus_contract.py`: `long` is a name in `indexOf("long-")` |

Every break exited 1, and the unbroken copy exited 0. Those from
`returns-nothing` to `spread-is-a-member` were made on a tree with no misuse:
only the samples in the contract see them. Before the samples were added, a
check that no longer read Python files was green even with `scene-long` made.
`scene-property` and `scene-in-a-sum` were also green at first, and the check
then learned to look inside the script's literals.

## The network inventory is on by default

The checks are `python tests/host_desktop_common_contract.py`,
`python tests/sfere_view_contract.py` and
`python tests/machine_showcase_contract.py`. The first runs the role's
own flag assertions and feature-document copy in a disposable local play:
once per value with extra-vars, and once with no extra-vars beside a copy
of `group_vars/all/host-desktop.yml`, so the shipped defaults are
rendered the way a play without overrides resolves them. It then parses the
section "Declared networks (on by default)" of `docs/hyperlab-shell.md`:
its JSON fence must equal that render, and its `ansible-playbook` commands
must turn the view off once and restore it with no override. The two QML
contracts feed the rendered shipped document to the real shell state before
opening Sfere and Machines. Each file was copied to a separate backup before
the break, restored from it, compared byte for byte and the check rerun.

| Mutation | File and break | Check | Observed red diagnostic | Restored |
| --- | --- | --- | --- | --- |
| N1 | `group_vars/all/host-desktop.yml`: the default back to `false`. | all three | `Networks feature must default to boolean true`; Sfere `no-machines checks` and Machines `showcase 1920x1080`: `the shipped feature document does not show the declared networks alone` | Exit 0, OK. |
| N2 | `roles/host_desktop_common/tasks/main.yml`: the Networks boolean assertion removed. | `host_desktop_common_contract.py` | `Networks flag needs one boolean validation` | Exit 0, OK. |
| N3 | Same file: the copy writes a literal `true` for Networks instead of the validated variable. | `host_desktop_common_contract.py` | `Networks generated document differs: {'networks_view_enabled': True, 'nitro_view_enabled': False}` (the `false` case) | Exit 0, OK. |
| N4 | `docs/hyperlab-shell.md`: the JSON example keeps `"networks_view_enabled": false`. | `host_desktop_common_contract.py` | `docs/hyperlab-shell.md shows a feature document other than the shipped one: [{'networks_view_enabled': False, 'nitro_view_enabled': False}]` | Exit 0, OK. |
| N5 | Same file: the command passes `true` instead of turning the view off. | `host_desktop_common_contract.py` | `docs/hyperlab-shell.md must switch the shipped default off and restore it: [{'host_desktop_common_networks_view_enabled': True}, {}]` | Exit 0, OK. |
| N6 | Same file: the section keeps its old title `Declared networks (opt-in)`. | `host_desktop_common_contract.py` | `docs/hyperlab-shell.md needs one section '### Declared networks (on by default)'` | Exit 0, OK. |

Before the Sfere setup stopped at its first failure, N1 surfaced there only
as `no-machines checks never completed`: the failed check let the scenario
run on into an error. The setup now exits with the check's own code, so the
diagnostic names the missing networks. The shell's parsing of the feature
document is unchanged: an unreadable or malformed document still disables
both views (the runtime contract's all-off and malformed cases).

## Windows that reach a Machine take its network

A window nobody registered takes a Machine's network only from passive
host evidence: the real executable, the window's one terminal session and
a destination proven without running anything
([ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md),
amendment of 2026-11-30). Each break changes one file. Save a copy, apply
the break, run the listed check, restore the copy byte for byte and run it
again. "Runtime `provenance`" is that scenario of
`tests/host_quickshell_runtime_contract.py`.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `transport-by-name` | `surface_provenance.inspect_process()` recognises a transport by the `Name:` line of `/proc/PID/status` instead of `/proc/PID/exe`. | `python tests/surface_provenance_contract.py` | `a fake ssh gained a trusted identity or presentation: {... 'trust': 'dev', ...}` |
| `most-trusted-network` | `least_trusted()` sorts by `TRUST_IDENTITIES.index()` ascending, so a mixed window reads its most trusted Machine. | `python tests/surface_provenance_contract.py` | `dev and lab in one window did not read lab (lab-01, ssh): {... 'trust': 'dev', ...}` |
| `unmatched-is-host` | `resolve()` answers host-native HOST for a `destination-unmatched` refusal. | `python tests/surface_provenance_contract.py` | `an unmatched destination gained a trusted identity or presentation: {... 'trust': 'host', ...}` |
| `session-without-terminal` | `detect_transport()` counts a session leader without a controlling terminal as a terminal session of the window. | `python tests/surface_provenance_contract.py` | `a shell without a controlling terminal: refusal 'shared-process', not None` |
| `stale-inventory-address` | `ssh_destination()` stops comparing the neighbour entry's MAC with the Machine's derived MAC. | `python tests/surface_provenance_contract.py` | `another NIC on the address gained a trusted identity or presentation: {... 'trust': 'dev', ...}` |
| `multiplexer-ignored` | `detect_transport()` drops its `multiplexer-client` refusal. | `python tests/surface_provenance_contract.py` | `a tmux client gained a trusted identity or presentation: {... 'trust': 'dev', ...}` |
| `uninspectable-skipped` | `inspect_process()` skips a descendant whose executable it cannot read instead of refusing the window. | `python tests/surface_provenance_contract.py` | `an unreadable sudo gained a trusted identity or presentation: {... 'trust': 'dev', ...}` |
| `shell-refresh-dropped` | `ShellState.provenanceRefreshMs` loses its `detected-guest` period. | runtime `provenance` | `provenance: "a detected window is not re-asked every 2 s"` |
| `shell-refresh-clears-answer` | `ShellState.refreshProvenance()` replaces the shown answer with a resolving one before sending. | runtime `provenance` | `provenance: "a refresh dropped the shown answer before the fresh one"` |
| `shell-detected-takes-managed-reason` | The `detected-guest` entry of `validProvenance()` expects `managed-surface-resolved`. | runtime `provenance` | `provenance: "a detected SSH window did not present its Machine's network"` |
| `shell-refresh-timer-removed` | The `provenanceRefresh` Timer loses `onTriggered: state.refreshProvenance()`. | `python tests/surface_provenance_live_binding_contract.py` | `ShellState no longer re-asks about the focused surface on a bounded period` |
| `accent-no-refresh` | `focus_accent.Actuator.apply()` never re-resolves the unchanged focused surface. | `python tests/focus_provenance_accent_contract.py` | `the unchanged window was not re-resolved after 2 s` |

Every break exited 1 with the diagnostic listed. Each restored copy was
byte-identical to the original, and every listed check exited 0 after the
restoration.

### Live connections, foreground terminals and policy inputs

The second set binds a window to what it shows now, not to what it was
asked to reach. Same procedure as above; every break below is in
`tools/surface_provenance.py` unless named, and its check is
`python tests/surface_provenance_contract.py` unless named. "Latency" is
`python tests/fixtures/surface_exit_latency.py /usr/bin/qmlscene6`, which
the Quickshell runtime contract runs.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `waiting-viewer-by-argv` | `viewer_destination()` falls back to the domain virt-viewer was asked for when it has no display connection. | `viewer before attachment gained an identity: {... 'trust': 'services', ...}` |
| `accepted-by-anyone` | `display_domain()` drops the check that the accepted end of a loopback display belongs to that domain's QEMU user. | `virt-viewer on a port another user accepted gained an identity` |
| `record-name-unchecked` | `running_domain()` stops requiring `-name guest=<name>` from the process a domain record names. | `a record naming the QEMU of another domain gained an identity: {... 'trust': 'services', ...}` |
| `looking-glass-spice-ignored` | `viewer_destination()` ignores a Looking Glass client's SPICE connection to another domain than the device holder. | `SPICE on one Machine, the device on another gained an identity` |
| `first-device-holder` | Looking Glass accepts any non-empty list of device holders. | `two domains started with the device gained an identity: {... 'trust': 'dev', ...}` |
| `console-by-argv` | `detect_transport()` names the domain at the end of a `virsh console` command line. | `opaque libvirt stream gained a trusted identity or presentation` |
| `background-job-attributed` | A terminal transport no longer has to be in the terminal's foreground process group. | `background process group gained a trusted identity or presentation` |
| `redirected-streams` | A terminal transport no longer needs its standard streams on the terminal. | `redirected ssh gained a trusted identity or presentation` |
| `second-master-ignored` | The terminal's master check accepts the session's index among several masters. | `window 0x64 of a two-surface foot gained a trusted identity or presentation` |
| `any-process-is-terminal` | `detect_transport()` drops the reviewed terminal executable check. | `a non-terminal holding one session gained a trusted identity or presentation` |
| `window-process-skipped` | The subtree inspection skips the window process itself. | `viewer before attachment: refusal None, not 'display-connection-unproven'` |
| `duplicate-key-accepted` | `PolicyLoader` lets a repeated YAML key overwrite the earlier one. | `conflicting network_profile keys: refusal 'peer-outside-network', not 'machine-table-unavailable'` |
| `policy-follows-links` | `policy_bytes()` follows a link when it opens and re-checks the file. | `redirected network policy gained a trusted identity or presentation` |
| `inventory-replacement` | `policy_bytes()` drops its after-read identity and change-time check. | `replaced inventory gained a trusted identity or presentation` |
| `refresh-timer-silent` | `ShellState.qml`: the `provenanceRefresh` Timer's trigger does nothing. Check: latency. | `Command '['/usr/bin/qmlscene6', ...]' returned non-zero exit status 2` (the bar kept the identity past the scene's 5 s limit) |
| `accent-refresh-dropped` | `tools/focus_accent.py`: `Actuator.apply()` never re-resolves the unchanged focused surface. Check: latency. | `AssertionError` (no accent clear within 3 s of the exit) |

Every break exited 1 and every restored copy was byte-identical and exited
0. `record-name-unchecked` first stayed green: its fixture pointed the
record at a QEMU on another endpoint, which the endpoint check refused on
its own; the fixture now points it at a QEMU started for another domain on
the same port. `duplicate-key-accepted` turns red through the network
check rather than through a granted identity: the last key read is
`clean`, and the session's peer lies outside the clean subnet.
`window-process-skipped` turns red on the first fixture whose window
process is a viewer: skipping it hides that the window is a transport.

### Protected domain records and connected server processes

Each break is in `tools/surface_provenance.py`; run
`python tests/surface_provenance_contract.py`. Copies were restored byte
for byte after each break. Every mutation exited 1 and each restored run
exited 0.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `server-inode-ignored` | Accept an endpoint without finding its accepted socket inode in the domain process's fd table. | `same-UID replacement TCP server gained an identity` |
| `unix-server-inode-ignored` | Bypass that inode check only for Unix peers. | `same-path replacement Unix server gained an identity` |
| `record-directories-unchecked` | Read domain records without requiring protected directory descriptors throughout their path. | `renamed record with rewritten argv gained an identity` |
| `record-directory-owner-unchecked` | Check directory write bits but omit owner checks. | `QEMU-owned record directory gained an identity` |
| `writable-directory-accepted` | Accept a group- or other-writable directory on a record's path even when it is not sticky. | `renamed record with rewritten argv gained an identity` |
| `background-query-veto` | Disable exclusion of a same-session background query with all streams redirected. | `foreground SSH beside a redirected background query did not read services` |

After these checks were added, `record-name-unchecked` (previous table)
stayed green once more: the decoy QEMU named by the record did not hold
the viewer's accepted socket, so the socket check refused it alone. The
decoy now holds that socket as well, and the break turns red again with
`a record naming the QEMU of another domain gained an identity`. The
fixtures keep their records below the sticky `/tmp`, in a private
directory, which is the case `writable-directory-accepted` leaves apart
from a plainly writable ancestor.

### X11 surfaces and windows the detector cannot account for

An XWayland window's PID is the one its X11 client declares, so an X11
surface takes neither a registered nor a detected identity, and detection
refuses whatever it cannot follow instead of answering "no transport"
([ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md),
amendment of 2026-12-01). Same procedure as above: save a copy, apply the
break, run the check, restore the copy byte for byte, run it again.
"Resolver" is `tools/surface_provenance.py`, "adapter"
`roles/host_desktop_common/files/privatestack-compositor-adapter.sh`;
"Contract" is `python tests/surface_provenance_contract.py`, "Binding"
`python tests/surface_provenance_runtime_binding_contract.py`, "Bar"
`python tests/bar_core_focus_contract.py` and "Accent"
`python tests/focus_provenance_accent_contract.py`.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `x11-flag-ignored` | Resolver: `resolve()` never takes its X11 branch. | Contract | `an X11 window naming a registered PID gained an identity: {... 'trust': 'dev', ...}` |
| `resolver-missing-is-wayland` | Resolver: `validate_surface()` takes a surface without the flag as Wayland. | Contract | `a registered PID without the flag gained an identity: {... 'trust': 'dev', ...}` |
| `cannot-tell-collapsed` | Resolver: a session member outside the window's tree returns `[]` instead of refusing. | Contract | `a session member reparented out of the window: refusal None, not 'session-outside-window'` |
| `vanished-window-is-empty` | Resolver: a window PID missing from the process table returns `[]`. | Contract | `a vanished window process: refusal None, not 'window-process-gone'` |
| `relay-ignored` | Resolver: `detect_transport()` drops its `relayed-session` refusal. | Contract | `a mosh-client session: refusal None, not 'relayed-session'` |
| `zellij-unlisted` | Resolver: `/usr/bin/zellij` leaves the table of recognised executables. | Contract | `the detector does not know every blind spot: {...}` |
| `single-peer-loosened` | Resolver: an ssh client is refused only with no established peer, not with more than one. | Contract | `an ssh with a second established connection gained a trusted identity or presentation: {... 'trust': 'dev', ...}` |
| `adapter-hyprland-missing-is-wayland` | Adapter: only Hyprland's `"xwayland": true` sets the flag. | Binding | `Hyprland PID-bearing snapshot changed` |
| `adapter-sway-shell-ignored` | Adapter: only Sway's `"shell": "xwayland"` sets the flag. | Binding | `Sway PID-bearing snapshot changed` |
| `shell-missing-is-wayland` | `ShellState.applyFocusPayload()` keeps the flag only when it is `true`. | Bar | `sway: "the X11 flag " + flag + " did not reach the resolver as " + expected` |
| `shell-flag-not-forwarded` | `ShellState.provenanceRequestSurface()` drops the flag. | Bar | `sway: "the resolver was asked about something other than the focused process"` |
| `shell-flag-unvalidated` | `ShellState.applyFocusPayload()` accepts a non-boolean flag. | Bar | `sway: "a snapshot with a non-boolean X11 flag was accepted"` |
| `accent-missing-is-wayland` | `tools/focus_accent.py`: `resolve_focus()` forwards the flag only when it is `true`. | Accent | `focus {'pid': 7} reached the resolver as [{... 'xwayland': False}]` |

Every break exited 1 with the diagnostic listed; each restored copy was
byte-identical and its check exited 0. `zellij-unlisted` turns red on the
check of the product's own table: the process fixtures replace that table
with their own, so the `zellij` client fixture proves the refusal, and the
table check proves the real path is listed.

## CI downloads retry any failed answer

`problems/ci-download-gave-up-on-an-unlisted-status.md`.
`python tests/ci_download_retry_contract.py` is the red check below. Run
`python tests/contract_mutations.py CiDownloadRetryMutationTests` to replay
every break on a temporary copy of `.github/workflows/ci.yml`; each test
requires the diagnostic listed, and the unmodified workflow must be green.
For a manual replay, copy the workflow first, apply the break, run the
check, restore the copy byte for byte and run it again.

| Mutation (test method) | Break | Observed red diagnostic |
| --- | --- | --- |
| `test_fonts_without_retry_all_errors` | Drop `--retry-all-errors` from the Nerd Fonts download (the workflow at `d90f679`). | `curl lacks --retry-all-errors` |
| `test_quickshell_without_retries` | `--retry 0` on the Quickshell download. | `curl --retry must be at least 1, not '0'` |
| `test_download_without_fail` | Drop `--fail`. | `curl lacks --fail` |
| `test_download_without_location_keeps_the_redirect_body` | Drop `--location`: the form is accepted, the behaviour is not. | `curl exited 0 without exactly the served bytes` |
| `test_unmodelled_curl_option` | Add `--insecure`. | `curl option '--insecure' is not one this contract models` |
| `test_unpinned_download` | Delete the Quickshell `sha256sum --check` line. | `the download is not followed by a SHA-256 check of its output` |
| `test_pin_of_another_file` | The Nerd Fonts pin names `quickshell.tar.gz`. | `the download is not followed by a SHA-256 check of its output` |
| `test_redirected_download` | Append `2>/dev/null` to a download. | `a curl line must hold no shell operator, pipe or redirection` |
| `test_wrapped_curl` | Start a download with `command curl`. | `curl must be the first and only command on its line` |
| `test_wget_download` | Add a `wget` line. | `wget is not a modelled download; use the curl form` |
| `test_workflow_without_downloads` | A workflow with no curl command. | `holds no curl download in the modelled form; nothing was checked` |
| `test_download_step_without_errexit` | `shell: bash {0}` on the toolchain step: a failed SHA-256 check would no longer stop it. | `downloads under shell 'bash {0}'; a failed SHA-256 check must stop the step` |
| `test_download_step_continues_on_error` | `continue-on-error: true` on the toolchain step. | `('Install the fixed toolchain') sets 'continue-on-error'` |
| `test_download_job_continues_on_error` | `continue-on-error: true` on the `validate` job. | `job 'validate' sets 'continue-on-error'` |
| `test_download_job_default_shell` | Job `defaults` with `run.shell: bash {0}`. | `job 'validate' sets 'defaults'` |
| `test_download_step_turns_errexit_off` | `set +e` at the top of the toolchain step. | `` `set +...` in a download step could turn errexit off `` |
| `test_download_step_turns_errexit_off_after_operator` | `true && set +e` at the top of the toolchain step. | `` `set +...` in a download step could turn errexit off `` |
| `test_download_step_turns_errexit_off_through_builtin` | `builtin set +o errexit` at the top of the toolchain step. | `` `set +...` in a download step could turn errexit off `` |
| `test_download_step_defines_a_function` | `fetch() { true; }` and `fetch \|\| true` in the toolchain step. | `a download step defines a shell function, whose failures a caller could ignore` |
| `test_download_step_defines_a_function_by_keyword` | `function fetch { true; }` in the toolchain step. | `a download step defines a shell function, whose failures a caller could ignore` |
| `test_download_step_group_ignores_errexit` | `{` before the Nerd Fonts download, `} \|\| true` after `fc-cache --force`. | `'{' in a download step could run a failed check with errexit ignored` |
| `test_download_step_subshell_ignores_errexit` | `(` before the Nerd Fonts download, `) \|\| true` after `fc-cache --force`. | `'(' in a download step could run a failed check with errexit ignored` |
| `test_download_step_check_in_condition` | `if` before the Quickshell download, `then :; fi` after its pin. | `'if' in a download step could run a failed check with errexit ignored` |
| `test_download_step_check_in_loop_list` | `for attempt in 1; do` before the Quickshell download, `done && true` after its pin. | `'for' in a download step could run a failed check with errexit ignored` |
| `test_download_step_check_in_command_substitution` | `fetched=$(` before the Quickshell download, `)` after its pin. | `'(' in a download step could run a failed check with errexit ignored` |
| `test_download_step_check_in_backticks` | `` fetched=` `` before the Quickshell download, a backtick after its pin. | ``'fetched=`' in a download step could run a failed check with errexit ignored`` |
| `test_download_step_negates_a_command` | `! fc-cache --force`. | `'!' in a download step could run a failed check with errexit ignored` |
| `test_download_step_or_list` | `fc-cache --force \|\| true`. | `'\|\|' in a download step could run a failed check with errexit ignored` |
| `test_download_step_sets_bash_env` | `env: {BASH_ENV: ...}` on the toolchain step. | `('Install the fixed toolchain') sets env 'BASH_ENV'` |
| `test_download_job_sets_shellopts` | `env: {SHELLOPTS: braceexpand}` on the `validate` job. | `job 'validate' sets env 'SHELLOPTS'` |
| `test_download_workflow_sets_env` | `env: {ENV: ...}` on the workflow. | `the workflow sets env 'ENV'` |
| `test_download_step_env_expression` | `env: ${{ fromJSON('{}') }}` on the toolchain step. | `('Install the fixed toolchain') sets an env that is not a mapping` |
| `test_duplicate_yaml_key` | Repeat `id: toolchain`. | `duplicate YAML key` |
| `test_redirected_workflow` | Replace the workflow with a symlink. | `must be a regular, unredirected file` |

Every break turned the contract red with the diagnostic listed. The manual
replay of the first row on the real workflow exited 1, and the restored copy
was byte-identical and exited 0. Run with the arguments of `d90f679` against
the local server, both downloads printed
`curl: (22) The requested URL returned error: 618` and exited 22, the
runner's line.

The five errexit rows came later: each of them passed the
first version of the contract (`mutation unexpectedly passed`) and is red
with the diagnostic listed on the current one. The two `set` rows after an
operator or `builtin` and the two function rows came after that, and passed
the contract that only read `set` at the start of a line; they are red on
the current one. A manual replay of `true && set +e` on the real workflow
exited 1, and the restored copy was byte-identical and exited 0.

The twelve rows from the group to the `env` expression came last: each of
them passed the contract that refused only `set +...` and functions
(`mutation unexpectedly passed`), and is red with the diagnostic listed on
the current one. A manual replay of the group with `} || true` on the real
workflow exited 1, and the restored copy was byte-identical and exited 0.

## Shell launches run in their own scopes

`tests/shell_launch_scope_contract.py` loads the real application and
Machine bridges with inert transport, runs the real output redirects in
child processes, the real refresh busy rule on a fixture control-group
tree and the real `MachineActions.qml` offscreen with inert processes. See
[ADR 0075](../docs/adr/0075-shell-launches-in-their-own-scopes.md) and
[the problem note](../problems/shell-connections-held-host-applies.md).

Replay one at a time from a saved copy of the named file, run the contract,
restore the copy byte-for-byte and run it again.

| Mutation | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- |
| `scope-dropped` | Remove `--scope` from `SCOPE_FORM` in `privatestack-shell-actions.py`. | `not the reviewed systemd-run scope form: [...]` | Exit 0, contract OK. |
| `expansion-on` | Remove `--expand-environment=no` from `SCOPE_FORM` in `privatestack-machine-actions.py`. | `not the reviewed systemd-run scope form: [...]` | Exit 0, contract OK. |
| `unit-not-canonical` | `parse_connection_unit` drops its one-spelling check. | `a foreign unit name was read: 'hyperlab-conn-_73id-ssh-0123abcd.scope'` | Exit 0, contract OK. |
| `underscore-plain` | `UNIT_PLAIN` also keeps `_` unencoded. | `console 'a_b': the unit name does not give back the Machine and verb` | Exit 0, contract OK. |
| `unit-after-accept` | A connection client missing from `PATH` is accepted and passed on as named. | `console: a missing client was accepted before it could start` | Exit 0, contract OK. |
| `listing-keeps-closing` | `connections()` keeps units that are not loaded and active. | `the listing lost a Machine or kept a closing connection` | Exit 0, contract OK. |
| `listing-skips-foreign` | `connections()` skips a unit name it did not write instead of refusing. | `a foreign unit was accepted` | Exit 0, contract OK. |
| `ssh-stderr-to-pipe` | `_send_output_to` in `commands/open.py` leaves standard error on the caller's pipe. | `ssh: the client stopped when the process holding its pipes died after the redirect (5 -> 6)` | Exit 0, contract OK. |
| `app-log-follows-link` | The application log is opened without `O_NOFOLLOW`. | `a redirected application log was followed` | Exit 0, contract OK. |
| `adopt-own-unit` | `applyConnections` in `MachineActions.qml` adopts every listed unit. | `the shell's own unit was adopted as an earlier shell's` | Exit 0, contract OK. |
| `closure-unreported` | An adopted connection that leaves the listing is not settled. | `an adopted connection's closure was not reported once` | Exit 0, contract OK. |
| `refused-listing-clears` | A malformed listing empties the adopted connections. | `a refused listing changed what the shell knows` | Exit 0, contract OK. |
| `limit-ignores-adopted` | The connection limit counts only this shell's runners. | `the connection limit ignores adopted connections` | Exit 0, contract OK. |
| `probe-ignores-scope` | `probe` offers `app-launch` from `gio` alone, without a trusted `systemd-run`. | `app-launch was offered without a trusted systemd-run` | Exit 0, contract OK. |
| `refresh-reads-user-manager` | `control_group_members` in `refresh.py` reads two levels above the shell's group. | `a connection in its own scope blocks the refresh` | Exit 0, contract OK. |
| `poll-never-runs` | The listing `Timer` in `MachineActions.qml` is `running: false`. | `the listing poll does not ask the bridge for connections` | Exit 0, contract OK. |
| `poll-stops-after-first` | The listing `Timer` runs only until the first answer (`running: !machineActions.connectionsKnown`). | `the shell does not keep listing while it holds an earlier shell's connection` | Exit 0, contract OK. |
| `poll-never-stops` | The listing `Timer` is `running: true`. | `the shell keeps listing with no earlier shell's connection` | Exit 0, contract OK. |
| `inner-target-unchecked` | `main()` in `privatestack-shell-actions.py` no longer adds the command after `--` to the targets it checks before the exec. | `an untrusted /usr/bin/gio was not refused before the exec: 0 ...` | Exit 0, contract OK. |
| `machine-run-unchecked` | `main()` in `privatestack-machine-actions.py` drops the `trusted_executable(SYSTEMD_RUN)` check. | `console: an untrusted systemd-run was accepted: [...]` | Exit 0, contract OK. |
| `redirect-after-exec` | `_redirect_connection_output` in `OpenCommand.run` moves after `os.execv`. | `console and SSH output is not sent to a private log between provenance and the exec: [966, 974, 978, 976]` | Exit 0, contract OK. |
| `redirect-after-exec-commented` | The same, with a comment naming `_redirect_connection_output(` left before the exec. | the same diagnostic: the order is read from the syntax tree, not the text | Exit 0, contract OK. |
| `machine-run-owner-ignored` | `trusted_executable` in `privatestack-machine-actions.py` drops `metadata.st_uid == 0`. | `a systemd-run not owned by root was trusted` | Exit 0, contract OK. |
| `machine-run-follows-link` | `trusted_executable` drops its `is_symlink()` refusal. | `a linked systemd-run was trusted` | Exit 0, contract OK. |
| `machine-run-mode-ignored` | `trusted_executable` drops `metadata.st_mode & 0o022 == 0`. | `a systemd-run writable by group or others (775) was trusted` | Exit 0, contract OK. |
| `user-map-never` | `user_zero_mapped` in the contract itself always answers `False`, which would leave the real `/bin/sh` out everywhere. | `the user map '         0          0 4294967295\n' was misread` | Exit 0, contract OK. |
| `user-map-first-row` | `user_zero_mapped` reads only the first row. | `the user map '1000 1000 1\n0 100000 1000\n' was misread` | Exit 0, contract OK. |
| `listing-verb-unbound` | `unitRecords` in `MachineActions.qml` no longer compares the listed verb with the unit's. | `a malformed listing was accepted` | Exit 0, contract OK. |
| `listing-machine-unbound` | `unitRecords` accepts any Machine for a matching unit. | `a malformed listing was accepted` | Exit 0, contract OK. |
| `unit-machine-raw` | `unitMachine` in `MachineActions.qml` returns the Machine name unencoded. | `a unit the bridge wrote was not adopted with its Machine and verb` | Exit 0, contract OK. |
| `accept-twice` | The connection runner emits `accepted` even when `claimUnit` took the unit back from the adopted connections. | `the shell's own connection was recorded as accepted twice` | Exit 0, contract OK. |
| `claim-keeps-adopted` | `claimUnit` leaves the runner's unit among the adopted connections. | `the shell's own connection was recorded as accepted twice` | Exit 0, contract OK. |
| `broken-pipe-uncaught` | `_send_output_to` in `commands/open.py` no longer catches `BrokenPipeError` on the notice naming the log. | `ssh: the client stopped when the process holding its pipes died before the redirect (0 -> 0)` | Exit 0, contract OK. |

Each break turned the contract red with the diagnostic shown; restoring the
saved file byte-for-byte made it pass again. The first replay of
`refresh-reads-user-manager` failed on a missing `cgroup.procs` in a parent
group, and an early run read a half-written heartbeat; the fixture now gives
every group its member list and the stand-in client replaces its count
whole, and the replay above is the corrected one.

The three `trusted_executable` rows were replayed on 2026-12-25, when the
fixture began to name the owner of each file. Before, `machine-run-mode-ignored`
was red only as root, and the contract stopped at `no root-owned executable for
the fixture` where user 0 is not mapped. These three and the two `user-map`
rows are red with the diagnostics above as the user, in
`unshare --user --map-current-user`, with `TMPDIR` on a directory of mode 755
under the home, and as user 0 of `unshare --user --map-root-user`. In that last
namespace the unbroken contract is red too, on purpose: user 0 is mapped and
the real `/bin/sh` is not its own (`the system's own shell is not root's`).

## A Machine finished by hand: one Verify, asserted steps, close access next

`check_asserted_reader`, `check_existing` (with `--asserted-earlier-steps`
and the access-open cases), `check_close_access` and `check_card` in
`tests/host_machine_provision_contract.py` hold the receipt reader, the
verification, the close-access command and the card;
`tests/host_operation_lifecycle_contract.py`,
`tests/host_machine_actions_bridge_contract.py`,
`tests/host_operation_qml_contract.py` and the `machine-verification`
scenario of `tests/host_quickshell_runtime_contract.py` hold the runner,
the bridge, the tracker and the pane. See
[ADR 0073, amendment](../docs/adr/0073-existing-machine-verification.md) and
[the problem note](../problems/legacy-machine-provisioning-unknown.md).

Each break is one edit from a saved copy; the named check ran alone (for
the provisioner contract, only the named `check_*` function; for the pane,
only the `machine-verification` scenario); the copy was restored
byte-for-byte and compared. The whole contracts then passed again.

| Mutation | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- |
| `asserted-in-finished` | `receipt_problem` in `machine_provision.py` accepts asserted steps in any state but an all-asserted one. | `a receipt with a finished run with asserted steps reads {'status': 'finished', ... 'text': 'Provisioned'` | Restored, OK. |
| `asserted-anywhere` | `receipt_problem` accepts an asserted step after an observed one. | `a receipt with an asserted step after an observed one reads {'status': 'unknown', 'receipt': 'stale', ...` (still refused, as stale rather than unreadable) | Restored, OK. |
| `assert-on-failure` | `check_existing_provisioning` records the asserted steps whether or not a check failed. | `sudo: an assertion was recorded without a passing verification` | Restored, OK. |
| `assert-without-flag` | `_verify_existing` in `commands/machine.py` always asserts. | `a corrected Machine could not complete verification: {... 'text': 'Verified · set up by hand'` | Restored, OK. |
| `open-access-unnamed` | `provisioning_status` never names close-access next. | `sudo: wrong next action after the failed check` | Restored, OK. |
| `any-agent-failure-is-open` | The agent check reads every agent that is not closed as open. | `agent-extra: wrong next action after the failed check` | Restored, OK. |
| `nopassword-is-open` | The sudo check reads passwordless sudo as open whatever the account's password status. | `sudo-nopassword: wrong next action after the failed check` | Restored, OK. |
| `close-access-unguarded` | `_close_access` drops the requirement that the reading names close-access next. | `close-access ran with no receipt` | Restored, OK. |
| `close-access-become` | `_close_access` adds `-K` to the reviewed step. | `close-access did not run exactly the reviewed step` | Restored, OK. |
| `tile-hand-as-plain` | `MachineTile.qml` shows nothing for an asserted verification. | `provisioning card: "an asserted verification is not shown as set up by hand"` | Restored, OK. |
| `tile-missing-unknown` | `MachineTile.qml` drops the `Not verified yet` line. | `provisioning card: "a Machine without a receipt does not read Not verified yet"` | Restored, OK. |
| `pane-close-access-always` | `MachineContextPane.qml` shows Close access whenever Verify is offered. | `machine-verification: "close-access was offered before a verification found access open"` | Restored, OK. |
| `close-access-unconfirmed` | The pane has no confirmation words for close-access. | `machine-verification: "close-access ran without its own confirmation"` | Restored, OK. |
| `unverified-refuses-glass` | The Connect rows are disabled on an unverified Machine. | `machine-verification: "Start or Looking Glass on an unverified Machine has no note, or is refused"` | Restored, OK. |
| `tracker-close-completed` | `OperationTracker.qml` settles a close-access success as completed. | `operation-lifecycle: "a close-access success claimed verified access or kept the Machine busy"` | Restored, OK. |
| `runner-verify-without-assertion` | `resolve` in `privatestack-operation.py` accepts any verify-existing argv that starts with the CLI and NAME. | `the runner accepted a verification command with extra argument` | Restored, OK. |
| `runner-close-any-argv` | `resolve` accepts any close-access argv that starts with the CLI. | `the runner accepted a close-access command with extra argument` | Restored, OK. |
| `bridge-close-not-destructive` | `privatestack-machine-actions.py` drops close-access from `DESTRUCTIVE_VERBS`. | `Close access is not confirmed first or not run as a durable operation` | Restored, OK. |
| `start-refused-unverified` | `MachineContextPane.qml` disables the Power rows on an unverified Machine. | `machine-verification: "Start on an unverified Machine that is shut off is refused or has no note"` | Restored, OK. |
| `confirmed-runs-force-stop` | `WorkspaceSurface.qml` runs Force stop for every confirmed Machine action. | `machine-verification: "a confirmed close-access did not run once on its own Machine"` | Restored, OK. |
| `close-access-silent` | `_close_access` drops the line that says what to do when the guest's sudo already asks for a password. | `a failed close-access gives no way on: 'dev-v: close-access failed (exit 2); nothing was recorded.` | Restored, OK. |

## The qemu hook records its ladder refusal

`roles/gpu_handoff/files/qemu` writes `/run/gpu-handoff/refused` when the
trust ladder refuses a start, and `hyperlabctl` reads it. See
[the problem note](../problems/watch-event-read-as-heartbeat.md) and
[the policy](../docs/gpu-handoff-policy.md). Each break is one edit of the
hook from a saved copy; the check is `bats --filter <test> tests/hook.bats`;
the copy is restored byte-for-byte and the same check run again. The
Python side is in `tools/hyperlabctl/MUTATIONS.md` (41-48).

| Mutation | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- |
| `hook-no-record` | The refusal branch never calls `record_refusal`. | `not ok 1 a refused start records its domain and the reason it printed, and keeps the rung` | Restored, OK. |
| `hook-no-chmod` | The record keeps `mktemp`'s mode 0600. | `not ok 1 a refused start records its domain and the reason it printed, and keeps the rung` | Restored, OK. |
| `hook-follow-symlink` | Drop the symlink and regular-file check on `refused`. | `not ok 1 a refusal is never written through a redirected record, and the start is still refused` | Restored, OK. |
| `hook-record-into-trust` | The record is renamed over `trust` instead of `refused`. | `not ok 1 a refused start records its domain and the reason it printed, and keeps the rung` | Restored, OK. |
| `hook-ignore-write-status` | `\|\| :` after the record write. | `not ok 1 a failed refusal write keeps the previous record whole and leaves no temporary file` | Restored, OK. |
| `hook-in-place-no-rename` | Write and chmod `refused` in place; no temporary file, no rename. | `not ok 1 a failed refusal write keeps the previous record whole and leaves no temporary file` | Restored, OK. |
| `hook-in-place-write-full` | Write `refused` in place, keep the rename of the empty temporary file. Whole `tests/hook.bats`. | `not ok 59 a refused start records ...`, `not ok 65 a failed refusal rename ...`, `not ok 66 a signal while the refusal is recorded ...` | Restored, OK. |

`hook-in-place-write-full` first ran only against the "failed refusal
write" test and stayed green: the rename of the empty temporary file had
already emptied the first record, so the byte copy taken before the failed
write was empty too. The whole file turns it red, and the honest in-place
break (`hook-in-place-no-rename`) is red on the atomicity test itself.

## The Machines band names the host

`roles/host_desktop_common/files/privatestack-telemetry.py` reports the
kernel's host name, `ShellState.qml` exposes it as `hostName` while
telemetry is current, and `NetworkBand.qml` starts the host line with it.
See [the problem note](../problems/machines-band-host-name-was-a-literal.md).
Save the file, apply one break, run the check, restore the saved copy
byte-for-byte and run the same check again. The bridge and field cases use
`python tests/host_quickshell_telemetry_contract.py` (the field case also
`python tests/host_quickshell_shared_shell_contract.py`); the shell cases
use `python tests/machine_showcase_contract.py`.

| Mutation | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- |
| `host-name-trimmed` | The bridge strips the kernel value instead of removing its one newline. | `host payload for b' hypervisor-01\n' named 'hypervisor-01', not None` | Restored, OK. |
| `host-name-any-label` | The bridge drops the RFC 1123 label check. | `host payload for b'(none)\n' named '(none)', not None` | Restored, OK. |
| `host-not-in-snapshot` | The snapshot omits `host`. | `snapshot must carry the host name after the other fields` | Restored, OK. |
| `host-field-undeclared` | `telemetry_fields` loses `host`. | `telemetry field contract changed`; `shared shell stage invariant changed: telemetry_fields` | Restored, OK. |
| `shell-any-host-name` | `parseHostName` accepts any string. | `"a name with a space was shown as the host's name"` | Restored, OK. |
| `shell-host-name-not-current` | `hostName` ignores `telemetryCurrent`. | `"malformed telemetry left the previous host name shown"` | Restored, OK. |
| `shell-host-name-kept` | A reading without `host` keeps the previous name. | `"a reading without a host kept or invented a name"` | Restored, OK. |
| `band-host-name-unknown` | The band prints "Host name unknown · " when no name is known. | `"a reading without a host kept or invented a name"` | Restored, OK. |

These observations are software verification only.

## Every window wears the colour of its network

Under Hyprland with the trust-model theme each open window's border keeps its
own answer's colour, and a halo shows the focus
([ADR 0077](../docs/adr/0077-every-window-wears-its-network.md)). Replayed on
2026-12-17, each break one exact string: save a copy, break, run the check,
copy the file back, compare byte for byte; both checks exited 0 on the
restored files. Delete `tools/__pycache__/focus_accent*` after each break.
Breaks are in `tools/focus_accent.py`, the `inactive-border`, `older-service`
and `windows-` ones in `privatestack-compositor-adapter.sh` and the
`focus-halo-` ones in `hyprland.lua.j2`. Accent is
`python tests/focus_provenance_accent_contract.py`; Adapter is
`python tests/host_compositor_adapter_behaviour_contract.py`.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `borders-focused-only` | `next_border()` looks only at the focused window. | Accent | `the DEV window did not own its border and the keyboard` |
| `borders-left-after-theme` | `wanted_border()` leaves painted windows alone under another theme. | Accent | `theme exit retained trust ownership` |
| `borders-not-restored-on-start` | A starting service does not call `restore()`. | Accent | `restart did not give every border back to the theme: {'0xa': '#5b8cff', '0xb': '#35e4dd', '0xc': '#f0f6fc'}` |
| `borders-not-restored-on-stop` | `shutdown()` does not call `restore()`. | Accent | `shutdown left a border painted` |
| `closed-window-keeps-receipt` | `forget_closed()` keeps every receipt. | Accent | `a closed window kept its receipt` |
| `unfocused-never-asked-again` | `due()` never asks again about a window without focus. | Accent | `moving focus to 0x10 wrote [... 'focus-accent-set', '0x40', '#f0f6fc' ...]` (its proof ran out) |
| `hidden-windows-polled` | `due()` ignores whether the window can be on screen. | Accent | `hidden windows were asked ['0x100', '0x101', '0x102', ...]` |
| `host-border-without-age` | `proven_host_window()` drops its `evidence_age` test. | Accent | `a Host answer with evidence one second old was not refused the keyboard: {...}`; the border and the keyboard share this test |
| `host-border-late-expiry` | `proof_seconds()` answers two seconds. | Accent | `the resolver process hangs: grey stayed 1.550 s` |
| `host-border-writes-uncounted` | `proof_seconds()` ignores how long the writes take. | Accent | `eight slow Host windows wear {...}`, three grey where four are kept |
| `host-proof-not-final` | A grey taken away comes back for the same proof when the others free time. | Accent | `the painter writes 0x101 without end` |
| `host-capacity-ignored` | `admit_hosts()` admits every Host window. | Accent | `eight slow Host windows wear {'0x100': '#f0f6fc', ... '0x107': '#8b949e'}` |
| `host-capacity-without-others` | `admit_hosts()` leaves out a question about another window. | Accent | the same, with three grey |
| `slow-proof-asked-late` | A slow proof is renewed at the usual 0.5 s or later. | Accent | `a Host window with a slow proof lost its grey` |
| `others-asked-any-time` | A question about another window never waits for a proof. | Accent | `eight slow Host windows wear {...}`, none grey |
| `hung-resolver-kept` | `ask()` waits for ever for an answer. | Accent | `a hung resolver process was kept` |
| `spoiled-scan-drops-host` | A scan spoiled by an unrelated process replaces a standing proof. | Accent | `one spoiled scan took a Host window's border away` |
| `spoiled-scan-keeps-any` | A spoiled scan keeps any earlier answer, a network included. | Accent | `a spoiled scan kept a network colour` |
| `receipts-unbounded` | `paint()` ignores `MAX_BORDER_RECEIPTS`. | Accent | `40 receipts for 40 borders` |
| `receipt-after-colour` | `paint()` does not save the receipt before the colour. | Accent | `restart did not give every border back to the theme: {...}` |
| `answers-outlive-theme` | Another theme does not void the answers. | Accent | `an answer from before the other theme was shown` |
| `painter-dies-quietly` | A painter that fails does not end the service. | Accent | `painter: hung` |
| `window-list-not-followed-again` | An ended window list is not started again. | Accent | `source: hung` |
| `answer-of-another-question` | `take()` does not compare the request number. | Accent | `an answer to another question was used` |
| `schema-3-journal-dropped` | The journal of the earlier service is refused. | Accent | `a crashed service's borders were not given back: []` |
| `unknown-wears-host-like-tone` | Unknown wears the palette's `subtext`. | Accent | `foot: the consumer did not just give this window the Unknown border: [... '#9aa7b5' ...]` |
| `inactive-border-unpainted` | The adapter writes only the active border state. | Accent | `focus-accent-clear does not write both border states of that one window` |
| `focus-halo-missing` | `hyprland.lua.j2`: the shadow is off. | Accent | `the focus halo is not visible around the border: {... 'decoration.shadow.enabled': 'false' ...}` |
| `focus-halo-same-tone` | The halo of every window has the focused tone. | Accent | `the focus halo is not the theme's two focus tones: ('#d0d7deff', '#d0d7deff')` |
| `focus-halo-sharp` | The halo is sharp, so it is drawn behind a translucent window too. | Accent | `the focus halo is not visible around the border: {... 'decoration.shadow.sharp': 'true' ...}` |
| `windows-event-dropped` | `windows-watch` ignores `activespecial`. | Adapter | `10 window events published 9 lists` |
| `windows-published-on-focus` | `windows-watch` publishes on `activewindowv2`. | Adapter | `windows-watch: a snapshot came sooner than the heartbeat with only unrelated events` |
| `windows-xwayland-dropped` | A window without the XWayland flag reads as a Wayland one. | Adapter | `the list of windows is [...]` |
| `windows-special-unseen` | An open special workspace does not count as shown. | Adapter | the same |
| `older-service-refused` | The adapter refuses `focus-accent-clear` without the inactive tone, which a service started before the update sends. | Accent | `fallback copied stale global border or used unproven reset` (nothing was written) |
| `older-service-half-cleared` | That form writes only the active border state. | Accent | `focus-accent-clear does not write both border states of that one window` |
| `border-missing-is-wayland` | `question()` takes a window without the XWayland flag as a Wayland one. | Accent | `windows without focus reached the resolver process as {... '0x3': False, '0x4': False}` |

`border-missing-is-wayland` stayed green at first: only the focus loop's
question was checked for a missing flag. The check now lists windows without
focus too. The catalogued keyboard, refresh and desktop-grey breaks above
were replayed the same day against the reworked contract: thirty-two of
them, all red. `accent-host-slow` now fails because the border passes through
Unknown on its way from Host grey to the network, before its time is
measured.

### Refused writes and the focused window's proof (2026-12-17)

Same procedure and names; every break is in `tools/focus_accent.py` and every
check is Accent. The focused window's question now takes time in the fixture
while the painter goes on, as its two threads do. On the code before the
change the cases gave 40 writes in 20 s, 24.1 s of grey after the compositor
answered again, 3781 passes in 40 s of refusals, a hidden focused window
without its grey, and `host` in the journal for a border that showed Unknown.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `grey-retry-backoff` | `write()` lets the delay of a border that may be grey grow to 60 s too. | `a Host window kept its colour 24.1 s after the compositor answered again` |
| `retry-always-quick` | Every refused border is tried again after 2 s at most. | `a network: 21 writes in 40 s of refusals` |
| `earlier-run-not-grey` | A border an earlier run left does not count as possibly grey. | `a Host window over a restart kept its colour 23.5 s after the compositor answered again` |
| `refused-grey-spins` | `wait_seconds()` counts the expiry of a grey that waits for its next try. | `a Host window: 2310 passes in 40 s of refusals` |
| `focus-proof-asked-late` | The focus loop ignores `focus_period`. | `a focused proof of 0.32 s, with writes of 0.03 s, wrote 40 borders in 20 s` |
| `focus-makes-no-room` | `admit_hosts()` does not count the focused proof when it admits others. | `a focused proof of 0.36 s, with writes of 0.05 s, wrote 92 borders in 20 s` |
| `focus-always-admitted` | A focused Host window is grey however long its proof takes. | `a focused proof of 0.6 s, with writes of 0.02 s, wrote 58 borders in 20 s` |
| `focused-listed-hidden` | `on_screen()` believes only the list of windows. | `a focused window listed as hidden lost its grey` |
| `journal-host-for-unknown` | `write()` names the answer, not what it painted. | `the journal says [{'identity': 'host', ...}] for [... '#f0f6fc' ...]` |
| `journal-without-capacity` | A withheld Host proof replacing a network records `pending`. | `no capacity record when a network gave way to a withheld proof` |

All the breaks of the section above, and the thirty-two older ones it names,
were replayed on the changed service: all red. `host-capacity-ignored` is now
caught first by the journal check. Three were rewritten for code that moved:
`slow-proof-asked-late` breaks `renewal()`, which both paths share,
`hidden-windows-polled` breaks `due()`'s use of `on_screen()`, and
`host-refresh-from-answer` keeps the earlier period and only counts it from
the answer.

### A steady Host grey and what a proof reads (2026-12-17)

[ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md), the last
cases of 2026-12-17. Same procedure and names. Provenance breaks are in
`tools/surface_provenance.py` and their check is
`python tests/surface_provenance_contract.py`; Accent breaks are in
`tools/focus_accent.py`. On the code before the change the first answer of the
read count listed every other process's descriptors five times, and the steady
service wrote 85 colours in 35 s for an unchanged Host window.

The rows marked "uncounted" also silence the two counts of reads, so that the
refusal itself has to fail: the count alone is not what protects the second
look.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `look-lists-again` | `HostLook.descriptors()` lists a process for every check. | Provenance | `the first answer listed another process's descriptors [9] times, not once in each of its two looks` |
| `second-look-reuses-first` | `prove_no_reach()` goes on with the first look after `verify_process_tree()`. | Provenance | `the first answer listed another process's descriptors [1] times`; uncounted, `a foot while another process took the window's terminal gained a trusted identity or presentation` |
| `second-look-dropped` | The second pipe and terminal scans are removed. | Provenance | `a foot while another process took the window's terminal gained a trusted identity or presentation`, counted or not |
| `listings-outlive-answer` | Every look shares one mapping of listings, also across answers. | Provenance | `a local TCP relay: refusal 'socket-unaccounted', not 'loopback-peer-unproven'`, counted or not |
| `first-look-from-last-answer` | Only the first look starts with the listings of the answer before. | Provenance | `google-chrome with two crash handlers on its pipes alone again is not a host window` |
| `window-descriptors-not-compared` | `verify_process_tree()` does not compare the descriptors of the window's own processes. | Provenance | `a foot whose own program opens a socket during the proof gained a trusted identity or presentation` |
| `ended-process-table-kept` | `again()` keeps the old process table. | Provenance | `a foot whose pipe went to a process started by one that ended: refusal 'host-processes-unsettled', not 'pipe-peer-unproven'` |
| `look-again-keeps-listings` | `again()` reads the process table again, but no listing. | Provenance | `a foot whose pipe went to a process left by one that ended gained a trusted identity or presentation` |
| `look-again-keeps-unchanged` | `again()` keeps the listing of every process whose state did not change. | Provenance | `a foot whose pipe went to a process read before its giver ended gained a trusted identity or presentation` |
| `ended-member-indexed` | `HostLook.descriptors()` does not expect a process missing from the fresh table. | Provenance | `a foot whose pipeline and another process ended in look 2 is not a host window` (`detection-failed`) |
| `peer-any-program` | `peer_processes()` takes any holder of the endpoint for a reviewed service. | Provenance | `a foot whose bus connection another process serves by now gained a trusted identity or presentation` |
| `companion-sockets-unfollowed` | `window_companions()` does not look for the holder of a connection's other end. | Provenance | `a browser with its crash helper outside its tree is not a host window` |
| `kernel-threads-read` | A thread of the kernel is read like a program. | Provenance | `100 kernel threads cost {'stat': 400, 'fd': 200, 'status': 200, 'cgroup': 200}` |
| `any-flag-is-kernel` | Any process flag counts as the kernel's. | Provenance | `a fake ssh gained a trusted identity or presentation` |
| `policy-kept-by-path` | `policy_document()` keeps its answer by path, not by the bytes read. | Provenance | `conflicting network_profile keys gained a trusted identity or presentation` |
| `title-voids-answer` | A new title is another surface (the behaviour before). | Accent | `a new title voided the answer about the same window` |
| `title-asks-at-once` | A new title asks without waiting for the half second. | Accent | `a Host window that keeps changing its title shows ['8b949e', ...] after 46 questions in 5 s` |
| `title-asks-nothing` | A new title does not bring the next question forward. | Accent | `half a second after a new title the window shows {'0x7': '#f0f6fc'}` |
| `renamed-app-is-same-window` | Only the window ID tells surfaces apart. | Accent | `a window whose application name keeps changing, now a Machine, kept ['5b8cff', ...]` |
| `spoiled-scan-drops-keyboard` | A spoiled scan replaces the keyboard's standing proof (the behaviour before). | Accent | `one scan spoiled by descriptors-unreadable left ['fff00f', ...], due again in 0.5 s` |
| `spoiled-scan-keeps-keyboard` | It keeps the proof whatever its age. | Accent | `scans spoiled by descriptors-unreadable kept a Host grey for 1.000 s` |
| `spent-proof-bounds-next` | A refresh always has to finish before the shown proof expires (the behaviour before). | Accent | `a proof had to finish 4.2 s ago` |
| `slow-proof-waits` | `host-evidence-stale` after Host is asked again after 3 s (the behaviour before). | Accent | `a slow proof is asked for again in 3.0 s` |
| `covered-focus-asked` | The focus loop does not look whether the windows can be seen. | Accent | `out of sight a Host grey outlived its proof: {'0x7': '#8b949e', ...}` |
| `covered-windows-asked` | The painter does not. | Accent | `out of sight a Host grey outlived its proof: {... '0x8': '#8b949e', ...}` |
| `covered-network-dropped` | A focused window on a network is not asked about either. | Accent | `with the panels off, with 0x9 focused, the loop asked about [] ...` |
| `one-dark-panel-covers` | One display that is off is enough. | Accent | `with the panel ('connected', 'On') and another display ('disconnected', 'Off') the windows are covered` |
| `swaylock-unknown` | `LOCKERS` names only `hyprlock`. | Accent | `the lockers are not the ones the lock command runs` |
| `locker-by-old-pid` | The PID found last counts as the locker without another look. | Accent | `the session stayed locked without /usr/bin/hyprlock` |

`look-again-keeps-unchanged` and `ended-member-indexed` were the code of an
earlier version, and every check was green. The steady service did not show
the second either until programs also ran in its focused terminal: then that
version changed colours 8 and 16 times in two runs of a minute.

`title-asks-nothing` stayed green at first: no check had an Unknown window
whose title changes as a session starts in it. `check_new_titles()` has one
now.

Forty-two earlier breaks of the keyboard, the desktop's grey, the refresh and
the scans of other processes were replayed on the changed code, with three new
ones (`window-descriptors-not-compared`, `peer-any-program` and
`companion-sockets-unfollowed`). Two of the forty-five stayed green. `desktop-grey-any-mode` did because its check interrupted the loop with
new titles, which no longer do that; it uses new application names now, like
the other checks of a window that voids its answers.
`window-descriptors-not-compared` had no check before. With both
corrected, all forty-five are red. The diagnostics above that say `whose title
keeps changing` now say `whose application name keeps changing`.

These observations are software verification only. What the colours and the
halo look like on a real panel is in the Nitro check of the
[roadmap](../docs/roadmap.md).

### An answer that comes in during a write (2026-12-18)

[Write-up](../problems/host-answer-painted-before-admission.md). Same
procedure; the break is in `tools/focus_accent.py` and the check is Accent.
On the code before the change the check showed the same result as the
mutation.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `drained-answer-unadmitted` | `drain()` takes in answers and focus changes without deciding again which Host proofs fit. | `a Host answer that came in during a write showed ['#f0f6fc', '#8b949e']` |

### The colour follows the focus, and Show networks (2026-12-18)

[ADR 0077](../docs/adr/0077-every-window-wears-its-network.md) and
[ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md),
amendments of 2026-12-18. Same procedure: save a copy, break, run the check,
copy the file back, compare byte for byte. Accent runs the named check of
`python tests/focus_provenance_accent_contract.py`; Keys is
`python tests/host_key_sheet_contract.py`; Ring is the `fullscreen-frame`
scenario of `python tests/host_quickshell_runtime_contract.py`; Bar is
`python tests/bar_core_focus_contract.py` at the width named. Breaks are in
`tools/focus_accent.py` unless the row names another file.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `focused-colour-both-states` | `wanted_border()` writes the focused window's colour for both border states, so it would stay on the window that loses the focus. | Accent (`check_focus_only`) | `0x10 would keep its colour when it loses the focus` |
| `every-window-shown` | `shown()` counts every visible window, networks shown or not. | Accent (`check_focus_only`) | `without focus the windows wear {... 'theme' ...}, and [(1000.0, '0x10'), ...] were asked about` |
| `left-window-answer-kept` | `move_focus()` keeps the answer of the window that lost the focus. | Accent (`check_focus_only`) | `0x10 took the focus back with its old answer: #35e4dd` |
| `press-keeps-old-answers` | A press shows the networks without asking every window again. | Accent (`check_show_networks`) | `held, the windows wear {'0x10': '#f0f6fc', '0x20': '#f0f6fc', '0x40': '#8b949e', '0x50': '#f0f6fc'}` |
| `brief-never-ends` | `step()` never ends a brief show. | Accent (`check_show_networks`) | `after the show the windows wear {'0x10': '#b184ff', ...}` |
| `keyboard-status-never-renewed` | `tell_keyboard()` writes the record only when it changes. | Accent (`check_keyboard_status`) | `the keyboard status is never renewed` |
| `focus-marks-shadow-on` | `hyprland.lua.j2`: the window shadow is on again. | Accent (`check_every_window`) | `a halo is still drawn around every window: {... 'decoration.shadow.enabled': 'true' ...}` |
| `focus-answer-waits-for-painter` | The test desk lets a border write that runs past the focus loop's answer hold that answer back. | Accent (`check_host_borders`) | `a focused proof of 0.36 s, with writes of 0.05 s, wrote 54 borders in 20 s` |
| `adapter-inactive-ignored` | `privatestack-compositor-adapter.sh`: the fifth argument, the unfocused colour, is ignored. | Accent (`check_border_fallback`) | `focus-accent-clear does not write both border states of that one window` |
| `usr1-live-during-shutdown` | `run()` leaves the key's `SIGUSR1` handler in place while the service shuts down and closes the painter's wake pipe. | Accent (`check_service_shutdown`) | `the Show networks key was still handled during shutdown: [<function run.<locals>.<lambda> ...>]` |
| `returning-window-keeps-answer` | `on_windows()` no longer forgets the answer of a window that comes back on screen. | Accent (`check_show_networks`) | `a window back on screen while the networks are held showed ['#b184ff', '#35e4dd']` |
| `dark-keyboard-follows` | `see_keyboard()` does not look at the brightness. | Accent (`check_keyboard_status`) | `a keyboard at brightness 0 reads {... 'follows': True ...}` |
| `foreign-colours-follow` | `see_keyboard()` does not compare the live colours with the written ones. | Accent (`check_keyboard_status`) | `a keyboard with other colours reads {... 'follows': True ...}` |
| `keyboard-not-read-again` | `tell_keyboard()` renews the record without reading the broker. | Accent (`check_keyboard_status`) | `a keyboard at brightness 0 reads {... 'follows': True ...}` |
| `silent-broker-follows` | A broker that gives no status changes nothing. | Accent (`check_keyboard_status`) | `a broker that went away reads {... 'follows': True ...}` |
| `ring-ignores-idle-input` | `ShellState.qml`: the ring does not come back when nobody gives any input. | Ring | `nobody typed for a while and the ring stayed away from a keyboard that may be dark` |
| `idle-waits-for-inhibitors` | `shell.qml`: the idle monitor respects inhibitors, which a guest viewer holds. | `python tests/host_quickshell_runtime_contract.py` | `the shell root does not report input idleness past inhibitors: ...` |
| `cue-ignores-machine` | `ShellState.qml`: the cue's key has no Machine name. | Ring | `another Machine on the same network did not bring the ring back: ...` |
| `group-12-idle-skipped` | `tools/acceptance/12-fullscreen-ring.sh`: the question about the ring without input is removed. | `python tests/acceptance_scripts_contract.py` | `12 does not check the default ring before holding it: ...` |
| `bridge-signals-every-process` | `privatestack-focus-accent.sh`: the signal goes to every process of the service, its resolver too. | Accent (`check_static`) | `show-networks with nothing failing: 0 ['/usr/bin/systemctl --user kill --signal=SIGUSR1 ...']` |
| `bridge-stops-at-first-failure` | The same: a service that cannot be told keeps the shell from being told. | Accent (`check_static`) | `show-networks with SYSTEMCTL failing: 1 ['/usr/bin/systemctl --user kill --kill-whom=main ...']` |
| `bridge-dies-on-early-key` | The same: the actuator starts without ignoring the key. | Accent (`check_static`) | `the actuator starts without ignoring the key: 0 0000000000000000` |
| `show-networks-blocked-by-grab` | `hyprland.lua.j2`: Super+N loses `dont_inhibit`. | Keys | `production Lua lost SUPER + N -> ... (dont_inhibit): [('exec', ..., '')]` |
| `another-key-passes-grab` | Super+O gains `dont_inhibit`. | Keys | `production Lua lets these keys pass a guest's grab: ['SUPER + N', 'SUPER + O', ...]`; since 2026-12-26 the list also names the five hardware keys below |
| `ring-goes-without-keyboard-light` | `ShellState.qml`: the ring goes after its cue whatever the keyboard light says. | Ring | `the ring went although the keyboard light (...) does not follow the focused window` |
| `keyboard-record-never-old` | `applyKeyboardLight()` accepts a record of any age. | Ring | the same |
| `unplaced-ring-goes-with-cue` | `ShellState.qml`: `fullscreenFrame` lets the ring go after its cue around any window not proven Host, a window the host cannot place included. | Ring | `the ring around a window the host cannot place went with its cue` |
| `guest-asked-again-unplaced` | `ShellState.qml`: a guest asked again no longer keeps its last answer for the ring while the new one is pending. | Ring | `a guest asked again showed the ring before its answer` |
| `ring-cue-on-every-report` | `followFullscreenCue()` starts the cue again for the same window asked again. | Ring | `a repeated report brought the ring back` |
| `ring-cue-never-ends` | `fullscreenCueExpired()` never ends the cue. | Ring | `the ring stayed although the keyboard light follows the focused window` |
| `setting-always-ignored` | The ring setting is never Always. | Ring | `the setting ... did not keep the ring` |
| `networks-host-ring-missing` | Show networks draws no ring around a proven Host window. | Ring | `Show networks did not show the Host window's grey` |
| `unknown-ring-amber` | `FullscreenFrame.qml`: Unknown takes the warning colour again. | Ring | `... did not get the Unknown ring` |
| `pill-warning-below-on-wide-rail` | `ProvenanceBadge.qml`: an inventory warning always takes its own line. | Bar, 1440 | `the focus item takes more than one line` |
| `pill-answer-stacked-on-wide-rail` | The answer goes under its key on any rail. | Bar, 1280 | `the focus item takes more than one line` |
| `clock-centre-ignores-its-width` | `HyperLabBar.qml`: the clock stays in the centre while only the guard fits beside it. | Bar, 1440 | `sway/long-crashed: provenance-badge overlaps rail-clock on the 1440-pixel rail` |
| `group-12-default-skipped` | `tools/acceptance/12-fullscreen-ring.sh`: the question whether the ring goes by itself under the default setting is removed. | `python tests/acceptance_scripts_contract.py` | `12 does not check the default ring before holding it: ...` |
| `group-12-ring-not-held` | `tools/acceptance/12-fullscreen-ring.sh`: the step that sets the ring to Always before the colour questions is removed. | `python tests/acceptance_scripts_contract.py` | `12 asks about the ring's colour without holding the ring: ...` |

`left-window-answer-kept` stayed green at first: no check gave the focus back
to a window whose answer had changed meanwhile. `check_focus_only()` does now.
`focus-answer-waits-for-painter` breaks the test desk, not the service: the
focus loop and the painter are two threads, and a border write does not hold
the focus loop's answer back. With that delay the desk measured a focused
proof of 0.36 s as 0.40 s or more once Unknown borders were written at the
start, the plan for four Host windows changed at such answers, and the
borders alternated. The `focus-halo-*` rows above describe the
halo, which is gone; `focus-marks-shadow-on` replaces them.
`focused-listed-hidden` now breaks `shown()`, which took over `on_screen()`.

#### The host's lock screen, and how the shell reads the keyboard record (2026-12-19)

[ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md), host
password prompts. Same procedure, on a scratch copy of the tree; Wiring is
`check_keyboard_record_wiring` of
`python tests/host_quickshell_runtime_contract.py`.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `lock-ignored` | `locked_keyboard()` does not look for the locker. | Accent (`check_covered`) | `locked, over 0x9, the keyboard shows ['5b8cff', ...]` |
| `locked-colour-written-again` | `present()` writes the focused window's colour also while locked. | Accent (`check_covered`) | the same |
| `lock-waits-for-an-answer` | `apply()` gives the colours back only after an answer about the focused window. | Accent (`check_covered`) | `locked over a window that keeps its answers away the keyboard shows ['5b8cff', ...]` |
| `locked-keyboard-follows` | The record does not say that a locked host's keyboard follows no window. | Accent (`check_covered`) | `locked the keyboard record says (True, 'focus-trust')` |
| `lock-covers-system-trust` | The lock also takes the host's own claim off the keyboard in system-trust. | Accent (`check_covered`) | `locked, system-trust changed ['5b8cff', ...] to ['123456', ...]` |
| `lock-hidden-by-dark-panels` | Panels that went off hide the locker. | Accent (`check_covered_facts`) | `with the panels off /usr/bin/hyprlock no longer counts as a lock` |
| `dark-panels-count-as-lock` | `session_locked()` is true for panels that are only off. | Accent (`check_covered_facts`) | `panels that are off count as a lock` |
| `keyboard-poll-deleted` | `ShellState.qml`: the timer `keyboardLightPoll` is removed. | Wiring | `the shell does not read the keyboard record again before it is ['30'] s old: [], every no ms` |
| `keyboard-poll-once` | The same timer has `repeat: false`. | Wiring | `... does not read the keyboard record again ... 'repeat': 'false' ...` |
| `keyboard-poll-stopped` | It has `running: false`. | Wiring | `... 'running': 'false' ...` |
| `keyboard-poll-slower-than-stale` | Its interval is 30000 ms, the age at which a record is stale. | Wiring | `..., every 30000 ms` |
| `keyboard-poll-does-nothing` | It no longer reloads the file. | Wiring | `... 'onTriggered': '{}' ...` |
| `keyboard-record-failure-ignored` | `onLoadFailed` of `keyboardLightFile` is empty. | Wiring | `the shell does not take in the keyboard record ['keyboard-light.json'] whatever reading it gives: ...` |
| `keyboard-record-load-ignored` | Its `onLoaded` is empty. | Wiring | the same |
| `keyboard-record-renamed` | `focus_accent.py`: the service writes the record under another name. | Wiring | `the shell does not take in the keyboard record ['keyboard.json'] ...` |
| `group-12-lock-skipped` | `tools/acceptance/12-fullscreen-ring.sh`: the question about the host's lock screen is removed. | `python tests/acceptance_scripts_contract.py` | `12 does not check the default ring before holding it: ...` |

The four breaks of `Covered` and of who is asked out of sight
(`covered-focus-asked`, `covered-windows-asked`, `covered-network-dropped`,
`one-dark-panel-covers`) were replayed on this code and are red.

#### Refused writes, answers under way and a record that contradicts itself (2026-12-19)

The same amendment and [ADR 0077](../docs/adr/0077-every-window-wears-its-network.md),
point 3. Same procedure, on a scratch copy of the tree.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `answer-under-way-kept` | `ask()` takes an answer without looking at the row's revision. | Accent (`check_answer_under_way`) | `hidden and back on screen with an answer under way, 0x10 showed ['#f0f6fc', '#b184ff']` |
| `forget-leaves-question` | `forget()` does not start a new revision. | Accent (`check_answer_under_way`) | the same |
| `unwritten-network-follows` | `keyboard_follows()` does not ask whether the wanted colour is on the keyboard. | Accent (`check_keyboard_status`) | `refused the colour of services, the keyboard shows ['b184ff', ...] and reads {... 'follows': True ...}` |
| `refused-colour-follows` | `apply_rgb()` does not note that a write is owed. | Accent (`check_keyboard_status`) | `refused the operator's colours, the keyboard shows ['35e4dd', ...] and reads {... 'follows': True ...}` |
| `failed-answer-follows` | Nor does a window about which nothing is known. | Accent (`check_keyboard_status`) | `over a window nothing is known about, the keyboard shows ['35e4dd', ...] and reads {... 'follows': True ...}` |
| `lock-waits-out-backoff` | A lock does not end a wait that began before it. | Accent (`check_covered`) | `with the broker away before, 3 s after the lock the keyboard shows ['5b8cff', ...]` |
| `lock-refusal-waits-a-minute` | A refusal while locked waits as long as any other. | Accent (`check_covered`) | `with the broker away, 3 s after the lock the keyboard shows ['5b8cff', ...]` |
| `lock-retry-never-slows` | It is asked again every half second for as long as the lock lasts. | Accent (`check_covered`) | `a broker that stays away was asked after [0.5, ...]` |
| `lock-told-after-the-answer` | The locked record waits for an answer about the focused window. | Accent (`check_covered`) | `locked over such a window the keyboard record says {... 'follows': True ...}` |
| `cancelled-pass-tells-nothing` | A pass cut short by a new report does not renew a record that is due. | Accent (`check_covered`) | `... the loop did not sleep 13005 times in 21 s` |
| `record-duplicates-accepted` | `ShellState.qml`: the members of the record are not counted before it is parsed. | Ring | `the keyboard record ... let the ring go` |
| `record-contradiction-accepted` | The same: `follows` is not compared with its reason. | Ring | the same |
| `wiring-reads-comments` | `check_keyboard_record_wiring()` takes comments for code. | Wiring (`check_commented_wiring`) | `the wiring check takes keyboardLightPoll for real when it is commented out` |
| `idle-wiring-reads-comments` | So does `check_idle_wiring()`. | Wiring (`check_commented_wiring`) | `the wiring check takes inputRest for real when it is commented out` |
| `group-12-stop-rule-skipped` | `tools/acceptance/12-fullscreen-ring.sh`: the stop rule before the lock is removed. | `python tests/acceptance_scripts_contract.py` | `12 asks for the host's password before it says when not to type it: ...` |
| `group-12-unlock-unconditional` | The same: it says to unlock whatever the signs are. | `python tests/acceptance_scripts_contract.py` | the same |
| `key-row-too-long` | `HostKeys.qml`: the Super+N row says again what it said before, in a sentence of 97 characters. | Keys | `the sheet has no room for what it says about ['SUPER+N']` |

`refused-colour-follows` stayed green at first: a refused network was caught by
`unwritten-network-follows` alone, and no check refused the operator's own
colours over a window the host cannot place. `check_keyboard_status()` does
now. A guard against escaped field names in the record also stayed green when
it was removed, because the count of members finds them already; it is gone.

Replayed on this code and red: `lock-ignored`, `locked-colour-written-again`,
`lock-waits-for-an-answer`, `locked-keyboard-follows`,
`lock-covers-system-trust`, `covered-network-dropped`,
`keyboard-status-never-renewed`, `dark-keyboard-follows`,
`foreign-colours-follow`, `keyboard-not-read-again`, `silent-broker-follows`,
`press-keeps-old-answers`, `returning-window-keeps-answer`,
`left-window-answer-kept`, `keyboard-record-never-old` and
`ring-goes-without-keyboard-light`.

The breaks of the write path above were replayed again after the confirmation
began to name the window, and were red. `unwritten-network-follows` stands
for the whole condition. Leaving out only its comparison with the colour last
written stays green: a write that is still owed says the same, and the
comparison is kept as a second guard.

These observations are software verification only.

#### Returning to a guest or a hidden workspace (2026-12-19)

The focus accent contract rejected each change below and passed again
with the original code. The capacity case above was replayed as well.

| Mutation | Break | Check | Observed failure |
| --- | --- | --- | --- |
| `old-rgb-cache` | Keep the previous colour until the broker confirms a write. | `check_host_window_keyboard`, `check_covered` | The unconfirmed grey lost its expiry and the lock colours stayed on dev. |
| `late-grey-retry` | Wait two seconds for a possible grey even before expiry. | `check_host_window_keyboard` | dev got its colour after 2.10 s. |
| `forget-after-return` | Forget only on return without focus. | `check_answer_under_way` | Focus before the listing showed services, lab, services. |
| `discard-focused-answer` | Forget on return as well as on departure. | `check_answer_under_way` | The listing discarded a fresh focus answer. |
| `hidden-focus-kept` | Keep the answer of a hidden window that loses focus during a show. | `check_show_networks` | The returning window showed services before a fresh answer. |

#### Fullscreen expiry and refusal labels (2026-12-19)

The fullscreen scenario delivers the two retained timers' signals. Each
break below failed separately and passed after restoration.

| Mutation | Break | Observed failure |
| --- | --- | --- |
| `cue-disconnected` | Empty the cue timer handler. | The clock did not end its cue. |
| `networks-disconnected` | Empty the Show networks handler. | Show networks did not go by itself. |
| `cue-not-started`, `networks-not-started` | Remove the respective restart. | The expiry clock was never started. |
| `cue-not-stopped` | Leave the cue clock running over Host. | The cue clock kept running. |
| `networks-not-stopped` | Leave the brief clock running when held. | A second press did not stop the clock. |
| `cue-duration`, `networks-duration` | Set each interval to 90 seconds in turn. | The clocks must run once for three and four seconds. |
| `service-duration` | Set the service's duration to five seconds. | The focus accent contract requires four seconds. |
| `generic-refusal` | Give SSH and X11 the same fallback explanation. | The fullscreen label omitted the reviewed refusal. |

#### Keyboard confirmation for a fullscreen guest (2026-12-19)

The service checks below run in `check_keyboard_status`. The shell checks
use the fullscreen scenario and the file wiring contract. Each change was
made separately, then restored and checked again.

| Mutation | Break | Observed failure |
| --- | --- | --- |
| `service-without-surface` | Leave out the key of the confirmed surface. | The positive record failed to name its guest. |
| `service-ignores-new-target` | Compare only the boolean between writes. | The record still named the previous Machine. |
| `no-cue-renewal` | Wait ten seconds after first confirming a fullscreen colour. | The service missed the second check during the cue. |
| `no-fullscreen-renewal` | Ignore a tiled window entering fullscreen. | The service kept the tiled reading. |
| `same-colour-old-readback` | Reuse the readback on moving between fullscreen guests of one colour. | A replacement inherited the previous brightness. |
| `cue-address-only` | Compare only the window address for repeats. | The replacement missed its pending cue. |
| `cue-network-ignored`, `cue-machine-ignored` | Leave each part of the answer out of the cue comparison in turn. | Changing the network or Machine missed its new cue. |
| `keyboard-wrong-surface`, `keyboard-wrong-network`, `keyboard-wrong-machine` | Omit one comparison with the service's record. | The ring trusted a different visit or answer. |
| `keyboard-previous-visit` | Accept a record from before the cue. | The ring trusted a previous visit. |
| `old-light-pending` | Keep a positive reading for a replacement while waiting for its answer. | The pending window inherited confirmation. |
| `cue-keeps-poll` | Keep the cached reading until the file loads. | The ring went before the read came back. |
| `cue-misses-read` | Remove the reload at expiry. | The cue ended without reloading. |
| `record-watched` | Give the reader `watchChanges: true`. | The file wiring check rejected the reader, and so did `host_quickshell_workspace_theme_contract.py`: `session FileView watcher policy changed`. |
| `duplicate-accepted` | Drop the count of JSON member separators outside strings. | A duplicate field let the ring go. |
| `stale-accepted` | Ignore the record's age. | The reading lost its stale status. |

#### Lists read together, a short lock, and the real receivers (2026-12-22)

Run on copies of the service or the shell, one break at a time. Every
original passed. Before the change, the first three checks failed on the code
as it was. The setting and the shortcut worked, but nothing tested their path.

In the service, by the focus accent contract:

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `last-list-only` | The painter uses only the newest list of each read. | `check_lists_in_one_read` | `gone and back, both in one read, with an answer under way, 0x10 showed ['#b184ff']` |
| `departure-in-older-list-ignored` | A list that a later one follows no longer counts as a departure. | `check_lists_in_one_read` | the same |
| `tail-dropped` | The start of the next list is thrown away. | `check_lists_in_one_read` | `gone and back, cut in the second, ... 0x10 showed []` |
| `replaced-list-asks` | A list already replaced opens and closes windows too. | `check_lists_in_one_read` | `a list already replaced cost 2 questions ...` |
| `failed-status-keeps-colour` | A failed question leaves the colour written last in place. | `check_keyboard_status` | `the broker is back and over 0x20 it reads ...` |
| `no-status-retry` | The broker is asked once and never again after a failure. | `check_keyboard_status` | `after one miss the broker was asked at [(..., 'status')]` |
| `status-retry-without-wait` | The next question does not wait. | `check_keyboard_status` | `back over 0x20 after one miss it reads {... 'keyboard-behind' ...}` |

`failed-status-keeps-colour` stays green in `check_covered`, where the keyboard
still has the colour the service remembers and the next question finds it so.

In the shell, by the `fullscreen-frame` scenario, unless the row says otherwise:

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `lock-notice-ignored`, `lock-receiver-without-state` | The state, or the receiver, does nothing about the keyboard at a lock. | `the lock notice let the ring go` |
| `lock-drops-cached-only` | The lock only drops the reading held, and a late one counts. | A reading from before the lock let the ring go. |
| `lock-notice-without-margin` | A record written just after the notice counts. | A reading from between the notice and the locker let the ring go. |
| `lock-never-forgotten` | The margin is a minute. | `a confirmation from after the unlock did not let the ring go` |
| `lock-only-over-fullscreen` | The lock counts only while a fullscreen window has the focus. | `behind a lock a tiled guest kept its keyboard reading` |
| `shell-lock-without-state` | The shell's own lock button does not tell the state. | The root wiring check named the missing block. |
| `networks-target-renamed`, `networks-show-removed` | The receiver has another name, or no `show`. | `the Show networks key reaches no networks.show receiver` |
| `networks-constant-reply`, `networks-reply-only` | The receiver answers and does not call the state. | `Show networks did not show the Host window's grey` |
| `ring-setting-always-brief` | Both writes are `brief`. | `choosing Always wrote ["brief\n"]` |
| `ring-setting-inverted` | The control asks for the choice it already has. | The same. |
| `ring-setting-disconnected` | The control calls nothing. | `choosing Always wrote []` |
| `ring-setting-not-read-back` | The file's new content is not taken in. | `the setting always did not keep the ring, ...` |
| `ring-setting-unreadable-brief`, `ring-setting-denied-brief` | Unknown content, or a file that may not be read, counts as a few seconds. | The ring went. |
| `ring-setting-other-file` | The setting is another file. | `the fullscreen ring setting is another file` |

The harness prints the failed check's source, not the finished sentence, so
rows with a composed message quote it as it reads with its values. Renaming
the receiver, or leaving it out of the declared targets, also fails
`tests/host_quickshell_shared_shell_contract.py`:
`declared IPC targets [...] differ from the receivers [...]`.

### The window's processes during a rescan (2026-12-20)

[Write-up](../problems/host-window-changed-during-a-rescan.md). Save a copy
of `tools/surface_provenance.py`, make one break, run
`PYTHONPATH=tests python -B -c 'import surface_provenance_contract as s; s.check_window_during_rescan()'`,
restore the copy and repeat. Each break below exited 1 and each restored run
exited 0. Before the fix a local command and SSH both read Unknown in either
look. In the second look the new background connection and the reparented
job both left the window Host.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `rescan-child-ignored` | Check only the original members in `again()`. | `a foot that started a local job in look 1 is not a host window` |
| `rescan-only-tty` | Check only new children with a controlling terminal. | `a new child with a Machine connection in look 2 gained a trusted identity or presentation` |
| `rescan-member-ignored` | Check for new children alone. | `a job reparented outside its terminal in look 2 gained a trusted identity or presentation` |
| `pipe-keeps-old-tree` | Pass an empty set from `verify_pipes()`. | `a foot that started a local job in look 1 is not a host window` |
| `terminal-keeps-old-tree` | Pass an empty set from `verify_terminal_holders()`. | `a foot that started SSH in look 1 did not read dev (sid, ssh)` |
| `changed-tree-is-outside` | Report `session-outside-window` for a changed tree. | `a foot that started a local job in look 1 is not a host window` |

Replayed with `check_host_proof_cost()`, `ended-process-table-kept` and
`look-again-keeps-listings` still fail. `ended-member-indexed` alone now
passes because `again()` catches the missing member before the descriptor
lookup. Combined with `rescan-member-ignored` it still fails in look 2 with
`detection-failed`. All restored runs passed.

## The border and keyboard service runs the code in the checkout

The service replaces itself when its own file changes
([shell document](../docs/hyperlab-shell.md#the-border-and-keyboard-service-follows-the-checkout)).
Run on 2026-12-18, each break one exact string in `tools/focus_accent.py`:
save a copy, break, delete `tools/__pycache__`, run
`python tests/focus_accent_self_update_contract.py`, copy the file back,
compare byte for byte; the check exited 0 on the restored file. On the
service as it was before the change the same check fails with
`the service kept running the code it started with`.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `own-code-ignored` | `OwnCode.poll()` never names a file. | `the service kept running the code it started with` |
| `unchecked-file-run` | A settled, changed file is run without the check. | `a source that does not parse was not refused in the journal: the service ended with 1` |
| `half-file-run` | The check accepts exit 0 without the `FOCUS_ACCENT=PASS` line. | `a source that ends before its entry point was not refused in the journal: the service ended with 0` |
| `same-bytes-restart` | A file written again counts as new whatever it holds. | `an unchanged source restarted the service` |
| `borders-left-to-successor` | The handover skips the service's shutdown. | `the old process left borders to its successor: {}` |
| `focus-grey-kept` | The handover does not call `release_focus_colour()`. | `a network's colour stayed on the keyboard through the handover: []` |
| `network-colour-kept` | `release_focus_colour()` acts only on a Host grey. | `a network's colour stayed on the keyboard through the handover: []` |
| `stop-cuts-handover` | The signal handler raises during a handover too. | `a stop once it is announced left the keyboard on ['5b8cff', '5b8cff', '5b8cff', '5b8cff', '70']` |
| `stopped-still-replaced` | A stop remembered during the handover is not looked at before the exec. | `the service did not stop` |
| `children-unwaited` | The handover does not call `reap_children()`. | `children of the old process were left unwaited: {706363: 'Z', 706364: 'Z', 706366: 'Z'}` |
| `refusal-repeated` | `refuse()` writes its line every time. | `the refusal is repeated: [...]` (the second digest twice) |
| `handover-digest-ignored` | After a handover the file as it reads now counts as loaded. | `a file that changed during the handover counts as the one running` |
| `changed-during-check-run` | The file is not read again after its check. | `a file that changed during its check was taken` |
| `no-settling` | A changed file is read at once. | `a file was taken before it had settled` |
| `settling-not-restarted` | A file that changes again keeps the time of its first change. | `a file still being written was checked` |
| `busy-broker-not-retried` | `release_focus_colour()` tries once. | `the grey was not released past a busy broker: ['8b949e', '8b949e', '8b949e', '8b949e', '70']` |
| `release-never-ends` | Its bound is four seconds instead of one. | `a broker that never answers holds the handover up` |
| `host-claim-released` | It releases the colour in system-trust too. | `system-trust: a file that fails left the keyboard on ['111111', '222222', '333333', '444444', '70']` |
| `hung-check-waited-for` | A check that does not end is waited for without limit. | `a check that never ended was reported as []` |
| `digest-unchecked` | `run --handed-over` takes any text. | `run accepted --handed-over ''` |
| `refusal-never-retried` | A refused digest is never checked again (the retry time is not compared). | `a refused file was not taken once the host named its checkout again` |
| `checkout-pointer-ignored` | `names_this_checkout()` returns `True`. | `a file in a checkout the host no longer names was not refused` |
| `missing-pointer-accepted` | An unreadable pointer counts as naming this checkout. | `a file was run while the checkout pointer is missing` |
| `pointer-any-line` | Any line of the pointer may name the checkout. | `a file was run while the checkout pointer names it only after a first line` |
| `refusal-reason-dropped` | A refusal is said once per digest, whatever its reason. | `a refused file was not refused for its new reason past its retry period` |
| `key-default-before-exec` | `run()` gives `SIGUSR1` its default action back before a handover's exec too. | `the key pressed during a handover: the service ended with -10` |
| `old-adapter-refusal-forgotten` | `one_tone_adapter()` returns `False`: the form an adapter from before refuses is tried again and again. | `through the adapter from before, 0xa is focused and the windows do not wear its colour alone` |
| `new-adapter-not-noticed` | It does not compare the refusing adapter with the installed one. | `the new adapter is not used after the apply` |

All twenty-eight were red. The last three came on 2026-12-19, when this
service met the colour that follows the focus and the Show networks key. The
bench holds the networks shown since then, so that a handover still has more
than one painted border to give back; `own-code-ignored`,
`borders-left-to-successor`, `focus-grey-kept`, `network-colour-kept`,
`stop-cuts-handover`, `stopped-still-replaced`, `children-unwaited` and
`host-claim-released` were run again that day and stayed red. The five rows
before them came with the checkout pointer test
and were run the same day; `refusal-repeated` was run again after
`refuse()` gained its reason, and stayed red. `network-colour-kept`,
`stop-cuts-handover` and `stopped-still-replaced` came with the release of
every colour of the focus; `focus-grey-kept`, `busy-broker-not-retried`,
`release-never-ends` and `host-claim-released` were run again after it, and
the table shows what they said then. The first three,
`same-bytes-restart`, `borders-left-to-successor`, `focus-grey-kept`,
`network-colour-kept`, `stop-cuts-handover`, `stopped-still-replaced`,
`host-claim-released`, `children-unwaited`, `refusal-repeated`,
`refusal-never-retried` and `checkout-pointer-ignored` are caught with the
real service process, started as its launcher starts it, over the fake host
of `tests/fixtures/focus_accent_host.py`; the others by the follower and the actuator alone, in the contract's own
process. That fixture logs which process made each border and keyboard
write, read from the caller's command line, so a write of the new process
cannot stand in for one the old process owed.

The earlier accent check now refuses to let its in-process `run()` replace
the contract's process (`run() replaced itself`), which a file edited during
that check could otherwise cause.

These observations are software verification only. That an update on Nitro
reaches the running service within seconds, and what the handover looks like
on the panel and the keyboard, is the operator's check.

## The sleep guard stops only a confirmed active unit as root

On 2026-12-20 each change below was made separately to
`roles/host_sleep_guard/files/hyperlab-vfio-sleep-guard.py`.
`python tests/host_sleep_guard_contract.py` exited 1 for all 26 changes.
After each one the saved file was copied back, compared byte for byte
and checked again with the same command. Each time it exited 0 with
`Host sleep guard contract: OK`.

The contract runs the script entry point, records the arguments and supplies
the exit status and output of `is-active` independently. For a rejected
release the diagnostic starts with `release without confirmed activity`
and names the pair shown below. The uncorrected hook failed on
`(3, 'activating\n')`.

| Mutation | Break | Observed failure |
| --- | --- | --- |
| `unconditional-stop` | Stop without querying the unit. | `(3, 'inactive\n')`, no query, stop printed |
| `answer-ignored` | Query but always return true. | `(3, 'inactive\n')`, stop printed |
| `production-stop` | Always return true outside dry-run. | `(3, 'inactive\n')`, stop recorded |
| `status-only` | Accept exit status 0 alone. | `(0, '')` |
| `status-ignored` | Accept the word alone. | `(1, 'active\n')` |
| `failed-query-stop` | Stop on a query failure. | `(1, '')` |
| `failed-unit-stopped` | Accept a failed unit. | `(3, 'failed\n')` |
| `unknown-unit-stopped` | Accept an unknown unit. | `(3, 'unknown\n')` |
| `starting-unit-stopped` | Accept a unit still starting. | `(3, 'activating\n')` |
| `malformed-accepted` | Accept the word `invalid`. | `(0, 'invalid\n')` |
| `first-line-only` | Read only the first line. | `(0, 'active\nactive\n')` |
| `trimmed-output` | Strip all surrounding whitespace. | `(0, 'active\n\n')` |
| `active-substring` | Look for `active` anywhere in the output. | `(0, 'inactive\n')` |
| `never-stops` | Always return false. | `active inhibitor was not released for (0, 'active\n')` |
| `newline-required` | Require a final newline. | `active inhibitor was not released for (0, 'active')` |
| `no-account-check` | Remove the root check. | `the hook acted for the user session (dry_run=True)`, both phases |
| `account-check-on-release-only` | Check for root only on release. | Same, `started` |
| `account-check-on-start-only` | Check for root only on start. | Same, `release` |
| `dry-run-account-only` | Check for root only in dry-run. | `the hook acted for the user session (dry_run=False)`, start recorded on `started`, query and stop on `release` |
| `entry-bypassed` | Exit 0 instead of calling `main`. | `a VFIO Machine did not take the inhibitor` |
| `no-capture` | Omit `capture_output=True`. | `is-active did not capture text` |
| `no-text` | Omit `text=True`. | `is-active did not capture text` |
| `other-unit-asked` | Pass the bare domain to the query. | Query targeted `srv-01` instead of its unit |
| `constant-domain` | Always build the unit for `dev-01`. | Query for `srv-01` targeted `hyperlab-vfio-inhibit@dev-01.service` |
| `other-domain-stop` | Always stop the unit for `dev-01`. | `dev-02 release ran` a query for its own unit and a stop for `dev-01` |
| `other-domain-start` | Always start the unit for `dev-01`. | `dev-02 started ran` a start for `dev-01` |

This is software verification only. The desktop password check remains
a hardware check.

## Read qcow2 references before running disk tools

On 2026-12-21 each edit below to `tools/qcow2_header.py` was made
separately. Run `python tests/qcow2_header_contract.py HeaderContract`
or just the named method. Each change failed its indicated check.
Copying the saved file back and rerunning that check passed each time.
The tests create empty images in a temporary directory. Each CLI refusal
must return JSON and exit 2 within one second.

| Break | Red check in HeaderContract |
| --- | --- |
| Accept only version 3, or treat dirty as corrupt | `test_allowed` on version 2 or dirty lazy refcounts |
| Drop `O_NOFOLLOW` or `O_NONBLOCK`, or open the disk a second time | `test_one_regular_open` on the flags or call count |
| Ignore the descriptor type | `test_non_regular_descriptor` |
| Allow a redirected parent, accept a repeated path, or exit 0 on refusal | `test_refused_inputs` |
| Ignore magic, version, corruption, an unknown incompatible bit or the raw external flag | `test_header_fields` on the corresponding field |
| Remove only the incompatible bit 2 check | `test_header_fields` on a standalone header with bit 2 and no DATA extension |
| Ignore the DATA extension | `test_header_fields` on DATA after a padded extension with bit 2 clear |
| Allow duplicate extensions, a nonempty terminator, a truncated cluster or an extension overrun | `test_header_fields` |
| Allow an overlay without a plan, or ignore the exact backing bytes | `test_backing` on an unexpected overlay or a substituted name including a FIFO |
| Accept a standalone disk when a backing is required | `test_refused_inputs` |
| Ignore the backing format or allow it to be absent | `test_backing` on a changed or missing format extension |

### The callers check the input before opening it with a disk tool

On 2026-12-21 the following changes each failed the indicated method in
`python tests/qcow2_header_contract.py`. Each check passed again after
copying back the saved file. The task checks parse the nested YAML blocks
and render both lifecycle choices. The Workbench checks replace the disk
commands with a recorder and supply a copy with an external data file.

| Break | Red check |
| --- | --- |
| Move the disk header task below the chain inspection in guest validation | `RoleContract.test_disk_commands` on the task preceding info |
| Remove the independent disposable base check or reverse the resize lifecycle choice | `RoleContract.test_disk_commands` on the base path or backing argument |
| Remove the first resize gate, the gate just before growth or the gate before the final inspection | `RoleContract.test_disk_commands` on the corresponding input |
| Drop `-f qcow2` from resize or sealed base info, or give overlay creation `-F raw` | `RoleContract.test_disk_commands` on the format |
| Remove the source or staging check in service backup or restore, or the check on the committed restore | `RoleContract.test_disk_commands` on the unguarded conversion or check |
| Point the guest header tool at the image inspector | `RoleContract.test_defaults` |
| Skip the header check in image inspection, allow a raw format request or accept a null backing key | `CallerContract.test_image` on an early tool call or accepted metadata |
| Skip the service backup guard's check or accept a null backing key | `CallerContract.test_service` on an early tool call or the wrong refusal |
| Skip the source check in seal or derive | `CallerContract.test_workbench` records a conversion instead of zero calls |
| Skip the copy check in seal or derive | `CallerContract.test_workbench` reaches libguestfs |
| Remove the input format from Workbench conversion or guestfish | `CallerContract.test_python_formats` |

## Machine memory at managed start

On 2026-12-21 each of these changes failed its indicated check. Save the
file first, make one change, run the command below with the indicated
method, such as `python tests/guest_memory_start_contract.py Start.test_check_mode`,
then copy the saved file back and repeat the check. Each restored check
passed. All these tests were in one file until 2026-12-24.
The list that keeps them all has its own mutations, in "Every test of a
Machine's memory is in one of four files".

| Red check | Command |
| --- | --- |
| Every method of `Budget`, `Spec`, `Receipt`, `ReadBack`, `Loader` and `Reservations` | `python tests/guest_memory_contract.py` |
| `Start`: `test_check_mode`, `test_pending_expansion`, `test_invalid_read`, `test_linked_read`, `test_manual_confirmation`, `test_unconfirmed_reduction_only`, `test_receipt_must_record_auto`, `test_fixed_receipt_above_the_automatic_ceiling`, `test_confirmed_reconfiguration_resolves_again`, `test_confirmed_reconfiguration_records_the_request` | `python tests/guest_memory_start_contract.py` |
| `Start`: `test_shrink`, `test_reduction_names_its_cause`, `test_rollback`, `test_rollback_restores_the_captured_definition`, `test_rollback_readback_failed`, `test_rollback_file_restoration_failed`, `test_incomplete_rollback`, `test_stale_rollback_source`, `test_duplicate_host_policy`, `test_receipt_lost_after_commit`, `test_absence_clears_the_last_read`, `test_ambiguous_host_profile_report`, `test_duplicate_service_receipt` | `python tests/guest_memory_rollback_contract.py` |
| `Start`: `test_pressure_during_commit`, `test_explicit`, `test_fitting`, `test_oom`, `test_earlier_kill`, `test_old_kill_inside_the_attempt`, `test_no_journal_mark`, `test_killed_inside_the_start_command`, `test_start_command_refused`, `test_state_unreadable`, `test_state_query_failed`, `test_unrelated_kill` | `python tests/guest_memory_outcome_contract.py` |
| Every method of `Locked` | `python tests/guest_memory_outcome_contract.py` |

The profile check runs separately with
`python tests/static_contract.py`. Removing `host_headroom_mb` from the
profile proposal in `tools/hyperlabctl/hyperlabctl/hardware.py` also failed
`hw_profile_memory` in the hardware suite run by `python tests/hyperlabctl_contract.py`.

| Change to the host profile or `tools/guest_memory.py` | Red check |
| --- | --- |
| Remove Nitro's `host_headroom_mb` | Static contract for the complete memory policy and reviewed margin |
| Use total RAM in the live limit | `Budget.test_incident` gets 16 GiB |
| Omit headroom | `Budget.test_incident` gets 13 GiB and `Budget.test_floor` admits a Machine with too little available RAM |
| Omit the VFIO cost or charge the active guest twice | `Budget.test_explicit` at 11,161 or 11,160 MiB respectively |
| Omit the new QEMU process | `Budget.test_floor` admits the guest one MiB too early |
| Replace the ceiling or the remaining commitment budget with total RAM | `Budget.test_limits` loses the corresponding limit. Removing the budget also fails `Budget.test_promised` |
| Round up to GiB | `Budget.test_incident` |
| Always report `budget` as the deciding limit | `Budget.test_incident` and `Budget.test_limits` |
| Drop the suggested remedy | `Budget.test_explicit` and `Budget.test_floor` |
| Clamp an explicit request to available capacity | `Budget.test_explicit` |
| Discard the recorded ceiling or allow a different explicit size | `Budget.test_recorded` |
| Accept a second availability argument or allow repeated profile keys | `Budget.test_invalid_inputs` or `Budget.test_duplicate_policy` respectively |
| Use the sentence about programs on the host for every refusal | `Budget.test_promised` and `Budget.test_below_image_minimum` |
| Drop the sentence for a fixed size under the image minimum | `Budget.test_below_image_minimum` is told to close programs |
| Describe a recorded ceiling as a commitment | `Budget.test_below_image_minimum` |
| Offer a smaller size when the image minimum no longer fits | `Budget.test_floor` and `Budget.test_promised` |
| Print the negative remainder, or leave out what running virtual machines hold | `Budget.test_promised` |
| Skip the live limit under standard overcommit | `Budget.test_standard` resolves the 16 GiB ceiling |
| Charge the VFIO cost to a standard candidate | `Budget.test_standard` refuses 11,416 MiB and resolves 10 GiB |

The start fixtures exercise the guest tasks in a temporary directory.
They record command arguments and inspect the XML, state and lock files.

| Change to the guest tasks | Red check |
| --- | --- |
| Pass the cached free-memory fact, acquire a different capacity lock, or pass saved MiB as the original request | `Start.test_check_mode` sees 28,000 MiB, a failed locked read or a fixed-size refusal |
| Accept the first of two readings or follow a redirected input | `Start.test_invalid_read` or `Start.test_linked_read` |
| Run the start command during prediction | `Start.test_check_mode` records a start |
| Reverse the comparison that triggers offline redefinition | `Start.test_shrink` fails before the definition matches |
| Omit the fit check after redefinition | `Start.test_pressure_during_commit` starts despite the drop in available RAM |
| Suppress restoration of the committed state | `Start.test_rollback` retains 10 GiB after a failed transaction |
| Allow manual reconfiguration without the exact confirmation | `Start.test_manual_confirmation` passes the wrong name through the gate |
| Omit the libvirt reason, or decode escaped dashes as underscores | `Start.test_oom` loses the reason or the matching kill |
| Accept any domain name in the scope | `Start.test_unrelated_kill` attributes a different Machine's kill to this one |
| Reverse the release condition on the capacity lock | `Start.test_explicit` finds the lock after a refusal |
| Remove the sentence that announces a reduction, or name the new size twice | `Start.test_shrink`. Removing it also fails `Start.test_pressure_during_commit` |
| Blame available memory for every reduction | `Start.test_reduction_names_its_cause` |
| Predict the smaller size without naming the recorded one | `Start.test_check_mode` |
| Never pass the recorded size | `Start.test_shrink` grows back on the idle host and `Start.test_fitting` fails the allocation check |
| Pass the recorded size to the confirmed reconfiguration | `Start.test_confirmed_reconfiguration_resolves_again` stays at 10 GiB |
| Remove one condition of the unconfirmed reduction (automatic request, smaller size, capacity lock, same profile, same vCPUs) or admit another operation | The matching case of `Start.test_unconfirmed_reduction_only` reaches libvirt |
| Run the start command outside the diagnosed block, or decide from the wait's result | `Start.test_killed_inside_the_start_command` |
| Drop libvirt's own error from the report, or ignore a failed start command | `Start.test_start_command_refused` |
| Read the journal whatever the domain state says | `Start.test_state_unreadable` blames memory for a start whose state could not be read |
| Read the spec, manifest or profile with the plain YAML loader | `Spec.test_repeated_keys` plans a spec that asks for 16384 MiB and `auto` |
| Ask for the spec's `auto` when the receipt records a fixed size or no request | `Start.test_receipt_must_record_auto` and `Start.test_fixed_receipt_above_the_automatic_ceiling` reach the refused reduction |
| Drop the receipt's request from the unconfirmed gate | The two receipt cases of `Start.test_unconfirmed_reduction_only` reach libvirt |
| Let a reset write today's spec request into the receipt | `Receipt.test_reset_keeps_what_the_old_receipt_says` |
| Leave the request out of a confirmed reconfiguration's receipt | `Start.test_confirmed_reconfiguration_records_the_request` |
| Skip the refusal of a rollback source that differs from the inactive domain | `Start.test_stale_rollback_source` defines the stale memory, UUID or name |
| Claim a restoration without checking it | `Start.test_incomplete_rollback` reports the transaction as restored |
| Publish the final fit check as the sizing evidence | `Start.test_reduction_names_its_cause` loses `ceiling` after the start |
| Read the journal without the cursor taken before the start | `Start.test_earlier_kill` blames the previous attempt's kill |
| Add `--since=-1min` to the cursor read | `Start.test_oom`: journalctl refuses the pair, so no kill is found |
| Read the journal when no cursor was taken | `Start.test_no_journal_mark` |
| Search the journal for another pattern | `Start.test_oom` |
| Accept a state query that failed after printing shut off | `Start.test_state_query_failed` blames memory |

| Change to `tools/guest_memory.py` (third group) | Red check |
| --- | --- |
| Advise stopping a virtual machine when none is running | `Budget.test_promised_to_services_only` |
| Keep the last of two values for any option | `Budget.test_repeated_inputs` resolves 16 GiB with two recorded sizes |

The second group of rows in each table was added later the same
day, together with a replay of every earlier row whose target text had
changed. The third group, from the guest tasks' table onwards, was added
after that, when the receipt began to record the request; the journal
row about the one-minute window was rewritten because the cursor replaced
that window.

The fourth group, below, was added the same day. Each change was made in a
copy of `roles`, `tools`, `tests` and the variable files, and the indicated
method failed there, run with its command from the first table of this
section; the unchanged tree passes all of them. The static contract's row was made in
place, with the file saved first and copied back, and
`python tests/contract_mutations.py` failed and passed again. The rows of
the earlier groups that mention the rollback, the journal read, the
recorded size, the cached fact, the announcement and the fit check were
replayed on the new text and failed as before; the row about the start
refusal was rewritten, because the resolver now asks for a fixed receipt's
size instead of refusing after the fact.

| Change to `tools/guest_receipt.py` or the receipt tasks | Red check |
| --- | --- |
| Read the receipt with the plain YAML loader | `Loader.test_two_answers` reads `auto` or 16384, and `Locked.test_duplicate_receipt` reaches libvirt |
| Follow a link, or read a file of any size | `Loader.test_the_file_itself` |
| Accept any `memory_request` | `Loader.test_not_a_receipt` |
| Go on after the loader refused | `Locked.test_duplicate_receipt` loses the refusal that names the repeated key |
| Parse the receipt with `from_yaml` again in `main.yml` or `create.yml` | `Loader.test_only_this_loader_publishes_the_receipt`; for `main.yml` also `Locked.test_order` |
| Leave out the read under the Machine's lock, accept any receipt there, or adopt the new receipt instead of refusing | `Locked.test_receipt_replaced_before_the_lock` reduces a Machine whose receipt now records a fixed size |
| Publish no digest at the first read | `Locked.test_start_through_the_lock` refuses an unchanged receipt |

| Change to the host memory policy's path | Red check |
| --- | --- |
| Read the reviewed profile file with the plain YAML loader | `Budget.test_profile_file` and `Start.test_duplicate_host_policy` resolve with whichever margin is last |
| Stop handing the reviewed file to the resolver | `Start.test_duplicate_host_policy` |
| Accept a handed policy that differs from the file, or prefer it and never open the file | `Budget.test_profile_file` and `Start.test_duplicate_host_policy` |
| Follow a linked profile file, or accept a profile name without its file | `Budget.test_profile_file` |
| Load the static contract's files with the plain YAML loader | `ContractMutationTests.test_host_memory_policy_is_declared_once`: 0 then 3072 passes every static check |

| Change to the reduction, its rollback or its prediction | Red check |
| --- | --- |
| Leave the disk inventory out of the XML contract | `Start.test_stale_rollback_source` defines a domain with a second disk |
| Roll libvirt back to the managed file | `Start.test_rollback_restores_the_captured_definition` finds the managed XML as the definition |
| Count a failed read-back as a look | `Start.test_rollback_readback_failed` reports a restoration |
| Claim a restoration without the file comparison, or without the definition comparison | `Start.test_rollback_file_restoration_failed` or `Start.test_incomplete_rollback` |
| Skip the reduction's prerequisites in check mode | `Start.test_check_mode`, `Start.test_pending_expansion` and `Start.test_stale_rollback_source` predict a start the real run refuses |
| Commit the definition in check mode, recheck a size the prediction did not commit, or announce the prediction before the prerequisites | `Start.test_check_mode` |
| Count a receipt without the request as automatic | `Start.test_receipt_must_record_auto` and `Start.test_fixed_receipt_above_the_automatic_ceiling` |
| Leave the receipt's sentence out of the capacity refusal | The same two checks |
| Keep every journal entry after the cursor whatever its age, accept a stamp in the future, or widen the window to two minutes | `Start.test_old_kill_inside_the_attempt` |
| Ask the journal for plain lines | `Start.test_oom` finds no kill, because the read needs each entry's stamp |

| Change to what a start and a commit observe | Red check |
| --- | --- |
| Do not refuse a domain whose power state, read again under the locks, is no longer shut off | `Locked.test_started_meanwhile` reduces the Machine another start has just launched |
| Let the resolver size a candidate that the live reading counts as active | `Budget.test_candidate_active`, and `Locked.test_started_meanwhile` when only that reading shows it |
| Accept a missing receipt where a commit requires it | `Start.test_absence_clears_the_last_read`; `Start.test_receipt_lost_after_commit` loses the reason |
| Keep the facts of an earlier read when the receipt is gone | `Start.test_absence_clears_the_last_read` |
| Read the reconfigured receipt back without requiring it, or without comparing it with the committed one | `Start.test_receipt_lost_after_commit` |
| Read the host profile report keeping the last key, through a link, or with `from_yaml` in `memory.yml` | `Start.test_ambiguous_host_profile_report` |
| Read a service receipt keeping the last key | `Reservations.test_one_answer` and `Start.test_duplicate_service_receipt` |
| Read the reservation JSON keeping the last key | `Budget.test_duplicate_reservations` |
| Lose the reason a reservation was refused | `Start.test_duplicate_service_receipt` |
| Take and release no Machine lock for a start | `Locked.test_start_through_the_lock`: the second receipt read occurred without the Machine lock |
| Read a created receipt back without requiring it, without comparing its size, or expecting the spec's request after a reset | `Receipt.test_creation_records_the_request`, or `Receipt.test_reset_keeps_what_the_old_receipt_says` |
| Read an expanded receipt back without requiring it, or without comparing it with the committed one | `ReadBack.test_expansion_reads_back_its_receipt` |

## The host's clock is set by one time client

`roles/base/tasks/clock.yml`, and what a corrected clock could break
([problem](../problems/host-clock-was-never-set.md)): the operation record,
`OperationTracker.qml` and `ShellState.qml`. Run on 2026-12-20, each in its own
copy of the tree. The check is `python tests/host_clock_sync_contract.py` down
to `flow-undocumented`, `python tests/host_operation_lifecycle_contract.py` for
the three transitions, `python tests/host_operation_qml_contract.py` down to
`deadline-does-not-stop-proof`, and the `clock-step` scenario of
`tests/host_quickshell_runtime_contract.py` for the rest. All exit 0 on the
unbroken tree.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `not-enabled` | `enabled: true` is dropped. | `systemd-timesyncd is not enabled: the next boot has no time client` |
| `not-started` | `state: started` is dropped. | `systemd-timesyncd is not started: the clock waits for a reboot` |
| `described-when-applied` | Describe-only no longer needs check mode. | `a run that changes the host passed over a missing time client` |
| `check-run-asks-a-missing-unit` | Describe-only is always false. | `a check mode run without the unit did not only describe` |
| `other-client-ignored` | The unit is enabled whoever owns the clock. | `the profile here names another client: systemd-timesyncd started` |
| `any-client-accepted` | Any `time_client` value passes. | `a misspelt client was accepted` |
| `unknown-computer-gets-the-default` | A failed selection is only reported, and the default client is used. | `a named profile whose devices are absent was accepted` |
| `several-profiles-accepted` | `hardware_probe/tasks/select.yml` takes the first of several matches. | `two matching profiles that agree was accepted` |
| `absent-devices-accepted` | `select.yml` does not look for the devices of the selected profile. | `a named profile whose devices are absent was accepted` |
| `identity-case-kept` | PCI IDs are compared as the kernel prints them. | `a check mode run did not only preview` |
| `clock-tasks-not-run` | `roles/base/tasks/main.yml` does not import the clock tasks. | `the base role does not always run its clock tasks` |
| `import-tagged-never` | The import carries `tags: [never]`. | `the base role does not always run its clock tasks` |
| `task-tagged-never` | The task that enables the unit carries `tags: [never]`. | `a normal run of playbooks/foundation.yml skips the clock` |
| `role-tagged-never` | `foundation.yml` gives the base role `tags: [never]`. | `a normal run of playbooks/foundation.yml skips the clock` |
| `time-server-installed` | `lab_isolation` also installs `chrony`. | `roles/lab_isolation/tasks/main.yml names a time server: ['chrony']` |
| `guests-may-ask-the-host` | The isolation template accepts UDP 123 from each guest bridge. | `the isolation ruleset has a rule for NTP` |
| `flow-undocumented` | `docs/network-flows.md` loses the port of the flow. | `docs/network-flows.md does not name the host's time client flow` |
| `transition-on-the-wall-clock` | An operation transition takes `time.time()` alone. | `Refused: invalid-operation-record` |
| `success-on-the-wall-clock` | Only the transition to `succeeded` does. | `Refused: invalid-operation-record` |
| `transition-not-later` | A transition may carry the time of the one before. | `a transition is not later than the one before` |
| `reading-at-hand-verifies` | `fresh()` takes the reading that was at hand when the operation ended. | `a reading older than the end verified it after a clock step back` |
| `no-deadline-in-elapsed-time` | `late()` compares dates only. | `a clock step back kept the target busy past its minute` |
| `no-deadline-on-the-date` | `late()` counts only the time since the end was seen. | `late restart borrowed Running after the verification deadline` |
| `step-back-counts-as-time` | A step back is added to the elapsed time. | `a clock step back ended the verification early` |
| `future-finish-trusted` | A finish first seen with a date in the future counts as recent. | `a finish dated in the future was taken as a recent one` |
| `order-by-date` | The newer operation is the one created later, by its date. | `an operation took the result of one launched after a clock step back` |
| `deadline-does-not-stop-proof` | A fresh reading completes an operation past its deadline. | `a reading was taken as proof after the deadline` |
| `ages-on-the-wall-clock` | `clockNow()` returns the host's clock. | `a clock step back made a stale reading current again` |
| `tick-on-the-wall-clock` | The freshness timer takes `Date.now()`. | `ShellState reads the host's clock outside clockNow()` |
| `time-shown-uncorrected` | `observedText()` shows the shell's own clock. | `a reading after a clock step back shows the time before the correction` |
| `poll-bound-on-the-wall-clock` | `startPoll()` measures on the host's clock. | `a hung poll outlived its bound after a clock step back` |

All 31 were red. `deadline-does-not-stop-proof` was green at first: a
deadline that passes normally settles the operation before a reading can come.
It is red since the scenario in which the status bridge is silent while both
happen. The tracker as it was before the change is red with the same
diagnostic as `reading-at-hand-verifies`. `power-as-proof` and
`tracker-close-completed`, catalogued above for the same file, were run again
and stayed red. These observations are software verification only; that the
Nitro's clock is synchronized after a restart is the operator's check.

On 2026-12-22 `hardware_probe` began to refuse profiles that are not those of
its own checkout, so the clock contract gives each fake host a checkout of its
own. The ten mutations from `not-enabled` to `identity-case-kept` were made
again with those fixtures: all red, with the diagnostics above.

### An empty wired port does not stop the clock (2026-12-25)

The wired drop-in of `roles/base/tasks/clock.yml` and the wired file of
`bootstrap/installer`. The check is `check_wired` of
`tests/host_clock_sync_contract.py`, and for `drop-in-not-roots`
`check_wired_ownership`. The two installer breaks also turn
`bootstrap/tests/unit.bats` red (`configure_system sets HOOKS ...`, which reads
the file the installer writes). Each break in its own copy; the unbroken tree
passes.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `installer-setting-dropped` | The installer's wired file loses its `[Link]` section. | `a new computer without a cable is offline: the installer does not say otherwise` |
| `installer-plain-no` | The installer writes `RequiredForOnline=no`. | `the installer and the role write different settings` |
| `drop-in-without-section` | The drop-in is written without `[Link]`. | `after the apply an empty wired port still makes this computer offline` |
| `drop-in-plain-no` | The drop-in says `RequiredForOnline=no`. | `a computer with a cable would wait for the network until the timeout` |
| `written-without-the-wired-file` | The drop-in no longer needs the wired file. | `no wired file: the role wrote ['20-wired.network.d/50-custosphera-online.conf']` |
| `masked-file-extended` | A wired file that is a link to `/dev/null` counts. | `a masked wired file: the role wrote [...]` |
| `other-client-extended` | The drop-in is written whoever owns the clock. | `another client owns the clock: the role wrote [...]` |
| `networkd-restarted` | `systemctl restart systemd-networkd.service` instead of the reload. | `the clock tasks asked systemd for more than the clock` |
| `wired-link-reconfigured` | `networkctl reconfigure enp7s0` instead of the reload. | `the clock tasks asked systemd for more than the clock` |
| `reload-dropped` | networkd is never told to read its files. | `networkd was not told once to read its files` |
| `reload-only-on-a-changed-file` | Links that run without the drop-in are not looked at. | `after a refused reload the next apply does not ask again` |
| `reload-every-time` | The reload has no condition but an answering networkd. | `the second apply is not changed=0` |
| `reload-in-check-mode` | The reload runs in check mode too. | `a check mode run did not only describe the drop-in` |
| `silent-networkd-asked` | A networkd that does not answer is asked to reload. | `a stopped networkd was asked to reload, or got no drop-in` |
| `still-offline-not-said` | The last message is never shown. | `a later file requires the port: the role names [] as offline and routable` |
| `said-without-a-network` | The message does not need a routable link. | `no network at all: the role names [('usb0', '')] as offline and routable` |
| `partial-called-offline` | One online link no longer makes the computer online. | `one of two required ports is online: the role names [('usb0', 'wlan0')] as offline and routable` |
| `drop-in-not-roots` | The drop-in names no owner. | `the network configuration is not root's alone` |

All eighteen were red. `said-without-a-network` was green at first: the message
then names no routable link, and the check looked only for one that names it.
The fake `networkctl` follows networkd's rule as its
source and a run of the real program show it (the problem page has the
measurements); that the Nitro's clock is set is the check on that computer.

### The keyboard record on the shell's own clock (2026-12-23)

`ShellState.qml` reads the accent service's keyboard record, which is dated on
the host's clock. Each break in its own copy of the tree; the check is
`tests/host_quickshell_runtime_contract.py`, scenario `fullscreen-frame`, and
for the last two its check of the record's wiring. The unbroken tree passes.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `record-aged-on-the-host-clock` | The record's age is `nowSeconds - written_at` alone. | `a clock step back over a record nobody renews let the ring go` |
| `record-born-at-every-reading` | Every reading starts the age again from the date. | `a clock step back over a record nobody renews let the ring go` |
| `record-never-born-again` | Only the first record ever read starts an age. | `the keyboard reading lost its refusal or age` |
| `record-born-when-first-read` | A record is new when it is first read, however old its date. | `the keyboard reading lost its refusal or age` |
| `born-forgotten-when-missing` | A reading without the file forgets when the record was written. | `the same record, missing for one reading, let the ring go` |
| `future-record-believed` | A record dated later than now is taken. | `the keyboard reading lost its refusal or age` |
| `cue-marked-on-the-shell-clock` | The start of a cue is taken from `clockNow()`. | `the first record of a cue after a clock step back did not let the ring go` |
| `lock-marked-on-the-shell-clock` | The lock notice is taken from `clockNow()`. | `the first record after a lock and a clock step back did not let the ring go` |
| `record-read-on-the-shell-clock` | The file's handler compares the date with `clockNow()`. | `the shell does not take in the keyboard record [...] whatever reading it gives` |
| `record-date-read-directly` | The file's handler calls `Date.now()`. | `the shell does not take in the keyboard record [...] whatever reading it gives` |

The harness prints the failed check's source; the rows quote it with its
values. The scenario hands each reading its time by hand, so the last two
breaks leave it green, and only the wiring check turns red.

## The front page, the changelog days and the desktop images

`python tests/docs_contract.py` is the check. It keeps the changelog's days in
order and real, the documentation index and the development guide reachable
from the project page, the local links and `<img>` sources of `README.md` and
`CHANGELOG.md` real, and `docs/media/` down to the two small images that the
pages show, whole and with four different pages in the tour. Links and images
count only where a reader sees them, not in a comment, in code or in
preformatted HTML. It also runs `tools/docs/refresh-media` with a stand-in
renderer and encoder, and with an `install` or `mv` that fails, beside files
that are not its own, and twice at once. The commands of `README.md` are run in
bash, in a home with both checkouts and both settings files, with stand-ins
that record the folder, the arguments and the settings they were really given.
Each thing they need is then taken away in turn: no apply may follow. The
first-Machine rows (`route-check-dropped`, `route-private-image`,
`route-step-renamed`) read the links only. Save the file, apply one break, run
the check, restore the saved copy byte-for-byte and run it again. The rows of
the images and of the commands (`route-*`) and those of the index link
(`index-*`) were run on 2026-12-20 and the others on 2026-12-19, in copies of
the tree and without the release runbook rehearsal, which reads none of these
files; the whole check passed on the restored tree. `route-sh-block`,
`route-block-outside`, `route-fences-unchecked` and `refresh-no-second-look` were
run in the same way on 2026-12-22.

| Mutation | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- |
| `day-out-of-order` | Swap two days of `CHANGELOG.md`. | `changelog days are missing, repeated or not newest first` | Restored, OK. |
| `day-repeated` | Give one day a second heading. | The same message | Restored, OK. |
| `day-short` | Write a day as `2026-12-9`. | `changelog heading is not a day: ' 2026-12-9'` | Restored, OK. |
| `day-repeated-space` | Repeat a day with a space after it. | `changelog heading is not a day: ' 2026-12-15 '` | Restored, OK. |
| `day-impossible` | Write a day as `2026-13-45`. | `changelog heading is not a day: ' 2026-13-45'` | Restored, OK. |
| `earlier-work-moved` | Add a day below "Before 2026-12-07". | `the changelog does not end with '## Before 2026-12-07'` | Restored, OK. |
| `entry-without-kind` | Paste a line of the list this page replaced under a day, as the union merge does. | `changelog entry does not say what kind of change it is: '- Every pair of networks is blocked at the host.'` | Restored, OK. |
| `earlier-work-grows` | Paste twelve more lines under "Before 2026-12-07". | `the changelog's earlier work is over 60 lines` | Restored, OK. |
| `day-underlined-repeat` | Repeat an earlier day as an underlined heading. | `changelog line 73 underlines a heading; write it with ##` | Restored, OK. |
| `day-underlined-newer` | Underline a newer day below an older one. | The same message | Restored, OK. |
| `day-empty` | Give a day no entry. | `changelog day 2026-12-14 has no entry` | Restored, OK. |
| `day-in-comment` | Open a comment above a day. | `changelog line 72 hides text in a comment or a code block` | Restored, OK. |
| `day-in-code` | Open a code block above a day. | The same message | Restored, OK. |
| `entry-asterisk` | Add an entry without a kind as a `*` item. | `changelog line under 2026-12-14 is not part of an entry: '* Every pair of networks is blocked.'` | Restored, OK. |
| `entry-nested` | Nest a `*` item in an entry. | `changelog line under 2026-12-14 is not part of an entry: '  * two'` | Restored, OK. |
| `intro-heading` | Add a level-one heading above the first day. | `the changelog's introduction holds more than paragraphs: '# 2026-12-30'` | Restored, OK. |
| `account-step-unnamed` | The first commands of `README.md` no longer link the setup guide's account step. | `README commands do not name the account step they need` | Restored, OK. |
| `account-step-renamed` | Rename that step's heading in `evidence/SETUP.md`. | `evidence/SETUP.md lost the step 2b-...` | Restored, OK. |
| `route-literal-settings` | A command writes `'@$LAB_VARS'` in single quotes. | `README '## Start here': the preview runs [...]`, with `@$LAB_VARS` as the file name | Restored, OK. |
| `route-other-checkout` | The graphical update enters `~/hyperlab-ansible`. | `README '#### Installed with the graphical installer': the preview runs [...]` | Restored, OK. |
| `route-second-settings` | A second `export` names another settings file. | `README '#### Installed from the terminal': the preview runs [...]` | Restored, OK. |
| `route-no-settings-file` | A block no longer sets `LAB_VARS`. | `README '## Start here': the apply runs [...]`, with the file of the surrounding shell | Restored, OK. |
| `route-preflight-without-settings`, `route-check-without-settings`, `route-second-apply-without-settings` | One command of the terminal update drops the settings file. | `README '#### Installed from the terminal': the preview runs [...]`, or `the apply runs [...]` | Restored, OK. |
| `route-graphical-with-settings` | The preflight of the graphical route names a settings file it does not have. | `README '#### Installed with the graphical installer': the preview runs [...]` | Restored, OK. |
| `route-folder-not-required` | `cd` loses its `&&`. | `README '## Start here' without hyperlab-ansible: runs [...]` | Restored, OK. |
| `route-account-not-required` | The look at the installer's account file loses its `&&`. | `README '#### Installed with the graphical installer' without Custosphera: runs [...]` | Restored, OK. |
| `route-pull-not-required`, `route-preflight-not-required`, `route-first-apply-not-required` | `git pull`, the preflight or the first apply loses its `&&`. | The same message | Restored, OK. |
| `route-apply-without-preflight` | The apply block drops its own preflight. | `README '#### Installed with the graphical installer': the apply runs [...]` | Restored, OK. |
| `route-component-playbook` | The second apply runs `lab.yml`. | The same message | Restored, OK. |
| `route-one-block` | The preview and the apply are one block. | `README '#### Installed with the graphical installer' needs a preview and an apply, in two blocks` | Restored, OK. |
| `route-no-review` | The text between them no longer tells the reader when to stop. | `README '#### Installed with the graphical installer' does not ask the reader to check the preview before the apply` | Restored, OK. |
| `route-sh-block` | A block labelled `sh` with a bare apply follows the terminal update. | `README has a code block that is not one of its routes' bash blocks: [...]` | Restored, OK. |
| `route-block-outside` | The same block stands above the graphical update, in no route. | The same message | Restored, OK. |
| `route-fences-unchecked` | The check no longer looks at the other code blocks. | `README with an unchecked sh block before '#### Installed with the graphical installer' was accepted` | Restored, OK. |
| `route-check-dropped` | `README.md` no longer links the network check of the setup guide. | `README leads to the first Machine through [...]` | Restored, OK. |
| `route-private-image` | It links the top of the first-Machine page, which needs a private image. | The same message | Restored, OK. |
| `route-step-renamed` | Rename step 4 of the setup guide. | `evidence/SETUP.md lost the step 4-prepare-and-seal-images` | Restored, OK. |
| `development-unlinked` | `docs/README.md` no longer links `DEVELOPMENT.md`. | `development guide is not linked from the documentation index` | Restored, OK. |
| `index-unlinked` | `README.md` links the playbook map instead of `docs/README.md`. | `documentation index is not linked from README` | Restored, OK. |
| `index-in-comment` | The only link to the index is in a comment. | The same message; `performance_security_contract.py` says `the documentation index must stay reachable from README.md` | Restored, OK. |
| `index-in-code`, `index-in-inline-code` | The only link to the index is in a code block, or in inline code. | The same messages | Restored, OK. |
| `index-in-pre` | The only link to the index is in `<pre>...</pre>`. | The same messages | Restored, OK. |
| `index-in-split-by-code` | Inline code stands between `[Documentation]` and `(docs/README.md)`. | The same messages | Restored, OK. |
| `index-table-only` | Only the link of the table is left. | None: green, as it must be. A reader can still follow it. | Restored, OK. |
| `index-code-spans-dropped` | `visible_targets()` removes inline code without a mark. | ``visible links and images of '[`a/`](b.md) ...`` | Restored, OK. |
| `index-pre-shown` | `visible_targets()` reads `<pre>`. | `visible links and images of '<pre>...` | Restored, OK. |
| `index-html-block-shown` | `visible_targets()` reads Markdown in a block of HTML. | `visible links and images of '<div>...` | Restored, OK. |
| `links-in-comments` | `visible_targets()` reads comments. | `visible links and images of '<!-- [a](b.md)...` | Restored, OK. |
| `changelog-broken-link` | `CHANGELOG.md` links a page that does not exist. | `broken local link in CHANGELOG.md: docs/release-notes.md` | Restored, OK. |
| `logo-missing` | The `<img>` of `README.md` names a missing file. | `broken local link in README.md: tools/brand/logo.svg` | Restored, OK. |
| `media-at-limit` | Fill `tour.gif` up to exactly 600,000 bytes. | `docs/media/tour.gif is empty or not under 600 KB` | Restored, OK. |
| `media-empty` | Empty `tour.gif`. | The same message | Restored, OK. |
| `media-tour-cut` | Cut 200 bytes off the end of `tour.gif`. | `docs/media/tour.gif ends before its last block` | Restored, OK. |
| `media-page-cut` | Cut 200 bytes off the end of `machines.png`. | `docs/media/machines.png has a damaged chunk` | Restored, OK. |
| `media-same-page` | Encode `tour.gif` from four copies of one page. | `docs/media/tour.gif shows the same page twice` | Restored, OK. |
| `media-unshown` | `docs/README.md` no longer shows `machines.png`. | `docs/media/machines.png is on neither index page` | Restored, OK. |
| `media-as-link` | `machines.png` is linked, not shown. | The same message | Restored, OK. |
| `tour-as-link` | `tour.gif` is linked, not shown. | `docs/media/tour.gif is on neither index page` | Restored, OK. |
| `media-extra` | Add a third file to `docs/media/`. | `docs/media holds other files than tools/docs/refresh-media writes` | Restored, OK. |
| `refresh-limit-off-by-one` | `refresh-media` accepts exactly 600,000 bytes. | `refresh-media with 600000 bytes` | Restored, OK. |
| `refresh-no-limit` | It drops its upper size limit. | The same message | Restored, OK. |
| `refresh-empty-accepted` | It accepts an empty image. | `refresh-media with empty images` | Restored, OK. |
| `refresh-replaces-early` | It goes on after an image of the wrong size. | The same message | Restored, OK. |
| `refresh-no-rollback` | It does not note that a replacement began. | `refresh-media with a failed second mv left the wrong files` | Restored, OK. |
| `refresh-leaves-staging` | It does not remove its own folder. | `refresh-media with good images left the wrong files` | Restored, OK. |
| `refresh-shared-staging` | It stages in a folder with a fixed name, which somebody else has. | `refresh-media with files of somebody else left the wrong files` | Restored, OK. |
| `refresh-old-staging-names` | It stages as `.machines.png.new` and `.tour.gif.new`, as it did before. | `refresh-media with a failed second install left the wrong files` | Restored, OK. |
| `refresh-no-lock` | It does not wait for another run. | `a second refresh replaced images in the middle of the first` | Restored, OK. |
| `refresh-repeated-page` | The tour shows Machines twice. | `refresh-media with good images: frame 3 is not create` | Restored, OK. |
| `refresh-pages-swapped` | The tour swaps its first two pages. | `refresh-media with good images: frame 1 is not sfere` | Restored, OK. |
| `refresh-redirected-folder` | It does not compare `docs/media` with its real path. | `refresh-media with a redirected docs/media:` | Restored, OK. |
| `refresh-redirected-image` | It accepts a symlink in place of an image. | `refresh-media with a redirected image:` | Restored, OK. |
| `refresh-no-second-look` | It does not look at the destination again after the render. | `refresh-media with an image redirected during the render:` | Restored, OK. |
| `refresh-missing-image` | It does not test that both old images exist. | None: green. Setting the old image aside fails next, before anything is replaced. | Restored, OK. |

## A workstation Template on clean, and the written class table

The workstation row of `TEMPLATE_CLASSES` in
`tools/hyperlabctl/hyperlabctl/machine_factory.py`, and the class table of
[ADR 0029](../docs/adr/0029-template-review-gate.md). Run on 2026-12-23. The
check is `python tests/template_review_gate_contract.py`, with each of its
check functions run on its own, so that one red does not hide another; for
`workstation-takes-dirty`, `python tests/schema_mutations.py` as well. Both
exit 0 on the unbroken tree.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `workstation-loses-clean` | The code's workstation row is `{"dev"}` again. | `a workstation Template on clean was refused`, and `ADR 0029 allows a workstation Template on ['clean', 'dev'], the code on ['dev']` |
| `workstation-takes-dirty` | The code's workstation row gains `dirty`. | `expected a refusal mentioning 'a workstation Template cannot use the dirty network'`, the written table differs, and `test_a_workstation_template_never_takes_dirty` fails |
| `workstation-takes-services` | The code's workstation row gains `services`. | `expected a refusal mentioning 'a workstation Template cannot use the services network'`, and the written table differs |
| `workstation-takes-lab` | The code's workstation row gains `lab`. | `expected a refusal mentioning 'a workstation Template cannot use the lab network'`, and the written table differs |
| `written-row-back-to-dev` | The ADR's workstation row says `dev`. | `ADR 0029 allows a workstation Template on ['dev'], the code on ['clean', 'dev']` |
| `written-row-takes-lab` | The ADR's workstation row says `dev, clean, lab`. | `ADR 0029 allows a workstation Template on ['clean', 'dev', 'lab'], the code on ['clean', 'dev']` |
| `written-row-names-an-unknown-network` | The ADR's workstation row says `dev, clean, vault`. | `ADR 0029 names unknown networks for the workstation class: 'dev, clean, vault'` |
| `written-class-missing` | The ADR's workstation row is removed. | `ADR 0029 writes the classes ['disposable', 'gaming', 'server', 'services']` |
| `server-written-with-clean` | The ADR's server row gains `clean`. | `ADR 0029 allows a server Template on ['clean', 'dev', 'lab', 'services']` |
| `written-gaming-loses-one-network` | The ADR's gaming row says `clean, dirty, lab`, without "exactly one of". | `ADR 0029 and the code disagree on whether a gaming Template has exactly one network` |
| `written-workstation-claims-one-network` | The ADR's workstation row says `exactly one of dev, clean`. | `ADR 0029 and the code disagree on whether a workstation Template has exactly one network` |
| `gaming-takes-several-networks` | The code's gaming row loses `single_network`. | `expected a refusal mentioning 'exactly one network'`, and the written table differs |

All twelve were red, and the restored tree is green. These observations are
software verification only.
## A live provisioning is not a stopped one, and a removed domain is not provisioned

`check_card` and `check_without_domain` in
`tests/host_machine_provision_contract.py` hold the card and the inventory of
a scratch registry; the `machine-provisioning` and `machine-not-created`
scenarios of `tests/host_quickshell_runtime_contract.py` hold the pane, with
a stub that answers for a Machine without a domain as the real bridge does.
See [the problem note](../problems/running-provisioning-read-as-stopped.md).

Run on 2026-12-20, each break one edit in its own copy of the tree: the named
function or scenario alone, then the original file back and the same check
again. On 2026-12-23 the last five were added, and all were run again. Before
the change `check_card`, `check_without_domain` and
`machine-not-created` failed with the diagnostics of
`running-reads-incomplete`, `missing-still-unverified` and
`absent-machine-probed`.

| Mutation | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- |
| `suffix-stripped-without-flag` | `MachineTile.qml` strips `, running now` whatever the `running` flag says. | `provisioning card: "a malformed running flag is shown as a running provisioning, or its claim was hidden"` | Restored, OK. |
| `running-flag-truthy` | `MachineTile.qml` takes any truthy `running` as a live run. | `provisioning card: "a malformed running flag is shown as a running provisioning, or its claim was hidden"` | Restored, OK. |
| `running-reads-incomplete` | `MachineTile.qml` keeps `Provisioning incomplete:` for a live run. | `provisioning card: "a running provisioning does not read as running on the card"` | Restored, OK. |
| `running-in-warning-colour` | `MachineTile.qml` gives a live run the warning colour. | `provisioning card: "a running provisioning is not in the working colour"` | Restored, OK. |
| `colour-without-text` | `MachineTile.qml` colours by the flag alone, whatever the text became. | `provisioning card: "a malformed running reading is shown as work in progress"` | Restored, OK. |
| `receipt-before-state` | `commands/machine.py` reads the receipt without looking at the row's state. | `a Machine without a domain or a receipt reads {... 'text': 'Not verified yet' ...}` | Restored, OK. |
| `gone-domain-verified-only` | `without_domain` leaves a `finished` receipt as it reads. | `a finished receipt without its domain reads {... 'text': 'Provisioned' ...}` | Restored, OK. |
| `gone-domain-finished-only` | `without_domain` leaves a `verified` receipt as it reads. | `a verified receipt without its domain reads {... 'text': 'Provisioning verified 2026-12-20' ...}` | Restored, OK. |
| `missing-still-unverified` | `without_domain` leaves a missing receipt as it reads. | `a Machine without a domain or a receipt reads {... 'text': 'Not verified yet' ...}` | Restored, OK. |
| `unlisted-is-gone` | The row counts as gone whenever no runtime was read, a failed listing included. | `an unreadable runtime called the domain gone: {... 'text': 'Not created: its domain is gone' ...}` | Restored, OK. |
| `live-run-called-not-created` | `without_domain` rewrites every other reading as `Not created`. | `a failed creation no longer says where it stopped` | Restored, OK. |
| `pane-command-while-running` | `MachineContextPane.qml` computes a command during a live run. | `machine-provisioning: "Details do not read a running provisioning as running, or offer a command"` | Restored, OK. |
| `pane-running-incomplete` | Details keep `Provisioning incomplete:` for a live run. | `machine-provisioning: "Details do not read a running provisioning as running, or offer a command"` | Restored, OK. |
| `pane-window-dropped` | The **Open operation window** row of Details is never visible. | `machine-provisioning: "a running provisioning does not offer its operation window once"` | Restored, OK. |
| `pane-window-of-any-operation` | That row accepts any operation of the Machine as the provisioning. | `machine-provisioning: "a run started outside the shell offers a window it does not have"` | Restored, OK. |
| `pane-window-twice` | Activity offers the same window again. | `machine-provisioning: "a running provisioning does not offer its operation window once"` | Restored, OK. |
| `resume-without-start` | Details drop `Start NAME, then resume:`. | `machine-provisioning: "the resume command of a Machine that is shut off does not say to start it"` | Restored, OK. |
| `start-asked-of-running` | Details say it whatever the Machine's state. | `machine-provisioning: "a running Machine is told to start before it resumes"` | Restored, OK. |
| `start-asked-at-any-step` | Details say it above any command. | `machine-provisioning: "a run that starts again at step 1 asks for a started Machine"` | Restored, OK. |
| `absent-machine-probed` | `MachineStage.qml` asks the bridge about a Machine without a domain. | `machine-not-created: "the bridge was asked what a Machine without a domain supports"` | Restored, OK. |
| `absent-reason-unread` | `capabilityFor` in `ShellState.qml` does not look at the row's state. | `machine-not-created: "a row of a Machine without a domain does not say Not created"` | Restored, OK. |
| `connect-still-checking` | The Connect header keeps `Checking what this machine supports`. | `machine-not-created: "Connect does not say Not created"` | Restored, OK. |
| `shut-off-is-gone` | `commands/machine.py` calls the domain gone when it is listed but shut off. | `a finished receipt with a domain that is shut off reads {... 'text': 'Not created: its domain is gone' ...}` | Restored, OK. |
| `drift-is-gone` | It does so for a listed domain that is not the recorded one. | `a finished receipt with a domain that is configuration-drift reads {... 'text': 'Not created: its domain is gone' ...}` | Restored, OK. |
| `failed-check-keeps-command` | `without_domain` leaves a `verification-failed` receipt as it reads. | `a failed verification without its domain reads {... 'text': 'Provisioning incomplete: step 4 of 5 (Guest execution disabled)' ...}` | Restored, OK. |
| `failed-check-keeps-next` | `without_domain` drops the command and keeps `next`. | `a failed verification without its domain reads {... 'next': 'close-access'}` | Restored, OK. |
| `connect-ignores-old-inventory` | The Connect header says `Not created` from the row alone. | `machine-not-created: "Connect calls a Machine not created from an inventory that is not current"` | Restored, OK. |

These observations are software verification only. The colour and the words on
a real card during step 1 are the operator's check on Nitro.

## The parallel runner runs what verify.sh runs

`tools/verify_parallel.py`, checked by
`python tests/verify_parallel_parity_contract.py`, which exits 0 on the
unbroken tree. Run on 2026-12-23, each in its own copy of the tree.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `command-dropped` | One of the choices checks is not in the runner's list. | `only verify.sh runs python3 tools/choices/test_consistency.py` |
| `contracts-not-discovered` | Contracts are taken from a narrower pattern. | `the added tests/zz_added_contract.py was not run` |
| `stale-run-alone-name` | A name on the run-alone list is misspelt. | `the run-alone list names no check of this tree` |
| `cheap-checks-late` | The cheap checks go after the others. | `cheap checks wait for slower ones` |
| `slowest-last` | The order of the slow checks is reversed. | `the slowest contracts do not start first` |
| `green-after-a-failure` | The verdict ignores a failed check. | `ansible-lint failing: exited 0 and ended ['ALL GREEN` |
| `stops-at-the-first-failure` | The waiting checks are dropped after a failure. | `ansible-lint failing: the other checks did not all run` |
| `fewer-last-lines` | A failing check shows 24 lines. | `0i ansible-lint is not followed by its last 25 lines` |
| `level-0j-silent` | Level 0j reports only its result. | `a passing run shows [], not only what level 0j reports` |
| `program-not-found-passes` | A check whose program is not installed passes. | `python3 not installed: the runner exited 0` |
| `missing-judge-is-green` | The verdict ignores the missing judge. | `isolation switched off: the runner exited 0, verify.sh 1, expected 1` |
| `refused-password-skips-the-judge` | A refused password falls back to the partial run. | `three wrong passwords: only the runner runs ansible-playbook` |
| `one-more-sudo-call` | The runner calls `sudo -v` first. | `only the runner runs sudo -v` |
| `password-file-left` | The typed password's file is not removed when it was refused. | `three wrong passwords: a password file was left behind` |
| `password-kept-too-long` | The file is removed only at the end of the run. | `the typed password was still on disk after the render suite` |
| `render-suite-late` | After a typed password the cheap checks still start first. | `ruff check . started before the render suite, with the typed password on disk` |
| `terminal-passed-on` | A check without input of its own inherits the terminal. | `was given the terminal` |
| `wrong-directory` | The checks start in `/`. | `ruff check . starts in /, not in the checkout` |
| `one-temporary-directory` | Every check gets the same `ANSIBLE_LOCAL_TEMP`. | `two checks share one ANSIBLE_LOCAL_TEMP` |
| `fixed-display` | Every check gets `DISPLAY=:99`. | `was given display ':99', not ':7'` |
| `run-alone-ignored` | No check is treated as run-alone. | `a run-alone check ran beside another` |
| `one-at-a-time` | Only one check may run at a time. | `no two ordinary checks ran side by side` |
| `scene-limit-ignored` | Qt scenes may fill every slot. | `a scene past the limit starts` |
| `interrupted-checks-left` | An interrupted run does not stop its checks. | `an interrupted run left ruff check . running` |
| `hangup-not-ignored` | The runner handles a hangup that the caller ignores. | `an ignored hangup ended the run: exit 129` |

All 25 were red. This is software verification only.

One break stays green: a real name removed from the run-alone list. The
contract knows that every name on the list is a check, not which checks have a
time limit that a busy machine uses up. Such a check shows itself by failing
beside the others and passing by itself; its name then goes on the list, with
the reason.

## A Looking Glass checkout that is already right needs no network

`python tests/looking_glass_offline_checkout_contract.py` runs the role's own
checkout tasks against a scratch upstream that is then moved away. See
[the problem note](../problems/looking-glass-apply-needed-github.md).

Run on 2026-12-23, each break one edit of
`roles/looking_glass/tasks/main.yml` in its own copy of the role and the
contract; the unmodified copy was green in the same run. In the diagnostics,
"stopped at None" is an apply that went on with a wrong checkout.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `always-cloned` | The clone task loses its `when` (the role before the correction). | `an apply needs the upstream for a checkout that is already right: Clone Looking Glass at the pinned commit: Failed to download remote objects and refs` |
| `commit-unread` | The decision does not compare the commit. | `a pin that differs after the tenth digit: an apply without the upstream stopped at 'Refuse a checkout whose identity differs from the contract', not at the clone task` |
| `build-unread` | It does not compare the build name. | `a missing tag: an apply without the upstream stopped at 'Refuse a checkout whose identity differs from the contract', not at the clone task` |
| `origin-unread` | It does not compare the address of the origin. | `another origin: an apply without the upstream stopped at None, not at the clone task` |
| `changes-unread` | It ignores local changes. | `an edited source: an apply without the upstream stopped at None, not at the clone task` |
| `untracked-hidden` | `git status` gets `--untracked-files=no`. | `a file added inside a submodule: an apply without the upstream stopped at None, not at the clone task` |
| `submodules-unread` | It ignores the submodules. | `a missing submodule: an apply without the upstream stopped at None, not at the clone task` |
| `nested-unread` | `git submodule status` loses `--recursive`. | `a missing nested submodule: an apply without the upstream stopped at None, not at the clone task` |
| `failed-reading-ignored` | The decision does not look at the exit status of the commands. | `a submodule without its repository: an apply without the upstream stopped at None, not at the clone task` |
| `skipped-in-check-mode` | The reading loses `check_mode: false`. | `a check mode run needs the upstream for a checkout that is already right` |

These observations are software verification only.
## A domain's autostart is read in the words virsh uses

`tests/guest_autostart_contract.py` finds the two tasks of the guest role by
name and evaluates their expressions, conditions and message with Ansible's
`Templar`. See [the problem note](../problems/guest-autostart-was-never-read.md).

Run on 2026-12-23 with `python tests/guest_autostart_contract.py`: each break
is one edit in the working tree, then the saved file back and the same check
again. Before the change the contract failed on every row of cases 1 and 2,
on `3: both off, spec true` and on every row of case 4.

| Mutation | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- |
| `enable-back-to-yes` | `inspect.yml` looks for `yes` again in `guest_domain_autostart`. | `1: autostart on, spec false: expected refusal, got success` | Restored, OK. |
| `once-condition-dropped` | `validate.yml` loses the condition on `guest_domain_autostart_once`. | `2: once on, spec false: expected refusal, got success` | Restored, OK. |
| `readable-condition-dropped` | `validate.yml` loses the condition on `guest_domain_autostart_read`. | `4: Italian answer, spec false: expected refusal, got success` | Restored, OK. |
| `once-read-from-the-first-label` | `guest_domain_autostart_once` reads the `Autostart:` line. | `2: once on, spec false: expected refusal, got success` | Restored, OK. |
| `undefined-domain-read` | `guest_domain_autostart_once` ignores the return code of virsh. | `not defined: expected only false facts, got {... 'guest_domain_autostart_once': True ...}` | Restored, OK. |
| `command-for-the-user-session` | The message about a difference loses `-c qemu:///system`. | `1: autostart on, spec false: refused with the wrong words: ...` | Restored, OK. |

These observations are software verification only: no domain was marked.
## libvirt shuts the Machines down with the host

`tests/host_restart_contract.py` applies `roles/host_restart` unchanged in a
fixture: a `qemu.conf` in the shape of the packaged one, and a `libvirtd` and
a `systemctl` that only answer and log their arguments. Run on 2026-12-23,
each break in its own copy of the files, with the named function of the
contract alone. The seven functions exit 0 on the unbroken copy.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `saved-to-disk` | `auto_shutdown_try_save = "persistent"`. | `check_block` | `the block sets {'auto_shutdown_try_save': '"persistent"', ...}` |
| `marked-for-a-start` | `auto_shutdown_restore = 1`. | `check_block` | `the block sets {... 'auto_shutdown_restore': '1'}` |
| `never-forced-off` | The `auto_shutdown_poweroff` line is dropped. | `check_block` | `the block sets {...}` without that key |
| `floor-11.6.0` | The oldest accepted libvirt is 11.6.0. | `check_refused` | `older-minor was not refused with its reason` (12.4.9) |
| `enabled-guests-service` | An enabled `libvirt-guests.service` is accepted. | `check_refused` | `guests-enabled was not refused with its reason` |
| `active-guests-service` | An active one that is disabled is accepted. | `check_refused` | `guests-active was not refused with its reason` |
| `stray-setting-accepted` | The same settings outside the block are accepted. | `check_refused` | `stray-restore was not refused with its reason` |
| `stray-after-return-missed` | They are looked for only after a line feed. | `check_refused` | `stray-after-return was not refused with its reason` |
| `damaged-block-accepted` | Any set of marker lines is accepted. | `check_refused` | `two-blocks was not refused with its reason` |
| `written-before-the-checks` | The block is written before the version is read. | `check_refused` | `older-minor was not refused with its reason` (one task had changed) |
| `wait-unbounded` | The upper bound of the wait is dropped. | `check_refused` | `wait-too-long was not refused with its reason` |
| `redirected-file-followed` | The look at `qemu.conf` follows a link. | `check_redirected` | `a redirected qemu.conf was accepted` |
| `never-only-described` | Describe-only is always false. | `check_without_libvirt` | `a check mode run without libvirt does not say what an apply writes` |
| `described-when-applied` | Describe-only no longer needs check mode. | `check_without_libvirt` | `an apply passed over a missing libvirt` |
| `reads-skipped-in-check-mode` | The two commands lose `check_mode: false`. | `check_preview` | `a check mode run does not show the block` |
| `libvirt-restarted` | The role restarts `libvirtd.service`. | `check_apply` | `the role did more than look: [... 'restart libvirtd.service' ...]` |
| `guard-not-mounted` | The playbook runs the role without `brick_guard`. | `check_brick` | `the playbook does not run the role behind its guard` |

All seventeen were red. These observations are software verification only: that
libvirt asks a running Machine when a host really shuts down is not shown here.

## The installer knows the computer before it erases the disk

Each edit was made on its own in a disposable copy of the tree and the named
check was run there. Paths are short: `wizard` and `plan` are
`bootstrap/tools/installation_wizard.py` and `installation_plan.py`; `refusal` and `support` are
`bootstrap/tests/test_installation_refusal.py` and
`test_installation_support.py`; `contract` is
`tests/installer_hardware_contract.py`.

| Mutation | Edit | Red |
| --- | --- | --- |
| `button-opens-disk-step` | wizard: **Check again** calls `open_step` on the disk step | refusal: no button and no step reaches a disk |
| `button-goes-to-disk-step` | wizard: the same button calls `go`, which refuses; the computer is no longer read again | refusal: the same test, and checking again |
| `go-unguarded` | wizard: `go` opens the step it is asked for | refusal: five tests |
| `all-pages-built` | wizard: a refused computer still gets the pages of the steps | refusal: no button and no step |
| `begin-unguarded` | wizard: `begin_install` starts on a refused computer | refusal: no button and no step |
| `wipe-before-check` | wizard: the worker ignores the reading it takes before the wipe | refusal: the worker reads the computer again |
| `rescan-ignored` | wizard: a rescan that finds an unsupported computer changes no page | refusal: a rescan leaves the disk page |
| `page-denies-earlier-write` | wizard: an attempt that started to write is not remembered | refusal: the page does not deny an earlier attempt |
| `test-line-hidden`, `test-line-always` | wizard: the red line is never, or always, visible | refusal: the flag on every page; a supported laptop installs as before |
| `nitro-ids-hard-coded` | plan: the two Nitro IDs decide instead of the profiles | contract: the installer in a checkout |
| `probe-own-rule` | `select.yml`: a Jinja rule of its own | contract: `hardware_probe`; also `contract_mutations.py` |
| `medium-own-profiles` | `platform-files.py`: the medium gets a fixed Nitro profile | contract: the installer on the medium |
| `memory-minimum-drifts` | plan: 6 GiB instead of 8 | contract: the two memory minimums |
| `review-accepts` | plan: `review_bootstrap` ignores the support verdict | support: the review refuses; the interactive target is not given |
| `flag-any-value` | plan: any `custosphera.unsupported` counts | support: only the exact flag |
| `secure-boot-unknown-passes` | plan: only a Secure Boot that reads on is refused | support: every other reason |
| `unreadable-profiles-pass` | plan: profiles that cannot be read refuse nothing | support: a reading that failed |
| `repeated-device-passes` | plan: a device present twice is accepted | support: every other reason |
| `small-disk-passes` | plan: a disk below the minimum has no finding | support: the disk minimum |
| `normal-medium-has-flag` | `boot-entry.sh`: every medium starts with the flag | support: only the test medium |
| `image-without-platform-files` | `embed-payload.py`: check the two files and omit them from the image | Support finds no entry for the exported rule |
| `image-wrong-platform-bytes` | `embed-payload.py`: exchange the contents of the rule and profile files, keeping both names | Support reads the wrong bytes at the rule's offset |
| `platform-check-dropped` | `embed-payload.py`: a missing file is no longer refused by name | support: the image is not built without them, on every Python |

A further guard in the wizard's `advance` stayed green without it: `go` and
`begin_install` already stop everything it could open. It was removed instead
of being kept without a test that needs it.

These are software results. Which page a real laptop and another computer show
is the operator's check.

### Hardware policy inputs

The policy fixtures run in `bootstrap/tests/test_installation_policy.py`.
The hardware contract also checks each malformed YAML file against the
exporter, the checkout planner and the role under Ansible.

| Mutation | Edit | Red |
| --- | --- | --- |
| `file-link`, `parent-link` | Follow the final file or a directory in a policy path | The redirected checkout and live fixtures run the marker |
| `two-sources` | Prefer medium files when a checkout is present too | The ambiguous fixture runs the marker |
| `policy-override` | Let the test flag replace an unreadable policy | The policy fixtures find the machine installable |
| `json-duplicates`, `yaml-duplicates` | Decode with the default last-key-wins behaviour | The live fixture or the hardware contract accepts the substituted pair |
| `ansible-last-key` | Check only the mapping Ansible already decoded | The probe alone accepts the modified pair |
| `one-id`, `repeated-id` | Accept one ID or the same ID twice | The hardware contract recognises the laptop without audio |
| `bad-passthrough`, `untyped-passthrough` | Ignore IDs alongside disabled passthrough or accept a string as the boolean | The hardware contract accepts a damaged policy |
| `dirty-policy` | Omit the bundle argument in the build | The build fixture accepts an unpublished profile or runs the altered rule |

### Refusal actions and the visible warning

| Mutation | Edit | Red |
| --- | --- | --- |
| `missing-device-command` | Run a recorded encryption command on **Check again** only for a missing Nitro device | Refusal fails immediately on both partial buses |
| `no-red-class`, `progress-no-red` | Remove the red class from the label everywhere or only on the installation page | Refusal inspects the visible label on every step |

After the summary started keeping the confirmed plan, `begin-unguarded`
initially stayed green. The navigation loop had already cleared the disk
selection and the form itself stopped the call. With a complete form and
a stale confirmation supplied again before that call, removing the guard
turned the test red on all three buses. Restoring it turned the test green.

### What the disk confirmation covers

The wizard fixtures use an existing table and a second large internal disk.
Each change below failed its named check in a disposable copy. The same
check passed again after restoring the file.

| Mutation | Edit | Red |
| --- | --- | --- |
| `fresh-instead-of-confirmed` | Compare the fresh disk with itself | Refusal records writes on changed capacity, partition layout or attachment |
| `late-confirmation` | Capture the disk when ticking the box after the summary is displayed | Refusal detects a replacement between display and click |
| `stale-message` | Omit the instruction to confirm again after a disk change | Refusal checks the Italian recovery message |
| `retry-same-path` | Keep the disk path on retry | Refusal expects a new selection |
| `erase-any-finding` | Waive all findings on a confirmed occupied disk | Support exercises the erase review with mounted, external, undersized and unknown targets |
| `no-attachment`, `no-efi-layout` | Allow unknown attachment or unreadable partition size | Refusal can confirm a disk in test mode |
| `last-listing`, `last-listing-partition` | Ignore the final listing or compare only its first row | Refusal sees a replacement wiped or the runner accepts changed partitions |
| `post-wipe-substitution` | Accept a different attachment after wiping | Refusal records a bootstrap start on the replacement |
| `usb-internal`, `unknown-disk-flags` | Count USB storage or unknown writable and removable flags | Support accepts a small internal disk beside a large ineligible one |
| `boot-disk` | Ignore the boot disk reported by the mount lookup | Refusal opens the welcome page for a large boot disk and a small internal one |

The first `late-confirmation` edit stayed green. The last listing in the
fixture still reported the old attachment, which caught the replacement
later. After making the replacement persist through that listing and
checking that no wipe was attempted, the same edit turned red.

### Firmware, PCI and test mode

| Mutation | Edit | Red |
| --- | --- | --- |
| `accept-32`, `boot-reversed` | Ignore firmware width or report Secure Boot on as ready | Support requires 64-bit UEFI and consistent installation readiness |
| `pci-prefix`, `pci-skip` | Ignore the hex prefix or omit unreadable devices | Refusal accepts the otherwise complete Nitro bus |
| `waive-everything`, `waive-esp` | Let the flag excuse missing inputs or a disk no larger than the EFI partition | Support finds an installable test machine |
| `flag-in-quote` | Match a whitespace-delimited substring anywhere | Support activates the flag inside a quoted value |
| `rounded-memory`, `rounded-disk`, `small-tag` | Round up 8191 MiB or a disk just below 120 GB, or label it as needing inspection | Refusal checks the values and the small-disk explanation |

### The last listing as the real tool prints it

`run` is `bootstrap/tools/installation_run.py` and its test file. The real
listing tests run this system's `lsblk` over a sysfs tree in which only the
whole disk has `diskseq`.

| Mutation | Edit | Red |
| --- | --- | --- |
| `partition-needs-own-number` | run: a partition row without a number is refused, as before | run: the attachment number comes from the whole disk |
| `disk-number-not-required` | run: the disk's own row may lack the number too | run: the last listing, `disk without a number` |
| `number-type-loose` | run: the number is compared without its type | run: a boolean stands for the first disk of a boot |
| `partition-any-parent` | run: the parent of a partition row is not compared | run: a partition of another disk, numbered or not |
| `mounted-ignored` | run: a mounted row is listed like an idle one | run: the wipe requires an idle disk |
| `listing-without-bytes`, `listing-as-tree` | run: sizes in human units, or partitions nested under the disk | run: the real listing of a partitioned disk reaches the wipe |
| `real-listing-ignored` | run: the listing is read and not compared | run: the real listing of a replaced disk stops before the wipe |

`last-listing` and `last-listing-partition` above were made again on the
typed listing and failed the same two checks.

### Computers refused by mistake or never tried

| Mutation | Edit | Red |
| --- | --- | --- |
| `pci-narrow-domain` | plan: a PCI address has a domain of exactly four digits | contract: the installer in a checkout loses the Nitro whose audio function sits in domain `10000` |
| `sata-dropped`, `ata-dropped` | plan: one internal bus is no longer named | support: only confirmed internal disks count, for that transport |
| `ambiguous-words-deleted`, `architecture-words-deleted` | wizard: a reason loses its words in both languages | refusal: every reason has words in both languages |
| `reason-without-a-case` | plan: a reason is given under a new id | refusal: the same test, which reads the ids from the planner's source |
| `extra-vars-profiles-accepted` | rule: the loaded profiles and the file are each checked, and not compared | contract: profiles from extra variables select a laptop |
| `build-out-unresolved` | `build`: the output directory is passed on as it was spelled | policy: the build with `sub/../` or a linked parent stops at "Redirected" |

### A scan that answers on the summary

| Mutation | Edit | Red |
| --- | --- | --- |
| `rescan-leaves-summary` | wizard: the answer leaves the open summary as it is | refusal: the box stays ticked while the confirmation is gone |
| `summary-keeps-stale-tick` | wizard: the summary is drawn again and the confirmation kept | refusal: a disk found busy keeps its tick |
| `rescan-redraws-any-page` | wizard: the answer opens the summary whatever page is shown | refusal: the finished page is replaced |

### The platform's battery runs the installer's tests

The two image mutations above also failed the platform contract in a copy
without Git history or installer artwork. The portable test supplies empty
firmware archives so the image writer can run on Python versions without
zstd support. It reads both files back from the SquashFS pseudo file and
compares their bytes with the export. The separate test with compressed
firmware still runs on Python 3.14 and later in the installer suite.

| Mutation | Edit | Red |
| --- | --- | --- |
| `go-unguarded` | wizard: as in the first table | `tests/installer_refusal_contract.py`: the installer's tests failed |
| `required-test-renamed` | refusal: the test that presses every button gets another name | the same contract: a required test did not run to a pass |

After the typed listing replaced the raw one, the mutations of "What the
disk confirmation covers" and "Firmware, PCI and test mode" were made again
in a copy of the tree, with `button-opens-disk-step`, `begin-unguarded`,
`no-red-class`, `progress-no-red`, `nitro-ids-hard-coded` and
`dirty-policy`. Each failed its check and passed when restored.

### Guards that had no check of their own

Made on 2026-12-21, after main was merged in. Each edit was made in a
disposable copy of the installer, the probe role and the two root contracts;
the named check passed there before the edit and after it was undone.

| Mutation | Edit | Red |
| --- | --- | --- |
| `busy-disk-counts` | plan: every internal disk counts toward the minimum, in use or not | support: a disk that cannot be erased now does not meet the minimum |
| `planner-second-name` | plan: `policy_bytes` accepts a policy file that has two names | policy: a file with a second name never runs or exports |
| `probe-second-name`, `probe-follows-link` | rule: `reviewed_host_profiles` drops the link count, or the comparison with the resolved path | contract: the probe accepts the twice-named or linked `hardware.yml` that the planner refuses |
| `flag-waives-uefi` | plan: `no_uefi` joins the reasons the test flag waives | refusal: the flag does not open a computer started without UEFI |
| `no-parser-is-unknown-computer` | plan: a policy that cannot be read becomes an empty list of matches | support: a checkout without a YAML parser supports no computer |

The policy suite has one test that bundles HEAD, which a copy without
history fails by itself, so `planner-second-name` was judged by its own
test alone. `button-opens-disk-step`, `nitro-ids-hard-coded` and
`go-unguarded` were made again on the merged tree: the first two failed
the refusal test and the hardware contract as before, the third failed
`tests/installer_refusal_contract.py`.

### The title of the refusal page

| Mutation | Edit | Red |
| --- | --- | --- |
| `title-always-blames` | wizard: the page always says the computer is not supported | refusal: the title blames the computer only for what it lacks, on each of the seven failed readings |
| `title-never-blames` | wizard: the page never says it | refusal: the page says what is missing and what to do |
| `title-any-reading` | wizard: one failed reading among the reasons is enough for the other title | refusal: the title test, on a missing device beside an unread disk |
| `busy-disk-blames` | wizard: `disk_unknown` is taken out of the failed readings | refusal: the title test, on a laptop without a free disk |

### Late answers, room for the system and the boot entry

Made on 2026-12-21 after the second review of that day, each on a copy of
the file kept aside; the named check passed before the edit and after the
copy was put back.

| Mutation | Edit | Red |
| --- | --- | --- |
| `pending-scan-starts-install` | wizard: the summary does not wait for the newest scan | refusal: the install waits for the scan it asked for |
| `stale-answer-applied` | wizard: an answer older than the newest scan is applied | refusal: a scan that started before the install cannot replace the last page |
| `scan-starts-while-installing` | wizard: a scan may start during an installation | refusal: an older scan cannot interrupt a running installation |
| `late-answer-during-install` | wizard: an answer that arrives during an installation is applied | refusal: a scan answering during the installation is dropped even if not waited for |
| `retry-opens-at-once` | wizard: Retry opens the disk page before the new scan answers | refusal: retry opens no disk page before the computer is read again |
| `worker-keeps-reading` | wizard: the failure page drops the worker's reading | the same retry test: a disk stays eligible on a computer found unsupported |
| `warning-hidden-on-refusal` | wizard: the refusal page hides the red test line | refusal: a refusal with the flag still shows the warning |
| `room-is-efi-only` | plan: a disk one byte above the EFI partition has room | support: room for the system is never waived; refusal: a disk without room for the system is never erased |
| `repeat-only-complete` | plan: a repeat is reported only in a complete match | support: a repeated device is not hidden by a missing one; refusal: the same with the flag |
| `conversion-as-clean-install` | plan: a conversion is judged as a clean installation | support: the clean install rules are not applied to a conversion |
| `probe-reads-by-name` | rule: `reviewed_host_profiles` reads the file by name | contract: the probe accepts a linked `hardware.yml` the planner refuses |
| `probe-reader-follows-links` | rule: its `policy_bytes` follows a linked directory | contract: the planner and the probe read policy files differently |
| `entry-flag-inherited`, `entry-shape-unchecked` | `boot-entry.sh`: an entry that already names the flag, or has two options lines, is accepted | support: an entry that is flagged or ambiguous is refused |
| `build-drops-mode` | `build`: the last argument does not reach `boot-entry.sh` | support: the build hands its mode to the boot entry |
| `notes-step-swapped` | `bootstrap/README.md`: two steps swapped | refusal: the notes list the steps in the order the sidebar shows |

### Changed disks, emptied secrets and policy read once

Made on 2026-12-21 after the third review of that day, each on a copy of
the file kept aside; the named check passed before the edit and after the
copy was put back.

| Mutation | Edit | Red |
| --- | --- | --- |
| `chosen-disk-by-path` | wizard: a rescan keeps the choice while the path is still listed | refusal: a disk replaced at the same path is chosen again; a rescan that finds the disk busy drops the tick too |
| `failed-scan-ignored`, `failed-scan-lists-old-disks` | wizard: a failed rescan keeps the choice, or still lists the earlier disks | refusal: a disk scan that fails drops the choice until one succeeds |
| `refusal-keeps-secrets` | wizard: the refusal page keeps the passwords | refusal: a refusal forgets the passwords typed before it |
| `install-keeps-fields` | wizard: an installation empties the answers but not their fields | refusal: retry asks for the passwords again |
| `terminal-override-silent` | plan: no TEST MODE line on stderr | support: the terminal route says when the flag waived the checks |
| `review-hides-waiver` | plan: the review lists nothing as waived | the same test |
| `filter-reads-rule-by-name` | probe filter: reads the rule by name | contract: a substituted rule behind a link runs |
| `filter-keeps-own-rule` | probe filter: defines a matching function of its own | contract: the probe's filter defines more than the loader |
| `review-hardcodes-nitro-gpu` | plan: the disk review asks for the original Nitro GPU when the profile is `nitro-3060` | contract: the installer answers "inconsistent" where the probe names the replaced profile (green before contract 4 compared the review) |
| `embed-unchecked-staged` | image writer: embeds staged policy files without comparing them | support: the image refuses a policy changed after the export |
| `embed-reads-staged-by-name` | image writer: reads staged files by name, following links | the same test, linked file and linked directory |
| `embed-trusts-the-checkout` | export: derives the policy from the checkout, not the bundle | the same test, checkout and staged files changed together (green until that case was added) |
| `repeat-of-any-laptop` | plan: repeats of every laptop count beside a complete match | support: a complete laptop is judged on its own devices |
| `notes-retype-everywhere`, `notes-firmware-uefi-only` | `bootstrap/README.md` and the threat model: the old confirmation and firmware sentences | refusal: the notes tell each route how the erase is confirmed; the notes say where Secure Boot is required |

### The guard before the wipe, whole bundles and unambiguous readings

Made on 2026-12-22, each in a disposable copy of the tree; the named check
passed there before the edit and after it was undone. `run`, `export` and
`installer` are `bootstrap/tools/installation_run.py`,
`bootstrap/iso/live-installer/platform-files.py` and `bootstrap/installer`.

| Mutation | Edit | Red |
| --- | --- | --- |
| `guard-not-asked` | wizard: the worker does not ask the bootstrap's guard | refusal: a target the bootstrap would refuse is never erased |
| `guard-exit-ignored`, `guard-dry-answer` | run: the guard's exit status is ignored; installer: `--check-idle` always answers 0 | the same test |
| `guard-commands-hidden` | wizard: the failure page leaves out the commands that release the target | the same test |
| `guard-cannot-run-passes` | run: a guard that cannot be run counts as idle | refusal: a guard that cannot run is a refusal |
| `failure-releases` | wizard: a failed bootstrap is followed by the release again | refusal: a failed bootstrap releases its own work |
| `bundle-not-imported` | export: clones the builder's repository instead of the bundle | support: a bundle that cannot be cloned is refused twice |
| `export-skips-bundle` | export: the bundle argument is ignored | the same test |
| `plan-last-key-wins`, `layout-last-key-wins` | plan: storage readings, or the layout alone, keep the last of two equal keys | support: a repeated key is no reading |
| `listing-last-key-wins`, `listing-names-repeat` | run: the last listing keeps the last of two equal keys, or may name a device twice | run: the last listing must still match every confirmed device |
| `esp-last-key-wins` | run: the boot entry's partition listing keeps the last of two equal keys | run: a partition listing with a repeated key is not read |
| `tree-paths-repeat`, `tree-partitions-repeat` | plan: any path, or a partition's, may appear twice in the tree | support: a device listed twice is no reading |
| `tree-no-mapping-repeats` | plan: a mapping over two disks counts as a repeat too | run: a mapping over two disks is read and leaves both in use |
| `waiver-of-computer-only`, `waiver-listed-twice` | plan: the review omits the reviewed disk's own waiver, or adds it beside the computer's | support: the review names the waiver of the disk it reviews |
| `page-promises-it`, `page-promises-en`, `leave-promises` | wizard: the refusal page says again that the data is as it was, or offers the way back to the previous system | refusal: a refusal after a restart promises nothing about earlier writes |
| `entry-hardcodes-nitro-gpu`, `worker-hardcodes-nitro-gpu` | wizard: the entry decision, or the worker before the wipe, asks for the original Nitro GPU when the profile is `nitro-3060` | contract: the installer answers "inconsistent" for the replaced profile (green before contract 4 drove the wizard) |
| `minimum-needs-layout` | plan: the disk minimum is skipped when the EFI size is unknown | plan test: an unavailable bootstrap layout keeps capacity unknown, on the small disk |

`tree-partitions-repeat` and `tree-no-mapping-repeats` were made again after
the rule let a cache repeat, with the same results.

| Mutation | Edit | Red |
| --- | --- | --- |
| `cache-refused` | plan: a device of type "disk" may not repeat below two disks, as before | support: a cache over two disks leaves a third readable; run: the same over the real `lsblk` |
| `cache-read-two-ways` | plan: the repeats of a device may differ | support: the same test |
| `same-parent-repeats` | plan: a device may repeat below one parent | support: a device listed twice is no reading |
| `default-guard-idle`, `default-wipe-nothing` | wizard: without an injected guard, or wipe, it uses one that does nothing | refusal: the installer on the stick asks that guard (green before that test) |

An extra `git fsck` after the clone stayed green when it was removed: the
clone itself refuses a missing revision and a missing file. It was dropped,
and the bundle that lacks one file joined the test.

### The exit after the last event

Made on 2026-12-22 in a copy of `bootstrap/`; the execution tests of
`test_installation_run` passed there before each edit and after it was
undone.

| Mutation | Edit | Red |
| --- | --- | --- |
| `exit-overtakes-events` | run: the exit is reported without waiting for the event reader | run: the exit is reported after everything the bootstrap said, for both exit codes |
| `exit-waits-for-open-descriptor` | run: the wait for the event reader has no limit | run: a descriptor left open does not hold the exit back |
## The personal profile and its playbook

The `personal` profile in `roles/guest_desktop_hyprland/defaults/main.yml` and
`playbooks/guest-arch-personal.yml`. Run on 2026-12-23, each break in its own
copy of the tree. The checks are `python tests/workstation_guest_contract.py`
for the playbook and `python tests/guest_workspace_shell_contract.py` for the
profile. Both exit 0 on the unbroken tree.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `personal-gains-ide` | The playbook also applies `dev_ide`. | `guest-arch-personal is not the base workstation` |
| `personal-gains-zen` | The playbook sets `workstation_kernel_profile: arch-zen`. | `guest-arch-personal sets more than its profile` |
| `personal-wrong-profile` | The playbook selects `gaming-clean`. | `guest-arch-personal sets more than its profile` |
| `personal-pre-tasks` | The playbook installs `gcc` in `pre_tasks`. | `guest-arch-personal carries more than roles` |
| `kernel-default-zen` | The kernel role's default profile is `arch-zen`. | `a playbook that names no kernel leaves the stock one: arch-zen` |
| `personal-dev-tool` | The profile installs `git`. | `personal brings ['git'] to a personal guest` |
| `base-dev-tool` | The base list installs `git`. | `the base list brings ['git'] to a personal guest` |
| `base-containers` | The base list installs `podman`. | `the base list brings ['podman'] to a personal guest` |
| `personal-store-client` | The profile installs `steam`. | `personal brings ['steam'] to a personal guest` |
| `base-store-client` | The base list installs `flatpak`. | `the base list brings ['flatpak'] to a personal guest` |
| `personal-loses-keepassxc` | The profile installs only `firefox`. | `the personal packages changed without review: ['firefox']` |
| `personal-gains-containers` | The profile installs `podman`. | `personal brings ['podman'] to a personal guest` |
| `personal-flatpaks` | The profile names the Heroic flatpak. | `personal must not install store apps` |
| `personal-multilib` | The profile sets `multilib: true`. | `personal must not enable multilib` |
| `personal-dev-wallpaper` | The wallpaper is `images/dev/02.png`. | `personal does not wear the clean identity: its wallpaper is images/dev/02.png` |
| `personal-dev-theme` | The theme is `hyperlab-workstation`. | `personal does not wear the clean identity: its theme is hyperlab-workstation` |
| `personal-eleven-desks` | The profile has eleven Desks. | `personal must define one to nine Desks` |

All seventeen were red, and the restored copies are green. These observations are
software verification only.

## The Template review gate opens the networks, not the GPU ceiling

On 2026-12-23 each change below was made separately in a copy of the
repository. The first eleven are in
`tools/hyperlabctl/hyperlabctl/machine_factory.py` and turn
`python tests/template_review_gate_contract.py` red. The next two, made on
2026-12-24, turn the same contract red: one is in `CHANGELOG.md`, the other
in the contract's own reading of that page. The last one is in
`tests/schema_validate.py` and turns
`python tests/schema_mutations.py -k widen_past` red. Each time the saved
text was put back and the same command exited 0.

`changelog-closed-sentence-back` is what a merge of main did twice to this
change: `CHANGELOG.md` is merged with `merge=union`, which reports no
conflict and keeps both sides, so the sentence this change had taken out of
an older entry came back under the new one.

The section "A workstation Template on clean, and the written class table"
was run before this change. Two of its breaks, `workstation-takes-dirty` and
`workstation-takes-services`, are now what the gate allows, and
`test_a_template_cannot_widen_past_its_image` has replaced the schema test it
names.

| Mutation | Break | Observed failure |
| --- | --- | --- |
| `services-lifts-ceiling` | Put back `and "services" not in networks` in the ceiling rule. | `expected a refusal mentioning 'GPU profile clean is above the class of every network this Template offers', got []` |
| `ceiling-dropped` | Never apply the ceiling rule. | The same refusal is missing for a workstation on `dev` alone. |
| `services-ranked-lowest` | Treat a Template that offers only `services` as rank 0. | `a services Template's GPU profiles are its own review, not a rung` |
| `ceiling-takes-lowest` | Compare a profile with the lowest ranked network offered, not the highest. | `a VFIO workstation on clean and dev was refused a profile under its ceiling` |
| `services-closes-the-gpu` | Next to a ranked network, `services` allows no GPU profile. | `a VFIO workstation on clean and services was refused the clean profile` |
| `workstation-dev-only` | Set the workstation row back to `{"dev"}`. | `a valid standard workstation Template was refused` |
| `workstation-lab` | Give the workstation row `lab`. | `expected a refusal mentioning 'a workstation Template cannot use the lab network', got []` |
| `server-old-networks` | Set the server row back to `{"dev", "services", "lab"}`. | `a valid server Template was refused` |
| `disposable-old-networks` | Set the disposable row back to `{"dirty", "lab"}`. | `a valid disposable Template was refused` |
| `server-vfio` | Give the server row the `vfio` device. | `expected a refusal mentioning 'a server Template cannot offer the vfio device'` |
| `catalogue-ignores-class` | The catalogue ignores the problems the gate reports. | `the catalogue accepted a Template outside its class: 'VFIO Template enables no GPU handoff profile'`. A later check still refuses this Template, but not for its class. |
| `changelog-closed-sentence-back` | Put "dirty, services and lab networks stay closed to workstations." back in the changelog. | `the changelog says the dirty network is closed to a workstation Template, the code allows it; the changelog says the services network is closed to a workstation Template, the code allows it` |
| `closed-claims-uncompared` | The contract no longer compares the networks the changelog calls closed with the table. | `a false sentence about closed networks was not found: []` |
| `image-bound-dropped` | The validator no longer compares a Template's networks with its image's. | `mutation unexpectedly passed` |
## The disposable browser image recipe

On 2026-12-21 each change below failed the named check of
`python tests/guest_disposable_browser_contract.py`, which runs every check
and names each one that fails; the contract passed again after the saved
file was copied back. The template ready break also fails
`python tests/schema_validate.py`.

| Break | Red check |
| --- | --- |
| `guest_disposable_browser_uid: 1000` in the role defaults | `3 leftover scan` (the Workbench would remove the account) and `2 account` |
| `status: ready` in `templates/browser-disposable.yml` | `4 template draft`; `schema_validate.py` |
| `user = "greeter"` in the greetd configuration template | `2 greetd session` |
| `groups: wheel` on the browser account | `2 account` |
| Drop the check-mode guard of `Enable greetd` | `1 check-mode fixture` |
| Drop the role's own proof of a UID below 1000 | `2 account` |
| `What=/dev/vda3` in the home mount | `2 account` (the home is not memory only) |
| `guest_disposable_browser_absent_packages: []` | `5 spec and capture guide` |
| `clipboard: true` in `vm-specs/arch-browser.yml` | `5 spec and capture guide` |
| `workbench_profile=gaming-clean` in the capture guide | `5 spec and capture guide` |
| Drop `SanitizeOnShutdown` from the Firefox policies | `6 Firefox policies` |

On 2026-12-22 the contract gained the checks `2 installation` and
`5 sealed manifest`. Each change below failed the named check, alone, and
the contract passed again after the saved file was copied back.

| Break | Red check |
| --- | --- |
| Drop `greetd`, `cage` or `firefox` from the session packages (three runs) | `2 installation` |
| `enabled: false` on `Enable greetd` | `2 installation` |
| `state: present` on `Keep the host clipboard agent out of the image` | `2 installation` |
| Another `dest` for the greetd configuration | `2 installation` |
| Another `dest` for the greetd drop-in, without `.conf` | `2 installation` |
| Link `default.target` to `multi-user.target` | `2 installation` |
| Drop `StartLimitIntervalSec=0` from the greetd drop-in | `2 installation` |
| Drop `Restart=always` from the greetd drop-in | `2 installation` |
| Drop `noswap` from the home mount options | `2 installation` |
| `MemorySwapMax=infinity` for the browser account's slice | `2 installation` |
| `Storage=external` for core dumps | `2 installation` |
| Drop `ProcessSizeMax=0` for core dumps | `2 installation` |
| Drop the brick stamp, or stamp another brick (two runs) | `2 installation` |
| Drop `supports.vfio: false` from the guide's corrections | `5 sealed manifest` |
| Drop `min_memory_mb: 2048` from the guide's corrections | `5 sealed manifest` |

Later that day the role lost the check-mode guards of three files whose
directory the same run creates. Ansible previews such a file in a check run,
so the guards only hid it, and the break that dropped the guard of the
Firefox policies left the first table: that is now the role. The new check
`1 file steps` runs the role's file steps in a temporary directory: a check
run, an apply and a second apply. Each change below, made in a copy of the
tree, failed the named checks and no other, and the contract passed again
after the saved file was put back.

| Break | Red check |
| --- | --- |
| Guard the Firefox policies, the slice drop-in or the core dump configuration with `not ansible_check_mode` (three runs) | `1 check-mode fixture` and `1 file steps` |
| Guard the brick stamp with `not ansible_check_mode` | `1 check-mode fixture` |
| `state: file` on the greetd configuration directory | `1 file steps` (the check run stops) |
| Drop the task that creates the core dump configuration directory | `1 file steps` (the apply fails; the check run passes) |
| Drop the slice drop-in from the conditions that reload systemd | `1 check-mode fixture` |
| Drop the check-mode guard of `Enable greetd`, again | `1 check-mode fixture` |
## The installer's fixture disks are listed by a copy of lsblk

`RealListing` in `bootstrap/tests/test_installation_run.py`. Run on 2026-12-24,
one edit at a time on the file, restored from a copy after each. The check is
`python3 -B -m unittest discover -s tests -p "test_installation_run.py" -k RealListing`
from `bootstrap/`, five tests, green on the unbroken file. The red test is
`test_a_program_confined_where_it_is_installed_still_reads_the_tree`. It first
requires that the program the class runs is not the installed file, then
puts first in `PATH` a `lsblk` that lists nothing when it runs from the place
it is installed.

| Mutation | Edit | Observed red diagnostic |
| --- | --- | --- |
| `setup-path` | `setUpClass` takes the installed path, `shutil.which("lsblk")`, without copying. | `True is not false : /usr/bin/lsblk is the installed lsblk` |
| `by-name` | `lsblk()` runs `"lsblk"` by name again, not the copy. | `0 != 1 : [...]/elsewhere/lsblk listed {'blockdevices': []} from the disposable system, not one /dev/vda` |
| `no-copy` | `copied_lsblk` returns the installed path. | `True is not false : /usr/bin/lsblk is the installed lsblk` |
| `link` | `copied_lsblk` makes a symbolic link to the installed file. | `True is not false : [...]/lsblk is the installed lsblk` |

All four were red, one failure each, and the restored file is green. Before
the first requirement was added, `setup-path` stayed green here, and `no-copy`
and `link` were red at the listing, with the diagnostic of `by-name`. The
other four tests of the class stay green under each edit on Arch, where
nothing confines the installed program: only a system that does, such as the
hosted Ubuntu 26.04 runner, turns them red. With the same stand-in first in
`PATH` for the whole run, those four tests as they were at `0d4e5b8` gave the
runner's result, `FAILED (failures=2, errors=2)`, and pass with the copy.
These observations are software verification only: no AppArmor profile was
loaded.

## The Personal Workstation Template

`templates/workstation-personal.yml` and its entry in the two tables of
reviewed profile playbooks. Run on 2026-12-24: each break was made on a
backup of the file, the checks were run, the file was put back and compared
with its backup. The checks are `python tests/c10_published_template_contract.py`
(published), `python tests/c10_machine_creation_plan_contract.py` (plan),
`python tests/workstation_guest_contract.py` (guest),
`python tests/host_machine_provision_contract.py` (provisioner),
`python tests/schema_validate.py` (schema) and
`python tests/graphics_exposure_contract.py` (exposure). All exit 0 on the
unbroken tree.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `personal-takes-dev` | The network list is `[clean, dev]`. | published: `workstation-personal network_allowlist: ['clean', 'dev']`, and alone the refusal check says `workstation-personal accepted {'network_profile': 'dev'}`; plan: `the personal workstation leaves the clean network: ['clean', 'dev']` |
| `personal-moves-to-dev` | The network list and the default network are `dev`. | published: `workstation-personal defaults:` with `'network_profile': 'dev'`; plan: `the personal workstation leaves the clean network: ['dev']` |
| `personal-takes-vfio` | `vfio: true`, no GPU profile. | schema: `VFIO Template enables no GPU handoff profile`; published fails on the same catalogue error |
| `personal-takes-the-gpu` | `vfio: true` and the `clean` GPU profile. | published: `workstation-personal device_capabilities: {'standard': True, 'vfio': True}`, and alone the refusal check says `workstation-personal accepted {'device_capability': 'vfio', 'gpu_handoff_profile': 'clean'}` |
| `personal-takes-minimum` | `minimum: true`. | published: `workstation-personal resource_profiles:` with `'minimum': True`, and alone `workstation-personal accepted {'resource_profile': 'minimum'}`; plan: `personal resource profiles: ['minimum', 'balanced', 'custom']` |
| `personal-takes-performance` | `performance: true`. | published: `workstation-personal resource_profiles:` with `'performance': True`; plan: `personal resource profiles: ['balanced', 'performance', 'custom']` |
| `personal-takes-disposable` | `disposable: true`. | published: `workstation-personal lifecycles: {'permanent': True, 'disposable': True}`, and alone `workstation-personal accepted {'lifecycle': 'disposable'}`; plan: `personal lifecycles: ['permanent', 'disposable']` |
| `personal-looking-glass` | The Looking Glass mode is `linux-experimental`. | schema: `Looking Glass presentation requires VFIO capability`; published and plan fail on `Looking Glass capability requires VFIO` |
| `personal-on-the-dev-capture` | The image is `arch-dev-20261003`. | published and plan: `Template network clean is not permitted by its image` |
| `personal-draft` | The status is `draft`. | published: the catalogue entry with `'blocked_reason': 'Template is not ready'`; plan: `KeyError: 'workstation-personal'` |
| `personal-server-workspace` | The workspace profile is `server`. | published: `workstation-personal presentation:` with `'workspace_profile': 'server'`; plan: `the personal workstation is not provisioned by its own profile: {'profile_playbook': None, 'password': False}` |
| `personal-default-custom` | The default resource profile is `custom`. | published: `workstation-personal defaults:` with `'resource_profile': 'custom'`; plan: `personal resource profiles: ['balanced', 'custom']` |
| `shell-table-loses-personal` | The shell provisioner's table has no entry. | provisioner: `the provisioner's reviewed profiles differ from hyperlabctl's table` |
| `cli-table-loses-personal` | hyperlabctl's table has no entry. | published: `workstation-personal is provisioned by None`; plan: `the personal workstation is not offered`; guest: `workstation-personal has no reviewed profile playbook`; provisioner: the two tables differ |
| `both-tables-lose-personal` | Neither table has the entry. | published, plan and guest as in the row above |
| `personal-runs-the-dev-profile` | Both tables name `playbooks/guest-arch-dev.yml`. | published: `workstation-personal is provisioned by playbooks/guest-arch-dev.yml`; plan: `the personal workstation is not provisioned by its own profile` |
| `clean-projection-clipboard` | The factory projects `clipboard` on for a Machine on clean. | published: the assertion on the projected spec of `personal-01`; exposure: `workstation-personal on clean/standard projects the SPICE clipboard on` |
| `clean-projection-shared-folders` | The factory projects `shared_folders` on for a Machine on clean. | published: the assertion on the projected spec of `personal-01`; `python tests/c10_machine_vm_spec_projection_contract.py`: `guest lifecycle does not implement shared folders` |
| `personal-second-pass-hash` | The second profile pass of the personal playbook also gets the hash file. | plan: `the second personal pass differs from the first` |
| `personal-held-to-looking-glass` | The last step of a `personal` workspace is labelled with the Looking Glass proof. | plan: `the personal workstation's last step:` with that label |

All twenty were red in at least one check, and the restored files are green.
Checks that stayed green, and why:

- `python tests/template_review_gate_contract.py` is green for
  `personal-takes-vfio`, `personal-takes-the-gpu` and
  `personal-looking-glass`: the workstation class may offer VFIO, a GPU
  profile under its ceiling and Looking Glass. The schema check is green for
  `personal-takes-the-gpu` for the same reason. Only the published contract
  holds this Template to the standard device.
- `shell-table-loses-personal` leaves published and plan green: they read
  hyperlabctl's table. The provisioner contract compares the two tables.
- `both-tables-lose-personal` and `personal-runs-the-dev-profile` leave the
  provisioner contract green: the two tables are still equal.
- `clean-projection-shared-folders` leaves the exposure contract green: it
  reads the clipboard only.
- `personal-second-pass-hash` and `personal-held-to-looking-glass` leave the
  published contract green: it does not read the steps.

These observations are software verification only.

## Words, card edges and icons

`tests/shell_finish_contract.py` draws the shell's own components offscreen
and reads the pictures, the live items and the installed Nerd Font. Run on
2026-12-25, each break alone in its own copy of the tree, with the whole
contract; the unchanged copy was green beside them.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `line-height-on-single-lines` | `ShellLabel.qml` gives a single line the line height again and no space of its own. | `the capitals of display stand -4.5 px from the centre of a control 28 px high` |
| `odd-pixel-always-below` | The last pixel of an odd space always goes below. | `the capitals of display stand -1.5 px from the centre of a control 28 px high` |
| `rounding-removed` | The height of a line is not rounded. | `title, one line, is 32.5000 px high, not a whole number` |
| `font-line-not-rounded-up` | The font's height is used as `FontMetrics` reports it. | `display, one line, has lines of 1.27, not 1.3` |
| `wrapped-taken-for-one-line` | `wrapMode` is not looked at. | `display, wrapped, has lines of 1.15, not 1.3` |
| `line-break-ignored` | A line break in the text is not looked at. | `display, a line break, has lines of 1.15, not 1.3` |
| `line-limit-ignored` | `maximumLineCount` is not looked at. | `display: a text limited to one line does not stand where one line stands` (green until the contract compared the two baselines) |
| `card-cuts-its-content` | `ShellCard.qml` clips one pixel more than it measured. | `devices/usb at 1920x1080: the card usb-1-2: the button 'Allow once Ultra' lost its bottom edge` |
| `card-measured-short` | `ShellCard.qml` measures one pixel less. | `the card usb-1-2 has a QQuickColumn that reaches outside it` |
| `grid-is-the-bug` | The grid is U+F0A2F again. | `the icon grid (U+F0A2F) is md-bug_check_outline in JetBrainsMono Nerd Font, not md-view_grid_outline` |
| `comment-names-another-glyph` | The warning's comment is `alert_outline`. | `the icon warning (U+F0026) is md-alert in JetBrainsMono Nerd Font, not md-alert_outline` |
| `comment-missing` | An icon loses its comment. | `an icon has no single code point and glyph name` |
| `glyph-not-in-the-font` | Restart is U+FFFFD. | `the icon restart (U+FFFFD) is not in JetBrainsMono Nerd Font` |
| `suspend-with-the-power-glyph` | Suspend in Control Center draws the power sign. | `two of Lock, Suspend, Reboot, Log out and Power off have the same glyph` |
| `suspend-constant-is-power` | `Icons.suspend` is the power sign, comment included. | `two of Lock, Suspend, Reboot, Log out and Power off have the same glyph` |
| `lock-and-suspend-swapped` | The two rows take each other's glyph. | `a session action has another action's glyph` |
| `launcher-lock-with-power` | Lock in the launcher draws the power sign. | `Lock in the launcher has another glyph` |
| `panel-lock-with-power` | Lock in the System panel draws the power sign. | `Lock in the System panel has another glyph` |
| `guest-reboot-with-power` | Reboot guest draws the power sign. | `a Machine's power actions have other glyphs than the host's` |
| `rule-from-the-font-height` | `SealPanel.qml` takes three lines from the font's own height for a network's rule. | `sfere/fixture-down at 1920x1080: 'The outbound rule of this mode is not known.' is 61.8926 px high, not a whole number` (green until the scene had networks to show) |
| `rule-keeps-no-lines` | The rule is as high as its text. | `the rule under the seal changes height with the network at 1920x1080` |

One more break is for `tests/bar_core_focus_contract.py`:
`focus-words-with-space` lets the words of the bar's focus item take the space
above and below. Red with `sway-800/long-crashed: provenance-badge escapes the
800-pixel rail`.

All twenty-two were red. The previous shell was red too, for the names in
`Icons.qml`, the heights, the centres and the cut edge, each with the checks
before it taken out.

## One key keeps a report of what looks wrong

`tests/desktop_report_contract.py` runs the real `privatestack-screenshot`
against programs that only answer and log, and reads the shell's part in the
real QML, offscreen. Run on 2026-12-24, one break at a time in the file
named, with the named check of the contract alone (or the whole of another
contract); every check was green again on the restored file.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `prompt-before-the-photograph` | The prompt opens before `grim` runs. | `check_saved` | `the report's time is from after the prompt opened` (the moment is read with the photograph) |
| `state-read-after-the-prompt` | The four reads follow the prompt. | `check_saved` | `the state was not read, all of it, before the prompt opened` |
| `mask-dropped` | `umask 077` is removed. | `check_saved` | `a report under ~/.local/state can be read by others` |
| `report-json-0644` | `report.json` is left at 0644. | `check_saved` | `the report is not private to the user: {... 'report.json': '0o644' ...}` |
| `screen-png-0644` | `screen.png` is installed at 0644. | `check_saved` | `the report is not private to the user: {... 'screen.png': '0o644'}` |
| `existing-directory-left-open` | An existing reports directory keeps its mode. | `check_limit` | `a reports directory that others could read was not made private` |
| `clipboard-used` | The report copies the picture with `wl-copy`. | `check_clipboard` | `a report used the clipboard or asked for a region: [... 'wl-copy']` |
| `title-kept` | The shell's answers are written whole. | `check_no_title` | `an extra field changed what the report says` |
| `shape-not-checked` | A field is kept whatever its value. | `check_no_title` | `a title in the focus field kind reached report.json` |
| `directory-made-before-the-prompt` | The reports directory is made before the prompt. | `check_escape` | `Escape left a directory behind` |
| `escape-saves` | Escape is taken for an empty line. | `check_escape` | `Escape did not end the report at the prompt` |
| `failed-prompt-is-escape` | A prompt that could not open ends with success. | `check_escape` | `a prompt that could not ask was taken for an answer or for Escape` |
| `shell-failure-fatal` | The first question to the shell may fail the helper. | `check_without_shell` | `a report with the shell down: the helper failed (1)` |
| `second-question-to-a-silent-shell` | The focus is asked after the page was not answered. | `check_without_shell` | `a shell that is down was asked 2 times before the prompt` |
| `shell-wait-unbounded` | The questions lose their two seconds. | `check_without_shell` | `the helper did not end within 45 seconds (shell hung, the installed timeout)` |
| `stop-not-enforced` | A program that ignores the request to stop is waited for. | `check_without_shell` | `the helper did not end within 45 seconds (shell deaf, the installed timeout)` |
| `page-answer-kept-whole` | The answer about the page is handed on at any length. | `check_without_shell` | `a report beside a shell that answers without end: the helper failed (1): ... Argument list too long` |
| `focus-answer-kept-whole` | The answer about the focus is handed on at any length. | `check_without_shell` | `a report beside a shell that answers without end: the helper failed (1): ... Argument list too long` |
| `journal-not-cut` | The journal's answer is handed on at any length. | `check_without_shell` | `a report beside journal rows of 2000 characters: the helper failed (1): ... Argument list too long` |
| `journal-cut-too-long` | The journal's answer is cut at 32768 characters, which four-byte characters make too many bytes. | `check_without_shell` | `a report beside journal rows of 40000 characters: the helper failed (1): ... Argument list too long` (green against rows of 2000 characters alone, whose plain prefixes keep the bytes under the limit; the one-row case was added for it) |
| `relative-state-home-followed` | An `XDG_STATE_HOME` that is not an absolute path is used. | `check_saved` | `a relative XDG_STATE_HOME was followed, or cost the report` |
| `limit-dropped` | The limit is 100000. | `check_limit` | `a report beyond 200 was accepted` |
| `oldest-deleted` | At the limit the oldest report is removed and the new one kept. | `check_limit` | `a report beyond 200 was accepted` |
| `link-followed` | A reports directory that is a link is used. | `check_limit` | `a reports directory that is a link was used` |
| `unusable-directory-used` | Kind, owner and access of the directory are not looked at. | `check_limit` | `a reports directory that is a file was used` |
| `staging-counted` | Hidden leftovers count as reports. | `check_limit` | `a leftover staging directory was counted as a report` |
| `host-named` | `journalctl` loses `--no-hostname`. | `check_saved` | `the report names the host in the colour service's lines` |
| `all-journal-lines` | Every line read is kept. | `check_saved` | `the report does not hold the last 20 lines of the colour service` |
| `revision-not-checked` | Any answer of `git` is a revision. | `check_without_shell` | `when the checkout answers something else, unknown is written for [], not only for revision` |
| `relative-checkout-asked` | A checkout that is not an absolute path is asked. | `check_without_shell` | `a checkout that is not an absolute path was asked for its revision` |
| `shell-not-told` | The shell is not asked to say *Report saved*. | `check_saved` | `the shell was not told, once and last, that the report is saved` |
| `line-kept-whole` | The typed line is not cut at 500 characters. | `check_no_title` | `a very long line was kept whole or lost: 4096 characters` |
| `second-report-overwrites` | A second report in the same second takes the same name. | `check_saved` | `a relative XDG_STATE_HOME was followed, or cost the report: report: ... is already there` (the two reports under `~/.local/state` come within one second; before that case existed, the three empty lines in a row were red with `a report with an empty line failed`) |
| `time-of-the-save` | The report's time is read after the prompt. | `check_saved` | `the report's time is from after the prompt opened` |
| `photograph-optional` | A failed `grim` does not stop the report. | `check_escape` | `a report without a photograph went on: ['grim', 'qs', ...]` |
| `report-accepts-a-second-word` | `report choose` is run as `report`. | `check_clipboard` | `['report', 'choose'] is not refused as a usage error before anything is done` |
| `sway-repeats-print` | Sway binds `$mod+Print` to `full` again. | `check_keys`; `desktop_runtime_actions_contract.py` | `Sway binds the Print keys to {...}`; `SUPER+Print does not keep a report` |
| `hyprland-unbound` | The Lua binds another key to the report. | `host_key_sheet_contract.py` | `production Lua lost SUPER + Print -> /usr/local/bin/privatestack-screenshot report` |
| `hyprland-binds-full` | The Lua binds `SUPER + Print` to `full`. | `check_keys`; `host_key_sheet_contract.py`; `host_hyprland_parity_contract.py` | `Hyprland binds the Print keys to {...}`; `production Lua lost SUPER + Print`; `Hyprland parity marker missing: privatestack-screenshot report` |
| `sheet-row-dropped` | The key sheet loses its row. | `host_key_sheet_contract.py` | `host bindings missing from the sheet: ['SUPER+Print']` |
| `sheet-row-without-the-limit` | The row no longer says 200. | `check_keys` | `the key sheet does not say what SUPER+Print keeps, and how many` |
| `kind-not-reviewed` | `validOsdKind()` refuses `report`. | `check_shell` | `report is not a kind of short message` |
| `card-without-words` | `OsdSurface.qml` has no label for the kind. | `check_shell` | `the short message does not say Report saved` |
| `card-with-another-icon` | The kind falls back to the theme's icon. | `check_shell` | `the saved report's message draws a level or another kind's icon` |
| `read-names-the-application` | `networks focus` adds the window's application. | `check_shell` | `the read has other fields than the six reviewed ones` |
| `read-ignores-the-palette` | `networks focus` names an identity the rail cannot draw. | `check_shell` | `the read names an identity the rail does not show` |
| `read-shows-the-ring` | `networks focus` also acts as Show networks. | `check_shell` | `reading the focus changed the shell` |

All forty-seven were red. These observations are software verification only:
the programs are stand-ins, so that the picture is of the real screen, that
the Rofi prompt ends with 1 on Escape on the installed version and that the
user journal holds the colour service's lines are for the hardware check.

The stand-in for `journalctl` copies its long rows from a file the fixture
writes. Put together inside the stand-in, one row of 40000 characters took
2.4 seconds beside another battery, longer than the two seconds a read is
given, and the unchanged helper was red in two runs of three with the
journal written as unknown. All forty-seven breaks were replayed after that
change and after the helper's last one: each was red and green again.

On 2026-12-25 the shells that never answer became one process each, and the
check runs them also with a `timeout` that signals only the program it
started (`problems/ci-timeout-kills-only-the-direct-child.md`). Six more
breaks, all in the contract itself and all seen by `check_without_shell`:

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `deaf-leaves-a-child` | The deaf stand-in runs `sleep 60` without `exec`. | `the helper did not end within 45 seconds (shell deaf, a timeout that signals only its child)` |
| `hung-leaves-a-child` | The hung stand-in runs `sleep 60` without `exec`. | `the helper did not end within 45 seconds (shell hung, a timeout that signals only its child)` |
| `deaf-leaves-a-short-child` | The deaf stand-in runs `sleep 30` without `exec`. | `with a timeout that signals only its child and the shell deaf a process outlived its read: ['qs KILL']` |
| `hung-leaves-a-short-child` | The hung stand-in is `sleep 30; exit 1` again. | `with a timeout that signals only its child and the shell hung a process outlived its read: ['qs TERM']` (green until the contract looked for processes left behind) |
| `deaf-hears-the-request` | The deaf stand-in loses its `trap`. | `with a timeout that signals only its child and the shell deaf the reads ended as ['qs TERM', ...]` |
| `own-timeout-not-installed` | The fixture does not install its own `timeout`. | `with a timeout that signals only its child and the shell hung the reads ended as []` |

All six were red, and the unbroken contract is green. In the first four the
same shell had passed with the installed GNU `timeout` just before: only the
new case sees them on Arch. `shell-wait-unbounded` and `stop-not-enforced`
were replayed after the change, and the table above has their new words.
## Every test of a Machine's memory is in one of four files

`Parts.test_every_test_is_in_one_part` compares the tests unittest finds in
the four `guest_memory*_contract.py` files with the list `PARTS`, and runs
none of them. Run on 2026-12-24, one edit at a time, each file restored from
a copy afterwards. The check is `python tests/guest_memory_contract.py Parts`,
which exits 0 on the unbroken files.

| Mutation | Edit | Observed red diagnostic |
| --- | --- | --- |
| `test-removed` | `test_fitting` is deleted from the outcome file. | The outcome file lacks `Start.test_fitting` |
| `test-in-two-files` | `test_invalid_read` is also pasted into the rollback file. | The rollback file has `Start.test_invalid_read` beyond its list |
| `test-listed-twice` | The same, and `PARTS` names it under both files. | `['Start.test_invalid_read'] != []`, `a test is listed in two parts` |
| `test-renamed` | `test_shrink` becomes `test_shrinks`. | The rollback file has `Start.test_shrinks` and lacks `Start.test_shrink` |
| `file-missing` | The outcome file is deleted. | `the files on disk are not the listed parts` |
| `file-not-listed` | A fifth `guest_memory_extra_contract.py` is added. | `the files on disk are not the listed parts` |
| `test-moved` | `test_fitting` moves to the start file and `PARTS` stays as it was. | The start file has it beyond its list, the outcome file lacks it |

All seven were red and the restored files are green. This is software
verification only.
## The guide's section on the Machines for your accounts

The section "Machines for your accounts" of `docs/first-machine.md`, held by
`check_docs` in `tests/c10_machine_creation_plan_contract.py`. Run on
2026-12-24, each break in its own copy of the tree, with
`python tests/c10_machine_creation_plan_contract.py`. It exits 0 on the
unbroken copy. The two rows marked "alone" call only `check_docs`, because in
the whole contract an earlier check is red first and would hide it.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `accounts-section-renamed` | The section is called "Machines for accounts". | `docs/first-machine.md has no single section 'Machines for your accounts'` |
| `accounts-section-twice` | The section stands in the guide twice. | the same line |
| `accounts-section-pastes-commands` | The commands of "3. The rice" are pasted into it. | `the section 'Machines for your accounts' repeats an ansible-playbook command` |
| `accounts-section-loses-network` | It writes clean as a plain word, not as the network's name. | `does not name clean` |
| `accounts-section-loses-playbook` | It says "the personal playbook". | `does not name playbooks/guest-arch-personal.yml` |
| `accounts-section-loses-template` | The prose says "the personal Template". | `does not name workstation-personal` |
| `accounts-section-creates-a-draft` | Its create command uses `gaming-clean`. | `creates something else:` with that command |
| `accounts-section-unknown-option` | Its create command has `--title` for `--display-name`. | `the documented [...] fails: usage: hyperlabctl` |
| `accounts-section-projects-another` | It projects `dev-01`. | `is not one create and its projection` |
| `accounts-section-opens-another` | It opens the console of `dev-01`. | `does not open conti` |
| `personal-draft` | `templates/workstation-personal.yml` is a draft. | `KeyError: 'workstation-personal'`, from the check of the plan |
| `personal-draft`, alone | The same. | `creates a Template the plan does not offer: workstation-personal` |
| `personal-runs-the-dev-profile`, alone | hyperlabctl's table gives it `playbooks/guest-arch-dev.yml`. | `the steps of conti are not steps 2 and 3 with its names` |

All thirteen were red. Naming `gaming-clean` in the prose, as the guide does,
stays green on purpose: only the Template the section creates must be
creatable. These observations are software verification only.
## On the host a trust colour changes in one frame

`tests/host_trust_colour_animation_contract.py` runs the rendered host
Hyprland configuration in real Lua, keeps every animation it sets, and
compares the lengths with `Tokens.qml`. Run on 2026-12-25, one break at a
time in a copy of the template, `Tokens.qml` and the contract; every check
was green again on the restored file.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `global-removed` | The `global` line is removed. | `check_motion` | `the configuration never sets the leaf global` |
| `global-800ms` | `global` has speed 8, the compositor's own. | `check_motion` | `global lasts 800 ms, motionEnter of the shell 160` |
| `closing-longer-than-the-shell` | `windowsOut` has speed 1.5. | `check_motion` | `windowsOut lasts 150 ms, motionExit of the shell 120` |
| `token-changed-alone` | `motionWorkspace` is 150 in `Tokens.qml` only. | `check_motion` | `workspaces lasts 140 ms, motionWorkspace of the shell 150` |
| `leaf-longer-than-global` | `layers` is added at speed 8. | `check_motion` | `layers lasts longer than global: ...` |
| `curve-bounces` | The curve's second point is 1.3 high. | `check_motion` | `the curve of global is not OutCubic` |
| `workspaces-default-curve` | `workspaces` uses the curve `default`. | `check_motion` | `workspaces does not use the curve of the shell: ...` |
| `workspaces-fade` | `workspaces` has the style `fade`. | `check_motion` | `workspaces do not slide` |
| `border-on` | `border` has `enabled = true`. | `check_trust_colours` | `border still fades between two colours` |
| `border-enabled-left-out` | `border` has no `enabled`. | `check_trust_colours` | `border still fades between two colours` |
| `fadeshadow-removed` | The `fadeShadow` line is removed. | `check_trust_colours` | `the configuration never sets the leaf fadeShadow` |
| `borderangle-removed` | The `borderangle` line is removed. | `check_trust_colours` | `the configuration never sets the leaf borderangle` |
| `glow-removed` | The `fadeGlow` block is removed. | `check_trust_colours` | `the configuration never sets the leaf fadeGlow` |
| `border-on-later` | `border` is turned on below the block. | `check_trust_colours` | `border still fades between two colours` |
| `border-on-then-off` | `border` is turned on just before it is turned off. | `check_trust_colours` | `a call turns the fade of border on: ...` |
| `border-in-pcall` | The `border` call is wrapped in `pcall`. | `check_refusals` | `a refused border was swallowed` |
| `glow-not-protected` | The `fadeGlow` call loses its `pcall`. | `check_refusals` | `the configuration did not run to its end (refused leaf: fadeGlow): ...` |

All seventeen were red. Without the `animation` and `curve` stubs of its
recorder, `tests/host_key_sheet_contract.py` is red with `production Lua did
not execute: ... attempt to call a nil value (field 'curve')`.

The recorder raises for a refused leaf. Hyprland 0.56.2 does not: for a leaf
it does not know, `Hyprland --verify-config` lists the configuration error
`no such animation leaf`, inside `pcall` too, and the rest of the file still
runs. It knows all the leaves used here, and reports `config ok` for the
rendered configuration.
### The Host colour goes at once and comes back slowly (2026-12-25)

[ADR 0039](../docs/adr/0039-host-frame-around-fullscreen-guests.md), note of
2026-12-25. Each break is in `tools/focus_accent.py`, in a copy of the tree:
break, run `check_host_return` of
`python tests/focus_provenance_accent_contract.py` (`loop-not-woken`:
`check_service_shutdown`; `look-from-before`: `check_covered_facts`), copy the
file back, run it again. On the code from before the change the first case is
red: one proof of 1.2 s moved the keyboard twice and the border four times.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `return-at-first-proof` | `HostReturn.proof()` ends the wait at the first good proof. | `one proof of 1.2 s moved the keyboard at [-1004.70, 1005.25] and the border at [-1003.91, 1003.94, -1004.8, 1004.84], from 1003.05` |
| `gap-does-not-restart` | `late()` does not start the count of a wait again. | `5.0 s were to pass, and before that it shows ('8b949e', '#8b949e')` |
| `wait-holds-networks` | `window_identity()` holds back every identity, not only Host. | `a network that began during the wait shows ('5b8cff', '#f0f6fc')` |
| `wait-for-every-window` | One wait for all windows. | `after the focus moved the keyboard shows ['123456', '234567', '345678', '456789', '42'], waits [5.0]` |
| `wait-never-grows` | A further loss waits as long as the last one. | `10.0 s were to pass, and before that it shows ('8b949e', '#8b949e')` |
| `wait-without-limit` | The wait doubles past 40 s. | `after 40.0 s of proofs it shows ('123456', '#f0f6fc'): the keyboard moved at [], the border at [], from 1090.46` |
| `wait-never-resets` | A minute without a late proof does not bring back the 5 s. | `after a second without a proof the keyboard shows ['123456', '234567', '345678', '456789', '42'], waits [5.0, 10.0]` |
| `keyboard-decides-alone` | `present()` does not ask for the wait. | `proofs too slow for the border left ('8b949e', '#f0f6fc'), apart at [1013.69, 1014.15, 1014.65, 1015.15, 1015.65]` |
| `border-decides-alone` | `wanted_border()` does not. | `one proof of 1.2 s moved the keyboard at [-1004.70] and the border at [-1003.91, 1003.94, -1004.81, 1004.84], from 1003.05` |
| `painter-loss-untold` | The painter does not wake the focus loop when a wait begins. | `the painter took the grey away and did not tell the focus loop` |
| `loop-not-woken` | `run()` does not listen for it. | `the loop does not wake when the painter takes a Host colour away` |
| `told-never-read` | `apply()` leaves the message in the pipe, so the loop would spin. | `told, the focus loop left ('123456', '#f0f6fc')` |
| `lock-counts-as-late` | `host_gone()` does not look whether the windows can be seen. | `refused on sway: waits [5.0], looked at []` |
| `painter-lock-counts-as-late` | `judge_gone()` does not. | `refused on hyprland: waits [5.0], looked at []` |
| `theme-counts-as-late` | A proof that runs out just after another theme came counts. | `another theme cost a wait: [5.0]` |
| `closed-window-keeps-wait` | `forget_closed()` keeps the wait of a closed window. | `a new window took over a closed one's wait: ('123456', '#f0f6fc')` |
| `any-answer-begins-wait` | Any answer but Host begins a wait on the keyboard, a new session too. | `5.0 s were to pass, and before that it shows ('8b949e', '#8b949e')` |
| `return-before-it-fits` | The wait ends although the border cannot show the proof. | `proofs too slow for the border left ('8b949e', '#f0f6fc'), apart at [1019.15, 1019.65, 1020.15, 1020.65, 1021.15]` |
| `capacity-is-no-loss` | A border that gives its grey up because proofs became too slow begins no wait. | `proofs too slow for the border left ('8b949e', '#f0f6fc'), apart at [1013.69, 1014.15, 1014.65, 1015.15, 1015.65]` |
| `late-answer-unseen-by-painter` | An answer refused for coming too late begins no wait on the border. | `refused on hyprland: waits [], looked at []` |
| `border-lateness-unseen` | A proof that runs out on the border begins no wait. | `one proof of 1.2 s moved the keyboard at [-1004.70] and the border at [-1003.91, 1003.94, -1004.8], from 1003.05` |
| `keyboard-expiry-unseen` | Nor does one that runs out on the keyboard, where no border can be coloured. | `after a second without a proof the keyboard shows ['8b949e', '8b949e', '8b949e', '8b949e', '42'], waits [5.0]` |
| `refused-proof-unseen-by-keyboard` | Nor on the keyboard. | `on sway, keyboard mode focus-trust, one late proof moved ([-1004.20, 1004.75], [])` |
| `away-counts-as-holding` | `proof()` does not look for a gap since the last one. | `the time without the focus counted as time in which its proofs held` |
| `waits-without-bound` | Waits of windows nobody reports closed are all kept. | `191 waits are kept` |
| `long-away-waits-in-full` | A long wait stays long after a minute without the focus. | `after a minute without a late proof the wait is not 5 s: [5.0, 10.0]` |
| `expired-grey-waits-for-the-look` | `expire_host_grey()` judges the loss before it writes the keyboard. | `expired on sway: the greys went at (([-1003.96], []), []), and at (([-1004.06], []), []) when the look for a lock takes 0.1 s` |
| `refused-grey-waits-for-the-look` | `apply()` judges a refused proof before `present()`. | `refused on sway: the greys went at (([-1003.05], []), []), and at (([-1003.15], []), []) when the look for a lock takes 0.1 s` |
| `border-waits-for-the-look` | The painter looks for a lock before it writes the border. | `refused on hyprland: the greys went at (([], [-1003.55]), []), and at (([], [-1003.65]), []) when the look for a lock takes 0.1 s` |
| `other-border-waits-for-the-look` | It looks between two borders that have to go. | `expired on hyprland: the greys went at (([], [-1003.96]), [-1003.96]), and at (([], [-1003.96]), [-1004.06]) when the look for a lock takes 0.1 s` |
| `grey-back-before-it-is-judged` | A border whose loss is not judged yet takes a new proof. | `a proof during another write moved the border at [-1003.96, 1003.96, -1003.96], waits [5.0]` |
| `look-from-before` | `Covered.again()` returns what was seen last. | `a look at this moment does not find /usr/bin/hyprlock` |
| `wait-during-status-ignored` | `apply_rgb()` does not ask for the wait again before it writes. | `with a wait begun during the status call the keyboard got [(1003.05, '8b949e')]` |
| `both-loops-begin-a-wait` | The second loop to find a loss begins another wait. | `one loss told by both loops counted twice` |
| `focus-moved-begins-wait` | A loss counts although the focus moved while the keyboard was written. | `after the focus moved the keyboard shows ['8b949e', '8b949e', '8b949e', '8b949e', '42'], waits [5.0]` |

All thirty-five were red, and the file copied back was green. Breaks that were
green at first got the case that turns them red: `theme-counts-as-late`,
`return-before-it-fits`, `capacity-is-no-loss`, `keyboard-expiry-unseen`,
`away-counts-as-holding`, `long-away-waits-in-full`, `waits-without-bound`,
`both-loops-begin-a-wait` and `focus-moved-begins-wait`. Two more stayed green
because the line they broke changed nothing, and that line was removed: a
count that restarted when the focus loop's own good proof came after a gap,
which `proof()` already sees, and a reset at a change of theme.

Ten of them came with the order described next, and one was dropped:
`wait-told-each-time`, a journal line for every late proof, has no line to
break any more, because only the loss that begins a wait reports it.

The four breaks named `...-waits-for-the-look` put back an order in which the
grey stayed for as long as the look for a lock takes, a pass over every
process. The fixture's look costs 0.1 s there; before, it cost nothing and no
check could see the delay.

`check_host_window_keyboard` keeps its expiry cases. Two things changed in it:
each case now begins on a new window, and after five seconds without a proof
the grey is required back after its wait instead of at the first good proof.

## The last wallpaper choice wins, and only the controller reads it

One lock for every wallpaper change, one reading of the saved choice, and a
shell that asks for it (`problems/wallpaper-choice-replaced-by-an-older-start.md`).
Run on 2026-12-25, each break in its own copy of the tree. "theme" is
`python tests/desktop_theme_contract.py`, "scene" the `wallpaper-choice`
scenario of `tests/host_quickshell_runtime_contract.py`, "controls"
`tests/host_quickshell_interactive_controls_contract.py` and "reload"
`tests/shell_reload_after_apply_contract.py`. All four are green on the
unbroken copy.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `lock-removed-from-choice` | `set_mode` calls `change_mode` without the lock. | theme | `older start, newer choice: the screen shows` the personal image |
| `start-without-lock` | `wallpaper_start` calls `restore_wallpaper` without the lock. | theme | the same line |
| `start-reads-once` | `wallpaper_start` reads the mode before its tries. | theme | `older start, newer choice, held request refused: the screen shows` the personal image; the other run stays green |
| `toggle-without-lock`, `next-without-lock`, `theme-without-lock` | `mode-toggle`, `next` or `set` changes the image without the lock. | theme | `an image was set without waiting for the lock` |
| `toggle-reads-before-the-lock` | `mode-toggle` reads the mode, then takes the lock. | theme | `mode-toggle and mode-toggle: the screen shows` the Trust pool: two steps counted as one |
| `lock-failure-ignored` | A failed `flock` does not stop the change. | theme | `('mode-set', 'product'): succeeded without the lock` |
| `adapter-inherits-lock` | The change keeps descriptor 8. | theme | `a stopped restore left the wallpaper lock with its hung request` |
| `told-under-the-lock` | `change_mode` signals the bar. | theme | `the bar was told while the change still held the lock` |
| `restore-before-the-shell` | The shell's unit gets `ExecStartPre=-... wallpaper-start`. | theme | `the shell's unit runs something beside the shell` |
| `shell-after-wallpaper` | The shell's unit gets `After=` the wallpaper daemon. | theme | `the shell's unit depends on the wallpaper daemon` |
| `hook-without-limit`, `hook-failure-counts` | Hyprpaper's hook loses `timeout 5s`, or its leading `-`. | theme | `Hyprpaper no longer restores the wallpaper within five seconds, or it fails with it` |
| `first-line-only` | `saved_mode` reads one line. | theme | `b'personal\nproduct\n': mode-get answers 'personal\n'` |
| `nul-ends-the-choice` | `saved_mode` accepts what comes before a NUL. | theme | `b'personal\x00\n': mode-get answers` |
| `follows-a-file-link`, `follows-a-folder-link` | `saved_mode` does not look for a link in the file's, or the folder's, place. | theme | `a link to a personal choice: mode-get answers`, `a linked settings folder: mode-get answers` |
| `choice-saved-through-a-link` | `change_mode` accepts a linked folder. | theme | `a choice that cannot be read back changed the wallpaper` |
| `root-reads-mode-000` | `saved_mode` does not look at the permissions. | theme | As root: `a file nobody may read: mode-get answers`. Green as another user, whom the kernel already refuses |
| `unclear-becomes-public` | `current_mode` falls back to the Trust pool. | theme | `compositor received the wrong wallpaper for guardian.png` |
| `ignores-xdg` | The file is always under `$HOME/.config`. | theme | `compositor received the wrong wallpaper for 03.png` |
| `read-makes-folders` | `mode-get` creates the folders as the other commands do. | theme | `reading the choice wrote something or sent a signal` |
| `shell-reads-the-file` | The `FileView` on `wallpaper-mode` is back. | theme | `the shell names the file of the wallpaper choice` |
| `shell-trims` | `applyWallpaperMode` trims its input. | scene | `an unclear choice was read as a mode` |
| `shell-loses-a-refresh` | A refresh during a reading is dropped. | scene | `a refresh during a reading was lost` |
| `shell-ignores-the-exit` | The output of a failed `mode-get` is used. | scene | `the words of a failed reading were shown` |
| `shell-keeps-the-last-answer` | The answer is not cleared after use. | scene | `a reading that never started kept the previous choice` |
| `shell-asks-another-way` | The shell runs `mode` in place of `mode-get`. | controls | `session state marker missing: "mode-get"` |
| `observer-removed` | `RESIDENT_OBSERVERS` loses `mode-get`. | reload | `the prediction does not cover exactly the shell-code copies`, the controller under `extra` |
| `prediction-removed` | The prediction loses the controller. | reload | The same words, the controller under `missing` |

All were red as written. `root-reads-mode-000` was run in a user namespace
where the user counts as root, and the unbroken contract is green there too.
These observations are software verification only.
## The Guardian's shader in the shell (ADR 0078)

The check is `python tests/guardian_desktop_contract.py`; `--section shaders`
and `--section pixels` run its halves. Files below are under
`roles/host_desktop_common/files/quickshell/hyperlab/` unless named in full.
Run on 2026-12-25, each break in its own copy of the tree. The unbroken copy
exits 0 and draws the host still again with Mesa 26.2.2-arch1.1 llvmpipe, the
recorded renderer; with another renderer, or without `xvfb-run` or `qml6`,
the two pixel rows cannot turn red and the contract says the check was
skipped.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `source-edited` | `shaders/guardian.frag`: `0.007 * sin` becomes `0.008 * sin`. | `the shell's guardian.frag is not the one that drew the stills` |
| `source-edited-rebuilt` | The same, then `tools/build-shaders.sh` compiles it and records it. | the same line |
| `package-of-the-sphere` | `shaders/guardian.frag.qsb` is replaced by `sphere.frag.qsb`. | `the shell's guardian.frag.qsb is not the one that drew the stills` |
| `source-linked` | `shaders/guardian.frag` becomes a link to the file under `tools/wallpaper/guardian/shaders/`. | `the shell's guardian.frag is not a regular file` |
| `manifest-line-dropped` | `shaders/SHADERS.sha256` loses the line of `guardian.frag.qsb`. | `not in the manifest: guardian.frag.qsb`, `the shell's shaders differ from their SHADERS.sha256` |
| `lift-moved` | `GuardianArtwork.qml`: `lift` is 0.1. | `the shell's Guardian at rest is not the committed guardian-host-3200x1800.png` |
| `silver-white` | `Theme.qml`: `guardianSilver` is `"white"`. | the same line |
| `stand-in-one-source` | `tests/network_sphere_contract.py`: the stand-in compiler gives the sphere's package for every source. Run that contract with `--manifest`. | `a qsb of another version must rebuild and say which`, `guardian.frag.qsb is not what qsb 0.0.0 builds from guardian.frag` |

All eight were red. These observations are software verification only.

## The compositor adapter answers whether the desktop is bare (ADR 0078)

"Guardian" is `python tests/guardian_desktop_contract.py --section adapter`,
"behaviour" `python tests/host_compositor_adapter_behaviour_contract.py` and
"scene" the `workspace-source` scenario of
`tests/host_quickshell_runtime_contract.py`. Run on 2026-12-25, each break in
its own copy of the tree; the unbroken copy is green in all three. "Adapter" is
`roles/host_desktop_common/files/privatestack-compositor-adapter.sh`. The
snapshot and the batch decode by themselves, so each has its own row.

| Mutation | Break | Check | Observed diagnostic |
| --- | --- | --- | --- |
| `batch-decoder-keeps-last` | Independent batch decoder: `sample_desktop` alone loses `object_pairs_hook=unique_fields`. | Guardian | `repeated locked: the desktop still looks bare: (True, {'output': 'eDP-1', 'x': 240, 'y': -45})` |
| `snapshot-keeps-last` | The snapshot decodes `activeworkspace` without `unique_fields`. | Guardian | `ambiguous workspace` with two `id` fields `gave a snapshot` |
| `snapshot-continues-empty` | The snapshot wraps that decoding in `try` and continues with `{}`. | Guardian | `ambiguous workspace b'{' gave a snapshot` |
| `snapshot-accepts-non-object` | An answer that is not an object becomes `{}`. | Guardian | `ambiguous workspace b'null' gave a snapshot` |
| `fullscreen-unchecked` | `guardian_observation` does not read `hasfullscreen`. | Guardian | `fullscreen monitor observation leaked exposure or pointer` |
| `two-focused-accepted` | `guardian_observation` accepts more than one focused monitor. | Guardian | `conflict monitor observation leaked exposure or pointer` |
| `pointer-whenever-allowed` | The pointer is asked whenever the request allows it. | Guardian | `the first sample did not name the output, or took the pointer` |
| `pointer-of-another-place` | Any positive sample before allows the pointer, whatever its output and slot. | Guardian | `another workspace began with the pointer` |
| `pipes-always` | `workspace_watch` passes the shell's pipes with the variable unset. | Guardian | `motion None: the event reader holds the shell's pipes` |
| `observer-always` | The reader gets the command socket's path with the variable unset. | Guardian | `motion off started an observer` |
| `key-always` | The snapshot always has `guardian_output`. | Guardian | `motion None changed the snapshot's keys` |
| `size-unchecked` | Neither the loop nor the check after it looks at the 64 KiB. | Guardian | `more than 64 KiB: the desktop still looks bare` |
| `no-size-limit` | Only the loop loses the 64 KiB. | Guardian | Green: the check after the loop still refuses the answer, and the 0.4 s end the reading. |
| `no-deadline` | `sample_desktop` waits without a limit. | Guardian | `no line for request 51`, the one the silent socket gets |
| `malformed-skipped` | The observer skips a line that is not a request. | Guardian | `b'0 eDP-1 1 1\n' did not end the observer` |
| `fullscreen-event-dropped` | The workspace loop loses `fullscreen>>`. | behaviour | `workspace-watch: a fullscreen event did not publish one snapshot` |
| `ended-watcher-healthy` | `ShellState.qml`: the end of the watcher leaves the source's state. | scene | `a watcher that ended left the workspace source healthy` |
| `ended-watcher-renews` | `ShellState.qml`: the end of the watcher renews `workspaceObservedAt`. | scene | `the end of the watcher counted as an observation` |

Seventeen were red and `no-size-limit` was green for the reason in its row.
These observations are software verification only.

## The telemetry bridge answers which graphics draw the shell (ADR 0078)

"Guardian" is `python tests/guardian_desktop_contract.py --section adapter` and
"telemetry" `python tests/host_quickshell_telemetry_contract.py`. Run on
2026-12-25, each break by itself in a copy of the tree; the unbroken copy is
green in both. The code is
`roles/host_desktop_common/files/privatestack-telemetry.py` unless the row
names another file. The devices and descriptors are made-up files: no row
proves what a real shell has open.

| Mutation | Break | Check | Observed diagnostic |
| --- | --- | --- | --- |
| `nvidia-ignored` | `integrated_only` does not refuse `/dev/nvidia*`. | Guardian | `/dev/nvidia0 was accepted beside the integrated graphics` |
| `kfd-ignored` | It does not refuse `/dev/kfd`. | Guardian | `/dev/kfd was accepted beside the integrated graphics` |
| `repeated-field-accepted` | A repeated `drm-driver` or `drm-pdev` line replaces the first. | Guardian | `ambiguous descriptor accepted`, with `drm-driver` twice |
| `driver-last-word` | Only the last word of a value is kept. | Guardian | `ambiguous descriptor accepted`, with `nvidia i915` |
| `driver-unchecked` | Any driver will do, if the field is there. | Guardian | `ambiguous descriptor accepted`, with an empty driver |
| `second-device-accepted` | The address may differ from the one before. | Guardian | `a second device was accepted` |
| `fdinfo-link-followed` | A linked `fdinfo` entry is read. | Guardian | `a linked fdinfo entry was accepted` |
| `bridge-link-followed` | The device's path may go through a link. | Guardian | `a link to a device behind a bridge was accepted` |
| `boot-vga-unchecked` | `boot_vga` is not read. | Guardian | `unverified boot_vga was accepted` |
| `vendor-unchecked` | `vendor` is not read. | Guardian | `unverified vendor was accepted` |
| `attribute-link-followed` | `vendor` and `boot_vga` may be links. | Guardian | `linked vendor was accepted` |
| `closed-descriptor-refuses` | A descriptor that closes during the scan answers false. | Guardian | `a descriptor that closed during the scan was not ignored` |
| `read-error-accepted` | A read error answers true. | Guardian | `an undecodable descriptor was accepted` |
| `no-descriptor-accepted` | No DRM descriptor at all answers true. | Guardian | `a process with no DRM descriptor was accepted` |
| `gpu-always` | `snapshot()` adds `guardian_gpu` with the variable unset. | telemetry | `unexpected None telemetry schema` |
| `gpu-any-value` | It adds it for any value that is not empty. | telemetry | `unexpected off telemetry schema` |
| `probe-own-descriptors` | `os.getpid()` in the place of `os.getppid()`. | telemetry | `motion subtle must probe` the parent's folder |
| `gpu-as-number` | The answer is wrapped in `int()`. | telemetry | `subtle renderer observation must be the bridge boolean` |
| `motion-subtle-only` | `group_vars` declares `motion: [subtle]`. | telemetry | `conditional telemetry declaration differs from the renderer observation` |
| `role-assert-dropped` | The role loses the assert of the declaration. | telemetry | `the role asserts host_desktop_common_shell_stage.telemetry_conditional_fields 0 times, not once` |
| `role-assert-subtle-only` | That assert expects `['subtle']`. | telemetry | `the role's assert answers False` for the reviewed declaration |

All twenty-one were red. These observations are software verification only.

## Custosphera on every visible surface

Custosphera is the product and Sfere its networks view
([ADR 0059](../docs/adr/0059-visible-name-migration-boundary.md)). Run on
2026-12-25. "Strings" is `qml_strings()` and "shell" is
`shell_contract("Custosphera")`, both of
`tests/product_display_name_contract.py`; "focus" is
`python tests/host_quickshell_focus_navigation_contract.py`. Each stage ran by
itself, so that one red does not hide another. The broken file was copied
first and restored from the copy.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `label-from-product` | The first tab's label reads `workspace.shellState.productName` again. | Strings: `WorkspaceSurface.qml: networks view label changed without updating its inventory`; shell: `networks view tab is not named Sfere`; focus: `workspace tab missing` |
| `title-product-alone` | The title of the first tab returns the product name alone. | Strings: the same message; shell: `window title drift` |
| `heading-from-product` | The heading of the view reads the product name again. | Strings: `SfereView.qml: networks view label changed without updating its inventory`; shell: `networks view heading is not Sfere` |
| `second-file-says-view` | `DiagnosticsView.qml` gains a string `"Sfere"`. | Strings: `DiagnosticsView.qml: Sfere outside the networks view: Sfere` |
| `guest-says-view` | The guest's `DesktopLayer.qml` gains the same string. | Strings: `DesktopLayer.qml: Sfere outside the networks view: Sfere` |
| `view-string-repeated` | `SfereView.qml` says its listed string twice. | Strings: `SfereView.qml: Sfere outside the networks view: Sfere` |
| `map-action-product-literal` | `IdentityMark.qml` says `"Open the Custosphera map"`. | Strings: `IdentityMark.qml: product name duplicated outside shared input`; shell: `bar does not say Sfere only as the map action` |
| `desktop-says-view-joined` | A label of the idle desktop is `"Sf" + "ere"`. | Shell: `desktop names the view as the product`. Strings stays green: no single string holds the word. |
| `bar-says-view-joined` | The product glyph's accessible name ends with `" Sf" + "ere"`. | Shell: `bar does not say Sfere only as the map action`. Strings stays green for the same reason. |

All nine were red, and the restored tree is green in the three stages. These
observations are software verification only.

## Caps Lock as a second Super on the Predator

The option lives in the Predator's hardware profile, and the lock screen and
the key sheet name the key only there. Run on 2026-12-25, each break in its
own copy of the tree; the unbroken copy is green. "Profiles" is
`python tests/host_hyprland_parity_contract.py`, which runs the roles' own
tasks and templates for the Predator, the Nitro, no report, an unknown profile
and a fixture; "document" is `python tests/host_desktop_common_contract.py`,
"Sway" `bats tests/desktop_input.bats`, "sheet"
`python tests/host_key_sheet_contract.py` and "shell"
`python tests/host_quickshell_runtime_contract.py`.

| Mutation | Break | Check | Observed red diagnostic |
| --- | --- | --- | --- |
| `option-on-nitro` | The Nitro's profile gets `caps:super` too. | Profiles, document, Sway | `nitro: Hyprland got 'keyboard_options = "caps:super",', not ''`; `nitro-3060: written bytes differ`; test 3 |
| `option-off-predator` | The Predator's profile has no option. | Profiles, document, Sway | `predator: Hyprland got 'keyboard_options = "",', not 'caps:super'`; `predator-3070: written bytes differ`; test 3 |
| `option-moved-to-default` | The option leaves the Predator's profile for the default of the Hyprland role. | Profiles | `predator: Hyprland got 'keyboard_options = "",'`. Every profile names its options, so its own empty value wins over the default, on the Nitro too: the Nitro's file does not change. |
| `option-in-hyprland-default` | The default of the Hyprland role gets the option, the profile keeps it. | Profiles | `absent: Hyprland got 'keyboard_options = "caps:super",', not ''` |
| `option-in-sway-default` | The same in the Sway role. | Profiles, Sway | `absent: Sway got the options ['caps:super']`; test 3 |
| `input-from-default` | `hyprland-input.lua.j2` reads the role default again. | Profiles | `predator: Hyprland got 'keyboard_options = "",'` |
| `touchpad-from-profile` | The Hyprland role merges the whole `desktop` of the profile. | Profiles | `fixture: the profile changed more than Hyprland's keyboard options` |
| `modifier-alt` | `main_mod` is `"ALT"`. | Profiles, `keybinding_namespace_security_contract.py` | `predator: the host's modifier is ['local main_mod = "ALT"']`; `Hyprland host namespace is no longer SUPER` |
| `hint-everywhere` | The lock screen always names Caps Lock. | Profiles | `nitro: the lock screen says` the Caps Lock hint |
| `hint-nowhere` | It never does. | Profiles | `predator: the lock screen says ['text = SUPER host` |
| `hint-whole-value` | It does only when `caps:super` is the one option. | Profiles | `fixture: the lock screen says ['text = SUPER host` |
| `member-substring` | `caps_lock_is_super` looks for the text, not for an option of the list. | Document | `near: written bytes differ` |
| `member-always-true` | It is always true. | Document | `Networks generated document differs` |
| `header-unbound` | The launcher does not give the member to the sheet. | Sheet | `the key sheet does not say that Caps Lock is SUPER` |
| `header-always` | The header always names Caps Lock. | Sheet | `the header of the key sheet is` |
| `duplicate-accepted` | `applyFeatures` accepts a member given twice. | Shell | `invalid feature document enabled Networks` |
| `member-guessed` | `capsLockIsSuper` is derived from another member. | Shell | `a false Caps Lock member was not read independently` |

All were red. These observations are software verification only.

## The clipboard goes only where the operator chose

`tests/host_quickshell_clipboard_contract.py` drives the real launcher and
notice with key and pointer events (`problems/launcher-choice-moved-by-itself.md`).
Each break was made in its own copy of the tree, in `LauncherSurface.qml`,
`ShellSurfaces.qml` or `OsdSurface.qml`.

| Mutation | Break | Red scenario | Observed red diagnostic |
| --- | --- | --- | --- |
| `highlight-starts-at-0` | `chooseDefault()` no longer leaves the clipboard list without a choice. | `clipboard-choice` | `a target is highlighted on opening` |
| `refresh-goes-to-row-0` | A refresh of the clipboard list chooses the first row, as `cursor = 0` did. | `clipboard-choice` | `a refresh with the same facts moved the target` |
| `neighbour-takes-the-place` | A choice that leaves goes to the row now in its place. | `clipboard-changed` | `a neighbour took the place of a target that stopped` |
| `no-check-at-sending` | `sendToChoice()` never compares the Machine with its row. | `clipboard-changed` | `the notice does not say that the Machine changed` |
| `check-without-provenance` | The check only asks that the Machine runs. | `clipboard-changed` | `Enter sent to a Machine whose network had changed` |
| `provenance-read-at-enter` | The network is read again at Enter, before the check. | `clipboard-changed` | `Enter sent to a Machine whose network had changed` |
| `move-renews-the-target` | Choosing the same row again reads its network again. | `clipboard-pointer` | `moving inside the row renewed a target that had changed` |
| `departed-says-nothing` | A target that left the list is forgotten. | `clipboard-changed` | `the notice does not say that the Machine changed` |
| `returned-is-sent` | A target that left and came back is sent to. | `clipboard-changed` | `a Machine that came back was chosen again` |
| `refused-stays-chosen` | A refusal keeps the choice. | `clipboard-changed` | `a refused target stayed chosen, or closed the list` |
| `still-pointer-chooses` | A hovered row is chosen without a movement. | `clipboard-pointer` | `the list opened with the row under the pointer chosen` |
| `entry-chooses` | A row chooses itself when it and the pointer meet, if the pointer is not where a row last saw it. | `clipboard-pointer` | `a row that arrived under a still pointer took the choice` |
| `entry-notes-nothing` | That meeting is not noted, so the next report looks like a movement. | `clipboard-pointer` | `a row that arrived under a still pointer took the choice` |
| `pointer-remembered-on-open` | An opening no longer forgets where the pointer was. | `clipboard-pointer` | `the first report of the pointer after an opening chose a row` |
| `first-report-chooses` | The first report after an opening counts as a movement. | `clipboard-pointer` | `the first report of the pointer after an opening chose a row` |
| `click-sends-at-once` | A click chooses its row and sends. | `clipboard-pointer` | `a click sent to a row that was not chosen` |
| `activate-any-row` | `activate()` sends to any row it is given. | `clipboard-pick` | `a row that was not chosen was sent to` |
| `click-in-card-closes` | The outside handler ignores where the click was. | `clipboard-pointer` | `a click sent to a row that was not chosen` |
| `no-reveal` | The chosen row is not brought into view. | `clipboard-pointer` | `the arrows left the chosen row out of view` |
| `mode-change-keeps-choice` | Another mode of an open launcher does not start again. | `launcher-choice` | `the palette's row became the clipboard target` |
| `ordinary-refresh-to-first` | Every refresh of the other lists goes to the first row. | `launcher-choice` | `a refresh moved the row reached in a search` |
| `typing-keeps-ordinary-row` | Typing in the other lists keeps the row reached. | `launcher-choice` | `typing kept the row reached before it` |
| `network-not-passed` | `requestClipboardSend()` drops the network. | `clipboard-changed` | `a Machine chosen again was not sent to on its new network` |
| `notice-without-network` | The notice never shows the network. | `clipboard-notice` | `the notice lost the network of the Machine` |
| `network-not-spoken` | The accessible name leaves the network out. | `clipboard-notice` | `the notice does not say the network aloud` |
| `notice-says-failed` | A refusal reads *Failed*. | `clipboard-changed` | `the notice does not say that the Machine changed` |
| `refusal-words-stay` | `showOsd()` keeps the words of the last refusal. | `clipboard-notice` | `a failed send wears an earlier refusal, or a network` |
| `fading-refusal-reads-sent` | `failure` is empty once the card starts to fade. | `clipboard-notice` | `a refusal reads as a send while it fades` |
| `fading-wait-reads-sent` | `pending` is false once the card starts to fade. | `clipboard-notice` | `a send with no answer reads as done while it fades` |
| `card-keeps-320` | The clipboard notice does not grow. | `clipboard-notice` | `a long name cut the notice or its network` |
| `network-stays-on-next-card` | `showOsd()` keeps the network of the last send. | none | Green, see below. |

The first 30 were red and the unbroken contract is green. The files as they
were before the change are red too: `a row that was not chosen was sent to`.
`typing-keeps-ordinary-row` and `refusal-words-stay` were green at first: the
contract got the case each one needed.

`network-stays-on-next-card` stays green because nothing can show the old
network: `requestClipboardSend()` always sets its own, and a refusal and every
other kind of notice draw none. The line only keeps the state clean.

Two guards keep a pointer that moved while the list was closed from choosing a
row: an opening forgets the pointer, and a meeting only notes it. With both
gone, two cases are red when they run alone: `a pointer moved while the list
was closed chose a row on opening`, and in `clipboard-window` `a pointer moved
inside a row's place while the window was hidden chose it`. With one of them
gone both cases stay green, because in these offscreen scenes a row was no
longer hovered after its item or its window had been hidden. Whether that also
holds for the layer-shell window on a desk was not observed. So one more case
starts the list again while its row is still hovered, and there
`pointer-remembered-on-open` is red.

The checks on a still pointer wait until Qt has told the row that it is under
the pointer. With a fixed wait of 60 ms `entry-chooses` was red at one check
in some runs and only at a later one in others.
## Any key or pointer movement turns the host panel back on

"Parity" is `python tests/host_hyprland_parity_contract.py`, which runs the
rendered host configuration in real Lua. "Render" is `tests/render.yml` with
`--skip-tags privileged`. Run on 2026-12-25, one break at a time; the file was
copied first and restored from the copy. Unless a row says otherwise the break
is in the host's `hyprland.lua.j2`.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `key-removed`, `pointer-removed` | One option is removed. | Parity: `the host never sets misc.key_press_enables_dpms`, `the host never sets misc.mouse_move_enables_dpms` |
| `key-false`, `pointer-false` | One option is `false`. | Parity: `misc.key_press_enables_dpms is not true: boolean false`, and the same for the pointer. Render, run for the key: `no longer turns the panel on at a key or a pointer movement` |
| `key-commented` | The line is a comment. | Parity: `the host never sets misc.key_press_enables_dpms` |
| `key-string` | The value is `"true"`, a string. | Parity: `misc.key_press_enables_dpms is not true: string true` |
| `key-outside-misc`, `pointer-outside-misc` | One option moves to the `input` table. | Parity: `key_press_enables_dpms is set outside misc: input.key_press_enables_dpms`, and the same for the pointer. Render, run for the pointer: the same words as above |
| `key-also-outside` | The option is in `misc` and in `input`. | Parity: `key_press_enables_dpms is set outside misc: input.key_press_enables_dpms` |
| `key-off-later` | A second `hl.config` below sets the option to `false`. | Parity: `misc.key_press_enables_dpms is not true: boolean false` |
| `guest-key` | The guest's `hyprland.lua.j2` sets the option. | Parity: `the guest touches display power: key_press_enables_dpms` |
| `idle-resume-removed` | `hypridle.conf.j2` loses its `on-resume`. | Parity: `hypridle render contract missing: on-resume = ...` |

All twelve were red, and the restored tree is green in both checks. Render was
also red with both options missing, before the change. These observations are
software verification only.

## Sfere in a small window

`python tests/sfere_view_contract.py` opens the page at each size of `SIZES`,
with the `small_window` machines of its fixture. Files are under
`roles/host_desktop_common/files/quickshell/hyperlab/`. Run on 2026-12-25,
each break alone in its own copy of the tree, with these scenes and those
without Machines and with a network the palette does not know; the message is
the one of the scene named, and other sizes were often red with it. The
previous shell is red in all eleven of these scenes: "the details under the
seal do not scroll".

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `details-do-not-scroll` | `SealPanel.qml`: the details' `interactive` is `false`. | 1280x720: "the line that says there is more of the details is wrong" |
| `facts-without-a-width` | `SealPanel.qml`: `factsWidth` is the panel's `share` alone. | 945x1037: "a text of the details passes the dividing line or is cut" |
| `room-from-the-heights-only` | `SfereView.qml`: `arrange` compares no pair of lines. | 1280x720: "words on the seal are drawn over other words" |
| `freshness-out-with-the-sentence` | `SfereView.qml`: the freshness line is visible only with the host's sentence. | 700x1000: "the freshness line is not on the seal" (first red as a wrong count of words; the check now comes before the count) |
| `spread-at-every-size` | `SfereView.qml`: the radius is always the most the stage allows. | no-machines: "at 1920x1080 the drawing is not the one of a full page" |
| `sentence-out-first` | `SfereView.qml`: the first step after the spread leaves the sentence out and keeps the isolation on the same line. | 760x900: "the words on the seal are not all there" |
| `height-not-looked-at` | `SfereView.qml`: a step is taken for its width alone, whatever it cuts off under the drawing. | 800x640 and 720x680: "the stage cuts more off the nearest network's words than before" |
| `no-step-for-a-low-page` | `SfereView.qml`: the sentence never goes without the isolation's own line. | 800x640 and 720x680: "the words on the seal are not all there" |
| `panel-takes-the-drawing` | `SfereView.qml`: the panel takes what it needs, whatever the drawing leaves. | 1280x720: "the stage cuts more off the nearest network's words than before" |
| `corner-words-forgotten` | `SfereView.qml`: the panel does not leave `cornerRoom`. | 620x1000: "words on the seal are drawn over other words" |
| `corner-room-from-the-hint` | `SfereView.qml`: `cornerRoom` measures the hint and not the Machines outside the seal. | 620x1000: "words on the seal are drawn over other words" |
| `cards-only-as-wide-as-the-room` | `SealPanel.qml`: the cards' `contentWidth` is their `width`. | 620x1000: "a card beside the details is cut and cannot be reached" |
| `floor-keeps-its-tilt` | `SfereView.qml`: the floor takes `tilt`, not `floorTilt`. | 1280x720: "a sphere does not stand on the floor's ring" |
| `list-loses-the-sentence` | `SfereView.qml`: `hostLine` says the sentence only while it is drawn. | 700x1000: "the list for a screen reader lost the host's sentence" |
| `page-keys-off` | `SfereView.qml`: the Page Down shortcut is off. | 1280x720: "Page Down does not reach every text of the details" |
| `page-keys-under-a-dialog` | `SfereView.qml`: the Page Down shortcut does not look at `view.enabled`. | 1280x720: "Page Down moves the details under a dialog" |
| `page-keys-on-another-tab` | `SfereView.qml`: the Page Down shortcut does not look at `view.shown`. | 1280x720: "Page Down moves the details of a hidden page" |
| `another-network-keeps-its-place` | `SealPanel.qml`: another network does not reset `contentY`. | 1280x720: "another network does not start from the top of its details" |
| `top-on-every-poll` | `SealPanel.qml`: `onDetailChanged` instead of `onShownNetworkChanged`. | 1280x720: "a poll moved the details" (green until the poll of the contract brought a change: the shell redraws nothing for the same rows) |
| `more-always-said` | `SealPanel.qml`: the thin line ignores `interactive`. | 945x1037: "the line that says there is more of the details is wrong" |
| `space-counted-as-more` | `SealPanel.qml`: the space under the rule's last line counts as text. | 1920x1080: the same message |
| `address-wraps` | `SealPanel.qml`: a fact's value is at most 120 pixels wide and wraps. | 1280x720: "an address is broken" |
| `one-row-whatever-the-width` | `SealPanel.qml`: `paired` is always true. | 700x1000: "the details leave no room for a card" |
| `width-of-the-shown-network` | `SealPanel.qml`: `widest` reads the shown network only. | 945x1037: "the details change width with the network" |

All twenty-four were red. These observations are software verification only.

## Observed networks of a drifted Machine

A registered Machine whose runtime does not match its record shows the networks
libvirt reports, when the rest of its metadata matches, and nothing else about
it changes. "Inventory" is
`python tests/c10_machine_cli_product_inventory_contract.py`; "showcase" is
`python tests/machine_showcase_contract.py`, whose `two_network_rows()` go
through the recorded provider. Run on 2026-12-25, each break in its own copy of
the tree; of the showcase only the row checks and the attachment scene ran. The
break is in the drift branch of `build_product_inventory()` unless the row names
another file.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `identity-asked-again` | The branch asks `network_identity()` again. | Inventory: `a drifted Machine with two networks published None`; showcase: `two network interfaces read None, not both networks` |
| `unresolved-falls-back` | Without resolved bridges the raw names are published. | Inventory: `a drifted Machine with an unresolved bridge published ['virbr-dev', 'virbr-nowhere']`; showcase: `an unresolved bridge published ['virbr-dev', 'virbr-nowhere']` |
| `names-not-checked` | A list is published whatever it holds. | Inventory: `a drifted Machine with an unnamed network published ['dev', None]`. Showcase stays green: the provider already withholds such a list. |
| `provider-keeps-unresolved` | `providers/domains.py` drops the bridge it cannot place and keeps the rest. | Showcase: `an unresolved bridge published ['dev']`. Inventory stays green: it does not run the provider. |
| `metadata-not-asked` | The branch does not ask `_runtime_metadata_matches()`. | Inventory: `a drifted Machine with another image published ['dev', 'lab']`. Showcase stays green: its record always matches. |
| `provenance-from-network` | The branch sets `provenance` from the first network. | Inventory: `a drifted Machine with two networks gained trust`; showcase: `two network interfaces gained trust or runtime agreement` |
| `first-network-only` | Only the first network is published. | Inventory: `a drifted Machine with two networks published ['dev']`; showcase: `two network interfaces read ['dev'], not both networks` |
| `view-first-group-only` | `MachineStage.qml` groups a Machine under its first network. | Showcase: `two networks must show one Machine, once in each group` |
| `tile-first-network-only` | `MachineTile.qml` shows the first network. | Showcase: `a card lost one of two networks or its drift warning` |

All nine were red, and the unbroken copy is green in both contracts. These
observations are software verification only.

## A network's port isolation is compared

The contract is `python tests/network_port_isolation_contract.py`, which runs
the comparator on every declared network against a copy shaped like libvirt's
own output. Each break is in `spec()` of
`roles/network_domains/files/network_xml_equivalent.py`. Run on 2026-12-26, one
break at a time; the file was copied first and restored from the copy. The
contract prints every wrong answer; the table names the ones that tell the
break apart, shown for `clean`.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `field-left-out` | `port_isolated` is not in the returned fields. | `clean: desired yes, current absent: exit 0, not 1`, and the same for the other three differing pairs |
| `any-depth` | `root.find(".//port")` instead of the direct child. | `clean: yes on both sides: exit 1, not 0`: the NAT port range is read first. `lab`, which has no NAT, stays green |
| `any-port-is-isolation` | `"yes"` when `root.find(".//port")` finds an element. | `clean: no isolation, only the live NAT port range: exit 1, not 0` |
| `absent-is-no` | An absent element is read as `"no"`. | `clean: desired absent, current no: exit 0, not 1`, and `clean: the drift report shows port_isolated as ['yes', 'no']` |

All four were red, and the restored file is green. These observations are
software verification only.
## One become prompt for a creation

Only `vm-create.yml` asks for the host password when a Machine is created; the
inventory step runs as the operator, and the provisioner refuses a plan that
gives it `-K`. "Plan" is `python tests/c10_machine_creation_plan_contract.py`;
"provisioner" is `python tests/host_machine_provision_contract.py`. "Alone"
calls one check of that file, because an earlier one is red first and would
hide it. Run on 2026-12-26: each file was copied first and restored from the
copy.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `inventory-prompt-planned` | `provision_steps()` gives the inventory step `-K` again. | Plan: `inventory step differs`; provisioner: `a projected server was not provisioned over the real CLI: refused: the inventory step is not the reviewed command` |
| `inventory-prompt-in-both` | `provision_steps()` and `reviewed_argv()` both have it again. | Plan: `inventory step differs`; `check_docs` alone: `server steps differ from docs/first-machine.md`; provisioner: `server provisioning failed: refused`; `check_real_cli` alone: `a server's inventory call differs` |
| `inventory-prompt-tolerated` | `valid_step()` accepts the inventory step with or without `-K`. | Provisioner: `tampered steps (inventory become prompt) ran or asked` |
| `create-prompt-dropped` | `reviewed_argv()` has no `-K` for the create step. | Provisioner: `server provisioning failed: refused: the create-domain step is not the reviewed command`; `check_plan_refusals` alone: `tampered steps (become prompt) ran or asked` |
| `inventory-task-escalates` | One task of `vm-guest-inventory.yml` has `become: true`. | Plan: `the inventory step has no become prompt, but its playbook escalates: [False, True]` |

All five were red, and the restored files are green. These observations are
software verification only: no real `ansible-playbook` ran the inventory step.

## A Machine's interface cannot turn port isolation off

The contract is `python tests/interface_port_isolation_contract.py`, which runs
the domain XML guard on the rendered domains with a `<port>` added to an
interface and compares its exit code and its exact lines. Each break is in
`tools/guest_xml_contract.py`. Run on 2026-12-26, one break at a time; the file
was copied first and restored from the copy. The table names the cases that
tell the break apart.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `first-interface-only` | `port_isolation_override()` looks only at the first interface. | `isolated='no' on a second interface`: the guard reports `interface_count: expected 1, got 2` instead |
| `actual-only` | `main()` runs the check on the actual XML only. | `isolated='no' on the expected side: exit 0, not 1` |
| `any-port-refused` | Any `<port>` is a problem. | `isolated='yes': exit 1, not 0` |
| `only-literal-no` | Only the value `"no"` is a problem. | `a <port> without the attribute: exit 0, not 1` |
| `printed-not-refused` | The problems are printed and the comparison goes on. | `isolated='no': exit 0, not 1`, and the same for the expected side and for `<port/>` |
| `skipped-with-a-legacy-flag` | The check is skipped when `--allow-legacy-shared-identity` is given. | `isolated='no' with every legacy flag`: the guard reports field drift and not the refusal. The exit code stays 1, so only the lines show it |
| `first-port-only` | Only the first `<port>` of an interface is read. | `a second <port> that says no: exit 0, not 1` |

All seven were red, and the restored file is green. These observations are
software verification only.

## The guest lifecycle's locks end with the boot

A lock on the image store outlived the power loss that stranded it
([problem](../problems/start-locks-outlived-a-boot.md)). Run on 2026-12-20,
each break in its own copy of the tree, with `test_start_locks`,
`test_lock_names`, `test_registry_lock`, `test_update_from_store_locks` and
`test_lock_tool` of `tests/guest_contract.py` (Start, Names, Registry, Update,
Tool) and `tests/guest_order_contract.py` (Order); all pass on the unbroken
tree.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `lock-on-the-store` | `guest_plan.py` puts the locks back in `store/state/locks`. | Start: `a lock of another boot refused the start`; `test_standard_plan`: `a lifecycle lock left /run` |
| `lock-always-replaced` | `acquire()` removes a held lock and takes it again. | Start: `other-01: gpu_lock_path: a second start ran in the same boot: ['domstate', 'start', 'domstate']`; Tool: `acquire accepted a held lock` |
| `check-always-passes` | `check()` returns at once. | Start: `validation ran on a Machine another operation holds`; Tool: `check accepted a held lock` |
| `lock-made-if-missing-only` | The atomic `mkdir` becomes a look, then, 0.1 s later, a `mkdir` that tolerates an existing lock. | Tool: `one lock, taken by many at once: [0, 0, 0, 0, ...]` |
| `refusal-without-path` | The refusal says "The lock". | Start: `the refusal does not name the lock` |
| `refusal-without-age` | The refusal has no age. | Start: `no age` |
| `refusal-without-remedy` | The refusal has no `rmdir` command. | Start: `the refusal does not say what to do` |
| `capacity-before-gpu` | The two acquisitions of `start.yml` swap. | Start: `gpu_lock_path: the refusal does not name the lock`; Order: the list of locks taken |
| `capacity-not-released` | `start.yml` loses the capacity release. | Start: `a start left ['capacity_lock_path'] behind`; Order: `Release the global start-capacity lock is not in an always section` |
| `lock-by-hand` | The capacity lock is taken with `mkdir` again. | Order: `start.yml: Acquire the global start-capacity lock takes a lock by hand` |
| `registry-lock-on-the-store` | `main.yml` takes `registry.lock` in the store. | Order: the list of locks taken |
| `machine-lock-named-like-a-global` | The Machine's own lock is `<name>.lock` again. | Names: `Machine capacity shares a lock path`; `test_standard_plan` |
| `capacity-only-for-vfio` | Both capacity tasks run only for a GPU Machine. | Start: `plain-01: capacity_lock_path: a second start ran in the same boot: ['domstate', 'start', 'domstate']`; Names: the memory gate without `capacity.lock` |
| `capacity-release-only-for-vfio` | Only the release is restricted. | Names: `capacity: start left [.../capacity.lock] behind` |
| `capacity-release-without-ownership` | The release loses `guest_capacity_lock_acquire.rc == 0`. | Start: `a refused start changed [...]`; Order: `runs for a lock it did not take` |
| `gpu-release-without-ownership` | The same for the GPU release. | Start: `a refused start changed [...]`; Order: `runs for a lock it did not take` |
| `registry-release-without-ownership` | The same for the registry release of `main.yml`. | Registry: `a refused create removed the registry lock of another operation: []`; Order: `runs for a lock it did not take` |
| `registry-not-taken-for-reset` | Reset no longer takes `registry.lock`. | Registry: `reset ran beside another one` |
| `update-lists-only-gpu-locks` | The update's command lists only `gpu.lock`. | Update: `the procedure does not show the older start: ['gpu.lock']` |
| `linked-directory-followed` | The locks' directory is opened without `O_NOFOLLOW`. | Tool: `link: check: ... returncode=0` |
| `writable-directory-used` | Its mode is not checked. | Tool: `group-writable: check: ... returncode=0` |
| `foreign-directory-used` | Its owner is not checked. | Tool: `check used another account's directory` |
| `planted-file-called-a-lock` | A lock that is not a directory is reported as held. | Tool: `link to a directory: guest lock refused: [Errno 20] Not a directory: 'gpu.lock'` |
| `planted-link-called-a-lock` | The planted link is followed when it is reported. | Tool: `link to a directory: guest lock refused: [Errno 20] Not a directory: 'gpu.lock'` |
| `unnormalized-path` | A path with `..` is accepted. | Tool: `.../locks/../gpu.lock was accepted as a lock path` |

All twenty-five were red. `unnormalized-path` was green at first: the case ran
when the directory was missing, so the path failed for another reason; it now
runs while the directory exists.

Added on 2026-12-21, run the same way. A filled directory in place of a lock
is not one, and the check before the acquisition is the only refusal for
validation and for a dry run while another operation holds the Machine:
neither takes the Machine's own lock.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `filled-directory-called-a-lock` | A directory that holds something is reported as a held lock. | Tool: `filled directory: ... was taken 0 s ago ... sudo rmdir` |
| `precheck-removed` | `main.yml` loses the check of the Machine's lock and its assertion. | Order: `main.yml: no check of the lock`; Start cannot cut its tasks (`ValueError`, the first task it runs is gone) |
| `precheck-not-enforced` | Only the assertion is removed. | Start: `validation ran on a Machine another operation holds`; Order: `the check of the lock is not enforced at once` |
| `precheck-not-in-a-dry-run` | The check loses `check_mode: false`. | Start: `a dry run ran on a Machine another operation holds`; Order: `the check of the lock skips an operation or a dry run` |
| `precheck-not-for-validation` | The check and its assertion skip `validate`. | Start: `validation ran on a Machine another operation holds`; Order: `the check of the lock skips an operation or a dry run` |
| `precheck-after-the-acquisition` | The check and its assertion move below the acquisition. | Order: `the lock is taken before it is checked`; Start: the first start fails |

All six were red. The twenty-five above were run again on this tree and were
red too; the two planted ones now stop at the open that reads the directory,
which follows no link, before the report they break.

Added on 2026-12-26, run the same way. A start now reads the receipt and the
power state again under its locks, so a completed one calls `domstate`,
`start`, `domstate`. A dry run of a start takes the GPU and capacity locks for
a short time and gives them back; it never takes the Machine's own.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `dry-run-takes-no-start-lock` | The four GPU and capacity tasks of `start.yml` lose `check_mode: false`. | Start: `the locks a dry run held at its gates: [['vfio-registry', []], ['memory', []]]` |
| `dry-run-keeps-its-locks` | Only the two releases lose it. | Start: `a dry run left ['capacity_lock_path', 'gpu_lock_path'] behind` |
| `dry-run-takes-the-machine-lock` | The Machine's lock is acquired in a dry run too. | Start: `the locks a dry run held at its gates: [['vfio-registry', ['vm-debian-test.lock', 'capacity.lock', 'gpu.lock']], ...]` |
| `page-names-the-store` | `docs/playbooks.md` gives the store's directory for the start locks. | Update: `docs/playbooks.md names ['/var/lib/libvirt/images/hyperlab/state/locks/'] for the start locks` |

All four were red. The thirty-one above were run again on this tree: thirty
were red, and `lock-made-if-missing-only` was green in that run, with 0.01 s
between its look and its `mkdir`. The test sees that break only when two of
its twelve processes fall into the gap: of six runs each, none was red with no
added delay, four with 0.01 s and all six with 0.1 s, which the row now names.
## A profile restarts a Machine only while it is being created

"Restart" is `python tests/guest_profile_restart_contract.py`, which runs the
two roles through Ansible against a simulated guest; "workstation" is
`python tests/workstation_guest_contract.py`. Run on 2026-12-26, each break in
its own copy of the tree. `restart-into-zen.yml`, `arch-zen.yml` and the
defaults are those of `workstation_kernel`; "the driver role" is
`roles/guest_gpu_nvidia/tasks/main.yml`. Workstation stays green unless the row
names it.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `kernel-sudo-rule-ignored` | `restart-into-zen.yml` does not refuse when cloud-init's sudo rule is gone. | Restart: `contract 3, used-stock: a Machine in use is restarted` |
| `driver-sudo-rule-ignored` | The same in the driver role. | Restart: `contract 3: a Machine in use is restarted for its driver` |
| `sudo-rule-link-accepted` | In `restart-into-zen.yml` a link at that path counts as the rule. | Restart: `contract 3, used-linked: a Machine in use is restarted` |
| `driver-sudo-rule-link-accepted` | The same in the driver role. | Restart: `contract 3: a link in place of the sudo rule restarts the guest for its driver` |
| `sudo-rule-renamed` | The default names another file than the one `guest_access_close` removes. | Restart: `the simulated guest does not know` the path, reported as `the simulation is incomplete` |
| `facts-not-read-again` | The kernel fact is not read after the restart. | Restart: `contract 1, a first creation with playbooks/guest-arch-gaming-clean.yml: the profile stops` |
| `only-the-word-zen` | The build tree is not part of the condition. | Restart: `contract 2, a newer Zen replaced the running one: the profile stops` |
| `only-the-headers` | The word `-zen` is not part of the condition. | Restart: `contract 5, stock: 0 restarts, not one` |
| `driver-restart-after-alias` | The driver's restart comes after the checks of the DRM alias. | Restart: `contract 4, nouveau: the DRM alias is judged before the restart` |
| `driver-restart-before-handlers` | It comes before the initramfs is rebuilt. | Restart: `contract 4, a card with nouveau: the profile stops` |
| `kernel-proof-dropped` | Nothing requires Zen with its headers after the restart. | Restart: `contract 5, stock: the run does not say 'guest-01 restarted but runs 7.2.5-arch1-1'` |
| `driver-proof-dropped` | Nothing requires the driver after the restart. | Restart: `contract 5, nouveau: the profile goes on` |
| `condition-on-each-task` | The condition is on a block in `restart-into-zen.yml`, not on its include, so it is read again after the restart. | Restart: `contract 5, old-zen: the run does not say 'guest-01 restarted but runs 7.2.4-zen1-1-zen'` |
| `personal-default-zen` | The default kernel profile is `arch-zen`. | Workstation: `a playbook that names no kernel leaves the stock one: arch-zen`; restart: `guest-arch-personal: the simulation is incomplete` |
| `check-run-silent` | A check run does not say that it would restart. | Restart: `contract 7: a check run does not say that it would restart` |
| `check-run-judges` | A check run judges the restart it did not do. | Restart: `contract 7: a check run judges a restart it did not do` |
| `longer-restart` | The restart into Zen may take 15 minutes. | Restart: `a guest gets another time than 5 minutes to come back` |
| `wrong-fact-filter` | The facts read again are filtered to `ansible_kernel_version`. | Restart: `the role's setup arguments do not read the running kernel` |
| `restart-before-grub` | The restart comes before GRUB has its Zen entry. | Workstation: the order assertion. Restart stays green: the simulated guest boots Zen as soon as it is installed. |

All nineteen were red, and the unbroken copy is green in both contracts. These
observations are software verification only: no guest was restarted.
## New Machine offers Gaming (clean), with a disk that holds games

"Plan" is `python tests/c10_machine_creation_plan_contract.py`, "published" is
`python tests/c10_published_template_contract.py`, "schema" is
`python tests/c10_machine_factory_schema_contract.py` and "agreement" is
`python tests/c10_machine_create_plan_contract.py`. Run on 2026-12-26, each
break in its own copy of the tree, all four contracts each time. The column
names every contract that was red and the diagnostic of the first one. "The
factory" is `machine_factory.py`; "the field" is `minimum_disk_gib`.

| Mutation | Break | Observed red |
| --- | --- | --- |
| `ready-sizes-ignore-the-field` | Balanced and Performance leave the field out of their `max`. | Plan, published, schema, agreement: `disk_gib must be at least 100`: the final check refuses the size the factory chose |
| `custom-ignores-the-field` | `custom_limits` reports the image's size as the floor. | Plan, published: `gaming-clean sizes:` with 2 for 100 |
| `custom-floor-not-enforced` | `_resource_values` compares the disk with the image alone. | Plan, published, agreement: `accepted what must be refused (disk_gib must be at least 100)` |
| `plan-ignores-the-field` | `creation_plan` passes 1 for the Template's value. | Plan, agreement: `gaming-clean sizes:` with 20 and 40 |
| `factory-ignores-the-field` | `materialize_machine` passes 1 for it. | Plan, published, schema, agreement: `accepted what must be refused (disk_gib must be at least 100)` |
| `applied-to-every-template` | A Template without the field gets 100. | Plan, published, schema: `custom limits do not come from the image:` with 100 for 2 |
| `gaming-dirty-ready` | `gaming-dirty` is ready on the `arch` image. No longer a break: it is ready since the change in the next section. | Plan, published: `gaming-dirty is a draft and was offered` |
| `gaming-clean-back-to-draft` | `gaming-clean` is a draft. | Plan, published: `gaming-clean is not offered` |
| `gaming-clean-loses-its-disk` | Its field is removed. | Plan, published: `gaming-clean sizes:` with 20 and 40 |
| `gaming-clean-standard` | It also offers the standard device. | Published: `gaming-clean device_capabilities:` |
| `gaming-clean-disposable` | It also offers disposable Machines. | Plan, published: `offers something else than a permanent Machine with the card on clean` |
| `gaming-clean-on-dirty` | Its network and GPU class are `dirty`. | Plan, published: the same line |
| `gaming-runs-the-dirty-profile` | hyperlabctl's table gives it the playbook of `gaming-dirty`. | Plan, published: `gaming-clean is not provisioned by its own profile` |
| `schema-without-maximum` | The schema drops `max: 2048`. | Schema: `the schema's answer to minimum_disk_gib 2049 is wrong` |
| `schema-without-minimum` | The schema drops `min: 1`. | Schema: `the schema's answer to minimum_disk_gib 0 is wrong` |
| `factory-takes-any-integer` | The factory drops the range. | Schema: `the factory's answer to minimum_disk_gib 0 is wrong` |
| `factory-takes-a-boolean` | The factory drops the boolean check. | Schema: `the factory's answer to minimum_disk_gib True is wrong` |
| `null-is-no-minimum` | The factory reads `null` as no field. | Schema: `the factory's answer to minimum_disk_gib None is wrong` |
| `minimum-ignores-the-field` | The `minimum` size leaves the field out of its `max`. | Schema: `disk_gib must be at least 30`. The other three stay green: no ready Template offers `minimum` |
| `minimum-size-broken` | `_resource_values` names the image's memory floor otherwise than its `minimum` size does. | Schema: `NameError: name 'memory_floor' is not defined`. The other three stay green, for the same reason |
| `games-section-creates-the-draft` | The guide's section creates `gaming-dirty`. | Plan: `the section 'A Machine for games' creates something else` |
| `games-section-loses-looking-glass` | Its command has no `--looking-glass-mode`. | Plan: `makes games with another Looking Glass mode than the shell` |
| `games-section-loses-playbook` | It says "the games playbook". | Plan: `does not name playbooks/guest-arch-gaming-clean.yml` |

All twenty-three were red and the unbroken copy is green in the four contracts.
These observations are software verification only: no Machine was created and
no game was played.

## A Machine's windows reach the host through one filter

The check is `python tests/guest_app_filter_contract.py`: the real
`tools/guest_app_filter.py` between raw clients and a fake compositor, on
sockets in a temporary directory. Run on 2026-12-26, each break in its own copy
of the two files. "Never closed" stands for the diagnostic `contract 7: <the
case> does not close the client`.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `every-interface-announced` | `announce` does not look at the allowlist. | `contract 1: a client sees` the primary selection and the other hidden interfaces |
| `version-not-capped` | The compositor's version is announced as it is. | `contract 1: a version the filter does not know is announced` |
| `hidden-end-announced` | The end of every global is announced. | `contract 1: the end of a hidden global is announced, or a shown one's is not` |
| `bind-trusts-the-number` | `bind` does not compare the interface's name. | `contract 2: a bind to a shown number with a hidden interface does not close the client` |
| `bind-trusts-the-version` | `bind` does not compare the version. | `contract 2: a bind to a version above the announced one does not close the client` |
| `removed-number-still-trusted` | A number keeps its old interface when a hidden one gets it. | `contract 2: a bind to a number that went to a hidden interface does not close the client` |
| `host-clipboard-forwarded` | The events of `wl_data_device` and `wl_data_offer` pass. | `contract 3: the guest hears of the host's clipboard` |
| `host-offer-kept` | The compositor's offer is not destroyed. | `contract 3: the host's offer is not destroyed exactly once each time` |
| `set-selection-forwarded` | `set_selection` passes. | `contract 4: set_selection reaches the compositor` |
| `types-forwarded` | The types of a copy pass. | `contract 4: the compositor hears what was copied` |
| `drag-forwarded` | `start_drag` passes. | `contract 4: start_drag reaches the compositor` |
| `drag-not-cancelled` | The client of a refused drag hears nothing. | `contract 4: a refused drag is not cancelled for its client` |
| `source-kept-local` | A copy is not created at the compositor, so the numbers have a gap there. | `contract 4: a source's number is never given back` |
| `title-changed` | A title is cut to four bytes. | `a title or an application name is changed on the way` |
| `owner-leaves-silently` | The selection of a client that left is dropped without telling the others. | `contract 5: nobody says that the owner left` |
| `copy-outlives-its-owner` | The copies of a closed client stay alive. | `the pasted text never ends` |
| `offer-numbers-never-reused` | The number of a destroyed offer is not used again. | `contract 5: the offer does not come before the keyboard focus`, with number 0xff000002 in place of the first |
| `focus-without-offer` | The keyboard focus comes without a new offer. | `contract 5: the offer does not come before the keyboard focus` |
| `descriptors-with-the-first-message` | Descriptors go out with the first message in the buffer. | `contract 6, joined: the descriptor does not arrive with its own message` |
| `missing-descriptor-accepted` | A message may lack its descriptor. | Never closed: `a pool without its descriptor` |
| `any-size` | No largest message. | Never closed: `a message above the limit` |
| `any-alignment` | A size need not be a multiple of four. | Never closed: `a misaligned message` |
| `number-reused` | A number in use may be taken again. | Never closed: `a number in use` |
| `object-kind-unchecked` | The objects in a request are not looked at. | Never closed: `an object argument that does not exist` |
| `dead-object-used` | A destroyed object still takes requests. | Never closed: `a request on a destroyed object` |
| `version-of-a-request-ignored` | A request of a later version than the object is accepted. | Never closed: `a request of a later version` |
| `truncated-descriptors-ignored` | Descriptors the kernel dropped are not noticed. | Never closed: `250 descriptors at once` |
| `held-descriptors-unbounded` | No bound on descriptors without a message. | Never closed: `descriptors without a message, a few at a time` |
| `types-unbounded`, `type-length-unbounded` | No bound on the types of a copy, or on their length. | Never closed: `too many types`, `a type that is too long` |
| `sources-unbounded`, `devices-unbounded`, `objects-unbounded` | No bound on that kind of object. | Never closed: `copies without end`, `data devices without end`, `objects without end` |
| `queue-unbounded` | No bound on what waits for a client. | `contract 7: a client that does not read is never closed` |
| `unread-descriptors-unbounded` | No bound on descriptors a client leaves unread. | `contract 7: descriptors without end wait for a client` |
| `prompt-client-counted-as-late` | What a client has read stays counted as unread. | `a client that broke no rule was closed`, with the filter's reason `it does not read what it is sent` |
| `prompt-compositor-counted-as-late` | The same for the compositor. | `a round trip: not within 10 s` |
| `reading-asked-after-a-write` | Whether the other end has read is asked between two writes, not before the first. | `a round trip: not within 10 s` |
| `descriptors-pile-up-at-the-compositor` | Descriptors are written to a compositor that has not read the earlier ones. | `contract 7: 278 descriptors wait at a compositor that does not read` |
| `waiting-descriptors-forgotten` | Nothing looks again whether the compositor has read. | `a round trip: not within 10 s` |
| `waiting-for-the-compositor-spins` | The filter asks to write while it has to wait. | `contract 7: the filter spins while the compositor is behind` |
| `room-without-the-turn` | The limit of open files leaves no room for what one turn brings before the bound is judged. | `a client that broke no rule was closed`, with the filter's reason `too many descriptors at once` |
| `accept-failure-ends-the-process`, `host-socket-failure-ends-the-process` | An error for want of descriptors is not caught at that call. | `contract 7: a client is accepted without a descriptor left`, with the traceback |
| `accept-failure-spins` | The filter tries again at once. | `contract 7: the filter spins when no descriptor is left` |
| `clients-unbounded` | No bound on clients. | `contract 7: a client above the limit is not closed` |
| `offers-unbounded` | Offers are made to a client that destroys none. | `contract 7: 527 offers wait for one client` |
| `pastes-unbounded` | Every paste is passed to an owner that does not answer. | `the filter closed a client that broke no rule`: the owner |
| `slow-compositor-not-held` | The client is read while the compositor is behind. | `contract 7: a slow compositor costs a client its connection` |
| `closed-client-keeps-descriptors` | A closed connection does not close the descriptors it held. | `the pasted text never ends` |
| `closed-client-kept` | What the filter knew of a closed client stays with an offer that another client keeps. | `contract 7: clients that left still take 20 MiB` |
| `last-error-lost` | The compositor's last error is not written to the client. | `the compositor's error is lost` |
| `never-idle` | The process stays for an hour after its last client. | `contract 8: the filter does not end by itself` |
| `idle-not-restarted` | A second client does not start the ten seconds again. | `contract 8: the filter ends 0.0 s after the last client` |
| `unused-filter-stays` | A filter that no client ever uses stays for an hour. | `a filter that nobody uses stays` |
| `socket-left` | The socket is not removed. | `a stopped filter leaves its socket` |
| `any-file-removed` | Whatever is at the path is removed. | `the filter removes a file it did not make` |
| `socket-open-to-others` | The socket is made with mode 0666. | `the socket is srw-rw-rw-` |
| `shared-directory`, `linked-directory` | The directory's mode, or a link in its place, is accepted. | `the filter starts with a directory others can enter`, `... behind a link` |
| `table-of-another-event` | One event in the table has an argument more. | `the events of wl_keyboard are not those of the installed Wayland files` |

All were red, and the unbroken copy is green. The numbers in "278 descriptors"
and "527 offers" depend on the computer. `any-alignment` was green at
first: the case sent the whole message, and its wrong length was refused later
by another rule. It now sends only the header. Without the Wayland files of the
desktop the last row cannot be seen; the contract then says that it compared 0
interfaces. These observations are software verification only: no compositor, no
Waypipe and no Machine took part.
## A Machine cannot put itself to sleep

The domain template turns off both sleep states of a guest, and a Machine
defined before that still validates. Run on 2026-12-26 with
`test_domain_templates` of `tests/guest_contract.py`, each break alone in
`roles/guest/templates/domain.xml.j2` unless the row names another file, which
was copied first and restored from the copy.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `pm-removed` | The template has no `<pm>`. | `the domain has 0 <pm> elements, not one` |
| `memory-sleep-on` | `suspend-to-mem` is `enabled="yes"`. | `the guest can put itself to sleep: [..., ('suspend-to-mem', [('enabled', 'yes')])]` |
| `disk-sleep-on` | `suspend-to-disk` is `enabled="yes"`. | `the guest can put itself to sleep: [('suspend-to-disk', [('enabled', 'yes')]), ...]` |
| `memory-sleep-left-to-qemu` | `<pm>` has no `suspend-to-mem`. | `the guest can put itself to sleep: [('suspend-to-disk', [('enabled', 'no')])]` |
| `disk-sleep-left-to-qemu` | `<pm>` has no `suspend-to-disk`. | `the guest can put itself to sleep: [('suspend-to-mem', [('enabled', 'no')])]` |
| `standard-only` | `<pm>` is left out of a VFIO Machine. | `the domain has 0 <pm> elements, not one`, on the VFIO render |
| `vfio-only` | `<pm>` is left out of a standard Machine. | The same, on the standard render |
| `not-for-permanent-standard` | `<pm>` is left out of a permanent Machine without a GPU. | The same, on the permanent standard render only |
| `older-machine-refused` | `tools/guest_xml_contract.py` compares whether `<pm>` is there. | `a Machine defined before <pm> is refused: ... pm: expected True, got False` |

All nine were red, and the restored files are green. These observations are
software verification only: no guest was started.
## Waypipe on both desktops

`python tests/m11_control_center_contract.py` reads the package lists of the two
desktop roles and the rows of `docs/third-party-licences.md`. Run on 2026-12-26,
each break restored before the next.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `host-without-waypipe` | `waypipe` leaves the host list. | `host_desktop_sway installs waypipe 0 times, not once` |
| `host-without-bubblewrap` | `bubblewrap` leaves the host list. | `host_desktop_sway installs bubblewrap 0 times, not once` |
| `host-waypipe-commented` | The host entry is only a comment. | `host_desktop_sway installs waypipe 0 times, not once` |
| `host-waypipe-removed-list` | The entry moves to `host_desktop_sway_removed_packages`. | `host_desktop_sway installs waypipe 0 times, not once` |
| `host-bubblewrap-twice` | The host list names `bubblewrap` a second time. | `host_desktop_sway installs bubblewrap 2 times, not once` |
| `guest-without-waypipe` | `waypipe` leaves the guest list. | `guest_desktop_hyprland installs waypipe 0 times, not once` |
| `licence-row-missing` | The table loses the `bubblewrap` row. | `the licence table records bubblewrap as installed by []` |
| `licence-row-host-only` | The `waypipe` row names only the host role. | `the licence table records waypipe as installed by ['host_desktop_sway']` |

All eight were red, and the unbroken tree is green. These observations are
software verification only: no package was installed.
## New Machine offers Gaming (dirty)

"Plan" and "published" are the contracts of the section above. Run on
2026-12-26, each break in its own copy of the tree, both contracts each time.
The column names every contract that was red and the diagnostic of the first
one. "The template" is `templates/gaming-dirty.yml`; "the guide" is the section
"Mods and other launchers" of `docs/first-machine.md`.

| Mutation | Break | Observed red |
| --- | --- | --- |
| `gaming-dirty-back-to-draft` | The template is a draft. | Plan, published: `gaming-dirty is not offered` |
| `gaming-dirty-on-clean-too` | The template lists `clean` beside `dirty`. | Plan, published: `a gaming Template has exactly one network`: the catalogue refuses the Template before the contract reads its networks |
| `gaming-dirty-wears-the-clean-profile` | Its `workspace_profile` is `gaming-clean`. | Plan, published: `mods-test records another profile than its playbook applies`. The playbook comes from the Template's id, so the steps alone would not change |
| `gaming-dirty-loses-its-disk` | `minimum_disk_gib` is removed. | Plan, published: `gaming-dirty sizes:` with 20 and 40 |
| `gaming-dirty-standard` | It also offers the standard device. | Published: `gaming-dirty device_capabilities:` |
| `gaming-dirty-disposable` | It also offers disposable Machines. | Plan, published: `offers something else than a permanent Machine with the card on dirty` |
| `gaming-dirty-takes-the-lab-class` | It also allows the GPU class `lab`. | Published: `gaming-dirty gpu_handoff_profiles:` |
| `gaming-dirty-takes-the-clean-class` | It also allows the GPU class `clean`. | Plan, published: `GPU profile clean is above the class of every network this Template offers` |
| `gaming-dirty-loses-the-account-warning` | The description no longer says never to sign in with an account that owns purchases. | Published: that sentence, beside the description |
| `mods-run-the-clean-profile` | hyperlabctl's table gives it the playbook of `gaming-clean`. | Plan, published: `gaming-dirty is not provisioned by its own profile` |
| `mods-section-creates-the-clean-one` | The guide creates `gaming-clean`. | Plan: `the section 'Mods and other launchers' creates something else` |
| `mods-section-loses-looking-glass` | Its command has no `--looking-glass-mode`. | Plan: `makes mods with another Looking Glass mode than the shell` |
| `mods-section-loses-playbook` | It says "the mods playbook". | Plan: `does not name playbooks/guest-arch-gaming-dirty.yml` |
| `mods-section-loses-network` | Neither of its two sentences on the network names `dirty`. | Plan: `does not name dirty` |

All fourteen were red and the unbroken copy is green in both contracts. The
last one stayed green while only the first of the two sentences was broken: the
contract asks that the section names the network, not how many times. These
observations are software verification only: no Machine was created and no game
was played.
## A lease plan has two reviewed shapes, and no other plan changes

"Shapes" is `python tests/gpu_lease_shapes_contract.py` and "hook" is
`python tests/gpu_handoff_xml_contract.py`. Run on 2026-12-26, each break in
its own copy of the tree, both contracts each time. The first nineteen breaks
are in `roles/guest/templates/domain.xml.j2`, the next six in
`tools/guest_plan.py`, the last two in `schemas/vm-spec.v1.yml`. The hook stays
green unless the row names it.

| Mutation | Break | Observed red |
| --- | --- | --- |
| `gpu-functions-left-in` | The GPU functions are rendered in the GPU-less shape too. | Shapes: `contract 2: the shapes differ in something else than the GPU, Looking Glass and the pinning`; hook: `helper answered 'passthrough\n', not 'none\n'` |
| `command-line-left-in` | So is the Looking Glass command line. | Shapes: the XML does not parse, `unbound prefix`; hook: `helper answered '', not 'none\n'` |
| `namespace-left-in` | So is its namespace, alone. | Shapes: `contract 2: the GPU-less shape still names the qemu namespace` |
| `cputune-left-in` | So are `iothreads` and `cputune`. | Shapes: `contract 2: the shapes differ in something else` than the reviewed parts |
| `topology-left-in` | So is the pinned topology. | Shapes: the same line |
| `disk-iothread-left-in` | So is the disk's `iothread`. | Shapes: the same line |
| `balloon-returns` | The GPU-less shape gets the balloon of a standard Machine. | Shapes: the same line |
| `attribute-dropped` | Neither shape carries `gpu-lease`. | Shapes: `contract 2: the GPU-less shape does not say gpu-lease=without` |
| `attribute-only-with-gpu` | Only the GPU shape carries it. | Shapes: the same line |
| `attribute-only-without-gpu` | Only the GPU-less shape carries it. | Shapes: `contract 2: the GPU shape does not say gpu-lease=with` |
| `without-means-with` | The table of shapes answers `with` for `without`. | Shapes: `contract 2: the GPU-less shape still names the qemu namespace`; hook: `helper answered 'passthrough\n', not 'none\n'` |
| `attribute-for-every-plan` | A plan without the lease carries the attribute. | Shapes: `contract 3: a VFIO plan without the lease carries gpu-lease` |
| `shape-obeyed-without-lease` | A plan without the lease follows `guest_gpu_render`. | Shapes: `contract 3: a VFIO plan without the lease follows the shape without` |
| `preamble-adds-a-line` | The last `set` line keeps its newline. | Shapes: `contract 3: a VFIO render gained text around its domain` |
| `plan-key-required` | The template reads `gpu_lease` without a default. | Shapes: `contract 3: a VFIO plan without the lease follows the shape None`: a plan built by hand renders otherwise |
| `default-without` | The default shape is `without`. | Shapes: `contract 5: a lease plan does not render the GPU shape by itself` |
| `no-default` | The shape has no default. | Both: `'guest_gpu_render' is undefined` |
| `empty-shape-is-the-default` | An empty shape counts as none. | Shapes: `contract 5: the shape '' rendered a domain` |
| `unknown-shape-accepted` | The shape is not looked up in the table. | Shapes: `contract 5: the shape 'Without' rendered a domain` |
| `windows-accepted` | The planner does not ask for a Linux image. | Shapes: `contract 1: the lease on a Windows image is not refused` |
| `standard-device-accepted` | It does not ask for the vfio device. | Shapes: `contract 1: the lease on a standard device is not refused` |
| `no-standard-support-accepted` | It does not ask for an image with `standard` support. | Shapes: `contract 1: the lease on an image without standard support is not refused` |
| `any-value-accepted` | It takes any value. | Shapes: `contract 1: the lease on the value 'required' is not refused` |
| `null-is-no-lease` | It reads an explicit `null` as no key. | Shapes: `contract 1: the lease on the value None is not refused` |
| `plan-key-missing` | The plan has no `gpu_lease`. | Shapes: `KeyError: 'gpu_lease'`; hook: `helper answered 'passthrough\n', not 'none\n'` |
| `schema-any-text` | The schema takes any text. | Shapes: `contract 1: the schema's answer to 'required'` |
| `schema-without-the-key` | The schema does not know the key. | Shapes: `contract 1: the schema refuses a lease spec` |

All twenty-seven were red and the unbroken copy is green in both contracts.
`namespace-left-in` was green in a first run: the contract looked for `qemu:`,
which the declaration `xmlns:qemu=` does not contain. It now looks for the
namespace itself. These observations are software verification only: no Machine
was started without its GPU.

## Machine SSH pins live in a file only the platform writes

The checks are functions of `tests/guest_inventory_contract.py`, which runs the
real publisher and the real lookup of `playbooks/guest-close-access.yml` in a
temporary home, and `python tests/host_machine_provision_contract.py` for the
last row. Run on 2026-12-26, each break in its own copy of the tracked files.
Run one function with:

```bash
python -c 'import sys; sys.path.insert(0,"tests"); import guest_inventory_contract as t; t.check_pin_file()'
```

| Mutation | Break | Focused check | Observed red |
| --- | --- | --- | --- |
| `pin-into-known-hosts` | The pin task writes `~/.ssh/known_hosts` again. | `check_operator_known_hosts` | exit 1 at `no known_hosts`, the first publication |
| `record-names-known-hosts` | The record's `UserKnownHostsFile` is `~/.ssh/known_hosts`. | `check_operator_known_hosts` | `ssh -G` shows `home/.ssh/known_hosts` |
| `record-updates-host-keys` | The record adds `-o UpdateHostKeys=yes`. | `check_operator_known_hosts` | `an ssh that uses the record may write the pin file` |
| `no-advice` | The message about the operator's own entries is never printed. | `check_operator_known_hosts` | `plain entries`, with the output that lacks it |
| `unreadable-refuses` | A failed lookup in `~/.ssh/known_hosts` fails the play. | `check_operator_known_hosts` | exit 1 at `no known_hosts` |
| `link-followed` | The inspection of the SSH inputs follows links. | `check_pin_file` | `link to a file (): accepted as the pin file` |
| `not-created-privately` | The new pin file gets mode 0644. | `check_pin_file` | `the new pin file: 0o100644` |
| `created-before-the-lock` | Inspection, refusal and creation move above the shared pin lock. | `check_pin_file` | `the pin file was created without the shared lock` |
| `check-mode-refuses` | The search does not allow for a missing pin file in check mode. | `check_pin_file` | `check mode without a pin file` |
| `missing-key-accepted` | A missing private key passes the refusal, as a missing pin file does. | `check_pin_file` | `no private key` |
| `close-access-without-f` | The close-access lookup has no `-f`. | `check_close_access_lookup` | `close-access does not find the published pin` |
| `close-access-reads-known-hosts` | That lookup reads `~/.ssh/known_hosts`. | `check_close_access_lookup` | `close-access does not find the published pin` |
| `verify-expects-known-hosts` | `validate_pinned_ssh` expects `~/.ssh/known_hosts`. | `host_machine_provision_contract.py` | `sudo: wrong failed check`: Verify stops at the pinned SSH |

All thirteen were red, and the unbroken tree is green in both contracts. The
duplicate, RSA, ECDSA, `@revoked` and `@cert-authority` refusals above now run
on the pin file. These observations are software verification only: libvirt's
answers are stubs and no Machine was reached.
## An application window names its Machine by the host's evidence

The check is `python tests/guest_app_surface_provenance_contract.py`. Resolver
is `tools/surface_provenance.py`, Registry is
`tools/hyperlabctl/hyperlabctl/surface_registry.py`, Shell is
`ShellState.qml`. Run on 2026-12-26; after each break the file was copied back.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `arguments-unchecked` | Resolver: the command line is not compared. | `contract 2: another Machine's socket is shown as a Machine's` |
| `script-alone-checked` | Resolver: only the part up to the script is compared. | The same line |
| `extra-arguments-pass` | Resolver: what follows the socket is not compared. | `contract 2: an argument more is shown as a Machine's` |
| `start-time-unchecked` | Resolver: the registered start time is not compared. | `contract 2: another start time is shown as a Machine's` |
| `registry-names-the-executable` | Resolver: a filter's executable is compared with its registry entry only. | `contract 2: an executable that only the registry names is shown as a Machine's` |
| `request-names-the-executable` | Registry: any executable is accepted in a request for this kind. | `contract 2: the registry takes the executable` of the installed version `from a request` |
| `machine-from-the-class` | Resolver: a class that is a Machine's name replaces the registered Machine. | `contract 1: the filter's window that calls itself 'srv-tz-01'` ... `does not read sid on dev` |
| `entry-names-the-link` | Registry: the entry records `/usr/bin/python3` and not the file it leads to. | `contract 1: the filter's window that calls itself 'kitty'` ... `does not read sid on dev` |
| `filter-names-itself` | Resolver: an unregistered filter takes the Machine its command line names. | `contract 3: a filter nobody registered is shown as a Machine's` |
| `one-python-version` | Resolver: the executable is `python3.14`. | `contract 4: a filter on the new Python does not read srv-tz-01 on services` |
| `python-found-once` | Resolver: the installed Python is looked up once per process. | The same line |
| `old-python-refuses-the-registry` | Resolver: an entry with another Python makes the whole registry invalid. | `the resolver answers nothing at all` |
| `any-kind-any-executable` | Resolver: the registry may name any executable for every kind. | `contract 5: the registry may name another executable for a fixed kind` |
| `arguments-of-every-kind` | Resolver: the filter's checks run for the three other kinds too. | `contract 5: a registered terminal is refused` |
| `kind-detected-too` | Shell: `guest-app` is also a kind of `detected-guest`. | `contract 6: the shell accepts` both |
| `kind-unknown-to-the-shell` | Shell: `managed-guest` loses the kind. | `contract 6: the shell accepts` the three old kinds |
| `reason-unknown-to-the-shell` | Shell: `registered-arguments-mismatch` has no words. | `python tests/surface_provenance_live_binding_contract.py`: `shell and resolver reason vocabularies differ: ['registered-arguments-mismatch']` |

All seventeen were red, and the restored files are green. One case runs the real
filter and reads the real process table; the others use fixtures. These
observations are software verification only: no compositor, no cage and no
Machine took part.

## The laptop's volume and brightness keys pass a guest's grab

[ADR 0077](../docs/adr/0077-every-window-wears-its-network.md), point 3 of the
amendment. The check is `python tests/host_key_sheet_contract.py`, which runs
the rendered production Lua against a recorder. Every break is in
`roles/host_desktop_hyprland/templates/hyprland.lua.j2`. Run on 2026-12-26,
each break in its own copy of the tracked files.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `volume-up-stops-at-grab` | `XF86AudioRaiseVolume` loses `dont_inhibit`. | `production Lua lost XF86AudioRaiseVolume -> ... (dont_inhibit,locked,repeating): [('exec', ..., 'locked,repeating')]` |
| `volume-down-stops-at-grab` | `XF86AudioLowerVolume` loses it. | the same for `XF86AudioLowerVolume` |
| `mute-stops-at-grab` | `XF86AudioMute` loses it. | `production Lua lost XF86AudioMute -> ... (dont_inhibit,locked): [('exec', ..., 'locked')]` |
| `brightness-up-stops-at-grab` | `XF86MonBrightnessUp` loses it. | the same as volume up, for `XF86MonBrightnessUp` |
| `brightness-down-stops-at-grab` | `XF86MonBrightnessDown` loses it. | the same for `XF86MonBrightnessDown` |
| `volume-not-on-the-lock-screen` | `XF86AudioRaiseVolume` loses `locked`. | `production Lua lost XF86AudioRaiseVolume -> ...: [('exec', ..., 'dont_inhibit,repeating')]` |
| `volume-bound-twice` | A second binding of `XF86AudioRaiseVolume` runs `true`. | the same, with both bindings in the list |
| `another-key-beside-the-five` | Super+O gains `dont_inhibit`. | `production Lua lets these keys pass a guest's grab: ['SUPER + N', 'SUPER + O', 'XF86AudioLowerVolume', ...]` |

All eight were red and the unbroken copy is green. The recorder reads the flags
the configuration asks for; that the compositor takes the physical keys from a
guest viewer is a check on the laptop.
## The QEMU profile and libvirt's transient overlay

libvirt keeps the writes of a running disposable Machine in
`<disk>.TRANSIENT-<domain name>`, beside the disk. The contract now asks for
that name; it asked for `srv-fed-01.qcow2.TRANSIENT-vda`, a file libvirt never
makes. The second row is about the page that describes those Machines: the
threat model may cite only tests that exist. Run on 2026-12-26 with
`python tests/qemu_apparmor_contract.py` and
`python tests/threat_model_contract.py`.

| Mutation | Break | Observed red diagnostic | After restoration |
| --- | --- | --- | --- |
| `overlay-named-after-the-target` | In `roles/qemu_apparmor/templates/hyperlab-qemu.j2`, `disposable/* rwk` becomes two rules, `disposable/*.qcow2 rwk` and `disposable/*.qcow2.TRANSIENT-vda rwk`. | `a Machine's QEMU is refused rw on [...]/disposable/srv-fed-01.qcow2.TRANSIENT-srv-fed-01` | green |
| `cites-a-missing-test` | The threat model's paragraph on disposable boots cites `tests/guest_repin_contract.py` instead of `tests/guest_inventory_contract.py`. | `the threat model cites tests/guest_repin_contract.py, which does not exist` | green |

With the old name in the contract the first break stayed green. This is
software verification only: the profile was not compiled or loaded, and no
Machine was started.
## Validation names the reviewed shape a leased Machine holds

Each test is a part of `python tests/gpu_lease_validation_contract.py`. Run on
2026-12-26, each break in its own copy of the tree, with the tests the row
names. The first ten breaks are in `tools/guest_xml_contract.py`, the last two
in `roles/guest/templates/domain.xml.j2`, the others in
`roles/guest/tasks/validate.yml`.

| Mutation | Break | Observed red |
| --- | --- | --- |
| `legacy-beside-the-alternative` | The legacy flags are accepted with `--alternative`. | `test_no_legacy_flag_beside_an_alternative`: `(0, 'domain XML contract: OK (expected)\n') != (2, '')` |
| `always-the-expected-one` | A match with the alternative is called `expected`. | `test_either_shape_is_named`; `test_the_observed_shape_is_the_tools_answer`: `'with' != 'without'` |
| `alternative-exposure-unchecked` | The display and port isolation checks skip the alternative. | `test_the_alternative_is_checked_like_the_others`: it answers OK |
| `alternative-takes-an-old-codec` | The alternative also matches the duplex codec. | `test_neither_shape_is_refused`, in the tool's own cases: `OK (alternative)` |
| `answer-changed-without-alternative` | The success line names a shape without `--alternative` too. | `test_without_an_alternative_nothing_changed`: `OK (expected)` is not `OK` |
| `other-host-devices-unseen` | A host device that is not PCI is not read. | `test_neither_shape_is_refused`, in the tool's own cases, with a USB and with an mdev device: `OK (alternative)` |
| `only-usb-devices-seen` | Of those, only USB devices are read. | The same test, with an mdev device |
| `kept-pinning-unseen` | CPU pinning is not read. | The same test, with each part of the pinning left in the GPU-less shape and the topology taken out of the other |
| `vcpu-cores-unseen` | The cores named on `<vcpu>` itself are not read. | The same test, with that part |
| `compared-for-every-machine` | Both are read for a Machine without the lease too. | `test_other_machines_are_read_as_before`: it is refused |
| `shape-from-the-plan` | `guest_domain_gpu_run` comes from the plan, not from the tool's answer. | `test_the_observed_shape_is_the_tools_answer`: `'with' != 'without'` |
| `unknown-answer-is-the-gpu` | An answer that names no shape counts as the GPU shape. | `test_an_answer_nobody_knows_is_a_failure`: the validation passes |
| `old-contract-holds-no-shape` | After an accepted older contract no shape is recorded. | `test_older_contracts_only_in_the_gpu_shape`: `None != 'with'` |
| `earlier-shape-kept` | The shape an earlier validation observed is not forgotten. | `test_a_plan_without_the_lease_is_compared_as_before`: `'without' is not None` |
| `second-shape-not-checked` | The definition without the GPU skips the schema check. | `test_the_observed_shape_is_the_tools_answer`: the list of checked files |
| `both-files-with-the-gpu` | Both files are rendered with the GPU. | The same test: a Machine without the GPU is refused; `test_who_sets_the_shape` |
| `first-file-by-default` | The first file is rendered without naming its shape. | `test_who_sets_the_shape`: the list of renders that name one |
| `old-codec-in-the-other-shape` | The duplex codec is looked for in the GPU-less file. | `test_older_contracts_never_see_the_alternative`: the Machine is accepted |
| `old-codec-in-either-shape` | That comparison also gets `--alternative`. | The same test: the option is not a legacy flag |
| `start-refuses-the-other-shape` | No plan is compared with `--alternative`. | `test_a_start_runs_the_shape_it_finds`: the start is refused |
| `alternative-for-every-plan` | A plan without the lease is compared with `--alternative` too. | `test_a_plan_without_the_lease_is_compared_as_before`: the comparison's argv |
| `shape-set-as-a-fact` | `guest_gpu_render` is set with `set_fact`. | `test_who_sets_the_shape`; `test_the_observed_shape_is_the_tools_answer`: the fact outranks both renders and the Machine is refused |
| `observed-shape-ignored` | The template's default is always the GPU shape. | `test_the_default_shape`; `test_a_smaller_allocation_keeps_the_shape`: the Machine is redefined with the GPU |
| `new-machine-without-the-gpu` | With nothing observed the default is `without`. | `test_a_new_machine_has_the_gpu` |

All twenty-four were red and the unbroken copy is green. These observations are
software verification only: no Machine was started without its GPU.

## A boot removes the disposable overlays a power loss left

[ADR 0018](../docs/adr/0018-disposable-discards-on-stop.md), Consequences. The
check is `python tests/disposable_overlay_sweep_contract.py`; it runs every
part, so one break can show several diagnostics. `T` is
`roles/image_store/templates/hyperlab-disposable-overlays.conf.j2` and `M` is
`roles/image_store/tasks/main.yml`. Run on 2026-12-26 with systemd 261, each
file restored from a copy and green again after each break.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `removal-without-boot` | `T`: `r` instead of `r!`. | `contract 1: the rule for the declared store is ['r /var/lib/...']` and `contract 6: with no --boot it would remove: ...a1.qcow2.TRANSIENT-a1` |
| `glob-takes-every-disk` | `T`: the glob is `disposable/*`. | contract 1, `contract 2: ... removes the lifecycle overlay disposable/a1.qcow2` and contract 6 |
| `glob-without-qcow2` | `T`: the glob is `disposable/*.TRANSIENT-*`. | contract 1 only |
| `glob-across-the-store` | `T`: the glob is `*/*.qcow2.TRANSIENT-*`. | contract 1, `contract 2: ... removes permanent/a1.qcow2.TRANSIENT-a1` and contract 6 |
| `second-rule` | `T`: a second rule does the same in `permanent/`. | contracts 1, 2 and 6 |
| `root-written-by-hand` | `T`: the path of the store replaces `{{ hyperlab_root }}`. | `contract 1: the rule does not follow hyperlab_root` and contract 6 |
| `store-is-a-system-directory` | `group_vars/all/storage.yml`: `hyperlab_root: /var/lib`. | `contract 3: the store root /var/lib is a system directory` |
| `rule-before-validation` | `M`: the task stands above the include of `validate.yml`. | `contract 3: the rule is written before validate.yml has checked the store root` |
| `validate-for-real` | `M`: `validate` loses `--dry-run`. | `contract 4: the rule is installed with ...` and `contract 5: ... runs the removal on a running host` |
| `sweep-at-apply` | `M`: a command task runs `systemd-tmpfiles --boot --remove` on the installed file. | `contract 5: roles/image_store/tasks/main.yml: 'Sweep now' runs the removal on a running host` |
| `rule-writable-by-all` | `M`: mode `"0666"`. | `contract 4: the rule is installed with ...'mode': '0666'` |
| `rule-owned-by-the-operator` | `M`: owner `{{ admin_user }}`. | `contract 4: the rule is installed with ...'owner': '{{ admin_user }}'` |
| `rule-notifies` | `M`: the task gains a `notify`. | `contract 4: installing the rule notifies a handler` |
| `rule-installed-elsewhere` | `roles/image_store/defaults/main.yml`: the file goes to `/usr/lib/tmpfiles.d`. | `contract 4: the rule is installed at /usr/lib/tmpfiles.d/hyperlab-disposable-overlays.conf` |
| `adr-names-another-file` | ADR 0018 names `/etc/tmpfiles.d/hyperlab-overlays.conf`. | `contract 7: ADR 0018 does not name /etc/tmpfiles.d/hyperlab-disposable-overlays.conf` |

All fifteen were red. Where `systemd-tmpfiles` has no `--dry-run` (before
systemd 256), contract 6 is skipped and says so; contracts 1 and 2 still see
the first five. This is software verification only: `systemd-tmpfiles` was only
ever asked for a dry run, and no host lost power or booted.

## The answer beside the row that asked

`python tests/machine_pane_answer_contract.py` runs the real Machine pane at
1920x1080, 1280x720 and 945x1037. Run on 2026-12-26, each break alone in
`MachineContextPane.qml` unless the row names another file, which was copied
first and restored from the copy. The contract stops at the first size that
fails, in that order.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `strip-in-the-list` | The strip is the last thing in the scrolled list. | 1920x1080, `contract 1: the answer or the pressed row is not whole on the screen` |
| `row-not-revealed` | The list does not scroll to the row that asked. | 1920x1080, `contract 2: the longer answer covers the pressed row` |
| `reveal-only-the-first-time` | The list scrolls when the strip appears, not when it grows. | The same |
| `strip-over-the-list` | The list keeps the height of the pane, under the strip. | The same; with the verdicts before contract 4 set aside, `contract 5: the strip covers the end of the list` |
| `scrolled-away-pulled-back` | The row is shown again also when the user had scrolled away from it. | 1280x720, `the answer pulled the list back to a row the user had left` |
| `row-of-another-machine` | The row that asked is remembered when another Machine is selected. | 1280x720, `contract 6: a row pressed on another Machine moved the list` |
| `strip-ends-with-the-operation` | The strip shows nothing for a completed operation. | 1920x1080, `contract 3: the next phase did not replace the answer in the strip` |
| `no-line-limit` | The strip sets no number of lines. | 1920x1080, `contract 4: a long refusal does not take two lines in the strip` |
| `limit-in-activity-too` | `ActionFeedback.qml`: two lines are the default. | 1920x1080, `contract 4: Activity does not hold the whole refusal` |
| `newest-of-any-machine` | The pane reads the newest operation of any Machine. | 1920x1080, `contract 6: a Machine without an operation shows the answer of another` |
| `diagnostics-in-the-strip` | The strip also opens for a diagnostics collection. | 1920x1080, `contract 6: private diagnostics reached the strip` |

All eleven were red, and the restored files are green. The first form of
`reveal-only-the-first-time` was green: its threshold was above the height of
the first strip, so it changed nothing. These observations are software
verification only: no Machine was asked for anything.

## A Machine does not start without the isolation table

"Bats" is `bats tests/lab_isolation_start_guard.bats`, "Guard" is
`python tests/lab_isolation_start_guard_contract.py`, "Check mode" is
`python tests/foundation_check_mode_contract.py` and "Render" is
`tests/render.yml` with `--skip-tags privileged`. Run on 2026-12-25, each
break in its own copy of the tree. Unless a row says otherwise the break is in
`roles/lab_isolation/files/lab-isolation-start-guard.py`.

| Mutation | Break | Observed red |
| --- | --- | --- |
| `nft-failure-passes` | The hook exits 0 when `nft` fails. | Bats: `a missing table refuses the start and says how to load it`, `nft failing refuses the start, even after a complete answer` |
| `nft-status-ignored` | The exit status of `nft` is not read. | Bats: the same two |
| `nft-missing-passes` | The hook exits 0 when `nft` cannot run. | Bats: `nft missing, or not executable, refuses the start` |
| `hang-passes` | The hook exits 0 when `nft` does not answer in time. | Bats: `an nft that hangs refuses the start` |
| `refusal-exits-0` | The refusal is printed and the status is 0. | Bats: every refusal |
| `table-not-required` | An answer without the table is not refused. | Bats: `an answer that is not the listing refuses the start` (the hook then crashes, so the start is still refused, but with a traceback instead of one line) |
| `dormant-passes` | The `dormant` flag is not read. | Bats: `a dormant table filters nothing and refuses the start` |
| `forward-not-asked`, `input-not-asked` | One chain leaves `CHAINS`. | Bats: `a missing chain refuses the start, whichever it is` |
| `hook-not-compared` | A chain counts whatever its netfilter hook. | Bats: `a chain that is not attached to its hook refuses the start` |
| `other-table-counts` | A chain counts whatever its table. | Bats: `chains of another table or family do not count` |
| `nft-from-environment` | The path of `nft` comes from a variable. | Bats: `the environment does not choose the nft that answers` |
| `nft-from-path` | `nft` is looked for on `PATH`. | Bats: the same |
| `every-phase` | The phase is not read. | Bats: `every other phase passes without asking the kernel` |
| `session-asked` | The account is not read. | Bats: `the VMs of a user session, whose libvirt is not root, are left alone` |
| `speaks-on-stdout` | The hook prints a word when it passes. | Bats: `the table with its two base chains lets the Machine start, silently` |
| `not-executable` | The file loses its executable bit. | Bats: every case |
| `other-table-name` | The role's defaults name another table. | Guard: `the hook asks for another table than the one the role loads` |
| `new-chain-unasked` | The template gains a third base chain. | Guard: `the hook does not ask for exactly the template's base chains` |
| `mode-0644` | The role installs the hook with mode 0644. | Guard: `the hook is not installed root-owned and executable` |
| `wrong-directory` | The hook lands outside `qemu.d`. | Guard: `libvirt does not look for the hook where it lands` |
| `no-notify` | The install notifies nothing. | Guard: `the first run did not write the hook and restart libvirt` |
| `no-check-before-write` | A running domain is not refused before the write. | Guard: the run with a domain running ends with the handler's words, after the file was written |
| `handler-ignores-domains` | The handler restarts libvirt whatever runs. | Guard: `libvirt restarted under a domain that had just started, or nothing says what to do` |
| `no-flush` | The handlers wait for the end of the play. | Guard: `the first run did not write the hook and restart libvirt` (the restart comes after the later role) |
| `virsh-asked-without-libvirt` | A handler loses its check mode condition. | Check mode: `needs libvirt in a check mode that has none` |
| `nftables-restarted` | The nftables handler restarts the unit. | Guard: `nftables is not only enabled and reloaded`; Render: the assertion on the reload |
| `page-drops-the-limits` | `docs/network-flows.md` says that the hook reads the rules. | Guard: `the page does not say: It does not read the rules` |

All were red, and the unbroken tree is green. `no-flush` was green at first:
the contract ran nothing after the role, so it could not see a restart that
came too late. A later task now follows the role in the fixture.

Further breaks on 2026-12-26, one at a time with the file restored after
each. The first thirteen Bats cases let `type-not-compared` pass. The new
case changes only the chain type and catches it.

| Mutation | Break | Observed red |
| --- | --- | --- |
| `type-not-compared` | A chain counts whatever its type. | Bats: `an input chain of type nat on the input hook refuses the start` |
| `no-flush-before-guard` | Remove the flush after the conditional load in the role's tasks, keeping the one after the hook install. | Guard: `the changed matrix was not reloaded before the refusal` |
| `late-marker` | Create the restart marker after copying the hook. | Guard: `the role must mark the pending restart privately in /run before writing the hook` |
| `unsafe-marker` | Remove the check on an existing marker. | Guard: `the role accepted a redirected restart marker` |
| `no-retry` | Notify only when the hook copy changes. | Guard: `the run after a late refusal forgot the restart` |
| `clear-early` | Move marker removal ahead of the restart handler. | Guard: `the retry ignored a running domain or lost the failed restart` |
| `never-clear` | Leave the marker in place after a successful restart. | Guard: `a run with the hook in place did something` |

## Secure Boot with Microsoft's keys for the Machines that ask

`python tests/windows_secure_boot_firmware_contract.py`, and for the last two
rows `python tests/kvm_host_check_mode_contract.py`. `D` is
`roles/kvm_host/files/51-custosphera-ovmf-microsoft-keys.json`, `T` is
`roles/kvm_host/tasks/main.yml`, `F` is `roles/kvm_host/defaults/main.yml` and
`B` is `tools/build_microsoft_vars.py`. Run on 2026-12-26, each break alone in
its own copy of the files the check reads; the untouched copies were green, with
and without `virt-fw-vars` 26.12.1. Three rows need that command: without it the
contract says that no store was built and cannot see them.

| Mutation | Break | Observed diagnostic |
| --- | --- | --- |
| `enrolled-keys-on-the-empty-store` | `D` pairs the firmware with Arch's empty store. | `contract 1: ...OVMF_VARS.4m.fd does not give Secure Boot with Microsoft's keys: there is no platform key...` |
| `fewer-certificates` | `F`: `--microsoft-db win23` (with virt-fw-vars). | `contract 1: the role builds a store without Microsoft's Secure Boot: db does not hold 'Microsoft Windows Production PCA 2011'...` |
| `secure-boot-not-turned-on` | `F`: no `--secure-boot` (with virt-fw-vars). | `contract 1: ... Secure Boot is not on` |
| `digest-not-recorded` | `F` records another digest (with virt-fw-vars). | `contract 1: the store the role builds is not the one its defaults record` |
| `reader-ignores-secure-boot` | `B` accepts any `SecureBootEnable`. | `contract 1: the reader accepts Secure Boot off` |
| `reader-ignores-extra-entries` | `B` does not name an entry that was not reviewed. | **Green.** The reader also compares the number of entries, and that refuses the same store. |
| `descriptor-before-arch` | The descriptor is numbered 49. | `contract 2: with Arch's descriptors, a Linux Machine would now start 49-custosphera-...` |
| `keys-not-declared` | `D` has no `enrolled-keys`. | `contract 1: the descriptor does not declare secure-boot, enrolled-keys and requires-smm` |
| `every-pc` | `D` also takes `pc-i440fx-*`. | `contract 2: ... {'machine': 'pc-i440fx-11.1', ...} now finds 51-custosphera-...` |
| `windows-stops-asking` | The domain template does not ask for `enrolled-keys`. | `contract 2: a managed Windows domain no longer asks for enrolled keys` |
| `package-not-installed` | `F`: `virt-firmware` is not in the packages. | `contract 3: the role does not install what it builds the store with` |
| `builds-in-check-mode` | `T`: the build does not look at check mode. | `contract 3: with a store that is missing and check mode True, the role does {'build': True, ...}` |
| `builds-every-time` | `T`: the build does not look at the installed store. | `contract 3: with a store that is reviewed and check mode False, the role does {'build': True, ...}` |
| `check-mode-copies-anyway` | `T`: the descriptor is copied without its `when`. | `contract 3: the descriptor is wrong when check mode is True and its directory is new` |
| `store-writable-by-all` | `T`: the store has mode `0666`. | `contract 3: ... lets another user change the firmware` |
| `build-directory-left` | `T`: the private directory is not removed. | `contract 3: the private directory of the build is not removed` |
| `built-store-not-compared` | `T`: the digest of the built store is not compared. | `contract 4: kvm_host_ovmf_built is different, and the role says None` |
| `installs-another-file` | `T`: Arch's empty store is installed. | `contract 3: the store that is installed is not the one that was judged` |
| `empty-store-not-compared` | `T`: the digest of Arch's empty store is not compared. | `contract 4: kvm_host_ovmf_empty is different, and the role says None` |
| `firmware-may-be-missing` | `T`: Arch's firmware may be absent. | `contract 4: kvm_host_ovmf_firmware is missing, and the role says None` |
| `profile-without-the-store` | The AppArmor profile does not name the directory. | `contract 5: QEMU may not read /usr/local/share/custosphera/firmware/...` |
| `qemu-writes-the-store` | The AppArmor profile grants `rw` there. | `contract 5: QEMU may write /usr/local/share/custosphera/firmware/...` |
| `workshop-without-keys` | The workshop's `<os>` does not ask for `enrolled-keys`. | `contract 6: the workshop domain asks for ...` |
| `firmware-in-describe-only` | `T`: the block has no `when`. | `"Offer Secure Boot with Microsoft's keys" runs in a check mode that has no libvirt to run against` |
| `firmware-not-announced` | `T`: the check mode message does not name the Secure Boot firmware. | `a check mode run without libvirt does not say what it could not preview` |

Twenty-four of the twenty-five were red. Contract 2 is a model of the selection
in libvirt 12.7.0's `src/qemu/qemu_firmware.c`, and contracts 3 and 4 read the
tasks without running them: no domain was defined, no guest was started and no
role was applied for this table.

## A start runs a leased Machine with or without the GPU

[ADR 0019](../docs/adr/0019-gpu-lease.md), Implementation status. The tests are
parts of `tests/gpu_lease_start_contract.py` and
`tests/gpu_lease_start_refusals_contract.py`, run one by one as
`python tests/<file> Choice.<test>`, unless the row names another file. Run on
2026-12-26, each break in its own copy of the tree, with the checks the row
names. `M` is `roles/guest/tasks/main.yml`, `S` is
`roles/guest/tasks/start.yml` and `C` is `roles/guest/tasks/reconfigure.yml`.

| Mutation | Break | Observed red |
| --- | --- | --- |
| `choice-refused-under-the-lock` | `M`: a choice is judged after the check of the Machine's lock. | `guest_order_contract.py`: `the lock is taken before it is checked`; `test_a_choice_that_cannot_be_honoured`: the held lock is reported instead |
| `running-shape-refused-under-the-lock` | `M`: a running Machine's shape is judged after its lock is taken. | `guest_order_contract.py`: `a GPU choice is judged late`; `test_a_running_machine_keeps_its_shape`: the refused start looked at the lock |
| `running-choice-takes-the-lock` | `M`: a running Machine asked for its own shape is locked. | `test_a_running_machine_keeps_its_shape` |
| `lock-given-back-by-whoever-ran` | `M`: the Machine's lock is released without asking who took it. | `guest_order_contract.py`: `runs for a lock it did not take`; `test_a_running_machine_keeps_its_shape`: the release fails |
| `shape-read-back-unchecked` | `C`: the shape found after the commit is not compared with the one defined. | `test_a_definition_that_kept_the_other_shape`: the Machine starts with the GPU, at both sizes |
| `unmanaged-domain-seen-too-late` | `S`: no ownership check comes before the definition. | `guest_order_contract.py`; `test_a_function_of_an_unmanaged_domain`: the GPU is defined, then refused |
| `prediction-checks-the-old-definition` | `S`: a prediction hands over no definition. | `test_only_the_looking_glass_device_is_taken`, in check mode: a start is promised |
| `report-read-by-the-plain-loader` | `tools/vfio_plan.py` reads the report with `yaml.safe_load`. | `test_a_hardware_report_with_two_answers`: the shape is defined first |
| `started-before-the-proof` | `S`: the start is reported inside the locks. | `test_an_unproved_disposable_boot_never_started`: `started dev-01` |
| `shape-change-on-windows-only` | `S`: the shape changes only for a Windows Machine, which may not have the lease. | `test_a_shape_change_keeps_the_receipt` |
| `policy-skipped-without-the-gpu` | `S`: a start without the GPU skips the Machine's GPU policy. | `test_without_while_another_machine_has_the_gpu` |
| `ownership-checked-for-every-run` | `S`: the ownership check runs for a start without the GPU too. | `test_without_while_another_machine_has_the_gpu`: the start fails, in check mode too |
| `ownership-unchecked-for-a-lease` | `S`: it runs for no leased Machine. | `test_with_while_another_machine_has_the_gpu`: no failure |
| `running-shape-not-refused` | `M`: a running Machine's shape is not compared with the choice. | `test_a_running_machine_keeps_its_shape`: `['', '', '']` |
| `defined-before-the-gpu-lock` | `S`: the shape is checked, chosen and defined before the GPU lock. | `guest_order_contract.py`: `the chosen GPU shape is defined out of order`; `test_a_shape_change_keeps_the_receipt`: `'guest_capacity_lock_acquire' is undefined` |
| `defined-after-the-ownership-check` | `S`: the same tasks stand after the ownership check. | `guest_order_contract.py`, the same message; `test_with_while_another_machine_has_the_gpu`: the holder is not noticed |
| `shape-not-chosen` | `S`: the transaction is entered with the observed shape. | `test_a_shape_change_keeps_the_receipt`: the transaction refuses |
| `shape-as-an-include-variable` | `S`: the shape is given to the include as variables, `guest_gpu_render` among them, and not as a fact. | `gpu_lease_validation_contract.py`, `test_who_sets_the_shape` |
| `any-word-is-a-choice` | `M`: the value is not checked. | `test_a_choice_that_cannot_be_honoured`, for each of those words: the held lock is reported instead |
| `choice-without-a-lease` | `M`: the lease is not checked. | The same test, for a Machine without the lease |
| `choice-for-a-power-cycle` | `M`: any operation may choose. | The same test, for a power cycle and a creation |
| `compared-without-a-choice` | `M`: a running Machine's shape is compared when nothing was chosen too. | `test_a_running_machine_keeps_its_shape`: a start without a choice is refused |
| `prediction-names-no-shape` | `S`: the prediction does not name the shape. | `test_without_while_another_machine_has_the_gpu`, in check mode |
| `reduction-counts-as-a-shape-change` | `S`: the smaller allocation is given as a shape change. | `test_a_smaller_allocation_keeps_the_chosen_shape`: the reduction is rolled back |
| `request-from-the-plan` | `C`: a shape change takes `memory_request` from the plan. | `test_a_shape_change_keeps_the_receipt`: `'auto'` where the receipt said 8192, and where it said nothing |
| `receipt-message-needs-a-request` | `C`: the message about the receipt read back needs `memory_request`. | The same test: a receipt that never recorded one is rolled back |
| `pending-expansion-ignored` | `C`: a shape change ignores a pending disk expansion. | `test_a_pending_expansion_refuses_the_change` |
| `admitted-without-saying-so` | `C`: the entry does not ask whether this is a shape change. | `test_the_transaction_admits_only_a_start_that_chose` [not a shape change] |
| `admitted-for-any-operation` | `C`: nor that the operation is a start. | [power cycle], [create] |
| `admitted-without-a-lease` | `C`: nor for the lease. | [no lease] |
| `admitted-for-another-shape` | `C`: nor that the shape is the one chosen. | [no choice], [another shape than the one chosen] |
| `admitted-without-the-gpu-lock` | `C`: nor for the GPU lock. | [no GPU lock] |
| `admitted-without-the-capacity-lock` | `C`: nor for the capacity lock. | [no capacity lock] |
| `admitted-with-another-size` | `C`: nor that the size is the recorded one. | [another size] |
| `admitted-with-another-profile` | `C`: nor for the resource profile. | [other profile] |
| `admitted-with-other-vcpus` | `C`: nor for the vCPUs. | [other vcpus] |

All thirty-six were red in the checks named. `shape-as-an-include-variable`
stayed green in `test_a_shape_change_keeps_the_receipt`: each render of the
validation names its shape on the task itself, and there that wins over an
include's variable. Only the check on who sets the shape sees that break. This
is software verification only: no Machine changed shape on hardware.

### The second observation of a running Machine (2026-12-27)

In `tests/gpu_lease_start_refusals_contract.py`, run the named method of
`Choice`. Each break was made alone and the same test passed after restoration.

| Mutation | Break | Observed red |
| --- | --- | --- |
| `running-choice-first-read-only` | Remove the comparison just after validation in `start.yml`. | `test_a_running_choice_must_still_match` gets success after the second definition contradicts the request, in both modes. |
| `running-choice-publishes` | In `main.yml`, request the publication lock for any explicit disposable Start, even when running. | `test_a_running_disposable_machine_needs_no_publication_lock` records `dev-01.inventory.lock`. |

### The reviewed device policy before a GPU definition (2026-12-27)

Each change to `tools/vfio_plan.py` was made alone. The named method of
`Choice` in `tests/gpu_lease_start_refusals_contract.py` passed again after
each restoration.

| Mutation | Break | Observed red |
| --- | --- | --- |
| `device-policy-last-key` | Read the reviewed profiles with `yaml.safe_load`. | `test_a_device_policy_with_two_answers` sees a definition both with and without a running holder. In check mode the holder hides the duplicate. |
| `device-policy-disagreement` | Skip the comparison with the profile supplied by the play. | `test_the_device_policy_must_agree` gets a later PCI refusal for different IDs and a successful prediction for different pinning. |
| `device-policy-link` | Resolve the profile path before opening it. | `test_the_device_policy_must_agree` reaches libvirt through a link. |
| `device-policy-repeated-file` | Remove the single-use check on `--profiles-file`. | `test_device_policy_inputs_are_required_once` gets a plan with two file arguments. |
| `device-policy-repeated-json-key` | Parse JSON without checking duplicate keys. | The same test gets a plan with two profiles of the same name. |
| `device-policy-boolean-cpu` | Compare the fields with Python equality alone. | The same test gets a plan when one source says `false` for CPU 0. |
## The Looking Glass module is judged for the running kernel

`python tests/looking_glass_kernel_change_contract.py` runs the role's own
tasks, from the reading of the module version to the last build, with a
stand-in `dkms` that records its arguments. See
[the problem note](../problems/looking-glass-module-of-another-kernel.md).

Run on 2026-12-27: each break is one edit of
`roles/looking_glass/tasks/main.yml` in the working tree, then the saved file
back; the unmodified role was green before the first break and after the
last. The running kernel of the contract is `7.2.6-hardened1-1-hardened` and
the version is `0.0.12`; "by name" below stands for the arguments
`install -m kvmfr -v 0.0.12 -k 7.2.6-hardened1-1-hardened`.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `any-line-counts` | Any answer with the word `kvmfr` counts (the role before the correction). | `2: a line for the kernel before the upgrade: expected one build for 7.2.6-hardened1-1-hardened and 0.0.12, got []` |
| `state-unread` | A line for the version and the kernel counts whatever its state. | `2: built and not installed for the running kernel: expected one build ..., got []` |
| `state-as-a-prefix` | A state that begins with `installed` counts. | `2: a state that only begins like installed: expected one build ..., got []` |
| `kernel-unread` | A line for the version counts whatever its kernel. | `2: a line for the kernel before the upgrade: expected one build ..., got []` |
| `kernel-as-a-prefix` | A kernel whose name begins with the running one counts. | `2: a kernel whose name begins like the running one: expected one build ..., got []` |
| `version-unread` | A line for the kernel counts whatever its version. | `2: another version installed for the running kernel: expected one build ..., got []` |
| `answer-read-as-one-text` | The state is searched in the whole answer, not in one line (the first form of the correction). | `1: installed for the running kernel, with a line of another kernel after it: an apply called dkms [by name]` |
| `another-version-is-a-registration` | Any answer with the word `kvmfr` counts as a registration. | `5: only another version: expected dkms install . in the module directory, got [by name]` |
| `registered-never-rebuilt` | The build by name never runs. | `2: a line for the kernel before the upgrade: expected one build ..., got []` |
| `registered-built-from-the-directory` | A registered module is built with `dkms install .`. | `2: a line for the kernel before the upgrade: expected one build ..., got [['install', '.']]` |
| `built-for-no-kernel-by-name` | The build by name loses `-k` and the kernel. | `2: a line for the kernel before the upgrade: expected one build ..., got [['install', '-m', 'kvmfr', '-v', '0.0.12']]` |
| `build-not-counted` | The build by name reports no change. | `2: a line for the kernel before the upgrade: the build is counted as 0 changes` |
| `headers-unsought` | Only the module tree is looked for. | `3: no headers, registered: dkms was called [by name]` |
| `include-unsought` | `build` is looked for, not `build/include`. | `3: headers without their include directory, registered: dkms was called [by name]` |
| `tree-unsought` | Only the headers are looked for. | `3: no module tree, registered: dkms was called [by name]` |
| `refusal-after-the-builds` | The refusal is moved after the two builds. | `a build comes before the refusal of a kernel that waits` |
| `refusal-only-when-registered` | A module never registered is not refused. | `3: no directory of the running kernel, never registered: dkms was called [['install', '.']]` |
| `refusal-without-the-sentence` | The message loses the sentence about the restart. | `3: no directory of the running kernel, registered: the refusal does not say to restart: kvmfr is not installed for the running kernel ...` |
| `installed-module-refused-too` | The refusal loses its condition. | `1: installed for the running kernel: an apply failed at 'Refuse to build kvmfr for a kernel that waits for a restart': ...` |
| `status-error-ignored` | `dkms status` gets `failed_when: false` back. | `4: a status that fails stopped the role at None, not at the status` |
| `status-skipped-in-check-mode` | `dkms status` loses `check_mode: false`. | `dkms was asked [], not once for every line of kvmfr` |
| `version-count-unchecked` | A `dkms.conf` with more than one version is accepted. | `6: a module source with two versions stopped at None` |
| `version-shape-unchecked` | A version that is not a literal is accepted. | `6: a module source with a version made by a command stopped at None` |

All 23 were red. These observations are software verification only: `dkms`
is a stand-in and the kernel tree a scratch directory.

## The Machine pane says what a press costs

"Bridge" is `python tests/host_machine_actions_bridge_contract.py`,
"Integration" is `python tests/host_operation_integration_contract.py`,
"Questions" is the `machine-questions` scenario of
`python tests/host_quickshell_runtime_contract.py`, which runs the real pane
and the shared question at 1920x1080 and at 800x600, "Verification" is its
`machine-verification` scenario, "Words" is the reading of the strings of the
pane and of the tile in the same contract, and "Card" is the provisioning
card of `python tests/host_machine_provision_contract.py`. Run on 2026-12-27,
each break alone, the file copied first and restored from the copy.

In `roles/host_desktop_common/files/privatestack-machine-actions.py`:

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `card-condition-back` | Force stop is refused again without the graphics card. | Bridge: `a running Machine without the card lost force stop`, `a running Machine whose card could not be read lost force stop`; Integration: `Refused: This Machine has no fast screen: use the console` |
| `identity-check-removed` | Force stop no longer asks who manages the Machine. | Bridge: `managed domain without a spec was offered force-stop`, `force stop was offered to a Machine that is external`; Integration: `force stop reached the runner for a Machine that is external` |
| `running-check-removed` | Force stop no longer asks whether the Machine runs. | Bridge: `force stop was offered to a Machine that is off`, the same for `paused` and `in an unknown state`; Integration: `force stop reached the runner for a Machine that is off` |
| `old-refusal-back` | SSH on a stopped Machine is refused with `SSH requires a running managed machine`. | Bridge: `a refusal is written for programmers (line 363)`, `ssh on a Machine that is off says 'SSH requires a running managed machine'`; `python tests/clipboard_crossing_contract.py`: `AssertionError: SSH requires a running managed machine` |
| `old-constant-back` | The sentence for a Machine without the card is `Looking Glass requires VFIO`. | Bridge: `a refusal is written for programmers (line 375)`, `looking-glass on a running Machine without the card says 'Looking Glass requires VFIO'` |
| `start-first-before-not-ours` | SSH asks whether the Machine runs before asking whose it is. | Bridge: `ssh on a shut off Machine that is not ours says 'Start the Machine first'` |
| `two-sentences-one-cause` | Reboot has its own sentence for a Machine that is not ours. | Bridge: `reboot on a running Machine that is not ours says 'Reboot needs a Machine of this platform'` |
| `product-name-by-hand` | The sentence for a Machine that is not ours carries the old product name. | Bridge: `the refusal for a Machine that is not ours does not name the product`; `python tests/product_display_name_contract.py`: `new old-name bridge refusal outside inventory` |
| `start-first-for-every-state` | Every Machine that does not run is told to start, whatever its state. | Bridge: `console on a Machine that is 'paused' says 'Start the Machine first', and Start is refused`, and the same for SSH, Looking Glass, Verify and Close access, for `in shutdown`, `pmsuspended`, `idle`, an unknown and an empty state (84 lines) |
| `never-start-first` | No Machine is told to start. | Bridge: `console on a Machine that is off says 'The Machine is not running'`; `python tests/clipboard_crossing_contract.py`: `AssertionError: The Machine is not running` |
| `jargon-behind-the-function` | The sentence that the function for a Machine that does not run returns reads `Start the managed Machine first`. | Bridge: `a refusal is written for programmers (line 156): Start the managed Machine first` |

In `MachineContextPane.qml` unless the row names another file:

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `no-question-for-throwaway` | Shut down has no question on any Machine. | Questions: `Shut down on a throwaway Machine was sent before the question was answered` |
| `permanent-asks` | Shut down asks on every Machine. | Questions: `Shut down on a permanent Machine was not sent at once` |
| `always-certain` | Every throwaway Machine is said to be deleted. | Questions: `an unknown discard is promised or passed over in silence` |
| `drift-ignored` | A runtime that drifts from its record still promises the discard. | The same |
| `never-certain` | The loss is always "may be deleted". | Questions: `Shut down on a throwaway Machine does not say what is deleted` |
| `title-without-name` | The title of the question does not name the Machine. | The same |
| `name-asked-for-shutdown` | Shut down asks for the name to be written again. | Questions: `Shut down on a throwaway Machine asks for its name to be written again` |
| `reboot-asks` | Reboot guest shares the question of Force stop. | Questions: `Reboot guest on a throwaway Machine asked a question about a loss it does not cause` |
| `devices-without-card` | The devices are named for every Machine. | Questions: `the question for force stop names the wrong loss for` the Machine without the card |
| `unread-card-is-a-card` | A card that could not be read counts as a card. | The same, for the Machine whose card is unknown |
| `no-throwaway-on-force-stop` | Force stop on a throwaway Machine does not say that everything is deleted. | The same, for the throwaway Machine |
| `name-not-asked-for-force-stop` | Force stop does not ask for the name. | Questions: `Force stop does not ask with the name to write again` |
| `network-not-carried` | The pane does not give the question the Machine's network. | Questions: `the question does not show the Machine's network beside its name` |
| `network-dropped-by-the-request` | `ShellSurfaces.qml`: the request does not keep the network. | The same |
| `network-hidden` | `ConfirmationSurface.qml`: the network is never visible. | The same |
| `network-for-any-target` | `ConfirmationSurface.qml`: the network is shown whatever the target is. | Questions: `a question about the host shows a Machine's network` |
| `title-word-wrap` | `ConfirmationSurface.qml`: the title breaks only between words. | Questions: `a long name takes the title of the question out of its card` |
| `pane-shows-the-reading` | Details shows the words of the reading. | Verification: `a Machine without a receipt does not read Setup not checked with its command` |
| `jargon-in-pane` | Connect is described as `Transports this machine currently supports`. | Words: `a text of the Machine pane or tile is written for programmers (MachineContextPane.qml:507)` |
| `tile-old-words` | `MachineTile.qml`: a Machine never checked reads `Not verified yet`. | Words: `a Machine's setup is called not verified (MachineTile.qml:56)`; Card: `a Machine without a receipt does not read Setup not checked` |
| `tile-unknown-old-words` | `MachineTile.qml`: an unreadable setup reads `Provisioning unknown`. | Card: `a product Machine without a reading is not unknown` |
| `list-as-written` | The list under Verify shows the checks as `hyperlabctl` names them. | Verification: `the pane does not say what Verify checks and records` |
| `failed-check-as-written` | Details shows a check that failed as `hyperlabctl` names it. | Verification: `a check hyperlabctl names for the code reaches the screen as written` |
| `card-as-written` | `MachineTile.qml`: the card shows a check that failed as `hyperlabctl` names it. | The same |
| `card-other-words` | `MachineTile.qml`: the card says `Machine matches its record` for the label. | Words: `the Machine pane and the Machine tile do not say hyperlabctl's labels in the same words` |
| `label-not-read` | The pane's table reads `Domain matches its spec`, which `hyperlabctl` does not write. | Words: `a text hyperlabctl does not write, or one that MachineContextPane.qml also shows, stands among the labels it reads`; Verification: `the pane does not say what Verify checks and records` |
| `label-also-shown` | The label stands in a text the pane shows, too. | Words: the same diagnostic, for `Domain matches spec` |
| `jargon-beside-the-table` | A note of the pane reads `setup spec not complete`. | Words: `a text of the Machine pane or tile is written for programmers`, with the file, the line and the text |
| `new-label-for-the-code` | `tools/hyperlabctl/hyperlabctl/machine_provision.py`: a second check is named `Publish strict managed inventory`. | Words: `MachineContextPane.qml does not put into plain words exactly the labels hyperlabctl writes for the code`; Verification: `a check hyperlabctl names for the code reaches the screen as written` |
| `failed-called-not-checked` | The note of a setup that is not complete is `setup not checked`. | Verification: `a setup whose check failed is called not checked` |
| `unreadable-called-not-checked` | The note of a setup that cannot be read is `setup not checked`. | Verification: `a setup that cannot be read is called not checked` |
| `missing-called-unknown` | The note of a Machine with no receipt is `setup unknown`. | Verification: `Start or Looking Glass on a Machine whose setup was not checked has no note, or is refused` |
| `unread-card-passed-over` | A card that was not read says nothing of the devices. | Questions: `the question for force stop names the wrong loss for` the Machine whose runtime is not the recorded one |
| `no-card-warned` | A Machine without the card is told that its devices may need to be attached again, if it has the card. | The same, for the Machine without the card |

All were red, and the restored files are green. `product-name-by-hand` was
green in the product name contract at first: it read only the sentences
written inside a refusal, not those held in a named constant. It now reads
both. The three rows from `start-first-for-every-state` and the thirteen
from `list-as-written` were added later the same day, with the changes
they break. `devices-without-card`, `unread-card-is-a-card` and
`pane-shows-the-reading` were broken again on the changed lines and were
red again. The Machine whose runtime is not the
recorded one is the row `build_product_inventory` writes for it, with the
registry and libvirt replaced by fixed answers. These observations are
software verification only: no Machine was stopped.
## A stopped disposable Machine leaves nothing behind, and the host checks it

[ADR 0018](../docs/adr/0018-disposable-discards-on-stop.md), Consequences. The
check is `python tests/guest_disposable_leftover_contract.py`; it runs every
part, so one break can show several contracts. `S` is
`roles/guest/tasks/start.yml`, `L` is
`roles/guest/tasks/disposable-leftover.yml`, and the two stops are
`shutdown.yml` and `stop.yml` beside them. Run on 2026-12-27, one break at a
time, each file restored from a copy before the next.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `reset-for-every-machine` | `S`: every start has `--reset-nvram`. | `contract 1: bios-start: started with [['start', '--reset-nvram', 'bios-start']]` |
| `reset-for-no-machine` | `S`: no start has it. | `contract 1: uefi-start: started with [['start', 'uefi-start']]`, and the starts of contracts 3 and 4 |
| `reset-without-asking-for-uefi` | `S`: a disposable Machine without UEFI gets it too. | `contract 1: bios-start: started with ...` |
| `reset-for-permanent-too` | `S`: every Machine with UEFI gets it. | `contract 1: kept-start: started with [['start', '--reset-nvram', 'kept-start']]` |
| `failure-is-a-warning` | `L`: the refusal is a `debug` with the same words. | `contract 2: shut-stays: the operation passed over shut-stays.qcow2.TRANSIENT-shut-stays`, `contract 2: the look is made of ...` and `contract 4: start-left: the operation passed over ...` |
| `failure-ignored` | `L`: the refusal has `ignore_errors`. | The same two operations, and `contract 2: Refuse a disposable Machine whose last boot is still on the host has ignore_errors` |
| `pattern-is-the-name` | `L`: the look takes every entry that begins with the Machine's name. | `contract 3: web: refused: ...web-2.qcow2, ...web-2.qcow2.TRANSIENT-web-2, ...web.qcow2`, and the Machine's own disk refuses the starts and stops of contracts 1, 2 and 4 |
| `pattern-name-star-transient` | `L`: the name up to its first dot, then any `.TRANSIENT-`. | `contract 3: web: refused: ...web-2.qcow2.TRANSIENT-web-2` and `contract 2: the look does more than list a folder` |
| `no-look-before-start` | `S`: the look is removed. | `contract 4: start-left: the operation passed over start-left.qcow2.TRANSIENT-start-left` |
| `look-after-the-capacity-gate` | `S`: the look stands after the memory check. | `contract 4: start-left: the refusal came after the capacity gate` |
| `look-after-the-gpu-shape` | `S`: the look stands after the task that defines the GPU shape a start chose. | `contract 4: the look is not between the state and the gates: [3, 7, 4, 6, 8, 9, 10, 15]` |
| `look-outside-the-locks` | `S`: the look stands before the block that holds the locks. | `contract 4: start-left: libvirt was asked for more than the state: []` (the state was not read again before the refusal) |
| `start-says-the-sentence` | `S`: the start asks for the sentence. | `contract 4: uefi-start: a start says that everything is gone` |
| `no-wait` | `L`: the look lasts 0 seconds. | `contract 2: shut-slow: refused: ...`, `contract 2: the look lasts {'guest_disposable_leftover_seconds': 0}` and `contract 4: cycle-slow: a start right after the stop did not wait for libvirt` |
| `no-look-after-shutdown` | `shutdown.yml`: the look is removed. | `contract 2: shut-slow: a clean stop does not say that everything is gone` and `contract 5: shutdown.yml looks 0 times, or not as its last task` |
| `no-look-after-stop` | `stop.yml`: the look is removed. | The same for `stop-slow` and `stop.yml` |
| `shutdown-looks-in-a-dry-run` | `shutdown.yml`: the look also follows a dry run that stopped nothing. | `contract 2: shut-dry: shut-dry is shut off, but the file ... is still on the host` and `contract 5: shutdown.yml looks when ["guest_plan.lifecycle == 'disposable'"]` |
| `stop-looks-in-a-dry-run` | `stop.yml`: the same. | The same for `stop-dry` and `stop.yml` |
| `shutdown-looks-at-permanent` | `shutdown.yml`: the look follows the stop of any Machine. | `contract 5: kept-shut: a permanent Machine was refused: ...permanent/kept-shut.qcow2.TRANSIENT-kept-shut` |
| `sentence-without-being-asked` | `L`: the sentence has no `when`. | `contract 2: the sentence is said when None` and `contract 4: uefi-start: a start says that everything is gone` |
| `look-removes-the-file` | `L`: the look unlinks what it finds. | `contract 2: shut-stays: the operation passed over ...`, `contract 2: the look does more than list a folder: [..., 'unlink']` and the same for `start-left` |
| `look-skipped-in-a-dry-run` | `L`: the look loses `check_mode: false`. | `contract 2: the look is skipped in a dry run, or reports a change`; the dry runs of contracts 1, 2 and 4 fail on the answer that is not there |

All twenty-two were red, and the unbroken tree is green.
`look-after-the-gpu-shape` was green until the order in contract 4 named the
two tasks with which a start defines a chosen GPU shape
([ADR 0019](../docs/adr/0019-gpu-lease.md)); the others were run again on that
tree. The first form of `failure-is-a-warning` kept `quiet` on the `debug`,
which Ansible refuses, so every operation failed for that reason; the row above
is the form without it. This is software verification only: libvirt is a
stand-in that writes and removes the file as libvirt names it. No Machine was
started with `--reset-nvram`, and no real overlay was seen to go or to stay.
## A host that never sleeps

`python tests/host_sleep_guard_contract.py`. `F` is
`roles/host_sleep_guard/files/sleep-always-on.conf`, `T` is
`roles/host_sleep_guard/tasks/main.yml` and `I` is
`roles/host_integrity/defaults/main.yml`. Run on 2026-12-27, each break alone
with the file restored from a copy after it; the untouched files were green
before the first and after the last.

| Mutation | Break | Observed red |
| --- | --- | --- |
| `suspend-allowed` | `F`: `AllowSuspend=yes`. | `the sleep policy does not switch off exactly suspend, hibernation, hybrid sleep and suspend-then-hibernate: {'Sleep': [('AllowSuspend', 'yes'), ...` |
| `kind-missing` | `F`: no `AllowHybridSleep` line. | the same message, with three keys |
| `another-key` | `F`: `SuspendState=mem` added. | the same message, with five keys |
| `key-twice` | `F`: `AllowSuspend=yes` after `AllowSuspend=no`. | the same message, with both lines |
| `no-section` | `F`: no `[Sleep]` line. | `line 3 of the sleep policy is not a comment, a section or an assignment: 'AllowSuspend=no'` |
| `other-name` | `T`: the file is written as `50-hyperlab-always-on.conf`. | `the role has 0 tasks that write the sleep policy` |
| `policy-writable` | `T`: the file has mode `0666`. | `the sleep policy is not written as /etc/systemd/sleep.conf.d/90-hyperlab-always-on.conf, root:root 0644, on every run` |
| `directory-for-root-only` | `T`: the directory has mode `0700`. | `the sleep configuration directory is not created as root's, with mode 0755, on every run` |
| `policy-not-previewed` | `T`: the copy has `when: not ansible_check_mode`. | `the sleep policy is not written as ..., on every run` |
| `challenge-accepted` | `T`: the assertion also accepts `s "challenge"`. | `CanSleep answered 's "challenge"' and the refusal named []` |
| `answer-contains-no` | `T`: the assertion looks for `no` or `na` anywhere in the answer. | `CanSleep answered 'no' and the refusal named []` |
| `readback-dropped` | `T`: neither the questions nor the refusal. | `the role has 0 tasks that ask logind` |
| `refusal-dropped` | `T`: the questions without the refusal. | `the role has 0 tasks that judge logind's answers` |
| `judged-as-a-condition` | `T`: the answer is compared in `when`, and the assertion is `true`. | `the refusal is not one assertion per answer, skipped only in check mode` |
| `method-dropped` | `T`: `CanSleep` is not asked. | `logind is not asked the five questions, once each and outside check mode` |
| `failure-ignored` | `T`: `failed_when: false` on the questions. | the same message |
| `asked-in-check-mode` | `T`: the questions have `check_mode: false` and no `when`. | the same message |
| `policy-after-a-handler` | `T`: the four tasks follow the inhibitor unit's task. | `the order is not directory, policy, questions, refusal and only then a task with a handler: [2, 3, 4, 5] before [1]` |
| `asked-before-the-policy` | `T`: the questions and the refusal precede the copy. | `the order is ...: [0, 3, 1, 2] before [5]` |
| `not-watched` | `I`: no `/etc/systemd/sleep.conf.d`. | `the integrity check does not watch /etc/systemd/sleep.conf.d/90-hyperlab-always-on.conf` |

All twenty were red. The reading of the tasks stops each of these before
Ansible runs them, so five were given again, in memory, to the part of the
contract that runs the four tasks with Ansible on a throwaway directory and a
recording `busctl`: an assertion that accepts `s "yes"` (`a host that can still
hibernate: exit 0`), `failure-ignored` (`a logind that does not answer: exit
2`, with a refusal that names an empty answer), `asked-in-check-mode` (`check
mode on a host without sleep.conf.d`, with five calls), `policy-not-previewed`
(the same, `changed=1`) and questions without `changed_when: false` (`the first
apply: ... changed=3`). All five were red there too.

One break planned at first was green and showed a wrong assumption: the copy
had `when: not (ansible_check_mode and <the directory> is changed)`, as
`roles/kvm_host` skips a copy into a directory that check mode only announced.
Without that line the check mode run on a host without the directory still
ended with exit 0 and showed the file's diff. The line was removed, and the
contract now expects that run to announce both changes and write nothing.
No host was applied and logind was not asked for this table.

## A leased Machine defined without the GPU keeps its verified identity

[ADR 0019](../docs/adr/0019-gpu-lease.md), Implementation status. Run on
2026-12-27. `X` is `tools/hyperlabctl/hyperlabctl/domainxml.py`, `I` is
`tools/hyperlabctl/hyperlabctl/inventory.py`, `D` is
`tools/hyperlabctl/hyperlabctl/providers/domains.py` and `B` is
`roles/host_desktop_common/files/privatestack-machine-actions.py`. The checks
are `python tests/c10_gpu_policy_observability_contract.py` (policy),
`python tests/c10_machine_cli_product_inventory_contract.py` (inventory) and
`python tests/host_machine_actions_bridge_contract.py` (bridge). Each break
was made alone in the file, the three checks run, the saved copy restored and
the three checks run green again.

| Mutation | Break | Observed red |
| --- | --- | --- |
| `exception-on-device-profile-alone` | `D`: `answers_to_gpu_policy` no longer asks for `gpu_lease` `without`. | policy: `a Machine with no lease and a policy reads 'verified' / 'dev', not 'unexpected' / 'dev'`; inventory: `without the GPU and without the lease's word was trusted as product state` |
| `exception-on-the-lease-alone` | `D`: it no longer asks for `device_profile` `vfio`. | policy: `a Machine with the standard profile and the lease's word reads 'metadata-missing' / 'dev', not 'unexpected' / 'dev'` |
| `either-lease-word-counts` | `D`: `with` is accepted as well as `without`. | policy: `a lease said to hold the GPU and no host device reads 'verified'`; inventory: `said to hold the GPU without a host device was trusted as product state` |
| `policy-compared-only-with-a-host-device` | `D`: `collect` compares the policy only when the domain holds a host device, as before. | policy: `a Machine with a matching policy reads 'unexpected' / 'dev', not 'verified' / 'dev'`; inventory: `shut off without the GPU is not its record's Machine: 'configuration-drift'` |
| `doctor-keyed-on-the-host-device` | `D`: `problems` judges by the host device alone. | policy: `a Machine with no policy raised [], not ['domains.gpu_policy_unverified']` |
| `rows-without-the-lease` | `D`: the rows do not carry `gpu_lease`. | policy: `vm list --json does not carry gpu-lease 'without': 'no key'` |
| `any-word-is-a-lease` | `X`: the attribute's value is returned unchecked. | policy: `gpu-lease 'optional' parsed to 'optional' with vfio True` |
| `lease-read-outside-the-managed-metadata` | `X`: the lease is inferred from the host devices. | policy: `gpu-lease None parsed to 'with' with vfio True`; inventory: `without the GPU and without the lease's word was trusted as product state` |
| `fallback-without-the-lease` | `I`: the row of an unreadable domain has no `gpu_lease`. | policy: `an unreadable domain does not carry gpu_lease: None (domains)` |
| `diagnostics-accept-any-live-vfio` | `B`: the live `vfio` is not compared with the capability. | bridge: `without the GPU and no row key was offered diagnostics`, the same with no lease, and their execution rechecks |
| `diagnostics-without-the-lease-word` | `B`: a missing host device is enough, whatever `gpu_lease` says. | bridge: the same four messages |
| `diagnostics-any-lease-word` | `B`: any true `gpu_lease` is enough. | bridge: `said to hold the GPU without a host device was offered diagnostics`, `without the GPU and an unknown lease word was offered diagnostics`, and their execution rechecks |
| `diagnostics-unknown-host-devices` | `B`: `vfio` only has to differ from true. | bridge: `leased with unreadable host devices was offered diagnostics` and its execution recheck |
| `diagnostics-lease-without-a-verified-policy` | `B`: the policy state is not asked of a Machine without the GPU. | bridge: `leased without the GPU and a leftover policy was offered diagnostics` and its execution recheck |

All fourteen were red in the checks named; for each break, the checks its row
does not name stayed green. This is software verification only: no Machine
with the lease exists yet, and none was read on hardware.
## The lid, the sleep keys and idleness do nothing

`python tests/host_sleep_guard_contract.py`. `F` is
`roles/host_sleep_guard/files/logind-always-on.conf`, `T` is
`roles/host_sleep_guard/tasks/main.yml`, `H` is
`roles/host_sleep_guard/handlers/main.yml` and `I` is
`roles/host_integrity/defaults/main.yml`. Run on 2026-12-28, each break alone
with the file restored from a copy after it; the untouched files were green
before the first and after the last.

| Mutation | Break | Observed red |
| --- | --- | --- |
| `lid-suspends` | `F`: `HandleLidSwitch=suspend`. | `the logind policy does not make exactly the lid, the suspend and hibernate keys and idleness do nothing: {'Login': [..., ('HandleLidSwitch', 'suspend'), ...` |
| `setting-missing` | `F`: no `IdleAction` line. | the same message, with six settings |
| `another-setting` | `F`: `HandlePowerKey=ignore` added. | the same message, with eight settings |
| `setting-twice` | `F`: `HandleLidSwitch=suspend` after the seven. | the same message, with both lines |
| `idle-sessions-stopped` | `F`: `StopIdleSessionSec=600`. | the same message, with that value |
| `other-section` | `F`: `[Sleep]` in place of `[Login]`. | the same message, under `'Sleep'` |
| `header-dropped` | `F`: no comment lines. | `the logind policy does not open with two comment lines that name the role: []` |
| `other-name` | `T`: the file is written as `50-hyperlab-always-on.conf`. | `the logind policy is not written as /etc/systemd/logind.conf.d/90-hyperlab-always-on.conf, root:root 0644, on every run, and registered` |
| `policy-writable` | `T`: the file has mode `0666`. | the same message |
| `copy-not-registered` | `T`: the copy has no `register`. | the same message |
| `directory-for-root-only` | `T`: the directory has mode `0700`. | `the logind configuration directory is not created as root's, with mode 0755, on every run` |
| `logind-restarted` | `T`: the command is `systemctl restart systemd-logind.service`. | ``logind is not reloaded by `systemctl reload systemd-logind.service`, outside check mode and on one more condition`` |
| `restart-handler` | `H`: a handler with `name: systemd-logind.service` and `state: restarted`. | `something other than the reload names systemd-logind, which is never restarted: [{'name': 'Restart logind', 'ansible.builtin.systemd_service': {'name': 'systemd-logind.service', 'state': 'restarted'}}]` |
| `restart-task` | `T`: a task after the block with `name: systemd-logind` and `state: restarted`. | the same message, with that task |
| `second-reading-dropped` | `T`: no second reading. | `the logind block is not directory, policy, reading, reload, reading and refusal: 5 tasks` |
| `refusal-of-the-first-reading` | `T`: no second reading, and the refusal loops over the first. | the same message |
| `refusal-loops-over-the-first` | `T`: both readings, and the refusal loops over the first. | `the logind refusal is not one assertion per answer of the second reading, skipped only in check mode` |
| `reload-dropped` | `T`: no reload. | `the logind block is not directory, policy, reading, reload, reading and refusal: 5 tasks` |
| `reload-only-for-a-new-file` | `T`: the reload asks only whether the copy changed. | `HandleSuspendKey read 's "suspend"' with an unchanged policy and logind was not reloaded, or the reloaded host was refused` |
| `reload-only-for-a-difference` | `T`: the reload asks only whether an answer differs. | `a policy written in this run did not reload logind, or was refused` |
| `reload-on-every-apply` | `T`: the second condition of the reload is `true`. | `an unchanged policy that logind obeys was reloaded or refused` |
| `reload-in-check-mode` | `T`: the reload loses `not ansible_check_mode`. | ``logind is not reloaded by `systemctl reload systemd-logind.service`, outside check mode and on one more condition`` |
| `reading-in-check-mode` | `T`: the first reading has `check_mode: false` and no `when`. | `the first reading does not ask logind the seven properties, once each and outside check mode` |
| `failure-ignored` | `T`: `failed_when: false` on the second reading. | `the second reading does not ask logind the seven properties, once each and outside check mode` |
| `property-dropped` | `T`: `IdleAction` is not expected. | `the role does not expect the seven properties with their values`, with six |
| `lid-expected-to-suspend` | `T`: `HandleLidSwitch` is expected as `s "suspend"`. | the same message, with that value |
| `judged-as-a-condition` | `T`: the answer is compared in `when`, and the assertion is `false`. | `the logind refusal is not one assertion per answer of the second reading, skipped only in check mode` |
| `any-expected-value-accepted` | `T`: the assertion accepts any of the expected values for any property. | `HandleSuspendKey read 't 18446744073709551615' in the second reading and the refusal named []` |
| `answer-contains-the-value` | `T`: the assertion looks for the expected value inside the answer. | `HandleSuspendKey read 's "ignore" ' in the second reading and the refusal named []` |
| `refusal-without-the-expected-value` | `T`: the message loses the expected value. | `the refusal of HandleSuspendKey 's "suspend"' does not name the property, its value and the expected one: 'logind reports HandleSuspendKey as s "suspend": another logind.conf file wins'` |
| `block-after-a-handler` | `T`: the block follows the inhibitor unit's task. | `the logind block (task 6) is not between the sleep refusal (task 3) and the first task with a handler ([5])` |
| `block-before-the-sleep-policy` | `T`: the block is the role's first task. | `the logind block (task 0) is not between the sleep refusal (task 4) and the first task with a handler ([6])` |
| `refusal-rescued` | `T`: the block has a `rescue`. | `the logind block is not a name, the expected answers and its tasks: ['block', 'name', 'rescue', 'vars']` |
| `block-skipped-in-check-mode` | `T`: the block has `when: not ansible_check_mode`. | the same message, with `'when'` |
| `undefined-before-the-copy` | `T`: the reload reads the copy's result without `default({})`. | `a condition of 'Reload logind so that it reads the file' has no value with nothing registered: The 'changed' test expects a dictionary` |
| `undefined-before-the-reading` | `T`: the reload reads the first reading without its defaults. | the same message, ending `'host_sleep_guard_logind_before' is undefined` |
| `not-watched` | `I`: no `/etc/systemd/logind.conf.d`. | `the integrity check does not watch /etc/systemd/logind.conf.d/90-hyperlab-always-on.conf` |

All 37 were red. The last two before `not-watched` were also red in
`python tests/playbook_topology_contract.py`, which evaluates every condition
of the role before any task has run: `Error while evaluating conditional:
'host_sleep_guard_logind_policy' is undefined`, and the same for
`host_sleep_guard_logind_before`.

A block without its second reading is stopped by the count of its tasks, so
the judgement over recorded answers never sees it. That judgement was given
five breaks in memory, each alone, and was red for all five: a refusal that
loops over the first reading (`HandleSuspendKey read 's "suspend"' with an
unchanged policy and logind was not reloaded, or the reloaded host was
refused`), the two halves of the reload condition alone (the messages of the
table), an assertion that is `true` (`... in the second reading and the
refusal named []`) and a reload without `not ansible_check_mode` (`a check
mode run, which reads nothing, reloaded logind or was refused`). Given a
block of five tasks it stops on a Python error while it takes the block
apart, not on a verdict.

Ten breaks were given, in memory, to the part of the contract that runs the
block with Ansible on a throwaway directory with a recording `busctl` and
`systemctl`. All ten were red:

| Break | Observed red |
| --- | --- |
| No second reading, the refusal loops over the first. | `the first apply: exit 2, changed=3` |
| Both readings, the refusal loops over the first. | `the first apply: exit 2, changed=3` |
| The reload asks only whether the copy changed. | `a host whose idleness still suspends: exit 2, changed=0` |
| The reload asks only whether an answer differs. | `a host with an older policy: exit 0, changed=1` |
| The first reading has no `changed_when: false`. | `the first apply: exit 0, changed=4` |
| `failed_when: false` on the reload. | `a reload that fails: exit 2`, in a run that went on after the reload |
| The assertion is `true`. | `a host whose idleness still suspends: exit 0, changed=1` |
| The first reading has `check_mode: false` and no `when`. | `check mode on a host without logind.conf.d: exit 0, changed=2`, with calls in the log |
| The reload loses `not ansible_check_mode`. | `check mode on a host that has the policy: exit 2, changed=0` |
| The copy has `when: not ansible_check_mode`. | `check mode on a host without logind.conf.d: exit 0, changed=1` |

The ninth was green at first. Ansible skips a command in check mode by
itself, so nothing was reloaded, and no run of the contract previewed a host
that already had the policy. On such a host the copy does not change, the
condition goes on to compare the answers, and a reading skipped in check mode
has none: the preview fails. That run was added to the contract, and the
break is red.

No host was applied, and neither logind nor systemd was asked or reloaded
for these tables: `busctl` and `systemctl` are stand-ins.
## A source archive carries the installer's avatar

`python tests/brand_identity_contract.py` and
`python tests/installer_refusal_contract.py` no longer accept a tree without
the installer's copy of the avatar. See
[the problem note](../bootstrap/problems/planner-avatar-missing-from-source-archives.md);
the installer's own catalogue,
[`bootstrap/tests/MUTATIONS.md`](../bootstrap/tests/MUTATIONS.md), has the
breaks of the ISO builder (P40 to P50).

Run on 2026-12-28: each break is one edit in the working tree, then the
saved file back; both contracts were green before the first break and after
the last.

| Mutation | Break | Observed red diagnostic |
| --- | --- | --- |
| `general-attribute` | `bootstrap/.gitattributes` marks the avatar with `export-ignore` again. | brand: `export-ignore keeps bootstrap/tools/assets/custosphera.svg out of every source archive (set on bootstrap/tools/assets/custosphera.svg)` |
| `directory-attribute` | `bootstrap/.gitattributes` gains `/tools/assets export-ignore`. | brand: the same refusal, `(set on bootstrap/tools/assets/)` |
| `parent-directory-attribute` | The root `.gitattributes` gains `bootstrap/tools/ export-ignore`. | brand: the same refusal, `(set on bootstrap/tools/)` |
| `source-attribute` | The root `.gitattributes` gains `/tools/brand/custosphera.svg export-ignore`. | brand: `export-ignore keeps tools/brand/custosphera.svg out of every source archive ...` |
| `copy-deleted` | `bootstrap/tools/assets/custosphera.svg` is deleted. | brand: `bootstrap/tools/assets/custosphera.svg is missing or is not a regular file`. installer: `the installer's tests failed`, with the two tests once left out in error and three image tests failing |
| `left-out-again` | `test_installation_support.Medium.test_the_image_carries_the_platform_files` goes back into `LEFT_TO_THE_INSTALLER`. | installer: `a required test did not run to a pass: ['test_installation_support.Medium.test_the_image_carries_the_platform_files']` |

All six were red. Before this change `copy-deleted` was green in the brand
contract wherever a `.gitattributes` export-ignored the copy, and the
installer contract did not run the two tests at all.

One break stays green: `left-out-again` with the same name also taken out of
`REQUIRED`. The installer contract then reports `138 of 139 installer tests
passed here, 1 left to bootstrap/verify.sh`. That edit rewrites the list the
contract reads its promises from, and nothing else in the repository reads
either list.
## A new host makes the key it enters its Machines with

`python tests/host_guest_key_contract.py`. `T` is
`roles/base/tasks/guest-key.yml` and `M` is `roles/base/tasks/main.yml`. Run on
2026-12-28, each break alone with the file restored from a copy after it; the
untouched files were green before the first and after the last. The contract
runs the tasks with the real `ssh-keygen` in a temporary home, so a break that
replaces or follows something is seen as a changed path, not read in the YAML.
One break shows every case it reaches; the first is given here. Paths are
given from the fake host's directory.

| Mutation | Break | Observed red |
| --- | --- | --- |
| `public-half-not-looked-at` | `T`: the fourth look is at the private half again. | `only the public half: the apply changed ['home/.ssh', 'home/.ssh/hyperlab_ed25519', 'home/.ssh/hyperlab_ed25519.pub']`, after `only the private half: the apply does not say in one sentence: ...` |
| `look-follows-links` | `T`: the look has `follow: true`. | `the private half is a link to a missing file: the apply changed ['elsewhere', 'elsewhere/missing', 'home/.ssh', 'home/.ssh/hyperlab_ed25519.pub']`, and the same for the public half |
| `keygen-as-root` | `T`: the task that runs `ssh-keygen` has `become_user: root`. | `ssh-keygen did not run as the administrator: [{'as': 'root', ...` |
| `block-does-not-become` | `T`: the block has no `become` and no `become_user`. | `ssh-keygen did not run as the administrator: [{'as': None, ...` |
| `account-not-asked` | `T`: the block takes itself for the administrator without asking. | `the tasks run as another account: the apply does not say in one sentence: home would be written by another account than ...` |
| `look-as-anybody` | `T`: the look does not wait for the answer. | `the look does not wait for the right account` |
| `account-asked-only-when-applying` | `T`: the question has no `check_mode: false`. | `previewed with ssh-keygen: check mode does not name what an apply would make` |
| `not-imported` | `M`: the import is removed. | `the base role does not always run its Machine key tasks` |
| `import-tagged-never` | `M`: the import carries `tags: [never]`. | the same message |
| `public-half-shown` | `T`: the closing message also holds the content of the `.pub` file. | `an apply with -vvv --diff shows a half of the Machine key` |
| `input-left-open` | `T`: `ssh-keygen` is run without the shell that closes its input. | `ssh-keygen could be asked a question: its input was pipe:[...]` |
| `ssh-directory-not-judged` | `T`: an SSH directory of any kind and owner is accepted. | `the SSH directory is a link: the apply does not say in one sentence: home/.ssh is not a real directory that belongs to ...`, and three more cases |
| `others-may-write` | `T`: a place that group or others can write to is accepted. | `others can write to the SSH directory: the apply changed ['home/.ssh', 'home/.ssh/hyperlab_ed25519', 'home/.ssh/hyperlab_ed25519.pub']`, and the same for the home |
| `unwritable-place-tried` | `T`: a place the account cannot write to is accepted. | `the SSH directory cannot be written: the apply did not go on`, and the same for the home |
| `lone-half-not-reported` | `T`: one half alone is not an obstacle. | `only the public half: the apply changed ['home/.ssh', 'home/.ssh/hyperlab_ed25519', 'home/.ssh/hyperlab_ed25519.pub']`, after `only the private half: the apply does not say in one sentence: ...` |
| `kind-not-judged` | `T`: a private half that is not a regular file is accepted beside a public one. | `a pair whose private half is a link: the apply does not say in one sentence: home/.ssh/hyperlab_ed25519 is not a regular file` |
| `failed-look-ignored` | `T`: a half that could not be looked at counts as absent. | `the SSH directory cannot be read: the apply does not say in one sentence: home/.ssh/hyperlab_ed25519 could not be looked at` |
| `made-in-check-mode` | `T`: the `ssh-keygen` task has `check_mode: false`. | `previewed with ssh-keygen: the check mode run failed` |
| `directory-made-in-check-mode` | `T`: the directory task has `check_mode: false`. | `previewed with ssh-keygen: check mode changed the home` |
| `missing-account-passed-over` | `T`: the assertion accepts a missing entry in every mode. | `an apply passed over a missing administrator account` |
| `directory-through-a-link` | `T`: the directory task has `follow: true`. | `the SSH directory is not made as a plain 0700 directory, through no link` |
| `checksum-read` | `T`: the look has `get_checksum: true`. | `the look follows links, or reads more than names and kinds` |
| `existing-directory-tightened` | `T`: the directory task also runs when the directory is there. | `an existing SSH directory was changed` |
| `passphrase-set` | `T`: `-N` is given a passphrase. | `the private half asks for a passphrase, or is not a key` |
| `openssh-not-installed` | `T`: the package task is removed. | `the first task does not install openssh, and only that` |
| `sshd-enabled` | `T`: a task enables `sshd.service`. | `the Machine key tasks use more than they need: ['ansible.builtin.systemd_service']` |
| `home-from-the-name` | `T`: the home is `/home/{{ admin_user }}`. | `a task builds a path from '/home', not from the account database` |
| `home-from-the-environment` | `T`: the home is the `HOME` of whoever runs Ansible. | `a task builds a path from 'HOME', not from the account database` |
| `another-key-name` | `T`: the key is `id_ed25519`. | `the key is not .ssh/hyperlab_ed25519 below that home` |

All twenty-nine were red. The last three were given to `check_home_source`
alone, which is the first thing the contract runs: the account of a fake host
is the one that runs the contract, so a role that builds the home from the name
must be stopped before Ansible starts. For the same reason the recorder in
front of `ssh-keygen` refuses a path outside the fixture.

`not-imported` is stopped by the reading of `main.yml`. With that reading left
out, the run through the import is red too: `an apply on an empty home made no
Machine key`.

`lone-half-not-reported` shows what the look is for: without it `ssh-keygen`
replaced a public half that stood alone, as it does by hand.

Three cases need an account that the modes of a directory can stop, so they
are left out when root runs the contract: a directory that cannot be read, and
a directory or a home that cannot be written. `unwritable-place-tried` and
`failed-look-ignored` are red only for an ordinary account. No host was applied
for this table, and the task that installs `openssh` was read, not run.

## The launcher starts a Machine with or without the GPU

[ADR 0019](../docs/adr/0019-gpu-lease.md), Implementation status. Run on
2026-12-28. `R` is `tools/hyperlabctl/hyperlabctl/registry.py`, `O` is
`roles/host_desktop_common/files/privatestack-operation.py`, `P` is
`tools/surface_provenance.py` and `T` is
`roles/host_desktop_common/files/quickshell/hyperlab/OperationTracker.qml`.
The checks are `python tests/m3_cockpit_contract.py` (cockpit),
`python tests/host_operation_lifecycle_contract.py` (lifecycle),
`python tests/surface_provenance_contract.py` (provenance) and
`python tests/host_operation_qml_contract.py` (tracker). Each break was made
alone in the file, the four checks run, the saved copy restored and the checks
its row names run green again.

| Mutation | Break | Observed red |
| --- | --- | --- |
| `start-choices-swapped` | `R`: `vm.managed-start-gpu` passes `without` and `vm.managed-start-no-gpu` passes `with`. | cockpit: `('vm.managed-start-gpu', [..., '-e', 'guest_start_gpu=without'])`; lifecycle: `vm.managed-start-gpu is not its reviewed start command` |
| `gpu-choice-dropped` | `R`: `vm.managed-start-gpu` passes only `guest_spec`. | cockpit: `('vm.managed-start-gpu', [..., '-e', 'guest_spec=vm-specs/arch-dev-vfio.yml'])`; lifecycle: `vm.managed-start-gpu is not its reviewed start command` |
| `gpu-start-bypasses-the-playbook` | `R`: `vm.managed-start-gpu` is `hyperlabctl vm start {domain}`, unprivileged. | cockpit: the assertion that the action is privileged; lifecycle: `invalid-reviewed-command` from the launcher |
| `no-gpu-start-destructive` | `R`: `vm.managed-start-no-gpu` is marked destructive. | cockpit: `AssertionError: vm.managed-start-no-gpu` |
| `no-gpu-start-not-allowed` | `O`: `vm.managed-start-no-gpu` is left out of `ACTIONS`. | lifecycle: `vm.managed-start-no-gpu is not recorded as a start: None` |
| `gpu-start-another-verb` | `O`: `vm.managed-start-gpu` is recorded as `reboot`. | lifecycle: `vm.managed-start-gpu is not recorded as a start: 'reboot'` |
| `holder-keyed-on-the-action` | `O`: `holder` returns the action and the Machine. | lifecycle: `while vm.managed-start of a Machine is unfinished, vm.managed-start-gpu of it was not refused` |
| `gpu-start-not-proven` | `P`: `vm.managed-start-gpu` is left out of `OPERATION_BECOME_ACTIONS`. | provenance: `the operation terminal of vm.managed-start-gpu asking for the become password is not a host window` |
| `no-gpu-start-not-proven` | `P`: `vm.managed-start-no-gpu` is left out of it. | provenance: `the operation terminal of vm.managed-start-no-gpu asking for the become password is not a host window` |
| `any-start-like-id-proven` | `P`: an action id that starts with `vm.managed-start` counts as in the set. | provenance: `an operation terminal of the action 'vm.managed-start-gpus', outside the reviewed set gained a trusted identity or presentation` |
| `gpu-start-untracked` | `T`: `vm.managed-start-gpu` is left out of `actionVerbs`. | tracker: `its record made the operation snapshot unknown` |
| `no-gpu-start-shown-as-shutdown` | `T`: `vm.managed-start-no-gpu` maps to `shutdown`. | tracker: `not tracked as a Start of its Machine` |
| `any-start-like-id-tracked` | `T`: `valid` accepts an action id that starts with `vm.managed-start`. | tracker: `an unknown action was tracked` |

All thirteen were red in the checks named; for each break, the checks its row
does not name stayed green. With the existing check alone, a second start by
the same action, `holder-keyed-on-the-action` stays green: the pairs of
different starts are what turns it red. This is software verification only: no
Machine with the lease exists yet, and neither start was launched on hardware.

## An import installs what inspects the image before it acquires it

`python tests/image_factory_contract.py`. `P` is
`roles/image_factory/tasks/prepare.yml`, `V` is
`roles/image_factory/tasks/validate.yml` and `G` is
`group_vars/all/image-factory.yml`. The contract has three parts, named here
by number: **1** reads the parsed tasks
(`test_inspector_installed_before_acquisition`), **2** runs `P` with Ansible
on a temporary store with the package step replaced by one that fails
(`test_failed_installation_leaves_the_store_untouched`), **3** reads `V` and
runs its inspection without a usable `guestfish`
(`test_validation_installs_nothing_and_refuses_without_guestfish`). The
contract stops at its first failure, so each part was called alone for every
break. Run on 2026-12-28, each break alone with the file restored from a copy
after it; the untouched files were green in the three parts before the first
and after the last.

| Mutation | Break | Observed red |
| --- | --- | --- |
| `after-the-copy` | `P`: the installation follows the copy to staging. | 1: `the installation is inside a block of the transaction: a failure there has a lock to release or a rollback to run`. 2: `an import without mirrors failed at ['Install what inspects the guest agent claim before acquiring the image', 'Fail after rolling back the new image transaction'], not only at ...` |
| `inside-the-lock` | `P`: the installation is the first task of the block that owns the lock. | 1: the same message. 2: `these tasks ran in an import that could not install its inspector: ['Release the per-image factory lock']` |
| `after-the-roots` | `P`: the installation follows the creation of the receipt and lock roots. | 1: `the installation comes after ['the receipt and lock roots']`. 2: `an import that could not install its inspector left [('state/images', True, 0), ('state/locks', True, 0)] in the store` |
| `removed` | `P`: no installation. | 1: `the role installs packages in [], not once and while preparing`. 2: `0 tasks of prepare.yml install a package, not one: []` |
| `refusal-removed` | `V`: no refusal of a missing `guestfish`. | 3: `0 tasks of the inspection refuse a missing guestfish, not one: []` |
| `refusal-accepts-any-file` | `V`: the refusal no longer asks for an executable. | 3: the same message |
| `every-linux-image` | `P`: the installation asks only for a Linux image. | 1: `the installation runs when ["image_factory_plan.os_family == 'linux'"], not for the images validation looks into`. 2: `the preview of a Linux image that claims no agent failed at ['Install what inspects the guest agent claim before acquiring the image']` |
| `every-image` | `P`: the installation has no condition. | 1: the same message, with `[]`. 2: the same message |
| `claim-read-otherwise` | `P`: a manifest without the key counts as a claim, `default(true)`. | 1: `preparation and validation read the guest agent claim differently` |
| `installed-in-check-mode` | `P`: `check_mode: false` on the installation. | 1: `['check_mode', 'community.general.pacman', 'name', 'when']` |
| `not-in-check-mode` | `P`: the installation also asks for `not ansible_check_mode`. | 1: `the installation runs when [..., 'not ansible_check_mode'], not for the images validation looks into`. 2: `check mode does not reach the installation for an image that claims the agent: [...]` |
| `failure-ignored` | `P`: `ignore_errors: true` on the installation. | 1: `['community.general.pacman', 'ignore_errors', 'name', 'when']`. 2: `an import without mirrors failed at [..., 'Render the provenance receipt beside managed state', 'Fail after rolling back the new image transaction'], not only at ...` |
| `other-package` | `G`: the package is `guestfs-tools`. | 1: `the package that owns /usr/bin/guestfish on Arch Linux is libguestfs` |
| `validation-installs` | `V`: a `community.general.pacman` task before the search for `guestfish`. | 1: `the role installs packages in ['prepare.yml', 'validate.yml'], not once and while preparing`. 3: `validation installs packages: ['Install libguestfs']` |
| `validation-installs-first` | `V`: the first task is an `ansible.builtin.command` whose `argv` is `pacman -S --noconfirm libguestfs`. | 1 and 3: the same two messages |
| `validation-installs-by-command` | `V`: that command, before the search for `guestfish`. | 1 and 3: the same two messages |
| `validation-installs-by-shell` | `V`: an `ansible.builtin.shell` that runs `/usr/bin/pacman -S --noconfirm libguestfs`, in the same place. | 1 and 3: the same two messages |
| `installed-twice-by-command` | `P`: after the installation, an `ansible.builtin.command` whose `cmd` is `pacman -S --noconfirm libguestfs`. | 1: `the role installs packages in ['prepare.yml', 'prepare.yml'], not once and while preparing`. 2: `2 tasks of prepare.yml install a package, not one: [...]` |

All 18 were red, each in the parts named; the other parts stayed green.

The last four run pacman as a program instead of through a package module.
The contract first knew a package task only by its module. With that,
`validation-installs-first` and `installed-twice-by-command` were green in
every part, and the two inside the inspection were green in part 1: only the
run of part 3 stopped, at the added task. The contract now also counts a
command, a shell, a raw or a script task that names `pacman`, and all 18
were run again after that.

The two breaks of the refusal are stopped by the reading of `V`, before
anything runs. The run of part 3 was given both in memory, on the tasks it
had loaded. Without the refusal, both runs fail at `Inspect the image
read-only for the guest agent` instead of the refusal. With a refusal that
accepts any file, the run with a `guestfish` that is not a program fails at
that same task. Both are red in the part's own comparison of the failed task
with the refusal.

Part 2 replaces the package step, so it never calls pacman. The real step
was run once by hand in check mode, without privilege, on the temporary
store: it answered `package(s) already installed` on a host that has
`libguestfs`, and `Would have installed 1 packages` when the setting named a
package the host lacks. Nothing was installed and the store was unchanged in
both. No host was applied and no image was imported for this table.
## The disk is checked before the boot step

`python tests/playbook_topology_contract.py`. `P` is `playbooks/foundation.yml`,
`T` is `roles/bootstrap_storage/tasks/main.yml` and `S` is
`roles/brick_guard/tasks/stamp.yml`. The contract has four parts. `before`
reads `ansible-playbook --list-tasks` and wants every task of
`bootstrap_storage` listed before the first task of `vfio_boot`. `guards` reads
the same listing and wants every role of the play once, in the play's order,
each `brick_guard` just before the brick it names and each brick after the
bricks it requires. `reads` has the Ansible engine evaluate the conditions of
`bootstrap_storage` with the play's variables, in check mode and outside it,
and wants what runs to be assertions, `stat`, `set_fact`, three read commands
with their exact argv, and the brick record; no failure of it is ignored, and
nothing in it notifies a handler. `boot-files` reads every task and handler of
the roles the play lists before `vfio_boot`, the included ones too, and wants
none that can write to name `/boot`, `mkinitcpio`, `dracut`, `bootctl` or
`kernel-install`, as written or as the play's variables resolve it. A task in a
`rescue` or an `always` section counts like any other. `order` is the pinned
list of roles and the play's keywords, and `static` is the same list in
`python tests/static_contract.py` (`foundation role order drift`). Run on
2026-12-28, each break alone with the file restored from a copy after it; the
untouched files were green in all six before the first and after the last.

| Mutation | Break | Observed red |
| --- | --- | --- |
| `boot-step-first` | `P`: the guard and `bootstrap_storage` after `gpu_handoff`, as before. | `before`: `the boot entries are written before the storage check ends: ['Refuse an unsupported bootstrap storage operation', ...`; `order`; `static`; `boot-files`, on the roles it expects before the boot step |
| `guard-moved-alone` | `P`: the guard stays, `bootstrap_storage` goes after `gpu_handoff`. | `before`: the same message; `guards`: `a guard does not come just before the brick it guards: {'role': 'brick_guard', 'vars': {'brick_guard_brick': 'bootstrap_storage'}} before vfio_boot`; `order`; `static`; `boot-files` |
| `mountpoint-created` | `T`: a `file` task that creates the mountpoint, before the first look at it. | `reads`: `the storage validation holds a module that can write: [('Create the VM-store mountpoint', 'file')]` |
| `mountpoint-created-outside-check-mode` | `T`: the same task with `when: not ansible_check_mode`. | `reads`: the same message |
| `writer-in-always` | `T`: the attribute read in a block whose `always` holds that `file` task. | `reads`: the same message |
| `writer-in-rescue` | `T`: the same, in `rescue`. | `reads`: the same message |
| `shell-added` | `T`: a `shell` task with `changed_when: false`. | `reads`: `... a module that can write: [('Prepare the store', 'shell')]` |
| `read-becomes-chattr` | `T`: the `lsattr -d` argv becomes `/usr/bin/chattr +C`. | `reads`: the three argv, the second `['/usr/bin/chattr', '+C', '--', '/var/lib/libvirt/images']` |
| `read-may-change` | `T`: the topology validation loses `changed_when: false`. | `reads`: `Validate declared topology against the mounted source and fsroot may report a change` |
| `record-elsewhere` | `S`: one more `copy`, to `/boot/loader/entries/record.conf`. | `reads`: the two expected writes and `('copy', '/boot/loader/entries/record.conf', None)`; `boot-files` |
| `record-notifies` | `S`: the record's `copy` has `notify: Regenerate the initramfs`. | `reads`: `the brick record notifies a handler: Regenerate the initramfs` |
| `validation-notifies` | `T`: the look at the contract has the same `notify`. | `reads`: `the storage validation notifies a handler: ['Inspect the arch-bootstrap storage contract']` |
| `foundation-adopts` | `P`: the play sets `bootstrap_storage_operation: adopt`. | `reads`: `foundation.yml does not only validate` |
| `play-ignores-errors` | `P`: the play has `ignore_errors: true`. | `order`: `the foundation play carries ['ignore_errors']`; `reads`: `a failure of the storage check would be ignored: [...]`, every task |
| `refusal-ignored` | `T`: the NOCOW refusal has `ignore_errors: true`. | `reads`: `a failure of the storage check would be ignored: ['Refuse a VM store without inherited NOCOW']` |
| `refusal-never-fails` | `T`: the NOCOW refusal has `failed_when: false`. | `reads`: `tasks that decide their own failure: ['Read the VM-store NOCOW inheritance attribute', 'Refuse a VM store without inherited NOCOW']` |
| `attribute-not-judged` | `T`: no NOCOW refusal after the attribute read. | `reads`: `the attribute read is not judged by the task after it: bootstrap_storage : Inspect the arch-bootstrap storage contract` |
| `check-conditional` | `P`: the `bootstrap_storage` entry has `when: hardware_probe_gpu_passthrough \| bool`. | `before`: `the storage check is not one unconditional role of the play`; `reads`: `AnsibleUndefinedVariable: ... 'hardware_probe_gpu_passthrough' is undefined` |
| `check-tagged` | `P`: the entry has `tags: [never]`. | `before`: `the listing lost the storage check or the boot step`; `guards`: the listed roles, without `bootstrap_storage` |
| `check-before-kvm` | `P`: the guard and `bootstrap_storage` before `kvm_host`. | `guards`: `bootstrap_storage runs before ['kvm_host'], which it requires`; `order`; `static` |
| `guard-dropped` | `P`: no guard before `bootstrap_storage`. | `guards`: `['image_store']`; `order`; `static`; `boot-files` |
| `role-lost` | `P`: no `lab_isolation`. | `guards`: `a role is lost or added: [...]`; `order`; `static` |
| `role-twice` | `P`: `network_domains` once more, after `lab_isolation`. | `guards`: `a role is repeated: [...]`; `order`; `static` |
| `boot-entry-from-kvm-host` | `roles/kvm_host/tasks/main.yml`: a `copy` to `/boot/loader/entries/x.conf`. | `boot-files`: `a role before the storage check names a boot file: [('kvm_host : Add a boot entry', '/boot/loader/entries/x.conf')]` |
| `initramfs-setting-from-base` | `roles/base/tasks/main.yml`: a `copy` to `{{ base_early_image_dir }}/20-x.conf`, the variable being `/etc/mkinitcpio.conf.d`. | `boot-files`: `... [('base : Add an initramfs setting', '/etc/mkinitcpio.conf.d/20-x.conf')]` |
| `initramfs-rebuilt-by-kvm-host` | `roles/kvm_host/tasks/main.yml`: a `command` with argv `mkinitcpio -P`. | `boot-files`: `... [('kvm_host : Rebuild the early image', 'mkinitcpio')]` |
| `boot-entry-in-an-included-file` | `roles/hardware_probe/tasks/select.yml`, which two includes reach: the same `copy`. | `boot-files`: `... ('hardware_probe : Add a boot entry', '/boot/loader/entries/x.conf')`, once for each include |
| `handler-rebuilds-initramfs` | `roles/base/handlers/main.yml`: a handler that runs `mkinitcpio -P`. | `boot-files`: `... [('base : Rebuild the early image', 'mkinitcpio -P')]` |

All twenty-eight were red. `boot-step-first` leaves `guards` green, as it
should: each guard is still just before its brick, only too late.
`check-conditional` stops `reads` with an error and not with one of its own
messages: a condition that needs a result of the run cannot be decided without
running, and the contract refuses to guess.

Thirteen of them were green at first. The walk of the tasks took only the
`block` section of a block, as Ansible's own listing does, so
`writer-in-always` and `writer-in-rescue` were not seen; nothing looked at
`ignore_errors`, `failed_when` or `notify`; and nothing looked at the roles
before the boot step. They are red since the walk takes all three sections and
the last two parts exist. A first form of `record-notifies` was red only
because the break was not valid YAML; the row above is the valid form.

`boot-files` reads arguments. It does not see what a script does once it runs,
nor a package's own install hook; and `before` and `guards` read Ansible's
listing, which shows no `rescue` or `always` task, so they judge the order of
the roles, which those sections cannot change. This is software verification
only: Ansible listed and evaluated the tasks, nothing was applied, and no
computer with another disk layout was given to the playbook.

## The GPU specs name no size

The three checked-in specs that take the graphics card, `arch-dev-vfio`,
`arch-gaming-clean` and `arch-gaming-dirty`, ask for `memory_mb: auto` and
name no resource profile, so the computer they start on sizes them. The
contract is `python tests/resource_profile_contract.py`, in six parts that
can also be called alone: the specs and the planner's answer
(`gpu_specs_ask_for_auto`), that answer given to `tools/guest_memory.py` with
the budget of `nitro-3060` and of `predator-3070` on 15800 and 31800 MB
(`gpu_specs_fit_each_laptop`), the same answer with a recorded size, as a
start of an existing Machine gives it
(`a_start_only_makes_an_automatic_size_smaller`), the two named profiles of
`arch-dev-vfio` (`named_profiles_still_fix_the_size`), the commands of the
Nitro campaign read as argv (`campaign_asks_for_heavy_by_name`) and those of
`docs/playbooks.md` (`guide_moves_a_heavy_machine_to_the_automatic_size`).
`python tests/looking_glass_linux_contract.py` plans `arch-dev-vfio` too.

Each break was made in place on 2026-12-28, with the file copied first, the
check run, the copy put back and the check run again. All were red, and
green after the copy was put back.

| Break | Check | Observed red |
| --- | --- | --- |
| `memory_mb: 16384` back in `vm-specs/arch-gaming-clean.yml` | the whole contract | `arch-gaming-clean: {'memory_mb': 16384, 'vcpus': 4, 'disk_gib': 100}` |
| The same break | `gpu_specs_fit_each_laptop` alone | `arch-gaming-clean on nitro-3060 with 15800 MB: guest memory refused: you requested 16384 MiB (image minimum 2048 MiB), but only 10160 MiB fits` |
| `resource_profile: heavy` back in `vm-specs/arch-gaming-dirty.yml` | the whole contract | `arch-gaming-dirty names a resource profile` |
| The same break | the planner alone (`gpu_plans`) | `arch-gaming-dirty: guest plan refused: VM arch-gaming-dirty has no reviewed resource profiles` |
| The `arch-dev-vfio` entry removed from `group_vars/all/vm-resource-profiles.yml` | the whole contract | `arch-dev-vfio profiles: None` |
| The same break | `named_profiles_still_fix_the_size` alone | `balanced: guest plan refused: VM arch-dev-vfio has no reviewed resource profiles` |
| `memory_mb: 16384` back in `vm-specs/arch-dev-vfio.yml` | the whole contract; the Looking Glass contract | `arch-dev-vfio: {'memory_mb': 16384, 'vcpus': 4, 'disk_gib': 100}`; `AssertionError` at `plan["memory_request"] == "auto"` |
| `resource_profile: heavy` back in `vm-specs/arch-dev-vfio.yml` | the whole contract; the Looking Glass contract | `arch-dev-vfio names a resource profile`; `AssertionError` at `plan["resource_profile"] is None` |
| The campaign's `vm-reconfigure.yml` command loses `-e guest_resource_profile=heavy` | the whole contract | the argv of that command, without a profile |
| The campaign's `vm-guest-inventory.yml` command is given a profile | the whole contract | the argv of that command, with the profile |
| `tools/guest_memory.py` takes MemTotal as the automatic ceiling | the whole contract | `arch-dev-vfio on nitro-3060 with 31800 MB: 25600` |
| `tools/guest_memory.py` no longer refuses a size under the image minimum | the whole contract | `arch-dev-vfio on nitro-3060:` and the 1024 MiB answer where a refusal was expected |
| `tools/guest_memory.py` no longer takes the recorded size as a limit of a start | the whole contract | `arch-dev-vfio recorded at 9216 on nitro-3060, 30000 of 31800 MB available: 16384, expected 9216` |
| The campaign's `vm-create.yml` command loses `-e guest_resource_profile=heavy` | the whole contract | the argv of that command, without a profile |
| The campaign's `vm-create.yml` command names `balanced` | the whole contract | `{'playbooks/vm-create.yml': 'balanced', ...}` |
| The campaign's `vm-create.yml` block removed, the creation left to the prose | the whole contract | the commands found, without `playbooks/vm-create.yml` |
| The `vm-shutdown.yml` command of `docs/playbooks.md` loses `-e guest_resource_profile=heavy` | the whole contract | `('playbooks/vm-shutdown.yml', None)` among the commands found |
| The `vm-reconfigure.yml` command of `docs/playbooks.md` is given `heavy` | the whole contract | `('playbooks/vm-reconfigure.yml', 'heavy')` among the commands found |

The first break of each pair stops at the spec itself, so the later parts
never run in the whole contract: that is why the second row calls the part
alone. A 16 GiB request does not fit the first laptop's own budget either
when the computer has 16 GB, so the second row names `nitro-3060` before it
reaches `predator-3070`.

The contract reads the commands of the two documents, not their sentences. A
sentence that stops naming the profile while its command still does stays
green: no check reads the prose.
