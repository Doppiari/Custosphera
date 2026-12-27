# The Looking Glass module of another kernel passed for the running one

Author: [importriri](https://github.com/importriri).

Status: corrected, software-verified. A kernel upgrade followed by an apply
is still to be seen on Nitro.

## Symptom

No apply has failed this way yet: the defect was found on 2026-12-25 by
reading the role beside the answer of `dkms` 3.4.3 on Nitro, which that day
was `kvmfr/0.0.12, 7.2.5-hardened1-1-hardened, x86_64: installed`.

What it would have looked like: a kernel upgrade in which kvmfr does not
compile, as happened to the fan driver on Linux 7.2
([`linuwu-sense-linux-7.2-strncpy-removal.md`](linuwu-sense-linux-7.2-strncpy-removal.md)),
then a restart, then an apply. The role skips the build and stops some thirty
tasks later at "Load kvmfr now", where modprobe can only say that it does not
find the module. Nothing there names dkms or the kernel.

## Cause

dkms keeps one build of a module for each kernel, and `dkms status -m kvmfr`
prints one line for each: the version, the kernel, the architecture and a
state, `built` or `installed`. A module it knows and has built for no kernel
has one line, `kvmfr/0.0.12: added`.

The role built the module only when the word `kvmfr` was nowhere in that
answer. A line for the kernel before the upgrade, or the line that says only
`added`, has the word.

The package manager makes that state by itself. At a kernel upgrade the hook
of the `dkms` package removes the build of the kernel that goes and builds
for the one that arrives. When that build fails the hook prints a warning and
the upgrade still succeeds, so the module stays `added`.

Two more things hid the cause. The exit status of `dkms status` was ignored,
so a dkms that could not answer read as a module never registered. And the
only question about the running kernel came later and covered one case: a
loaded module that must change size.

## Correction

The role reads the version of kvmfr from the `dkms.conf` of the pinned
source, and refuses a source that does not give exactly one literal version.
It then judges the answer of dkms one line at a time. Only a line with that
version, the running kernel and the state `installed` counts. There are three
cases after that:

- such a line exists: nothing is done;
- dkms knows that version and has not installed it for the running kernel:
  the role builds it for that kernel by name,
  `dkms install -m kvmfr -v <version> -k <running kernel>`, and reports a
  change;
- dkms does not know that version: `dkms install .` in the module directory,
  as before.

Before either build the role looks for the two directories the hook of dkms
also asks for, `kernel` and `build/include` under
`/usr/lib/modules/<running kernel>`. A kernel upgrade removes them, and then
nothing can be built or loaded for the running kernel until a restart. The
role stops there and says so: "The system was updated and waits for a
restart. Restart, then apply again." This is also what an apply between a
kernel upgrade and the restart now meets when the hook did build for the new
kernel. Before, such an apply went through as long as the old module was
still loaded.

An error of `dkms status` stops the role with what dkms wrote.

A registered module is built by name because dkms refuses the directory
form for it. dkms 3.4.3 was tried on 2026-12-27 with the pinned kvmfr 0.0.12
source and the headers of 7.2.5-hardened1-1-hardened, against scratch trees
given with `--dkmstree`, `--sourcetree` and `--installtree`. dkms asks for
root before an install; the trial ran as an ordinary user and answered that
question with a stand-in `id`. For a module that was `added`, and again for
one that was `installed`, `dkms install .` ended with status 3 and:

```text
Error! DKMS tree already contains: kvmfr/0.0.12
You cannot add the same module/version combo more than once.
```

The form by name built and installed the `added` module, and for a kernel
without headers ended with status 21 and
`Error! Your kernel headers for kernel 7.2.6-hardened1-1-hardened cannot be found`.
For a module whose source link is broken, `dkms status` answers
`kvmfr/0.0.12: broken` with status 0; the role then builds by name and dkms
stops it with `Error! kvmfr/0.0.12 is broken!`.

The first form of this correction read the answer as one text. The pattern
for the state then ran on into the next line, so a module installed for the
running kernel read as missing whenever a line for another kernel followed
it, and the role would have asked for a build at every apply.

## Regression proof

`tests/looking_glass_kernel_change_contract.py` runs the role's own tasks
under `ansible-playbook`, from the reading of the version to the last build.
`dkms` is a stand-in that answers `status` from a file and records the
arguments and the directory of every call; the kernel tree is a scratch
directory. With the old condition the cases of a line for another kernel and
of `added` build nothing. The contract also reads the order of the whole
role: the refusal comes before both builds, and both come before any task
that loads the module. The mutations are listed in `tests/MUTATIONS.md`.

The trial above is the only run of the real dkms; it did not touch a system
tree.
