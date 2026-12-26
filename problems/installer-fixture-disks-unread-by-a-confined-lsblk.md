# A confined lsblk listed no disk from the installer's fixture trees

Author: [importriri](https://github.com/importriri).

Status: corrected in the tests, software-verified against a stand-in for the
confinement. A hosted run on Ubuntu 26.04 has not been observed with it.

## Symptom

CI failed at `0d4e5b8` in the installer's own verification
(`bootstrap/verify.sh`, the *Installation planning contracts* step), in the
four tests of `RealListing` in `bootstrap/tests/test_installation_run.py`:

- two ended in `StopIteration`, where the test looks for `/dev/vda` in what
  the planner read;
- one in `Lists differ: [] != [('/dev/vda', [('/dev/bcache0', 'disk')]), ...]`;
- one in `0 != 2`, counting `"/dev/md0"` in the listing.

All four run the system's `lsblk --sysroot <temporary directory>` over a
small sysfs written by the test. Each got a valid, empty listing, and no
error: `subprocess.run(..., check=True)` did not raise. The same tests pass
on Arch Linux. It was their first hosted run: they reached `main` with that
push.

## Cause

Read from published sources, not observed on the runner:

- The runner was Ubuntu 26.04. The log shows five skipped tests, which are
  the five that need GTK; the one that needs Python 3.14 ran.
- Ubuntu 26.04's `apparmor` package installs `/etc/apparmor.d/lsblk`
  (its published file list). In AppArmor 5.0.0-beta1 and 5.0.2, the two
  versions that release has carried, the profile is
  `profile lsblk /usr/bin/lsblk { ... }`, in enforce mode. Its read rules name
  `@{sys}/block/`, `@{sys}/class/block/`, `@{sys}/dev/block/`, parts of
  `@{sys}/devices/`, the udev and mount data under `/run`, and three files
  under `/proc`. No rule covers another root.
- `lsblk` opens `<sysroot>/sys/block` and, when that fails, lists nothing and
  returns 0 (`process_all_devices` in `misc-utils/lsblk.c`; the code is the
  same in util-linux 2.41.3, which Ubuntu 26.04 ships, and 2.42.3, which
  Arch has).

Observed here, on Arch with util-linux 2.42.3: with read permission taken
from the fixture's `sys/block`, `sys/class/block` and `sys/dev/block`, the
same command prints `{"blockdevices": []}`, exits 0 and writes nothing to
standard error. That is the listing the four tests received.

So the tests were sound and the program was the real one, but on that system
the installed program may not read a tree that is not the real `/sys`, and
it does not say so.

## Correction

`RealListing` now copies the system's `lsblk` into a temporary directory once
and runs that copy. A profile attached to `/usr/bin/lsblk` names the path; a
copy elsewhere is the same program without that rule. It reads only the
fixture tree the test wrote. Nothing in the installer changed: on the
installation medium `lsblk` reads the real `/sys`, which is what such a
profile allows.

No test was removed, skipped or relaxed. A disk missing from the listing is
now reported with the program that was run and what it printed, instead of a
bare `StopIteration`.

## Regression proof

A hosted runner's AppArmor cannot be loaded here without privilege, so the
proof uses a stand-in: a `lsblk` placed first in `PATH` that prints the empty
listing and exits 0 when run from the place it is installed, also through a
link, and is the real program when the same file runs from anywhere else.

- With that stand-in first in `PATH`, the four tests as they were at
  `0d4e5b8` end as on the runner: `FAILED (failures=2, errors=2)`, with
  `StopIteration` twice, `Lists differ: [] != [...]` and `0 != 2`. With the
  correction the same four pass under the same stand-in.
- `test_a_program_confined_where_it_is_installed_still_reads_the_tree`
  keeps that in the suite: it requires that the program the class runs is
  not the installed file, installs the stand-in, checks that `lsblk` by name
  now lists nothing, and requires the class's own listing to find the disk
  and its partition. The mutations are in `tests/MUTATIONS.md`.

Not proved here: that the copy is unconfined on the hosted runner. That
follows from how the published profile is attached, and the next hosted run
is the observation. If something other than the installed path holds the
program there, the tests fail again; the two that ended in `StopIteration`
then name the program and its listing.
