#!/usr/bin/env python3
"""On the host a trust colour changes in one frame, and windows move in 160 ms.

The frames of a fade from one network's colour to another show colours that
belong to no network. The rendered production configuration runs in real Lua
against a recorder that keeps every animation it sets, in order; the lengths
are compared with the motion scale of Tokens.qml.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import NamedTuple

from jinja2 import Environment, StrictUndefined

ROOT = Path(__file__).resolve().parents[1]
HYPRLAND = ROOT / "roles/host_desktop_hyprland/templates/hyprland.lua.j2"
TOKENS = ROOT / "roles/host_desktop_common/files/quickshell/hyperlab/Tokens.qml"

# Every leaf that blends one colour into another around a window.
TRUST_COLOUR_LEAVES = ("border", "borderangle", "fadeShadow", "fadeGlow")
# The one a Hyprland may not know; a refusal of any other must be seen.
OPTIONAL_LEAF = "fadeGlow"
# Which token of the shell gives each compositor leaf its length.
MOTION = {
    "global": "motionEnter",
    "windowsOut": "motionExit",
    "layersOut": "motionExit",
    "fadeOut": "motionExit",
    "workspaces": "motionWorkspace",
}

# arg[2] is a leaf whose animation raises, or "". Everything that is not an
# animation or a curve is accepted and does nothing.
LUA_RECORDER = r"""
local anything
anything = setmetatable({}, {
    __index = function() return anything end, __call = function() return anything end })
package.preload.hyperlab_input = function() return anything end
package.preload.hyperlab_palette = function() return anything end
os.execute = function() error("host execution forbidden") end
io.popen = function() error("host execution forbidden") end

local function emit(...)
    local fields = {...}
    for index, value in ipairs(fields) do
        fields[index] = type(value) == "number" and string.format("%.17g", value)
                        or tostring(value)
        assert(not fields[index]:find("[\t\n]"))
    end
    io.write(table.concat(fields, "\t"), "\n")
end
local binds = 0
hl = setmetatable({
    animation = function(value)
        if value.leaf == arg[2] then error("refused leaf " .. value.leaf) end
        emit("animation", value.leaf, tostring(value.enabled), value.speed or "",
             value.bezier or "", value.spring or "", value.style or "")
    end,
    curve = function(name, value)
        local points = value.points or {}
        assert(value.type == "bezier" and #points == 2, name .. " is not a bezier of two points")
        emit("curve", name, points[1][1], points[1][2], points[2][1], points[2][2])
    end,
    bind = function() binds = binds + 1 end,
}, { __index = function() return anything end })
dofile(arg[1])
emit("end", binds)
"""


class Animation(NamedTuple):
    leaf: str
    enabled: str
    speed: str
    bezier: str
    spring: str
    style: str


class Run(NamedTuple):
    animations: list[Animation]
    curves: dict[str, tuple[float, ...]]
    binds: int


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"Host trust colour animation contract: {message}")


def execute(refused: str = "") -> subprocess.CompletedProcess[str]:
    """The rendered configuration, run by real Lua against the recorder."""
    lua = shutil.which("lua")
    require(lua is not None, "real Lua is required to execute the production configuration")
    source = Environment(undefined=StrictUndefined).from_string(
        HYPRLAND.read_text(encoding="utf-8")
    ).render(host_desktop_hyprland_monitor_scale=1.25)
    with tempfile.TemporaryDirectory(prefix="hyperlab-host-motion-") as directory:
        config = Path(directory) / "hyprland.lua"
        config.write_text(source, encoding="utf-8")
        return subprocess.run(
            [str(lua), "-", str(config), refused], input=LUA_RECORDER,
            capture_output=True, text=True, timeout=10, check=False)


def recorded(refused: str = "") -> Run:
    result = execute(refused)
    require(result.returncode == 0,
            f"the configuration did not run to its end (refused leaf: {refused or 'none'}): "
            f"{result.stderr.strip()}")
    rows = [line.split("\t") for line in result.stdout.splitlines()]
    require(bool(rows) and rows[-1][0] == "end", "the recorder did not see the end")
    curves: dict[str, tuple[float, ...]] = {}
    for row in rows:
        if row[0] == "curve":
            require(row[1] not in curves, f"the curve {row[1]} is defined twice")
            curves[row[1]] = tuple(float(value) for value in row[2:])
    return Run([Animation(*row[1:]) for row in rows if row[0] == "animation"],
               curves, int(rows[-1][1]))


def last(run: Run, leaf: str) -> Animation:
    """What holds for a leaf: Hyprland keeps the last call."""
    calls = [call for call in run.animations if call.leaf == leaf]
    require(bool(calls), f"the configuration never sets the leaf {leaf}")
    return calls[-1]


def check_trust_colours(run: Run) -> None:
    for leaf in TRUST_COLOUR_LEAVES:
        require(last(run, leaf).enabled == "false", f"{leaf} still fades between two colours")
    for call in run.animations:
        require(call.leaf not in TRUST_COLOUR_LEAVES or call.enabled == "false",
                f"a call turns the fade of {call.leaf} on: {call}")


def check_refusals(run: Run) -> None:
    """A Hyprland without fadeGlow gets the rest; any other refusal is seen."""
    without = recorded(OPTIONAL_LEAF)
    require(without.animations == [call for call in run.animations if call.leaf != OPTIONAL_LEAF]
            and without.binds == run.binds > 0,
            f"a refused {OPTIONAL_LEAF} cost the configuration something else")
    for leaf in TRUST_COLOUR_LEAVES:
        if leaf == OPTIONAL_LEAF:
            continue
        result = execute(leaf)
        require(result.returncode != 0 and f"refused leaf {leaf}" in result.stderr,
                f"a refused {leaf} was swallowed")


def token_ms(name: str) -> int:
    values = re.findall(
        rf"^    readonly property int {name}: tokens\.reducedMotion \? 0 : (\d+)$",
        TOKENS.read_text(encoding="utf-8"), flags=re.MULTILINE)
    require(len(values) == 1, f"Tokens.qml does not give {name} one length")
    return int(values[0])


def eased(points: tuple[float, ...], t: float) -> tuple[float, float]:
    """The point of a bezier from (0, 0) to (1, 1) at the parameter t."""
    x1, y1, x2, y2 = points
    first, second, third = 3 * t * (1 - t) ** 2, 3 * t ** 2 * (1 - t), t ** 3
    return first * x1 + second * x2 + third, first * y1 + second * y2 + third


def check_motion(run: Run) -> None:
    for leaf, token in MOTION.items():
        call = last(run, leaf)
        require(call.enabled == "true" and call.speed != "", f"{leaf} has no length: {call}")
        # Hyprland counts in tenths of a second, the shell in milliseconds.
        require(abs(float(call.speed) * 100 - token_ms(token)) < 1e-6,
                f"{leaf} lasts {float(call.speed) * 100:g} ms, "
                f"{token} of the shell {token_ms(token)}")
        require(call.bezier in run.curves and call.spring == "",
                f"{leaf} does not use the curve of the shell: {call}")
        # OutCubic, the curve of the shell's own animations: it never passes
        # its end, so nothing bounces.
        for step in range(21):
            x, y = eased(run.curves[call.bezier], step / 20)
            require(abs(y - (1 - (1 - x) ** 3)) < 1e-3, f"the curve of {leaf} is not OutCubic")
    longest = float(last(run, "global").speed)
    for call in run.animations:
        require(call.enabled != "true" or (call.speed != "" and float(call.speed) <= longest),
                f"{call.leaf} lasts longer than global: {call}")
    require(last(run, "workspaces").style == "slide", "workspaces do not slide")


def main() -> int:
    run = recorded()
    check_trust_colours(run)
    check_refusals(run)
    check_motion(run)
    print("Host trust colour animation contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
