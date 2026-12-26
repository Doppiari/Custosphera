# The device plan took the last of two answers in the hardware report

Status: corrected in source; covered by
`tests/gpu_lease_start_refusals_contract.py`.

## Symptom

A hardware report with two `host_profile` lines gave the same device plan as a
clean one, as long as the last line was the right one. No message said that the
file had two answers.

## Cause

`tools/vfio_plan.py` read the report with the plain YAML loader, which keeps
the last of two equal keys. The memory resolver reads the same file with a
loader that refuses a repeated key, a link and an alias, but later in a start.
As long as a start defined nothing before that reading, the ambiguous report
was refused in time. Once a start could define the GPU shape it was asked for
([ADR 0019](../docs/adr/0019-gpu-lease.md)), the definition came first.

## Fix

The device plan reads the report with the resolver's own reader. A repeated key
is refused before the plan exists, and so for every operation that rebuilds it:
create, reset, start, power cycle and validate.

## Regression proof

`Choice.test_a_hardware_report_with_two_answers` runs the role's planning task
and then a start that asks for the other shape, with a report whose last
`host_profile` is the right one. Nothing is asked of libvirt, and the
definition and the receipt stay as they were. With the plain loader the shape
was defined first.
