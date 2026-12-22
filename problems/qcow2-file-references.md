# A qcow2 disk could direct a root tool to another file

Status: corrected in source and software-verified. The disposable Machine
lifecycle still needs a hardware check.

## Symptom

Growing a Machine disk could grow a different host file. A service backup
or a Golden Image capture could copy data from outside the selected disk.
Even an inspection could stall on a named pipe while holding the Machine
lock. The digest of a sealed image could stay the same as the data a
guest would read changed.

## Root cause

The qcow2 header can name an external data file independently of its
backing file. Checking the backing chain in the output of `qemu-img info`
missed that dependency. It also came too late to control which files
`qemu-img` opened to produce the answer. A flat copy could already contain
the other file's bytes by the time its own header was checked.

## Fix

Before handing a disk to an offline image tool, read its first cluster
through one read-only, nonblocking descriptor. Refuse symlinks, non-regular
files, corrupt or unknown incompatible features, and either indication
of an external data file. For a disposable overlay compare the stored name
byte for byte with the planned base and require its recorded format to be
qcow2. Check that base separately using the path from the plan.

The checks cover the header at the time of the read. A process that can
write the disk concurrently could still change it before the next open.

## Regression proof

`tests/qcow2_header_contract.py` builds empty images, changes individual
fields and gives each refusal one second. It checks the Ansible command
order and records whether the Python callers reach an image tool. The
independent flag and extension mutations are in `tests/MUTATIONS.md`.
