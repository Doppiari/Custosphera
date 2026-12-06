# Doppiari licensing transition

## Ownership and scope

The three Custosphera baselines named in the [engineering audit](audit.md) carry MIT root
notices naming Sid Ahmed Riri. The Git histories list the following author names at those
commits. They are provenance leads. They cannot establish copyright title or an assignment.

| Checkout | Git author names and commit counts | Current policy for eligible original work |
| --- | --- | --- |
| Bootstrap | importriri 56, Sid Ahmed Riri 34 | GPL-3.0-or-later |
| Platform | importriri 562, Sid Ahmed Riri 55, Sid 1 | GPL-3.0-or-later |
| Evidence | Sid Ahmed Riri 22, importriri 20 | GPL-3.0-or-later |
| Fabrisphera initial tree | New local source and explicitly licensed ICM adaptations | AGPL-3.0-or-later |

The complete GPLv3 and AGPLv3 texts were downloaded from GNU. The operative project notices
permit any later version. The original MIT notices remain with earlier releases and are kept
in each checkout as `LICENSE-MIT-LEGACY`. The current policy makes no claim to own third-party
material. Review non-obvious origins at file level before shipping. The Doppiari name is a
brand. No corporate transfer or registered trademark is asserted.

## Dependencies and unresolved rights

- Bootstrap. The existing per-file inventory, ISO profile origin manifest and
  `docs/third-party-licences.md` track vendored files, package and firmware rights,
  generated media and signature/release constraints. Preserve the `iso/profile/LICENSE`
  and independently applicable licences. The ISO admission ledger remains the controlling
  authority for individual package redistribution.
- Platform. The [third-party review](../third-party-licences.md) and [input inventory](../file-inventory.tsv)
  preserve separate obligations for external source, Ansible tooling, firmware, fonts, assets,
  generated binaries and distributions. Its 105 unresolved raster records refer to the audit's input
  commit. Later brand and shader artifacts require their own provenance. Looking Glass embedded
  data and shaders, kernel patches, Windows components and upstream licences retain their own terms.
- Evidence. The evidence checkout's `PROVENANCE-AUDIT.md` and `file-inventory.tsv` record
  quotations, snippets and unresolved external material. The new root licence cannot settle those
  records. Keep per-file notices and treat private observations as confidential.
- Fabrisphera. Known reused ICM components retain MIT copyright and permission.
  The original scheduler, historical branches, worker logs and host-specific configuration
  were not transferred into the public candidate. Review original ownership and distribution
  rights for each recovered implementation before importing it. Local system tooling and
  optional provider software are not bundled.

## Distribution evidence

For a release, freeze the exact source tree, build inputs, dependencies and binaries. Generate
a package/file SBOM from the actual artifact with source, version, checksum, licence and
redistribution verdict. Reconcile it with the installer admission ledger and the per-file
provenance records. Resolve unknowns or exclude the material. Attach all applicable notices,
corresponding source and source/build scripts, and installation information where required.
Confirm that consumers can retrieve the matching source and independently verify the checksums.
Keep the signing and physical acceptance rules of each distribution. A package list or this
change to the root licences does not grant ISO eligibility.

Community licensing and optional paid service are independent. See
[the Doppiari commercial strategy](https://github.com/Doppiari/Fabrisphera/blob/main/docs/commercial.md).
