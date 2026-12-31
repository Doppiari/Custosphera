#!/usr/bin/env python3
"""User-facing documentation must stay navigable and executable.

Every note in problems/ is listed in problems/README.md exactly once: a
note missing from the index is not found from its symptom, and a listed
twice index reads as two problems
(problems/problem-index-missing-and-duplicate-entries.md).

Every checked roadmap entry that claims a hardware observation (it says
Nitro-verified or Predator-verified, opens a "(Nitro" note, says "on
Nitro", or calls itself physical) names its evidence: an `evidence:` link
to an acceptance receipt in docs/, or the words "operator-observed,
unpublished". An entry is the checkbox line with its indented continuation
paragraphs, including those separated by blank lines.
No two roadmap tasks outside code fences have the same text after evidence
annotations are removed, whitespace is collapsed and case is folded.
A new section can refer to an existing gate by name.
Checking V1 qualification requires both v3 campaigns, every gate in the
four V1 sections, the preserved Sfere gates and a structured qualification
receipt. The nontechnical-user walkthrough requires an observation receipt.
The v1 host target, playbooks/v1-host.yml, is what README's first run and
fast path, the playbook map and the release host-convergence runbook use
for check/diff, first apply and second apply. The bash blocks of the last
two are parsed into command argv; a comment or prose naming a playbook is
not a command. Those of README are run with stand-ins, because what the
shell makes of them decides the checkout and the account.
lab.yml and the component playbooks stay documented as narrower targets.
ADRs 0017, 0018 and 0022 carry one recognized Status line right below
their title, and their index entries open with the same status. This
proves the structure of a reference, not that an observation is authentic
or that a receipt is enough for the claim.

The ADR index's proposal inventory has exactly one entry per numbered
record whose own Status line says proposed (in any letter case), and none
for any other record; a record without a Status line is neither proposed
nor accepted. Every entry links its record and fills the Decision, Built,
Activation, Source and Prerequisites fields with a known label, and a
claimed build names existing source files inside the repository. This
checks consistency and paths only: source inspection and review establish
what an entry means, and no entry accepts a decision or records a physical
observation.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import time
import zlib
from datetime import date
from itertools import combinations
from operator import ne
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote


ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
DOCS = ROOT / "docs"
MARKDOWN = [README, ROOT / "CHANGELOG.md", *sorted(DOCS.rglob("*.md")), ROOT / "tools/hyperlabctl/README.md"]

# GitHub shows the images at every visit: each stays under 600 KB.
MEDIA_LIMIT = 600_000
TOUR_PAGES = 4
# The text of the only changelog heading that is not a day.
EARLIER_WORK = " Before 2026-12-07"
EARLIER_LINES = 60
# What the page before the first day, and the lines that continue an entry, may
# not open: a heading, list, quote, HTML block or table would read as something
# the checks do not see.
MARKDOWN_BLOCK = re.compile(r"#|[-*+](?:\s|$)|\d{1,9}[.)](?:\s|$)|[<>|]")
CHANGE = re.compile(r"- \*\*(?:Added|Changed|Fixed|Removed)(?::\*\*|\*\*:?) \S")
ACCOUNT_STEP = "evidence/SETUP.md#2b-set-the-account-password-transfer-ownership-log-in-anew"
# What a new host needs before its first Machine, in order.
FIRST_MACHINE_ROUTE = (
    "evidence/SETUP.md#3-check-the-trust-domains",
    "evidence/SETUP.md#4-prepare-and-seal-images",
    "evidence/SETUP.md#5-exercise-explicit-vm-lifecycle",
    "docs/first-machine.md#a-server-machine",
)

UNPUBLISHED = "operator-observed, unpublished"
HARDWARE_CLAIM = re.compile(
    r"\b(?:Nitro|Predator)-verified\b"
    r"|\((?:Nitro|Predator)\b"
    r"|\b(?i:on) (?:the )?(?:Nitro|Predator)\b(?!')"
    r"|\b(?i:physical(?:ly)?)\b"
)
LIST_MARKER = r"(?:[-*+]|[0-9]{1,9}[.)])"
CHECKBOX = re.compile(rf"^(?P<indent> *){LIST_MARKER}[ \t]+\[(?P<mark>.)\][ \t]+(?P<text>.*)$")
LIST_ITEM = re.compile(rf"^ *{LIST_MARKER}(?P<padding>[ \t]+)")
TASK_FENCE = re.compile(r"^ *(?P<marker>`{3,}|~{3,})(?P<info>.*)$")
EVIDENCE_LINK = re.compile(r"\bevidence: \[[^\]]*\]\(([^)]*)\)")
EVIDENCE_FORM = rf"(?:\b{re.escape(UNPUBLISHED)}\b|{EVIDENCE_LINK.pattern})"
EVIDENCE_ANNOTATION = re.compile(
    rf"(?:[;,:] )?(?:\({EVIDENCE_FORM}(?:[;,] {EVIDENCE_FORM})*\)|{EVIDENCE_FORM})"
)
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
STATUS_SCOPED_ADRS = (
    "0017-shell-machine-creation.md",
    "0018-disposable-discards-on-stop.md",
    "0022-network-trust-and-gpu-policy.md",
)
ADR_STATUS = re.compile(r"^Status: (proposed|accepted)\b")

ADR_RECORD = re.compile(r"^(?P<number>\d{4})-[a-z0-9]+(?:-[a-z0-9]+)*\.md$")
STATUS_LINE = re.compile(r"^(?:- )?status:", re.IGNORECASE)
DECLARED_STATUS = re.compile(r"^(?:- )?status:\s*(?P<status>proposed|accepted)\b", re.IGNORECASE)
INVENTORY_HEADING = "## Proposed decisions and their code"
INVENTORY_ENTRY = re.compile(r"^- \[ADR (?P<number>\d{4})\]\((?P<target>[^()\s]+)\)$")
INVENTORY_FIELD = re.compile(r"^  - (?P<field>[A-Za-z]+): (?P<text>.*)$")
INVENTORY_FIELDS = ("Decision", "Built", "Activation", "Source", "Prerequisites")
BUILT_LABELS = ("none", "partial", "built")
ACTIVATION_LABELS = ("none", "default", "on request", "opt-in", "not established")
MARKDOWN_LINK = re.compile(r"\[[^\]]*\]\(([^)]*)\)")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


# Comments, code and preformatted HTML: text that shows no link or image.
HIDDEN = re.compile(
    r"^ {0,3}(?P<fence>`{3,}|~{3,}).*?(?:^ {0,3}(?P=fence)[`~]*[ \t]*$|\Z)"
    r"|<!--.*?(?:-->|\Z)"
    r"|<(?P<raw>pre|script|style|textarea|template)\b.*?(?:</(?P=raw)\s*>|\Z)"
    r"|(?P<code>(?<![`\\])(?P<ticks>`+)(?!`)(?:(?!\n[ \t]*\n).)+?(?<!`)(?P=ticks)(?!`))"
    r"|(?<=\n\n)(?:(?: {4}|\t)[^\n]*(?:\n|\Z))+",
    re.DOTALL | re.MULTILINE | re.IGNORECASE,
)
# A block that opens with an HTML tag, up to the next empty line: GitHub shows
# its <img>, and prints a Markdown link in it as plain text.
HTML_BLOCK = re.compile(r"^ {0,3}</?[a-z][a-z0-9-]*(?=[\s/>])(?:[^\n]*\S[^\n]*(?:\n|\Z))+", re.MULTILINE | re.IGNORECASE)
IMG = re.compile(r'<img\b[^>]*\bsrc="([^"]+)"')
# The label of a link: no bracket, unless it is escaped.
LABEL = r"(?:\\.|[^\[\]\\])"


def visible_targets(text: str) -> tuple[list[str], list[str]]:
    """(links, images) a reader of the page sees: none in a comment or in code.

    Inline code leaves a mark where it was. It can be the text of a link, and
    it keeps the two halves of a link apart when it stands between them.
    """
    shown = HIDDEN.sub(lambda match: "\N{REPLACEMENT CHARACTER}" if match["code"] else "\n\n", text)
    images = IMG.findall(shown)
    prose = HTML_BLOCK.sub("\n", shown)
    links = re.findall(rf"(?<![!\\])\[(?=\s*[^\]\s]){LABEL}+\]\(([^()\s]+)\)", prose)
    return links, re.findall(rf"(?<!\\)!\[{LABEL}*\]\(([^()\s]+)\)", prose) + images


def check_visible_targets() -> None:
    link, image = "[a](b.md)", "![a](b.png)"
    for text, expected in (
        (f"{link} and {image}", (["b.md"], ["b.png"])),
        (f"<!-- {link}\n\n{image} --> {link}", (["b.md"], [])),
        (f"<!-- {link}", ([], [])),
        (f"```text\n{link}\n```\n{image}", ([], ["b.png"])),
        (f"~~~\n{link}\n\n{image}", ([], [])),
        (f"`{link}` ``{image}`` {link}", (["b.md"], [])),
        (f"text\n\n    {link}\n\n{image}", ([], ["b.png"])),
        (f"[](b.md) \\{link} \\{image}", ([], [])),
        (f"a ` tick\n\n{link} ` b", (["b.md"], [])),
        # Code is the text of a link, or it stands between its two halves.
        ("[`a/`](b.md) | [`c`](d.md) e", (["b.md", "d.md"], [])),
        ("[a]`code`(b.md) ![a]`code`(b.png)", ([], [])),
        ("[a`](b.md)`", ([], [])),
        (f"\\`{link}\\`", (["b.md"], [])),
        ("[a\\](b.md) [a\\]](c.md)", (["c.md"], [])),
        # Preformatted HTML, and Markdown inside a block of HTML.
        (f"<pre>\n{link}\n\n{image}\n</pre>\n\n{link}", (["b.md"], [])),
        (f"text <PRE class='x'>{link}</PRE>", ([], [])),
        (f"<pre>{link}", ([], [])),
        (f"<div>\n{link}\n</div>\n\n{link}", (["b.md"], [])),
        (f'<img src="c.png" alt="c">\n\n{link}', (["b.md"], ["c.png"])),
        (f'<pre><img src="c.png"></pre>\n\n`<img src="d.png">` {link}', (["b.md"], [])),
        (f"<https://example.org> {link}", (["b.md"], [])),
    ):
        require(visible_targets(text) == expected,
                f"visible links and images of {text!r}: {visible_targets(text)!r}")


def check_index_link(text: str) -> None:
    """The project page links the documentation index where a reader sees it."""
    require("docs/README.md" in visible_targets(text)[0], "documentation index is not linked from README")


def check_index_link_is_visible(readme: str) -> None:
    """The table's link alone is enough; a hidden one never is."""
    table = "[`docs/`](docs/README.md)"
    plain = "[Documentation](docs/README.md)"
    require(readme.count(table) == 1 and readme.count(plain) == 1 and readme.count("(docs/README.md)") == 2,
            "README does not link the documentation index twice, at the top and in the table")
    check_index_link(readme.replace(plain, "Documentation"))
    check_index_link(readme.replace(table, "`docs/`"))
    bare = readme.replace(plain, "Documentation").replace(table, "`docs/`")
    for hidden in ("", f"<!-- {plain} -->", f"<pre>\n{plain}\n</pre>", f"<pre>{plain}</pre>",
                   "[Documentation]`code`(docs/README.md)", f"`{plain}`", f"```\n{plain}\n```",
                   f"<div>\n{plain}\n</div>", f"\\{plain}"):
        try:
            check_index_link(bare.replace("## Find your way around", f"{hidden}\n\n## Find your way around"))
        except AssertionError:
            continue
        raise AssertionError(f"a documentation index linked only as {hidden!r} was accepted")


def local_links(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    links = [match.group(1).strip() for match in re.finditer(r"\[[^\]]*\]\(([^)]+)\)", text)]
    return links + re.findall(r'<img\b[^>]*\bsrc="([^"]+)"', text)


def roadmap_prose(text: str) -> list[str]:
    """Exclude fenced examples while retaining roadmap line numbers."""
    lines = text.splitlines()
    list_indents: list[int] = []
    fence = ""
    fence_line = 0
    fence_indent = 0
    for index, original in enumerate(lines):
        line = original.expandtabs(4)
        if not line.strip():
            continue
        depth = len(line) - len(line.lstrip(" "))
        boundary = TASK_FENCE.match(line)
        if fence and depth >= fence_indent:
            if (boundary and depth - fence_indent <= 3
                    and boundary["marker"].startswith(fence) and not boundary["info"].strip()):
                fence = ""
            lines[index] = ""
            continue
        fence = ""
        while list_indents and depth < list_indents[-1]:
            list_indents.pop()
        content_column = list_indents[-1] if list_indents else 0
        if boundary:
            marker = boundary["marker"]
            if depth - content_column <= 3 and (marker[0] == "~" or "`" not in boundary["info"]):
                fence = marker
                fence_line = index + 1
                fence_indent = content_column
                # A top-level example ends a task's continuation. Retain its
                # bare marker as an unindented boundary without its info text.
                lines[index] = "" if list_indents else marker
                continue
        if item := LIST_ITEM.match(line):
            # Five or more spaces start indented code after one space of list padding.
            padding = len(item["padding"])
            list_indents.append(item.end() if padding <= 4 else item.start("padding") + 1)
    require(not fence, f"roadmap line {fence_line}: unclosed code fence")
    return lines


def checkbox_entries(text: str) -> list[tuple[int, bool, str]]:
    """(first line, checked, whole text) of every checkbox entry.

    A continuation line is a non-blank line indented deeper than its
    checkbox that does not start another list item. Blank lines preserve
    the checkbox context for further paragraphs; a nested checkbox is an
    entry of its own.
    """
    entries: list[tuple[int, bool, list[str]]] = []
    indent = -1
    for number, line in enumerate(roadmap_prose(text), start=1):
        match = CHECKBOX.match(line)
        if match:
            require(
                match["mark"] in (" ", "x"),
                f"roadmap line {number}: unknown checkbox mark [{match['mark']}]",
            )
            entries.append((number, match["mark"] == "x", [match["text"].strip()]))
            indent = len(match["indent"])
            continue
        if not line.strip():
            continue
        depth = len(line) - len(line.lstrip(" "))
        list_item = LIST_ITEM.match(line)
        if indent >= 0 and depth > indent and not list_item:
            entries[-1][2].append(line.strip())
            continue
        indent = -1
    return [(number, checked, " ".join(parts)) for number, checked, parts in entries]


def evidence_refusal(root: Path, base: Path, raw: str) -> str | None:
    """Why a roadmap evidence target is not an acceptance receipt, or None."""
    if not raw or raw != raw.strip() or SCHEME.match(raw) or raw.startswith(("/", "#")):
        return "is not a relative path inside the repository"
    target = unquote(raw.split("#", 1)[0])
    resolved = (base / target).resolve()
    if not resolved.is_relative_to(root):
        return "escapes the repository"
    if not resolved.is_file():
        return "is not an existing file"
    relative = resolved.relative_to(root)
    if (
        len(relative.parts) != 2
        or relative.parts[0] != "docs"
        or relative.suffix != ".md"
        or "acceptance" not in relative.stem
    ):
        return "is not an acceptance receipt in docs/"
    return None


def receipt_targets(root: Path, number: int, text: str) -> list[str]:
    targets = EVIDENCE_LINK.findall(text)
    for raw in targets:
        refusal = evidence_refusal(root, root / "docs", raw)
        require(refusal is None, f"roadmap line {number}: evidence target {raw!r} {refusal}")
    return targets


def check_roadmap_evidence(root: Path) -> None:
    roadmap = root / "docs" / "roadmap.md"
    for number, checked, text in checkbox_entries(roadmap.read_text(encoding="utf-8")):
        targets = receipt_targets(root, number, text)
        if checked and text.startswith(f"**{USER_ACCEPTANCE}.**"):
            require(bool(targets), f"roadmap line {number}: checked {USER_ACCEPTANCE} needs an observation receipt")
        elif checked and HARDWARE_CLAIM.search(text):
            require(
                UNPUBLISHED in text or bool(targets),
                f"roadmap line {number}: checked hardware claim names neither an "
                f"evidence: receipt nor {UNPUBLISHED!r}",
            )


def entry_key(text: str) -> str:
    """Canonical task text with evidence annotations removed."""
    normalized = " ".join(text.split())
    return " ".join(EVIDENCE_ANNOTATION.sub(" ", normalized).split()).casefold()


def check_roadmap_unique_entries(root: Path) -> None:
    """No two checkbox entries of the roadmap say the same thing."""
    roadmap = root / "docs" / "roadmap.md"
    first: dict[str, int] = {}
    for number, _checked, text in checkbox_entries(roadmap.read_text(encoding="utf-8")):
        key = entry_key(text)
        require(
            key not in first,
            f"roadmap line {number}: duplicate roadmap entry of line {first.get(key)}",
        )
        first[key] = number


def check_unique_entry_fixtures() -> None:
    """Only real tasks count, and a repeated task reports its first line."""
    with TemporaryDirectory() as directory:
        root = Path(directory)
        roadmap = root / "docs" / "roadmap.md"
        roadmap.parent.mkdir()
        base = (
            "- [ ] the gate seen on the bench\n"
            "      with its second line\n"
            "- [ ] the gate seen on the bench, then replayed\n"
            "  - [ ] the same\n"
            "- [ ] the same, on the other machine\n"
        )
        target = "fixture-acceptance.md"
        (roadmap.parent / target).write_text("Fixture receipt\n", encoding="utf-8")
        example = "- [x] the gate seen on the bench with its second line"
        fenced = (
            f"```` markdown\n```\n{example}\n`````\n"
            f"   ~~~markdown\n```\n{example}\n~~~\n"
            f"- [ ] A task with a nested example\n    ```\n    {example}\n    ```\n"
            "      Its text continues after the example.\n"
        )
        roadmap.write_text(base + fenced, encoding="utf-8")
        check_roadmap_unique_entries(root)
        require(
            checkbox_entries(base + fenced)[-1][2]
            == "A task with a nested example Its text continues after the example.",
            "a nested fence interrupted task continuation",
        )
        roadmap.write_text(
            base + f"  - Nested example\n    ~~~\n    {example}\n    ~~~\n", encoding="utf-8"
        )
        check_roadmap_unique_entries(root)
        gate = "the gate seen on the bench with its second line"
        for label, repeated, original in (
            ("verbatim", "- [ ] the gate seen on the bench\n      with its second line\n", 1),
            ("checked", f"- [x] {gate}\n", 1),
            ("rewrapped", "- [ ] the gate seen\n      on the bench with its second line\n", 1),
            ("case", "- [ ] The gate seen on the bench\n      With its second line\n", 1),
            ("nested", "  - [ ] the same\n", 4),
            ("asterisk", f"* [ ] {gate}\n", 1),
            ("plus", f"+ [x] {gate}\n", 1),
            ("ordered dot", f"1. [ ] {gate}\n", 1),
            ("ordered parenthesis", f"1) [ ] {gate}\n", 1),
            ("unpublished", f"- [x] {gate} ({UNPUBLISHED})\n", 1),
            ("receipt", f"- [x] {gate}; evidence: [receipt]({target})\n", 1),
        ):
            roadmap.write_text(base + repeated, encoding="utf-8")
            try:
                check_roadmap_unique_entries(root)
            except AssertionError as error:
                require(
                    str(error) == f"roadmap line 6: duplicate roadmap entry of line {original}",
                    f"duplicate entry fixture {label} failed for another reason: {error}",
                )
            else:
                raise AssertionError(f"duplicate entry fixture {label} was accepted")


V1_ROADMAP_GATES = {
    "V1 installation and accessibility gates": (
        "Unified Installation Engine",
        "Hardware Intelligence Engine",
        "Hardware Compatibility Matrix",
        "Safe Automatic VFIO Planning",
        "Graphical Installer",
        "Secure Boot Installation Workflow",
        "Safe Storage Planning",
        "Installation Checkpoints and Recovery",
        "Diagnostic Export",
        "Recovery Center",
        "First-Run Experience",
        "Machine Factory Usability",
        "Graphical Maintenance and Updates",
        "Official ISO Distribution",
        "Standalone Installer Distribution",
        "Nitro Hardware Acceptance",
        "Predator Hardware Acceptance",
        "Nontechnical-User Acceptance",
        "Documentation and Video Readiness",
    ),
    "V1 repository consolidation": (
        "History-preserving monorepo",
        "Canonical product workflow",
        "Migration software verification",
        "Migration hardware acceptance",
    ),
    "V1 Guardian identity and wallpapers": (
        "Canonical Doppiari identity",
        "Guardian wallpapers software verification",
        "Guardian wallpapers hardware acceptance",
        "Host desktop and lock software verification",
        "Host desktop and lock hardware acceptance",
        "Trusted window provenance",
        "Product and studio surfaces",
    ),
    "V1 Interactive Map": (
        "Native Interactive Universe overview",
        "Topology and planes",
        "Navigation and actions",
        "Interactive Map software verification",
        "Interactive Map hardware acceptance",
    ),
}
V1_ROADMAP_SECTIONS = tuple(V1_ROADMAP_GATES)

PRESERVED_SFERE_GATES = (
    "Sfere map accepted on Nitro",
    "network sphere shader seen on Nitro",
    "Sfere seal accepted on Nitro",
    "the seal's live layer on Nitro",
    "after the host apply with no extra variables, Nitro's seal and Machines band show the declared networks",
)
PRESERVED_SFERE = "Preserved Sfere acceptance"
USER_ACCEPTANCE = "Nontechnical-User Acceptance"
BOLD_TASK_LABEL = re.compile(r"^\*\*(.+?)\.\*\*")


def v1_roadmap_sections(
    text: str, entries: list[tuple[int, bool, str]],
) -> dict[str, list[tuple[int, bool, str]]]:
    """Tasks under each unique V1 heading, excluding headings in fenced examples."""
    lines = roadmap_prose(text)
    headings = [
        (number, line.rstrip())
        for number, line in enumerate(lines, start=1)
        if (match := HEADING.match(line)) and len(match[1]) <= 4
    ]
    headings.append((len(lines) + 1, ""))
    sections = {}
    for section in V1_ROADMAP_SECTIONS:
        ranges = [
            (start, end) for (start, heading), (end, _) in zip(headings, headings[1:])
            if heading == f"#### {section}"
        ]
        require(len(ranges) == 1, f"roadmap: expected one heading for {section}, found {len(ranges)}")
        start, end = ranges[0]
        tasks = [entry for entry in entries if start < entry[0] < end]
        require(bool(tasks), f"roadmap: {section} has no gates")
        sections[section] = tasks
    return sections


def check_v1_roadmap_evidence(root: Path) -> None:
    """Exercise each V1 evidence boundary against the documented gates."""
    text = (root / "docs" / "roadmap.md").read_text(encoding="utf-8")
    sections = v1_roadmap_sections(text, checkbox_entries(text))
    with TemporaryDirectory() as directory:
        fixture = Path(directory)
        path = fixture / "docs" / "roadmap.md"
        path.parent.mkdir()
        receipt = "fixture-acceptance.md"
        (path.parent / receipt).write_text("Fixture receipt\n", encoding="utf-8")
        for section, software, hardware in (
            ("V1 installation and accessibility gates", "Safe Automatic VFIO Planning", "Nitro Hardware Acceptance"),
            ("V1 installation and accessibility gates", "Graphical Installer", "Predator Hardware Acceptance"),
            ("V1 repository consolidation", "Migration software verification", "Migration hardware acceptance"),
            ("V1 Guardian identity and wallpapers", "Guardian wallpapers software verification",
             "Guardian wallpapers hardware acceptance"),
            ("V1 Guardian identity and wallpapers", "Host desktop and lock software verification",
             "Host desktop and lock hardware acceptance"),
            ("V1 Interactive Map", "Interactive Map software verification",
             "Interactive Map hardware acceptance"),
        ):
            checked_entries = {}
            for label in (software, hardware):
                matches = [text for _, _, text in sections[section] if text.startswith(f"**{label}.**")]
                require(len(matches) == 1, f"{section}: expected one {label} gate, found {len(matches)}")
                checked_entries[label] = f"- [x] {matches[0]}\n"
            path.write_text(checked_entries[software], encoding="utf-8")
            check_roadmap_evidence(fixture)
            for marker in ("- [x]", "* [x]"):
                text = checked_entries[hardware].replace("- [x]", marker, 1)
                for suffix in ("", f"    ```\n    {UNPUBLISHED}\n    ```\n"):
                    path.write_text(text + suffix, encoding="utf-8")
                    try:
                        check_roadmap_evidence(fixture)
                    except AssertionError as error:
                        require(
                            str(error).startswith("roadmap line 1: checked hardware claim"),
                            f"{hardware}: unexpected refusal: {error}",
                        )
                    else:
                        raise AssertionError(f"{hardware}: accepted a checked gate without evidence")
            for annotation in (f"({UNPUBLISHED})", f"evidence: [receipt]({receipt})"):
                path.write_text(checked_entries[hardware].rstrip() + f" {annotation}\n", encoding="utf-8")
                check_roadmap_evidence(fixture)
        (task,) = [
            task for _, _, task in sections[V1_ROADMAP_SECTIONS[0]]
            if task.startswith(f"**{USER_ACCEPTANCE}.**")
        ]
        for annotation in ("", f" ({UNPUBLISHED})"):
            path.write_text(f"- [x] {task}{annotation}\n", encoding="utf-8")
            try:
                check_roadmap_evidence(fixture)
            except AssertionError as error:
                require(
                    str(error).startswith("roadmap line 1: checked Nontechnical-User Acceptance"),
                    f"{USER_ACCEPTANCE}: unexpected refusal: {error}",
                )
            else:
                raise AssertionError(f"{USER_ACCEPTANCE}: accepted without an observation receipt")
        path.write_text(f"- [x] {task} evidence: [observation]({receipt})\n", encoding="utf-8")
        check_roadmap_evidence(fixture)


def check_checkbox_paragraphs() -> None:
    """Paragraph breaks retain an observation without borrowing evidence."""
    with TemporaryDirectory() as directory:
        root = Path(directory)
        roadmap = root / "docs" / "roadmap.md"
        roadmap.parent.mkdir()
        for blank in ("", "   "):
            for boundary in ("An unrelated paragraph.", "## A heading", "- Another list item"):
                text = (
                    "- [x] A checked component\n"
                    f"{blank}\n"
                    "      Nitro-verified: operator-observed, unpublished\n"
                    f"{blank}\n"
                    "      The observation keeps its original scope.\n"
                    f"{blank}\n"
                    f"{boundary}\n"
                    f"{blank}\n"
                    "- [x] Another component on Nitro: operator-observed, unpublished\n"
                )
                roadmap.write_text(text, encoding="utf-8")
                check_roadmap_evidence(root)
                roadmap.write_text(text.replace(UNPUBLISHED, "unqualified", 1), encoding="utf-8")
                try:
                    check_roadmap_evidence(root)
                except AssertionError as error:
                    require(
                        str(error).startswith("roadmap line 1: checked hardware claim"),
                        f"second-paragraph observation failed for an unrelated reason: {error}",
                    )
                else:
                    raise AssertionError("unqualified second-paragraph hardware claim was accepted")
                entries = checkbox_entries(text)
                require(
                    entries == [
                        (
                            1,
                            True,
                            "A checked component Nitro-verified: operator-observed, unpublished "
                            "The observation keeps its original scope.",
                        ),
                        (
                            9,
                            True,
                            "Another component on Nitro: operator-observed, unpublished",
                        ),
                    ],
                    f"checkbox paragraphs or entry boundaries changed: {entries!r}",
                )


def check_checkbox_fence_boundaries() -> None:
    """A fenced example cannot hide a task outside its list item or at EOF."""
    with TemporaryDirectory() as directory:
        root = Path(directory)
        roadmap = root / "docs" / "roadmap.md"
        roadmap.parent.mkdir()
        for text, expected in (
            ("- Parent\n\n      ~~~\n\n  - [x] Observed on Nitro\n\n- Following item\n",
             "roadmap line 5: checked hardware claim"),
            ("- [ ] a\n    ```\n- [x] gate on the Nitro\n", "roadmap line 3: checked hardware claim"),
            ("- [ ] a\n    ~~~\n\n- [x] gate on the Nitro\n", "roadmap line 4: checked hardware claim"),
            ("- [ ] a\n  - example\n  ```\n- [x] gate on the Nitro\n", "roadmap line 4: checked hardware claim"),
            ("```markdown\n- [x] gate on the Nitro\n", "roadmap line 1: unclosed code fence"),
            ("- [ ] a\n    ~~~\n    sample\n", "roadmap line 2: unclosed code fence"),
            ("* [X] ordinary gate\n", "roadmap line 1: unknown checkbox mark [X]"),
        ):
            roadmap.write_text(text, encoding="utf-8")
            try:
                check_roadmap_evidence(root)
            except AssertionError as error:
                require(str(error).startswith(expected), f"expected {expected!r}, got {error}")
            else:
                raise AssertionError(f"expected {expected!r}, but the roadmap was accepted")
        for example in (
            "- Parent\n\n  ~~~\n      ~~~\n  - [x] Observed on Nitro\n  ~~~\n\n- Following item\n",
            "-     Indented code\n\n    ~~~\n    - [x] Observed on Nitro\n    ~~~\n",
        ):
            roadmap.write_text(example, encoding="utf-8")
            check_roadmap_evidence(root)


def adr_status(path: Path) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    statuses = [line for line in lines if re.match(r"^(?:- )?Status:", line)]
    require(len(statuses) == 1, f"{path.name} has {len(statuses)} Status lines, not one")
    require(bool(lines) and lines[0].startswith("# ADR "), f"{path.name} lost its title")
    first = next((line for line in lines[1:] if line.strip()), "")
    require(first == statuses[0], f"{path.name}: the Status line is not right below the title")
    match = ADR_STATUS.match(first)
    require(match is not None, f"{path.name}: unrecognized status line {first!r}")
    return match[1]


def adr_index_entries(text: str) -> dict[str, str]:
    """File name -> description of every numbered entry in the ADR index."""
    entries: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        match = re.match(r"^\d+\. \[`([^`]+)`\]\(\1\)(.*)$", line)
        if match:
            require(match[1] not in entries, f"ADR index lists {match[1]} twice")
            current = entries[match[1]] = [match[2].strip()]
        elif current is not None and line.startswith("    ") and line.strip():
            current.append(line.strip())
        else:
            current = None
    return {name: " ".join(parts).lstrip("— ").strip() for name, parts in entries.items()}


def check_adr_status(root: Path) -> None:
    adr = root / "docs" / "adr"
    index = adr_index_entries((adr / "README.md").read_text(encoding="utf-8"))
    for name in STATUS_SCOPED_ADRS:
        status = adr_status(adr / name)
        require(name in index, f"ADR index omits {name}")
        require(
            index[name].startswith(f"{status}: "),
            f"ADR index entry of {name} does not open with its status {status!r}",
        )


V1_HOST = "playbooks/v1-host.yml"
GRAPHICAL_UPDATE = "#### Installed with the graphical installer"
TERMINAL_UPDATE = "#### Installed from the terminal"
CONVERGENCE = [
    ["ansible-playbook", "-K", V1_HOST, "--check", "--diff"],
    ["ansible-playbook", "-K", V1_HOST],
    ["ansible-playbook", "-K", V1_HOST],
]
CONTROL_OPERATORS = {"|", "|&", ";", "&&", "||", "&", ">", ">>", "<", "(", ")"}
FENCE = re.compile(r"^(`{3,})(\S*)\s*$")
HEADING = re.compile(r"^(#{1,6}) ")


def markdown_section(path: Path, heading: str) -> list[str]:
    """Lines under one unique heading, up to the next heading of its level.

    Fenced code is skipped while looking for headings, so a shell comment
    inside a block never ends a section.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    heading_match = HEADING.match(heading)
    require(heading_match is not None, f"not a Markdown heading: {heading!r}")
    level = len(heading_match[1])
    starts: list[int] = []
    fence = ""
    for number, line in enumerate(lines):
        match = FENCE.match(line)
        if match and (not fence or match[1] == fence):
            fence = "" if fence else match[1]
            continue
        if not fence and line == heading:
            starts.append(number)
    require(len(starts) == 1, f"{path.name}: heading {heading!r} occurs {len(starts)} times")
    body: list[str] = []
    fence = ""
    for line in lines[starts[0] + 1:]:
        match = FENCE.match(line)
        if match and (not fence or match[1] == fence):
            fence = "" if fence else match[1]
        elif not fence:
            found = HEADING.match(line)
            if found and len(found[1]) <= level:
                break
        body.append(line)
    return body


def bash_blocks(lines: list[str]) -> list[str]:
    blocks: list[str] = []
    current: list[str] | None = None
    fence = ""
    for line in lines:
        match = FENCE.match(line)
        if current is None and match:
            fence = match[1]
            current = [] if match[2] == "bash" else None
            if current is None:
                fence = ""
            continue
        if current is not None and match and match[1] == fence and not match[2]:
            blocks.append("\n".join(current))
            current = None
            continue
        if current is not None:
            current.append(line)
    require(current is None, "unterminated bash block")
    return blocks


def ansible_commands(block: str) -> list[list[str]]:
    """argv of every ansible-playbook command, cut at its first operator."""
    commands: list[list[str]] = []
    for logical in block.replace("\\\n", " ").splitlines():
        lexer = shlex.shlex(logical, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        argv: list[str] = []
        for token in lexer:
            if token in CONTROL_OPERATORS:
                break
            argv.append(token)
        if argv and argv[0] == "ansible-playbook":
            commands.append(argv)
    return commands


def section_commands(path: Path, heading: str) -> list[list[str]]:
    blocks = bash_blocks(markdown_section(path, heading))
    require(bool(blocks), f"{path.name}: {heading!r} has no bash block")
    return ansible_commands(blocks[0])


def check_v1_host_commands(root: Path) -> None:
    """Check/diff, first and second apply all name the v1 host target.

    The commands of README.md are run, not read: check_readme_routes().
    """
    playbook_map = root / "docs" / "playbooks.md"
    release = root / "docs" / "release-evidence.md"
    for path, heading, expected in (
        (playbook_map, "### `playbooks/v1-host.yml`", CONVERGENCE),
        (release, "## 5. Host convergence", CONVERGENCE),
    ):
        actual = section_commands(path, heading)
        require(
            actual == expected,
            f"{path.name} {heading!r}: release host commands are {actual!r}, not {expected!r}",
        )
    convergence = "\n".join(markdown_section(release, "## 5. Host convergence"))
    for recap in ("changed=0", "failed=0", "unreachable=0"):
        require(recap in convergence, f"release host convergence no longer requires {recap}")
    # The component and recovery targets stay documented.
    lab = section_commands(playbook_map, "### `playbooks/lab.yml`")
    require(
        lab == [[argv[0], argv[1], "playbooks/lab.yml", *argv[3:]] for argv in CONVERGENCE],
        f"playbooks.md lost the lab.yml component commands: {lab!r}",
    )
    narrow = {
        match[1]
        for line in markdown_section(playbook_map, "## Narrow host reconciliation")
        if (match := re.match(r"^- `([^`]+\.yml)`", line))
    }
    for component in (
        "host-desktop-sway.yml",
        "looking-glass.yml",
        "host-desktop-hyprland.yml",
        "host-sleep-guard.yml",
    ):
        require(component in narrow, f"playbooks.md no longer lists {component}")


def check_v1_host_command_parsing() -> None:
    """Drift in only one apply is seen; prose and comments are not commands."""
    with TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "docs").mkdir()
        apply = f"ansible-playbook -K {V1_HOST}"
        block = (
            "```bash\n"
            "# ansible-playbook -K playbooks/lab.yml\n"
            f"{apply} --check --diff \\\n  |& tee check.log\n"
            f"{apply} |& tee first.log\n"
            f"{apply}   # must end with changed=0\n"
            "```\n"
        )
        lab = block.replace(V1_HOST, "playbooks/lab.yml")
        narrow = "".join(
            f"- `{name}` — component.\n"
            for name in (
                "host-desktop-sway.yml",
                "looking-glass.yml",
                "host-desktop-hyprland.yml",
                "host-sleep-guard.yml",
            )
        )
        release = (
            "## 5. Host convergence\n\nchanged=0, failed=0 and unreachable=0.\n\n" + block
        )
        (root / "docs" / "playbooks.md").write_text(
            f"### `playbooks/v1-host.yml`\n\n{block}\n### `playbooks/lab.yml`\n\n{lab}\n"
            f"## Narrow host reconciliation\n\n{narrow}",
            encoding="utf-8",
        )
        (root / "docs" / "release-evidence.md").write_text(release, encoding="utf-8")
        check_v1_host_commands(root)
        second = release.replace(f"{apply} |& tee first.log\n{apply}", (
            f"{apply} |& tee first.log\nansible-playbook -K playbooks/lab.yml"
        ))
        require(second != release, "fixture did not drift the second apply")
        (root / "docs" / "release-evidence.md").write_text(second, encoding="utf-8")
        try:
            check_v1_host_commands(root)
        except AssertionError as error:
            require("release-evidence.md" in str(error), f"unexpected refusal: {error}")
        else:
            raise AssertionError("a second release apply of lab.yml was accepted")


def declared_status(path: Path) -> str | None:
    """The status a numbered ADR declares, lower case, or None without one.

    A record without a Status line is neither proposed nor accepted. A
    second Status line, one that is not right below the title, or a status
    word other than proposed or accepted is a refusal. An unrecognized
    Status header below the title cannot silently become a legacy record.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    first = next((line for line in lines[1:] if line.strip()), "")
    require(
        "status" not in first.lower() or STATUS_LINE.match(first) is not None,
        f"{path.name}: unrecognized status line {first!r}",
    )
    statuses = [line for line in lines if STATUS_LINE.match(line)]
    if not statuses:
        return None
    require(len(statuses) == 1, f"{path.name} has {len(statuses)} Status lines, not one")
    require(bool(lines) and lines[0].startswith("# ADR "), f"{path.name} lost its title")
    require(first == statuses[0], f"{path.name}: the Status line is not right below the title")
    match = DECLARED_STATUS.match(first)
    require(match is not None, f"{path.name}: unrecognized status line {first!r}")
    return match["status"].lower()


def adr_records(adr: Path) -> dict[str, Path]:
    """File name -> path of every numbered ADR record, numbers unique."""
    records: dict[str, Path] = {}
    numbers: dict[str, str] = {}
    for path in sorted(adr.iterdir()):
        if not (re.match(r"^\d{4}-", path.name) and path.name.endswith(".md")):
            continue
        match = ADR_RECORD.match(path.name)
        require(match is not None, f"{path.name} is not a well-formed ADR file name")
        require(
            path.is_file() and not path.is_symlink(),
            f"{path.name} is not a regular ADR file",
        )
        number = match["number"]
        require(number not in numbers, f"ADR {number} is both {numbers.get(number)} and {path.name}")
        numbers[number] = path.name
        records[path.name] = path
    return records


def inventory_lines(text: str) -> list[tuple[int, str]]:
    """(line number, line) of the proposal inventory section of the index."""
    lines = text.splitlines()
    starts = [index for index, line in enumerate(lines) if line == INVENTORY_HEADING]
    require(
        len(starts) == 1,
        f"ADR index has {len(starts)} {INVENTORY_HEADING!r} sections, not one",
    )
    body: list[tuple[int, str]] = []
    for number, line in enumerate(lines[starts[0] + 1:], start=starts[0] + 2):
        if re.match(r"^#{1,2} ", line):
            break
        body.append((number, line))
    return body


def inventory_entries(text: str) -> dict[str, tuple[int, str, dict[str, str]]]:
    """Linked file -> (line, ADR number, fields) of every inventory entry.

    An entry is a top-level `- [ADR NNNN](file)` item followed directly by
    its `  - Field: text` items, each field continued by lines indented
    four spaces; a blank line ends the entry. Prose may precede the first
    entry. Any other top-level list item in the section, and any other line
    after the first entry, is malformed.
    """
    entries: dict[str, tuple[int, str, dict[str, list[str]]]] = {}
    fields: dict[str, list[str]] | None = None
    field: list[str] | None = None
    started = False
    for number, line in inventory_lines(text):
        malformed = f"ADR index line {number}: malformed proposal inventory line {line!r}"
        heading = INVENTORY_ENTRY.match(line)
        if heading:
            started = True
            name = heading["target"]
            require(name not in entries, f"proposal inventory lists {name} twice")
            fields = {}
            field = None
            entries[name] = (number, heading["number"], fields)
            continue
        require(not line.startswith("- "), malformed)
        if not started:
            continue
        if not line.strip():
            fields = field = None
            continue
        item = INVENTORY_FIELD.match(line)
        if item and fields is not None:
            key = item["field"]
            require(key in INVENTORY_FIELDS, f"ADR index line {number}: unknown inventory field {key!r}")
            require(key not in fields, f"ADR index line {number}: inventory field {key} repeated")
            field = fields[key] = [item["text"].strip()]
            continue
        continued = line.startswith("    ") and not line.lstrip().startswith("- ")
        require(field is not None and continued, malformed)
        assert field is not None
        field.append(line.strip())
    return {
        name: (number, adr, {key: " ".join(parts).strip() for key, parts in values.items()})
        for name, (number, adr, values) in entries.items()
    }


def field_label(text: str, labels: tuple[str, ...], where: str, field: str) -> str:
    """The label a Built or Activation field opens with, before its description."""
    for label in sorted(labels, key=len, reverse=True):
        prefix = f"{label} — "
        if text.startswith(prefix) and text[len(prefix):].strip():
            return label
    raise AssertionError(
        f"{where}: {field} does not open with one of {', '.join(labels)} and a description"
    )


def source_refusal(root: Path, base: Path, raw: str) -> str | None:
    """Why an inventory source link is not an existing source file, or None."""
    if not raw or raw != raw.strip() or SCHEME.match(raw) or raw.startswith(("/", "#")):
        return "is not a relative path inside the repository"
    target = unquote(raw.split("#", 1)[0])
    if not target:
        return "is not a relative path inside the repository"
    resolved = (base / target).resolve()
    if not resolved.is_relative_to(root):
        return "escapes the repository"
    if not resolved.is_file():
        return "is not an existing file"
    relative = resolved.relative_to(root)
    if relative.parts[0] == "docs" or any(part.startswith(".") for part in relative.parts):
        return "is not a source or verification file"
    return None


def check_proposal_inventory(root: Path) -> None:
    root = root.resolve()
    adr = root / "docs" / "adr"
    records = adr_records(adr)
    proposed = {name for name, path in records.items() if declared_status(path) == "proposed"}
    text = (adr / "README.md").read_text(encoding="utf-8")
    navigation = adr_index_entries(text)
    for name in records:
        require(name in navigation, f"ADR index navigation omits {name}")
    entries = inventory_entries(text)
    for name, (line, number, fields) in entries.items():
        where = f"proposal inventory entry {name} (ADR index line {line})"
        record = ADR_RECORD.match(name)
        require(record is not None, f"{where}: the link is not a numbered ADR file name")
        assert record is not None
        require(name in records, f"{where}: the linked record does not exist")
        require(record["number"] == number, f"{where} links ADR {number} to a different record")
        require(name in proposed, f"proposal inventory lists {name}, whose Status is not proposed")
        for key in INVENTORY_FIELDS:
            require(key in fields, f"{where} lacks {key}")
            require(bool(fields[key]), f"{where} has an empty {key}")
        require(
            re.match(r"proposed\b", fields["Decision"], re.IGNORECASE) is not None,
            f"{where}: Decision does not say proposed",
        )
        built = field_label(fields["Built"], BUILT_LABELS, where, "Built")
        active = field_label(fields["Activation"], ACTIVATION_LABELS, where, "Activation")
        require(
            (built == "none") == (active == "none"),
            f"{where}: Built {built!r} and Activation {active!r} disagree",
        )
        links = MARKDOWN_LINK.findall(fields["Source"])
        if fields["Source"] == "none":
            require(built == "none", f"{where}: a {built} build names no source")
        else:
            require(built != "none", f"{where}: nothing is built, so Source must be none")
            require(bool(links), f"{where}: Source is neither none nor source links")
        for raw in links:
            refusal = source_refusal(root, adr, raw)
            require(refusal is None, f"{where}: source link {raw!r} {refusal}")
    for name in sorted(proposed - entries.keys()):
        raise AssertionError(f"proposal inventory omits {name}")


def check_inventory_fixtures() -> None:
    """The inventory check accepts harmless edits and refuses each break."""
    entries = inventory_entries((DOCS / "adr" / "README.md").read_text(encoding="utf-8"))
    sources = sorted(
        {raw for _, _, fields in entries.values() for raw in MARKDOWN_LINK.findall(fields["Source"])}
    )
    with TemporaryDirectory() as directory:
        scratch = Path(directory).resolve()
        (scratch / "outside.py").write_text("", encoding="utf-8")
        root = scratch / "repo"
        adr = root / "docs" / "adr"

        def reset() -> None:
            if root.exists():
                shutil.rmtree(root)
            shutil.copytree(DOCS / "adr", adr)
            for raw in [*sources, "../../.github/workflows/ci.yml"]:
                relative = (DOCS / "adr" / unquote(raw.split("#", 1)[0])).resolve().relative_to(ROOT)
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / relative, root / relative)

        def edit(name: str, old: str, new: str) -> None:
            path = adr / name
            text = path.read_text(encoding="utf-8")
            require(old in text, f"fixture anchor {old!r} is missing from {name}")
            path.write_text(text.replace(old, new, 1), encoding="utf-8")

        def block(name: str) -> str:
            text = (adr / "README.md").read_text(encoding="utf-8")
            match = re.search(
                rf"^- \[ADR {name[:4]}\]\({re.escape(name)}\)\n(?:[^\n]+\n)*",
                text,
                re.MULTILINE,
            )
            require(match is not None, f"fixture entry {name} is missing")
            assert match is not None
            return match[0]

        def without(entry: str, key: str) -> str:
            kept: list[str] = []
            dropping = False
            for line in entry.splitlines(keepends=True):
                if line.startswith("  - "):
                    dropping = line.startswith(f"  - {key}: ")
                if not dropping:
                    kept.append(line)
            require(len(kept) < len(entry.splitlines()), f"fixture field {key} is missing")
            return "".join(kept)

        def accepts(label: str, *edits: tuple[str, str, str]) -> None:
            reset()
            for name, old, new in edits:
                edit(name, old, new)
            try:
                check_proposal_inventory(root)
            except AssertionError as error:
                raise AssertionError(f"inventory control {label} was refused: {error}") from None

        def refuses(label: str, expected: str, *edits: tuple[str, str, str]) -> None:
            reset()
            for name, old, new in edits:
                edit(name, old, new)
            try:
                check_proposal_inventory(root)
            except Exception as error:  # noqa: BLE001 - a crash is not the refusal
                require(
                    isinstance(error, AssertionError) and expected in str(error),
                    f"inventory mutation {label} failed for another reason: "
                    f"{type(error).__name__}: {error}",
                )
            else:
                raise AssertionError(f"inventory mutation {label} was accepted")

        def status_line(name: str) -> str:
            line = next(
                (line for line in (adr / name).read_text(encoding="utf-8").splitlines()
                 if STATUS_LINE.match(line)),
                None,
            )
            require(line is not None, f"fixture record {name} has no Status line")
            assert line is not None
            return line

        def recased(name: str, upper: bool) -> tuple[str, str, str]:
            line = status_line(name)
            match = DECLARED_STATUS.match(line)
            require(match is not None, f"fixture record {name} has no recognized Status")
            assert match is not None
            head = match[0].upper() if upper else match[0].lower()
            return (name, line, head + line[len(match[0]):])

        # Members are chosen from the tree, so accepting or adding a record
        # changes which ones are exercised, never whether the checks run.
        index = "README.md"
        reset()
        statuses = {name: declared_status(path) for name, path in adr_records(adr).items()}
        members = sorted(name for name, status in statuses.items() if status == "proposed")
        accepted = sorted(name for name, status in statuses.items() if status == "accepted")
        built = [name for name in members if entries[name][2]["Source"] != "none"]
        require(len(members) >= 2 and bool(accepted) and bool(built), "too few fixture records")
        target = built[-1]
        other = next(name for name in members if name != target)
        number = target[:4]
        heading = f"- [ADR {number}]({target})"
        target_entry = block(target)
        other_entry = block(other)
        source = MARKDOWN_LINK.search(target_entry.split("  - Source: ", 1)[1])
        require(source is not None, f"fixture entry {target} has no source link")
        assert source is not None

        target_status = status_line(target)
        recase = (recased(target, True), recased(other, False))

        def relinked(new: str) -> tuple[str, str, str]:
            return (index, target_entry, target_entry.replace(f"]({source[1]})", f"]({new})", 1))

        accepts("unchanged")
        accepts(
            "harmless wording",
            (index, f"{INVENTORY_HEADING}\n", f"{INVENTORY_HEADING}\n\nAn added paragraph.\n"),
            (index, "  - Prerequisites: ", "  - Prerequisites: Still open: "),
        )
        accepts("Status letter case", *recase)
        refuses("entry removed", f"proposal inventory omits {target}", (index, target_entry, ""))
        refuses(
            "entry duplicated",
            f"proposal inventory lists {target} twice",
            (index, other_entry, f"{other_entry}\n{target_entry}"),
        )
        refuses(
            "accepted record substituted",
            f"proposal inventory lists {accepted[0]}, whose Status is not proposed",
            (index, heading, f"- [ADR {accepted[0][:4]}]({accepted[0]})"),
        )
        refuses(
            "Status removed from a member",
            f"proposal inventory lists {target}, whose Status is not proposed",
            (target, f"{target_status}\n", ""),
        )
        refuses(
            "Status line duplicated",
            f"{target} has 2 Status lines, not one",
            (target, f"{target_status}\n", f"{target_status}\n\nStatus: accepted.\n"),
        )
        for malformed in ("**Status:** proposed.", "Status : proposed"):
            refuses(
                f"unrecognized Status {malformed!r}",
                f"{target}: unrecognized status line {malformed!r}",
                (target, target_status, malformed),
                (index, target_entry, ""),
            )
        refuses(
            "number mismatched",
            f"links ADR {other[:4]} to a different record",
            (index, heading, f"- [ADR {other[:4]}]({target})"),
        )
        refuses(
            "malformed entry",
            "malformed proposal inventory line",
            (index, heading, f"- [ADR {number[1:]}]({target})"),
        )
        refuses(
            "escaping record link",
            "the link is not a numbered ADR file name",
            (index, heading, f"- [ADR {number}](../adr/{target})"),
        )
        refuses(
            "navigation link removed",
            f"ADR index navigation omits {target}",
            (index, f"[`{target}`]({target})", f"`{target}`"),
        )
        for key in INVENTORY_FIELDS:
            refuses(f"{key} removed", f"lacks {key}", (index, target_entry, without(target_entry, key)))
        refuses(
            "Decision accepted",
            "Decision does not say proposed",
            (index, target_entry, re.sub(
                r"  - Decision: [^\n]+", "  - Decision: accepted; the record remains proposed.",
                target_entry, count=1,
            )),
        )
        refuses(
            "unknown Built label",
            "Built does not open with one of",
            (index, target_entry, target_entry.replace("  - Built: ", "  - Built: complete, ", 1)),
        )
        refuses(
            "build without source",
            "build names no source",
            (index, target_entry, re.sub(r"  - Source: .*\n(?:    .*\n)*", "  - Source: none\n", target_entry)),
        )
        refuses("source missing", "is not an existing file", relinked("../../tools/no-such-source.py"))
        refuses("source escaping", "escapes the repository", relinked("../../../outside.py"))
        refuses(
            "source absolute",
            "is not a relative path inside the repository",
            relinked(str(scratch / "outside.py")),
        )
        refuses("source is documentation", "is not a source or verification file", relinked(other))
        refuses(
            "source is hidden",
            "is not a source or verification file",
            relinked("../../.github/workflows/ci.yml"),
        )


def check_v1_qualification_review(root: Path) -> None:
    """Check the runbook's section links and decision table."""
    runbook = root / "docs" / "release-evidence.md"
    section = markdown_section(runbook, "## 9. Qualify V1")
    roadmap_links = [
        target
        for target in MARKDOWN_LINK.findall("\n".join(section))
        if target.startswith("roadmap.md#")
    ]
    section_links = [f"roadmap.md#{name.lower().replace(' ', '-')}" for name in V1_ROADMAP_SECTIONS]
    preserved_links = [
        "roadmap.md#8-vm-lifecycle-and-control-center-m10-m11",
        "roadmap.md#11-visual-provenance-and-trust-model",
    ]
    require(roadmap_links == section_links + preserved_links,
            "V1 qualification must reference each roadmap section and both preserved milestones once")
    decisions: dict[tuple[str, ...], str] = {}
    for line in section:
        cells = tuple(cell.strip() for cell in line.strip("|").split("|"))
        if line.startswith("|") and cells[0] in ("Sealed", "Pending"):
            require(len(cells) == 5, f"invalid V1 qualification decision: {line}")
            *inputs, outcome = cells
            key = tuple(inputs)
            require(key not in decisions, f"ambiguous V1 qualification decision: {key}")
            decisions[key] = outcome
    expected_decisions = {
        ("Sealed", "Complete", "Complete", "Recorded"): "Qualified",
        ("Sealed", "Complete", "Complete", "Pending"): "Pending",
        ("Sealed", "Complete", "Any gate pending", "Any state"): "Pending",
        ("Sealed", "Any section pending", "Any state", "Any state"): "Pending",
        ("Pending", "Any state", "Any state", "Any state"): "Pending",
    }
    require(len(decisions) == len(expected_decisions), "V1 qualification review needs five decision rows")
    for key, expected in expected_decisions.items():
        require(
            decisions.get(key) == expected,
            f"V1 qualification with {', '.join(key)} must be {expected}",
        )


def qualification_fields(lines: list[str], names: tuple[str, ...], refusal: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in lines:
        match = re.fullmatch(r"- ([^:]+): (\S(?:.*\S)?)", line)
        require(match is not None and match[1] not in fields, refusal)
        fields[match[1]] = match[2]
    require(fields.keys() == set(names), refusal)
    return fields


def check_v1_qualification_receipt(root: Path, raw: str, where: str) -> None:
    """Verify the record's structure. The operator reviews its underlying evidence."""
    relative = Path(unquote(raw.split("#", 1)[0]))
    path = root / "docs" / relative
    require(len(relative.parts) == 1 and not path.is_symlink(),
            f"{where}: qualification receipt must name a direct file in docs/")
    try:
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, UnicodeError) as error:
        raise AssertionError(f"{where}: unreadable V1 qualification receipt {raw!r}") from error
    require(lines[:1] == ["# V1 qualification receipt"], f"{where}: expected a V1 qualification receipt")
    heading = "## Checklist evidence index"
    require(lines.count(heading) == 1, f"{where}: expected one checklist evidence index")
    index = lines.index(heading)
    repos = ("hyperlab-ansible commit", "arch-bootstrap commit")
    receipts = ("Nitro v3 receipt SHA-256", "Predator v3 receipt SHA-256")
    fields = qualification_fields(
        lines[1:index], repos + receipts,
        f"{where}: expected Nitro and Predator v3 receipt digests and both frozen commits",
    )
    require(all(re.fullmatch(r"[a-f0-9]{40}", fields[name]) for name in repos),
            f"{where}: expected frozen hyperlab-ansible and arch-bootstrap commits")
    require(all(re.fullmatch(r"[a-f0-9]{64}", fields[name]) for name in receipts),
            f"{where}: expected Nitro and Predator v3 receipt digests")
    require(fields[receipts[0]] != fields[receipts[1]], f"{where}: v3 receipt digests must be distinct")
    qualification_fields(
        lines[index + 1:], (*V1_ROADMAP_SECTIONS, PRESERVED_SFERE),
        f"{where}: expected an evidence index for every V1 checklist group",
    )


def check_v1_qualification_roadmap(root: Path) -> None:
    """Keep approved gates present and require their evidence for qualification."""
    text = (root / "docs" / "roadmap.md").read_text(encoding="utf-8")
    entries = checkbox_entries(text)
    sections = v1_roadmap_sections(text, entries)
    labels: dict[str, list[tuple[int, bool, str]]] = {}
    for entry in entries:
        if match := BOLD_TASK_LABEL.match(entry[2]):
            labels.setdefault(match[1], []).append(entry)
    for section, required_labels in V1_ROADMAP_GATES.items():
        for label in required_labels:
            matches = labels.get(label, [])
            require(len(matches) == 1, f"roadmap: expected one {label} gate, found {len(matches)}")
            require(matches[0] in sections[section], f"roadmap: {label} must be in {section}")
    preserved = {}
    for label in PRESERVED_SFERE_GATES:
        matches = [entry for entry in entries if entry[2].startswith(label)]
        require(len(matches) == 1, f"roadmap: expected one preserved gate {label}, found {len(matches)}")
        preserved[label] = matches[0]
    gates = {}
    for label in ("v3 campaign acceptance", "V1 qualification review"):
        matches = [entry for entry in entries if entry[2].startswith(f"{label}.")]
        require(len(matches) == 1, f"roadmap: expected one {label} gate, found {len(matches)}")
        gates[label] = matches[0]
    number, checked, review = gates["V1 qualification review"]
    if not checked:
        return
    where = f"roadmap line {number}: checked V1 qualification review"
    require(gates["v3 campaign acceptance"][1], f"{where}: v3 campaign acceptance is pending")
    for section, tasks in sections.items():
        for gate_number, complete, _ in tasks:
            require(complete, f"{where}: pending gate in {section} at line {gate_number}")
    for label, (gate_number, complete, _) in preserved.items():
        require(complete, f"{where}: pending preserved gate: {label} at line {gate_number}")
    targets = receipt_targets(root, number, review)
    require(len(targets) == 1, f"{where} requires exactly one evidence: receipt")
    check_v1_qualification_receipt(root, targets[0], where)


def check_v1_qualification_fixtures() -> None:
    """Exercise the roadmap marks and the qualification receipt independently."""
    with TemporaryDirectory() as directory:
        root = Path(directory)
        roadmap = root / "docs" / "roadmap.md"
        roadmap.parent.mkdir()
        receipt = roadmap.parent / "fixture-acceptance.md"
        historical = "nitro-arch-dev-vfio-acceptance-2026-08-31.md"
        shutil.copyfile(ROOT / "docs" / historical, roadmap.parent / historical)
        index = "\n".join(
            f"- {section}: fixture evidence register" for section in (*V1_ROADMAP_SECTIONS, PRESERVED_SFERE)
        )
        record = (
            "# V1 qualification receipt\n\n"
            f"- hyperlab-ansible commit: {'a' * 40}\n"
            f"- arch-bootstrap commit: {'b' * 40}\n"
            f"- Nitro v3 receipt SHA-256: {'c' * 64}\n"
            f"- Predator v3 receipt SHA-256: {'d' * 64}\n\n"
            f"## Checklist evidence index\n\n{index}\n"
        )
        receipt.write_text(record, encoding="utf-8")
        campaign = "- [x] v3 campaign acceptance. Both fixtures complete."
        review = f"- [x] V1 qualification review. evidence: [receipt]({receipt.name})"
        lines = [f"- [x] {label}. Evidence reviewed." for label in PRESERVED_SFERE_GATES]
        lines.extend(("", "### 14. Release", "", campaign, review))
        for section, labels in V1_ROADMAP_GATES.items():
            lines.extend(("", f"#### {section}", "", "~~~markdown", f"#### {section}", "~~~", ""))
            lines.extend(f"- [x] **{label}.** Verified." for label in labels)
        complete = "\n".join(lines) + "\n"

        def refuses(label: str, fixture: str, expected: str) -> None:
            roadmap.write_text(fixture, encoding="utf-8")
            try:
                check_v1_qualification_roadmap(root)
            except AssertionError as error:
                require(expected in str(error), f"{label}: unexpected qualification refusal: {error}")
            else:
                raise AssertionError(f"{label}: checked V1 qualification was accepted")

        pending_campaign = complete.replace(campaign, campaign.replace("[x]", "[ ]"))
        pending = complete.replace("- [x]", "- [ ]")
        open_review = "- [ ] V1 qualification review."
        roadmap.write_text(pending.replace(review.replace("[x]", "[ ]"), open_review), encoding="utf-8")
        check_v1_qualification_roadmap(root)
        roadmap.write_text(complete, encoding="utf-8")
        check_v1_qualification_roadmap(root)
        refuses("review only", pending.replace(review.replace("[x]", "[ ]"), open_review.replace("[ ]", "[x]")),
                "v3 campaign acceptance is pending")
        refuses("campaign pending", pending_campaign, "v3 campaign acceptance is pending")
        for section, labels in V1_ROADMAP_GATES.items():
            first = f"- [x] **{labels[0]}.**"
            refuses(section, complete.replace(first, first.replace("[x]", "[ ]")), f"pending gate in {section}")
        for label in PRESERVED_SFERE_GATES:
            gate = f"- [x] {label}. Evidence reviewed.\n"
            refuses(label, complete.replace(gate, gate.replace("[x]", "[ ]")), f"pending preserved gate: {label}")
            refuses(label, complete.replace(gate, ""), f"expected one preserved gate {label}")
        user_gate = f"- [x] **{USER_ACCEPTANCE}.** Verified.\n"
        without_user_gate = complete.replace(user_gate, "")
        refuses("gate removed", without_user_gate, f"expected one {USER_ACCEPTANCE} gate")
        refuses("gate moved", without_user_gate + user_gate, f"{USER_ACCEPTANCE} must be in {V1_ROADMAP_SECTIONS[0]}")
        refuses("gate duplicated", complete + user_gate.replace("Verified.", "Another observation."),
                f"expected one {USER_ACCEPTANCE} gate")
        refuses("no receipt", complete.replace(review, open_review.replace("[ ]", "[x]")),
                "requires exactly one evidence: receipt")
        refuses("duplicate receipt link", complete.replace(review, f"{review} evidence: [again]({receipt.name})"),
                "requires exactly one evidence: receipt")
        refuses("missing target", complete.replace(receipt.name, "missing-acceptance.md"), "is not an existing file")
        refuses("historical target", complete.replace(receipt.name, historical), "expected a V1 qualification receipt")
        redirect = receipt.with_name("redirected-acceptance.md")
        redirect.symlink_to(receipt.name)
        refuses("redirected receipt", complete.replace(receipt.name, redirect.name), "must name a direct file")
        receipt.write_bytes(b"\xff")
        refuses("unreadable receipt", complete, "unreadable V1 qualification receipt")
        for label, broken, expected in (
            ("missing Predator reference", re.sub(r"^- Predator .*\n", "", record, flags=re.MULTILINE),
             "expected Nitro and Predator v3 receipt digests"),
            ("duplicate campaign reference", record.replace("d" * 64, "c" * 64),
             "v3 receipt digests must be distinct"),
            ("invalid commit", record.replace("a" * 40, "fixture"),
             "expected frozen hyperlab-ansible and arch-bootstrap commits"),
            ("missing checklist evidence", record.replace(f"- {PRESERVED_SFERE}: fixture evidence register\n", ""),
             "expected an evidence index for every V1 checklist group"),
        ):
            receipt.write_text(broken, encoding="utf-8")
            refuses(label, complete, expected)
        receipt.write_text(record, encoding="utf-8")
        roadmap.write_text(complete, encoding="utf-8")
        check_v1_qualification_roadmap(root)


def check_v3_release_runbook(root: Path) -> None:
    """Parse the documented argv and execute the complete synthetic rehearsal."""
    import hashlib
    import json
    import os
    import subprocess
    from release_acceptance_contract import REVIEWED_V3_EVIDENCE

    path = root / "docs/release-evidence.md"
    blocks = bash_blocks(path.read_text().splitlines())
    operations: set[str] = set()
    for block in blocks:
        heredoc = False
        for line in block.replace("\\\n", " ").splitlines():
            if heredoc:
                if line == "PY":
                    heredoc = False
                continue
            argv = shlex.split(line, comments=True)
            if argv[:1] == ["if"]:
                argv = argv[1:]
            if "<<'PY'" in line:
                heredoc = True
            if len(argv) < 2 or argv[1] not in ("tools/release_acceptance.py", "tools/release_probe.py"):
                continue
            require(argv[:4] == ["python", argv[1], "--manifest", "release/acceptance.v3.yml"],
                    f"release runbook command does not select v3: {argv!r}")
            operations.add(argv[4])
    require(operations == {"plan", "scaffold", "repository-proof", "payload", "storage",
                           "idempotence", "record", "status", "seal"},
            f"release runbook omits an executable operation: {operations!r}")
    section = markdown_section(path, "## 3. Run the gates in order")
    text = "\n".join(section)
    order = re.findall(r"^```text\n(.*?)\n```", text, re.MULTILINE | re.DOTALL)
    require(len(order) == 1 and order[0].splitlines() == list(REVIEWED_V3_EVIDENCE),
            "release runbook gate order differs from the reviewed v1 scope")
    rehearsal = bash_blocks(markdown_section(path, "## Synthetic fixture rehearsal"))
    require(len(rehearsal) == 1, "release runbook needs one complete fixture block")
    with TemporaryDirectory() as td:
        result = subprocess.run(["bash", "-c", rehearsal[0]],
                                cwd=root, text=True, capture_output=True, check=False,
                                env={**os.environ, "FIXTURE_DIR": td, "PYTHONDONTWRITEBYTECODE": "1"})
        require(result.returncode == 0, f"release runbook fixture failed: {result.stderr}")
        for profile in ("nitro-3060", "predator-3070"):
            fixture = Path(td) / profile
            plan = json.loads((fixture / "plan.json").read_text())
            evidence = json.loads((fixture / "evidence.json").read_text())
            receipt = json.loads((fixture / "receipt.json").read_text())
            require(plan["schema_version"] == evidence["schema_version"] == receipt["schema_version"] == 3,
                    "runbook rehearsal mixed schema versions")
            require(receipt["gate_ids"] == list(REVIEWED_V3_EVIDENCE), "runbook fixture omitted a gate")
            require(receipt["gate_count"] == 19 and receipt["result"] == "pass", "fixture receipt differs")
            for artifact, data in (("plan", plan), ("evidence", evidence)):
                canonical = (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode()
                require(receipt[f"{artifact}_sha256"] == hashlib.sha256(canonical).hexdigest(),
                        f"runbook receipt {artifact} hash differs")
            require(not (fixture / "pending-receipt.json").exists(), "pending fixture wrote a receipt")
            for gate in evidence["gates"]:
                classes = REVIEWED_V3_EVIDENCE[gate["id"]]
                require(set(gate["evidence"]) == {field for fields in classes.values() for field in fields},
                        f"runbook fixture field omission: {gate['id']}")
                for field in classes["booleans"]:
                    require(gate["evidence"][field] is True, f"runbook fixture untyped boolean: {field}")
    with TemporaryDirectory() as td:
        # Exercise a real record refusal, then detect any continued shell work.
        broken = rehearsal[0].replace('"--status", "pass"', '"--status", "pending"', 1)
        require(broken != rehearsal[0], "rehearsal record failure was not injected")
        require(broken.count('\nPY\n') == 1, "rehearsal needs one payload heredoc")
        broken = broken.replace('\nPY\n', '\nPY\n  touch "$FIXTURE_DIR/continued-after-failure"\n', 1)
        result = subprocess.run(["bash", "-c", broken], cwd=root, text=True, capture_output=True,
                                check=False, env={**os.environ, "FIXTURE_DIR": td,
                                                  "PYTHONDONTWRITEBYTECODE": "1"})
        require(result.returncode != 0 and "record" in result.stderr,
                "invalid rehearsal record did not fail")
        require(not (Path(td) / "continued-after-failure").exists(),
                "rehearsal continued after a refused record")
        require(not list(Path(td).glob("*/receipt*.json")), "failed rehearsal wrote receipts")


def check_changelog_days(text: str) -> None:
    """Every level-two heading is a real day with entries, but for the one that
    closes the list; nothing on the page can hide or imitate a day."""
    headings = re.findall(r"^ {0,3}##(?!#)(.*)$", text, re.MULTILINE)
    require(headings[-1:] == [EARLIER_WORK], f"the changelog does not end with '##{EARLIER_WORK}'")
    days = headings[:-1]
    for day in days:
        try:
            valid = day == f" {date.fromisoformat(day[1:]).isoformat()}"
        except ValueError:
            valid = False
        require(valid, f"changelog heading is not a day: {day!r}")
    require(bool(days) and days == sorted(set(days), reverse=True),
            "changelog days are missing, repeated or not newest first")
    for number, line in enumerate(text.splitlines(), start=1):
        require(re.match(r"\s*(?:=+|-+)\s*$", line) is None,
                f"changelog line {number} underlines a heading; write it with ##")
        require("<!--" not in line and re.match(r"\s*(?:`{3}|~{3})", line) is None,
                f"changelog line {number} hides text in a comment or a code block")
    # The union merge of .gitattributes can paste lines a page no longer has.
    daily, earlier = text.split(f"\n##{EARLIER_WORK}\n")
    intro, *sections = re.split(r"^## .*\n", daily, flags=re.MULTILINE)
    for line in intro.splitlines()[1:]:
        require(MARKDOWN_BLOCK.match(line.lstrip()) is None,
                f"the changelog's introduction holds more than paragraphs: {line!r}")
    for day, section in zip(days, sections, strict=True):
        entries = 0
        for line in section.splitlines():
            if line.startswith("- "):
                require(CHANGE.match(line) is not None,
                        f"changelog entry does not say what kind of change it is: {line!r}")
                entries += 1
            elif line.strip():
                require(entries > 0 and re.match(r"  \S", line) is not None
                        and MARKDOWN_BLOCK.match(line.strip()) is None,
                        f"changelog line under{day} is not part of an entry: {line!r}")
        require(entries > 0, f"changelog day{day} has no entry")
    require(len(earlier.splitlines()) <= EARLIER_LINES,
            f"the changelog's earlier work is over {EARLIER_LINES} lines")


def require_anchor(target: str) -> None:
    """The page has a heading that GitHub gives this anchor."""
    page, anchor = target.split("#")
    titles = re.findall(r"^#+ (.+)$", (ROOT / page).read_text(encoding="utf-8"), re.MULTILINE)
    slugs = [re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-") for title in titles]
    require(anchor in slugs, f"{page} lost the step {anchor}")


def check_first_run_account() -> None:
    """The terminal commands need the account and the settings file that the
    setup guide creates first."""
    section = markdown_section(README, "## Start here")
    start = "\n".join(section).split("```bash", 1)[0]
    require(ACCOUNT_STEP in visible_targets(start)[0],
            "README commands do not name the account step they need")
    require_anchor(ACCOUNT_STEP)


LOCAL_IDENTITY = "group_vars/all/zz-local-identity.yml"
# What each route of README.md works in, and whose settings it must use.
README_ROUTES = (
    ("## Start here", "hyperlab-ansible", ".config/hyperlab/host.yml", False),
    (GRAPHICAL_UPDATE, "Custosphera", f"Custosphera/{LOCAL_IDENTITY}", True),
    (TERMINAL_UPDATE, "hyperlab-ansible", ".config/hyperlab/host.yml", True),
)
# Stands in for git and ansible-playbook. It records what it was really given,
# the settings that decide the account included, and fails at the named step.
RECORDER = r"""
import json, os, sys
from pathlib import Path

program, argv = Path(sys.argv[0]).name, sys.argv[1:]
extra = [argv[i + 1] for i, word in enumerate(argv[:-1]) if word == "-e"]
settings = Path(extra[-1][1:]) if extra else Path("%(identity)s")
playbook = next((Path(word) for word in argv if word.startswith("playbooks/")), None)
if program == "git":
    step = "pull" if argv[:1] == ["pull"] else "git"
elif playbook is None or not playbook.is_file():
    step = "no playbook"
else:
    step = {"preflight.yml": "preflight"}.get(playbook.name, "preview" if "--check" in argv else "apply")
with open(os.environ["RECORD"], "a", encoding="utf-8") as record:
    json.dump({"step": step, "argv": [program, *argv], "folder": os.getcwd(),
               "settings": settings.read_text() if program != "git" and settings.is_file() else None}, record)
    record.write("\n")
sys.exit(step == os.environ["FAIL"] or step == "no playbook" or bool(extra) and not settings.is_file())
""" % {"identity": LOCAL_IDENTITY}


def run_route(blocks: list[str], folder: str, *, missing: str = "", fail: str = "") -> tuple[int, list[dict]]:
    """Run blocks in one bash, as pasted into a terminal opened in another checkout.

    The home has both checkouts and both settings files, each with its own
    content, so a wrong one is seen. Nothing but the stand-ins and ls is in PATH.
    """
    with TemporaryDirectory() as directory:
        home = Path(directory).resolve() / "home"
        for checkout in ("elsewhere", "hyperlab-ansible", "Custosphera"):
            for name in ("playbooks/preflight.yml", "playbooks/v1-host.yml", LOCAL_IDENTITY):
                path = home / checkout / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(f"from {checkout}/{name}", encoding="utf-8")
        for name in (".config/hyperlab/host.yml", "other.yml"):
            path = home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"from {name}", encoding="utf-8")
        if missing:
            path = home / missing
            path.rename(path.with_name("moved-away"))
        programs = home.parent / "bin"
        programs.mkdir()
        for name in ("git", "ansible-playbook"):
            (programs / name).write_text(f"#!{sys.executable} -I\n{RECORDER}", encoding="utf-8")
            (programs / name).chmod(0o755)
        listing = shutil.which("ls")
        require(listing is not None, "ls is needed to run the README commands")
        (programs / "ls").symlink_to(listing)
        record = home.parent / "record"
        record.touch()
        bash = shutil.which("bash")
        require(bash is not None, "bash is needed to run the README commands")
        result = subprocess.run(
            [bash, "--noprofile", "--norc", "-s"], input="\n".join([*blocks, ""]), text=True,
            cwd=home / "elsewhere", capture_output=True, check=False, timeout=60,
            env={"HOME": str(home), "PATH": str(programs), "RECORD": str(record), "FAIL": fail,
                 "LAB_VARS": str(home / "other.yml"), "LC_ALL": "C"})
        events = [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]
        for event in events:
            event["folder"] = event["folder"].removeprefix(f"{home}/")
            event["argv"] = [word.replace(f"@{home}/", "@~/") for word in event["argv"]]
        return result.returncode, events


def check_readme_route(readme: Path, heading: str, folder: str, settings: str, pulls: bool) -> None:
    """Each route previews, stops for the reader, then applies twice; what runs
    is the right checkout with the right settings, and a failure ends it."""
    section = markdown_section(readme, heading)
    if heading == "## Start here":
        section = section[:next(i for i, line in enumerate(section) if line.startswith("### "))]
    blocks = bash_blocks(section)
    require(len(blocks) == 2, f"README {heading!r} needs a preview and an apply, in two blocks")
    between = "\n".join(section).split("```")[2]
    require(re.search(r"\bstop\b", between, re.IGNORECASE) is not None,
            f"README {heading!r} does not ask the reader to check the preview before the apply")
    extra = ["-e", f"@~/{settings}"] if settings.startswith(".config") else []

    def step(name: str, *argv: str, loaded: bool = True) -> dict:
        return {"step": name, "argv": list(argv), "folder": folder,
                "settings": f"from {settings}" if loaded else None}

    pull = [step("pull", "git", "pull", "--ff-only", "origin", "main", loaded=False)] if pulls else []
    preflight = step("preflight", "ansible-playbook", "-K", "playbooks/preflight.yml", *extra)
    preview = step("preview", *CONVERGENCE[0], *extra)
    apply = step("apply", *CONVERGENCE[1], *extra)
    for name, block, expected in (
        ("preview", blocks[0], [*pull, preflight, preview]),
        ("apply", blocks[1], [preflight, apply, apply]),
    ):
        status, events = run_route([block], folder)
        require((status, events) == (0, expected),
                f"README {heading!r}: the {name} runs {events!r} (status {status}), not {expected!r}")
    # Both blocks pasted at once: what the apply needs, it checks itself.
    for missing, fail, expected in (
        (folder, "", []),
        (settings, "", None),
        ("", "preflight", [*pull, preflight, preflight]),
    ):
        status, events = run_route(blocks, folder, missing=missing, fail=fail)
        require(status != 0 and all(event["step"] != "apply" for event in events)
                and expected in (None, events),
                f"README {heading!r} without {missing or fail}: runs {events!r} (status {status})")
    # The preview block fails where its step fails, and the reader stops there.
    for fail, expected in (*((("pull", pull),) if pulls else ()), ("preview", [*pull, preflight, preview])):
        status, events = run_route(blocks[:1], folder, fail=fail)
        require(status != 0 and events == expected,
                f"README {heading!r} with a failed {fail}: runs {events!r} (status {status})")
    status, events = run_route(blocks[1:], folder, fail="apply")
    require(status != 0 and events == [preflight, apply],
            f"README {heading!r} with a failed first apply: runs {events!r} (status {status})")


def check_readme_routes(readme: Path) -> None:
    for route in README_ROUTES:
        check_readme_route(readme, *route)
    # A block with another label, or outside the routes, would run unchecked.
    fences = [line for line in readme.read_text(encoding="utf-8").splitlines() if TASK_FENCE.match(line)]
    require(fences == ["```bash", "```"] * (2 * len(README_ROUTES)),
            f"README has a code block that is not one of its routes' bash blocks: {fences!r}")


def check_readme_route_mutations() -> None:
    """Changes that read almost the same, and do something else, are seen."""
    text = README.read_text(encoding="utf-8")
    with TemporaryDirectory() as directory:
        page = Path(directory) / "README.md"
        export = 'export LAB_VARS="$HOME/.config/hyperlab/host.yml" &&\n'
        for name, old, new in (
            ("a literal file name", '"@$LAB_VARS"', "'@$LAB_VARS'"),
            ("the other checkout", "cd ~/Custosphera &&", "cd ~/hyperlab-ansible &&"),
            ("a second settings file", export, export + '  export LAB_VARS="$HOME/other.yml" &&\n'),
            ("a folder that is not required", "cd ~/hyperlab-ansible &&", "cd ~/hyperlab-ansible"),
            ("a preflight that is not required", 'playbooks/preflight.yml -e "@$LAB_VARS" &&',
             'playbooks/preflight.yml -e "@$LAB_VARS"'),
            ("an account file that is not required", f"{LOCAL_IDENTITY} &&", f"{LOCAL_IDENTITY}"),
        ):
            for count in range(text.count(old)):
                parts = text.split(old)
                before = old.join(parts[:count + 1])
                if before.count("```") % 2 == 0:
                    continue  # In the prose, not in a command.
                page.write_text(before + new + old.join(parts[count + 1:]), encoding="utf-8")
                try:
                    check_readme_routes(page)
                except AssertionError:
                    continue
                raise AssertionError(f"README commands with {name} ({count + 1}) were accepted")
            require(old in text, f"README commands no longer hold {old!r}")
        apply = "ansible-playbook -K playbooks/v1-host.yml"
        for name, opening, closing in (
            ("sh", "```sh", "```"), ("console", "```console", "```"), ("unlabelled", "```", "```"),
            ("tilde", "~~~bash", "~~~"), ("indented", "  ```bash", "  ```"),
        ):
            for heading in (GRAPHICAL_UPDATE, "## Find your way around"):
                # At the end of the section before this heading.
                extra = f"{opening}\n{apply}\n{closing}\n\n{heading}\n"
                page.write_text(text.replace(f"{heading}\n", extra, 1), encoding="utf-8")
                try:
                    check_readme_routes(page)
                except AssertionError:
                    continue
                raise AssertionError(f"README with an unchecked {name} block before {heading!r} was accepted")


def check_first_machine_route() -> None:
    """Isolation check, an image, the SSH key, then a Machine whose image is public."""
    links = visible_targets("\n".join(markdown_section(README, "## Start here")))[0]
    route = [link for link in links if link in FIRST_MACHINE_ROUTE or link.startswith("docs/first-machine.md")]
    require(route == list(FIRST_MACHINE_ROUTE),
            f"README leads to the first Machine through {route}, not {list(FIRST_MACHINE_ROUTE)}")
    for target in FIRST_MACHINE_ROUTE:
        require_anchor(target)


def png_size(data: bytes) -> tuple[int, int]:
    """Width and height of one complete RGB PNG; anything else is refused."""
    require(data.startswith(b"\x89PNG\r\n\x1a\n"), "is not a PNG")
    position, chunks = 8, []
    while position < len(data):
        head = data[position:position + 8]
        require(len(head) == 8, "ends inside a chunk")
        length, kind = struct.unpack(">I4s", head)
        body, check = data[position + 8:position + 8 + length], data[position + 8 + length:position + 12 + length]
        require(len(check) == 4 and zlib.crc32(kind + body) == int.from_bytes(check), "has a damaged chunk")
        chunks.append((kind, body))
        position += 12 + length
    kinds = [kind for kind, _ in chunks]
    require(kinds[:1] == [b"IHDR"] and kinds[-1:] == [b"IEND"], "is not a complete PNG")
    width, height, *layout = struct.unpack(">II5B", chunks[0][1])
    require(layout == [8, 2, 0, 0, 0], "is not a plain 8-bit RGB PNG")
    try:
        pixels = zlib.decompress(b"".join(body for kind, body in chunks if kind == b"IDAT"))
    except zlib.error as error:
        raise AssertionError(f"has damaged pixels: {error}") from error
    require(len(pixels) == height * (1 + 3 * width), "does not hold all its pixels")
    return width, height


def gif_pixels(data: bytes, code_size: int, count: int) -> bytes:
    """The palette indexes of one GIF frame (LZW, codes of growing width)."""
    clear, end = 1 << code_size, (1 << code_size) + 1
    roots = [bytes([value]) for value in range(clear)] + [b"", b""]
    table, width, previous = list(roots), code_size + 1, b""
    pixels: list[bytes] = []
    bits = held = 0
    for byte in data:
        bits |= byte << held
        held += 8
        while held >= width:
            code = bits & ((1 << width) - 1)
            bits >>= width
            held -= width
            if code == end:
                found = b"".join(pixels)
                require(len(found) == count, "does not hold all the pixels of a frame")
                return found
            if code == clear:
                table, width, previous = list(roots), code_size + 1, b""
                continue
            require(code < len(table) or (code == len(table) and previous != b""), "has a damaged frame")
            entry = table[code] if code < len(table) else previous + previous[:1]
            pixels.append(entry)
            if previous and len(table) < 4096:
                table.append(previous + entry[:1])
                if len(table) == 1 << width and width < 12:
                    width += 1
            previous = entry
    raise AssertionError("ends inside a frame")


def gif_pages(data: bytes) -> tuple[tuple[int, int], list[bytes]]:
    """The size of a complete GIF and what it shows after each frame."""
    require(data[:6] == b"GIF89a" and len(data) > 13, "is not a GIF")
    width, height, flags = struct.unpack("<HHB", data[6:11])
    require(bool(flags & 0x80), "has no palette")
    position = 13 + 3 * (2 << (flags & 7))
    canvas, transparent, pages = bytearray(width * height), -1, []

    def blocks() -> bytes:
        nonlocal position
        found = []
        while size := data[position]:
            found.append(data[position + 1:position + 1 + size])
            position += 1 + size
        position += 1
        return b"".join(found)

    try:
        while (mark := data[position]) != 0x3B:
            if mark == 0x21:
                label, position = data[position + 1], position + 2
                body = blocks()
                if label == 0xF9:
                    require(body[0] >> 2 & 7 in (0, 1), "does not keep a page under the next one")
                    transparent = body[3] if body[0] & 1 else -1
                continue
            require(mark == 0x2C, "has a damaged block")
            left, top, columns, rows, flags = struct.unpack("<4HB", data[position + 1:position + 10])
            require(flags & 0xC0 == 0, "has an interlaced frame or a second palette")
            require(left + columns <= width and top + rows <= height, "has a frame outside the picture")
            code_size, position = data[position + 10], position + 11
            pixels = gif_pixels(blocks(), code_size, columns * rows)
            for row in range(rows):
                start = (top + row) * width + left
                drawn = pixels[row * columns:(row + 1) * columns]
                canvas[start:start + columns] = bytes(
                    old if new == transparent else new
                    for new, old in zip(drawn, canvas[start:start + columns], strict=True))
            pages.append(bytes(canvas))
            transparent = -1
    except (IndexError, struct.error) as error:
        raise AssertionError("ends before its last block") from error
    require(position == len(data) - 1, "has bytes after its end")
    return (width, height), pages


def check_image(name: str, data: bytes) -> None:
    """machines.png is one whole page; tour.gif shows four different ones."""
    require(0 < len(data) < MEDIA_LIMIT, f"docs/media/{name} is empty or not under 600 KB")
    try:
        if name == "machines.png":
            require(png_size(data) == (1920, 1080), "is not 1920x1080")
            return
        size, pages = gif_pages(data)
        require(size == (1280, 720), "is not 1280x720")
        require(len(pages) == TOUR_PAGES, f"shows {len(pages)} pages, not {TOUR_PAGES}")
        for first, second in combinations(pages, 2):
            # Two pages share the bar and the background, never nearly all.
            changed = sum(map(ne, first, second))
            require(changed * 20 >= len(first), "shows the same page twice")
    except AssertionError as error:
        raise AssertionError(f"docs/media/{name} {error}") from error


def check_media(root: Path) -> None:
    """Every image in docs/media is whole, small and shown on one of the two index pages."""
    media = sorted((root / "docs/media").iterdir())
    require([path.name for path in media] == ["machines.png", "tour.gif"],
            "docs/media holds other files than tools/docs/refresh-media writes")
    shown = {
        (page.parent / target).resolve()
        for page in (root / "README.md", root / "docs/README.md")
        for target in visible_targets(page.read_text(encoding="utf-8"))[1]
    }
    for path in media:
        data = path.read_bytes()
        check_image(path.name, data)
        for broken in (b"", data[:1], data[:-1], data[: len(data) // 2], data.ljust(MEDIA_LIMIT, b"\0")):
            try:
                check_image(path.name, broken)
            except AssertionError:
                continue
            raise AssertionError(f"docs/media/{path.name} cut or filled to {len(broken)} bytes was accepted")
        require(path.resolve() in shown, f"docs/media/{path.name} is on neither index page")


class MediaCheckout:
    """A copy of refresh-media with stand-ins for the renderer and ffmpeg.

    The renderer writes each page's name as its image. The encoder takes only
    the four pages in the order of the tour, and writes SIZE bytes of FILL.
    """

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.root = directory / "checkout"
        self.media = self.root / "docs/media"
        self.programs = directory / "bin"
        for path in (self.root / "tools/docs", self.media, self.programs, directory / "outside"):
            path.mkdir(parents=True)
        shutil.copy2(ROOT / "tools/docs/refresh-media", self.root / "tools/docs/refresh-media")
        self.program(self.root / "tools/docs/capture-shell", (
            '[[ $1 == --demo ]] || exit 2\n'
            "for page in machines create workbench devices; do\n"
            '    printf "%s%s" "${page}" "${RUN-}" >"$2/demo-${page}-1920x1080.png" || exit 1\n'
            "done\n"))
        self.program(self.programs / "ffmpeg", (
            'while [[ $1 != -i ]]; do shift || exit 2; done\n'
            "index=0\n"
            "for page in machines create workbench devices; do\n"
            "    index=$((index + 1))\n"
            '    [[ $(<"${2/\\%d/${index}}") == "${page}${RUN-}" ]] || { echo "frame ${index} is not ${page}" >&2; exit 1; }\n'
            "done\n"
            '[[ ! -e ${2/\\%d/5} ]] || { echo "a fifth frame" >&2; exit 1; }\n'
            'head -c "${SIZE}" /dev/zero | tr "\\0" "${FILL}" >"${!#}"\n'))
        for name in ("machines.png", "tour.gif"):
            (self.media / name).write_text(f"old {name}", encoding="utf-8")

    @staticmethod
    def program(path: Path, body: str) -> None:
        path.write_text(f"#!/bin/bash\n{body}", encoding="utf-8")
        path.chmod(0o755)

    def start(self, size: int = 10, fill: str = "a", run: str = "") -> subprocess.Popen[str]:
        return subprocess.Popen(
            [str(self.root / "tools/docs/refresh-media")], text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=dict(os.environ, PATH=f"{self.programs}:{os.environ['PATH']}",
                     SIZE=str(size), FILL=fill, RUN=run))

    def files(self) -> dict[str, str | bytes]:
        """Everything in docs/media and beside the checkout; a link is its target."""
        return {
            str(path.relative_to(self.directory)): (
                f"-> {os.readlink(path)}" if path.is_symlink()
                else path.read_bytes() if path.is_file() else "folder")
            for folder in (self.media, self.directory / "outside")
            for path in sorted(folder.rglob("*"))
        }


def check_refresh_media() -> None:
    """refresh-media replaces both images, or neither, and nothing else.

    The renderer, ffmpeg and the failing install and mv are stand-ins: the
    real renders are proven by tests/documentation_capture_contract.py.
    """
    for case, size, replaced in (
        ("good images", MEDIA_LIMIT - 1, True),
        ("empty images", 0, False),
        (f"{MEDIA_LIMIT} bytes", MEDIA_LIMIT, False),
        ("a failed second install", 10, False),
        ("a failed second mv", 10, False),
        ("a stop at the second mv", 10, False),
        ("a redirected docs/media", 10, False),
        ("a redirected docs", 10, False),
        ("a redirected image", 10, False),
        ("a missing image", 10, False),
        ("an image redirected during the render", 10, False),
        ("files of somebody else", 10, True),
        ("files of somebody else and a failed second mv", 10, False),
        ("a failed first cp into docs/media", 10, False),
    ):
        with TemporaryDirectory() as directory:
            checkout = MediaCheckout(Path(directory))
            media, outside = checkout.media, checkout.directory / "outside"
            if " second " in case:
                tool = case.rsplit(" ", 1)[1]
                fault = "exit 1" if "failed" in case else "{ kill -TERM $PPID; exit 1; }"
                calls = checkout.directory / "calls"
                checkout.program(checkout.programs / tool, (
                    f'printf x >>"{calls}"\n'
                    f'[[ $(stat -c %s "{calls}") != 2 ]] || {fault}\n'
                    f'exec {shutil.which(tool)} "$@"\n'))
            if case.startswith("a failed first cp"):
                # The four frames and machines.png are copied before it.
                checkout.program(checkout.programs / "cp", (
                    '[[ ${!#} != */old/* ]] || exit 1\n'
                    f'exec {shutil.which("cp")} "$@"\n'))
            if case.startswith("a redirected"):
                link = {"docs/media": media, "docs": media.parent, "image": media / "tour.gif"}[case.split()[-1]]
                shutil.move(link, outside / link.name)
                link.symlink_to(outside / link.name)
            elif case == "a missing image":
                (media / "tour.gif").unlink()
            if case.endswith("during the render"):
                # The first look at the destination has already passed.
                (outside / "tour.gif").write_text("outside", encoding="utf-8")
                renderer = checkout.root / "tools/docs/capture-shell"
                checkout.program(renderer, renderer.read_text(encoding="utf-8").split("\n", 1)[1]
                                 + f'ln -sfn "{outside}/tour.gif" "{media}/tour.gif"\n')
            if "somebody else" in case or "first cp" in case:
                # What an older version, or another program, may have left.
                (media / ".machines.png.new").write_text("not ours", encoding="utf-8")
                (media / ".tour.gif.new").symlink_to(outside)
                (media / ".refresh.mine").mkdir()
                (media / ".refresh.mine/notes").write_text("not ours", encoding="utf-8")
                (outside / "tour.gif").write_text("outside", encoding="utf-8")
            before = checkout.files()
            process = checkout.start(size)
            _, errors = process.communicate(timeout=60)
            require((process.returncode == 0) is replaced, f"refresh-media with {case}: {errors}")
            expected = dict(before)
            if case.endswith("during the render"):
                expected["checkout/docs/media/tour.gif"] = f"-> {outside}/tour.gif"
            if replaced:
                expected |= {"checkout/docs/media/machines.png": b"machines",
                             "checkout/docs/media/tour.gif": b"a" * size}
            require(checkout.files() == expected, f"refresh-media with {case} left the wrong files")


def check_overlapping_refreshes() -> None:
    """A refresh that meets another one waits: the pair is always one run's."""
    with TemporaryDirectory() as directory:
        checkout = MediaCheckout(Path(directory))
        paused, resume = checkout.directory / "paused", checkout.directory / "resume"
        # Only the first run stops, between its two replacements.
        checkout.program(checkout.programs / "mv", (
            f'if [[ ${{RUN-}} == 1 && ${{!#}} == *tour.gif ]]; then\n    : >"{paused}"\n'
            f'    for (( wait = 0; wait < 600; wait++ )); do [[ -e "{resume}" ]] && break; sleep 0.1; done\nfi\n'
            f'exec {shutil.which("mv")} "$@"\n'))
        first = checkout.start(fill="a", run="1")
        second = None
        try:
            for _ in range(600):
                if paused.exists() or first.poll() is not None:
                    break
                time.sleep(0.05)
            require(paused.exists(), "the first refresh never replaced an image")
            second = checkout.start(fill="b", run="2")
            try:
                second.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
            else:
                raise AssertionError("a second refresh replaced images in the middle of the first")
            resume.touch()
            for process in (first, second):
                _, errors = process.communicate(timeout=60)
                require(process.returncode == 0, f"overlapping refreshes: {errors}")
        finally:
            resume.touch()
            for process in (first, second):
                if process is not None and process.poll() is None:
                    process.kill()
                    process.wait()
        require(checkout.files() == {"checkout/docs/media/machines.png": b"machines2",
                                     "checkout/docs/media/tour.gif": b"b" * 10},
                "overlapping refreshes left the images of two runs, or other files")


def main() -> int:
    check_visible_targets()
    check_unique_entry_fixtures()
    check_checkbox_fence_boundaries()
    check_roadmap_evidence(ROOT)
    check_roadmap_unique_entries(ROOT)
    check_v1_qualification_roadmap(ROOT)
    check_v1_roadmap_evidence(ROOT)
    check_v1_qualification_fixtures()
    check_v1_qualification_review(ROOT)
    check_v3_release_runbook(ROOT)
    check_checkbox_paragraphs()
    check_v1_host_command_parsing()
    check_v1_host_commands(ROOT)
    check_adr_status(ROOT)
    check_proposal_inventory(ROOT)
    check_inventory_fixtures()

    for path in MARKDOWN:
        text = path.read_text(encoding="utf-8")
        require("Hyperlab" not in text, f"stale product spelling in {path.relative_to(ROOT)}")
        require(
            "ansible-playbook playbooks/" not in text,
            f"manual become command lacks -K in {path.relative_to(ROOT)}",
        )
        for raw_target in local_links(path):
            if raw_target.startswith(("#", "http://", "https://", "mailto:")):
                continue
            target = unquote(raw_target.split("#", 1)[0])
            if not target:
                continue
            resolved = (path.parent / target).resolve()
            require(
                resolved.is_relative_to(ROOT) and resolved.exists(),
                f"broken local link in {path.relative_to(ROOT)}: {raw_target}",
            )

    problems = ROOT / "problems"
    index = (problems / "README.md").read_text(encoding="utf-8")
    for note in sorted(problems.glob("*.md")):
        if note.name == "README.md":
            continue
        listed = len(re.findall(r"\(%s\)" % re.escape(note.name), index))
        require(listed == 1, f"problems/README.md lists {note.name} {listed} times, not once")

    for path in sorted(DOCS.glob("*.md")):
        inbound = any(
            source != path and path.name in source.read_text(encoding="utf-8")
            for source in MARKDOWN
        )
        require(inbound, f"orphaned top-level document: {path.relative_to(ROOT)}")

    for obsolete in (
        "hyperlab-control-center.md",
        "hyperlab-controls.md",
        "hyperlab-native-swaybar-themes.md",
        "hyperlab-wallpaper-modes.md",
    ):
        require(not (DOCS / obsolete).exists(), f"obsolete duplicate document returned: {obsolete}")

    readme = README.read_text(encoding="utf-8")
    require("### Fast path after the first boot" in readme, "README fast path missing")
    check_index_link(readme)
    check_index_link_is_visible(readme)
    guides = visible_targets((DOCS / "README.md").read_text(encoding="utf-8"))[0]
    require("desktop.md" in guides, "desktop guide is not linked from the documentation index")
    require("../DEVELOPMENT.md" in guides, "development guide is not linked from the documentation index")
    check_changelog_days((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
    check_first_run_account()
    check_readme_routes(README)
    check_readme_route_mutations()
    check_first_machine_route()
    check_media(ROOT)
    check_refresh_media()
    check_overlapping_refreshes()
    require(
        "ansible-playbook -K playbooks/v1-host.yml   # must end with changed=0" in readme,
        "fast path does not state the idempotence gate",
    )

    choices = (DOCS / "choices.html").read_text(encoding="utf-8")
    require("awaiting Sid" not in choices, "resolved desktop choices still look pending")
    require("7 selected, 2 deferred" in choices, "choice summary is stale")

    roadmap = (DOCS / "roadmap.md").read_text(encoding="utf-8")
    for milestone in ("M10", "M11", "M12", "M13"):
        require(milestone in roadmap, f"roadmap omits {milestone}")

    print("documentation contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
