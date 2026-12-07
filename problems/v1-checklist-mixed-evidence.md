# V1 checklist boxes combined software and hardware evidence

Found on 2026-12-07 while reviewing the milestone 14 checklist.

## What was wrong

The wallpaper and host lock boxes combined software requirements with live
observations. The wording did not identify a laptop, so checking either box
passed the evidence contract with no receipt. The Map combined fixture and
live acceptance in one box, making its software checks hard to record
independently. Migration acceptance combined component and deployment checks.
The nontechnical-user walkthrough could be checked without an observation.
Its wording did not match the hardware patterns.

## Fix

The [V1 checklist](../docs/roadmap.md#v1-repository-consolidation) records
software verification and hardware acceptance separately. The hardware boxes
name the observations on Nitro, followed by a Predator replay on frozen
inputs. Both types of work are still pending.

The [installation gates](../docs/roadmap.md#v1-installation-and-accessibility-gates)
also distinguish software checks from recorded laptop observations. A claim
that opens with “On Nitro” or “On Predator” requires the same evidence as one
that names the machine later in the sentence.

The Nontechnical-User Acceptance gate requires a link to a sanitized
observation receipt. The record describes the steps attempted and their
outcomes.

## Test

`tests/docs_contract.py` checks each software box independently in a
fixture. Each hardware box refuses a checked mark without evidence and
accepts both supported evidence forms. A fenced example containing evidence
cannot satisfy the hardware box above it.
The walkthrough fixture refuses a checked gate and an unpublished marker
alone. It accepts a linked observation receipt.
