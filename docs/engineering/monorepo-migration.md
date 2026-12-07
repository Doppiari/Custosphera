# Custosphera monorepo migration

The canonical product remote is `Doppiari/Custosphera`. On 2026-12-07 the
operator decided to unite the three repositories there
([ADR 0076](../adr/0076-one-custosphera-repository.md)); the
[cutover](#cutover) section records how. The rest of this page is the
rehearsal and the integration candidate that led to it.

| Source | Baseline commit | Imported location |
| --- | --- | --- |
| Platform | `3b491ab60bbf456c6d006061addf0e4d5f79bb0c` | Root |
| Bootstrap | `07064d39aa401839ac4ca9aaa126cae803d0bbc8` | `bootstrap/` |
| Independent evidence | `c94d0a17ba5d18ff30e9d772967fd9d6f77956ef` | `evidence/` |

The baseline includes verified bundles of all refs, pre-migration working
tree/index diffs and recorded worktree layout. In the isolated rehearsal
`1b60518` imports bootstrap and `22ca799` imports evidence. Each is a merge
with the original source commit as a parent. The two imported subtree object
IDs exactly match their source tree IDs. All three ancestry checks and
`git fsck --full --no-dangling` passed. Licensing notices at each prefix
retain their original scope. Imported historical commits should continue
showing their own authorship and applicable licences.

| Boundary | Active consumers to migrate | Qualification |
| --- | --- | --- |
| Bootstrap to platform | Pinned platform URL and revision in `bootstrap/iso/build-inputs.yml`, installer artifact/source bundle, bootstrap and LUKS handoff CLI | Existing cross-repo storage tests, reproducible ISO, signed metadata, standalone installer and recovery |
| Platform to evidence | C10 release receipts, `release/acceptance.v3.yml` and the release evidence runbook | Evidence verifier, sanitized hardware provenance, exact component identity even when shipping one commit |
| Workflows | The candidate lifts nested workflow jobs to the root and scopes path filters | Run hosted CI after review. Local bootstrap/storage and evidence verification passed independently |
| Legacy consumers | Live supervisor aliases, old clone URLs, Fabrisphera context and Media Studio | Check runtime/descriptive references individually, keep a compatibility period and resume from a quiescent checkpoint |
| Releases and licenses | Individual historical tags and redistribution records | Keep historical rights and namespaced component release references. Qualify one future product release manifest. Audit imported assets separately. |

The rehearsal switches the bootstrap manifest to the canonical repository
URL and keeps the existing pinned revision. The builder extracts only
the bootstrap tree from a monorepo commit and uses the same component
layout in its clean verification clone. A regression test compares
standalone and nested archives. Local verification of the full bootstrap
suite (including the storage handoff) and the evidence verifier passed.
The workflow is a local candidate. Hosted CI and the release pipeline
still require qualification. Fabrisphera currently imports worktree roots,
so verify the future single-root catalogue with prefix-aware references
before switching the live project configuration. Before cutover, replay versioned tests in disposable UEFI
guests, verify both hardware qualification paths, validate the running
supervisor and inspect contributor/redistribution rights. Tags and release
artifacts need a separate migration inventory. Keep the two source
repositories and obtain explicit owner approval before any archival.

## Integration candidate

The `feature/monorepo-integration` worktree carries the subsequent platform,
bootstrap and evidence candidates in the three original locations. The source
worktree and index patches were captured separately before import.
The imported histories remain parents of the rehearsal merges.

The hardware contract now reads the independent `evidence/` component in
the current checkout. The bootstrap jobs still require the cross-boundary
storage tests. The ISO builder records one product commit for both stages
and archives the bootstrap component alone. The headless archive still
rejects artwork. The version 4 release proof checks both software components
and the independent evidence component at the same clean product revision.
The existing version 2 and 3 acceptance procedures remain available.

Fabrisphera's candidate context engine checks and indexes the three component
roots within one worktree. Edits and snapshot hashes are attributed to the
owning component, and local links can reference another declared component.
The live supervisor, Media Studio and the production checkouts remain on
their established configurations until cutover has passed the acceptance gates.

From the canonical product root, after selecting an eligible revision:

```bash
python tools/release_acceptance.py --manifest release/acceptance.v4.yml plan \
  --profile nitro-3060 --campaign-id "${CAMPAIGN_ID:?new lowercase campaign id}" \
  --ansible-sha "${CUSTOSPHERA_SHA:?exact public product commit}" \
  --output "${RELEASE_DIR:?private directory}/nitro-v4-plan.json"
python tools/release_acceptance.py --manifest release/acceptance.v4.yml repository-proof \
  --plan "$RELEASE_DIR/nitro-v4-plan.json" --ansible-repo "$PWD" \
  --bootstrap-repo "$PWD/bootstrap" --log-dir "$RELEASE_DIR/nitro-v4-local-logs"
```

## Cutover

The integration candidate first merged the platform's `main` (through
`42cea7e`), so publishing it moves `main` forward without rewriting a
published commit. The complete root `verify.sh` and `bootstrap/verify.sh`
ran on the merged tree before the push.

1. Push the consolidated commit to `main` as a fast-forward, at a moment when
   the task supervisor is not landing a unit. A unit in flight rebases onto
   the new `main` and repeats its gates and review, as for any other move of
   `main`.
2. Move the installed checkout (`/etc/hyperlabctl/checkout`) forward to the
   same commit. The next host apply then runs the root playbooks from it.
3. Retarget queued units that name `arch-bootstrap` or `arch-hypervisor-lab`
   to `bootstrap/` or `evidence/` here, and drop those two repositories from
   the supervisor's configuration.
4. Give each old repository a last commit whose README points to its folder
   here, then archive it on GitHub. Nothing is deleted.
5. Switch Fabrisphera's context catalogue to the single root once its
   prefix-aware references are verified; until then it keeps reading the old
   checkouts, which stay on disk.

