# An apply with nothing to change failed because github.com was away

Author: [importriri](https://github.com/importriri).

Status: corrected, software-verified. An apply on a laptop without a network
is still to be seen on Nitro.

## Symptom

On 2026-12-23 an apply of `v1-host.yml` on Nitro stopped after 306 good tasks
at "Clone Looking Glass at the pinned commit":
`git fetch --tags origin` answered `Could not resolve host: github.com`. The
Looking Glass checkout, its module and its client were already the pinned
ones. Everything after that task was left out: the rest of the Looking Glass
role, the Hyprland session and the sleep guard.

## Cause

The outage came from outside the play. The journal shows the laptop losing
its access point at 10:14:52, during the apply, and joining another one six
seconds later; at 10:16:59 the name did not resolve. Everything the play had
changed by then concerned the desktop shell, not the network.

The role turned that outage into a failure. `ansible.builtin.git` fetches from
the origin whenever it updates an existing checkout, before it looks at
whether the requested commit is already there. In check mode it asks the origin
as well. A pinned full commit cannot move, so on a finished host the request
could not bring anything the role would use.

## Correction

The role first reads the checkout on disk with local git commands: the
commit, the build name, the address of the origin, local changes, and every
submodule, nested ones included. The clone task is skipped only when all of
them are what the pin says and every command succeeded. Any difference goes
to the clone task as before, which repairs it or refuses it, and needs the
network to do so. The refusal of a checkout whose identity differs from the
pin runs every time, unchanged.

Local changes are counted as the git module counts them. A file that is not
tracked and lies beside the tracked ones is a build product and no
difference. The same file inside a submodule makes that submodule differ,
and the module has always refused it. The first form of this correction read
the status without untracked files, which hid that case and would have
skipped the clone task for it; the status is now read whole and only the
lines of untracked files are left out.

A first installation, a new pin and a damaged checkout still need github.com.
Retrying the fetch was not the answer: the outage outlasted the play. The
out-of-tree Nitro module (off by default) and the Looking Glass sender built
inside a guest use the same git module and still fetch on every run.

## Regression proof

`tests/looking_glass_offline_checkout_contract.py` runs the role's own tasks
under `ansible-playbook` against a scratch upstream, then moves the upstream
away. With the clone task unconditional, as it was, the apply fails there on
the fetch, as on Nitro. The contract also requires that each difference
still reaches the clone task. The mutations are listed in
`tests/MUTATIONS.md`.
