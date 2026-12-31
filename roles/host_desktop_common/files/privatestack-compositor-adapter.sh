#!/usr/bin/env bash
set -euo pipefail

# HyperLab host compositor adapter.
#
# Owns compositor IPC translation only.
# Theme order, keyboard policy, trust, wallpaper selection and application
# opacity policy deliberately remain in their high-level controllers. The list
# of windows repeats what the surface provenance resolver answers and decides
# nothing about trust itself.

readonly backend_timeout=${HYPERLAB_COMPOSITOR_TIMEOUT_SECONDS:-5}

# Event watchers re-publish their snapshot when this many seconds have passed
# since the last one they published, so a healthy stream with no events, or
# with only events a watcher ignores, is still observably alive. The shell
# treats about three missed heartbeats as stale; inactivity is not failure.
# Tests may shorten it; anything outside 1-60 falls back to the reviewed 30.
watch_heartbeat_seconds=${HYPERLAB_WATCH_HEARTBEAT_SECONDS:-30}
if ! [[ ${watch_heartbeat_seconds} =~ ^[1-9][0-9]?$ ]] ||
   (( watch_heartbeat_seconds > 60 ))
then
    watch_heartbeat_seconds=30
fi
readonly watch_heartbeat_seconds

# Reads one event line into event_line, waiting at most TIMEOUT seconds
# (default: one heartbeat). Returns 0 for an event, 1 for a quiet heartbeat
# interval, and 2 when the stream has ended.
event_line=""

read_event() {
    local timeout=${1:-${watch_heartbeat_seconds}}
    local status

    if IFS= read -r -t "${timeout}" event_line; then
        return 0
    else
        status=$?
    fi

    if (( status > 128 )); then
        return 1
    fi

    return 2
}

# A watcher that ignores some of the events it reads measures its heartbeat
# from the last published snapshot, not from the last event: an ignored
# event must neither publish nor postpone the next heartbeat.
heartbeat_due_us=0
heartbeat_left=""
clock_now=0

# Puts the current time in microseconds into clock_now.
clock_us() {
    local now

    # EPOCHREALTIME carries the locale's decimal point and six fractional
    # digits; the digits alone are microseconds.
    now=${EPOCHREALTIME:-}
    now=${now//[!0-9]/}

    [[ ${now} =~ ^[0-9]{7,}$ ]] || {
        printf 'the shell clock is unavailable\n' >&2
        return 1
    }

    clock_now=${now}
}

# Called right before a snapshot is published.
heartbeat_arm() {
    clock_us || return 1
    heartbeat_due_us=$(( clock_now + watch_heartbeat_seconds * 1000000 ))
}

# Puts the time left until the heartbeat into heartbeat_left as S.UUUUUU.
# Returns 1 when the heartbeat is due. A deadline more than one heartbeat
# away means the wall clock moved back; it is pulled in to one heartbeat so
# the bound never grows.
heartbeat_wait() {
    local left

    clock_us || return 1
    left=$(( heartbeat_due_us - clock_now ))

    if (( left > watch_heartbeat_seconds * 1000000 )); then
        heartbeat_due_us=$(( clock_now + watch_heartbeat_seconds * 1000000 ))
        left=$(( watch_heartbeat_seconds * 1000000 ))
    fi

    (( left > 0 )) || return 1

    printf -v heartbeat_left '%d.%06d' \
        $(( left / 1000000 )) \
        $(( left % 1000000 ))
}

# Reads the next event of a Hyprland stream, or reports the heartbeat when it
# is due. Same statuses as read_event.
read_event_until_heartbeat() {
    heartbeat_wait || return 1
    read_event "${heartbeat_left}"
}

usage() {
    cat >&2 <<'EOF'
usage:
  privatestack-compositor-adapter backend
  privatestack-compositor-adapter product-identity
  privatestack-compositor-adapter workspaces-json
  privatestack-compositor-adapter workspace-watch
  privatestack-compositor-adapter workspace-select SLOT
  privatestack-compositor-adapter keyboard-set LAYOUT INDEX ORDER_CSV
  privatestack-compositor-adapter wallpaper-set ABSOLUTE_IMAGE
  privatestack-compositor-adapter reload
  privatestack-compositor-adapter fullscreen-toggle
  privatestack-compositor-adapter shell-window-focus
  privatestack-compositor-adapter focused-window
  privatestack-compositor-adapter focused-window-json
  privatestack-compositor-adapter focused-window-watch
  privatestack-compositor-adapter opacity-set VALUE
  privatestack-compositor-adapter window-identities-json
  privatestack-compositor-adapter windows-watch
  privatestack-compositor-adapter windows-list
  privatestack-compositor-adapter focus-accent-set WINDOW_ID #RRGGBB STABLE_ID [#INACTIVE]
  privatestack-compositor-adapter focus-accent-clear WINDOW_ID #ACTIVE STABLE_ID [#INACTIVE]
  privatestack-compositor-adapter dpms enable|disable
  privatestack-compositor-adapter native-bar show|hide|toggle
  privatestack-compositor-adapter session-exit
EOF
}

detect_backend() {
    case ${HYPERLAB_COMPOSITOR_BACKEND:-} in
        sway|hyprland)
            printf '%s\n' \
                "${HYPERLAB_COMPOSITOR_BACKEND}"
            return 0
            ;;
        "")
            ;;
        *)
            printf \
                'unsupported HYPERLAB_COMPOSITOR_BACKEND=%s\n' \
                "${HYPERLAB_COMPOSITOR_BACKEND}" \
                >&2
            return 2
            ;;
    esac

    if [[ -n ${HYPRLAND_INSTANCE_SIGNATURE:-} ]]; then
        printf 'hyprland\n'
        return 0
    fi

    if [[ -n ${SWAYSOCK:-} ]]; then
        printf 'sway\n'
        return 0
    fi

    printf \
        'cannot determine active compositor backend\n' \
        >&2
    return 3
}

run_swaymsg() {
    command timeout \
        --signal=TERM \
        --kill-after=1s \
        "${backend_timeout}s" \
        swaymsg \
        "$@"
}

run_hyprctl() {
    command timeout \
        --signal=TERM \
        --kill-after=1s \
        "${backend_timeout}s" \
        hyprctl \
        "$@"
}

run_hyprshutdown() {
    command timeout \
        --signal=TERM \
        --kill-after=1s \
        "${backend_timeout}s" \
        hyprshutdown
}

focused_sway() {
    run_swaymsg -r -t get_tree |
        python3 -c '
import json
import sys


def find(node):
    if node.get("focused"):
        return node

    for key in ("nodes", "floating_nodes"):
        for child in node.get(key, []):
            result = find(child)

            if result is not None:
                return result

    return None


node = find(json.load(sys.stdin)) or {}
identity = node.get("id", "")
app = (
    node.get("app_id")
    or (node.get("window_properties") or {}).get("class")
    or ""
)

if identity != "":
    print(f"{identity}\t{app}")
'
}

focused_hyprland() {
    run_hyprctl activewindow -j |
        python3 -c '
import json
import sys


node = json.load(sys.stdin)
identity = node.get("address") or ""
app = (
    node.get("class")
    or node.get("initialClass")
    or ""
)

if identity:
    print(f"{identity}\t{app}")
'
}


focused_sway_json() {
    run_swaymsg -r -t get_tree |
        python3 -c '
import json
import sys


def find(node):
    if node.get("focused"):
        return node

    for key in ("nodes", "floating_nodes"):
        for child in node.get(key, []):
            result = find(child)

            if result is not None:
                return result

    return None


node = find(json.load(sys.stdin))

if node is None:
    payload = {
        "pid": None,
        "app_id": "",
        "window_id": "",
        "title": "",
        "fullscreen": False,
        "xwayland": False,
    }
else:
    raw_pid = node.get("pid")
    pid = (
        raw_pid
        if isinstance(raw_pid, int)
        and not isinstance(raw_pid, bool)
        and raw_pid > 0
        else None
    )

    payload = {
        "pid": pid,
        "app_id": (
            node.get("app_id")
            or (node.get("window_properties") or {}).get("class")
            or ""
        ),
        "window_id": str(node.get("id") or ""),
        "title": node.get("name") or "",
        # 1 is workspace fullscreen, 2 global fullscreen.
        "fullscreen": node.get("fullscreen_mode") in (1, 2),
        # An X11 client declares its own PID (_NET_WM_PID). Only Sway
        # naming the Wayland shell clears the flag.
        "xwayland": node.get("shell") != "xdg_shell",
    }

print(
    json.dumps(
        payload,
        separators=(",", ":"),
        sort_keys=True,
    )
)
'
}

focused_hyprland_json() {
    run_hyprctl activewindow -j |
        python3 -c '
import json
import sys


node = json.load(sys.stdin)

raw_pid = node.get("pid")
pid = (
    raw_pid
    if isinstance(raw_pid, int)
    and not isinstance(raw_pid, bool)
    and raw_pid > 0
    else None
)

payload = {
    "pid": pid,
    "app_id": (
        node.get("class")
        or node.get("initialClass")
        or ""
    ),
    "window_id": str(
        node.get("address")
        or ""
    ),
    "title": node.get("title") or "",
    # Hyprland 0.56 FSMODE_FULLSCREEN; 1 is maximized, which keeps the
    # border and the bar.
    "fullscreen": node.get("fullscreen") == 2,
    # An X11 client declares its own PID (_NET_WM_PID). Only Hyprland
    # saying false clears the flag; nothing focused is no client at all.
    "xwayland": bool(node) and node.get("xwayland") is not False,
}

print(
    json.dumps(
        payload,
        separators=(",", ":"),
        sort_keys=True,
    )
)
'
}

focused_window_json() {
    case ${backend} in
        sway)
            focused_sway_json
            ;;
        hyprland)
            focused_hyprland_json
            ;;
    esac
}

focused_watch_sway() {
    local status

    focused_sway_json

    while true; do
        status=0
        read_event || status=$?
        (( status == 2 )) && break
        focused_sway_json
    done < <(
        command swaymsg \
            -m \
            -t subscribe \
            '["window","workspace"]'
    )
}

# The compositor's event lines, one per line, until the socket closes. Only
# for a process substitution: it replaces that subshell, so no shell stays
# behind between a watcher and its reader.
#
# With the command socket's path as a second argument it also answers whether
# the desktop is bare, and where the pointer is: requests come on descriptor 3
# and answers go to descriptor 4, which the caller must have opened. Without
# it nothing reads or writes them.
hyprland_events() {
    exec python3 - "$@" <<'PY_INNER'
import json
import os
import re
import socket
import sys
import threading
import time


def guardian_observation(selected: str, slot: int, lock: object, monitors: object,
                         workspace: object, cursor: object = None) -> dict:
    if not isinstance(lock, dict) or lock.get("locked") is not False or not isinstance(monitors, list):
        return {}
    seen = set()
    focused = []
    for monitor in monitors:
        if not isinstance(monitor, dict):
            return {}
        name = monitor.get("name")
        special = monitor.get("specialWorkspace")
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", name)
                or name in seen or not isinstance(special, dict) or type(special.get("id")) is not int
                or any(type(monitor.get(key)) is not bool for key in ("focused", "dpmsStatus", "disabled"))):
            return {}
        seen.add(name)
        if monitor["focused"]:
            focused.append(monitor)
    if len(focused) != 1 or focused[0]["name"] != selected:
        return {}
    active = focused[0]
    if not active["dpmsStatus"] or active["disabled"] or active["specialWorkspace"]["id"] != 0:
        return {}
    # A connector can stay focused across workspace changes. Even when
    # an event was missed, require the same empty slot in this batch.
    current = active.get("activeWorkspace")
    if (not isinstance(current, dict) or type(current.get("id")) is not int or current["id"] != slot
            or not isinstance(workspace, dict) or workspace.get("monitor") != selected
            or type(workspace.get("id")) is not int or workspace["id"] != slot
            or type(workspace.get("windows")) is not int or workspace["windows"] != 0
            or workspace.get("hasfullscreen") is not False):
        return {}
    result = {"output": selected}
    if isinstance(cursor, dict) and all(type(cursor.get(key)) is int and abs(cursor[key]) < 2**31
                                        for key in ("x", "y")):
        result.update(x=cursor["x"], y=cursor["y"])
    return result


def unique_fields(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate observation field")
        result[key] = value
    return result


def sample_desktop(path: str, selected: str, slot: int, with_cursor: bool) -> dict:
    request = b"[[BATCH]]j/locked;j/monitors;j/activeworkspace" + (b";j/cursorpos" if with_cursor else b"")
    deadline = time.monotonic() + 0.4
    data = bytearray()
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(0.4)
            client.connect(path)
            client.sendall(request)
            while len(data) <= 65536:
                client.settimeout(deadline - time.monotonic())
                chunk = client.recv(4096)
                if not chunk:
                    break
                data.extend(chunk)
        replies = re.split(rb"\n{3,}", data.strip())
        if len(data) <= 65536 and len(replies) == (4 if with_cursor else 3):
            values = [json.loads(reply, object_pairs_hook=unique_fields) for reply in replies]
            return guardian_observation(selected, slot, *values)
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def observe_desktop(path: str) -> None:
    # The shell sends only a sequence, connector, slot and pointer opt-in.
    # A prior positive sample on that workspace is also required.
    previous = None
    with os.fdopen(3, "rb") as requests:
        while line := requests.readline(96):
            request = re.fullmatch(rb"([1-9][0-9]{0,9}) ([A-Za-z0-9._-]{1,64}) ([1-9]) ([01])\n", line)
            if not request:
                return
            selected = request[2].decode("ascii")
            slot = int(request[3])
            with_cursor = previous == (selected, slot) and request[4] == b"1"
            report = sample_desktop(path, selected, slot, with_cursor)
            previous = (selected, slot) if report else None
            # One atomic line on the workspace stream, separate from its
            # event reader. A slow desktop reply cannot delay a heartbeat.
            message = {"guardian_request": int(request[1]), "observation": report}
            os.write(4, (json.dumps(message, separators=(",", ":")) + "\n").encode())


# This script arrived on the heredoc pipe, now spent. A pipe left open with
# no writer is a channel the surface provenance proof cannot account for, so
# the shell would read Unknown: standard input becomes /dev/null.
spent = os.open(os.devnull, os.O_RDONLY)
os.dup2(spent, 0)
os.close(spent)

path = sys.argv[1]

connection = socket.socket(
    socket.AF_UNIX,
    socket.SOCK_STREAM,
)
connection.connect(path)

if len(sys.argv) > 2:
    threading.Thread(target=observe_desktop, args=(sys.argv[2],), daemon=True).start()

buffer = ""

while True:
    chunk = connection.recv(4096)

    if not chunk:
        break

    buffer += chunk.decode(
        "utf-8",
        errors="replace",
    )

    while "\n" in buffer:
        line, buffer = buffer.split("\n", 1)
        print(line, flush=True)
PY_INNER
}

focused_publish_hyprland() {
    heartbeat_arm || return 1
    focused_hyprland_json
}

focused_watch_hyprland() {
    local runtime_dir socket_path status

    focused_publish_hyprland

    runtime_dir=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
    socket_path="${runtime_dir}/hypr/${HYPRLAND_INSTANCE_SIGNATURE}/.socket2.sock"

    [[ -S ${socket_path} ]] || {
        printf \
            'Hyprland event socket is unavailable: %s\n' \
            "${socket_path}" \
            >&2
        return 4
    }

    while true; do
        status=0
        read_event_until_heartbeat || status=$?
        (( status == 2 )) && break

        if (( status == 1 )); then
            focused_publish_hyprland
            continue
        fi

        case ${event_line} in
            activewindow\>\>*|\
            activewindowv2\>\>*|\
            fullscreen\>\>*|\
            closewindow\>\>*|\
            openwindow\>\>*|\
            workspace\>\>*|\
            workspacev2\>\>*)
                focused_publish_hyprland
                ;;
        esac
    done < <(hyprland_events "${socket_path}")
}

focused_window_watch() {
    case ${backend} in
        sway)
            focused_watch_sway
            ;;
        hyprland)
            focused_watch_hyprland
            ;;
    esac
}

# Every mapped window, for the border of each one. `visible` says whether it
# can be on screen now: shown, and on the active or special workspace of a
# monitor, or pinned. Two snapshots taken one after the other can disagree for
# a moment; the event that changed them publishes again.
windows_snapshot_hyprland() {
    {
        run_hyprctl clients -j || return 1
        run_hyprctl monitors -j || return 1
    } |
        python3 -c '
import json
import re
import sys


def number(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


decoder = json.JSONDecoder()
text = sys.stdin.read().lstrip()
clients, end = decoder.raw_decode(text)
monitors, _ = decoder.raw_decode(text[end:].lstrip())

shown = set()
for monitor in monitors:
    for key in ("activeWorkspace", "specialWorkspace"):
        workspace = number((monitor.get(key) or {}).get("id"))
        # Hyprland answers 0 for "no special workspace".
        if workspace:
            shown.add(workspace)

windows = []
for node in clients:
    address, stable = node.get("address"), node.get("stableId")
    if not (
        node.get("mapped", True) is True
        and isinstance(address, str)
        and re.fullmatch(r"0x[0-9a-f]{1,16}", address)
        and isinstance(stable, str)
        and re.fullmatch(r"[0-9a-fA-F]{1,16}", stable)
    ):
        continue
    pid = number(node.get("pid"))
    app_id = node.get("class") or node.get("initialClass") or ""
    workspace = number((node.get("workspace") or {}).get("id"))
    windows.append({
        "window_id": address,
        "stable_id": stable.lower(),
        "pid": pid if pid is not None and pid > 0 else None,
        "app_id": app_id if isinstance(app_id, str) else "",
        # Only Hyprland saying false clears the flag, as for the focused one.
        "xwayland": node.get("xwayland") is not False,
        "visible": (
            node.get("visible", True) is True
            and node.get("hidden") is not True
            and (node.get("pinned") is True or workspace in shown)
        ),
    })

print(json.dumps({"windows": windows}, separators=(",", ":"), sort_keys=True))
'
}

windows_publish_hyprland() {
    heartbeat_arm || return 1
    windows_snapshot_hyprland
}

windows_watch_hyprland() {
    local runtime_dir socket_path status

    windows_publish_hyprland

    runtime_dir=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
    socket_path="${runtime_dir}/hypr/${HYPRLAND_INSTANCE_SIGNATURE}/.socket2.sock"

    [[ -S ${socket_path} ]] || {
        printf \
            'Hyprland event socket is unavailable: %s\n' \
            "${socket_path}" \
            >&2
        return 4
    }

    while true; do
        status=0
        read_event_until_heartbeat || status=$?
        (( status == 2 )) && break

        if (( status == 1 )); then
            windows_publish_hyprland
            continue
        fi

        # A focus change is not listed: no window opens, closes or comes on
        # screen with it, and the compositor itself moves the focus mark.
        case ${event_line} in
            openwindow\>\>*|\
            closewindow\>\>*|\
            movewindowv2\>\>*|\
            workspacev2\>\>*|\
            moveworkspacev2\>\>*|\
            activespecial\>\>*|\
            fullscreen\>\>*|\
            togglegroup\>\>*|\
            moveintogroup\>\>*|\
            moveoutofgroup\>\>*)
                windows_publish_hyprland
                ;;
        esac
    done < <(hyprland_events "${socket_path}")
}

# Every mapped window: its workspace, its place and size as shares of its own
# screen, and what the surface provenance resolver answers for it. The titles
# and names a window gives itself stay in here: the class goes to the
# resolver, as for the borders, and nothing of either is published.
#
# Reading one window can take the resolver a third of a second, so up to four
# of them share the questions, and none is asked after ASKING_SECONDS: a Host
# answer holds for one second only. A window without an answer by then is not
# verified.
windows_list_hyprland() {
    python3 -c '
import collections
import json
import os
import re
import selectors
import signal
import subprocess
import sys
import threading
import time

# Whoever shows the list started its own clock before this one, so a time
# counted from here is never later on that clock than the thing it is about.
STARTED = time.monotonic()
RESOLVER = "/usr/local/bin/privatestack-surface-provenance"
WINDOW_LIMIT = 200
RESOLVERS = 4
ASKING_SECONDS = 0.9
COMPOSITOR_SECONDS = 0.7
HOST_SECONDS = 1.0
# The longest line the resolver reads. It refuses a longer one without saying
# which question it was, and a Machine chooses how long its names are.
QUESTION_LIMIT = 16384
READ = {
    "address", "mapped", "at", "size", "workspace", "monitor", "pid", "class", "initialClass",
    "xwayland", "id", "x", "y", "width", "height", "scale", "transform",
}


def fields(pairs):
    names = [name for name, _ in pairs if name in READ]
    if len(set(names)) != len(names):
        raise ValueError("a field is given twice")
    return dict(pairs)


def once(pairs):
    if len({name for name, _ in pairs}) != len(pairs):
        raise ValueError("a field is given twice")
    return dict(pairs)


def no_number(_name):
    raise ValueError("not a number")


def whole(value):
    return value if type(value) is int else None


def pair(value):
    return value if isinstance(value, list) and [type(part) for part in value] == [int, int] else None


def whole_answer(client):
    """All the client prints, once it has ended; ValueError when it is late.

    Its end is seen and not waited for, so its number stays its own.
    """
    until = time.monotonic() + COMPOSITOR_SECONDS
    parts = []
    ended = os.pidfd_open(client.pid)
    try:
        with selectors.DefaultSelector() as pending:
            pending.register(client.stdout, selectors.EVENT_READ)
            pending.register(ended, selectors.EVENT_READ)
            while pending.get_map():
                left = until - time.monotonic()
                ready = pending.select(left) if left > 0 else []
                if not ready:
                    raise ValueError("the compositor did not answer")
                for key, _ in ready:
                    part = os.read(key.fd, 65536) if key.fileobj is client.stdout else b""
                    parts.append(part)
                    if not part:
                        pending.unregister(key.fileobj)
        # The wait for the last event can end later than it was asked to.
        if time.monotonic() >= until:
            raise ValueError("the compositor did not answer in time")
    finally:
        os.close(ended)
    return b"".join(parts)


def compositor_rows(what):
    """One whole answer of the compositor; ValueError or OSError without it.

    Each answer has its own output and its own exit status, so nothing one
    command prints can stand for the other. Whoever asks is looking for a
    window now: both must fail well inside two seconds. The limit is on the
    end of the answer, not only on the client, because a process the client
    started can hold the output open. The client does not get the error
    output of this command: a process that leaves the group is not killed,
    and could keep whoever reads that output waiting.
    """
    with subprocess.Popen(
            ["hyprctl", what, "-j"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, start_new_session=True) as client:
        try:
            answer = whole_answer(client)
        finally:
            # On every way out, and before the client is waited for: until then
            # no other group can have its number. Leaving the block waits.
            os.killpg(client.pid, signal.SIGKILL)
    if client.returncode != 0:
        raise ValueError("the compositor failed")
    # A title can hold any byte a client sends, a line break included.
    rows = json.loads(answer.decode("utf-8", errors="replace"), strict=False,
                      object_pairs_hook=fields, parse_constant=no_number)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("not a list")
    return rows


def read_compositor():
    """The mapped windows, and the screens by number."""
    clients, monitors = compositor_rows("clients"), compositor_rows("monitors")
    windows = [node for node in clients if node.get("mapped", True) is True]
    names = [node.get("address") for node in windows]
    if not all(isinstance(name, str) and re.fullmatch(r"0x[0-9a-f]{1,16}", name) for name in names):
        raise ValueError("a window without an address")
    if len(set(names)) != len(names):
        raise ValueError("a window is listed twice")
    numbers = [whole(monitor.get("id")) for monitor in monitors]
    if None in numbers:
        raise ValueError("a screen without a number")
    if len(set(numbers)) != len(numbers):
        raise ValueError("a screen is listed twice")
    return windows, dict(zip(numbers, monitors))


def place(node, monitors):
    """What the window covers of its screen, cut at the edges; else nulls."""
    unknown = dict.fromkeys(("x", "y", "width", "height"))
    at, size = pair(node.get("at")), pair(node.get("size"))
    number = whole(node.get("monitor"))
    monitor = monitors.get(number) if number is not None else None
    if at is None or size is None or min(size) < 0 or monitor is None:
        return unknown
    corner = [whole(monitor.get(key)) for key in ("x", "y")]
    pixels = [whole(monitor.get(key)) for key in ("width", "height")]
    scale, transform = monitor.get("scale"), whole(monitor.get("transform"))
    if (None in corner or None in pixels or min(pixels) <= 0 or type(scale) not in (int, float)
            or not 0.01 <= scale <= 100 or transform not in range(8)):
        return unknown
    # The mode is in pixels of the panel; windows stand in the scaled layout,
    # and every odd transform turns the screen on its side.
    if transform % 2:
        pixels.reverse()
    edges = []
    for axis in (0, 1):
        extent = pixels[axis] / scale
        start = (at[axis] - corner[axis]) / extent
        edges.append([round(min(1.0, max(0.0, edge)), 4) for edge in (start, start + size[axis] / extent)])
    return {
        "x": edges[0][0], "y": edges[1][0],
        "width": round(edges[0][1] - edges[0][0], 4),
        "height": round(edges[1][1] - edges[1][0], 4),
    }


def question(node):
    pid = whole(node.get("pid"))
    app_id = node.get("class") or node.get("initialClass") or ""
    return {
        "pid": pid if pid is not None and pid > 0 else None,
        "app_id": app_id if isinstance(app_id, str) else "",
        "window_id": node["address"],
        # Only Hyprland saying false clears the flag, as for the focused one.
        "xwayland": node.get("xwayland") is not False,
    }


def agrees(said, **expected):
    """Every one of these is there, with this value and of this type."""
    return all(name in said and type(said[name]) is type(value) and said[name] == value
               for name, value in expected.items())


def ask(waiting, started, answers):
    """One resolver: ask about the next window until none waits."""
    try:
        resolver = subprocess.Popen(
            [RESOLVER, "stream"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0)
    except OSError:
        return
    started.append(resolver)
    while True:
        try:
            index, surface = waiting.popleft()
        except IndexError:
            return
        line = json.dumps({"request": index + 1, "surface": surface})
        if len(line) > QUESTION_LIMIT:
            answers[index] = None
            continue
        asked = time.monotonic()
        try:
            resolver.stdin.write(line.encode() + b"\n")
            reply = json.loads(resolver.stdout.readline(65536), object_pairs_hook=once, parse_constant=no_number)
        except (OSError, ValueError, RecursionError):
            reply = None
        if not isinstance(reply, dict) or not agrees(reply, schema=1, request=index + 1):
            # What it says next could be about another window.
            answers[index] = None
            return
        answers[index] = (asked, reply)


def judge(surface, reply):
    """State, Machine, network and reason: the word of the resolver or none.

    An answer that says two things proves neither.
    """
    nothing = ("unverified", None, None, "resolver-unavailable")
    said = reply.get("provenance") if agrees(reply, status="ok") else None
    if not isinstance(said, dict) or not agrees(
            said, schema=1, guest_metadata_authoritative=False, pid=surface["pid"]):
        return nothing
    trust, domain, reason = said.get("trust"), said.get("domain"), said.get("reason")
    if agrees(said, resolved=False, presentation_identity="host", trust=None, trust_source=None,
              domain=None, network_profile=None, wallpaper_allowed=False, rgb_allowed=False):
        reason = said.get("transport_refusal", reason)
        if isinstance(reason, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", reason):
            return "unverified", None, None, reason
        return nothing
    if surface["pid"] is None or surface["xwayland"] or "transport_refusal" in said:
        return nothing
    if agrees(said, resolved=True, surface_class="host-native", presentation_identity="host", trust="host",
              trust_source="host-native", domain=None, network_profile=None,
              wallpaper_allowed=False, rgb_allowed=False):
        if reason in ("host-process-no-vm-access", "host-shell-panel"):
            return "host", None, None, None
        return nothing
    if (isinstance(trust, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,31}", trust) and trust != "host"
            and isinstance(domain, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", domain)
            and agrees(said, resolved=True, presentation_identity=trust, network_profile=trust,
                       trust_source="host-owned-vm-spec", wallpaper_allowed=True, rgb_allowed=True)
            and (said.get("surface_class"), reason) in (
                ("managed-guest", "managed-surface-resolved"),
                ("detected-guest", "detected-transport-resolved"))):
        return "machine", domain, trust, None
    return nothing


try:
    windows, monitors = read_compositor()
except (OSError, ValueError, RecursionError):
    raise SystemExit("the compositor gave no window list")

listed = windows[:WINDOW_LIMIT]
surfaces = [question(node) for node in listed]
waiting = collections.deque(enumerate(surfaces))
started, answers = [], {}
until = time.monotonic() + ASKING_SECONDS
threads = [threading.Thread(target=ask, args=(waiting, started, answers), daemon=True)
           for _ in range(min(RESOLVERS, len(listed)))]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join(max(0.0, until - time.monotonic()))
# A thread that still waits for its answer has run out of time; without one,
# a window nobody answered for had no resolver to ask.
missing = "not-read-in-time" if any(thread.is_alive() for thread in threads) else "resolver-unavailable"
waiting.clear()
answered = dict(answers)
now = time.monotonic()

rows = []
for index, node in enumerate(listed):
    workspace = node.get("workspace")
    asked_ms = None
    state, machine, network, reason = "unverified", None, None, missing
    if index in answered:
        reason = "resolver-unavailable"
    if answered.get(index) is not None:
        asked, reply = answered[index]
        state, machine, network, reason = judge(surfaces[index], reply)
        # Rounded down: a proof may end early, never late.
        asked_ms = int((asked - STARTED) * 1000)
        if state == "host" and now - asked >= HOST_SECONDS:
            state, reason = "unverified", "host-evidence-stale"
    rows.append({
        "workspace": whole(workspace.get("id")) if isinstance(workspace, dict) else None,
        **place(node, monitors),
        "state": state, "machine": machine, "network": network, "reason": reason, "asked_ms": asked_ms,
    })
print(json.dumps({"windows": rows, "omitted": len(windows) - len(listed)}, separators=(",", ":")), flush=True)
for resolver in list(started):
    resolver.kill()
'
}

workspace_snapshot_sway() {
    local payload

    payload="$(run_swaymsg -r -t get_workspaces)"

    python3 - "${payload}" <<'PY_INNER'
import json
import re
import sys

items = json.loads(sys.argv[1])

active = 0
output = ""
occupied = []
urgent = []

for item in items:
    if item.get("focused"):
        output = item.get("output") or ""

    number = item.get("num")

    if (
        not isinstance(number, int)
        or isinstance(number, bool)
        or number < 1
        or number > 9
    ):
        continue

    occupied.append(number)

    if item.get("focused"):
        active = number

    if item.get("urgent"):
        urgent.append(number)

# The focused output is a plain connector name; anything else is withheld
# rather than passed on.
if not isinstance(output, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", output):
    output = ""

print(
    json.dumps(
        {
            "active": active,
            "output": output,
            "occupied": sorted(set(occupied)),
            "urgent": sorted(set(urgent)),
        },
        separators=(",", ":"),
    )
)
PY_INNER
}

workspace_snapshot_hyprland() {
    local workspaces active clients

    workspaces="$(run_hyprctl workspaces -j)"
    active="$(run_hyprctl activeworkspace -j)"
    clients="$(run_hyprctl clients -j)"

    python3 - \
        "${workspaces}" \
        "${active}" \
        "${clients}" <<'PY_INNER'
import json
import os
import re
import sys


def unique_fields(pairs: list) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate workspace field")
    return fields


def observed_guardian_output(workspace: dict[str, object], output: str) -> str:
    if (
        output
        and type(workspace.get("id")) is int
        and 1 <= workspace["id"] <= 9
        and type(workspace.get("windows")) is int
        and workspace["windows"] == 0
        and workspace.get("hasfullscreen") is False
    ):
        return output
    return ""


workspaces = json.loads(sys.argv[1])
# An answer that cannot be decoded, or that says two things, is a failure:
# the shell then reads the source as unavailable. A workspace outside the
# nine slots is a valid answer.
active_workspace = json.loads(sys.argv[2], object_pairs_hook=unique_fields)
if not isinstance(active_workspace, dict):
    raise SystemExit("the active workspace is not an object")
clients = json.loads(sys.argv[3])

active = active_workspace.get("id", 0)

# The focused output is a plain connector name; anything else is withheld
# rather than passed on.
output = active_workspace.get("monitor") or ""

if not isinstance(output, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", output):
    output = ""

if (
    not isinstance(active, int)
    or isinstance(active, bool)
    or active < 1
    or active > 9
):
    active = 0

occupied = set()

for item in workspaces:
    number = item.get("id")

    if (
        isinstance(number, int)
        and not isinstance(number, bool)
        and 1 <= number <= 9
    ):
        occupied.add(number)

urgent = set()

for client in clients:
    if not client.get("urgent"):
        continue

    workspace = client.get("workspace") or {}
    number = workspace.get("id")

    if (
        isinstance(number, int)
        and not isinstance(number, bool)
        and 1 <= number <= 9
    ):
        urgent.add(number)

guardian = {}
if os.environ.get("CUSTOSPHERA_GUARDIAN_MOTION") in ("subtle", "full"):
    guardian["guardian_output"] = observed_guardian_output(active_workspace, output)

print(
    json.dumps(
        {
            "active": active,
            "output": output,
            "occupied": sorted(occupied),
            "urgent": sorted(urgent),
            **guardian,
        },
        separators=(",", ":"),
    )
)
PY_INNER
}

workspace_snapshot() {
    case ${backend} in
        sway)
            workspace_snapshot_sway
            ;;
        hyprland)
            workspace_snapshot_hyprland
            ;;
    esac
}

workspace_watch_sway() {
    local status

    workspace_snapshot_sway

    while true; do
        status=0
        read_event || status=$?
        (( status == 2 )) && break
        workspace_snapshot_sway
    done < <(
        command swaymsg \
            -m \
            -t subscribe \
            '["workspace"]'
    )
}

workspace_publish_hyprland() {
    heartbeat_arm || return 1
    workspace_snapshot_hyprland
}

# The living wallpaper asks for observations only with one of these settings.
guardian_motion() {
    [[ ${CUSTOSPHERA_GUARDIAN_MOTION:-} == subtle || ${CUSTOSPHERA_GUARDIAN_MOTION:-} == full ]]
}

workspace_watch_hyprland() {
    local runtime_dir socket_path status
    local -a sockets

    workspace_publish_hyprland

    [[ ${HYPRLAND_INSTANCE_SIGNATURE:-} =~ ^[A-Za-z0-9._-]+$ &&
       ${HYPRLAND_INSTANCE_SIGNATURE} != . && ${HYPRLAND_INSTANCE_SIGNATURE} != .. &&
       ${XDG_RUNTIME_DIR:-/run/user} == /* ]] || return 4
    runtime_dir=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
    socket_path="${runtime_dir}/hypr/${HYPRLAND_INSTANCE_SIGNATURE}/.socket2.sock"

    [[ -S ${socket_path} ]] || {
        printf \
            'Hyprland event socket is unavailable: %s\n' \
            "${socket_path}" \
            >&2
        return 4
    }

    sockets=("${socket_path}")
    if guardian_motion; then
        sockets+=("${socket_path%/*}/.socket.sock")
    fi

    while true; do
        status=0
        read_event_until_heartbeat || status=$?
        (( status == 2 )) && break

        if (( status == 1 )); then
            workspace_publish_hyprland
            continue
        fi

        case ${event_line} in
            workspace\>\>*|\
            workspacev2\>\>*|\
            focusedmon\>\>*|\
            createworkspace\>\>*|\
            createworkspacev2\>\>*|\
            destroyworkspace\>\>*|\
            destroyworkspacev2\>\>*|\
            moveworkspace\>\>*|\
            moveworkspacev2\>\>*|\
            movewindow\>\>*|\
            movewindowv2\>\>*|\
            openwindow\>\>*|\
            closewindow\>\>*|\
            fullscreen\>\>*|\
            urgent\>\>*)
                workspace_publish_hyprland
                ;;
        esac
    done < <(hyprland_events "${sockets[@]}")
}

workspace_watch() {
    case ${backend} in
        sway)
            workspace_watch_sway
            ;;
        hyprland)
            # The shell's pipes must outlive the event reader's process
            # substitution and heredoc. With no motion no process gets a
            # second copy of them.
            if guardian_motion; then
                workspace_watch_hyprland 3<&0 4>&1
            else
                workspace_watch_hyprland
            fi
            ;;
    esac
}

# Focus one of the nine reviewed compositor slots. The slot is the only value
# that crosses this boundary and it is re-validated here, so no caller can
# widen it into a compositor command.
workspace_select() {
    local slot=$1

    case ${backend} in
        sway)
            run_swaymsg -q workspace number "${slot}"
            ;;
        hyprland)
            run_hyprctl dispatch "hl.dsp.focus({ workspace = ${slot} })"
            ;;
    esac
}

product_name() {
    local LC_ALL=C
    local path=/etc/xdg/quickshell/hyperlab/product.yml
    local parent=${path} raw pattern mode
    [[ $# -le 1 && ( $# -eq 0 || ${1:-} == --name || ${1:-} == --document ) ]] || return 1
    # Reject redirected parents as well as a redirected leaf.
    while [[ ${parent} != / ]]; do
        [[ ! -L ${parent} ]] || return 1
        parent=${parent%/*}
        [[ -n ${parent} ]] || parent=/
    done
    [[ -f ${path} && -r ${path} ]] || return 1
    mode=$(stat -c %a -- "${path}") || return 1
    (( (8#${mode} & 0444) != 0 )) || return 1
    # NUL terminates read successfully and is forbidden. EOF keeps every
    # newline, letting the pattern reject more than one document line.
    if IFS= read -r -d '' raw <"${path}"; then
        return 1
    fi
    pattern='^[[:blank:]]*\{[[:blank:]]*"name"[[:blank:]]*:[[:blank:]]*"([A-Za-z][A-Za-z0-9]*( [A-Za-z0-9]+)*)"[[:blank:]]*,[[:blank:]]*"byline"[[:blank:]]*:[[:blank:]]*"([A-Za-z][A-Za-z0-9]*( [A-Za-z0-9]+)*)"[[:blank:]]*\}[[:blank:]]*'
    pattern+=$'(\r?\n)?$'
    [[ ${raw} =~ ${pattern} ]] || return 1
    [[ ${#BASH_REMATCH[1]} -le 64 && ${#BASH_REMATCH[3]} -le 64 ]] || return 1
    if [[ ${1:-} == --document ]]; then
        printf '%s' "${raw}" || return 1
    else
        printf '%s\n' "${BASH_REMATCH[1]}" || return 1
    fi
}

# Bring the HyperLab product workspace window forward. It takes no argument:
# the window is the single one owned by the calling HyperLab shell process
# (this adapter's parent, because the reviewed action bridge execs it) whose
# title carries the workspace prefix. A same-titled window from any other
# process -- an operation terminal, a guest -- can never match.
shell_window_focus() {
    local owner=${PPID} target product_name shell_window_title_prefix
    product_name=$(product_name --name) || return 1
    shell_window_title_prefix="${product_name} · "

    case ${backend} in
        sway)
            target="$(
                run_swaymsg -r -t get_tree |
                    python3 -c '
import json
import sys

owner = int(sys.argv[1])
prefix = sys.argv[2]
found = []


def walk(node):
    if (
        node.get("pid") == owner
        and str(node.get("name") or "").startswith(prefix)
        and isinstance(node.get("id"), int)
    ):
        found.append(node["id"])
    for key in ("nodes", "floating_nodes"):
        for child in node.get(key) or []:
            walk(child)


walk(json.load(sys.stdin))
if len(found) != 1:
    raise SystemExit(3)
print(found[0])
' "${owner}" "${shell_window_title_prefix}"
            )" || {
                printf '%s workspace window not found\n' "${product_name}" >&2
                return 3
            }

            [[ ${target} =~ ^[0-9]+$ ]] || return 3
            run_swaymsg -q "[con_id=${target}] focus"
            ;;
        hyprland)
            target="$(
                run_hyprctl clients -j |
                    python3 -c '
import json
import re
import sys

owner = int(sys.argv[1])
prefix = sys.argv[2]
found = [
    str(client.get("stableId") or "")
    for client in json.load(sys.stdin)
    if client.get("pid") == owner
    and str(client.get("title") or "").startswith(prefix)
]
if len(found) != 1 or not re.fullmatch(r"[0-9a-fA-F]{1,16}", found[0]):
    raise SystemExit(3)
print(found[0])
' "${owner}" "${shell_window_title_prefix}"
            )" || {
                printf '%s workspace window not found\n' "${product_name}" >&2
                return 3
            }

            [[ ${target} =~ ^[0-9a-fA-F]+$ ]] || return 3
            run_hyprctl dispatch \
                "hl.dsp.focus({ window = \"stableid:${target}\" })"
            ;;
    esac
}

# The identity used for focus is also the shell's display input. This fixed
# read-only route needs no compositor and accepts no caller-supplied path.
if [[ ${1:-} == product-identity ]]; then
    [[ $# -eq 1 ]] || { usage; exit 2; }
    product_name --document || exit 1
    exit 0
fi

backend="$(detect_backend)" ||
    exit $?

operation=${1:-}

case ${operation} in
    backend)
        printf '%s\n' "${backend}"
        ;;

    workspaces-json)
        workspace_snapshot
        ;;

    workspace-watch)
        workspace_watch
        ;;

    workspace-select)
        slot=${2:-}

        [[ ${slot} =~ ^[1-9]$ ]] || {
            printf \
                'workspace slot must be an integer from 1 through 9\n' \
                >&2
            exit 2
        }

        workspace_select "${slot}"
        ;;

    keyboard-set)
        layout=${2:-}
        index=${3:-}
        order_csv=${4:-}

        [[ -n ${layout} ]] || {
            usage
            exit 2
        }

        [[ ${index} =~ ^[0-9]+$ ]] || {
            printf \
                'keyboard index must be a non-negative integer\n' \
                >&2
            exit 2
        }

        [[ -n ${order_csv} ]] || {
            printf \
                'keyboard layout order must be explicit\n' \
                >&2
            exit 2
        }

        IFS=',' read -r -a declared_layouts \
            <<<"${order_csv}"

        if (( index >= ${#declared_layouts[@]} )) ||
           [[ ${declared_layouts[index]} != "${layout}" ]]
        then
            printf \
                'keyboard layout/index mismatch: layout=%s index=%s order=%s\n' \
                "${layout}" \
                "${index}" \
                "${order_csv}" \
                >&2
            exit 2
        fi

        case ${backend} in
            sway)
                run_swaymsg \
                    -q \
                    input \
                    type:keyboard \
                    xkb_layout \
                    "${layout}"
                ;;

            hyprland)
                # Hyprland switches by configured index. The caller must provide
                # the explicit ordered layout contract and we fail closed above
                # if LAYOUT and INDEX disagree with it.
                run_hyprctl \
                    switchxkblayout \
                    all \
                    "${index}"
                ;;
        esac
        ;;

    wallpaper-set)
        image=${2:-}

        [[ ${image} == /* ]] || {
            printf \
                'wallpaper path must be absolute\n' \
                >&2
            exit 2
        }

        [[ -r ${image} ]] || {
            printf \
                'wallpaper is not readable: %s\n' \
                "${image}" \
                >&2
            exit 2
        }

        case ${backend} in
            sway)
                run_swaymsg \
                    -q \
                    output \
                    '*' \
                    bg \
                    "${image}" \
                    fill
                ;;

            hyprland)
                run_hyprctl \
                    hyprpaper \
                    wallpaper \
                    ", ${image}, cover"
                ;;
        esac
        ;;

    reload)
        case ${backend} in
            sway)
                run_swaymsg -q reload
                ;;
            hyprland)
                run_hyprctl reload
                ;;
        esac
        ;;

    fullscreen-toggle)
        case ${backend} in
            sway)
                run_swaymsg \
                    -q \
                    "fullscreen toggle"
                ;;
            hyprland)
                run_hyprctl \
                    dispatch \
                    'hl.dsp.window.fullscreen({ action = "toggle", mode = "fullscreen" })'
                ;;
        esac
        ;;

    shell-window-focus)
        shell_window_focus
        ;;

    focused-window)
        case ${backend} in
            sway)
                focused_sway
                ;;
            hyprland)
                focused_hyprland
                ;;
        esac
        ;;

    focused-window-json)
        focused_window_json
        ;;

    focused-window-watch)
        focused_window_watch
        ;;

    windows-watch)
        [[ $# -eq 1 ]] || { usage; exit 2; }
        # Without per-window borders there is nothing to follow.
        [[ ${backend} == hyprland ]] || exit 3
        windows_watch_hyprland
        ;;

    windows-list)
        [[ $# -eq 1 ]] || { usage; exit 2; }
        [[ ${backend} == hyprland ]] || {
            printf 'the list of windows is not available under Sway\n' >&2
            exit 3
        }
        windows_list_hyprland
        ;;

    window-identities-json)
        [[ $# -eq 1 ]] || { usage; exit 2; }
        [[ ${backend} == hyprland ]] || exit 3
        run_hyprctl clients -j | python3 -c '
import json
import re
import sys

windows = []
for node in json.load(sys.stdin):
    address, stable = node.get("address"), node.get("stableId")
    if (node.get("mapped", True) is True and isinstance(address, str)
            and re.fullmatch(r"0x[0-9a-f]{1,16}", address)
            and isinstance(stable, str) and re.fullmatch(r"[0-9a-fA-F]{1,16}", stable)):
        windows.append({"window_id": address, "stable_id": stable.lower()})
print(json.dumps({"windows": windows}, separators=(",", ":")))
'
        ;;

    focus-accent-set|focus-accent-clear)
        # Caller supplies presentation values; this bridge only translates IPC.
        # The colour for the focused state, then, when it differs, the one
        # for the unfocused state: the focused window's trust colour leaves
        # with the focus, while "Show networks" gives both states one colour.
        # Clearing gives back the theme's two.
        window=${2:-}
        active=${3:-}
        stable=${4:-}
        # An accent service from before this adapter runs until the session
        # ends and writes one tone: refusing it would leave its colour.
        inactive=${5-${active}}
        [[ $# -ge 4 && $# -le 5 && ${window} =~ ^0x[0-9a-f]{1,16}$ &&
           ${stable} =~ ^[0-9a-f]{1,16}$ ]] || {
            printf 'window address and stable id required\n' >&2
            exit 2
        }
        for colour in "${active}" "${inactive}"; do
            [[ ${colour} =~ ^#[0-9a-f]{6}([0-9a-f]{2})?$ ]] || {
                printf 'colour must be #rrggbb or #rrggbbaa\n' >&2
                exit 2
            }
        done
        case ${backend} in
            sway)
                printf 'per-window border colour unsupported\n' >&2
                exit 3
                ;;
            hyprland)
                for state in active inactive; do
                    colour=${!state}
                    if [[ ${#colour} -eq 7 ]]; then
                        value="rgb(${colour#\#})"
                    else
                        value="rgba(${colour#\#})"
                    fi
                    # Stable targeting prevents a recycled address from
                    # reaching a different window between the caller snapshot
                    # and this write.
                    run_hyprctl dispatch \
                        "hl.dsp.window.set_prop({ prop = \"${state}_border_color\", value = \"${value}\", window = \"stableid:${stable}\" })"
                done
                ;;
        esac
        ;;

    opacity-set)
        value=${2:-}

        [[ ${value} =~ ^(0([.][0-9]+)?|1([.]0+)?)$ ]] || {
            printf \
                'opacity must be a value from 0 through 1\n' \
                >&2
            exit 2
        }

        case ${backend} in
            sway)
                run_swaymsg \
                    -q \
                    "opacity set ${value}"
                ;;

            hyprland)
                run_hyprctl \
                    dispatch \
                    "hl.dsp.window.set_prop({ prop = \"opacity\", value = \"${value}\" })"
                ;;
        esac
        ;;

    dpms)
        action=${2:-}

        case ${action} in
            enable)
                sway_action=on
                ;;
            disable)
                sway_action=off
                ;;
            *)
                usage
                exit 2
                ;;
        esac

        case ${backend} in
            sway)
                run_swaymsg \
                    -q \
                    output \
                    '*' \
                    dpms \
                    "${sway_action}"
                ;;

            hyprland)
                run_hyprctl \
                    dispatch \
                    "hl.dsp.dpms({ action = \"${action}\" })"
                ;;
        esac
        ;;

    native-bar)
        action=${2:-}

        case ${action} in
            show)
                sway_mode=dock
                ;;
            hide)
                sway_mode=invisible
                ;;
            toggle)
                sway_mode=
                ;;
            *)
                usage
                exit 2
                ;;
        esac

        # Hyprland has no native Sway bar equivalent. Waybar/Quickshell are
        # layer surfaces, so this fallback primitive is intentionally a no-op.
        if [[ ${backend} == sway ]]; then
            if [[ ${action} == toggle ]]; then
                current_mode="$(
                    run_swaymsg \
                        -r \
                        -t \
                        get_bar_config \
                        bar-0 |
                        python3 -c '
import json
import sys

print(
    json.load(sys.stdin).get(
        "mode",
        "",
    )
)
'
                )"

                case ${current_mode} in
                    dock)
                        sway_mode=invisible
                        ;;
                    invisible)
                        sway_mode=dock
                        ;;
                    *)
                        printf \
                            'cannot toggle Sway bar from unsupported mode: %s\n' \
                            "${current_mode}" \
                            >&2
                        exit 2
                        ;;
                esac
            fi

            run_swaymsg \
                bar \
                mode \
                "${sway_mode}" \
                bar-0
        fi
        ;;

    session-exit)
        case ${backend} in
            sway)
                run_swaymsg exit
                ;;
            hyprland)
                if [[ ${HYPERLAB_SESSION_LIFECYCLE_MANAGED:-0} == 1 ]]; then
                    systemctl --user stop \
                        hyperlab-hyprland-session.target
                fi

                run_hyprshutdown
                ;;
        esac
        ;;

    *)
        usage
        exit 2
        ;;
esac
