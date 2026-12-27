# Start accepted a GPU choice that only the first observation matched

Status: corrected in source and covered by
`tests/gpu_lease_start_refusals_contract.py`.

## Symptom

Start could report success for a Machine running with the GPU after the
operator asked to run without it. Check mode could give the same answer.

## Cause

A request for the shape a running Machine already has takes no lock
([ADR 0019](../docs/adr/0019-gpu-lease.md)). Between preflight and Start,
another operation could stop the Machine and start it in the other shape.
The receipt can be identical across those two runs. Start validated the
second definition against both reviewed shapes but checked the request
only against the first observation.

## Fix

An explicit choice must also match the shape Start just validated. A
mismatch names the latest shape and refuses the request. The early refusal
still runs before the Machine lock check.

## Regression proof

`Choice.test_a_running_choice_must_still_match` returns the requested
definition on the first read and the other reviewed definition on the
second. Both a real request and a prediction now fail with the original
receipt intact. The recorder sees two reads, no lock acquisition, no
definition and no launch. It records the disposable Machine's SSH
publication lock too, even if the operation releases it before it exits.
