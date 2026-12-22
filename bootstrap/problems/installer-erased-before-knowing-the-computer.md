# The installer erased the disk before it knew the computer

Found on 2026-12-19 by reading the installation path from the stick to the
first start.

## The symptom

On a computer that is not a supported laptop, the guided installer went
through every page, erased the chosen disk, encrypted it and installed the
system. The first start then ran `playbooks/preflight.yml`, which stopped at
"Automatic host selection needs exactly one complete match". The refusal was
right and came too late: the previous system and its data were gone.

## The unsafe assumption

Two programs each believed the other had looked. The planner collected the
PCI devices but compared them with nothing, and its plan refused only a boot
without UEFI. `hardware_probe` compared them with `host_profiles`, but it
runs from the installed system.

## The fix

The rule moved out of the role's Jinja into
`roles/hardware_probe/files/host_profiles.py`, which the role runs through
its filters and the installer loads before its first page. The profiles stay
in `group_vars/all/hardware.yml`; the image build exports them for the live
system, which has no YAML parser.

An unsupported computer gets one page. The pages of the steps are not built,
every way to open a step leads back to that page, the worker reads the
computer again before the wipe, and `review_bootstrap` refuses the plan.

## The check that prevents a regression

- `tests/test_installation_refusal.py` builds the whole installer without a
  display, presses everything on the refusal page and calls every step
  directly. Any command that can write to a disk fails it. The same harness
  installs on a supported laptop, which proves that it sees those commands.
- `tests/installer_hardware_contract.py`, at the repository root, changes the
  profiles and asks the real role and the installer.

One trap while writing the first: `wipe_disk` takes `subprocess.run` as a
default argument, bound when the module loads. Replacing `subprocess.run`
later does not reach it, so the test passes its recorder explicitly and names
a disk that no computer has.

## When the two readers appeared to agree

A duplicate key in the profiles could silently replace the required audio
device. Even a list with the GPU twice looked complete to a set comparison.
The role must check the original YAML because duplicate keys may have
disappeared by the time Ansible hands it a mapping. The shared decoder
rejects duplicates in both formats and validates the pair before matching.

A link in either input path could also redirect the policy, including the
Python file the installer runs with privilege. Discovery and export open
each component without following links and read both files before executing
the checked source bytes. A test substitutes a rule that leaves a marker
and verifies that it never runs.

The live files once came from the working directory while the installed
checkout came from a Git bundle. Even valid profiles could disagree after
an uncommitted edit. The build compares the bytes it will use with both
blobs in the bundled revision before running the rule. The build fixture
changes each file separately and checks that export stops.

## The right computer could still have the wrong disk

A second large disk could keep the computer eligible after the selected
disk was replaced with a smaller one. Even an equal-sized replacement at
the same path could be erased. The wizard reviewed the new plan only after
erasure, when the original partition table was already gone. Likewise the
bootstrap checked the UEFI width too late. In test mode the override could
even turn a failed storage scan into a warning.

Discovery now checks 64-bit UEFI and every PCI identity. Only stated
compatibility exceptions can become warnings. The summary keeps a copy of
the plan, including the selected attachment, size and layout. The worker
validates that plan before wiping and checks the attachment again before
starting the bootstrap. The last listing used to choose which signatures
to remove must itself agree with the confirmed disk and partitions.

The wizard tests replay each substitution with another eligible disk still
attached. They record every command and bootstrap start. Before the fix a
40 GB replacement reached both `wipefs` and `sgdisk`. The same replay now
stops without either command and asks for a fresh selection.

## The last listing trusted a column the kernel does not fill

The final check asked `lsblk` for raw columns and wanted the disk's
attachment number on every row. The kernel writes `diskseq` for the whole
disk only. `lsblk` 2.39 and later answer for a partition from its parent
directory, so the check passed here, but only hand-written listings had
ever been given to it. Had a partition row come back empty, every
installation onto a disk with partitions would have stopped at "the disk
changed", with nothing erased and nothing a test could see.

The listing is now typed JSON. The number is taken from the disk's own
row, a partition is tied to the disk by its parent, and a number on a
partition row is accepted only when it is the same. `test_installation_run`
builds a sysfs tree where only the disk has `diskseq`, runs this system's
`lsblk` over it and gives the answer to the wipe, which must reach
`wipefs`; a changed number, size or offset in that tree must stop it.

## A tick that no longer counted

A rescan started on the disk page could answer after the summary was open
and ticked. Selecting the row again dropped the confirmation, and the box
stayed ticked: the button went grey beside a tick that looked valid.
Nothing could be erased, but the page lied. The answer now draws the
summary again from the new reading, with the box empty.

## Checks that only the installer's own script ran

The refusal page's tests ran from `bootstrap/verify.sh` alone. The
platform's battery, the one run before a change is accepted, never started
them: with the guard in `go` removed it stayed green. The contract
`tests/installer_refusal_contract.py` now discovers and runs them there,
and names the tests whose pass it requires.

## A supported laptop told it is not supported

The refusal page had one title. A recognised Nitro whose disk was still
mounted after a failed attempt, or whose stick could not describe its own
partition layout, read "Questo computer non è supportato" above a reason
that said something else. Nothing could be erased and **Controlla di
nuovo** recovered, but the first line was false for that laptop.

The title now follows the reasons. A fact about the computer (the laptop,
the firmware mode, Secure Boot on, the processor, a memory or disk size)
keeps it. When every reason is a reading that failed, the page says "Non
riesco a controllare questo computer". The refusal tests open one computer
for each reason, in both languages, and two with mixed reasons.

## A late answer over a running installation

A disk scan and the installation run on threads of their own. A scan still
out when Install was pressed could answer while the disk was being erased:
if it found the computer unsupported, the refusal page, which says nothing
was written, replaced the progress page. Retry had the reverse gap: it
opened the disk page from the reading taken before the failure, while the
worker had just found the computer unsupported.

Scans are numbered now. Install stays off until the newest one has
answered, an older answer is dropped, no scan starts during an
installation, and an answer that still arrives then is ignored. The worker
hands its reading to the wizard with the failure, and Retry opens the disk
page only from the new scan's answer. The tests hold each thread and
release them in both orders.

## Three verdicts wider than the notes

The notes said a disk needs room for the system after the EFI partition,
but the code asked only for one byte more: with the test flag, an occupied
disk of the EFI size plus one sector could be erased before partitioning
found that nothing fits. It now needs 3 GiB more, which the flag never
lowers. A repeated device was looked for only in a complete match, so the
GPU twice without its audio function read as a missing device, which the
flag waives; both are reported now. And the plan for converting a running
Arch system applied the clean installation's rules, so a supported laptop
was called unsupported because its own disk is mounted.

## A policy file read by name after it was checked

At the first start the probe checked `hardware.yml` by name (resolved path,
regular file, one link) and then opened the name again to read it. Between
the two, a component could become a link to another file with the same
contents. The probe now reads through the planner's function, which opens
each directory without following links and checks the descriptor it reads
from, and parses those bytes. A contract swaps the file, or its directory,
at the moment of the open.

## The same path, another disk

A scan that answered while the summary was open kept the chosen path and
redrew the summary from the new reading. A different disk attached at that
path, with the same model and size, was then offered under the same name,
and a new tick erased it although nobody had chosen it. A scan that failed
counted as answered and left the earlier listing in place. The wizard now
keeps the whole reading of the disk as it was when chosen: any difference,
or a failed scan, drops the choice and the tick and reopens the disk step
with the reason. Passwords typed before a refusal or an attempt are emptied
in the fields as well as in the answers, so no field shows a secret that
no answer holds.

## Checked, then read again by name

Two readers still trusted names after a check. The image writer embedded
the staged policy files, and the bundle, by name after unpacking firmware;
it now reads the bundle once, derives the policy again from the revision
it holds and refuses staged files that differ or are reached through a
link. At the first start Ansible loaded the matching rule itself as a
filter plugin, following links; the rule now lives outside
`filter_plugins/`, and the filter there opens it as the installer does.

## The guard that ran after the erase

The bootstrap refuses to start while something is mounted under `/mnt` or
`cryptroot` or `cryptvm` is open, before it writes anything. The guided
installer erases an occupied disk itself, before it starts the bootstrap.
With an unrelated disk mounted at `/mnt` it erased the chosen one and was
then refused. After any failed bootstrap it also ran `umount -R /mnt` and
closed `cryptroot`, whoever had opened them.

`installer --check-idle` now runs that same guard alone, and the worker asks
it before the wipe. A failed bootstrap is released by its own exit cleanup,
which knows what the run mounted and opened. The test runs the real guard
over a stand-in for `findmnt` and a directory of mappers.

## A bundle only the builder could read

The image build took the revision's name from the bundle and the two policy
files from the builder's own repository, where every object exists. A bundle
cut right after its header passed both the export and the image writer, and
would have failed to clone on the new system, after the erase. The bytes are
now cloned into an empty repository, without the builder's settings or
objects, and the policy is read from that clone.

## The same thing said twice

JSON keeps the last of two equal keys without a word, so a listing with two
different `mountpoints` for one disk read as idle. Only whole-disk paths had
to be unique: a partition listed twice was erased twice. Repeated keys and
repeated paths are refused now. The first version of that rule refused a
RAID pair too, because `lsblk --tree` prints a mapping once under each of
its parents, with everything on top of it. A test builds that tree and asks
the real `lsblk`. The second version still refused bcache, which `lsblk`
calls a disk: with a cache over two disks, a third free disk could not be
read either, and the page only suggested a restart. A device of any type but
a partition may now repeat, identical, under different parents.

## Words wider than the check

With the test flag, a 40 GB disk beside a 512 GB one was accepted and the
terminal said nothing had been waived: the reasons spoke of the computer's
largest disk. The review adds the reviewed disk's own. And the refusal page
said that the data and the previous system were as before. The live session
opens the installer again after it exits, so that page could follow an
interrupted erase. It now says only that this check wrote nothing.
