# ADR 0076 - One Custosphera repository

Status: accepted (2026-12-07, operator's decision).

## Context

Custosphera was developed in three repositories: the platform
(`Doppiari/Custosphera`, formerly `hyperlab-ansible`), the bootstrap and
installer ISO (`Doppiari/arch-bootstrap`) and the independent hardware
evidence (`Doppiari/arch-hypervisor-lab`). Every cross-repository change
needed pinned revisions on both sides, and a release had to name three
commits. The [migration rehearsal](../engineering/monorepo-migration.md)
imported the bootstrap and the evidence with their histories, as merges
whose second parents are the original source commits, and the integration
candidate has been verified on its own since 2026-12-05.

On 2026-12-07 the operator asked to unite the three repositories in
Custosphera.

## Decision

1. `Doppiari/Custosphera` is the one product repository. The platform stays
   at the root, the bootstrap and ISO live in `bootstrap/`, the hardware
   evidence in `evidence/`. Each keeps its own verifier and licensing notices
   for its history.
2. The consolidated history reaches `main` as a fast-forward: no published
   commit is rewritten. The imported histories stay reachable as parents of
   the import merges, so `git log -- bootstrap/` and `git blame` still reach
   the original commits.
3. One commit identifies a release: the
   [v4 acceptance manifest](../../release/acceptance.v4.yml) takes one
   Custosphera commit for every component. The v2 and v3 manifests stay
   available for the campaigns that used them.
4. `arch-bootstrap` and `arch-hypervisor-lab` receive a final commit whose
   README points to the matching folder here, and are then archived
   (read-only) on GitHub. Their history, tags and release artifacts stay
   where they are; nothing is deleted.
5. Work on the bootstrap or the evidence is now a change to this repository,
   gated by the component's verifier (`bootstrap/verify.sh`,
   `evidence/scripts/verify_repo.py`) and by the root `verify.sh`.

## Consequences

- The installer medium and the platform it installs come from the same
  commit; the development medium carries a bundle of it
  ([`bootstrap/iso/live-installer`](../../bootstrap/iso/live-installer/README.md)).
- Old clone URLs of the two archived repositories keep working read-only.
  Documentation and tooling point here.
- The task supervisor and Fabrisphera's context catalogue move from three
  checkouts to one; until they do, the archived checkouts stay on disk.
- Hardware acceptance of the consolidated entrypoints on Nitro and Predator
  remains a separate gate of the roadmap's "V1 repository consolidation".
