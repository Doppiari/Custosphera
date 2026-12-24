# Capturing the disposable browser image

`browser-disposable` is a Template of throwaway Machines on the `dirty`
network: one Firefox, full screen, and a disk that is discarded at every
stop. Its image, `arch-browser`, is captured through the Workbench as
[ADR 0030](adr/0030-disposable-browser-image.md) decides (option A,
Firefox). This page is the operator's capture session, in order; the
Workbench itself is explained in
[`golden-image-workbench.md`](golden-image-workbench.md).

```text
build     a candidate VM arch-browser from the sealed arch base, the profile twice
try       reboot it and look: Firefox alone, full screen
seal      shut it down, adopt it, seal it
import    image-prepare, image-validate, manifest review
commit    images/arch-browser.yml sealed with its digest, the Template ready
release   the candidate leaves the Workbench
```

## What the image carries

`playbooks/guest-arch-browser.yml` applies one role,
`guest_disposable_browser`:

- a system account `browser` (UID 900, below the 1000 to 59999 range the
  Workbench removes), with no password, no login shell and no group but its
  own: it cannot log in, use sudo or act as a polkit administrator;
- its home `/var/lib/browser` is a tmpfs, never swapped, mounted before
  greetd starts. The Firefox profile, cache and downloads stay off the disk,
  so trying the session before the seal leaves no history, cookie or
  download in the image;
- the session may not use the swap file of the `arch` base, and no core dump
  is stored: the seal cleans neither. What the account writes elsewhere,
  in `/var/tmp` or the journal, does reach the candidate's disk; the seal
  deletes those files;
- greetd runs one session and no greeter: `cage` with Firefox as `browser`
  on the second virtual console. When Firefox closes greetd exits, and
  systemd starts it again about a second later, however often that happens;
- Firefox policies in `/etc/firefox/policies/policies.json`: no saved
  passwords or form data, no Firefox account and so no sync, everything
  cleared when Firefox closes, no self-update;
- no SPICE agent, and the VM spec keeps the clipboard and shared folders
  off. Nothing crosses back to the host: a download stays in the Machine
  and is gone at its next stop.

## 1. Build the candidate

`vm-specs/arch-browser.yml` is a permanent VM on the sealed `arch` base:
the candidate must keep what the profile installs until the seal. Machines
from the sealed image are disposable.

```bash
ansible-playbook -K playbooks/vm-create.yml \
  -e guest_spec=vm-specs/arch-browser.yml \
  -e guest_start_after_create=true \
  -e "{\"guest_cloud_init_ssh_public_keys\":[\"$(command cat ~/.ssh/hyperlab_ed25519.pub)\"]}"
ansible-playbook -K playbooks/vm-guest-inventory.yml -e guest_spec=vm-specs/arch-browser.yml
ansible-playbook -i inventory.ini -i /run/user/$UID/arch-browser.ini playbooks/guest-arch-browser.yml
ansible-playbook -i inventory.ini -i /run/user/$UID/arch-browser.ini playbooks/guest-arch-browser.yml
```

The second profile run must end with `changed=0`. The profile needs no
password: the candidate's account is cloud-init's, and the seal removes it.

## 2. Try it

```bash
ansible-playbook -K playbooks/vm-reboot.yml -e guest_spec=vm-specs/arch-browser.yml
hyperlabctl open console arch-browser
```

Firefox fills the screen with no login and no other window. Open a public
page and sign in nowhere: the candidate's disk becomes the image. Close
Firefox (`Ctrl+Q`): it starts again, with no history, also after closing it
six times in a row. The page `about:policies` lists the policies above as
active. Close the console.

## 3. Seal

```bash
ansible-playbook -K playbooks/vm-shutdown.yml -e guest_spec=vm-specs/arch-browser.yml
ansible-playbook -K playbooks/workbench-adopt.yml -e workbench_domain=arch-browser -e workbench_profile=gaming-dirty -e workbench_image_id=arch-browser
ansible-playbook -K playbooks/workbench-seal.yml -e workbench_domain=arch-browser
```

The Workbench is unchanged for this image. Its profile decides only the
network the sealed manifest allows, and `gaming-dirty` is the profile whose
network is `dirty`; the session comes from the image, not from that
profile. The base is read from the VM spec (`arch`). `arch-browser` is a
placeholder, so adoption accepts the id and the seal replaces the file.
The leftover scan ignores `browser`, a system account with its home outside
`/home`.

## 4. Review, import and validate

The seal writes `images/arch-browser.yml` and
`images/packages/arch-browser.txt`. Before the import, correct what the
Workbench writes for workstation images:

- `display_name: HyperLab disposable browser`;
- `supports.vfio: false` (the seal copies the `arch` base, which allows it);
- `defaults.lifecycle: disposable`;
- `min_memory_mb: 2048`;
- `notes`: say that the session is Firefox under cage as the system account
  `browser`, built by `playbooks/guest-arch-browser.yml`, and that Machines
  from the image run no profile playbook.

Leave `network_allowlist: [dirty]`, the `build` section and every digest as
the seal wrote them. Then run the import command the seal printed:

```bash
ansible-playbook -K playbooks/image-prepare.yml -e image_factory_manifest=images/arch-browser.yml -e image_factory_local_source=/var/lib/hyperlab-workbench/staging/arch-browser/arch-browser.qcow2 -e image_factory_source_sha256=<sha256 printed by the seal>
ansible-playbook -K playbooks/image-validate.yml -e image_factory_manifest=images/arch-browser.yml
```

## 5. Commit

In one commit: `status: sealed` and the `sha256` that validation printed in
`images/arch-browser.yml`, `images/packages/arch-browser.txt`, and
`status: ready` in `templates/browser-disposable.yml`, with the comment
above it removed. Only that commit makes the Template ready, and it turns
the draft checks of `tests/guest_disposable_browser_contract.py` and
`tests/c10_published_template_contract.py` into checks of the ready
Template on the sealed digest.

## 6. Release

```bash
ansible-playbook -K playbooks/workbench-release.yml -e workbench_domain=arch-browser
```

The candidate VM keeps working and can be rebuilt or destroyed; it is not a
Machine and never becomes one.

## Still open

- Creating the Machine: the shell refuses a Template that is not a server
  and has no profile playbook, and `browser-disposable` must not have one,
  because its session is already in the image. Until provisioning has a path
  for such a Template, it can be `ready` and still create no Machine.
- Whether a download may ever leave the Machine (milestone 6).
- A Machine from `browser-disposable` reset on its first stop, proven on
  Nitro: the roadmap item stays open until then.
