# hyperlabctl

`hyperlabctl` is the local control surface for HyperLab. It reads checked-in
policy plus live libvirt/host state and renders the same document for the CLI,
terminal panel, Waybar and action palette.

It owns no separate policy. A renderer cannot invent an action that the checked-in
registry does not expose.

## Useful commands

| Command | Purpose |
| --- | --- |
| `hyperlabctl status` | complete read-only host document |
| `hyperlabctl panel` | terminal cockpit over that document |
| `hyperlabctl doctor` | contract problems with concrete remedies |
| `hyperlabctl doctor --hardware [--profile NAME]` | whether this computer can run HyperLab, read without privilege, and a host profile proposal to review |
| `hyperlabctl vm list` | managed/unmanaged domain state |
| `hyperlabctl net list` | five trust-domain networks; with `--json`, each live definition's gateway and DHCP range, read with `virsh net-dumpxml` |
| `hyperlabctl image list` | image manifests and sealed-base state |
| `hyperlabctl machine templates` | product Templates and whether each is ready |
| `hyperlabctl machine list` | persistent product Machine records |
| `hyperlabctl machine inventory` | product Machines merged with matching runtime observations |
| `hyperlabctl machine create <template> <id> [--project]` | record Machine intent from a ready Template; with `--project`, write its spec first and publish the record last, so a refusal leaves neither |
| `hyperlabctl machine project <id>` | write the derived VM-spec adapter for one Machine |
| `hyperlabctl machine withdraw <id> --record-sha256 <digest>` | manual path: remove the record with this digest, while no generated spec matches its projection and libvirt lists no domain with its name |
| `hyperlabctl machine forget <id> --confirm <id>` | after `vm-destroy.yml`: remove what still names a Machine libvirt no longer lists (runtime inventory, generated spec, record, receipt, in that order), then move its provisioning logs to `provisioning/deleted/` under its name and the UTC time, and remove its lock; refuses while a domain has its name, a run holds its lock, its creation stopped in step 1, or a log cannot be kept safely |
| `hyperlabctl machine create-plan` | JSON: what the shell's Create view may offer, with the factory's limits |
| `hyperlabctl machine provision-steps <id>` | JSON: the reviewed provisioning commands for one projected Machine |
| `hyperlabctl clipboard send <id>` | send the host clipboard text to one running Machine, once |
| `hyperlabctl panic engage` | emergency stop: cut every running domain's links, then pause it, recording what changed |
| `hyperlabctl panic status` | what the engaged emergency stop changed, if any |
| `hyperlabctl panic restore --confirm` | reconnect and resume exactly what the emergency stop changed |
| `hyperlabctl usb list` | USB devices below the root hubs, blocked ones first |
| `hyperlabctl trust` | current GPU trust owner and allowed transitions |
| `hyperlabctl logs --level warn` | warning-or-higher HyperLab events |
| `hyperlabctl schema` | discovered status providers and fields |
| `hyperlabctl actions --all` | available and currently blocked reviewed actions |
| `hyperlabctl completion` | shell-completion candidates |

`preflight.yml` must have selected a hardware profile before hardware-dependent
sections can be complete.

`vm list`, `machine list`, `net list` and `trust` prefix terminal rows with a
domain-coloured `●`, or a plain `○` when the identity is external or
unclassified. The existing words, columns and order stay in place. In `vm list`
and `machine list` the dot uses the same confirmed product provenance as
`machine inventory`. An external domain, drifting runtime or failed identity
read stays neutral, even with a GPU gate or a trust-network attachment. A
Machine without a created or readable runtime also stays neutral. `vm list`'s
network column still reports attachment; `machine list`'s words still report
the recorded intent. Reading those records must succeed to list them at all.

`--color=auto` is the default: stdout must be a terminal, `NO_COLOR` must be
unset (even an empty value suppresses colour), and `TERM` must differ from
`dumb`. `--color=always` overrides those environment suppressors on a terminal;
`--color=never` and the legacy `--no-color` suppress both dots and colour.
The last colour option wins, before or after the command. Pipes and `--json`
always retain their previous bytes, including with `--color=always`.
This policy also applies to every command's status colours, including `status`,
`doctor`, `logs` and `image`; `NO_COLOR` and `TERM=dumb` suppress those tones in
automatic mode too.

Domain colours come only from the selected checkout's
`tools/palette/palette.yml`, independently of the appearance theme. A missing,
unreadable, redirected, duplicated or incomplete palette refuses decorated
text output; plain output does not need that file. `COLORTERM=truecolor` or
`24bit` selects 24-bit ANSI; other terminals use the nearest fixed xterm
256-colour cube or grey entry by squared RGB distance, with the lowest index
breaking ties. Theme-controlled ANSI slots 0–15 never carry domain identity.
See [ADR 0066](../../docs/adr/0066-terminal-domain-spheres.md).

`machine create` records intent only; it does not define or start a VM. The
Machine registry lives below `$XDG_STATE_HOME/hyperlab/machines` and is the
only source of product membership. A libvirt domain without a Machine record is
not a product Machine, however it was defined.

## Read boundary

Status collection is unprivileged. Missing data degrades the affected section and
adds a problem record instead of blanking the whole cockpit. A provider reports
`Unavailable` for a missing source and `ContractError` when repository/live state
cannot both be true.

`runner.py` is the only process boundary used by providers. It fixes the locale
for machine-parsed output and gives callers explicit timeouts.

## Action boundary

Direct start/stop is limited to unmanaged libvirt domains. A domain carrying
HyperLab metadata must go through its checked-in VM spec and lifecycle playbook.
That preserves image validation, memory checks, locks, receipts, GPU ownership and
destructive confirmations.

Privileged actions therefore resolve to a quoted command for operator review; the
Waybar/palette surface does not run them silently.

Targets come from real non-symlinked files under the allowed manifest/spec roots.
An action whose required playbook is missing from the checkout is not offered.

Examples:

```bash
hyperlabctl actions --choices spec
hyperlabctl actions --resolve vm.managed-start --spec vm-specs/debian-dev.yml
```

## Status providers

A provider is one `Provider` subclass under `hyperlabctl/providers/`. Its `key`
becomes a status-document section. Keep collection and problem detection in the
provider; add the matching operator remedy in `remedies.py` in the same change.

Local read-only extensions can live under
`~/.config/hyperlabctl/providers/`. A broken local provider is recorded and
skipped rather than taking down the rest of the document.

## Commands, views and actions

- commands: `hyperlabctl/commands/<name>.py` with a `Command` subclass;
- panel views: the view registry in `panel/views.py`;
- actions: the central action registry.

The action registry is the only place the panel, keybinds and palette learn which
operations exist. That keeps UI code out of lifecycle policy.

## Configuration

Precedence is package defaults, `/etc/hyperlabctl/config.yml`, user config, then
flags. Unknown config keys are refused instead of creating silent settings.

The host role installs `/usr/local/bin/hyperlabctl` as a wrapper around the local
checkout. Repository code is not copied into `/usr/local`.

## Waybar

`hyperlabctl waybar --field {trust,ram,gpu,vms}` renders the compact status fields.
`hyperlabctl watch` follows libvirt events for the collapsed status path. The
slow-polling drawer fields also accept the managed real-time signal after a state
change so UI refresh does not require aggressive polling.

Each `watch` line also says what woke it: `wake` (`start`, `heartbeat` or
`event`), `events` (kind, domain, libvirt event name and detail, parsed from
the output of the same `virsh event` call by `hyperlabctl/events.py`) and
`gpu_transaction` (`lent` and `returned` facts confirmed by an event and the
GPU read beside it, and the qemu hook's last recorded refusal, also published
as `gpu.refused` in `status`). The payload is documented in
[`docs/hyperlab-shell.md`](../../docs/hyperlab-shell.md#the-status-stream-what-woke-it).

## Verification

Run the isolated component suite and the repository integration contract:

```bash
PYTHONDONTWRITEBYTECODE=1 python tools/hyperlabctl/tests/run.py
python tests/hyperlabctl_contract.py
python tests/cli_domain_spheres_contract.py
```

The repository verifier discovers the integration contract automatically. Keep
fixed test counts out of this document; the suite itself is the source of truth.
