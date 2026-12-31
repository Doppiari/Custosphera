# The first Machine from a Template

This is the whole chain on Nitro, once, by hand:

```text
sealed Golden Image  arch-dev-20261003   images/arch-dev-20261003.yml
  -> Template        workstation-dev     templates/workstation-dev.yml
  -> Machine         dev-01              ~/.local/state/hyperlab/machines/dev-01.yml
  -> VM spec         dev-01              vm-specs/.generated/dev-01.yml (derived, not in Git)
  -> domain          dev-01              libvirt, created by vm-create.yml
```

The shell's Create view runs the same steps: **Machines → New Machine**
records and projects the Machine, then one operation window runs every
command of steps 2 and 3 below (for a server, the `ansible-playbook`
commands of "A server Machine"), in the same order with the same arguments, asking for
your password for each `-K` playbook and, for a workstation, for the
Machine account's password
([ADR 0017](adr/0017-shell-machine-creation.md)). The `ansible -m ping`
check of the server section is yours to run. Before the first step, the
operation refuses a Machine whose generated spec is not exactly the
projection of its record (edited by hand, even only from `2048` to
`2048.0`, a link, unreadable or missing) and a plan with any playbook that
is not the reviewed one, present as a regular file in `playbooks/`; the
profile it accepts is the one the Machine record's Template maps to. It
then runs nothing and asks for nothing.
If a step fails, the operation stops there and ends `failed` with that
step's exit status. The Machine record and its spec stay: a failed
provisioning is not a refused creation. The run leaves a receipt, so the
Machine reads "Provisioning incomplete" until the steps are finished
([When provisioning stops](#when-provisioning-stops)). By hand the steps are
these commands. The Templates that cannot be used yet are listed there too,
under **Not available yet**, each with what it waits for.

## Before

- No other Machine with the GPU is running: there is one GPU and one
  Looking Glass device. Several Machines may name the GPU; only one may run
  with it ([ADR 0016](adr/0016-gpu-shared-definition-running-lease.md)).
- In this host boot the GPU has not yet gone to a `dirty` or `lab` Machine;
  the ladder never lets it climb back to `dev`.
- The SSH key of this host's Machines, `~/.ssh/hyperlab_ed25519` with its
  public half `~/.ssh/hyperlab_ed25519.pub`. The host made it when it was set
  up, unless one was already there
  ([how to check it](../evidence/SETUP.md#5-exercise-explicit-vm-lifecycle)).
  cloud-init gives the public half to the account `sid` of the new Machine.

## 1. The Machine

```bash
hyperlabctl machine templates
hyperlabctl machine create workstation-dev dev-01 \
  --display-name "Dev 01" --looking-glass-mode linux-experimental
hyperlabctl machine project dev-01
```

Resources come from the Template's profiles (`balanced` by default). To
choose them yourself:

```bash
hyperlabctl machine create workstation-dev dev-02 \
  --looking-glass-mode linux-experimental \
  --resource-profile custom --memory-mb 24576 --vcpus 6 --disk-gib 200
```

The disk must be at least as large as the image (100 GiB here). At creation
and each managed start, automatic memory leaves room for QEMU and aims to
keep 3 GiB available on either laptop. The size found at creation is
saved. If the saved size no longer fits at a later start, the Machine
starts with a smaller whole number of GiB and the run says both sizes and
what decided. It keeps the smaller size at later starts, even on an idle
host: to size it again, shut it down and run `playbooks/vm-reconfigure.yml`
on its spec with `-e guest_confirm_reconfigure=dev-01`. An explicit size
stays fixed. Only a Machine whose state receipt records `auto` is made
smaller: one created with a fixed size, or before the receipt recorded
the request, keeps the recorded size, starts while that size fits and is
refused when it does not, and the same confirmed reconfiguration records
what it asks for. A refusal says which limit decided: when it is
the memory available now, check the available column of `free -m`, close
programs on the host and retry; when it is what other virtual machines
already hold, stop one; when only registered services reserve it, review
those registrations or choose a smaller size.

`create` only records intent outside Git: Template version, image id and
digest, network, GPU class, resources. `project` writes the derived VM spec,
pinned to the same digest; it refuses if the image was sealed again since.

## 2. The domain

```bash
ansible-playbook -K playbooks/vm-create.yml \
  -e guest_spec=vm-specs/.generated/dev-01.yml \
  -e guest_start_after_create=true \
  -e "{\"guest_cloud_init_ssh_public_keys\":[\"$(command cat ~/.ssh/hyperlab_ed25519.pub)\"]}"
```

A permanent Machine gets an independent copy of the sealed base, so later
changes to the store never reach it and the base is never written. On first boot cloud-init names the Machine `dev-01`, creates `sid`
with the key, sets the host's time zone, and the guest generates a new
machine-id and SSH host keys.

## 3. The rice

cloud-init creates `sid` with a locked password: only the SSH key works. A
workstation needs a password for the lock screen and the console, so the
first pass takes it as a SHA-512 hash from a file that lives only in memory
and is deleted after the run:

```bash
ansible-playbook -i inventory.ini playbooks/vm-guest-inventory.yml \
  -e guest_spec=vm-specs/.generated/dev-01.yml
umask 077
H=$(openssl passwd -6) && printf "workstation_access_password_hash: '%s'\n" "$H" \
  > /run/user/$UID/dev-01-access.yml; unset H
ansible-playbook -i inventory.ini -i /run/user/$UID/dev-01.ini \
  playbooks/guest-arch-dev-vfio.yml -e @/run/user/$UID/dev-01-access.yml
rm -v /run/user/$UID/dev-01-access.yml
ansible-playbook -i inventory.ini -i /run/user/$UID/dev-01.ini \
  playbooks/guest-arch-dev-vfio.yml
ansible-playbook -i inventory.ini -i /run/user/$UID/dev-01.ini \
  playbooks/guest-close-access.yml
hyperlabctl machine verify-provisioning dev-01
```

`openssl passwd -6` asks twice without echo and prints only the hash.

During the first pass of a graphical Machine with its own GPU the screen can
go black twice, and it is right so: the profile restarts the Machine. The
first restart brings it into the Zen kernel, when the image still runs the
stock one or the update brought a newer Zen. The second gives the card to the
NVIDIA driver, when nouveau held it. A sealed image that already has both
needs neither. The pass goes on by itself. It gives a Machine up to five
minutes to come back and as many again to answer, so a restart that goes wrong
can hold it for ten minutes before it stops. If the card does not come back with its driver, the pass stops and
says so: shut the Machine down, start it, and apply the profile again.

What decides is cloud-init's sudo rule, which `guest-close-access.yml` below
removes. A Machine whose creation has ended, its access closed, is never
restarted: the profile stops with `Restart dev-01, then apply the profile
again.` A Machine set up by hand and never closed, or whose creation stopped
before that step, still counts as being created, even while you work in it.
Before you apply a profile to one, run `guest-close-access.yml` or save your
work. For a Machine without a receipt, `hyperlabctl machine verify-existing
dev-01` shows whether its access is still open
([When provisioning stops](#when-provisioning-stops)).

The generated inventory also carries the Machine's chosen network for the
guest Guardian wallpaper. The profile stages it before login configuration.
Saved personal choices survive profile reconciliation. The launcher offers
**Choose wallpaper** and **Restore Guardian Wallpaper**.

The last step closes the provisioning access. The QEMU Guest Agent then
answers only the calls HyperLab uses (no `guest-exec`), and, since the
account now has a password, cloud-init's passwordless sudo rule is removed:
later profile passes need `-K` and the Machine account's password. The step
proves from the host that `guest-exec` is refused and that the host key read
through the agent is still the pinned one.

`python tests/guest_access_close_contract.py` software-verifies the actual
Ansible `failed_when` conditions against independent result fixtures, and
checks that weakened conditions in temporary YAML copies fail those controls.
Successful execution, an unavailable agent, a timeout, unrelated errors and
`disabled` only in stdout must all fail the closure proof; only a nonzero
result with `disabled` in stderr passes it. The sudo and pinned-key controls
include both success and refusal, and malformed key results require explicit
Ansible rejection. These tests run no guest command. The real step still
needs an answering agent, the specifically disabled response and a re-read
host key matching the pin; fixture results are no observation of a Machine.

The inventory step also reads the new Machine's SSH host key through QEMU
Guest Agent and pins it in `~/.ssh/hyperlab_known_hosts` for its address, so
the strict SSH check never trusts a key shown on the network. Only the
inventory step writes that file. Your own `~/.ssh/known_hosts` is neither
used nor changed: when it has entries for the address, the step says so and
prints the `ssh-keygen -R` command that removes them.

The last command proves what the steps before it should have left, over
the pinned SSH channel. `sudo -n true` in the guest must be refused with "a
password is required": if it runs, passwordless sudo is still open and the
step fails. For a VFIO Machine with `--looking-glass-mode
linux-experimental` it then runs `hyperlabctl looking-glass restart-capture
dev-01` and reads `hyperlabctl looking-glass health dev-01` every three
seconds, for at most five minutes, until the sender has started a capture
(stream `starting` or `streaming`). A sender stopped at the screen-cast
portal's source selection never gets there
([the problem](../problems/wizard-provisioning-interrupted.md)), and neither
does one without a client: open Looking Glass for the Machine while the step
waits (`hyperlabctl open looking-glass dev-01`, logging in when the console
asks). Until this step passes, the Machine is not provisioned.

The dev profile playbook is the one that built `arch-dev-vfio`. Every
package is already in the image, so the first pass mostly configures the new
account; the second must report `changed=0` and restarts nothing.

## When provisioning stops

Every run of the operation, or of `privatestack-machine-provision NAME` by
hand in the checkout, writes below `~/.local/state/hyperlab/provisioning/`
(or `$XDG_STATE_HOME/hyperlab/provisioning/`):

- `NAME.json`, the receipt: when the run started, each step's result
  (`pending`, `running`, `ok`, `failed`, `interrupted`) and exit status, and
  how the run ended: `finished`, `failed` or `interrupted`. It is replaced
  atomically after every step and bound to the SHA-256 of the Machine
  record.
- `NAME.log`, everything the steps printed, the previous run's kept as
  `NAME.log.1`. Prompts and passwords never reach it.
- `NAME.lock`, held for the whole run: a second run of the same Machine is
  refused, and a run killed without a word is told apart from a live one.
  The lock is the file at that path: a run that waited for it while
  `hyperlabctl machine forget` removed it is refused, with nothing started.

Only a run whose every step ended with 0 writes `finished`. `hyperlabctl
machine show NAME`, `hyperlabctl machine inventory` and the Machines view
read the receipt:

| Receipt | Reads |
| --- | --- |
| `finished`, for this record and its Template's steps | `Provisioned` |
| `verified` with the earlier steps asserted, for this record and all its verification checks | `Setup checked · done by hand` (card and Details); `hyperlabctl` writes `Verified · set up by hand` |
| `verified`, for this record and all its verification checks | `Provisioning verified YYYY-MM-DD` (Details; nothing on the card) |
| `verification-failed` at check N | `Provisioning incomplete: step N of M (label)` |
| `failed` at step N | `Provisioning incomplete: step N of M (label)` |
| `interrupted` (Ctrl-C, a stopped operation, a closed terminal) | the same, at the step that was cut short |
| `running`, while its lock is held | `Provisioning: step N of M (label)` on the card, in the neutral colour of work in progress; Details add `running now` and **Open operation window**, with no resume command. A run started in a terminal has no such window: the row is disabled and says so. `hyperlabctl` writes `Provisioning incomplete: step N of M (label), running now` |
| `running` with no lock held (killed, power lost) | the same as `interrupted`, and resumed like it |
| missing | `Setup not checked` (card and Details); `hyperlabctl` writes `Not verified yet` |
| `finished`, `verified` or `verification-failed`, but libvirt lists no domain | `Not created: its domain is gone` (Details and `machine inventory`) |
| missing, and libvirt lists no domain | `Not created` |
| unreadable, linked, of another record or other steps | `Setup unknown` (card and Details); `hyperlabctl` writes `Provisioning unknown` |

`machine show` reads the registry and the receipt, never libvirt, so it
cannot tell that a domain is gone.

The card shows one status line and never a command: `Setup not checked`,
`Setup unknown`, `Provisioning: step N of M (label)` while a run goes
on, `Provisioning incomplete: step N of M (label)` when it stopped,
`Setup checked · done by hand`, `Not created`, or nothing for a finished or
verified Machine. The shell never calls a setup "not verified": there those
words mean a window whose owner is unknown. The command that goes on lives
in the pane's Details and in `machine show`. A stopped run is resumed in the
checkout, which Details writes as `<checkout>` rather than printing its
path:

```bash
cd <checkout> && privatestack-machine-provision dev-01 --from 6
```

From step 2 on the steps reach the guest, and none of them starts a domain
that is shut off. Start the Machine first; Details then read `Start NAME,
then resume:` above the command.

The terminal prints the bare retry command for use inside the checkout.
`--from N` continues only a failed or interrupted receipt of the same
steps, at or before its first step that did not end with 0, and runs every
step from N on.

For a running Machine that predates receipts, or one finished by hand,
select **Verify** in its pane or run the same check by hand:

```bash
hyperlabctl machine verify-existing dev-01 --asserted-earlier-steps
```

Start and Looking Glass stay available on a Machine whose setup is neither
finished nor verified; their rows only say so: `setup not checked` when
there is no receipt, `setup not complete` when a run stopped half way or a
check failed, `setup unknown` when the evidence cannot be read.

It runs only the read-only checks a provisioning run ends with, in this
order, and stops at the first that fails. The labels are the ones
`hyperlabctl` writes; the pane and the card call the first one `Machine
matches its definition`:

| Check | Passes when |
| --- | --- |
| Domain matches spec | the generated spec is exactly the record's projection and strict XML comparison in `vm-validate.yml` accepts the domain (the operation window asks for the become password) |
| Publish strict inventory | `vm-guest-inventory.yml` publishes the host-side inventory again |
| SSH with the pinned key | SSH answers at the published address and account using the managed identity and `~/.ssh/hyperlab_known_hosts` |
| Guest execution disabled | `guest-info` enables exactly the RPCs in `guest_access_close_agent_rpcs` and lists `guest-exec` once as disabled. Only then does the verifier ask the agent to confirm that refusal |
| Passwordless sudo closed | workstation only: `sudo -n true` asks for a password |
| Server account sudo policy | `passwd -S` confirms a locked or passwordless account, or confirms a usable password and `sudo -n true` asks for it. An unreadable status fails the check |
| Looking Glass capture | VFIO with Linux Looking Glass only: the sender reports Capture Start or resumed frames; open the client and log in first, the check reads its health and never restarts it |

A server has five checks, ending with its account sudo policy. Verification never runs a
step that changes the guest and never writes `finished`: all checks green write a `verified` receipt.
With `--asserted-earlier-steps` (the pane's Verify) that receipt also
records the earlier provisioning steps as `operator-asserted`, set up by
hand, and the card reads `Setup checked · done by hand`; without it the pane
reads `Provisioning verified YYYY-MM-DD`. A red check writes
`verification-failed` at that check and records no assertion, and the card
reads `Provisioning incomplete: step N of M (label)`. After correcting it,
repeat **Verify**. Only a missing receipt or an earlier failed verification can
be replaced this way; a run's own receipt keeps its evidence and its
`--from`.

### Recovering from a failed verification

Read the first failed label and reason with `hyperlabctl machine show dev-01`.
Run the correction from the checkout, substituting the affected Machine's name.

| Failed check | What to do before verifying again |
| --- | --- |
| Domain matches spec | If the become prompt failed, retry with the host password. Otherwise inspect the validation output. For a missing generated spec, run `hyperlabctl machine project dev-01`. Resolve a conflicting spec or domain difference before retrying. |
| Publish strict inventory | Check that the Machine is running and the agent can report its address and host key. Resolve the reported inventory or pin conflict, then republish with `hyperlabctl vm inventory vm-specs/.generated/dev-01.yml`. |
| SSH with the pinned key | Check the Machine's address and host key against its console. Correct the reachability, login key or inventory problem and confirm `hyperlabctl open ssh dev-01` connects with strict checking. |
| Guest execution disabled | Apply the close-access playbook below to install the reviewed agent configuration. |
| Passwordless sudo closed | Confirm the workstation account has a usable password, then apply the same close-access playbook to remove its provisioning sudo rule. |
| Server account sudo policy | Check `LC_ALL=C passwd -S` over pinned SSH as the Machine account. For a usable password and open sudo, run the same close-access playbook. Resolve an unreadable account status before retrying. |
| Looking Glass capture | Open the Looking Glass client, sign in to the graphical session and complete source selection. Check the sender with `hyperlabctl looking-glass health dev-01`. |

When the check found the access open (the agent lists `guest-exec` as
enabled, or sudo runs without a password for an account that has one), the
result says so in one sentence and offers **Close access** as the next
action, behind its own confirmation. It runs the provisioner's own
close-access step and records nothing; verify again afterwards:

```bash
hyperlabctl machine close-access srv-tz-01
hyperlabctl machine verify-existing srv-tz-01 --asserted-earlier-steps
```

`close-access` refuses unless the last verification of this record found the
access open. For any other agent or sudo failure, apply the playbook by hand
with the Machine's published inventory:

```bash
ansible-playbook -i inventory.ini -i "$XDG_RUNTIME_DIR/srv-tz-01.ini" playbooks/guest-close-access.yml
```

On the workstation use `$XDG_RUNTIME_DIR/dev-01.ini` and verify `dev-01`.
If guest sudo already requires a password, add `-K` to the playbook command
and enter the Machine account's password; **Close access** runs without
`-K`, like the provisioner's step, and its failure points here. Applying close-access changes the guest.
The pane's **Verify** action only checks the result.

## A server Machine

`server-arch` gives a headless Arch Machine reached over SSH only, from the
sealed upstream Arch image. There is no rice to apply:

```bash
hyperlabctl machine create server-arch srv-01 \
  --resource-profile custom --memory-mb 2048 --vcpus 2 --disk-gib 16
hyperlabctl machine project srv-01
ansible-playbook -K playbooks/vm-create.yml \
  -e guest_spec=vm-specs/.generated/srv-01.yml \
  -e guest_start_after_create=true \
  -e "{\"guest_cloud_init_ssh_public_keys\":[\"$(command cat ~/.ssh/hyperlab_ed25519.pub)\"]}"
ansible-playbook -i inventory.ini playbooks/vm-guest-inventory.yml \
  -e guest_spec=vm-specs/.generated/srv-01.yml
ansible srv-01 -i inventory.ini -i /run/user/$UID/srv-01.ini -m ping
ansible-playbook -i inventory.ini -i /run/user/$UID/srv-01.ini \
  playbooks/guest-close-access.yml
```

A server account has no password, so the last step restricts the guest
agent and keeps its passwordless sudo: removing it would leave the Machine
without administration.

The inventory step pins the new host key. `hyperlabctl open ssh srv-01` opens
a terminal on the Machine with that pin and strict checking. The same by hand,
with the account and the address from `/run/user/$UID/srv-01.ini`:

```bash
ssh -o UserKnownHostsFile=~/.ssh/hyperlab_known_hosts \
  -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes \
  -i ~/.ssh/hyperlab_ed25519 ACCOUNT@ADDRESS
```

A plain `ssh` does not know the pin: it asks you to accept a key shown on the
network, and keeps it in your own `~/.ssh/known_hosts`.

## Restarting a disposable server

`--lifecycle disposable` makes a server Machine that forgets everything it
wrote whenever it stops ([ADR 0018](adr/0018-disposable-discards-on-stop.md)).
Every start is a first boot with new SSH host keys. Its seed restores the
same agent allowlist as `guest-close-access.yml` and restarts the agent on
it. The shared start path waits for cloud-init to finish without errors,
then requires the agent to enable exactly that allowlist and to list and
refuse `guest-exec` as disabled. An unreachable agent, any other enabled or
missing call, or a different RPC error fails readiness, and the start then
force-stops that boot before it fails; the message says whether the stop
worked.

After a new disposable boot, managed Start and Power Cycle automatically run
the inventory step as the Machine owner without become, refreshing both the
strict SSH pin and the runtime inventory. Run them as that owner; `-K`
applies to the host lifecycle play only:

```bash
ansible-playbook -K playbooks/vm-start.yml \
  -e guest_spec=vm-specs/.generated/srv-01.yml
ansible-playbook -K playbooks/vm-power-cycle.yml \
  -e guest_spec=vm-specs/.generated/srv-01.yml \
  -e guest_confirm_power_cycle=srv-01
```

A failed discovery or pin update fails the operation. Until the new boot's
key is pinned, the Machine's publication lock
`/run/user/$UID/srv-01.inventory.lock` exists. Another Start or Power Cycle
of it, or a separate inventory step, then refuses before it does anything.
Retry when the first one ends. If a killed run left the lock behind, check
that no run is active, then remove it with `rmdir`.

All Machines of the same owner also share
`/run/user/$UID/known-hosts.lock` while the publisher checks and updates
`~/.ssh/hyperlab_known_hosts`. A concurrent publisher refuses without changing pins
or publishing inventory, and releases only its own Machine lock. After the
other publication ends, retry the inventory step for the refused Machine:

```bash
ansible-playbook -i inventory.ini playbooks/vm-guest-inventory.yml \
  -e guest_spec=vm-specs/.generated/srv-01.yml
```

The boot may already be running, so this retry needs no new boot. An
interrupted run's shared lock also needs inspection before `rmdir`. Duplicate
entries for the selected address, including hashed entries, refuse before
any pin update or inventory publication. Inspect and resolve the duplicates
before retrying; the publisher never guesses which old entry to keep.
A sole match must also be an unmarked Ed25519 pin. Other key types and entries
marked `@cert-authority` or `@revoked`, including hashed entries, refuse with
the database and inventory unchanged. Inspect and resolve the incompatible
entry before retrying the same inventory step; the new pin comes from the
agent channel.

An already-running Start and check mode do not repin or run the boot action.
Creation still uses the explicit inventory step above before further
provisioning, and so does a reset that starts the Machine again: it proves the
agent closed but does not repin. A passwordless disposable server keeps
passwordless sudo after every boot,
just as a passwordless permanent server does.

**Migration:** an existing seed does not gain new contents from a host code
update. Recreate a throwaway acceptance Machine through the normal Template
flow with `--lifecycle disposable`. Do not treat the first provisioning of
an old Machine as proof of later starts. An old seed whose agent stays open
fails managed start, which stops it. A real
Fedora acceptance must prove strict SSH with each refreshed pin, disabled
exec, marker loss and transient-overlay cleanup after both normal shutdown
and forced stop. Those physical checks remain open.

### What a stop leaves behind

When `vm-shutdown.yml` or `vm-stop.yml` leaves a disposable Machine shut off,
the host looks for the temporary file that held what the Machine wrote,
`disposable/srv-01.qcow2.TRANSIENT-srv-01` in the store, for up to ten
seconds. libvirt deletes it when the Machine stops, and the operation then
says:

```text
Everything written in srv-01 since its start is gone.
```

If the file is still there, the operation fails and names it. So does the next
Start or Power Cycle, before it starts anything: a Machine that powered itself
off had nobody on the host watching, and its next start is the first look.
Nothing removes the file for you, because a file a QEMU process still uses is
worse removed than left. Check that no such process is left, remove the file
as root by the path the message gives, and repeat the operation:

```bash
pgrep -af 'guest=srv-01,'    # prints nothing when no QEMU of srv-01 is left
sudo rm /var/lib/libvirt/images/hyperlab/disposable/srv-01.qcow2.TRANSIENT-srv-01
```

What is gone, and what is not:

| | After a stop |
| --- | --- |
| Everything written to the disk | gone |
| What the firmware stored (UEFI variables) | replaced by a new copy at the next start; until then the old file is still in the store, and no boot reads it |
| The Machine itself: its definition, its seed, its sealed image | kept, and a boot cannot write any of them |
| libvirt's log of the Machine | kept: when it started and stopped, nothing of what it wrote |
| The TPM state of a Machine whose image requires a TPM | kept until a reset |

A deleted file is not overwritten: the encrypted disk of the host is what
protects the blocks it used. A permanent Machine keeps its disk and its
firmware variables, and gets neither the look nor the sentence. This passes
the automated tests against a stand-in for libvirt; it has not been tried on
a real Machine yet.

## Machines for your accounts

Your own accounts do not belong in `dev-01`, where code from everywhere runs.
Make two Machines for them from the Template `workstation-personal`, both on
the `clean` network:

- one for money and identity: the bank, SPID (the Italian digital identity),
  public administration, the main mailbox and the password manager;
- one for everything else that is yours: social networks, GitHub, YouTube,
  purchases.

Games with store accounts belong in a third place, the Template
`gaming-clean`: see [A Machine for games](#a-machine-for-games).

The first Machine never takes the GPU. It must open whatever had the GPU
earlier in this boot, and a `clean` Machine that needs the GPU cannot start
once a `dev`, `dirty` or `lab` Machine has used it: the ladder only goes down
([Before](#before)). Its guest carries no NVIDIA driver and no Looking Glass,
so there is also less in it to trust. The second runs without the GPU too,
today. It may get one after the GPU lease ([ADR 0019](adr/0019-gpu-lease.md)),
which starts with another Template; that is a separate, later decision.

In the shell: **Machines → New Machine**, Personal Workstation, network
**Trusted** (`clean`), Balanced (a 20 GiB disk and 4 vCPUs). By hand:

```bash
hyperlabctl machine create workstation-personal conti --display-name "Conti"
hyperlabctl machine project conti
```

Then follow [2. The domain](#2-the-domain) and [3. The rice](#3-the-rice) with
`conti` in place of `dev-01` and `playbooks/guest-arch-personal.yml` in place
of `playbooks/guest-arch-dev-vfio.yml`. From "Before" you need only the SSH
key; the notes about the GPU do not apply. Do the same again, with another
name, for the second Machine.

Custom resources accept a disk as small as the image, 2 GiB, which cannot hold
the desktop: give it at least the 20 GiB of Balanced.

The first profile pass updates the whole system and downloads the desktop,
Firefox and KeePassXC. It needs a working internet connection and takes longer
than for `dev-01`, whose image already holds everything.

Open it with `hyperlabctl open console conti`. The shared clipboard and shared
folders are off, as for every Machine: what you copy inside it stays inside it.

## A Machine for games

Choose Gaming (clean) for the games you buy in an official store, and
[Gaming (dirty)](#mods-and-other-launchers) for mods and every other launcher.

The Template `gaming-clean` makes a Machine for the official stores, on the
`clean` network, with the graphics card. Steam and Heroic, which opens Epic
and GOG, are installed for you. It can be created, and the automated tests
cover its creation, but nobody has played on one yet.

Before you create it:

- Keep 100 GB free on the host's disk. The Machine's disk is 100 GiB: it
  starts small and grows as you install games, and nothing checks beforehand
  that the host has the room.
- On a computer with 16 GB of memory, shut the other Machines down first. The
  Machine takes what the host can spare when it is created, and
  [keeps that size or a smaller one](#1-the-machine) at later starts.
- Only one Machine at a time has the graphics card. If a `dev`, `dirty` or
  `lab` Machine has used it since the computer started, this one is refused
  until you restart the computer ([Before](#before)).

In the shell: **Machines → New Machine**, Gaming (clean), network
**Trusted** (`clean`), Balanced (a 100 GiB disk and 4 vCPUs) or Performance
(the same disk and 6 vCPUs). With Custom the disk starts at 100 GiB, and the Nitro accepts only 4
or 6 vCPUs for a Machine with the graphics card. By hand:

```bash
hyperlabctl machine create gaming-clean games --display-name "Games" \
  --looking-glass-mode linux-experimental
hyperlabctl machine project games
```

Then follow [2. The domain](#2-the-domain) and [3. The rice](#3-the-rice) with
`games` in place of `dev-01` and `playbooks/guest-arch-gaming-clean.yml` in
place of `playbooks/guest-arch-dev-vfio.yml`. The first profile pass updates
the whole system and downloads the desktop, the driver, Steam and Heroic, so
it takes longer than for `dev-01`, and the screen can go black twice, as
described there.

Open it with `hyperlabctl open looking-glass games` and sign in to Steam
yourself, inside the Machine. Custosphera never asks for that account and
never stores it.

Games made for Windows run through Proton, which is part of Steam. Recent
versions of Steam use it without being asked. In an older one, switch it on
in Steam under **Settings → Compatibility**. To choose a Proton version for
one game, right-click it in the library and open **Properties →
Compatibility**.

Modded games and other launchers do not belong here: they have a Machine of
their own.

### Mods and other launchers

The Template `gaming-dirty` makes a Machine for modded games and third-party
launchers, on the `dirty` network, with the graphics card. Lutris, Wine and
winetricks are installed for you. It can be created, and the automated tests
cover its creation, but nobody has played on one yet.

Never sign in here with an account that owns purchases: a mod runs with your
rights in this Machine and can read what you sign in to. Lutris offers to log
in to game stores, under **Sources** in its sidebar: leave that alone.

What to check before you create it is the same as above, but for the graphics
card the order is one way:

- After this Machine has used it, `clean` and `dev` Machines that need the
  card are refused until you restart the computer. Play on Gaming (clean)
  first, or restart in between.
- This Machine is refused only if a `lab` Machine has used the card since the
  computer started.

In the shell: **Machines → New Machine**, Gaming (dirty), network
**Risky** (`dirty`), with
the same sizes as Gaming (clean). By hand:

```bash
hyperlabctl machine create gaming-dirty mods --display-name "Mods" \
  --looking-glass-mode linux-experimental
hyperlabctl machine project mods
```

Then follow [2. The domain](#2-the-domain) and [3. The rice](#3-the-rice) with
`mods` in place of `dev-01` and `playbooks/guest-arch-gaming-dirty.yml` in
place of `playbooks/guest-arch-dev-vfio.yml`. The first profile pass takes as
long as the one of Gaming (clean), for the same reasons. Open the Machine with
`hyperlabctl open looking-glass mods`.

## 4. Looking at it

```bash
hyperlabctl open looking-glass dev-01
```

Expected: the dev wallpaper and theme, the Workspace Shell, `ALT+1`…`ALT+9`
moving between Desks, `ALT+H` showing the key sheet.

## Deleting a Machine

One command, run in the checkout, deletes a Machine that is shut off.
Nothing in the shell deletes a Machine yet.

```bash
privatestack-machine-delete dev-01
```

It takes the Machine's name and nothing else, and it cannot be undone: the
Machine's disk goes with its domain. A Machine that still runs is shut
down first:

```bash
ansible-playbook -K playbooks/vm-shutdown.yml \
  -e guest_spec=vm-specs/.generated/dev-01.yml
```

The command does two things, in this order, and prints each command before
it runs it:

1. It destroys the domain, with its disk and identity state. This is the
   step that needs root: it asks for the host password (`BECOME password:`)
   in the terminal, once. It runs the reviewed destroy command, the same
   as by hand

   ```bash
   ansible-playbook -K playbooks/vm-destroy.yml \
     -e guest_spec=vm-specs/.generated/dev-01.yml \
     -e guest_confirm_destroy=dev-01
   ```

   and the playbook's own output follows.

2. It removes what still names the Machine for your user, with

   ```bash
   hyperlabctl machine forget dev-01 --confirm dev-01
   ```

   and prints one line for everything that was removed or moved, `removed
   PATH` or `moved PATH to PATH`, in the order given below. It ends with
   `dev-01 is deleted.` and exit status 0.

Before it runs or asks anything, it reads `hyperlabctl machine inventory`
and refuses, in one sentence and with exit status 2, a Machine it cannot
delete this way:

| The command refuses when | What to do |
| --- | --- |
| the Machine is running, paused or in any state other than `shut off` | shut it down first |
| the Machine has a record and no domain (`not-created`) | a Machine that was never made has nothing to destroy, and `hyperlabctl machine forget` removes its record, with the refusals listed below. After a destroy that failed or was stopped it is another matter: see the first failure below before anything is forgotten |
| the domain does not match the Machine's record (`configuration-drift`) | no command deletes such a Machine yet |
| a provisioning of the Machine is running | wait for it to end, or stop it |
| the creation of the Machine stopped in step 1 (its receipt reads `failed` or `interrupted` there) | `forget` keeps the record of such a Machine, as its table below says, so the disk is not destroyed first. No command discards such a Machine yet |
| the Machine's provisioning cannot be judged: its receipt or its lock cannot be read, the receipt is not the one of this record (`stale`), or its Template has no reviewed provisioning | the sentence gives what `hyperlabctl` read. `forget` looks at the same receipt once the disk is gone and may keep the record, so nothing is destroyed on a guess |
| no Machine of that name is in the inventory | check the name with `hyperlabctl machine list` |
| the inventory cannot be read, or its answer writes a key twice | the sentence says why; nothing is deleted on a guess |
| `vm-specs/.generated/dev-01.yml` or `playbooks/vm-destroy.yml` is missing, or is not a regular file | the destroy command needs both |
| `/etc/hyperlabctl/checkout` is a link, is not a regular file, or holds anything but the checkout's path in one line | the command takes the checkout from that file alone |
| it is run outside the checkout, or with anything but one Machine name | `cd` to the checkout |

A Machine whose provisioning stopped after step 1, was verified, failed a
verification or has no receipt at all is deleted like one that finished.

When a step fails, the command says what is left and how to finish:

- **The playbook does not end with 0.** `forget` is not run, and the command
  ends with the playbook's exit status. It prints `dev-01 was not deleted.
  Nothing else was removed: its record, spec, runtime inventory and receipt
  stay.` and the two commands above: run the first again once the cause is
  dealt with, and the second only after the first has ended with 0. The
  playbook removes the domain before the disk and the identity state. If
  `hyperlabctl machine inventory` then shows the Machine as `not-created`,
  the playbook stopped after it removed the domain: part of the disk or
  identity state may be left, the destroy command no longer finds a domain
  to work on, and the record and the spec are what that part is found by.
  See what the playbook reported before anything else is removed, and do
  not run `forget` to tidy up.
- **`forget` fails after the domain is gone.** The command prints `The
  domain of dev-01 is gone. These stay: its record, spec, runtime inventory,
  receipt and provisioning logs, except what the message below says was
  removed or moved.`, then what `forget` itself said, and ends with a status
  other than 0. While `hyperlabctl machine list` still shows the Machine,
  the `forget` command it prints finishes the job. Once the record is gone
  that command finds no Machine, and what `forget` named as kept is moved
  or removed by hand, as described at the end of this section.
- **Ctrl-C, or a closed terminal, during the first step.** The playbook is
  ended, `forget` is not run, and the command prints the same two commands
  with the same warning and ends with 128 plus the signal's number (130 for
  Ctrl-C). The playbook may have stopped half way. If it had just ended
  with 0, the command says that the domain is gone and prints the `forget`
  command instead. Once the second step has started, Ctrl-C and a closed
  terminal no longer stop it. Only its own limit of 120 seconds does:
  `forget` is then stopped, may have removed part of what it removes, and
  is reported like a `forget` that failed.

The program is installed by the host apply, as
`/usr/local/bin/privatestack-machine-delete`.

`forget` removes four files, keeps the two provisioning logs and removes
the Machine's lock, in this order. It prints `removed PATH` or `moved PATH
to PATH` for each (with `--json`, `{"machine": NAME, "done": [...]}`, where
a removal is `{"removed": PATH}` and a kept log `{"moved": PATH, "to":
PATH}`):

1. the runtime inventory, `$XDG_RUNTIME_DIR/dev-01.ini`
   (`/run/user/$UID/dev-01.ini`), removed;
2. the generated spec, `vm-specs/.generated/dev-01.yml`, removed;
3. the Machine record, `~/.local/state/hyperlab/machines/dev-01.yml`,
   removed;
4. the receipt, `~/.local/state/hyperlab/provisioning/dev-01.json`, removed
   also when it belongs to an earlier record of that name;
5. the log of the last provisioning, `provisioning/dev-01.log`, moved to
   `provisioning/deleted/dev-01-20261228T101500Z.log`;
6. the log of the one before it, `provisioning/dev-01.log.1`, moved to
   `provisioning/deleted/dev-01-20261228T101500Z.log.1`;
7. the lock, `provisioning/dev-01.lock`, removed last, while `forget` still
   holds it.

A file that is not there is skipped: a Machine that never had a spec, a
receipt, an inventory or a log is forgotten all the same. Afterwards
`hyperlabctl machine list` no longer lists the Machine, its name is free
again and nothing named `dev-01` is left in `provisioning/` outside
`deleted/`.

The logs are kept so that the next Machine called `dev-01` neither
overwrites them at its first provisioning nor shows them as its own. Both
get the same name, made of the Machine's name and the UTC date and time of
the `forget` (`YYYYMMDDTHHMMSSZ`), and keep their content and their mode.
`forget` makes `provisioning/deleted/`, private to your user (mode 0700),
the first time it has a log to move, and never replaces a file there.
Nothing empties that directory: look at it with

```bash
ls ~/.local/state/hyperlab/provisioning/deleted/
```

and remove from it by hand what you no longer want.

`forget` is for after `vm-destroy.yml` succeeded. It runs as your user and
cannot see the image store, which only root reads, so it refuses, with
nothing of the Machine changed, whenever something says the Machine may be
more than those files, or a log could not be kept safely. It looks at the
receipt, the files and the logs while it holds the Machine's lock, and it
makes that lock, and `provisioning/` itself, when they are not there: a
refusal found there leaves a Machine that was never provisioned with an
empty `dev-01.lock`. The next `forget` that succeeds removes it.

| `forget` refuses when | Why |
| --- | --- |
| `--confirm` is not exactly the Machine's name | the removal is not undone |
| there is no record of that name | there is nothing to find the Machine by |
| libvirt lists a domain with the name, or the list cannot be read | the domain still needs its record and spec: run `vm-destroy.yml` first |
| a provisioning or a verification of the Machine is running | its lock is held, and the run still writes these files |
| the lock was removed, or made again, at the moment `forget` took it (another `forget` of that name just ended) | the lock is the file at its path, and the one `forget` holds is no longer there for a provisioning to find: run `forget` again |
| the receipt of this record says the creation stopped in step 1 (`failed`, `interrupted`, or `running` with no run alive) | step 1 writes to the image store, which may still hold part of the Machine; the record and the spec are what is left to find it with. `forget` answers "The creation of NAME stopped in step 1; the image store may still hold part of it, so NAME is kept." No command discards such a Machine yet |
| the receipt exists but cannot be read: a link, not a private file of yours, not a valid receipt, or one that names another Machine | it may hide a creation that stopped in step 1 |
| the runtime inventory or the generated spec is not a regular file of yours (a link counts as not regular) | `forget` removes only what the platform wrote for the Machine |
| the generated spec cannot be read as one YAML mapping, or `vm-specs/.generated` is a link | what cannot be read cannot be judged, as for `machine withdraw` |
| the runtime directory is missing, a link, not yours or not an absolute path | the inventory would be looked for in the wrong place |
| `dev-01.log` or `dev-01.log.1` is not a regular file of yours (a link counts as not regular) | `forget` moves only the logs the provisioner wrote, and never reaches through a link |
| `provisioning/deleted` exists and is a link, not a directory, not yours or not mode 0700 | the logs would be kept where others may read them, or somewhere else; this is checked also when the Machine has no log |
| `provisioning/deleted` already holds a log of this name with the time of this very second | a kept log is never replaced: run `forget` again |

A step that fails stops the ones after it. `forget` then says what it
removed, what it moved, what it kept and how to finish: the same command
while the record exists, and once the record is gone, the paths that are
left, to deal with by hand. A log that is left can be moved into
`provisioning/deleted/` under a name of your choice, or removed; a lock that
is left can be removed. Before it withdraws the record it looks once more
for a generated spec equal to the record's projection and for a domain of
that name, and keeps the record if either is there.
