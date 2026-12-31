#!/usr/bin/env python3
"""Verify the shared product name at the presentation boundaries."""
from __future__ import annotations

import argparse
import ast
import configparser
import io
import json
import os
import re
import shlex
import shutil
from shlex import quote as shlex_quote
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stdout
from pathlib import Path

import yaml
from jinja2 import Environment, StrictUndefined

import host_quickshell_runtime_contract as runtime
import host_compositor_adapter_behaviour_contract as adapter

ROOT = Path(__file__).resolve().parents[1]
QML = runtime.QML
GUEST_QML = ROOT / "roles/guest_desktop_hyprland/files/quickshell/hyperlab-workspace"
PRODUCT = ROOT / "tools/product.yml"
HISTORY = "The product was called HyperLab before 2026-11."
OLD = re.compile(r"HyperLab|Hyperlab|HYPERLAB")
# Sfere is the networks view, not the product. These are the only QML strings
# that may say it; each one names the view.
VIEW = "Sfere"
VIEW_STRINGS = {
    "WorkspaceSurface.qml": ["Sfere", " · Sfere"],
    "IdentityMark.qml": ["Open the Sfere map"],
    "SfereView.qml": ["Sfere"],
}
# Tokenize comments separately: internal component identifiers and input
# parsing regexes are not presentation strings. Include nested JS strings.
TOKENS = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`', re.S)


@contextmanager
def reader_inputs() -> Iterator[list[tuple[str, Path, tuple[str, str] | None]]]:
    """One byte/path fixture table for CLI, Bash and native shell readers."""
    canonical = PRODUCT.read_bytes().rstrip(b"\n")
    identity = json.loads(canonical)
    expected = (identity["name"], identity["byline"])
    documents = [
        ("canonical", PRODUCT.read_bytes(), expected),
        ("no-newline", canonical, expected),
        ("crlf", canonical + b"\r\n", expected),
        ("changed", b'{"name":"Example Name","byline":"by Example"}', ("Example Name", "by Example")),
        ("accented", '{"name":"Sfère","byline":"by D"}'.encode(), None),
        ("lone-cr", canonical + b"\r", None),
        ("extra-line", canonical + b"\n\n", None),
        ("nul", canonical + b"\0", None),
        ("empty", b"", None),
        ("missing-fields", b"{}", None),
        ("duplicate-name", b'{"name":"A","name":"B","byline":"by C"}', None),
        ("duplicate-byline", b'{"name":"A","byline":"by B","byline":"by C"}', None),
        ("null-byline", b'{"name":"A","byline":null}', None),
        ("long-byline", b'{"name":"A","byline":"' + b"B" * 65 + b'"}', None),
    ]
    with tempfile.TemporaryDirectory(prefix="product-readers-") as temporary:
        directory = Path(temporary)
        cases = []
        for label, raw, result in documents:
            path = directory / (label + ".yml")
            path.write_bytes(raw)
            cases.append((label, path, result))
        valid = cases[0][1]
        leaf = directory / "redirect.yml"
        leaf.symlink_to(valid)
        parent = directory / "redirected"
        parent.symlink_to(directory, target_is_directory=True)
        unreadable = directory / "unreadable.yml"
        unreadable.write_bytes(PRODUCT.read_bytes())
        unreadable.chmod(0)
        cases.extend([
            ("symlink-leaf", leaf, None),
            ("symlink-parent", parent / valid.name, None),
            ("unreadable", unreadable, None),
            ("missing", directory / "missing.yml", None),
            ("directory", directory, None),
        ])
        try:
            yield cases
        finally:
            unreadable.chmod(0o600)


def reader_contract() -> None:
    from hyperlabctl import cli

    readers = [ROOT / "roles/host_desktop_common/files/privatestack-compositor-adapter.sh",
               *(SWAY_FILES / name for name in ("privatestack-keyboard.sh", "privatestack-theme.sh",
                                               "privatestack-waybar.sh"))]
    locales = subprocess.run(["locale", "-a"], capture_output=True, text=True, check=True).stdout.splitlines()
    # Exercise C and every installed UTF-8 locale: language collation can
    # widen Bash's ASCII-looking ranges.
    utf8 = [value for value in locales if "utf" in value.lower()]
    language_locales = [value for value in utf8 if value.lower().split(".")[0] not in {"c", "posix"}]
    require(bool(language_locales), "non-C UTF-8 locale required to exercise Bash range widening")
    widening = [locale for locale in language_locales if subprocess.run(
        ["bash", "-c", "[[ Sfère =~ ^[A-Za-z]+$ ]]"],
        env={**os.environ, "LC_ALL": locale}, check=False).returncode == 0]
    require(bool(widening), "installed language locales do not exercise Bash range widening")
    with reader_inputs() as cases:
        for label, path, expected in cases:
            try:
                actual = cli._product_info(path)
            except cli.HyperlabError:
                actual = None
            require(actual == expected, f"CLI reader {label}: {actual!r} != {expected!r}")
        for path in readers:
            body = bash_function(path.read_text(), "product_name")
            for locale in ["C", *utf8]:
                for label, input_path, expected in cases:
                    script = body.replace(DEPLOYED_PRODUCT, shlex_quote(str(input_path))) + "\nproduct_name"
                    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                                            env={**os.environ, "LC_ALL": locale}, check=False)
                    if expected is None:
                        require(result.returncode != 0 and not result.stdout,
                                f"{path.name} reader {label} ({locale}): invalid input accepted")
                    else:
                        require(result.returncode == 0 and result.stdout == expected[0] + "\n",
                                f"{path.name} reader {label} ({locale}): valid input refused: {result.stderr}")

                    document = subprocess.run(["bash", "-c", script + " --document"], capture_output=True,
                                              env={**os.environ, "LC_ALL": locale}, check=False)
                    if expected is None:
                        require(document.returncode != 0 and not document.stdout,
                                f"{path.name} document {label} ({locale}): invalid input accepted")
                    else:
                        require(document.returncode == 0 and document.stdout.lstrip().startswith(b"{"),
                                f"{path.name} document {label} ({locale}): identity document missing")
                        require(document.stdout == input_path.read_bytes(),
                                f"{path.name} document {label} ({locale}): identity bytes changed")
                        identity = json.loads(document.stdout)
                        require((identity["name"], identity["byline"]) == expected,
                                f"{path.name} document {label} ({locale}): identity document drift")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def qml_strings() -> None:
    deferred = {GUEST_QML / "DesktopLayer.qml": ["HYPERLAB WORKSTATION"]}
    product_name = json.loads(PRODUCT.read_text(encoding="utf-8"))["name"]
    views = {QML / filename: values for filename, values in VIEW_STRINGS.items()}
    require(QML.is_dir() and GUEST_QML.is_dir() and all(path.is_file() for path in [*deferred, *views]),
            "host/guest QML presentation input missing")
    for path in sorted([*QML.rglob("*.qml"), *GUEST_QML.rglob("*.qml")]):
        pending = list(deferred.get(path, []))
        pending_view = list(views.get(path, []))
        source = path.read_text(encoding="utf-8")
        for token in TOKENS.finditer(source):
            value = token.group()
            if value.startswith(("//", "/*")):
                continue
            if not value.startswith("`"):
                value = ast.literal_eval(value)
            if OLD.search(value):
                require(value in pending, f"{path.relative_to(ROOT)}: old product display string {value}")
                pending.remove(value)
            require(product_name not in value,
                    f"{path.name}: product name duplicated outside shared input")
            if VIEW in value:
                require(value in pending_view, f"{path.name}: Sfere outside the networks view: {value}")
                pending_view.remove(value)
        require(not pending, f"{path.name}: deferred QML label changed without updating inventory")
        require(not pending_view, f"{path.name}: networks view label changed without updating its inventory")


def cli_contract() -> str:
    sys.path.insert(0, str(ROOT / "tools/hyperlabctl"))
    from hyperlabctl import __version__, cli

    name, byline = cli._product_info(PRODUCT)
    require(byline == yaml.safe_load(PRODUCT.read_text())["byline"], "CLI/shared byline drift")
    require(name == yaml.safe_load(PRODUCT.read_text())["name"], "CLI/shared name drift")
    parser = cli.build_parser()
    require(parser.prog == "hyperlabctl", "CLI command name changed")
    help_text = parser.format_help()
    require(name in help_text and not OLD.search(help_text), "CLI help uses old product name")
    output = io.StringIO()
    with redirect_stdout(output):
        try:
            parser.parse_args(["--version"])
        except SystemExit as exc:
            require(exc.code == 0, "version failed")
    require(output.getvalue().strip() == f"{name} (hyperlabctl {__version__})", "CLI version banner drift")
    require(not OLD.search(output.getvalue()), "CLI version uses old product name")
    def check_help(current: argparse.ArgumentParser) -> None:
        require(not OLD.search(current.format_help()), "discovered command help uses old product name")
        for action in current._actions:
            if isinstance(action, argparse._SubParsersAction):
                for child in action.choices.values():
                    check_help(child)
    check_help(parser)
    with tempfile.TemporaryDirectory(prefix="product-input-") as temporary:
        directory = Path(temporary)
        path = directory / "product.yml"
        for raw in ('', '{}', '{"name":"A","name":"B","byline":"by C"}', '{"name":null,"byline":"by B"}',
                    '{"name":"Bad\\nname","byline":"by B"}', '{"name":"A","other":1}',
                    '{"name":"A","byline":null}',
                    '{"name":"A","byline":"by B"}\n\n',
                    '{"name":"A","byline":"by B"}\x00',
                    '{"name":"A","byline":"' + "B" * 65 + '"}',
                    '{"name":"A","byline":"by B","byline":"by C"}'):
            path.write_text(raw)
            try:
                cli._product_info(path)
            except cli.HyperlabError:
                pass
            else:
                raise AssertionError(f"accepted invalid product input: {raw!r}")
        path.write_text('{"name":"Example Name","byline":"by Example"}\n')
        require(cli._product_info(path) == ("Example Name", "by Example"), "name source cannot change independently")
        path.chmod(0)
        try:
            cli._product_info(path)
        except cli.HyperlabError:
            pass
        else:
            raise AssertionError("accepted unreadable product input")
        path.chmod(0o600)
        redirected = directory / "redirect.yml"
        redirected.symlink_to(path)
        parent = directory / "redirected"
        parent.symlink_to(directory, target_is_directory=True)
        for bad in (redirected, parent / path.name, directory / "missing.yml"):
            try:
                cli._product_info(bad)
            except cli.HyperlabError:
                pass
            else:
                raise AssertionError(f"accepted missing/redirected input: {bad}")
    return name


def deployment_contract() -> None:
    config = yaml.safe_load((ROOT / "group_vars/all/host-desktop.yml").read_text())
    stage = config["host_desktop_common_shell_stage"]
    require(stage["config_root"] == "/etc/xdg/quickshell/hyperlab", "Quickshell config name changed")
    tasks = yaml.safe_load((ROOT / "roles/host_desktop_common/tasks/main.yml").read_text())
    copies = [task["ansible.builtin.copy"] for task in tasks if "ansible.builtin.copy" in task]
    product = [copy for copy in copies if copy.get("src", "").endswith("/tools/product.yml")]
    require(len(product) == 1, "shared product name is not deployed exactly once")
    deployed_source = Path(Environment(undefined=StrictUndefined).from_string(product[0]["src"]).render(
        playbook_dir=str(ROOT / "playbooks")))
    require(deployed_source.resolve() == PRODUCT and deployed_source.read_bytes() == PRODUCT.read_bytes(),
            "deployment does not copy the canonical product input")
    require(product[0]["dest"] == "{{ host_desktop_common_shell_stage.config_root }}/product.yml"
            and product[0]["owner"] == product[0]["group"] == "root"
            and product[0]["mode"] == "0644", "product deployment path/ownership drift")
    shell_source = next(copy for copy in copies if copy.get("src") == "quickshell/hyperlab/")
    require(copies.index(product[0]) < copies.index(shell_source), "product input installed after its consumers")
    for filename, namespace in (("HyperLabBar.qml", "hyperlab-bar"),
                                ("HyperLabDesktop.qml", "hyperlab-desktop")):
        source = (QML / filename).read_text()
        require(re.findall(r'WlrLayershell.namespace:\s*"([^"]+)"', source) == [namespace],
                f"{filename}: internal namespace changed")


def docs_contract(name: str) -> None:
    for filename in ("README.md", "docs/hyperlab-shell.md"):
        source = (ROOT / filename).read_text()
        require(name in source.splitlines()[0], f"{filename}: product heading missing")
        history = 0 if filename == "README.md" else 1
        require(source.count(HISTORY) == history, f"{filename}: history line missing, duplicated or on the front page")
        # Code identifiers such as HYPERLAB_REQUIRE_QML_RUNTIME keep their
        # spelling; a product word in prose or a diagram does not.
        require(not re.search(r"\b(?:HyperLab|Hyperlab|HYPERLAB)\b", source.replace(HISTORY, "")),
                f"{filename}: old product prose")
    sessions = f"the {name} Hyprland and {name} Sway sessions in Ly's private catalog"
    require((ROOT / "docs/playbooks.md").read_text().count(sessions) == 1,
            "the playbook map does not name the installed greeter sessions")


def desktop_surface_contract(name: str) -> None:
    """Pin migrated Host labels to the shared identity and track all remaining exceptions."""
    host_entries = {
        "roles/host_desktop_hyprland/files/hyperlab-hyprland.desktop": (
            f"{name} Hyprland", f"{name} primary host session"),
        "roles/host_desktop_hyprland/files/hyperlab-sway.desktop": (
            f"{name} Sway", f"{name} recovery session"),
    }
    entries = {
        "roles/host_desktop_sway/files/hyperlab-control-center.desktop": (
            "HyperLab Control Center", "Manage the complete isolated virtualization laboratory"),
        "roles/guest_desktop_hyprland/templates/hyperlab-hyprland.desktop.j2": (
            "HyperLab Hyprland", "Deterministic Hyprland session for the HyperLab VFIO guest"),
    }
    desktops = {str(path.relative_to(ROOT)) for pattern in ("*.desktop", "*.desktop.j2")
                for path in (ROOT / "roles").rglob(pattern)}
    require(desktops == set(host_entries) | set(entries), "desktop entry inventory differs from repository desktop sources")
    deferred_labels = {
        str((GUEST_QML / "DesktopLayer.qml").relative_to(ROOT)): ("HYPERLAB WORKSTATION",),
        "roles/host_desktop_sway/files/privatestack-keyboard.sh": (
            "HyperLab: compositor rejected keyboard layout %s (index %s, order %s).",),
        "roles/host_gaming_mode/files/hyperlab-gaming-mode-root.py": ("Root guard for HyperLab Gaming Mode",),
        "roles/guest_desktop_hyprland/templates/ly-guest-login.sh.j2": (
            "HyperLab: NVIDIA DRM device did not become ready: %s",),
    }
    inventory = [*entries,
        "roles/host_desktop_sway/files/waybar.jsonc",
        "roles/host_desktop_sway/files/privatestack-swaybar-status.py",
        "roles/host_desktop_sway/files/privatestack-hyperlab-domains.py",
        "roles/host_desktop_sway/files/privatestack-theme.sh",
        "roles/host_desktop_sway/files/privatestack-controls.sh",
        "roles/host_desktop_common/files/privatestack-machine-actions.py",
        "roles/host_desktop_common/files/privatestack-operation.py",
        "roles/host_vault/files/hyperlab-vault-confirm.py",
        "roles/guest_desktop_hyprland/files/hyperlab-clipboard-receive.py",
        "tools/hyperlabctl/hyperlabctl/hardware.py",
        "roles/host_desktop_hyprland/templates/hyprlock.conf.j2",
        "roles/host_desktop_common/files/privatestack-shell-actions.py",
        "roles/host_desktop_common/files/privatestack-machine-provision.py",
        "roles/host_gaming_mode/files/hyperlab-gaming-mode.py",
        "roles/host_desktop_sway/files/privatestack-hyperlab-session.sh",
        "roles/guest_desktop_hyprland/files/hyperlab-desk.py",
        "roles/guest_desktop_hyprland/tasks/main.yml",
        *deferred_labels,
    ]
    roadmap = (ROOT / "docs/roadmap.md").read_text()
    open_items = re.findall(r"(?m)^- \[ \] Finish the visible name migration[^\n]*(?:\n +[^\n]*)*", roadmap)
    require(len(open_items) == 1, "deferred visible migration is not open exactly once")
    adr = (ROOT / "docs/adr/0059-visible-name-migration-boundary.md").read_text()
    for filename in inventory:
        require((ROOT / filename).is_file(), f"missing deferred surface: {filename}")
        for label, source in (("open roadmap item", open_items[0]), ("ADR 0059", adr)):
            label_path = filename if filename.endswith(("tasks/main.yml", "defaults/main.yml")) else Path(filename).name
            require(f"`{label_path}`" in source,
                    f"visible legacy surface omitted from {label}: {filename}")
            for text in deferred_labels.get(filename, ()):
                require(f"`{text}`" in source, f"deferred label omitted from {label}: {text}")
            if filename.endswith("hyperlab-hyprland.desktop.j2"):
                for text in entries[filename]:
                    require(f"`{text}`" in source, f"guest session label omitted from {label}: {text}")
    bridge = ROOT / "roles/host_desktop_common/files/privatestack-machine-actions.py"
    reasons = {
        "invalid HyperLab checkout",
    }
    tree = ast.parse(bridge.read_text())
    # A refusal may be a module constant: its text is the refusal's.
    constants = {target.id: node.value.value for node in tree.body
                 if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
                 and isinstance(node.value.value, str)
                 for target in node.targets if isinstance(target, ast.Name)}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.func.id != "Refused":
            continue
        for argument in node.args:
            text = "".join(part.value if isinstance(part, ast.Constant) else constants[part.id]
                           for part in ast.walk(argument)
                           if (isinstance(part, ast.Constant) and isinstance(part.value, str))
                           or (isinstance(part, ast.Name) and part.id in constants))
            if OLD.search(text):
                require(text in reasons, f"new old-name bridge refusal outside inventory: {text}")
                require(f"`{text}`" in adr, f"bridge refusal omitted from ADR inventory: {text}")
    shell_actions = ROOT / "roles/host_desktop_common/files/privatestack-shell-actions.py"
    errors = {
        "HyperLab: rejected arguments for fixed action:",
        "HyperLab: rejected unknown shell action:",
        "HyperLab: rejected invalid argument for action:",
        "HyperLab: rejected an application outside the reviewed catalogue or not installed:",
        "HyperLab: rejected unavailable or untrusted target:",
    }
    seen = set()
    for node in ast.walk(ast.parse(shell_actions.read_text())):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.func.id != "print":
            continue
        if not any(keyword.arg == "file" and isinstance(keyword.value, ast.Attribute)
                   and isinstance(keyword.value.value, ast.Name) and keyword.value.value.id == "sys"
                   and keyword.value.attr == "stderr" for keyword in node.keywords):
            continue
        for argument in node.args:
            text = "".join(part.value for part in ast.walk(argument)
                           if isinstance(part, ast.Constant) and isinstance(part.value, str)).strip()
            if OLD.search(text):
                require(text in errors, f"new old-name shell stderr outside inventory: {text}")
                require(f"`{text}`" in adr, f"shell stderr omitted from ADR inventory: {text}")
                seen.add(text)
    require(seen == errors, "deferred shell stderr changed without updating inventory")
    lock_contract(name)
    guest = ast.parse((ROOT / "roles/guest_desktop_hyprland/files/hyperlab-desk.py").read_text())
    lock_label = next(node for node in guest.body if isinstance(node, ast.FunctionDef)
                      and node.name == "command_lock_label")
    require({node.value for node in ast.walk(lock_label) if isinstance(node, ast.Constant)
             and isinstance(node.value, str) and OLD.search(node.value)}
            == {"HyperLab Workstation", "HyperLab Workstation · Desk "},
            "deferred guest lock labels changed without updating inventory")
    tasks = yaml.safe_load((ROOT / "roles/guest_desktop_hyprland/tasks/main.yml").read_text())
    ly = [task for task in tasks if task.get("name") == "Configure Ly for the guest workstation"]
    require(len(ly) == 1 and [item["value"] for item in ly[0]["loop"]
                             if item["key"] == "initial_info_text"] == ["HyperLab guest workstation"],
            "deferred guest Ly text changed without updating inventory")
    defaults = yaml.safe_load((ROOT / "roles/host_desktop_sway/defaults/main.yml").read_text())
    gate = defaults["host_desktop_sway_ly_gate_theme"]
    require((gate["box_title"], gate["initial_info_text"]) == (name, json.loads(PRODUCT.read_text())["byline"]),
            "host Ly labels differ from the shared product identity")
    for filename in ("roles/host_desktop_sway/files/privatestack-keyboard.sh",
                     "roles/guest_desktop_hyprland/templates/ly-guest-login.sh.j2"):
        tokens = shlex.split((ROOT / filename).read_text().replace("\\\n", ""), comments=True)
        formats = tuple(tokens[index + 1].removesuffix(r"\n") for index, token in enumerate(tokens[:-1])
                        if token == "printf" and OLD.search(tokens[index + 1]))
        require(formats == deferred_labels[filename], f"deferred helper printf changed without updating inventory: {filename}")
    filename = "roles/host_gaming_mode/files/hyperlab-gaming-mode-root.py"
    descriptions = tuple(keyword.value.value for node in ast.walk(ast.parse((ROOT / filename).read_text()))
                         if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                         and isinstance(node.func.value, ast.Name) and node.func.value.id == "argparse"
                         and node.func.attr == "ArgumentParser" for keyword in node.keywords
                         if keyword.arg == "description" and isinstance(keyword.value, ast.Constant))
    require(descriptions == deferred_labels[filename], "deferred root Gaming Mode help changed without updating inventory")
    for filename, expected in (host_entries | entries).items():
        parser = configparser.ConfigParser(interpolation=None, strict=True)
        parser.read_string((ROOT / filename).read_text())
        require((parser["Desktop Entry"]["Name"], parser["Desktop Entry"]["Comment"]) == expected,
                f"undocumented greeter/application name or comment: {filename}")
    source = (SWAY_FILES / "waybar.jsonc").read_text()
    bar = json.loads(re.sub(r"(?m)^\s*//[^\n]*", "", source))["custom/brand"]
    require(bar["format"] == "  HyperLab" and bar["tooltip-format"] == "Open the compact HyperLab drawer",
            "undocumented fallback bar brand/tooltip")


LOCK = ROOT / "roles/host_desktop_hyprland/templates/hyprlock.conf.j2"
# Every setting of the lock that draws words.
LOCK_WORDS = ("text", "placeholder_text", "fail_text")
# The names the product had before, and the old lock's subtitle, in any case.
# Sfere stays the name of the networks view in the shell; the lock has no view.
LOCK_FORMER = re.compile(r"hyperlab|sfere|platform", re.IGNORECASE)
# The two labels that run a command: the time, and the date on one line.
LOCK_TIME = "cmd[update:1000] date +%H:%M"
LOCK_DATE = "cmd[update:60000] date +'%A %-d %B'"


def lock_blocks(source: str) -> list[tuple[str, dict[str, str]]]:
    """The blocks of a rendered hyprlock file, in order; a setting given twice is refused."""
    blocks: list[tuple[str, dict[str, str]]] = []
    current: tuple[str, dict[str, str]] | None = None
    for number, raw in enumerate(source.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if current is None:
            start = re.fullmatch(r"([a-z-]+) \{", line)
            require(start is not None, f"host lock line {number} is outside a block: {line}")
            current = (start[1], {})
        elif line == "}":
            blocks.append(current)
            current = None
        else:
            key, separator, value = (part.strip() for part in line.partition("="))
            require(separator == "=" and re.fullmatch(r"[a-z_]+", key) is not None,
                    f"host lock line {number} is not a setting: {line}")
            require(key not in current[1], f"host lock line {number}: {key} is set twice in one {current[0]}")
            # Hyprlang ends a value at a single #: nothing may be cut away unseen.
            require("#" not in value.replace("##", ""), f"host lock line {number} hides part of {key} in a comment")
            current[1][key] = value
    require(current is None, "host lock ends inside a block")
    return blocks


def lock_pair(part: dict[str, str], key: str) -> tuple[int, int]:
    numbers = re.fullmatch(r"(-?\d+), (-?\d+)", part.get(key, ""))
    require(numbers is not None, f"host lock {key} is not two whole numbers: {part.get(key)!r}")
    return int(numbers[1]), int(numbers[2])


def lock_contrast(colour: str, ground: str) -> float:
    """WCAG contrast of a label's colour, laid over the lock's own ground."""
    def channels(value: str) -> list[float]:
        numbers = re.fullmatch(r"rgba?\((\d+), (\d+), (\d+)(?:, ([01](?:\.\d+)?))?\)", value)
        require(numbers is not None, f"host lock colour is not rgb() or rgba(): {value!r}")
        return [*(int(part) / 255 for part in numbers.groups()[:3]), float(numbers[4] or 1)]

    def luminance(red: float, green: float, blue: float) -> float:
        linear = [part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4
                  for part in (red, green, blue)]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    *front, alpha = channels(colour)
    *back, opaque = channels(ground)
    require(opaque == 1, "the host lock's ground is not opaque")
    seen = [alpha * top + (1 - alpha) * below for top, below in zip(front, back, strict=True)]
    return (luminance(*seen) + 0.05) / (luminance(*back) + 0.05)


def lock_contract(name: str) -> None:
    """The lock shows the current name once, under the date and above the field."""
    template = LOCK.read_text(encoding="utf-8")
    require("/usr/share/backgrounds/hyperlab/lock.png" in template
            and "input-field {" in template, "host lock lost the approved Guardian or authentication field")
    # Read what hyprlock is given: the file as the role renders it, with and
    # without the one keyboard option that changes a label.
    for options in ("", "caps:super"):
        blocks = lock_blocks(Environment(undefined=StrictUndefined).from_string(template).render(
            host_desktop_hyprland_keyboard_options=options))
        labels = [part for kind, part in blocks if kind == "label"]
        fields = [part for kind, part in blocks if kind == "input-field"]
        grounds = [part for kind, part in blocks if kind == "background"]
        require(len(fields) == 1 and len(grounds) == 1, "host lock has not one field and one background")
        require(all("text" in label for label in labels), "a label of the host lock has no text")
        words = [part[key] for _, part in blocks for key in LOCK_WORDS if key in part]
        require(not any(LOCK_FORMER.search(value) for value in words),
                "host lock restored a retired wordmark")
        shown = sum(value.lower().count(name.lower()) for value in words)
        require(shown == 1, f"the host lock shows the product name {shown} times, not once")
        named = [label for label in labels if name.lower() in label["text"].lower()]
        require(len(named) == 1, "the product name of the host lock is not in a label")
        require(named[0]["text"] == name,
                f"the host lock's name is {named[0]['text']!r}, not the shared product name")
        # The spacing below is that of single lines: the date is the known
        # weekday, day and month, and nothing else on the lock runs a command.
        commands = [label for label in labels if "cmd[" in label["text"]]
        require(sorted(label["text"] for label in commands) == sorted((LOCK_TIME, LOCK_DATE)),
                "the labels of the host lock that run a command are not its time and its one-line date")
        date = next(label for label in commands if label["text"] == LOCK_DATE)
        field = fields[0]
        # The same settings as the date: nothing turns, moves, answers a
        # click or runs a command.
        require(set(named[0]) == set(date), "the host lock's name has other settings than the date")
        require(named[0]["font_family"] == date["font_family"] == "Adwaita Sans",
                "the host lock's name is not in Adwaita Sans like the date")
        require(re.fullmatch(r"[1-9]\d*", date["font_size"]) is not None
                and named[0]["font_size"] == date["font_size"],
                "the host lock's name is not at the size of the date")
        require(all((part["halign"], part["valign"], part["monitor"]) == ("center", "center", date["monitor"])
                    for part in (named[0], date, field)),
                "the host lock's name, date and field are not centred on the same screens")
        (date_x, date_y), (name_x, name_y), (field_x, field_y) = (
            lock_pair(part, "position") for part in (date, named[0], field))
        require(name_x == date_x == field_x, "the host lock's name is not in the column of the date and the field")
        require(date_y > name_y > field_y, "the host lock's name is not between the date and the field")
        # A label is as tall as its line: 27 px for Adwaita Sans at 16 points
        # and 96 dpi. Twice the point size is more than any line of that size.
        line = 2 * int(date["font_size"])
        require(date_y - name_y > line, "the host lock's name touches the date")
        require(re.fullmatch(r"\d+", field.get("outline_thickness", "")) is not None,
                "the host lock's field has no whole outline")
        field_top = field_y + lock_pair(field, "size")[1] / 2 + int(field["outline_thickness"])
        require(name_y - line / 2 > field_top, "the host lock's name touches the field")
        # Over the lock's own ground, not over the artwork: the name is read
        # at least as easily as the date and passes WCAG AA for text.
        ground = grounds[0].get("color", "")
        require(lock_contrast(named[0]["color"], ground) >= max(4.5, lock_contrast(date["color"], ground)),
                "the host lock's name is fainter than the date or than readable text")


DEPLOYED_PRODUCT = "/etc/xdg/quickshell/hyperlab/product.yml"
SWAY_FILES = ROOT / "roles/host_desktop_sway/files"


def bash_function(source: str, function: str) -> str:
    match = re.search(r"^" + function + r"\(\) \{\n.*?^\}", source, re.M | re.S)
    require(match is not None, f"missing Bash function: {function}")
    return match[0]


def bash_reader_contract() -> None:
    """Keep standalone deployed readers identical and reject redirected parents."""
    readers = [ROOT / "roles/host_desktop_common/files/privatestack-compositor-adapter.sh",
               *(SWAY_FILES / name for name in ("privatestack-keyboard.sh", "privatestack-theme.sh",
                                               "privatestack-waybar.sh"))]
    bodies = [bash_function(path.read_text(), "product_name") for path in readers]
    require(all(body == bodies[0] for body in bodies), "Bash product_name readers differ")
    with tempfile.TemporaryDirectory(prefix="product-parent-") as temporary:
        directory = Path(temporary)
        product = directory / "product.yml"
        product.write_bytes(PRODUCT.read_bytes())
        parent = directory / "redirected"
        parent.symlink_to(directory, target_is_directory=True)
        for path, body in zip(readers, bodies, strict=True):
            script = body.replace(DEPLOYED_PRODUCT, str(parent / product.name)) + "\nproduct_name"
            result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=False)
            require(result.returncode != 0 and not result.stdout,
                    f"{path.name}: symlinked product parent accepted")


def notification_contract(name: str) -> None:
    """The deployed identity wins over missing, stale or broken CLI checkouts."""
    with tempfile.TemporaryDirectory(prefix="product-notify-") as temporary:
        directory = Path(temporary)
        product = directory / "product.yml"
        product.write_bytes(PRODUCT.read_bytes())
        recorder = directory / "notify-send"
        recorder.write_text('#!/usr/bin/env python3\nimport json, sys\nprint(json.dumps(sys.argv[1:]))\n')
        recorder.chmod(0o755)
        command = directory / "hyperlabctl"
        env = {**os.environ, "PATH": str(directory) + ":" + os.environ["PATH"]}
        for filename, function, call in (
            ("privatestack-theme.sh", "notify", 'notify "Theme changed"'),
            ("privatestack-keyboard.sh", "notify_layout", 'notify_layout "us"'),
            ("privatestack-waybar.sh", "notify_bar_failure", 'notify_bar_failure'),
        ):
            source = (SWAY_FILES / filename).read_text().replace(DEPLOYED_PRODUCT, str(product))
            lexer = shlex.shlex(source.replace("\\\n", ""), posix=True, punctuation_chars=";&|()\n")
            lexer.whitespace = " \t\r"
            commands: list[list[str]] = [[]]
            for token in lexer:
                if any(char in token for char in ";&|()\n") and set(token) <= set(";&|()\n"):
                    commands.append([])
                else:
                    commands[-1].append(token)
            for command_tokens in commands:
                if "notify-send" not in command_tokens:
                    continue
                position = command_tokens.index("notify-send")
                if position and command_tokens[position - 1] == "-v":
                    continue
                require(not any(OLD.search(token) for token in command_tokens[position + 1:]),
                        f"{filename}: old notification product string")
            helpers = bash_function(source, "product_name") if "product_name() {" in source else ""
            script = helpers + "\n" + bash_function(source, function) + "\n" + call
            for stub in ("printf '%s\\n' 'hyperlabctl 0.1.0'", "exit 1", "exit 127"):
                command.write_text('#!/bin/sh\n' + stub + '\n')
                command.chmod(0o755)
                result = subprocess.run(["bash", "-c", script], env=env, capture_output=True,
                                        text=True, check=False)
                require(result.returncode == 0, f"{filename}: notification depends on CLI: {result.stderr}")
                argv = json.loads(result.stdout)
                require(argv[argv.index("--app-name") + 1] == name, f"{filename}: wrong notification app name")
                require(not any(OLD.search(value) for value in argv), f"{filename}: old notification text")
            for raw in ("{}", '{"name":"A","name":"B","byline":"by C"}',
                        '{"name":"A","byline":"by B","byline":"by C"}',
                        '{"name":"A","byline":null}', PRODUCT.read_text() + '{}',
                        PRODUCT.read_text() + '\n', PRODUCT.read_text() + '\x00',
                        '{"name":"A","byline":"' + "B" * 65 + '"}'):
                product.write_text(raw)
                refused = subprocess.run(["bash", "-c", script], env=env, capture_output=True,
                                         text=True, check=False)
                require(refused.returncode != 0 and not refused.stdout,
                        f"{filename}: notification defaulted after invalid product input")
            product.write_bytes(PRODUCT.read_bytes())
            saved = directory / "saved.yml"
            product.rename(saved)
            product.symlink_to(saved)
            refused = subprocess.run(["bash", "-c", script], env=env, capture_output=True,
                                     text=True, check=False)
            require(refused.returncode != 0 and not refused.stdout, f"{filename}: redirected name accepted")
            product.unlink()
            saved.rename(product)
            parent = directory / "redirected"
            parent.symlink_to(directory, target_is_directory=True)
            refused = subprocess.run(["bash", "-c", script.replace(str(product), str(parent / product.name))],
                                     env=env, capture_output=True, text=True, check=False)
            require(refused.returncode != 0 and not refused.stdout,
                    f"{filename}: notification accepted symlinked product parent")
            parent.unlink()
            product.unlink()
            missing = subprocess.run(["bash", "-c", script], env=env, capture_output=True,
                                     text=True, check=False)
            require(missing.returncode != 0 and not missing.stdout, f"{filename}: missing name accepted")
            product.mkdir()
            nonregular = subprocess.run(["bash", "-c", script], env=env, capture_output=True,
                                        text=True, check=False)
            require(nonregular.returncode != 0 and not nonregular.stdout, f"{filename}: directory name accepted")
            product.rmdir()
            product.write_bytes(PRODUCT.read_bytes())


def operation_contract() -> None:
    """Execute real operations with inert actuation and a broken name input."""
    with tempfile.TemporaryDirectory(prefix="product-operation-") as temporary:
        directory = Path(temporary)
        for program, body in (("hyperlabctl", "exit 1"), ("pkill", "exit 0"),
                              ("adapter", "exit 0"), ("notify-send", "echo NOTIFIED")):
            adapter.write_executable(directory / program, "#!/bin/sh\n" + body + "\n")
        env = {**os.environ, "PATH": str(directory) + ":" + os.environ["PATH"],
               "XDG_CONFIG_HOME": str(directory / "config"),
               "HYPERLAB_COMPOSITOR_ADAPTER": str(directory / "adapter")}
        product = directory / "missing.yml"
        keyboard = directory / "keyboard.sh"
        keyboard.write_text((SWAY_FILES / "privatestack-keyboard.sh").read_text().replace(
            DEPLOYED_PRODUCT, str(product)))
        result = subprocess.run(["bash", str(keyboard), "set", "us"], env=env,
                                capture_output=True, text=True, check=False)
        require((directory / "config/hyperlab/keyboard-layout").read_text().strip() == "us",
                "layout state was not saved")
        require(result.returncode == 0 and not result.stdout and "notification withheld:" in result.stderr,
                f"notification failure changed layout success: {result.returncode}: {result.stdout}{result.stderr}")
        theme = (SWAY_FILES / "privatestack-theme.sh").read_text().replace(DEPLOYED_PRODUCT, str(product))
        functions = "\n".join(bash_function(theme, name) for name in (
            "notify", "with_wallpaper_lock", "restore_wallpaper", "set_theme", "change_mode",
            "announce_mode", "set_mode", "set_rgb_mode", "advance_wallpaper", "next_wallpaper"))
        if "product_name() {" in theme:
            functions = bash_function(theme, "product_name") + "\n" + functions
        # Retain the complete operation bodies; replace only their external
        # dependencies, so notification call-site regressions remain visible.
        prelude = '''
set -euo pipefail
valid_theme() { return 0; }
valid_mode() { return 0; }
valid_rgb_mode() { return 0; }
write_atomic() { printf '%s\n' "$2" > "$1"; }
install_active_palette() { :; }
set_desktop_wallpaper() { :; }
migrate_theme() { :; }
reload_palette_consumers() { :; }
signal_quickshell_appearance() { :; }
signal_wallpaper_mode() { :; }
signal_controls() { :; }
current_theme() { printf 'green'; }
current_mode() { printf 'public'; }
read_index() { printf '0'; }
active_wallpaper_count() { printf '20'; }
personal_wallpaper_count() { printf '0'; }
'''
        for call in ('set_theme blue', 'set_mode public', 'set_mode personal',
                     'set_rgb_mode off', 'set_rgb_mode focus-trust', 'next_wallpaper'):
            state = directory / "operation-state"
            setup = (f"theme_file={shlex_quote(str(state))}\n"
                     f"wallpaper_mode_file={shlex_quote(str(state))}\n"
                     f"rgb_mode_file={shlex_quote(str(state))}\n"
                     f"desktop_index_file={shlex_quote(str(directory / 'index'))}\n"
                     f"config_dir={shlex_quote(str(directory / 'config'))}\n"
                     f"wallpaper_lock={shlex_quote(str(directory / 'wallpaper.lock'))}\n"
                     f"compositor_adapter={shlex_quote(str(directory / 'adapter'))}\n")
            result = subprocess.run(["bash", "-c", prelude + setup + functions + "\n" + call],
                                    env=env, capture_output=True, text=True, check=False)
            require(result.returncode == 0 and not result.stdout and "notification withheld:" in result.stderr,
                    f"{call}: cosmetic failure changed operation success: {result.stdout}{result.stderr}")
        waybar = (SWAY_FILES / "privatestack-waybar.sh").read_text().replace(DEPLOYED_PRODUCT, str(product))
        functions = "\n".join(bash_function(waybar, name) for name in (
            "notify_bar_failure", "start"))
        if "product_name() {" in waybar:
            functions = bash_function(waybar, "product_name") + "\n" + functions
        adapter.write_executable(directory / "waybar", "#!/bin/sh\nexit 1\n")
        setup = f'''
state_dir={shlex_quote(str(directory))}
pid_file={shlex_quote(str(directory / "pid"))}
log={shlex_quote(str(directory / "bar.log"))}
config=unused
style=unused
stopping=0
acquire_supervisor_lock() {{ return 0; }}
retire_legacy_supervisor() {{ return 0; }}
cleanup() {{ :; }}
stop_supervisor() {{ :; }}
native_bar() {{ printf 'fallback restored\n'; }}
hide_native_bar() {{ :; }}
sleep() {{ :; }}
'''
        result = subprocess.run(["bash", "-c", setup + functions + "\nstart"], env=env,
                                capture_output=True, text=True, check=False, timeout=10)
        require(result.returncode == 0 and result.stdout.strip() == "fallback restored"
                and "notification withheld:" in result.stderr,
                f"bar fallback success changed by notification failure: {result.stdout}{result.stderr}")


def cli_refusal_contract() -> None:
    with tempfile.TemporaryDirectory(prefix="product-cli-") as temporary:
        directory = Path(temporary)
        shutil.copytree(ROOT / "tools/hyperlabctl", directory / "hyperlabctl",
                        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
        path = directory / "product.yml"
        runtime_dir = directory / "run"
        runtime_dir.mkdir(mode=0o700)
        env = {**os.environ, "XDG_RUNTIME_DIR": str(runtime_dir),
               "XDG_CONFIG_HOME": str(directory / "config")}
        command = [sys.executable, str(directory / "hyperlabctl/bin/hyperlabctl")]

        def check_dispatch() -> None:
            # Status reads only this fixture's empty runtime directory, with no
            # compositor, libvirt or emergency-stop actuation.
            result = subprocess.run([*command, "panic", "status"], env=env,
                                    capture_output=True, text=True, check=False)
            require(result.returncode == 0 and result.stdout.strip() == "No emergency stop is engaged."
                    and not result.stderr,
                    f"display input blocked emergency-stop dispatch: {result.stdout}{result.stderr}")
            for args in (("--version",), ("--help",), ("panic", "--help")):
                result = subprocess.run([*command, *args], env=env,
                                        capture_output=True, text=True, check=False)
                require(result.returncode == 2
                        and result.stderr.strip() == "hyperlabctl: invalid product name input" and not result.stdout,
                        f"invalid display input escaped CLI refusal boundary ({args}): {result.stderr}")

        for raw in (None, "{}", '{"name":"A","name":"B","byline":"by C"}',
                    '{"name":"A","byline":null}', '{"name":"Sfère","byline":"by D"}'):
            if raw is not None:
                path.write_text(raw)
            check_dispatch()
        path.unlink()
        path.symlink_to(PRODUCT)
        check_dispatch()


def help_source_contract() -> None:
    allowed = {
        ("doctor.py", "help", "whether this computer can run HyperLab, read without privilege"),
        ("open.py", "help", "open fixed graphical HyperLab shell surfaces"),
    }
    observed: set[tuple[str, str, str]] = set()
    for path in sorted((ROOT / "tools/hyperlabctl/hyperlabctl/commands").glob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            values = []
            if isinstance(node, ast.keyword) and node.arg in ("help", "description"):
                values = [(node.arg, node.value)]
            elif isinstance(node, ast.Assign):
                values = [(target.id, node.value) for target in node.targets
                          if isinstance(target, ast.Name) and target.id in ("help", "description")]
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                if node.target.id in ("help", "description") and node.value is not None:
                    values = [(node.target.id, node.value)]
            for field, value in values:
                # Fold constant concatenation as well as ordinary string literals.
                literals = [part.value for part in ast.walk(value)
                            if isinstance(part, ast.Constant) and isinstance(part.value, str)]
                text = "".join(literals)
                if OLD.search(text):
                    entry = (path.name, field, text)
                    require(entry in allowed, f"{path.name}: new old-name help source: {text}")
                    observed.add(entry)
    require(observed == allowed, "existing help exceptions changed; update their explicit inventory")


SCENARIO = r'''
            const expected = @@NAME@@;
            check(sharedState.productName === expected, "shell/shared name drift");
            check(sharedState.productByline === @@BYLINE@@, "product byline drift");
            function texts(item) {
                let result = [];
                if (item.text !== undefined) result.push(String(item.text));
                if (item.Accessible) {
                    result.push(String(item.Accessible.name), String(item.Accessible.description));
                }
                for (const child of item.children || []) result = result.concat(texts(child));
                return result;
            }
            check(texts(rail).includes(expected), "bar does not display shared product name");
            check(texts(desktop).includes(expected), "desktop does not display shared product name");
            check(texts(desktop).includes(@@BYLINE@@), "desktop byline missing");
            // Sfere names the networks view; the bar says it only as the map's action.
            check(!texts(desktop).some(text => text.includes("Sfere")), "desktop names the view as the product");
            const viewWords = texts(rail).filter(text => text.includes("Sfere"));
            check(viewWords.length > 0 && viewWords.every(text => text === "Open the Sfere map"),
                  "bar does not say Sfere only as the map action");
            sharedSurfaces.openLauncher("");
            for (const surface of [rail, desktop, launcher]) {
                check(!texts(surface).some(text => /HyperLab|Hyperlab|HYPERLAB/.test(text)),
                      "bar, desktop or launcher renders an old product display string");
            }
            sharedSurfaces.closeLauncher();
            for (const destination of ["sfere", "machines", "controls", "diagnostics", "workbench", "devices"]) {
                sharedSurfaces.openWorkspace(destination);
                check(workspaceSurface.title.startsWith(expected + " · "), "window title drift");
                check(!texts(workspaceSurface).some(text => /HyperLab|Hyperlab|HYPERLAB/.test(text)),
                      "workspace renders an old product display string");
            }
            sharedSurfaces.openWorkspace("sfere");
            check(workspaceSurface.title === expected + " · Sfere", "networks view title drift");
            check(workspaceSurface.destinations[0].label === "Sfere", "networks view tab is not named Sfere");
            check(find(workspaceSurface, "sfere-title").text === "Sfere", "networks view heading is not Sfere");
            check(launcher.hostKeys.productName === expected, "key-sheet name binding missing");
            check(launcher.hostKeys.groups[0].title === expected, "key-sheet product title drift");
            for (const raw of ["", "{}", '{"name":"A","name":"B","byline":"by C"}', '{"name":null,"byline":"by B"}',
                               '{"name":"A","other":1}', '{"name":"Bad\\nname","byline":"by B"}']) {
                check(sharedState.parseProduct(raw) === null, "shell accepted invalid product input");
            }
            check(sharedState.parseProduct('{"name":"Example Name","byline":"by Example"}').name === "Example Name",
                  "shell cannot consume a changed shared value");
            sharedSurfaces.closeWorkspace();
'''


def shell_contract(name: str) -> None:
    runner = shutil.which("qmlscene", path="/usr/lib/qt6/bin") or shutil.which("qmlscene6")
    require(runner is not None, "Qt 6 qmlscene required for product presentation")
    directory = runtime.stage()
    try:
        out = os.environ.get("HYPERLAB_RENDER_OUT", "")
        if out:
            Path(out).mkdir(parents=True, exist_ok=True)
        for width, height in ((1920, 1080), (800, 600)):
            # The narrow bar intentionally collapses the wordmark to the glyph.
            body = SCENARIO.replace("@@NAME@@", json.dumps(name)).replace(
                "@@BYLINE@@", json.dumps(yaml.safe_load(PRODUCT.read_text())["byline"]))
            if width < 1000:
                body = body.replace('check(texts(rail).includes(expected), "bar does not display shared product name");', '')
            capture = str(Path(out) / f"product-desktop-{width}.png") if out else ""
            source, messages = runtime.scenario_source(width, height, [], body, out=capture)
            runtime.run(runner, directory, "product-display-" + str(width), source, messages)
            if out:
                capture = str(Path(out) / f"product-bar-{width}.png")
                source, messages = runtime.scenario_source(width, height, [], body, out=capture)
                source = source.replace("window.contentItem.grabToImage", "rail.grabToImage")
                runtime.run(runner, directory, "product-bar-" + str(width), source, messages)
    finally:
        shutil.rmtree(directory)


def native_name_contract(name: str) -> None:
    """Execute the production byte transport and QML grammar without host probes."""
    runner = shutil.which("qs")
    require(runner is not None, "Quickshell required for product file transport")
    source = (QML / "ShellState.qml").read_text()
    # Keep the complete production binding, parser and read-only transport, excluding
    # every host observation process. Only the file path is substituted.
    source = source.split("    readonly property string statusBridge:", 1)[0]
    require("id: productProcess" in source, "product file transport missing")
    with tempfile.TemporaryDirectory(prefix="product-file-") as temporary:
        directory = Path(temporary)
        (directory / "run").mkdir(mode=0o700)
        bridge = directory / "adapter"
        adapter_source = adapter.ADAPTER.read_text()
        scene = source.replace('"/usr/local/bin/privatestack-compositor-adapter"', json.dumps(str(bridge)))
        scene += '''
    Timer {
        interval: 10; running: !productProcess.running
        onTriggered: { console.log("PRODUCT_RESULT=" + JSON.stringify([state.productName, state.productByline])); Qt.quit(); }
    }
}
'''
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen",
               "QT_QUICK_BACKEND": "software", "QT_FORCE_STDERR_LOGGING": "1",
               "WAYLAND_DISPLAY": "", "XDG_RUNTIME_DIR": str(directory / "run"),
               "XDG_CACHE_HOME": str(directory / "cache"),
               "HYPERLAB_COMPOSITOR_BACKEND": "unsupported-fixture",
               "HYPRLAND_INSTANCE_SIGNATURE": "", "SWAYSOCK": ""}

        def check_scene(label: str, current_scene: str, expected: list[str], current_env: dict[str, str]) -> None:
            (directory / "shell.qml").write_text(current_scene)
            result = subprocess.run([runner, "-p", str(directory), "--no-color"],
                                    capture_output=True, text=True, timeout=10, check=False, env=current_env)
            output = result.stdout + result.stderr
            records = re.findall(r'PRODUCT_RESULT=(\[[^\n]*\])', output)
            require(result.returncode == 0 and len(records) == 1, f"native product read failed ({label}): {output}")
            require(json.loads(records[0]) == expected, f"native product read/default drift ({label}): {output}")
            require(not re.search(r"ReferenceError|TypeError|Error loading configuration", output), output)

        with reader_inputs() as cases:
            require(cases[0][2][0] == name, "CLI/native product name drift")
            for label, input_path, identity in cases:
                expected = list(identity) if identity else ["", ""]
                adapter.write_executable(bridge, adapter_source.replace(DEPLOYED_PRODUCT, str(input_path)))
                check_scene(label, scene, expected, env)
            adapter.write_executable(bridge, adapter_source.replace(DEPLOYED_PRODUCT, str(cases[0][1])))
            refused = subprocess.run([str(bridge), "product-identity", str(cases[0][1])],
                                     capture_output=True, text=True, env=env, check=False)
            require(refused.returncode == 2 and not refused.stdout,
                    "identity route accepted a caller-supplied path")
        # A failed bridge may have emitted valid-looking bytes. They must
        # never become the published identity. A missing bridge stays empty.
        adapter.write_executable(bridge, "#!/bin/sh\nprintf '%s' "
                                 + shlex_quote(PRODUCT.read_text()) + "\nexit 1\n")
        check_scene("failed-transport", scene, ["", ""], env)
        bridge.unlink()
        check_scene("missing-bridge", scene, ["", ""], env)


def focus_contract() -> None:
    with tempfile.TemporaryDirectory(prefix="product-focus-") as temporary:
        directory = Path(temporary)
        bindir = directory / "bin"
        bindir.mkdir()
        env = {**os.environ, "PATH": str(bindir) + ":" + os.environ["PATH"]}
        adapter.FAILURES.clear()
        adapter.owner_bound_focus(env, bindir, directory)
        require(not adapter.FAILURES, "; ".join(adapter.FAILURES))



def main() -> int:
    qml_strings()
    cli_refusal_contract()
    help_source_contract()
    name = cli_contract()
    deployment_contract()
    docs_contract(name)
    desktop_surface_contract(name)
    bash_reader_contract()
    reader_contract()
    notification_contract(name)
    focus_contract()
    operation_contract()
    native_name_contract(name)
    shell_contract(name)
    print("Product display name contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
