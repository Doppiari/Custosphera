# An unreadable guest key put the home path on the Create page

Author: [importriri](https://github.com/importriri).

## Symptom

With `~/.ssh/hyperlab_ed25519.pub` present and not readable, every Template
of the creation plan was refused with a text such as
`[Errno 13] Permission denied: '/home/<user>/.ssh/hyperlab_ed25519.pub'`,
and the Create view showed it. Every other refusal of the same key is a
sentence that names it as `~/.ssh/hyperlab_ed25519.pub`.

With the directory `~/.ssh` not readable, the same key was reported missing.

## Root cause

`guest_key()` wrote a sentence for each fault it looked for, and let the
error of the read itself through. `creation_plan()` caught that error beside
the two refusals and used its text as the reason. The text of an `OSError`
is the error number and the full path it was given.

The missing key came from `Path.is_file()`, which answers false for a file
it cannot look at as well as for one that is not there.

## Fix

`guest_key()` looks at the file with one `lstat` and turns every error but
"not found" into "The guest key ~/.ssh/hyperlab_ed25519.pub cannot be read".
`creation_plan()` catches only the refusals: an error nobody wrote a
sentence for can no longer become a reason.

## Regression proof

`tests/c10_machine_creation_plan_contract.py` refuses the read, then takes
every permission from the key and from its directory (as root, which reads
them all the same, only the first), and requires the sentence, no error
number and no path of the host in the whole plan. Both breaks are in
[`tests/MUTATIONS.md`](../tests/MUTATIONS.md), "The Create view lists every
Template".
