# Source archives lost the installer's avatar

A tree made with `git archive` had an installer without its avatar. The
guided installer, the first start and the live installer's image writer all
read `tools/assets/custosphera.svg`; a checkout had it, a source download
did not. Two checks at the repository root had learnt to live with that: one
accepted the missing copy, the other left out the two installer tests that
copy the file.

The unsafe assumption was that one attribute could serve two exports. The
headless ISO embeds a source archive and must carry no artwork, so the
avatar was given Git's general `export-ignore`. Git applies that attribute
to every archive it makes, not only to the one the ISO builder asks for.

The avatar now carries `iso-export-ignore`, a name Git gives no meaning to.
An ordinary archive is the whole source. `iso/build` reads the mark from the
commit it is building, never from the index or the working tree, and leaves
out that one path when the commit holds it as a regular file. Any other
artwork, the avatar without the mark, a mark with a value, and a link or a
directory in the avatar's place are refused as before.

`tests/iso-profile.bats` makes both archives of one commit. Git's own must
carry the avatar byte for byte; the builder's must not, and must still pass
the profile check. It then tries each refusal above, a mark that exists only
in the working tree or only in the index, and the standalone and monorepo
layouts. At the repository root, `tests/brand_identity_contract.py` requires
every copy of the avatar to be present and refuses `export-ignore` on the
avatar, a copy or one of their directories, and
`tests/installer_refusal_contract.py` requires the two tests it once left
out. [The mutation catalogue](../tests/MUTATIONS.md) lists P40 to P50.
