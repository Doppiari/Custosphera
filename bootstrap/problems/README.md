# Problem index

These notes preserve failures that changed the installer or its verification
contract. Each page records the observed symptom, the unsafe assumption and
the check that now prevents a regression.

- [`arch-chroot-bind-mounted-resolv-conf.md`](arch-chroot-bind-mounted-resolv-conf.md)
  explains why a bind-mounted resolver file must not be replaced as a regular
  file during installation.
- [`argon2id-is-built-into-cryptsetup.md`](argon2id-is-built-into-cryptsetup.md)
  records the portable Argon2 capability probe used by the storage path.
- [`bats-negative-assertion-that-asserted-nothing.md`](bats-negative-assertion-that-asserted-nothing.md)
  documents a negative test that once passed without observing its target.
- [`dry-run-asks-for-luks-passphrase.md`](dry-run-asks-for-luks-passphrase.md)
  records why the dry run asks for the LUKS passphrase and what it runs.
- [`losetup-loop-module-not-loaded.md`](losetup-loop-module-not-loaded.md)
  covers disposable storage tests on systems where the loop module is not
  loaded yet.
- [`luks-passphrase-trailing-newline.md`](luks-passphrase-trailing-newline.md)
  explains the passphrase transport rule used by real LUKS2 tests.
- [`storage-contract-was-not-valid-yaml.md`](storage-contract-was-not-valid-yaml.md)
  records why the storage contract is tested through a YAML parser.
- [`testing-without-udev-or-device-mapper.md`](testing-without-udev-or-device-mapper.md)
  defines why the complete storage gate requires an Arch-capable VM instead of
  a restricted container.
- [`verify-used-an-unlocked-sudo.md`](verify-used-an-unlocked-sudo.md)
  records why the verifier runs as a normal user and never calls sudo.
- [`installer-erased-before-knowing-the-computer.md`](installer-erased-before-knowing-the-computer.md)
  records why the supported laptop is recognised before the disk is erased.
- [`install-exit-overtook-its-last-events.md`](install-exit-overtook-its-last-events.md)
  records why the end of an installation is reported after its last event.
- [`iso-notice-file-classification.md`](iso-notice-file-classification.md)
  records why source/bytecode names are not counted as image notice texts.
- [`iso-kernel-parameters-are-not-medium-identity.md`](iso-kernel-parameters-are-not-medium-identity.md)
  separates required archiso boot parameters from the rendered medium title.
- [`iso-live-hooks-and-firstboot.md`](iso-live-hooks-and-firstboot.md)
  records an initramfs hook error hidden by success and an interactive setup
  prompt that stopped the live login.
- [`iso-build-cache-and-timestamps.md`](iso-build-cache-and-timestamps.md)
  diagnoses unequal development images with equal package manifests and keeps
  signing ineligible.
- [`iso-exact-input-scalars.md`](iso-exact-input-scalars.md)
  records trailing line breaks in revision fields, duplicate literal
  permissions and an ignored mode flag.
- [`iso-profile-and-release-guard-gaps.md`](iso-profile-and-release-guard-gaps.md)
  records missing content checks in enumerated overlays and the offline
  regression coverage for build and release refusals.
- [`planner-avatar-missing-from-source-archives.md`](planner-avatar-missing-from-source-archives.md)
  records why the avatar's exclusion from the headless ISO no longer uses
  the attribute that Git applies to every archive.
