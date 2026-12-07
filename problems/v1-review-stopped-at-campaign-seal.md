# The release review stopped at the v3 campaign seal

Found on 2026-12-07 while reviewing the V1 roadmap additions.

## What was wrong

The release runbook ended with reviewing and replaying the 19-gate campaign.
It had no step to verify the three V1 checklist sections that were added
later. A campaign could seal while the repository consolidation, Guardian or
Interactive Map still had open work.

## Fix

The roadmap and the [release review](../docs/release-evidence.md#9-qualify-v1)
require matching v3 receipts and completion of the three named sections.
The v3 receipts still bind their original campaign.

## Test

The runbook contract seals both 19-gate synthetic campaigns and rehearses
the documented decision with Interactive Map still pending. V1 qualification
must be pending. Changing that decision to qualified or dropping the section
link fails the documentation contract.
