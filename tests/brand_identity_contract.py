#!/usr/bin/env python3
"""Check the approved Custosphera identity of 2026-12-08 across the repository.

Avatar 01 is the official logo: one canonical SVG with exact geometry, a
byte-identical copy for the installer, deterministic exports and a manifest
that names them. The official taglines come from the manifest, and the
superseded tagline and the rejected cat-like art may not come back.
"""
from __future__ import annotations

import ast
import importlib.util
from pathlib import Path
import subprocess
import sys

import yaml

ROOT = Path(__file__).resolve().parents[1]
BRAND = ROOT / "tools/brand"
MANIFEST = BRAND / "manifest.yml"
WIZARD = ROOT / "bootstrap/tools/installation_wizard.py"
KEYS = ("official-taglines", "guardian-avatar", "guardian-network-identity", "guardian-animated",
        "guardian-static", "interactive-universe", "sphere-default-templates",
        "sphere-runtime-inventory", "unchanged", "superseded")
TAGLINES = {"en": "Guardian of Spheres.", "it": "Custode delle sfere."}
# The superseded tagline, spelled so that this file does not match itself.
SUPERSEDED = ("Guardian of " + "realms", "Custode dei " + "regni")
# The outline of the rejected cat-like Guardian's head (2026-12-05).
CAT = "M47 137 Q28 100 59 64"
# The cat survives only in Git history.
CAT_ALLOWED: set[str] = set()
SELF = {"tests/brand_identity_contract.py", "tools/brand/manifest.yml"}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"Brand identity contract: {message}")


def builder():
    spec = importlib.util.spec_from_file_location("build_avatar", BRAND / "build_avatar.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def left_out_of_archives(relative: str) -> list[str]:
    """The path and its directories that `git archive` would leave out.

    Git drops a file, or a whole directory, whose `export-ignore` attribute
    is set. A directory is asked for with its trailing slash, as Git asks.
    """
    path = Path(relative)
    asked = [relative, *(f"{parent.as_posix()}/" for parent in path.parents if parent != Path("."))]
    result = subprocess.run(["git", "-C", str(ROOT), "check-attr", "-z", "export-ignore", "--", *asked],
                            capture_output=True, text=True, check=False)
    require(result.returncode == 0, f"git check-attr failed for {relative}: {result.stderr.strip()}")
    fields = result.stdout.split("\0")[:-1]
    answers = dict(zip(fields[0::3], fields[2::3], strict=True))
    require(len(fields) == 3 * len(asked) and set(answers) == set(asked),
            f"git check-attr did not answer for {relative} and each of its directories")
    return [name for name in asked if answers[name] == "set"]


def avatar_contract(build) -> None:
    source = build.canonical()
    build.shapes(source)
    avatar = yaml.safe_load(MANIFEST.read_text())["guardian-avatar"]
    copies = avatar["copies"]
    require(isinstance(copies, list) and copies and all(isinstance(copy, str) for copy in copies),
            "the manifest names no copy of the avatar")
    for relative in copies:
        path = ROOT / relative
        require(path.is_file() and not path.is_symlink(), f"{relative} is missing or is not a regular file")
        require(path.read_bytes() == source, f"{relative} is not the canonical avatar 01")
    # A source archive carries the avatar and every copy: only the headless
    # ISO leaves the installer's out, and it does so in bootstrap/iso/build.
    for relative in (avatar["source"], *copies):
        ignored = left_out_of_archives(relative)
        require(not ignored,
                f"export-ignore keeps {relative} out of every source archive (set on {', '.join(ignored)})")
    # The geometry check must refuse a single moved point.
    moved = source.replace(b"M75 101 Q79 48", b"M75 101 Q79 49")
    require(moved != source, "the mutation did not change the avatar")
    try:
        build.shapes(moved)
    except ValueError:
        pass
    else:
        require(False, "a moved point in the hood was accepted as avatar 01")
    require(build.check() == 0, "the exports differ from tools/brand/build_avatar.py")


def manifest_contract(build) -> dict:
    manifest = yaml.safe_load(MANIFEST.read_text())
    for key in KEYS:
        require(key in manifest, f"manifest lacks {key}")
    taglines = manifest["official-taglines"]
    require({k: taglines[k] for k in TAGLINES} == TAGLINES, "official taglines changed")
    require(manifest["guardian-avatar"]["sha256"] == build.CANONICAL_SHA256,
            "manifest and builder name different avatars")
    require(manifest["guardian-avatar"]["source"] == "tools/brand/custosphera.svg",
            "manifest names another avatar source")
    product = yaml.safe_load((ROOT / "tools/product.yml").read_text())
    require(product == {"name": manifest["product"]["name"], "byline": manifest["product"]["byline"]},
            "tools/product.yml and the manifest name different products")
    return manifest


def installer_contract() -> None:
    tree = ast.parse(WIZARD.read_text())
    text = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "TEXT" for t in node.targets):
            text = ast.literal_eval(node.value)
    require(text is not None, "the installer has no TEXT table")
    for language, tagline in TAGLINES.items():
        require(text[language].get("tagline") == tagline, f"the installer's {language} tagline differs")
    require('self.t["tagline"]' in WIZARD.read_text(), "the welcome page does not show the tagline")


def tracked_text() -> dict[str, str]:
    names = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True,
                           check=True).stdout.decode().split("\0")
    files = {}
    for name in filter(None, names):
        path = ROOT / name
        if name in SELF or not path.is_file():
            continue
        try:
            files[name] = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
    return files


def history_contract() -> None:
    files = tracked_text()
    for name, content in files.items():
        for phrase in SUPERSEDED:
            require(phrase not in content, f"{name} still uses the superseded tagline")
    cats = {name for name, content in files.items() if CAT in content}
    require(cats <= CAT_ALLOWED, "the rejected cat-like Guardian is back in " + ", ".join(sorted(cats - CAT_ALLOWED)))


def main() -> int:
    if not (ROOT / ".git").exists():
        print("Brand identity contract: SKIP (not a Git checkout)")
        return 0
    build = builder()
    manifest_contract(build)
    avatar_contract(build)
    installer_contract()
    history_contract()
    print("Brand identity contract: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
