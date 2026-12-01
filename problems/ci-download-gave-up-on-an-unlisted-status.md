# A CI download gave up on a status curl does not call transient

Author: [importriri](https://github.com/importriri).

Status: corrected, software-verified.

## Symptom

CI failed at `d90f679` in the toolchain step, before any check ran:
`curl: (22) The requested URL returned error: 618`, exit 22. The workflow
had not changed since `d00d050` (2026-11-16).

## Cause

The first download is the Nerd Fonts v3.5.1 `JetBrainsMono.tar.xz` release
asset. GitHub redirects it to a signed release asset address, and that
server answered once with status 618. The step used
`curl --fail --location --retry 3`. In curl 8.22, `--retry` counts only a
timeout, an FTP 4xx answer and the HTTP statuses 408, 429, 500, 502, 503,
504, 522 and 524 as transient. 618 is none of them, so curl gave up after
the first answer and `--retry 3` never retried. The Quickshell source
download used the same options and had the same gap.

Later on 2026-12-01 both addresses served the expected archives: each
download matched the SHA-256 the workflow pins. The answer was transient;
the retry policy was not written for it.

## Correction

Both downloads now also pass `--retry-all-errors`, so any failed attempt
is retried, up to three times with curl's backoff. They write with
`--output`, which curl resets before a retry, so a partial attempt cannot
leave its bytes in front of the next one. Nothing else decides whether the
bytes are used: the SHA-256 check that follows each download is unchanged.

`tests/ci_download_retry_contract.py` holds every curl command in the
workflow to that form: `--fail`, `--retry` of at least 1,
`--retry-all-errors`, one https address, an `--output` file under
`${RUNNER_TEMP}`, no pipe or redirection, and the next command checks that
same file against a SHA-256 digest. It then runs each command's real
arguments against a local server that redirects like the release host and
answers 618 once before serving the file. curl must exit 0 with exactly the
bytes served.

## Regression proof

On the workflow at `d90f679`, the contract reports
`curl lacks --retry-all-errors` for both downloads. Run against the local
server with their arguments unchanged, curl printed the runner's line,
`curl: (22) The requested URL returned error: 618`, and exited 22. The
contract also requires that reproduction: without `--retry-all-errors`, each
command must still fail with 22, or the fixture is not testing the runner's
failure. The mutations are listed in `tests/MUTATIONS.md`.

Not proved here: a hosted CI run with the new options, and the release
host's reason for status 618, which it did not explain.
