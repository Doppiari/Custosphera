# Engineering context

[Development entry point](../../DEVELOPMENT.md) · [Engineering audit and reuse matrix](audit.md)

The [Custosphera catalog](context.json) names the authoritative task inputs, implementations,
contracts, tests, hardware and release evidence. Runtime installation and all existing release
gates work independently of the engineering tool.

For navigation across product components, use Fabrisphera from its own checkout.
Set `BASE` to the Custosphera repository root:

```bash
python3 -B -m fabrisphera.context --catalog "$BASE/docs/engineering/context.json" --base "$BASE" route
python3 -B -m fabrisphera.context --catalog "$BASE/docs/engineering/context.json" --base "$BASE" check --all-entries
```

Replace the final command with `route secure-boot`, `impact bootstrap:bootstrap`, `map`,
`html`, `state` or `snapshot`. Use `--root REPO=PATH` before the command to override a
checkout. Component IDs are bootstrap, platform and evidence. The index and graph are
generated on demand. The paths in the catalog are also readable directly without Fabrisphera.

Start with the listed task inputs. Open source, correctness contracts and existing validation
entry points as needed. Use about 8,000 tokens as an initial budget. Continue reading whenever
needed to cover security, correctness or acceptance. Impact includes literal playbook imports,
explicit role assignments and mapped interfaces. It labels same-role hints as inferred.
Dynamic dependencies and external consumers still require manual investigation.

## Handover and acceptance

Keep the existing `.lap/HANDOFF.md` for a supervised lap or follow the
[handoff template](HANDOFF-template.md) for another task. An optional Fabrisphera
snapshot can be compared on the next session using the same catalog and `resume` on stdin.
Stage reviewed new files before capturing. Store handoffs and snapshots in ignored task state
or outside the worktrees. Check actual Git, test exit codes and hardware records before
relying on a handoff. Use the existing [release status command](../release-evidence.md)
on the frozen candidate's plan and evidence. The catalog does not qualify a release.
