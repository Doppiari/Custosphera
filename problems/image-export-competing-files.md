# Image export could replace or remove another file

Status: software-verified on temporary files. Transfer between laptops
remains open.

## Symptom

With the no-replace rename unavailable, a file created at the moment of
the final rename lost its contents. In a separate case, another writer
replaced the exported checksum just before the image name became occupied.
The export refused the image and deleted the other writer's checksum.

## Cause

The fallback checked for a free name and then used a plain rename. Another
writer could claim the name between those calls. Cleanup also kept only
the names it had created. A name can refer to a different file by the time
the export needs to undo its work.

## Fix

The export prefers `renameat2(RENAME_NOREPLACE)`. Where that operation is
unavailable, it creates a hard link to the verified file and removes the
partial name. Both operations for acquiring the final name refuse an
existing destination. If neither is available the export fails.

An open descriptor keeps each file's identity available across the copy,
read-back and cleanup. The export compares the device and inode before
using a name again. It reports names that changed and attempts the rest
of the cleanup even if one removal fails. A failed cleanup or close also
reports the original error.

Use a private directory. Checking a file's identity and unlinking its name
are separate operations. The checks cannot exclude a writer deliberately
swapping names between them.

## Regression proof

`tests/image_export_contract.py` inserts a competing file at the fallback
system call, swaps partial files and the checksum, and injects errors at
link, unlink and close. It checks which files survive and what the operator
is told. The test uses synthetic files and requires no removable device.
