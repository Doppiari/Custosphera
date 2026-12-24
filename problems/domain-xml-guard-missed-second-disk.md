# The domain XML guard compared only the first disk

Status: corrected in source; covered by `tests/guest_memory_rollback_contract.py`.

## Symptom

`tools/guest_xml_contract.py` compares a Machine's inactive domain XML with
the one the guest role renders or has saved. Given the rendered XML of a
Machine as expected, it answered `domain XML contract: OK` for a domain
that also had

```xml
<disk type="file" device="disk">
  <driver name="qemu" type="qcow2"/>
  <source file="/var/lib/libvirt/images/other.qcow2"/>
  <target dev="vdb" bus="virtio"/>
</disk>
```

The libvirt schema accepts both documents. A start that reduced an
automatic Machine compared its saved managed XML with the inactive domain
through this guard, and on failure defined the saved file again. A saved
file with a second disk therefore passed the comparison and, after a
failed reduction, became the definition, reported as "restored". The
other way round, a disk only libvirt had was dropped by the reduction
without a word.

## Cause

The signature read one disk of each kind: the first with
`device="disk"` and the first with `device="cdrom"`. Any further disk was
not part of the signature at all, unlike interfaces, graphics devices,
vsock devices and shared filesystems, which are counted. The rollback
then restored libvirt from the managed file, which is equal to the
inactive definition only as far as the guard looks.

## Fix

The signature carries the whole disk inventory: for every disk its kind,
its type, its source and its target device and bus. A disk only one side
has is drift, for every operation that validates a Machine and not only
for a reduction. A failed reduction gives libvirt back the inactive
definition it captured before the first change, and the managed file its
own saved copy; the restored definition is read back and compared with
the captured one, and a read-back that fails is reported as an incomplete
recovery whatever it printed.

## Regression proof

`Start.test_stale_rollback_source` adds the disk above to the saved XML,
and separately to the inactive domain: both are refused before any
definition, in a real start and in its `--check` prediction, and the
message names `disks`. `Start.test_rollback_restores_the_captured_definition`
gives the inactive domain a PCI address the managed file does not have,
forces a rollback and finds the captured document, byte for byte, as the
definition again. Without the inventory the first test defines the
domain; with the old rollback the second finds the managed file instead.
