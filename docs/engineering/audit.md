# Custosphera by Doppiari engineering infrastructure audit

## Baseline and authority

The audit compared checked-out source, Git index, validators and workflow definitions. The three
product checkout roots were resolved with Git. The platform path on the host resolves to a differently
named physical directory, and the feature checkout sits in the same repository's worktree list.

| Boundary | Baseline revision | Implementation and checks |
| --- | --- | --- |
| Encrypted host and ISO | `arch-bootstrap` at `07064d39aa401839ac4ca9aaa126cae803d0bbc8` | `bootstrap` drives `installer`, verifies the VM store and writes the handoff. `installer` owns destructive opt-in and device-name confirmation, LUKS2, partitioning and boot setup. `iso/build`, `iso/compare`, `iso/sign-release` and `iso/verify-download` own image production and admission. `verify.sh` exercises Bats and a temporary LUKS header. The sibling storage suite compares the producer with the platform guard. |
| Host platform and workloads | `hyperlab-ansible` at `3b491ab60bbf456c6d006061addf0e4d5f79bb0c` | [v1-host](../../playbooks/v1-host.yml) composes the platform. Workload creation, power, storage and teardown use separate playbooks and plan/schema guards. [Schemas and specs](../adr/0003-manifest-and-spec-schemas.md), [isolation and trust](../threat-model.md) and [shell boundaries](../hyperlab-shell.md) remain with their current owners. [verify.sh](../../verify.sh) and [CI](../../.github/workflows/ci.yml) keep discovery, render, protocol, mutation, root-only and sibling evidence checks. |
| Evidence and portability | `arch-hypervisor-lab` at `c94d0a17ba5d18ff30e9d772967fd9d6f77956ef` | `hardware/compatibility.yml` owns hardware evidence status. `scripts/verify_repo.py` checks the evidence tree. `SETUP.md` is the canonical setup guide and `EVIDENCE-THREAT-MODEL.md` governs sanitized evidence. Both laptop records still show `full_pipeline: pipeline-pending` at this baseline. |

[The platform roadmap](../roadmap.md) is the implementation checklist. [ADR index](../adr/README.md)
distinguishes decision, implementation and activation. [Release evidence](../release-evidence.md),
[acceptance v3](../../release/acceptance.v3.yml) and the existing status/seal tool own the ordered
qualification verdict. Earlier v2 remains an explicitly selected historical manifest. An ISO
development build and component evidence do not qualify a clean installation. The existing
publication path requires evidence pinned to the same bootstrap/platform revisions, followed by
Nitro acceptance and Predator replay. Host apply, firewall, Secure Boot, VFIO and physical gates
retain their existing definitions.

The study notes and installed supervisor are operational support outside the three product
repositories. Checked the current status page, service and log. It was running and waiting for
writer quota, with one parked window-provenance task and no recorded active blocker or alert.
The two earlier feature branches already shared the platform main as their base. The supervisor
creates local `AGENTS.md`, `CLAUDE.md`, `BRIEF.md`, and `.lap/` overlays. The product trees
lacked a shared versioned task router. The existing per-lap handoffs and historical handoffs
continue to carry execution history. A README link to `DEVELOPMENT.md` avoids a collision
with the supervisor and works from a clone or an exported source tree.

## ICM technical audit

[ICM Architect](https://github.com/RinDig/icm-architect) was cloned into a temporary directory.
The reviewed tree is commit `8bc2f5610d3843b3ffa31a142effe6b6337fef3c` (25 tracked files).
Review covered root docs and licence, all reference and template groups, and the four Python
entry points. No upstream scripts were executed. Its scripts use the Python standard library.
The visualizer depends on two CDN scripts at viewing time.

- The upstream input/link validator uses path resolution and existence checks without a
  containment or index requirement. The stage input policy can accept an existing parent
  in place of a missing generated file. It skips common directories and recognizes a subset of
  Markdown and frontmatter. Symlinked files and explicitly requested external paths can be
  followed. These are assumptions of a trusted document workspace.
- The upstream index writes straight to the requested folder and can follow an existing
  output symlink. Skipped missing folders do not fail and there is no freshness comparison.
  Scalar parsing by regex is portable for its template convention and limited for general YAML.
- The upstream visualizer supports multiple graph files, search, filters, backreferences
  and flexible layouts. It trusts roots, file references and output paths from its inputs,
  embeds full document bodies, and inserts rendered Markdown into the DOM. Remote
  dependencies and document HTML are inappropriate for this workspace. The adaptation
  keeps the graph indices and constructs the DOM from text and a bounded link base.
- The quote checker uses exact normalized text, page/time heuristics and a literal phrase list.
  It is specific to transcript knowledge bundles. Source aliases can address paths outside its
  raw directory, and large ranges/corpora can make verification expensive. It has no bearing
  on release evidence whose validity comes from the existing frozen campaign.

## Reuse decisions

| Upstream component | Existing equivalent and decision | Benefit, risk and validation |
| --- | --- | --- |
| `README.md`, `SKILL.md`, `references/core.md`, `assets/templates/entry.md` | Adapt progressive reading, entry/catalog/contract layers and cold walk. Existing contribution guides keep authority. | Compact entry per repo. Validate entry links and route closure. Keep repository and local supervisor boundaries. |
| `references/forms.md`, `references/system-map.md`, `object.md`, `process.md`, `context-map-node.md`, `context-map-schema.md` | Adapt reverse impact and primary-source pointers. Generate inventory from Git instead of writing one card per component. | Model keeps three distinct owners, static observed edges and reviewed interface edges. Test transitive impact and label inferred matches. |
| `CONTEXT.md`, `stage-CONTEXT.md`, `questionnaire.md` | Reuse the input/output/check structure as a task contract. Existing briefs already supply task-local requirements and gates. Omit new staged folders and setup questionnaire. | Open the relevant files immediately. Validate fixed metadata and pointers. |
| `references/bundle-from-sources.md`, `bundle-schema.md`, `claim.md`, `concept.md`, `plan.md`, `source.md`, `keep-out.txt` | Retain only the distinction between stable sources and per-task artifacts. Preserve existing ADR, evidence and sanitization workflows. | No parallel knowledge base or imported sensitive material. Qualification stays with the existing gates. |
| `scripts/links.py` | Adapt inline link recognition and line-by-line scanning. Strict repository references and checkout/index validation added locally. | Refuses missing input, escapes and symlinks for managed references. Fixture tests cover malformed paths and metadata. |
| `scripts/index.py` | Keep generated catalogue pattern. Use Git inventory and explicit typed route references in place of regex frontmatter and filesystem writes. | Reproducible stdout with stale-map checking. Tracked mode and group are metadata only. |
| `scripts/viz.py` | Adapt backlink indexing and scoped filtering. Replace DOM body rendering and CDN layout with an offline dependency navigator. | Search, expand groups, inspect links and traverse impact. Test deterministic output and script data escaping. |
| `scripts/quotes.py` | Omit. Existing release evaluator, test logs and evidence contracts are the relevant tools. | Avoid optional corpus, heuristic release claims and extra maintenance surface. |
| `LICENSE` | Copy in full. | Verify byte equality with the upstream notice. |

## Upstream provenance

Everything listed below comes from [RinDig/icm-architect](https://github.com/RinDig/icm-architect)
at `8bc2f5610d3843b3ffa31a142effe6b6337fef3c`, under MIT, copyright 2026 Jake Van Clief.

| Original path | Destination in the platform repository | Changes |
| --- | --- | --- |
| `LICENSE` | [ICM-MIT.txt](ICM-MIT.txt) | Exact permission and copyright notice. |
| `scripts/links.py` | `fabrisphera/references.py` in Fabrisphera | Inline-link matcher and scan pattern adapted. Tighter fence handling, URL policy, containment checks at caller and Git inventory. |
| `scripts/viz.py` | `fabrisphera/viewer.py` in Fabrisphera | Reverse backlink indexing and filtering pattern adapted. No Markdown bodies, CDN, library, or embedded executable repository content. |
| `SKILL.md`, `references/core.md`, `references/system-map.md`, `assets/templates/entry.md`, `assets/templates/stage-CONTEXT.md` | [DEVELOPMENT.md](../../DEVELOPMENT.md), [engineering guide](README.md), [handoff template](HANDOFF-template.md) | Method adapted into short native routes and existing evidence and task boundaries. |

No external Python or JavaScript dependency was introduced.

## Navigation validation and measurements

An ephemeral read-only Codex session started at the product README and identified the three
owners, Secure Boot implementation and checks, Predator gate, VM spec consumers, a desktop
contract, handover command and the release authority. It used the three local worktrees and
made no changes. The single session reported 191,084 input tokens including 166,656 cached
tokens. That cumulative request total includes tool traffic and repeated context. It is not
used as the navigation budget estimate.

Deterministic checks cover the fixture walk, direct and transitive impact, device-independent
handover mismatch at the same HEAD, malformed metadata, broken and unsafe references, stale
maps and HTML embedding. The full integration check loads all three actual checkouts.
Hardware readiness still comes from the ordered release campaign.

The baseline replays orientation using whole files at the audited commits. The comparison
reads only the current platform development entry, its engineering guide and one route result.
Both numbers exclude task execution and source needed after locating the implementation.
Token estimates are UTF-8 bytes divided by four, rounded up. This is a fixed reading-path
comparison and not a randomized agent benchmark.

| Task | Baseline files | Baseline bytes / est. tokens | Routed bytes / est. tokens |
| --- | --- | --- | --- |
| Secure Boot | Platform and bootstrap READMEs, bootstrap release gates | 37,112 / 9,278 | 4,006 / 1,002 |
| Predator installation | Platform and evidence READMEs, evidence troubleshooting, bootstrap release gates | 48,413 / 12,104 | 4,061 / 1,016 |
| VM schema | Platform README, contributing guide, schema ADR | 40,785 / 10,197 | 4,206 / 1,052 |

Seven cold CLI invocations on the same host yielded medians of 177 ms for a JSON map,
169 ms for full validation and 161 ms for the offline viewer. There was no prior
cross-repository generation command to measure. Working set coverage is the 11 declared
routes, 72 edges and 33 local context links exercised by the full check at measurement time.
Dynamic relationship coverage and long-run maintenance overhead remain unmeasured.
