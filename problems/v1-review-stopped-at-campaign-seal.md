# The release review stopped at the v3 campaign seal

Found on 2026-12-07 while reviewing the V1 roadmap additions.

## What was wrong

The release runbook ended with reviewing and replaying the 19-gate campaign.
The first qualification review included repository consolidation, Guardian
and Interactive Map but omitted installation and accessibility. The
documentation contract checked the decision table and allowed a checked
qualification entry while its prerequisites were still open.

Checking the four sections still allowed qualification with the retained
Sfere checks open. An approved gate could be deleted or moved, and an
unrelated historical Nitro-only receipt could satisfy the receipt check.

## Fix

The roadmap and the [release review](../docs/release-evidence.md#9-qualify-v1)
require matching v3 receipts, completion of all four named sections and
the preserved Sfere checks from milestones 8 and 11. The contract pins
each approved gate label to its section. The qualification receipt records
the frozen commits, distinct digests of the reviewed v3 receipts and an
evidence index covering each checklist group. The operator reviews the
referenced evidence.

The documentation check validates gate labels before running the fixtures
that use them. A missing or misplaced gate reports its label and the
failed requirement.

## Test

The runbook contract seals both 19-gate synthetic campaigns and checks the
documented links and decision table. Roadmap fixtures exercise the actual
checkbox states. A checked review fails with a pending campaign, V1
section or preserved Sfere gate. Deleting, moving or duplicating the user
walkthrough gate fails. Historical, missing or incomplete receipts fail.
The complete fixture with a separate qualification record passes.
