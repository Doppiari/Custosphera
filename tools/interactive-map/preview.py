#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Open the native map with a read-only local inventory snapshot or design fixture."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

import yaml


def read_inventory(arguments, result_type, accepted):
    try:
        result = subprocess.run(["hyperlabctl", "--json", *arguments], capture_output=True,
                                text=True, timeout=8, check=False)
        if result.returncode in accepted:
            value = json.loads(result.stdout)
            if isinstance(value, result_type):
                return value
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="use the approved illustrative inventory")
    args = parser.parse_args()
    here = Path(__file__).resolve().parent
    environment = {**os.environ, "QML_XHR_ALLOW_FILE_READ": "1"}
    with tempfile.TemporaryDirectory(prefix="custosphera-map-") as directory:
        if args.demo:
            snapshot = here / "demo-topology.json"
        else:
            networks = read_inventory(["net", "list"], list, {0, 2})
            machines = read_inventory(["machine", "inventory"], dict, {0})
            palette_path = here.parent / "palette/palette.yml"
            palette = yaml.safe_load(palette_path.read_text())["domains"]
            snapshot = Path(directory) / "inventory.json"
            snapshot.write_text(json.dumps({
                "networks": networks or [], "inventory": machines or {}, "palette": palette,
                "error": "Network inventory unavailable." if networks is None else ""
            }))
        return subprocess.run(["qml6", str(here / "Main.qml"), "--", snapshot.as_uri()],
                              env=environment, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
