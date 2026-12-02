# A CI download gave up on a status curl does not call transient

Author: [importriri](https://github.com/importriri).

Status: corrected, software-verified.

## Symptom

CI failed at `d90f679` in the toolchain step, before any check ran:
`curl: (22) The requested URL returned error: 618`, exit 22. The workflow
had not changed since `d00d050` (2026-11-16).

## Cause

The first download is the Nerd Fonts v3.5.1 `JetBrainsMono.tar.xz` release
asset, and its single request was answered with status 618. The CI log does
not name the host that answered. GitHub redirects this address to
`release-assets.githubusercontent.com` (one redirect, seen in the probe
below), so that host is the likely origin, not an observed one. The step used
`curl --fail --location --retry 3`. In curl 8.22, `--retry` counts only a
timeout, an FTP 4xx answer and the HTTP statuses 408, 429, 500, 502, 503,
504, 522 and 524 as transient. 618 is none of them, so curl gave up after
the first answer and `--retry 3` never retried. The Quickshell source
download used the same options and had the same gap.

Both addresses were then fetched again by hand on 2026-12-01, last at
13:52 UTC, twice each. The answer and the redirect come from
`curl -sS --fail --location -o /dev/null -w 'status %{http_code} redirects %{num_redirects} final-host %{url_effective}' <address>`,
with the final address cut to its host; the digest comes from a second
request, `curl -sS --fail --location <address> | sha256sum`:

| Address | Answer | SHA-256 |
| --- | --- | --- |
| Nerd Fonts v3.5.1 `JetBrainsMono.tar.xz` | 200 after one redirect to `release-assets.githubusercontent.com` | `04d5e8f903693f9dd13e16f867e994834e681eb3c72c0d337a770dcda09010cf` |
| Quickshell `v0.3.2.tar.gz` | 200 after one redirect to `codeload.github.com` | `946a27e2a276917a03c1079e5c60971af84ece73088c3661dee455d92eb420f7` |

Both digests are the ones the workflow pins, so the archives had not
changed: the answer was transient, and the retry policy was not written for
it.

## Correction

Both downloads now also pass `--retry-all-errors`, so any failed attempt
is retried, up to five times with curl's doubling backoff (1, 2, 4, 8 and
16 seconds, about half a minute in all). They write with
`--output`, which curl resets before a retry, so a partial attempt cannot
leave its bytes in front of the next one. Nothing else decides whether the
bytes are used: the SHA-256 check that follows each download is unchanged.
That check decides only because a failed command stops the step: GitHub
starts the default shell, `bash` and `sh` with `-e`.

`tests/ci_download_retry_contract.py` holds every curl command in the
workflow to that form: `--fail`, `--retry` of at least 1,
`--retry-all-errors`, one https address, an `--output` file under
`${RUNNER_TEMP}`, no pipe or redirection, and the next command checks that
same file against a SHA-256 digest. A step that downloads must keep
errexit: its shell is unset, `bash` or `sh`, no `set` on any of its lines
turns an option off (`set +e`, `true && set +e`, `builtin set +e`), it
defines no shell function (whose body a call such as `f || true` would run
with errexit ignored), and it holds no group, subshell, command
substitution, negation, `||` list or compound command (`if`, `while`,
`until`, `for`, `case`, `select`, `coproc`). Run with `bash -eo pipefail`,
as GitHub starts the default shell, a `false` wrapped as `{ ... } || true`,
`( ... ) || true`, the condition of an `if`, a `for` body followed by
`&& true`, `$( ... )`, backticks or `!` let the next line run, and the shell
exited 0. Neither the step, its job nor the workflow sets
`continue-on-error`, `defaults`, an `env` that is not a mapping, or the
`env` keys `BASH_ENV`, `ENV` or `SHELLOPTS`, which the shell reads as it
starts. A `BASH_ENV` file that defines `sha256sum() { return 0; }` made a
wrong digest pass under `bash -eo pipefail`; `ENV` and `SHELLOPTS` are
refused for the same reason, without an observed bypass. Bash runs a
`coproc` asynchronously, as with `&`, so its status does not stop the step.
The contract then runs each command's real arguments against a local server
that redirects like the release host and answers 618 once before serving
the file. curl must exit 0 with exactly the bytes served.

## Regression proof

On the workflow at `d90f679`, the contract reports
`curl lacks --retry-all-errors` for both downloads. Run against the local
server with their arguments unchanged, curl printed the runner's line,
`curl: (22) The requested URL returned error: 618`, and exited 22. The
contract also requires that reproduction: without `--retry-all-errors`, each
command must still fail with 22, or the fixture is not testing the runner's
failure. The mutations are listed in `tests/MUTATIONS.md`.

Not proved here: a hosted CI run with the new options, which host sent
status 618 and why, and an outage longer than the backoff, which would still
stop CI, as it should, after the last retry.
