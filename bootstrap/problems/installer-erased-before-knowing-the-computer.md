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
`roles/hardware_probe/filter_plugins/host_profiles.py`, which the role uses
as a filter and the installer loads before its first page. The profiles stay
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
