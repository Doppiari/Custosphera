#!/usr/bin/env python3
"""Audit the canonical trust colours and every installed theme's palette.

Three invariants, all verifiable without a display:

  1. theme parity        - every theme defines the same tokens and keeps the
                           canonical trust colours unchanged
  2. WCAG contrast       - text remains readable on every background
  3. domain separation   - the five domains remain distinguishable and none
                           collides with a theme's accent

The canonical colours live in tools/palette/palette.yml. A theme's palette is
the one its renderer wrote to themes/<id>/rendered/hyperlab-palette-quickshell.json.
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

STRUCTURAL = ("base", "mantle", "surface", "overlay", "text", "subtext")
DOMAINS = ("dom_clean", "dom_dev", "dom_lab", "dom_dirty", "dom_services")
# HOST is neutral provenance, not a trust domain: it is deliberately excluded
# from hue separation so it can stay a desaturated control-plane grey, and is
# checked only for readability against every surface.
NEUTRAL_DOMAINS = ("dom_host",)
META = ("label", "note")

AA_NORMAL = 4.5
AA_LARGE = 3.0
HUE_MIN = 25.0          # minimum degrees between two domains
ACCENT_HUE_MIN = 20.0   # minimum degrees between a domain and the accent


def rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def luminance(value: str) -> float:
    def channel(c: int) -> float:
        s = c / 255
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4
    r, g, b = rgb(value)
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(a: str, b: str) -> float:
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def hue(value: str) -> float:
    r, g, b = (c / 255 for c in rgb(value))
    high, low = max(r, g, b), min(r, g, b)
    if high == low:
        return 0.0
    d = high - low
    if high == r:
        h = ((g - b) / d) % 6
    elif high == g:
        h = (b - r) / d + 2
    else:
        h = (r - g) / d + 4
    return h * 60


def hue_gap(a: str, b: str) -> float:
    d = abs(hue(a) - hue(b)) % 360
    return min(d, 360 - d)


APPEARANCE = STRUCTURAL + ("accent", "accent2", "ok", "warn", "bad")


def installed_themes(repo: Path) -> dict[str, dict[str, str]]:
    themes = {}
    for rendered in sorted(repo.glob("themes/*/rendered/hyperlab-palette-quickshell.json")):
        themes[rendered.parent.parent.name] = yaml.safe_load(rendered.read_text())
    return themes


def audit(path: Path) -> int:
    doc = yaml.safe_load(path.read_text())
    domains = doc.get("domains", {})
    themes = installed_themes(path.resolve().parents[2])
    failures: list[str] = []
    warnings: list[str] = []

    required_domains = set(DOMAINS)
    identity_tokens = required_domains | set(NEUTRAL_DOMAINS)
    print(f"=== 1. theme parity  ({len(themes)} themes, {len(APPEARANCE)} appearance tokens)")
    if not themes:
        failures.append("no installed theme under themes/*/rendered")
        print("  FAIL no installed theme")
    if set(domains) != identity_tokens:
        failures.append(
            "canonical domains: missing %s, extra %s"
            % (sorted(identity_tokens - set(domains)), sorted(set(domains) - identity_tokens))
        )
        print("  FAIL canonical domain token set")
    variants: dict[str, dict[str, str]] = {}
    for theme, palette in themes.items():
        missing = sorted(set(APPEARANCE) - set(palette))
        changed = sorted(token for token in identity_tokens
                         if str(palette.get(token, "")).lower() != str(domains.get(token, "")).lower())
        if missing or changed:
            failures.append(f"{theme}: missing {missing}, trust colours changed {changed}")
            print(f"  FAIL {theme}: missing {missing}, trust colours changed {changed}")
        else:
            print(f"  ok   {theme}")
        variants[theme] = {token: palette[token] for token in APPEARANCE if token in palette}
    variants = {theme: tokens for theme, tokens in variants.items() if set(tokens) == set(APPEARANCE)}

    print("\n=== 2. WCAG contrast (text on every background)")
    for variant, tokens in variants.items():
        print(f"  [{variant}]")
        for fg, floor in (("text", AA_NORMAL), ("subtext", AA_LARGE)):
            for bg in ("base", "mantle", "surface"):
                ratio = contrast(tokens[fg], tokens[bg])
                mark = "ok  " if ratio >= floor else "FAIL"
                if ratio < floor:
                    failures.append(f"{variant}: {fg} on {bg} = {ratio:.2f} (minimum {floor})")
                print(f"    {mark} {fg:8} on {bg:8} {ratio:5.2f}  (minimum {floor})")
        for token in NEUTRAL_DOMAINS:
            # HOST provenance carries no hue claim, so readability is the only
            # thing that must hold on every appearance.
            ratio = contrast(domains[token], tokens["mantle"])
            mark = "ok  " if ratio >= AA_LARGE else "FAIL"
            if ratio < AA_LARGE:
                failures.append(
                    f"{variant}: {token} on mantle = {ratio:.2f} (minimum {AA_LARGE})"
                )
            print(f"    {mark} {token:8} on mantle   {ratio:5.2f}  (minimum {AA_LARGE})")
        for token in ("accent", "accent2", "ok", "warn", "bad"):
            ratio = contrast(tokens[token], tokens["mantle"])
            mark = "ok  " if ratio >= AA_LARGE else "warn"
            if ratio < AA_LARGE:
                warnings.append(f"{variant}: {token} on mantle = {ratio:.2f}")
            print(f"    {mark} {token:8} on mantle   {ratio:5.2f}  (minimum {AA_LARGE})")

    print("\n=== 3. canonical five-domain separation")
    if required_domains.issubset(domains):
        worst = None
        for i, a in enumerate(DOMAINS):
            for b in DOMAINS[i + 1:]:
                gap = hue_gap(domains[a], domains[b])
                if worst is None or gap < worst[0]:
                    worst = (gap, a, b)
                if gap < HUE_MIN:
                    failures.append(
                        f"canonical domains: {a} and {b} are separated by {gap:.0f} degrees"
                    )
                    print(f"  FAIL {a} vs {b}: {gap:.0f} degrees")
        if worst is not None:
            print(
                f"  closest pair: {worst[1]} / {worst[2]} at "
                f"{worst[0]:.0f} degrees"
            )
        for variant, tokens in variants.items():
            print(f"  [{variant} accent]")
            for domain in DOMAINS:
                gap = hue_gap(domains[domain], tokens["accent"])
                if gap < ACCENT_HUE_MIN:
                    warnings.append(
                        f"{variant}: {domain} is {gap:.0f} degrees from the accent; "
                        "it needs a shape marker as well as colour"
                    )
                    print(f"    warn {domain} vs accent: {gap:.0f} degrees")

    print("\n" + "=" * 62)
    for item in warnings:
        print(f"WARNING  {item}")
    if failures:
        for item in failures:
            print(f"ERROR  {item}")
        print(f"PALETTE: {len(failures)} errors, {len(warnings)} warnings")
        return 1
    print(f"PALETTE: OK  ({len(warnings)} warnings)")
    return 0


if __name__ == "__main__":
    raise SystemExit(audit(Path(sys.argv[1] if len(sys.argv) > 1 else "palette.yml")))
