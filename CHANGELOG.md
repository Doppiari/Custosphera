# What's new in Custosphera

Newest first. Every change that a user or contributor would notice is listed
here, in the same commit that makes it, under the day it was finished.

There is no release yet. These changes pass the automated tests; that does not
mean each one has been checked on a laptop. Hardware results are kept
[separately](evidence/hardware/compatibility.yml), and the
[draft notes for version 1](docs/release-notes-v1.md) say what is still missing.

## 2026-12-23

- **Added:** a poweroff or reboot of the host can now ask the running system Machines
  to shut down, and force off what still runs after 120 seconds. It is a separate step
  for now, not part of the ordinary update, and it counts from the next start of
  libvirt, in practice the next restart of the host. The Machines are asked one at a
  time, and none after the first request that fails. A Machine started after the
  shutdown began is not asked. Nothing is asked when the shutdown does not go through
  the system's login manager.
- **Changed:** a workstation Template may now offer the clean network as well as dev,
  so a workstation for personal accounts can live where nothing untrusted runs. The
  dirty, services and lab networks stay closed to workstations. The Templates that come
  with Custosphera keep the networks they had.
- **Fixed:** updating a laptop that already has the right Looking Glass source no longer
  needs GitHub for it. Before, losing the network at that moment stopped the update
  halfway. A first installation still needs it.
- **Changed:** on Hyprland only the window you are using now shows the colour of its
  network on its border; the others share one quiet border. Super+N shows the network
  of every window for a few seconds, or until you press it again, also while a
  fullscreen Machine has the keyboard.
- **Changed:** the coloured ring around a fullscreen window now appears for a few
  seconds with the name of the Machine and its network, then leaves the picture free.
  It stays when the host cannot place the window, or when the keyboard light is not
  confirmed to show that Machine's network. You can also choose to always keep it.
- **Changed:** while the host is locked, a keyboard that follows the focused window
  shows your own colours. If you see the colour of a network there, or a ring around
  the lock screen, do not type the host's password: a Machine may have drawn it.
- **Changed:** the bar says "Not verified" for a window that cannot be checked, and
  keeps to one line.
- **Fixed:** the keyboard no longer stays Host grey after you go back to a Machine, and
  its colour returns by itself after the keyboard could not be reached for a moment.
- **Changed:** drawing the product wallpapers again from source is faster, and gives
  exactly the same pictures.
- **Fixed:** a Machine that libvirt would start by itself, always or only the next
  time, is now refused by every operation on it when its settings do not ask for that.
  Before, this was never noticed. The message gives the command that puts it right.

## 2026-12-21

- **Fixed:** a Machine with automatic memory now takes into account how much memory
  is free when it starts, and leaves 3 GiB for the host on both laptops. If it has to
  start smaller, it says so, and keeps that size until you reconfigure it. If it cannot
  start, the message says whether programs on the host or other virtual machines are in
  the way. If a start dies because the host ran out of memory, it says that too.
- **Fixed:** a Machine that was given an extra disk outside Custosphera is now refused
  by every operation on it. If making its memory smaller fails, the Machine gets its
  earlier definition back, or you are warned not to start it.
- **Fixed:** settings that give the same value twice are now refused. Before, the last
  one won.
- **Fixed:** a Machine with a fixed size above the automatic maximum now starts
  unchanged, as long as it fits.
- **Fixed:** a virtual disk that points to a separate data file, or to a parent
  image nobody planned, is now refused before the host works on it. This covers
  inspecting a Machine's disk, growing it, backing up or restoring a service, and
  building a Golden Image.
- **Fixed:** the Machines view shows a provisioning that is still running as work in
  progress; only one that stopped shows a warning. When you started it from the
  desktop, its operation window is one click away. A Machine whose virtual machine is
  gone reads "Not created" instead of "Provisioned", and its disabled operations say so
  too. The command that resumes a provisioning says when to start the Machine first.

## 2026-12-20

- **Changed:** on the front page, looking at an update and applying it are now two
  separate steps. Each step stops at the first thing that fails: a missing folder, a
  missing settings file, a graphics card it does not recognise. Applying an update
  checks these again.
- **Fixed:** stopping a virtual machine in your own user session no longer asks for
  the host password. When a Machine of the system stops, the host first confirms
  that it is keeping the laptop awake for it, and only then lets go.
- **Fixed:** setting the host's clock back no longer leaves an operation on a Machine
  unfinished. Before, the Machine stayed busy and the next operations were refused until
  the clock caught up. The desktop also no longer takes an old reading for a
  confirmation, or shows an outdated one as current, because the clock moved.
- **Fixed:** the grey border of a Host window no longer disappears for a moment when a
  command starts in it just as another program ends. The same timing could leave the
  border grey when a new background program connected to a Machine.

## 2026-12-19

- **Added:** one command redraws the two pictures of the desktop on these pages. It
  replaces both or neither, also when you stop it halfway.
- **Added:** the host now sets its clock from the network, at once and at every start,
  so its logs agree with those of its Machines. It only asks for the time and answers
  nobody. If another program already sets the clock, you can say so in the settings
  for that computer. A computer that Custosphera does not recognise is refused before
  its clock is touched, also when you install only the support for virtual machines.
- **Fixed:** the front page now has separate update commands for each way of
  installing, because the wrong ones can set up another account. It also says that
  the graphical installer checks the graphics card only after erasing the disk, and
  what a new computer needs before its first Machine.

## 2026-12-18

- **Fixed:** Custosphera's own panel now reads as Host, also while it is busy with
  Machines. On Hyprland its border is grey. The keyboard lights turn grey too, but
  only if you have set them to follow the window you are using, which is off by
  default. The panel is recognised by how it was installed and started, not by its
  name. Another program that uses the same name, or a panel changed by a personal
  setting, reads as not recognised.
- **Fixed:** on Hyprland, the border of a window that has just become a Host window,
  for example when its SSH session ends, turns grey at once. Before, it could first
  show the tone of a window that cannot be placed.
- **Fixed:** after an update, the service that colours the window borders on Hyprland,
  and the keyboard lights if you let them follow the window, uses the new code
  within a few seconds, without logging out. This works from your next login on. An
  update that cannot be loaded is ignored, and the version that is running goes on.
  One that loads and then fails leaves the borders without network colours until a
  working update arrives.

## 2026-12-17

- **Changed:** the front page is shorter and shows the desktop. The longer lists
  moved to a [documentation index](docs/README.md), and this page now lists
  changes by day.
- **Changed:** the top bar now says Host, in grey, for a window of the laptop
  itself once it is shown to reach no Machine. If you open an SSH session to a
  Machine in it, the bar changes within about a second. A window that cannot be
  checked still reads as not recognised. The keyboard lights follow the same rule
  when they show the network in use.
- **Changed:** on Hyprland, the borders of windows you are not using now show the
  colour of their network too. Grey is a window of the laptop itself, and a light
  neutral tone is a window that cannot be placed. A soft halo marks the window you
  are using. At most 32 windows are coloured at a time. Sway keeps its neutral
  borders.
- **Changed:** a helper program that a window leaves running, such as a browser's
  crash handler, is now checked too, instead of making the window read as not
  recognised. Asking the system to wait before a shutdown no longer does so
  either. Chrome and Firefox still read as not recognised for other reasons, and so
  does a terminal that either was opened from.
- **Fixed:** the installation commands on the front page now come after the step
  that creates your account, and use your settings. Run earlier, or from another
  folder, they stopped halfway.
- **Fixed:** on Hyprland, the grey border of a Host window no longer flashes when the
  window keeps changing its title, as a terminal does. Nor do the keyboard lights, if
  you have set them to follow the window you are using. Checking a
  window also takes about a quarter of the processor time it took, and Host windows
  are not checked while the screen is locked or off.

## 2026-12-15

- **Added:** the Machines page shows the real name of the host computer.
- **Added:** a Machine set up by hand can be checked with **Verify** and then reads
  "Verified · set up by hand". If the check finds that setup access is still
  open, the page offers **Close access**. You can start an unverified Machine as
  before.

## 2026-12-14

- **Changed:** Trust Model is now the only desktop theme. A computer that used
  one of the removed colour themes switches to it.
- **Changed:** the login screen shows Custosphera, with two sessions. A new
  installation lists Custosphera Hyprland first and Custosphera Sway second.
- **Fixed:** running the tests could stop new X11 applications from opening until
  the next login.
- **Fixed** (2026-12-21) Automatic memory now accounts for the RAM available
  when a Machine starts and budgets 3 GiB for the host on both laptops; a
  Machine made smaller for that says so and keeps the size until it is
  reconfigured. A refusal names what is in the way, programs on the host or
  other virtual machines, and a start that dies reports if the host ran out
  of memory.
- **Fixed** (2026-12-21) A Machine whose virtual machine definition has
  gained a disk outside Custosphera is now refused by every Machine
  operation, and a failed memory reduction gives the virtual machine back
  the definition it had before, or warns not to start the Machine when that
  cannot be confirmed. Settings that state the same value twice are refused
  instead of read as the last one, and a fixed-size Machine larger than the
  automatic maximum starts unchanged while it fits.
- **Added** (2026-12-21) The disposable browser image has a recipe and a
  capture procedure: Firefox alone, full screen, as an account that cannot
  log in or administer the Machine, with a home that lives only in memory
  and is kept out of swap and crash dumps. Closing Firefox opens it again.
  The image is not built yet, so the disposable browser is still not
  offered.
- **Fixed** (2026-12-21) Machine inspections, disk growth, service backups
  and restores, and Golden Image builds now refuse disks that point to an
  external data file or an unexpected backing file.
- Images are pinned by SHA-256 digest and checked again at every use.
  Official cloud images are downloaded and compared with the vendor's
  checksum file.
- The Workbench captures a shut-off virtual machine, removes every user
  account and home with `virt-sysprep`, scans for leftovers and seals the
  result as a read-only Golden Image.
- A Template pins one sealed image and limits the network, GPU use and
  resources a Machine may have. A Template that asks for more than its
  class allows is refused.
- `hyperlabctl machine create` records a Machine's intent, and `machine
  project` writes the virtual machine definition derived from it. The
  shell's Create view performs the same steps and runs the provisioning
  playbooks in one operation window, where the password prompts appear.
- Staged creation writes the Machine definition first and publishes the
  record last. If this intent stage is refused, its new files are removed
  when cleanup succeeds. Otherwise, the refusal says "cleanup incomplete"
  and names what stays. A process killed between the two writes can leave
  a definition that keeps the name taken. Failed provisioning retains the
  record, the definition and any libvirt domain already defined; see
  [ADR 0053](docs/adr/0053-withdraw-machine-intent.md) (proposed) for the
  cleanup and recovery limits.
- In the manual `create` and `project` path, `hyperlabctl machine withdraw`
  removes a record only when its bytes match the supplied SHA-256 digest,
  no generated definition matches the record's projection and no libvirt
  domain has that name. A stale, well-formed definition is kept; unreadable
  or unsafe inputs are refused.
- Server Machines (`server-arch`, `server-fedora`) are reached over SSH
  only. Their SSH host key is read through the QEMU guest agent and pinned,
  so the first connection never trusts a key offered on the network.
- After provisioning, the guest agent answers only the calls HyperLab uses;
  running commands through it is refused, and this is checked from the
  host.
- Disposable Machines lose everything they wrote when they stop. No
  disposable Machine has been tried on hardware yet.
- Every new Linux Machine starts in the host's time zone.

## 2026-12-09

- **Changed:** new Guardian wallpapers for the host and the Machines, and a new
  lock screen image.

## 2026-12-08

- **Added:** the graphical installer now sets up the whole platform. After the
  first restart it finishes by itself and opens the Hyprland login. If a step
  fails, it shows the reason and can be retried.
- **Added:** new Custosphera logo and tagline, "Guardian of Spheres".
- **Changed:** a new installation starts Hyprland by default. An existing choice
  is kept.
- **Changed:** the graphical installer asks you to tick a box before it erases
  the disk, instead of typing the disk's name.
- **Changed:** the project page and the installer's pages now state the current
  licence, GPL-3.0-or-later.
- **Fixed:** after installation, the installer asks the computer to start the new
  disk first, even with the installer stick still plugged in. This can fail, and
  the installer may then start again.

## 2026-12-07

- **Added:** a graphical installer, in Italian and English. It joins a Wi-Fi
  network, installs the encrypted system and shows its progress. It has been
  tried in a virtual machine; no laptop result is published.
- **Added:** the installer medium includes Wi-Fi and AMD graphics firmware.
- **Changed:** the installer, the platform and the hardware results now live in one
  repository, with their history.

## Before 2026-12-07

Earlier work, grouped by area.

**Installer**

- Installs Arch Linux on an encrypted disk. A second disk can be encrypted and
  kept for virtual machines. Swap stays in memory.
- A normal run only shows what would happen. A real run erases each disk you
  confirm. Another disk with the same partition labels is left alone.
- Creates Secure Boot keys and signs the boot files. Turning Secure Boot on in
  the firmware is still done by hand.

**Host**

- Recognises the graphics cards of the two reference laptops and stops on any other,
  unless you choose the profile that does not lend the graphics card. It does not
  check the laptop model.
- Sets up five networks that cannot reach each other. A virtual machine can ask
  the host only for an address and for names.
- Lends the NVIDIA GPU to one Machine at a time. Each Machine that can use it
  has a GPU trust level, which is set separately from its network. Until the next restart
  of the laptop, the GPU can pass only to a Machine with an equal or lower level.
- Refuses to keep virtual machines, or swap, on storage that is not encrypted.
- Keeps the laptop awake while a Machine uses the GPU, or another device of the
  laptop that was handed to it.
- Offers Hyprland as the main desktop and Sway as the second choice.

**Images and Machines**

- Checks every image against its recorded checksum before using it.
- The Workbench turns a prepared virtual machine into a reusable image. It removes
  the ordinary accounts, their home folders and known sensitive files from the copy.
  It does not find private files kept in other places.
- Machines can be created from the desktop or the command line. If the setup
  stops, it can continue from the failed step.
- Arch and Fedora servers are reached over SSH. The host learns their key without
  trusting the network.
- A disposable Machine discards the changes to its virtual disk when it stops.

**Workstation inside a Machine**

- Groups work into Desks and projects, with a launcher, a list of keys and quiet
  mode. If this desktop fails, a simple bar replaces it.
- Text goes from the host to a Machine only when you send it. There is no shared
  clipboard, shared folder or microphone.

**Fixes to checks that let too much through**

- The Debian image was said to include a tool that it lacks. Debian servers are a
  draft until a complete image exists.
- The GPU rule could be lost when its record was not written. The start is now
  refused.
- A diagnostics archive could keep parts of a password. Secrets are now removed
  before any text is shortened.
