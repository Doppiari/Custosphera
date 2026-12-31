# The device plan took the last of two answers in its hardware inputs

Status: corrected in source; covered by
`tests/gpu_lease_start_refusals_contract.py`.

## Symptom

A hardware report with two `host_profile` lines gave the same device plan as a
clean one, as long as the last line was the right one. No message said that the
file had two answers.

The same happened with two `vfio_ids` entries in the selected host profile.
A request to start with the GPU could leave the Machine defined with it
even when another Machine held it and the start failed.

## Cause

`tools/vfio_plan.py` read the report with the plain YAML loader, which keeps
the last of two equal keys. The memory resolver reads the same file with a
loader that refuses a repeated key, a link and an alias, but later in a start.
As long as a start defined nothing before that reading, the ambiguous report
was refused in time. Once a start could define the GPU shape it was asked for
([ADR 0019](../docs/adr/0019-gpu-lease.md)), the definition came first.

The reviewed host profiles reached the planner as JSON. Ansible had already
parsed the YAML, so a duplicate key could disappear before the planner saw
it. The check for a running GPU owner can end a start before the memory
resolver ever reads that file.

## Fix

The device plan reads the report with the resolver's own reader. A repeated key
is refused before the plan exists, and so for every operation that rebuilds it:
create, reset, start, power cycle and validate.

The planner also requires the reviewed host profile file itself. It reads
that file with the same reader and checks the selected profile's PCI IDs
and CPU pinning against the values supplied by the play. It builds the
device plan from the reviewed file. Offline operations continue to use
the committed device identity.

## Regression proof

`Choice.test_a_hardware_report_with_two_answers` runs the role's planning task
and then a start that asks for the other shape, with a report whose last
`host_profile` is the right one. Nothing is asked of libvirt, and the
definition and the receipt stay as they were. With the plain loader the shape
was defined first.

`Choice.test_a_device_policy_with_two_answers` puts an empty list just
before the reviewed PCI IDs and requests the GPU. The planner refuses
before any definition, whether another Machine holds the GPU or not.
`Choice.test_the_device_policy_must_agree` changes the IDs or the CPU
pins in one copy and also tries a link to the original file.
`Choice.test_device_policy_inputs_are_required_once` checks the command
line and JSON inputs directly.
