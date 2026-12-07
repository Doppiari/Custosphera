# The release review stopped at the v3 campaign seal

Found on 2026-12-07 while reviewing the V1 roadmap additions.

## What was wrong

The release runbook ended with reviewing and replaying the 19-gate campaign.
The first qualification review included repository consolidation, Guardian
and Interactive Map but omitted installation and accessibility. The
documentation contract checked the decision table and allowed a checked
qualification entry while its prerequisites were still open.

## Fix

The roadmap and the [release review](../docs/release-evidence.md#9-qualify-v1)
require matching v3 receipts and completion of all four named sections.
The v3 receipts bind their original campaign. The qualification review
records the evidence for the additional gates in its own receipt.

## Test

The runbook contract seals both 19-gate synthetic campaigns and checks the
documented links and decision table. Roadmap fixtures exercise the actual
checkbox states. A checked review fails with the campaign open, any one of
the four sections pending, or a missing qualification receipt. Completing
the campaign and all four sections and linking the fixture receipt passes.
