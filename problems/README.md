# Problem index

These notes keep the failures that changed a HyperLab contract. Start from the
symptom; each page records what was actually wrong, the fix and the regression
proof.

- [GPU policy at Machine creation](machine-lease-policy.md) explains how a
  repeated key in a Template, image manifest or Machine record could grant
  the GPU lease, why a VFIO default could prevent standard creation and how a
  missing default profile was read as null.
- [Machine inspection could report a free name while libvirt was down](machine-inspection.md)
  explains how inspection confirms an absent domain and checks a new
  store without changing the store or the checkout.
- [`guardian-fullscreen-left-unsaid.md`](guardian-fullscreen-left-unsaid.md):
  a focus answer that did not say whether a surface is fullscreen counted as
  a bare desktop for the Guardian; only the compositor saying false does now.
- [`guardian-renderer-lifetime.md`](guardian-renderer-lifetime.md): the
  integrated graphics seen on one output could let the wallpaper move on
  another, and a late answer could bring that back; each answer now belongs
  to the output its poll started on.
- [`quickshell-stdin-open-when-not-enabled.md`](quickshell-stdin-open-when-not-enabled.md):
  Quickshell 0.3.1 writes to a process whose standard input was never
  enabled, so that flag kept nothing silent; with the living wallpaper off
  the shell's state now names no output and writes no request.
- [Image export and competing files](image-export-competing-files.md)
  explains how another file could be overwritten during the final rename
  or removed during cleanup, and how the export now checks ownership.
- [`guests-started-without-the-isolation-table.md`](guests-started-without-the-isolation-table.md):
  the isolation chains accept by policy, so without their table every guest
  reached the host and nothing noticed; a libvirt hook now refuses the start.
- [`guardian-workspace-evidence.md`](guardian-workspace-evidence.md): a repeated
  field could make a covered workspace look bare, and a first repair read a
  broken answer as an empty workspace, so the shell called the source healthy;
  such an answer is now a failure.
- [`guardian-compositor-observations.md`](guardian-compositor-observations.md):
  two outputs could claim the focus, and the shared shell opened the
  compositor's socket itself; the adapter now checks the whole reply, and its
  contract answers with raw bytes.
- [`guardian-renderer-identity-fields.md`](guardian-renderer-identity-fields.md):
  a second driver field, or a value that only ended in `i915`, could pass for
  the integrated graphics; each descriptor must now give one whole driver and
  one whole address.
- [`guardian-gpu-proof-in-compositor-adapter.md`](guardian-gpu-proof-in-compositor-adapter.md):
  the check of the graphics device first read sysfs from the compositor
  adapter; it now belongs to the host telemetry bridge.
- [`guardian-socket-monitor-array-conversion.md`](guardian-socket-monitor-array-conversion.md):
  Qt 6.12 converted the list of monitors as it crossed a signal, so the living
  wallpaper never started; no such list reaches the shell now.
- [`shader-rebuild-fixture-assumed-one-source.md`](shader-rebuild-fixture-assumed-one-source.md):
  the test's fake compiler returned the sphere's package for every source,
  so a second shader turned a good rebuild red; it now follows its input.
- [`launcher-choice-moved-by-itself.md`](launcher-choice-moved-by-itself.md):
  a refresh, a scroll or the list opening under a still pointer moved the
  highlight, so the clipboard could go to a Machine nobody chose; the choice is
  now the Machine itself, checked again when Enter is pressed.
- [`focus-colours-on-return.md`](focus-colours-on-return.md): a lost reply
  could leave Host grey on the keyboard when focus returned to a guest. A
  window returning with focus could also show an old answer on its border.
- [`networks-view-named-by-the-product.md`](networks-view-named-by-the-product.md):
  the networks view read its tab, heading and map action from the product
  name, so renaming the product to Custosphera renamed the view; Sfere is now
  the view's own literal and the product name comes only from shared input.
- [`machine-start-memory.md`](machine-start-memory.md) explains why the
  kernel killed a GPU Machine at first boot and how managed starts now
  account for the RAM used by programs on the host.
- [`domain-xml-guard-missed-second-disk.md`](domain-xml-guard-missed-second-disk.md):
  the domain XML guard compared only the first disk, so a second one could
  pass as managed and come back from a failed memory reduction.
- [`guest-autostart-was-never-read.md`](guest-autostart-was-never-read.md):
  the role looked for a word virsh never prints for a domain, so a Machine
  that libvirt would start by itself passed; an answer that cannot be read
  is now a refusal, and so is a one-time autostart.
- [`label-space-only-below-the-line.md`](label-space-only-below-the-line.md):
  the space of a line height went only below the text, so the words of a
  button stood too high, and it made every height a fraction, so a card cut
  the bottom edge off its first buttons.
- [`browser-image-memory-home-could-swap.md`](browser-image-memory-home-could-swap.md):
  the memory-only home of the disposable browser could still reach the image
  through the base's swap file, and a crash through a core dump; the session
  is now kept out of both.
- [`qcow2-file-references.md`](qcow2-file-references.md) describes how
  disk growth or capture could affect another host file and why the host
  now checks the header before a disk tool follows any reference.
- [`start-locks-outlived-a-boot.md`](start-locks-outlived-a-boot.md):
  a power loss during a Machine start left its lock directories on the image
  store, and every later start was refused, reboots included; the guest
  lifecycle's locks now live in `/run`, which a boot empties.
- [`session-vm-asked-a-password-when-it-stopped.md`](session-vm-asked-a-password-when-it-stopped.md):
  a VM of the user session that stopped made the desktop ask for a password,
  because the sleep guard hook stopped its unit for every domain and for any
  account; it now acts only as root, and only on a unit that runs.
- [`host-window-changed-during-a-rescan.md`](host-window-changed-during-a-rescan.md)
  explains why checking a fresh process table against an old window tree
  could also miss a background connection to a Machine.
- [`host-clock-was-never-set.md`](host-clock-was-never-set.md): the host ran
  about a minute late because nothing set its clock; the base role now runs
  one time client, and operation records, their verification and the age of
  what the shell shows survive a clock stepped back.
- [`host-answer-painted-before-admission.md`](host-answer-painted-before-admission.md):
  a window that had just turned Host could wear Unknown first, journalled as
  `capacity`, when its answer came in while another border was written; the
  painter now decides which proofs fit before it paints any new answer.
- [`panel-read-unknown.md`](panel-read-unknown.md): the platform's own panel
  read Unknown because it had to prove it reaches no Machine, which the
  program that manages them never steadily can; it now reads Host on the
  identity of the unit and files the host installed.
- [`host-grey-flashed-while-the-title-changed.md`](host-grey-flashed-while-the-title-changed.md):
  a focused host window flashed between Host grey and the operator's colours:
  each new title voided the proof under way, and a proof was slow; a title
  now voids nothing and a proof lists each process once per look.
- [`machines-band-host-name-was-a-literal.md`](machines-band-host-name-was-a-literal.md):
  the Machines band read "Host name unknown" on every host because the words
  were a literal and no read carried the name; the telemetry bridge now
  reports the kernel's host name and the band shows it, or "Host" alone.
- [`looking-glass-apply-needed-github.md`](looking-glass-apply-needed-github.md):
  an apply with nothing to change failed because the network was away: the
  Looking Glass checkout was fetched on every run; the role now asks the
  origin only when the checkout on disk differs from the pin.
- [`looking-glass-module-of-another-kernel.md`](looking-glass-module-of-another-kernel.md):
  any line of `dkms status` that named kvmfr counted as the module, so after
  a kernel upgrade the build was skipped and the apply failed at modprobe;
  the role now asks for the pinned version installed for the running kernel,
  builds it when the headers are there, and asks for a restart when not.
- [`ci-download-gave-up-on-an-unlisted-status.md`](ci-download-gave-up-on-an-unlisted-status.md):
  a CI release download was answered with status 618, which
  `curl --retry` does not count as transient, and the toolchain step stopped;
  the downloads now retry any failed answer and stay pinned by SHA-256.
- [`unproven-host-window-channels.md`](unproven-host-window-channels.md):
  an unverified local relay or a pending resolution could leave a
  fullscreen terminal labelled Host; the resolver verifies its channels
  and the shell expires Host before refreshing it.
- [`unattached-transport-colour.md`](unattached-transport-colour.md):
  a viewer still waiting for its Machine, a background SSH query and a
  Looking Glass client took a Machine's colour from arguments or a listener;
  only a live display connection, the terminal's foreground job and the
  domain started with the device now bind a window to a Machine.
- [`x11-window-declared-a-host-pid.md`](x11-window-declared-a-host-pid.md):
  an XWayland window's PID is the one its X11 client declares, so a window
  forwarded from a guest could name a host terminal's PID and take its
  Machine's colour; an X11 surface now reads Unknown.
- [`watch-event-read-as-heartbeat.md`](watch-event-read-as-heartbeat.md):
  a confirmed domain reboot and a heartbeat timeout gave the same
  `hyperlabctl watch` line; each line now carries the libvirt event that
  woke it and the GPU facts that event confirms, and the qemu hook records
  its ladder refusal.
- [`looking-glass-sender-capture-harness-invoke-after-free.md`](looking-glass-sender-capture-harness-invoke-after-free.md):
  the capture contract's failure thread could still be inside the PipeWire
  loop that initialization had just destroyed, and crashed; the failure is
  now queued by the initializing thread itself.
- [`bar-focus-words-elided-domain.md`](bar-focus-words-elided-domain.md):
  middle elision hid the domain beside a coloured core; a separate label now
  keeps domain/state words unelided and tests their painted bounds.
- [`bar-clock-overlapped-narrow-readouts.md`](bar-clock-overlapped-narrow-readouts.md):
  the approximate clock centre collided with long focus and stale readouts;
  measured bounds, compact gaps and capacity including workspace overflow
  keep the 800-pixel fixtures apart.
- [`bar-workspace-message-measured-its-own-wrap.md`](bar-workspace-message-measured-its-own-wrap.md):
  the stale workspace message read its line height from its own width, so a
  text change re-entered its layout and the lab's Qt 6.12 crashed; a hidden
  twin now measures the message and the label never reads its own size.
- [`bar-geometry-measured-in-fallback-fonts.md`](bar-geometry-measured-in-fallback-fonts.md):
  CI drew the rail in DejaVu and reported an overlap the host fonts do not
  have; the contract now refuses fallback fonts and CI installs the shell's.
- [`wizard-provisioning-interrupted.md`](wizard-provisioning-interrupted.md):
  a provisioning cut off half way left nothing behind, so the Machine looked
  ready; every run now keeps a receipt and a log, a Machine reads incomplete
  or unknown until a run finishes, and the last step proves sudo and capture.
- [`legacy-machine-provisioning-unknown.md`](legacy-machine-provisioning-unknown.md):
  every Machine older than receipts read "Provisioning unknown" for good and
  its card printed a command with the home path; an existing Machine can now
  be verified by read-only checks, and the card shows one line, no command.
  Machines finished by hand then read "Not verified yet" with one Verify
  action that records the earlier steps as set up by hand, and open access
  offers the reviewed close-access step next.
- [`running-provisioning-read-as-stopped.md`](running-provisioning-read-as-stopped.md):
  the card dropped the only words that told a live provisioning from a failed
  one, and a receipt was read without asking whether its domain still exists;
  a live run now reads as work in progress and a Machine without a domain as
  not created.
- [`hyprland-watch-heartbeat-postponed-by-ignored-events.md`](hyprland-watch-heartbeat-postponed-by-ignored-events.md):
  title changes and other ignored Hyprland events restarted the watchers'
  heartbeat, so a busy session read "Workspaces unavailable"; the heartbeat
  now counts from the last published snapshot.
- [`guest-fullscreen-fixture-torn-state-read.md`](guest-fullscreen-fixture-torn-state-read.md):
  the fake compositor read a state file the test was rewriting in place and
  crashed, so a correct UNKNOWN looked like a bad receipt; fixture files are
  now replaced whole.

- [`qml-wiring-missed-inherited-item-state.md`](qml-wiring-missed-inherited-item-state.md):
  structural wiring rejected the sphere's inherited Item.state, although
  Qt applied it; the resolver now recognises its actual property owner.
- [`machine-tile-enter-activated-twice.md`](machine-tile-enter-activated-twice.md):
  a tile and its shared card both handled Enter; real key events now require
  one activation, with the shared card owning that key.
- [`machine-tile-wash-hid-shared-feedback.md`](machine-tile-wash-hid-shared-feedback.md):
  the domain wash replaced the shared card's hover and press fill; the tile now
  uses the same handler states to add neutral feedback over the wash.

- [`cli-render-standalone-import.md`](cli-render-standalone-import.md):
  a terminal palette dependency broke direct loading of the status renderers;
  the package import now stays inside the palette reader.
- [`cli-machine-intent-colour.md`](cli-machine-intent-colour.md):
  terminal Machine dots coloured requested intent as confirmed provenance;
  both Machine and VM lists now use the shared inventory classification.
- [`bar-core-palette-gap-disagreed-with-words.md`](bar-core-palette-gap-disagreed-with-words.md):
  an incomplete domain palette made the core hollow while the focus words
  still named an identity; both now consume one presentation answer.

- [`release-campaign-missed-v1-scope.md`](release-campaign-missed-v1-scope.md):
  the historical service campaign could not describe the selected v1; a
  separate version-bound campaign records each required observation.
- [`v1-review-stopped-at-campaign-seal.md`](v1-review-stopped-at-campaign-seal.md):
  sealed v3 campaigns could leave V1 gates pending, and the qualification
  checkbox could be ticked early.
- [`v1-checklist-mixed-evidence.md`](v1-checklist-mixed-evidence.md):
  the V1 roadmap combined software tests and live observations in one box.
- [`roadmap-duplicate-gates-hid-in-markdown.md`](roadmap-duplicate-gates-hid-in-markdown.md):
  evidence annotations and alternate list markers hid duplicate gates, and
  a fence inside a list item could hide a later hardware claim.

- [`product-wallpaper-material-and-resolution.md`](product-wallpaper-material-and-resolution.md):
  product relief lacked the preferred stone and sphere materials; native
  product rendering now shares v3, while the engine pins pool resolution.
  A 4K render also ran out of time on a busy machine; it no longer works
  out layers that draw nothing.
- [`product-reader-edge-divergence.md`](product-reader-edge-divergence.md):
  newline translation, locale ranges and symlink following made product
  identity readers disagree on the same input.
- [`product-visible-inventory-omissions.md`](product-visible-inventory-omissions.md):
  the deferred migration list omitted known lock/login labels and helper
  diagnostics, including stderr recorded in Diagnostics operation details.
- [`product-identity-split-between-checkouts.md`](product-identity-split-between-checkouts.md):
  deployed QML and the CLI checkout could disagree about the display name;
  focus/notifications now use deployed data and cosmetic failures stay cosmetic.
- [`product-help-kept-discovered-names.md`](product-help-kept-discovered-names.md):
  changing the root CLI banner left the previous product name in discovered
  command help and nested options; shared help formatting now covers both.
- [`product-window-rename-broke-focus.md`](product-window-rename-broke-focus.md):
  the compositor adapter's fixed title prefix could not match renamed
  workspaces; it now uses the shared name and retains process ownership.


- [`running-desktop-keeps-old-installed-code.md`](running-desktop-keeps-old-installed-code.md):
  installed QML and recovery Python updates left older presentation processes
  resident; every apply now refreshes residents older than the installed code.
- [`resident-refresh-rejected-symlinked-checkout.md`](resident-refresh-rejected-symlinked-checkout.md):
  resident refresh rejected the configured checkout symlink; resolver hashing
  now resolves the checkout while observer matching retains its literal argv.

- [`trust-pool-render-contract-portability.md`](trust-pool-render-contract-portability.md):
  compressed PNG equality was runtime-dependent; arithmetic marks and product
  geometry drift escaped a contract that checked too few image pixels.
- [`trust-pool-packed-colour-literals.md`](trust-pool-packed-colour-literals.md):
  packed numeric colour constants matched the current palette and escaped
  both the source check and exact rendering; numeric values are now checked.
- [`capability-contract-missed-the-ci-runtime.md`](capability-contract-missed-the-ci-runtime.md):
  the real-process capability contract required Quickshell, but the hosted
  toolchain and contributor prerequisites did not supply it.
- [`theme-preview-parser-errors.md`](theme-preview-parser-errors.md):
  invalid YAML dates, oversized JSON integers and excessive nesting escaped
  the palette preview diagnostic; parser errors now use the ordinary refusal.
- [`networks-loading-after-shell-uptime.md`](networks-loading-after-shell-uptime.md):
  an on-demand inventory read inherited shell startup age and displayed a
  failure before its first reply or completion deadline.
- [`networks-feature-reload-with-unchanged-content.md`](networks-feature-reload-with-unchanged-content.md):
  a file notification clears the opt-in; a successful unchanged reload must
  reapply it even without a text-change signal.
- [`gpu-commandline-bypassed-handoff.md`](gpu-commandline-bypassed-handoff.md):
  textual hostdev detection missed passthrough in QEMU arguments; prepare now
  parses XML and permits only the reviewed Looking Glass extension.
- [`gpu-ladder-state-write-fail-open.md`](gpu-ladder-state-write-fail-open.md):
  the qemu hook ignored a failed rung write and let concurrent prepares
  overwrite a dirtier rung; it now commits under a lock by atomic rename.
- [`emergency-key-active-before-acceptance.md`](emergency-key-active-before-acceptance.md):
  the proposed emergency key was already bound and advertised; it is now
  unbound while the explicit CLI, status and confirmed Restore remain usable.

- [`disposable-boot-access.md`](disposable-boot-access.md): disposable
  restarts discarded the agent restriction and SSH host key; the seed now
  restores the restriction and managed starts refresh the owner's strict pin.
- [`machine-create-kept-record-after-projection-refused.md`](machine-create-kept-record-after-projection-refused.md):
  a creation refused by `project` kept the record `create` wrote, so a
  retry said "already exists"; the shell now creates in one staged step
  that writes the spec first and publishes the record last.
- [`release-pass-with-false-booleans.md`](release-pass-with-false-booleans.md):
  a release gate could pass and seal with its boolean evidence false, and the
  private SPICE socket was typed as text; a pass now needs every boolean true.
- [`showcase-demo-showed-host-values-on-camera.md`](showcase-demo-showed-host-values-on-camera.md):
  the demo script printed this host's names, home path and addresses on the
  terminal of the take; it now prints a generic checklist and fixed reasons.
- [`showcase-name-pattern-checked-three-characters.md`](showcase-name-pattern-checked-three-characters.md):
  the demo's `case` pattern checked only three characters of the Machine
  name, so `ab;id` passed; every character is now checked before any tool runs.
- [`showcase-contract-waited-for-reaping.md`](showcase-contract-waited-for-reaping.md):
  the showcase contract waited for dash to reap a Looking Glass stub that had
  already failed, and timed out in CI; an exited child now counts as ended.
- [`acceptance-contract-depended-on-the-local-zone.md`](acceptance-contract-depended-on-the-local-zone.md):
  the sender-identity contract read its fixed start time in the local
  zone and failed on the UTC runner; it now carries an explicit offset.
- [`vfio-boot-modes-on-vfat-esp.md`](vfio-boot-modes-on-vfat-esp.md):
  vfio_boot asked for 0644 on the vfat ESP, whose mount gives 0755, so
  every apply on Nitro changed the boot entries; the mount now decides.
- [`vfio-boot-initramfs-not-rebuilt-after-a-broken-apply.md`](vfio-boot-initramfs-not-rebuilt-after-a-broken-apply.md):
  a later failure dropped the pending rebuild. The next run now checks
  the preset images and retries before making VFIO the default.
- [`diagnostics-redaction-retained-secret-fragments.md`](diagnostics-redaction-retained-secret-fragments.md):
  quoted secret suffixes and a PEM body survived redaction; complete inputs
  are now redacted before truncation and acceptance shares the redactor.
- [`machine-diagnostics-failed-start-delay.md`](machine-diagnostics-failed-start-delay.md):
  an unstarted diagnostics bridge held the pane busy for the full collection
  deadline; a separate five-second check now settles it and permits retry.
- [`looking-glass-initial-format-failure-hung.md`](looking-glass-initial-format-failure-hung.md):
  a stream or core failure before the first format left sender initialization
  waiting forever; initialization now returns failure through cleanup.
- [`emergency-restore-forgot-unreadable-domains.md`](emergency-restore-forgot-unreadable-domains.md):
  Restore discarded a paused Machine's record after a failed state query;
  unknown state now reports failure and remains recorded for retry.
- [`vault-dialog-failure-granted-consent.md`](vault-dialog-failure-granted-consent.md):
  a failed vault dialog could turn an allow button on standard output into
  consent; the host now rejects every nonzero dialog exit status.
- [`ansible-group-vars-outside-repo.md`](ansible-group-vars-outside-repo.md): a
  test playbook in `/tmp` lost repository `group_vars`.
- [`hyprland-nvidia-headless-output.md`](hyprland-nvidia-headless-output.md):
  NVIDIA-only Hyprland started with no output.
- [`ly-login-environment.md`](ly-login-environment.md): compositor variables
  were configured but missing from the running session.
- [`looking-glass-linux-gcc16.md`](looking-glass-linux-gcc16.md): the pinned
  Linux sender failed to build with GCC 16.
- [`looking-glass-linux-pipewire-frame-lifetime.md`](looking-glass-linux-pipewire-frame-lifetime.md):
  PipeWire frame lifetime and thread-loop locking caused a sender crash.
- [`looking-glass-linux-pipewire-disconnect-lifetime.md`](looking-glass-linux-pipewire-disconnect-lifetime.md):
  PipeWire stream teardown during a real client disconnect could crash the Linux sender.
- [`looking-glass-linux-sdr-flagged-hdr.md`](looking-glass-linux-sdr-flagged-hdr.md):
  the pinned PipeWire sender marked every SDR frame HDR PQ, so colour-managed
  clients tagged sRGB surfaces as ST2084.
- [`guest-idle-lock-blanked-looking-glass.md`](guest-idle-lock-blanked-looking-glass.md):
  a guest reached through Looking Glass no longer locks itself when idle.
- [`focus-accent-kept-old-resolver.md`](focus-accent-kept-old-resolver.md):
  the border and keyboard service now follows a resolver pulled into the
  checkout.
- [`focus-accent-kept-its-own-code.md`](focus-accent-kept-its-own-code.md):
  the border and keyboard service now replaces itself when its own file
  changes in the checkout, instead of keeping its code until the next login.
- [`guest-theme-replaced-identity-wallpaper.md`](guest-theme-replaced-identity-wallpaper.md):
  a guest theme changes colours only; the identity wallpaper stays.
- [`guest-foreign-identity-themes.md`](guest-foreign-identity-themes.md):
  a guest now carries and offers only its own identity theme.
- [`guest-launcher-opened-rofi.md`](guest-launcher-opened-rofi.md): rofi
  stands in only for a guest shell that is not running.
- [`surface-provenance-missed-projected-machines.md`](surface-provenance-missed-projected-machines.md):
  the host bar could not resolve a Machine's window because the resolver
  ignored projected specs.
- [`guest-clock-in-utc.md`](guest-clock-in-utc.md): guests ran in UTC; every
  new Machine now follows the hypervisor's time zone from its first boot.
- [`guest-wallpaper-key-redrew-session.md`](guest-wallpaper-key-redrew-session.md):
  `ALT+SHIFT+W` reloaded the whole session and ran a 1.1 s transition; it
  now changes only the wallpaper with a short fade.
- [`refusal-example-image-got-sealed.md`](refusal-example-image-got-sealed.md):
  sealing Debian broke the unsealed-image refusal suite; the example now uses
  an unbuilt image and a contract checks that it stays unsealed.
- [`guest-account-not-polkit-admin.md`](guest-account-not-polkit-admin.md):
  the Machine account was outside the polkit administrator group, so polkit
  asked for root's password; cloud-init now adds it to its distribution's
  group.
- [`sealed-image-claimed-guest-agent.md`](sealed-image-claimed-guest-agent.md):
  the Debian image was sealed claiming a QEMU Guest Agent it does not carry;
  the claim is now checked inside the image before sealing.
- [`clipboard-receiver-counted-helper-socket.md`](clipboard-receiver-counted-helper-socket.md):
  the clipboard receiver took awww's socket for a second session; it now asks
  logind for the one local graphical session.
- [`looking-glass-splash-after-guest-reload.md`](looking-glass-splash-after-guest-reload.md):
  Looking Glass stayed on its splash screen after `hyprctl reload` in the
  guest; diagnosis open, the sender now keeps its previous log.
- [`fedora-host-key-through-agent.md`](fedora-host-key-through-agent.md):
  whether the host can read a Fedora Machine's SSH host key through the
  agent; diagnosis waiting for Nitro.
- [`guest-kvmfr-owner-before-account.md`](guest-kvmfr-owner-before-account.md):
  on a new Machine udev resolved the kvmfr owner before cloud-init created
  the account; the role re-reads the rules when that happened.
- [`ordinary-ssh-broke-next-start.md`](ordinary-ssh-broke-next-start.md): an
  ordinary `ssh` added a Machine's other host keys to the operator's
  `known_hosts`, and the next start refused them; the pins now live in a file
  only the platform writes.
- [`guest-host-key-unknown-after-first-boot.md`](guest-host-key-unknown-after-first-boot.md):
  a new Machine's SSH host key is now read through QEMU Guest Agent and
  pinned, never accepted from the network.
- [`vfio-registry-refused-second-definition.md`](vfio-registry-refused-second-definition.md):
  a second VFIO Machine was refused while the first was shut off; the GPU
  is now owned only by the running domain.
- [`image-factory-block-condition-skipped-lock-release.md`](image-factory-block-condition-skipped-lock-release.md):
  a successful import skipped its own final check and kept its lock, because
  the commit changed the block's condition.
- [`workbench-root-dotfiles-in-image.md`](workbench-root-dotfiles-in-image.md):
  root's configuration, cache and npm directories reached the first captured
  image; the seal deletes them and the scan refuses them.
- [`workbench-machine-id-after-run-command.md`](workbench-machine-id-after-run-command.md):
  the sealed image kept a machine-id written after the generalization; the
  seal now empties it last.
- [`workbench-sysprep-user-account-arch.md`](workbench-sysprep-user-account-arch.md):
  `virt-sysprep`'s user-account operation cannot read Arch's `login.defs`; the
  Workbench removes users with the guest's own `userdel`.
- [`workbench-sysprep-format-order.md`](workbench-sysprep-format-order.md): the
  first Workbench seal failed because `--format` followed `-a`, and the error
  was hidden behind the tool's bug-report advice.
- [`guest-new-window-opened-maximized.md`](guest-new-window-opened-maximized.md):
  a second terminal hid the first because it opened maximized at the
  application's request.
- [`guest-lua-gradient-border.md`](guest-lua-gradient-border.md): Hyprland's
  Lua configuration refused the classic gradient border string.
- [`guest-hyprctl-dispatch-takes-lua.md`](guest-hyprctl-dispatch-takes-lua.md):
  Desk keys did nothing because `hyprctl dispatch` takes a Lua expression under
  Hyprland's Lua configuration.
- [`guest-stale-package-database.md`](guest-stale-package-database.md): new
  guest packages were requested against a stale sync database and the mirrors
  answered 404; the install is now one full system transaction.
- [`guest-shell-stale-place-at-signal.md`](guest-shell-stale-place-at-signal.md):
  the Desk OSD read a binding before Qt re-evaluated it and announced the
  project of the Desk being left.
- [`guest-theme-change-second-bar.md`](guest-theme-change-second-bar.md): the
  guest theme controller always restarted Waybar, which would have drawn a
  second bar beside the Workspace Shell.
- [`guest-shell-offscreen-harness.md`](guest-shell-offscreen-harness.md): the
  offscreen harness found a shadowed `palette`, a binding loop and a refused
  anchor in the guest shell before any guest ran it.
- [`guest-waybar-over-fullscreen.md`](guest-waybar-over-fullscreen.md):
  the guest shortcut requested maximization instead of true fullscreen; the
  native fullscreen correction is software-verified, deployed and physically
  accepted on Nitro, including Waybar hide and restore.
- [`looking-glass-guest-tearing.md`](looking-glass-guest-tearing.md):
  the reported Valley flicker was physically localized upstream into Valley's
  application-specific OpenGL/GLX/Xwayland path; direct guest and X11 captures
  contain it while Heaven is clean. It is not a HyperLab/Looking Glass
  presentation blocker.
- [`kvmfr-guest-device-sizing.md`](kvmfr-guest-device-sizing.md): host module
  sizing was incorrectly treated as guest policy.
- [`libvirt-kvmfr-cgroup-acl.md`](libvirt-kvmfr-cgroup-acl.md): QEMU could see
  kvmfr on the host but its device ACL still blocked the open.
- [`drawer-layer-shell-margins.md`](drawer-layer-shell-margins.md): correct
  Layer Shell anchors were undermined by stale top/left margins.
- [`nitro-an515-55-rgb-protocol.md`](nitro-an515-55-rgb-protocol.md): sysfs
  accepted RGB writes while the physical AN515-55 keyboard turned off.
- [`nitro-sense-dkms-transaction.md`](nitro-sense-dkms-transaction.md): a
  managed driver update cleaned recovery state before the new runtime was
  proved.
- [`nitro-sense-kbuild-recursion.md`](nitro-sense-kbuild-recursion.md): a
  temporary Kbuild wrapper was reused as input and recursively called itself.
- [`nitro-sense-patch-truncation.md`](nitro-sense-patch-truncation.md): direct
  shell redirection truncated the reviewed overlay after an earlier step failed.
- [`nitro-sense-fan-policy.md`](nitro-sense-fan-policy.md): a healthy service
  applied `0,0` because the requested policy itself still meant firmware auto.
- [`nitro-sense-dkms-provenance.md`](nitro-sense-dkms-provenance.md): the
  target DKMS state was already present when the expected real transition was
  observed; provenance remains open.
- [`nitro-suspend-resume-evidence-race.md`](nitro-suspend-resume-evidence-race.md):
  a post-resume snapshot was captured before the kernel had completed suspend.
- [`nitro-wmi-unknown-function-four.md`](nitro-wmi-unknown-function-four.md):
  the accepted AN515-55 campaign keeps an unclassified WMI event visible.
- [`ansible-become-password-handoff.md`](ansible-become-password-handoff.md):
  a chained hardware gate needed one validated credential and a stable private
  handoff to each Ansible process.
- [`guest-package-upgrade-recovery.md`](guest-package-upgrade-recovery.md): an
  interrupted Arch upgrade required restoring the complete package/kernel
  transaction before guest acceptance continued.
- [`host-desktop-looking-glass-order.md`](host-desktop-looking-glass-order.md):
  a clean rebuild proved that host desktop/session state must land before
  Looking Glass integration.
- [`looking-glass-input-isolation.md`](looking-glass-input-isolation.md): real
  Linux guest video is proved, while host/guest input isolation remains a
  separate open acceptance gate.

- [`looking-glass-render-jinja-assertion.md`](looking-glass-render-jinja-assertion.md):
  the render suite still fails on a Jinja-in-a-constant-string provenance
  assertion; the verifier gate remains open.
- [`control-center-single-surface-dismissal.md`](control-center-single-surface-dismissal.md):
  click-outside dismissal moved from competing Layer Shell/focus paths to one
  cockpit-owned `Gtk.Overlay`.
- [`runtime-inventory-self-heal.md`](runtime-inventory-self-heal.md): ephemeral
  guest inventory recovery must stay behind the authoritative CLI and strict
  runtime-file validation; its final integration gate is still open.
- [`waybar-render-contract-drift.md`](waybar-render-contract-drift.md): shell
  tests now protect mounted modules and routes semantically instead of dead
  hidden modules or positional render indexes.
- [`ly-package-config-validation.md`](ly-package-config-validation.md): the
  installed Ly rejected an assumed validation option, so the role now preserves
  the package configuration and verifies only targeted edits.

- [`trust-palette-theme-drift.md`](trust-palette-theme-drift.md): theme
  variants changed security-domain colors while the Control Center treated
  those colors as immutable semantics.
- [`nitro-sense-led-capability-split.md`](nitro-sense-led-capability-split.md):
  one four-zone allowlist authorized both static colors and a distinct,
  unproved firmware-effect path.

- [`palette-terminal-trust-coupling.md`](palette-terminal-trust-coupling.md):
  Foot ANSI slots borrowed trust-domain tokens, so making trust semantic also
  changed ordinary terminal appearance.

- [`nitro-control-backend-check-mode-preview.md`](nitro-control-backend-check-mode-preview.md):
  the out-of-tree safety stop originally hid the runtime backend landing from
  check mode; the preview now renders files without starting services.

- [`nitro-control-backend-runtime-validation.md`](nitro-control-backend-runtime-validation.md):
  physical end-to-end proof for the typed Nitro runtime privilege boundary.
- [`nitro-keyboard-idle-timeout.md`](nitro-keyboard-idle-timeout.md):
  AN515-55 lighting can idle off and wake on keypress without an exposed timeout ABI.

- [`control-center-trust-color-contract.md`](control-center-trust-color-contract.md):
  geometry verifier followed stale manager literals after trust colors moved to shared palettes.

- [`control-center-theme-reentrant-reload.md`](control-center-theme-reentrant-reload.md):
  synchronous theme selection re-entered the resident GApplication and timed out.

- [`control-center-theme-sway-reload-dismissal.md`](control-center-theme-sway-reload-dismissal.md):
  Sway reload replaced the resident manager while an internal theme selection was still visible.

- [`nitro-control-backend-extra-fields.md`](nitro-control-backend-extra-fields.md):
  the privileged JSON protocol originally ignored fields outside the reviewed operation schema.

- [`documentation-navigation-orphans.md`](documentation-navigation-orphans.md):
  four top-level operator and architecture contracts were added without inbound documentation links.
- [`looking-glass-render-nested-jinja-contract.md`](looking-glass-render-nested-jinja-contract.md):
  a render invariant embedded a role template inside another Jinja expression and searched for the expanded value.

- [`looking-glass-launcher-path-ownership.md`](looking-glass-launcher-path-ownership.md):
  the Control Center action chain reached the correct opener, but the final client executable was still selected through session PATH.
- [`vfio-reboot-power-cycle-recovery.md`](vfio-reboot-power-cycle-recovery.md):
  a guest-only reboot left the Nitro RTX 3060 path unhealthy while an explicit full-QEMU Power cycle restored QGA, networking, NVIDIA and Looking Glass readiness.

- [`sbctl-export-enrolled-keys-landlock.md`](sbctl-export-enrolled-keys-landlock.md):
  the read-only firmware-key export hit the upstream Landlock/output-directory
  bug and now uses a narrow sandbox exception.
- [`operator-shell-strict-mode-leak.md`](operator-shell-strict-mode-leak.md):
  an interactive paste block leaked strict shell options and exited the
  operator terminal on a later non-zero command.
- [`secure-boot-enrollment-handoff.md`](secure-boot-enrollment-handoff.md):
  signed boot artifacts were prepared while the real firmware enrollment and
  runtime Secure Boot proof remained a hardware gate.
- [`dkms-module-signing-trust.md`](dkms-module-signing-trust.md):
  signed out-of-tree modules still lack a proved kernel trust path for a future
  stricter lockdown/module-enforcement policy.
- [`guest-hyprland-autologin-regex-validation.md`](guest-hyprland-autologin-regex-validation.md):
  the guest Ly autologin guard rejected the valid absolute path
  `/usr/bin/Hyprland` because of its regular expression.
- [`linuwu-sense-linux-7.2-strncpy-removal.md`](linuwu-sense-linux-7.2-strncpy-removal.md):
  the pinned Nitro platform driver stopped building on Linux 7.2 at its
  remaining `strncpy()` calls; reboot stayed blocked until a module for the new
  kernel was proved.
- [`nitro-sense-settings-after-driver-reload.md`](nitro-sense-settings-after-driver-reload.md):
  a managed driver reload left the persistent Nitro settings unapplied, and the
  role fell into its full rollback path.
- [`looking-glass-linux-prelogin-primary-handoff.md`](looking-glass-linux-prelogin-primary-handoff.md):
  Looking Glass's built-in SPICE fallback was unreliable for login input; login
  now goes through an owned console before handing over to Looking Glass.
- [`managed-machine-provenance-claim.md`](managed-machine-provenance-claim.md):
  a self-asserted `managed-machine` tag let a dirty plan write a clean
  root-owned GPU handoff policy.
- [`product-inventory-hid-fixture-domains.md`](product-inventory-hid-fixture-domains.md):
  product-only Machines hid running fixture domains while the empty state
  promised they were in Diagnostics.
- [`c10-contract-fixtures-behind-runtime.md`](c10-contract-fixtures-behind-runtime.md):
  the focused C10 gate passed while three discovered contracts still encoded
  pre-C10 fixtures.
- [`session-test-pid-file-race.md`](session-test-pid-file-race.md): the
  session reload tests read a pid file the old manager had just removed as a
  new manager's pid, and failed under load.
- [`domain-xml-guard-missed-exposed-graphics.md`](domain-xml-guard-missed-exposed-graphics.md):
  the domain XML guard accepted a VNC device on every address next to the
  managed SPICE one.
- [`looking-glass-sender-streaming-without-frames.md`](looking-glass-sender-streaming-without-frames.md):
  the Linux sender lost a PipeWire buffer on every empty frame and froze
  silently; it now queues them back and restarts a capture without frames.
- [`looking-glass-super-key-reached-guest.md`](looking-glass-super-key-reached-guest.md):
  a host SUPER shortcut reached a guest terminal as `8;10u`; Linux guests no
  longer receive SUPER.
- [`guest-isolation-skipped-unknown-bridges.md`](guest-isolation-skipped-unknown-bridges.md):
  a guest bridge outside the declared networks reached the host's services;
  both isolation chains now fail closed.
- [`hyperlabctl-deadline-tests-timed-the-host.md`](hyperlabctl-deadline-tests-timed-the-host.md):
  two fullscreen deadline tests failed on a loaded host; they now check the
  outcome, not the wall clock.
- [`hl-lab-check-read-part-of-a-definition.md`](hl-lab-check-read-part-of-a-definition.md):
  the lab host checker read the first devices section and no QEMU
  command-line addition, so a USB disk or a host device outside them passed;
  it now refuses a definition it does not read whole.
- [`hl-lab-vol-list-name-option.md`](hl-lab-vol-list-name-option.md): the lab
  host tool asked virsh's vol-list for a --name option it does not have.
- [`hl-lab-virtio-video-model.md`](hl-lab-virtio-video-model.md): the lab host
  asked for a virtio display device Nitro's QEMU does not ship.
- [`usb-allow-bound-to-port-only.md`](usb-allow-bound-to-port-only.md): the
  shell's USB allow named only a port, so another device plugged in there
  before the root run would have been allowed.
- [`acceptance-report-without-host.md`](acceptance-report-without-host.md):
  the acceptance report ran `hostname`, which Arch does not install, and
  named no host.
- [`guests-reached-host-services.md`](guests-reached-host-services.md): every
  guest could reach the host's own services and every network's resolver.
- [`guest-capture-device-reaches-host-microphone.md`](guest-capture-device-reaches-host-microphone.md):
  every guest had a sound capture device the host microphone could feed.
- [`operation-relay-observer-race.md`](operation-relay-observer-race.md): a
  successful operation was recorded as failed when an observer left during
  its output.
- [`qemu-processes-share-one-identity.md`](qemu-processes-share-one-identity.md):
  every QEMU process could open every Machine's disk.
- [`emergency-stop-blocked-by-its-record.md`](emergency-stop-blocked-by-its-record.md):
  an unreadable emergency stop record stopped the stop itself.
- [`problem-index-missing-and-duplicate-entries.md`](problem-index-missing-and-duplicate-entries.md):
  this index missed five notes and listed one twice.
- [`acceptance-check-log-only-recap.md`](acceptance-check-log-only-recap.md):
  a failed check mode left only the play recap in the log the report named.
- [`acceptance-step-offered-after-failed-check.md`](acceptance-step-offered-after-failed-check.md):
  a destructive step was offered after the check mode that previews it had
  failed.
- [`usbguard-check-mode-failed-on-first-run.md`](usbguard-check-mode-failed-on-first-run.md):
  the USBGuard check mode refused an empty policy on a host that never had
  USBGuard.
- [`acceptance-report-hid-a-dirty-tree.md`](acceptance-report-hid-a-dirty-tree.md):
  the acceptance report named a commit while the checkout differed from it.
- [`looking-glass-acceptance-passed-on-a-stale-sender.md`](looking-glass-acceptance-passed-on-a-stale-sender.md):
  group 16 passed checks against a sender it had not rebuilt and asked the
  operator in front of the waiting logo.
- [`acceptance-refusal-checks-proved-nothing.md`](acceptance-refusal-checks-proved-nothing.md):
  group 7's "cannot reach" checks passed on any error, without a control.
- [`lab-host-status-passed-on-exit-code.md`](lab-host-status-passed-on-exit-code.md):
  group 0's "lab host status" passed whatever the lab host's state was.
- [`usbguard-allowed-check-passed-on-one-device.md`](usbguard-allowed-check-passed-on-one-device.md):
  group 11's "attached devices allowed" passed when any one device was allowed.
- [`apparmor-boot-check-used-wrong-entry-names.md`](apparmor-boot-check-used-wrong-entry-names.md):
  group 10 named the boot entries in the wrong case and grepped the default.
- [`looking-glass-sender-hung-after-capture-stop.md`](looking-glass-sender-hung-after-capture-stop.md):
  the Linux sender's first real capture restart logged "Capture Stop" and
  hung for 28 hours.
- [`looking-glass-sender-frame-handed-over-to-nobody.md`](looking-glass-sender-frame-handed-over-to-nobody.md):
  a frame handed over between two captures signalled nobody and froze the
  Linux sender's stream.
- [`looking-glass-sender-kept-a-freed-session-handle.md`](looking-glass-sender-kept-a-freed-session-handle.md):
  after each capture restart the Linux sender kept a freed portal session
  handle that a failed re-init would use again.
- [`kvm-host-check-mode-failed-without-libvirt.md`](kvm-host-check-mode-failed-without-libvirt.md):
  `foundation.yml --check` stopped at kvm_host on a host that never had
  libvirt.
- [`foundation-check-mode-used-what-it-had-not-installed.md`](foundation-check-mode-used-what-it-had-not-installed.md):
  the other roles of `foundation.yml --check` used commands, units and users
  the same run had not installed yet.
- [`looking-glass-acceptance-asked-before-the-stream.md`](looking-glass-acceptance-asked-before-the-stream.md):
  group 16 asked whether the desktop showed while no client was connected
  to the sender, and the window showed dev-01 through SPICE.
- [`looking-glass-client-output-was-lost.md`](looking-glass-client-output-was-lost.md):
  the Looking Glass client's output reached only its caller, so a client
  that did not reconnect left no trace.
- [`looking-glass-acceptance-failed-on-a-missing-pane-button.md`](looking-glass-acceptance-failed-on-a-missing-pane-button.md):
  group 16 failed and stopped when an older installed shell had no Restart
  capture in the pane.
- [`host-arrow-keys-were-never-bound.md`](host-arrow-keys-were-never-bound.md):
  the host bound focus and moves to H J K L only, so SUPER with an arrow
  did nothing.
- [`fullscreen-ring-acceptance-asked-without-the-stream.md`](fullscreen-ring-acceptance-asked-without-the-stream.md):
  group 12 asked about the ring without checking that dev-01's stream was
  live.
- [`host-pc-speaker-beeped.md`](host-pc-speaker-beeped.md): the host's
  internal PC speaker driver loaded at every boot and beeped.
- [`machine-provision-trusted-names-not-files.md`](machine-provision-trusted-names-not-files.md):
  provisioning took a hand-edited spec for the projection, let unchecked
  arguments, another Template's profile and playbook files through, and
  left the hash file on SIGTERM or when the runner was stopped, or removed
  it beside a playbook that a stop caught while it was being started.

- [`ci-skipped-shell-palette-and-choices.md`](ci-skipped-shell-palette-and-choices.md):
  CI omitted six shell, palette and choices checks that the local verifier ran;
  execution fixtures now compare both paths and require failure propagation.
- [`guest-contract-lost-user-installed-ansible.md`](guest-contract-lost-user-installed-ansible.md):
  the shared guest fixture hid CI's user-installed Ansible executable and Python
  packages when it isolated PATH and HOME.

- [`machine-capability-failures-lost-their-cause.md`](machine-capability-failures-lost-their-cause.md):
  failed capability reads hid known refusal causes or stayed unanswered.
- [`recovery-gpu-ladder-was-reversed.md`](recovery-gpu-ladder-was-reversed.md):
  GPU, Networks and Create readbacks carried a second, reversed rank table.
- [`recovery-network-tiles-overlapped.md`](recovery-network-tiles-overlapped.md):
  fixed network row coordinates contradicted the CSS tile minimum height.
- [`gtk-contracts-required-an-unmanaged-display-server.md`](gtk-contracts-required-an-unmanaged-display-server.md):
  recovery GTK checks required an undeclared X server and failed in the nested lab.
- [`system-panel-did-not-link-the-key-sheet.md`](system-panel-did-not-link-the-key-sheet.md):
  the system panel had no route to the existing complete host key sheet.

- [`trust-pool-pixel-capture.md`](trust-pool-pixel-capture.md):
  a reproducible Qt pixel-buffer capture was empty despite correct material
  samples; explicit bounds and real PNG pixel checks now cover the capture.

- [`external-machines-hidden-and-coloured.md`](external-machines-hidden-and-coloured.md):
  native Machines hid external domains and undercounted running state, while
  recovery assigned DEV without a reviewed spec.
- [`gpu-held-outside-the-handoff-policy.md`](gpu-held-outside-the-handoff-policy.md):
  a device attached to a running domain never reaches the qemu hook, so the
  recorded rung outlived the GPU's real history; doctor and the shell now
  report the holder as unknown, reboot to reset. Open: nothing remembers it.
- [`bar-core-hidden-under-fullscreen-guest.md`](bar-core-hidden-under-fullscreen-guest.md):
  a fullscreen guest covers the bar core and focus item; only the ADR 0039
  ring remains, in colour alone and without a hollow Unknown. Open.
- [`bar-focus-omitted-unsupported-state-word.md`](bar-focus-omitted-unsupported-state-word.md):
  the focus item omitted crashed and unknown inventory state words beside
  the neutral sphere despite retaining the proven Machine domain.
- [`wiring-contract-refused-item-state.md`](wiring-contract-refused-item-state.md):
  the QML wiring contract read a shared word as a HyperLab property and
  refused MachineSphere's Item.state; ADR 0065 now recognises the inherited
  property while refusing it on QtObject-based components.

- [`machine-projection-guard-missed-rendered-tiles.md`](machine-projection-guard-missed-rendered-tiles.md):
  the Machine presentation guard checked an unused component instead of the
  rendered tiles; tiles and dense rows now retain the guest-pixel and lifecycle
  refusals.

- [`shell-refresh-contract-assumed-synchronous-stop.md`](shell-refresh-contract-assumed-synchronous-stop.md):
  real refresh fixtures assumed synchronous SIGSTOP delivery and could accept
  an early stop refusal without inspecting the busy child.
- [`shell-refresh-refused-on-first-incomplete-stop.md`](shell-refresh-refused-on-first-incomplete-stop.md):
  the installed shell refresh failed the host apply on one incomplete
  SIGSTOP sample; it now resumes the shell and retries for ten seconds.
- [`shell-refresh-read-the-shell-it-had-ended.md`](shell-refresh-read-the-shell-it-had-ended.md):
  systemd still named the killed shell while it was being reaped, and the
  refresh failed the host apply on its missing `/proc` entry; an exited
  process is now asked for again within the same 30 seconds.
- [`shell-connections-held-host-applies.md`](shell-connections-held-host-applies.md):
  Machine connections and applications opened from the shell were in its
  control group, so every apply that changed shell code waited for them to
  close; each now runs in a user scope of its own and a restarted shell
  lists the open connections.
- [`shell-refresh-refusal-hidden-by-changed-when.md`](shell-refresh-refusal-hidden-by-changed-when.md):
  open Machine connections correctly blocked the shell refresh, but the
  task's `changed_when` turned the refusal into a `from_json` error; it now
  fails on the exit status and names each busy child.
- [`shell-refused-after-new-bridges.md`](shell-refused-after-new-bridges.md):
  a refusal after the copies left new bridges under an old shell, which
  rejected every capability answer with an unknown verb; the role now
  refuses before copying, unknown verbs are skipped and an older shell says so.

- [`sfere-orbit-clearance.md`](sfere-orbit-clearance.md):
  tangential spacing left adjacent tilted orbits too close in a small window;
  radial clearance now protects every sphere envelope.

- [`sfere-pane-hidden-by-create.md`](sfere-pane-hidden-by-create.md):
  selecting a map sphere left the Create form covering the target pane;
  workspace navigation now settles both selection and the stage subview.

- [`sfere-readout-hover-and-focus.md`](sfere-readout-hover-and-focus.md):
  unconditional hover priority hid the keyboard-focused Machine; the latest
  hover or focus event now selects the readout.

- [`sfere-count-key-collision.md`](sfere-count-key-collision.md):
  a sector count could shadow a Machine named group-clean; disjoint view keys
  now preserve object and readout identity without changing backend names.

- [`sfere-link-through-inner-sphere.md`](sfere-link-through-inner-sphere.md):
  outer spheres shared inner spheres' angles, so a line to the host seemed to
  join two Machines; every sphere in a sector now has its own angle.

- An unreadable network attachment could make an empty or stopped count look
  certain. The band distinguishes observed counts from missing membership.
  [Machines network observation gaps](machines-network-observation-gaps.md)
- Updating the shared network inventory could trigger a QML binding loop in
  the seal panel's rule label. [Rule label height](seal-rule-height-bound-to-layout.md)
- [`sfere-seal-host-name-has-no-source.md`](sfere-seal-host-name-has-no-source.md):
  the seal's host label should read the host's name; the telemetry bridge now
  carries it, and the label still shows only words true of every host until
  the seal is wired to that reading.
- [`sfere-seal-clock-under-session-lock.md`](sfere-seal-clock-under-session-lock.md):
  the seal's clock stops on a hidden tab or window but not behind the locker,
  because the shell keeps no locked state and hears no unlock.
- [`sfere-seal-machine-address-has-no-source.md`](sfere-seal-machine-address-has-no-source.md):
  the seal's tooltip should give each Machine's address, but no read the shell
  makes carries it; it says "address unknown" until one does.
- [`sfere-seal-rules-have-no-runtime-source.md`](sfere-seal-rules-have-no-runtime-source.md):
  rule pulses between networks have no source the shell reads at run time;
  the list is empty, held equal to the rendered ruleset by a contract.
- [`sfere-seal-animation-on-property.md`](sfere-seal-animation-on-property.md):
  the seal's source check refused `NumberAnimation {` but not
  `NumberAnimation on liveTime {`; it now refuses both spellings.
- [`sfere-seal-focus-moved-electrons.md`](sfere-seal-focus-moved-electrons.md):
  rings were sorted with the GPU holder and focus first, so a change of focus
  moved electrons; rings now keep a stable order.
- Ubuntu's QML parser rejected the seal's tick-length variable and prevented
  the host bar from loading. [Diagnosis and fix](sfere-seal-qml-tick-name.md)
- [`sfere-seal-traffic-missed-unmanaged-domains.md`](sfere-seal-traffic-missed-unmanaged-domains.md):
  traffic summed only product Machines' interfaces; it now reads every active
  domain and calls an unobserved network unknown.

- [`rhi-render-offscreen-was-software.md`](rhi-render-offscreen-was-software.md):
  an offscreen OpenGL request silently rendered with the software backend; the
  sphere contract uses a private Xvfb and claims a shader render only on OpenGL.
- [`xvfb-took-the-session-display.md`](xvfb-took-the-session-display.md):
  the sphere contract's Xvfb chose its own display, took :0 from a Xwayland
  listening on path sockets only and unlinked `X0`; it now names a display
  from :99 that has no lock or socket name, with no path socket of its own.
- [`qml-identifier-reserved-by-older-qt.md`](qml-identifier-reserved-by-older-qt.md):
  a navigation route answer named a local `transient`, which CI's Qt 6.10.2
  reserves and Arch's Qt 6.11.2 accepts; every QML file is now checked for
  the words the older parser reserves, and so is the QML that the Python
  contracts and tools hold as text, where `long` came back.
- [`lock-screen-under-a-guest-colour.md`](lock-screen-under-a-guest-colour.md):
  the keyboard kept a guest's network colour under the host's own lock
  screen, so a lock screen drawn by a fullscreen guest looked the same; a
  locked host now shows the operator's own keyboard colours.
- [`installer-fixture-disks-unread-by-a-confined-lsblk.md`](installer-fixture-disks-unread-by-a-confined-lsblk.md):
  on Ubuntu 26.04 the installed `lsblk` may read only the real `/sys`, so it
  listed no disk from the installer tests' own trees and still exited 0; the
  tests now run a copy of the program, and name what was listed when a disk
  is missing.
- [`ci-timeout-kills-only-the-direct-child.md`](ci-timeout-kills-only-the-direct-child.md):
  Ubuntu 26.04's `timeout` kills only the program it started, so the child of
  a test's stand-in kept a pipe open and the report contract gave up; the
  stand-ins are now one process, and the contract runs with such a `timeout`.
- [`window-list-waited-for-a-held-answer.md`](window-list-waited-for-a-held-answer.md):
  the list of windows limited the compositor's client but not the wait for
  the end of its answer, so a process the client left behind could hold the
  list for as long as it lived; the adapter now limits the read itself.
- [`sender-threads-test-read-a-process-still-starting.md`](sender-threads-test-read-a-process-still-starting.md):
  the test of the sender's thread record looked at its stand-in before that
  was asleep; with a busy disk it still waited for its own file, and the
  test was red now and then; it now waits for the stand-in.
- [`wallpaper-choice-replaced-by-an-older-start.md`](wallpaper-choice-replaced-by-an-older-start.md):
  a wallpaper service that restarted during a choice could put the older
  image back, a personal photo included, and the controller and the shell
  read an unclear saved choice in two ways; changes now hold one lock and
  only the controller reads the choice.
- [`panel-stayed-off-after-a-short-idle-inhibit.md`](panel-stayed-off-after-a-short-idle-inhibit.md):
  a program that inhibited idle for a moment while the panel was off started
  the idle rules again, so the one that turns the panel on had nothing to
  resume; the compositor now does it at any key or pointer movement.
- [`hardware-report-last-answer-won.md`](hardware-report-last-answer-won.md):
  the device plan could accept the last of two answers from the hardware
  report or host profile. It now reads both files with the memory
  resolver's strict reader before a definition can change.
- [A running Machine changed GPU shape between checks](running-gpu-choice.md).
  Start now compares the requested shape with both observations, even when
  the receipt stays the same.
- [An unreadable guest key put the home path on the Create page](unreadable-guest-key-showed-the-home-path.md).
  The key check let the error of the read itself through, and its text holds
  the full path. It is now a sentence like every other refusal of the key.

Author: [importriri](https://github.com/importriri).
