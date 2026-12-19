# Custosphera

<img src="tools/brand/custosphera.svg" alt="Custosphera logo" width="96">

**One laptop, several separate computers.** Custosphera turns an Arch Linux
laptop into a workstation where each kind of work runs in its own virtual
machine, on its own network.

[![ci](https://github.com/Doppiari/Custosphera/actions/workflows/ci.yml/badge.svg)](https://github.com/Doppiari/Custosphera/actions/workflows/ci.yml)

[What's new](CHANGELOG.md) · [Install](#start-here) · [Documentation](docs/README.md) · [Contributing](CONTRIBUTING.md) · [Licence](LICENSING.md)

![Four pages of the Custosphera desktop: network map, Machines, New Machine and Workbench](docs/media/tour.gif)

*The desktop drawn from this repository with made-up demo data. It is not a
recording of a running laptop.*

## What it does

- **Keeps work apart.** A virtual machine joins one of five networks: `clean`,
  `dev`, `services`, `dirty` or `lab`. The networks cannot reach each other, and
  `lab` has no internet access.
- **Lends the graphics card.** One virtual machine at a time can use the
  laptop's NVIDIA GPU. Its picture comes back to the desktop through Looking
  Glass.
- **Shows where a window belongs.** The top bar names the virtual machine and
  the network of the window you are using, or says that it does not recognise
  it. The laptop decides this; a virtual machine cannot change it.
- **Creates virtual machines from known images.** Each image has a recorded
  SHA-256 checksum, which is checked again at each use.
- **Encrypts the disk.** The installer encrypts the system and the virtual
  machines.

The main desktop is Hyprland. Sway is installed as the second choice.

## Where it stands

**Custosphera has not been released and is still in development.** Try it only
on a computer whose disks you can erase.

| Area | Today |
| --- | --- |
| Acer Nitro 5, RTX 3060 | Lending the graphics card and showing its picture have each worked. The complete test is still to do. |
| Acer Predator Helios 300, RTX 3070 | Only a graphics card power fix has been confirmed. The complete test is still to do. |
| Other computers | Not tested. The setup recognises the graphics card, not the laptop model: it stops on a card other than these two, unless you choose the profile that does not lend the graphics card. |
| Arch and Fedora servers | Included and covered by the automated tests. No hardware result is published. |
| Development workstation | Needs an image you build yourself; none is published. |
| Debian server | Draft, not available yet. |

[Hardware results](evidence/hardware/compatibility.yml) ·
[What is missing before version 1](docs/release-notes-v1.md) ·
[Roadmap](docs/roadmap.md)

Custosphera does not offer the guarantees of Qubes OS. The
[threat model](docs/threat-model.md) says what it protects against, and what it
does not.

## Start here

**The installer erases disks.** Back up your data and disconnect every disk you
are not installing to. Then choose a route:

- **Graphical installer:** it encrypts the disk, installs the system, and sets
  up the rest on the first start. **It checks the graphics card only on that first
  start, after the disk has been erased**, so make sure that your laptop is in the
  table above. There is no ISO to download yet. The
  [development medium](bootstrap/iso/live-installer/README.md) is built by hand,
  for the project's own laptops, and starts only with Secure Boot off.
- **Terminal:** follow the [setup guide](evidence/SETUP.md), which begins with
  the official Arch Linux medium.

Before the commands below, finish steps 2a and 2b of the guide. They
[create your administrator account](evidence/SETUP.md#2b-set-the-account-password-transfer-ownership-log-in-anew),
put the project in its home folder and save a small settings file with the
account's name. Then log in with that account and run:

```bash
cd ~/hyperlab-ansible
export LAB_VARS="$HOME/.config/hyperlab/host.yml"
ansible-playbook -K playbooks/preflight.yml -e "@$LAB_VARS"
ansible-playbook -K playbooks/v1-host.yml --check --diff -e "@$LAB_VARS"
ansible-playbook -K playbooks/v1-host.yml -e "@$LAB_VARS"
ansible-playbook -K playbooks/v1-host.yml -e "@$LAB_VARS"
```

These commands are for the two laptops in the table above. On another computer,
the guide says where to stop.

The first playbook stops if it does not recognise the graphics card. The next one
shows what would change. The last run must end with `changed=0`, `failed=0` and
`unreachable=0`.

The virtual machines that Custosphera creates are called Machines. A new computer has
none, and no image to make one from. To get your first:

1. [Check the five networks](evidence/SETUP.md#3-check-the-trust-domains) before you
   run anything you do not trust.
2. [Prepare an image](evidence/SETUP.md#4-prepare-and-seal-images). Arch Linux is the
   example, and it is downloaded for you.
3. [Create your SSH key](evidence/SETUP.md#5-exercise-explicit-vm-lifecycle).
4. [Create a server](docs/first-machine.md#a-server-machine) from that image. The
   workstation at the top of that page needs an image that is not published.

If you installed from the terminal, add `-e "@$LAB_VARS"` to every playbook on those
pages. If you used the graphical installer, leave it out where you see it.

Fan, battery and keyboard light controls for the Acer Nitro 5 are optional and
never installed by these commands, because they can replace a kernel driver. The
[`nitro_sense` guide](docs/nitro-sense.md) explains them.

### Fast path after the first boot

To update a computer that is already set up, use the commands for the way you
installed it. They are not the same: the wrong ones can set up another account.

#### Installed with the graphical installer

The project is in `~/Custosphera`, without a link to GitHub. Add it once, with
`git remote add origin https://github.com/Doppiari/Custosphera.git`. Then, in that
folder, run `git pull --ff-only origin main` and:

```bash
cd ~/Custosphera
ansible-playbook -K playbooks/preflight.yml
ansible-playbook -K playbooks/v1-host.yml --check --diff
ansible-playbook -K playbooks/v1-host.yml
ansible-playbook -K playbooks/v1-host.yml   # must end with changed=0
```

#### Installed from the terminal

Pull the latest `main` in `~/hyperlab-ansible`. The settings file holds your
account's name. Without it, these commands use the name that comes with the project.

```bash
cd ~/hyperlab-ansible
export LAB_VARS="$HOME/.config/hyperlab/host.yml"
ansible-playbook -K playbooks/preflight.yml -e "@$LAB_VARS"
ansible-playbook -K playbooks/v1-host.yml --check --diff -e "@$LAB_VARS"
ansible-playbook -K playbooks/v1-host.yml -e "@$LAB_VARS"
ansible-playbook -K playbooks/v1-host.yml -e "@$LAB_VARS"   # must end with changed=0
```

## Find your way around

| Path | Contents |
| --- | --- |
| [`bootstrap/`](bootstrap/README.md) | Installer for the encrypted Arch Linux system |
| `playbooks/`, `roles/` | Set up the host and manage Machines ([playbook map](docs/playbooks.md)) |
| `group_vars/all/` | Settings shared by every computer. [`bricks.yml`](group_vars/all/bricks.yml) lists the parts and their dependencies, [explained here](docs/brick-catalog.md) |
| `images/`, `templates/`, `vm-specs/` | Images, and the Machines made from them |
| `tools/` | Desktop helpers and the `hyperlabctl` command |
| [`evidence/`](evidence/README.md) | Setup guide, troubleshooting and hardware results |
| [`docs/`](docs/README.md) | Guides, design and decisions |
| [`problems/`](problems/README.md) | Faults found so far, with their cause and fix |

Some commands and folders still use earlier internal names, such as
`hyperlabctl` and `/etc/privatestack`. Installed systems depend on them.

## Help and contributions

- Something does not work: start with [troubleshooting](evidence/TROUBLESHOOTING.md).
- You found a security problem: [report it privately](SECURITY.md).
- You want to change something: read [CONTRIBUTING.md](CONTRIBUTING.md).

## Licence

Doppiari's original work is [GPL-3.0-or-later](LICENSING.md). Other material is
listed under [third-party licences](docs/third-party-licences.md), and the
[names and logos](TRADEMARKS.md) have their own policy. Custosphera is written
and maintained by [importriri](https://github.com/importriri).
