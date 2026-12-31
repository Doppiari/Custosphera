# Golden Image Workbench

The Workbench turns a finished workstation guest into a Golden Image. The
decision and its reasons are in
[`adr/0015-golden-image-capture.md`](adr/0015-golden-image-capture.md); this
page is the operator's procedure.

```text
workbench-adopt   explicit: this domain is a Golden Image candidate
workbench-seal    shut off → flat copy → virt-sysprep → leftover scan → digest
image-prepare     the existing local import into the image store
image-validate    the existing receipt check
commit            images/<id>.yml with status sealed and its sha256
workbench-release the candidate and its staging leave the Workbench
```

The source domain is only read. It keeps working after the seal, and you can
keep using it.

## 1. Adopt

```bash
ansible-playbook -K playbooks/workbench-adopt.yml \
  -e workbench_domain=arch-dev-vfio -e workbench_profile=dev
hyperlabctl workbench list
```

The base image is read from `vm-specs/<domain>.yml`; a domain without a spec
names it with `-e workbench_base_image=<image>`. The image id defaults to
`<base>-<profile>-<date>`, for example `arch-dev-20261003`, and can be set with
`-e workbench_image_id=...`. An id that already has a manifest is refused: a
sealed image is never replaced.

A product Machine is never a candidate: a domain with a Machine projection
(`vm-specs/.generated/<domain>.yml`, as every Machine created from a Template
has) is refused at adoption, and again at seal if it became one meanwhile. A
Machine holds a person's work; a Golden Image is built for capture.

## 2. Seal

Shut the domain down first, then either press **Seal** on the candidate in
the shell's Workbench destination, which runs the same playbook through the
operation runner, or:

```bash
ansible-playbook -K playbooks/workbench-seal.yml -e workbench_domain=arch-dev-vfio
```

The playbook installs `guestfs-tools` on the host, and:

1. refuses unless the domain is a candidate and shut off with exactly one
   standalone qcow2 disk. An external data file or a backing file stops
   capture before conversion;
2. copies the disk, flattened, to `/var/lib/hyperlab-workbench/staging/<id>/`
   (root only);
3. generalizes the copy with `virt-sysprep`: every ordinary user account
   (UID 1000 to 59999) and its home directory, removed with the guest's own
   `userdel`, machine identity, SSH host keys, logs, shell histories,
   temporary files, the pacman cache, root's SSH, GnuPG, keyring,
   configuration, cache and npm directories, cloud-init instance state and the cloud-init sudoers file;
4. scans the copy read-only and refuses on any leftover of those;
5. lists the copy's installed packages read-only with `virt-inspector`;
6. checks and hashes it, writes `images/<id>.yml` and
   `images/packages/<id>.txt` into your checkout and prints the import
   command.

The manifest's `build` section records where the image came from ([ADR
0028](adr/0028-image-build-provenance.md)): the checkout commit the Workbench
ran from and whether tracked files differed from it, the base image and its
digest, and the package list's manager, count, file and sha256.

A refused or failed seal removes its staging; nothing reaches the store.

## 3. Import, validate, commit

Run the `image-prepare.yml` command the seal printed, then:

```bash
ansible-playbook -K playbooks/image-validate.yml -e image_factory_manifest=images/<id>.yml
```

Set `status: sealed` and the `sha256` that validation prints in
`images/<id>.yml`, review the whole manifest and the package list, and commit
both. `tests/schema_validate.py` refuses a package list that no longer
matches the digest its manifest pins.

## 4. Release

```bash
ansible-playbook -K playbooks/workbench-release.yml -e workbench_domain=arch-dev-vfio
```

## Reserving an id for a Template

A Template can name an image before the image exists, as a draft. Its
manifest is then a **placeholder**: `status: not-built`, `sha256: null`,
`source_sha256: null`, `source_type: local`, and the reserved `id`. Adoption
accepts that id, and the seal replaces the placeholder with the captured
manifest. Any other manifest, sealed or not, is never replaced: adoption
refuses the id and the seal stops before copying.

## The second capture: `arch-dev-standard`

`workstation-dev-standard` is the development workstation without the
passed-through GPU. Its draft names `arch-dev-standard`, captured from
`arch-dev` (standard device, the same Workspace Shell on the emulated
display, `playbooks/guest-arch-dev.yml`):

```bash
ansible-playbook -K playbooks/vm-guest-inventory.yml -e guest_spec=vm-specs/arch-dev.yml
ansible-playbook -i inventory.ini -i /run/user/$UID/arch-dev.ini playbooks/guest-arch-dev.yml
ansible-playbook -K playbooks/vm-shutdown.yml -e guest_spec=vm-specs/arch-dev.yml
ansible-playbook -K playbooks/workbench-adopt.yml -e workbench_domain=arch-dev -e workbench_profile=dev -e workbench_image_id=arch-dev-standard
ansible-playbook -K playbooks/workbench-seal.yml -e workbench_domain=arch-dev
```

Then the import and validation commands the seal prints, `status: sealed`
and the digest in `images/arch-dev-standard.yml`, `status: ready` in
`templates/workstation-dev-standard.yml` with its `draft_reason` removed,
and the release.

## The disposable browser: `arch-browser`

`browser-disposable` names `arch-browser`, captured the same way from the
candidate VM `arch-browser` (`playbooks/guest-arch-browser.yml`, ADR 0030).
Its session is inside the image, so a Machine from it runs no profile
playbook. The whole session, from the candidate's creation to the release,
is [`disposable-browser-capture.md`](disposable-browser-capture.md).

## Deriving offline: `debian-server`

Some images only need packages added to a sealed upstream base, and the
base cannot be reached safely to install them: the Debian genericcloud image
has no QEMU Guest Agent, so its SSH host key cannot be pinned
([ADR 0026](adr/0026-offline-derived-images.md)). `images/debian-server.yml`
is a placeholder with a reviewed `derive` section (`base: debian`,
`install: [qemu-guest-agent]`). Nothing boots and nothing connects:

```bash
ansible-playbook -K playbooks/workbench-derive.yml -e workbench_image_id=debian-server
```

1. The base is checked: sealed in its manifest, a regular file in the store,
   and its SHA-256 equal to the sealed digest. It is copied to a flat qcow2
   in the root-only staging and never written.
2. `virt-customize --install qemu-guest-agent` runs apt inside the
   libguestfs appliance, with the appliance's own network. apt refuses any
   package whose signature does not verify against the Debian archive keys
   already inside the sealed base; nothing is trusted from the host.
3. `virt-sysprep` runs the default operations (logs, machine identity, SSH
   host keys, package caches) plus the Workbench's deletes, and for apt and
   dpkg removes `/var/cache/apt/archives/*.deb`, `/var/cache/apt/*.bin`,
   `/var/lib/apt/lists/*`, `/var/log/apt/*` and `/var/log/dpkg.log`; the
   machine-id is emptied last.
4. The read-only scan refuses every leftover it already knew and, in
   addition, any downloaded `.deb`, any apt log and `dpkg.log`.
5. The agent must be there and must start by itself: `qemu-ga` and
   `qemu-guest-agent.service` present, and either the systemd wants link the
   package creates or a udev rule that starts the unit when the agent's
   virtio port appears. Otherwise the derivation is refused and its staging
   removed. `image-validate.yml` checks the binary and unit again before the
   seal.
6. The staged image and its manifest, with its `build` section and
   `images/packages/debian-server.txt`, replace the placeholder in the
   checkout; then the printed `image-prepare.yml` and `image-validate.yml`
   commands, `status: sealed` with the digest, and `server-debian` back to
   `ready`. `playbooks/workbench-discard.yml -e workbench_image_id=debian-server`
   removes the staging afterwards.

## Carry it to your other computer

A workstation capture has no public source: its manifest says
`source_type: local` and gives no address. Your other computer gets the
manifest from Git and no image. `image-export.yml` copies the sealed image out
of the store into a directory you name, for example where a USB stick is
mounted:

```bash
ansible-playbook -K playbooks/image-export.yml --check \
  -e image_factory_manifest=images/arch-dev-20261003.yml \
  -e image_factory_export_dir=/run/media/USER/STICK
ansible-playbook -K playbooks/image-export.yml \
  -e image_factory_manifest=images/arch-dev-20261003.yml \
  -e image_factory_export_dir=/run/media/USER/STICK
```

Check mode writes nothing and says which files would be written, the room
they take and the room there is.

- Only a Linux image that is in the store, `status: sealed`, with
  `generalized: true` and `contains_personal_data: false`, is exported. An
  image with a public source is refused with the `image-prepare.yml` command
  that downloads and checks it on the other computer. A Windows image stays
  where it is.
- The image is validated first, exactly as `image-validate.yml` does: a base
  that no longer equals its digest, or whose receipt no longer matches,
  never leaves. The store is only read; no lock, receipt or staging file
  changes.
- The directory must exist, be named by its absolute path, not be a link or
  be reached through one, and be outside the image store. Finding,
  formatting, mounting and encrypting the device are yours.
- Use a private directory and leave it alone during the copy. The export
  stops before writing if any of the three names or their `.partial` names
  already exist. It also refuses to overwrite a file that appears during
  the copy. The filesystem must support a rename that refuses an existing
  destination or a hard link.
- Too little room refuses with the bytes needed and the bytes free. FAT
  cannot hold a file of 4 GiB or more: use exFAT, ext4 or Btrfs.
- The export flushes each `<name>.partial` file, asks the kernel to drop its
  cached pages, then reads it back and compares its SHA-256. Only after all
  three checks pass do the files get their final names, the image last.
  On failure the export tries to remove its own files. It reports the first
  error along with any file it could not remove or whose name now refers to
  another file. After a power loss or interruption, inspect any leftovers
  before retrying. Never import a `.partial` file.
- Beside `<id>.qcow2` are the manifest as it is in the checkout and
  `<id>.qcow2.sha256` for `sha256sum -c`. They help a person. The import
  trusts neither: it compares the image with the manifest in the other
  computer's own checkout.
- The files are `0600` and root's where the filesystem keeps modes and
  owners.

**Treat the stick as private.** The image is for your own computers only.
The Workbench removes ordinary user accounts and their home directories,
clears machine identity and removes keys from known locations. It scans
the copy for leftovers, but a secret stored in an unusual system path can
escape that scan (see [Limits](#limits)). The playbook does not encrypt
the device. Keep it with you or use a device you encrypted yourself.
Unmount it before removing it.

On the other computer, with its checkout up to date:

```bash
ansible-playbook -K playbooks/image-prepare.yml \
  -e image_factory_manifest=images/arch-dev-20261003.yml \
  -e image_factory_local_source=/run/media/USER/STICK/arch-dev-20261003.qcow2
ansible-playbook -K playbooks/image-validate.yml \
  -e image_factory_manifest=images/arch-dev-20261003.yml
```

The export prints these two commands when it ends. This passes the automated
tests; no image has been carried between the two laptops yet.

## What a Machine from this image looks like

No user, no home, no rice and no identity of the source: cloud-init creates
the account on first boot, and the profile playbook
(`guest-arch-dev-vfio.yml`, `guest-arch-gaming-clean.yml`,
`guest-arch-gaming-dirty.yml`) applies the rice. It is quick, because every
package is already in the image.

## Limits

The leftover scan checks known secret locations. A secret you stored in an
unusual system path is not detected; keep personal files in your home
directory, which never reaches the image.

The first sealed image, `arch-dev-20261003`, is published through the
`workstation-dev` Template; [`first-machine.md`](first-machine.md) creates a
Machine from it. The shell's Workbench section (phase 2) follows.
