#!/usr/bin/env bash
set -euo pipefail

# Runtime theme and wallpaper controller. Only the desktop session reads
# the user's personal wallpaper files.

readonly palette_root=${HYPERLAB_PALETTE_ROOT:-/usr/share/hyperlab/palettes}
readonly trust_wallpaper_root=${HYPERLAB_TRUST_WALLPAPER_ROOT:-/usr/share/hyperlab/themes/trust-model/wallpapers}
# The static host Guardian wallpaper: one theme-independent
# image, selectable as its own mode. It carries no trust or policy meaning.
readonly product_wallpaper=${HYPERLAB_PRODUCT_WALLPAPER:-/usr/share/backgrounds/hyperlab/product.png}
# The lock surface is product identity, never a theme rotation: it must not
# show a wallpaper carrying provenance, guest-derived or session content.
readonly product_lock_image=${HYPERLAB_LOCK_IMAGE:-/usr/share/backgrounds/hyperlab/lock.png}
readonly trust_wallpaper_count=2
readonly trust_rotation_seconds=1800
readonly data_home=${XDG_DATA_HOME:-"${HOME}/.local/share"}
readonly personal_wallpaper_root=${HYPERLAB_PERSONAL_WALLPAPER_ROOT:-${data_home}/hyperlab/wallpapers/personal}
readonly config_home=${XDG_CONFIG_HOME:-"${HOME}/.config"}
readonly state_home=${XDG_STATE_HOME:-"${HOME}/.local/state"}
readonly config_dir=${config_home}/hyperlab
readonly state_dir=${state_home}/hyperlab
readonly theme_file=${config_dir}/theme
readonly wallpaper_mode_file=${config_dir}/wallpaper-mode
readonly personal_pool_file=${config_dir}/personal-wallpaper-pool
# What keyboard RGB follows. Absent means off: operator colours are untouched.
readonly rgb_mode_file=${config_dir}/rgb-mode
readonly desktop_index_file=${state_dir}/wallpaper-index
readonly desktop_path_file=${state_dir}/desktop-wallpaper
# Held for every wallpaper change, from reading the choice to saving it.
readonly wallpaper_lock=${state_dir}/wallpaper.lock
readonly compositor_session=${HYPRLAND_INSTANCE_SIGNATURE:-${SWAYSOCK:-${WAYLAND_DISPLAY:-wayland}}}
readonly daemon_key=${compositor_session//\//_}
readonly daemon_lock=${XDG_RUNTIME_DIR:-${state_dir}}/hyperlab-wallpaper-${daemon_key:-wayland}.lock
readonly rotation_seconds=${HYPERLAB_WALLPAPER_INTERVAL:-60}
# Trust Model is the only installed theme (2026-12-09). A theme file that
# still names a removed one reads as Trust Model and is rewritten at the
# next session start.
readonly themes=(trust-model)
readonly compositor_adapter=${HYPERLAB_COMPOSITOR_ADAPTER:-/usr/local/bin/privatestack-compositor-adapter}

# The shell asks for the saved choice at any moment: that read writes nothing.
if [[ ${1:-} != mode-get ]]; then
    mkdir -p "${config_dir}" "${state_dir}" "${personal_wallpaper_root}"
fi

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

notify() {
    command -v notify-send >/dev/null 2>&1 || return 0
    local product_name
    product_name=$(product_name --name) || return 1
    notify-send --app-name "${product_name}" "${product_name}" "$1" || return 1
}

valid_theme() { case ${1:-} in trust-model) return 0 ;; *) return 1 ;; esac; }
removed_theme() { case ${1:-} in green|violet|blue|red) return 0 ;; *) return 1 ;; esac; }
valid_mode() { case ${1:-} in public|personal|product) return 0 ;; *) return 1 ;; esac; }
valid_rgb_mode() { case ${1:-} in off|system-trust|focus-trust) return 0 ;; *) return 1 ;; esac; }

saved_theme() {
    local value=
    if [[ -r ${theme_file} ]]; then
        IFS= read -r value <"${theme_file}" || true
    fi
    printf '%s\n' "${value}"
}

current_theme() {
    local value
    value=$(saved_theme)
    valid_theme "${value}" || value=trust-model
    printf '%s\n' "${value}"
}

# The one reading of the saved wallpaper choice: exactly one mode and at most
# one newline, in a regular file reached without a link. Anything else is no
# choice at all, and this fails.
saved_mode() {
    local value permissions
    [[ ! -L ${config_dir} && ! -L ${wallpaper_mode_file} ]] || return 1
    [[ -f ${wallpaper_mode_file} && -r ${wallpaper_mode_file} ]] || return 1
    # A file nobody may read is no choice for root either.
    permissions=$(stat -c %a -- "${wallpaper_mode_file}") || return 1
    (( (8#${permissions} & 0444) != 0 )) || return 1
    # NUL ends this read successfully and is refused. The end of the file
    # keeps every newline, so a second line cannot pass for the first.
    if IFS= read -r -d '' value <"${wallpaper_mode_file}"; then
        return 1
    fi
    value=${value%$'\n'}
    valid_mode "${value}" || return 1
    printf '%s\n' "${value}"
}

# A new install shows the Guardian: an absent, unreadable or unclear choice is
# the product wallpaper, never a pool the user did not choose.
current_mode() {
    local value=product saved
    if saved=$(saved_mode); then
        value=${saved}
    fi
    printf '%s\n' "${value}"
}

# Runs one wallpaper change while no other one runs. The change and all it
# starts get no copy of the descriptor: a compositor request that outlives its
# controller must not keep the lock.
with_wallpaper_lock() {
    {
        flock -w 30 8 || {
            printf 'Another wallpaper change is still running.\n' >&2
            return 1
        }
        "$@" 8>&-
    } 8>>"${wallpaper_lock}"
}

write_atomic() {
    local destination=$1 value=$2 temporary
    mkdir -p "$(dirname "${destination}")" || return
    temporary=$(mktemp "${destination}.tmp.XXXXXX") || return
    if printf '%s\n' "${value}" >"${temporary}" &&
        chmod 0644 "${temporary}" &&
        mv -fT -- "${temporary}" "${destination}"; then
        return 0
    fi
    rm -f -- "${temporary}"
    return 1
}

copy_atomic() {
    local source=$1 destination=$2 temporary
    [[ -r ${source} ]] || { printf 'HyperLab: missing file: %s\n' "${source}" >&2; return 1; }
    mkdir -p "$(dirname "${destination}")"
    temporary="${destination}.tmp.$$"
    cp -- "${source}" "${temporary}"
    chmod 0644 "${temporary}"
    mv -f "${temporary}" "${destination}"
}

personal_pool() {
    local pool=
    if [[ -r ${personal_pool_file} ]]; then
        IFS= read -r pool <"${personal_pool_file}" || true
    fi
    if ! removed_theme "${pool}"; then
        pool=$(saved_theme)
    fi
    removed_theme "${pool}" || pool=trust-model
    printf '%s/%s\n' "${personal_wallpaper_root}" "${pool}"
}

personal_wallpaper_count() {
    local pool count=0 image
    pool=$(personal_pool)
    while (( count < 99 )); do
        printf -v image '%s/%02d.png' "${pool}" "$(( count + 1 ))"
        [[ -f ${image} && -r ${image} ]] || break
        (( count += 1 ))
    done
    printf '%s\n' "${count}"
}

active_wallpaper_count() {
    local count=0
    case $1 in
        product) [[ ! -r ${product_wallpaper} ]] || count=1 ;;
        personal) count=$(personal_wallpaper_count) ;;
    esac
    printf '%s\n' "$(( count > 0 ? count : trust_wallpaper_count ))"
}

read_index() {
    local count=$1 value=0
    if [[ -r ${desktop_index_file} ]]; then
        IFS= read -r value <"${desktop_index_file}" || true
    fi
    [[ ${value} =~ ^[0-9]{1,9}$ ]] || value=0
    printf '%s\n' "$(( 10#${value} % count ))"
}

wallpaper_path() {
    local mode=$1 index=$2 image
    if [[ ${mode} == product && -r ${product_wallpaper} ]]; then
        printf '%s\n' "${product_wallpaper}"
        return 0
    fi
    if [[ ${mode} == personal ]]; then
        printf -v image '%s/%02d.png' "$(personal_pool)" "$(( index + 1 ))"
        if [[ -f ${image} && -r ${image} ]]; then printf '%s\n' "${image}"; return 0; fi
    fi
    printf -v image '%s/host/%02d.png' "${trust_wallpaper_root}" "$(( index + 1 ))"
    [[ -r ${image} ]] || { printf 'Missing Trust Model wallpaper: %s\n' "${image}" >&2; return 1; }
    printf '%s\n' "${image}"
}

install_active_palette() {
    local theme=$1 source_dir=${palette_root}/$1
    copy_atomic "${source_dir}/hyperlab-palette.sway" "${config_dir}/palette.sway"
    copy_atomic "${source_dir}/hyperlab-palette-quickshell.json" "${config_dir}/palette-quickshell.json"
    copy_atomic "${source_dir}/hyperlab-palette-hyprland.lua" "${config_home}/hypr/hyperlab_palette.lua"
    copy_atomic "${source_dir}/hyperlab-palette.rasi" "${config_dir}/palette.rasi"
    copy_atomic "${source_dir}/hyperlab-palette-foot.ini" "${config_dir}/palette-foot.ini"
    copy_atomic "${source_dir}/hyperlab-palette-gtk.css" "${config_home}/gtk-3.0/hyperlab-palette.css"
    copy_atomic "${source_dir}/hyperlab-palette-gtk.css" "${config_home}/gtk-4.0/hyperlab-palette.css"
    copy_atomic "${source_dir}/hyperlab-palette-waybar.css" "${config_home}/waybar/palette.css"
    copy_atomic "${source_dir}/hyperlab-palette-swaylock.conf" "${config_home}/swaylock/config"
}

set_desktop_wallpaper() {
    local mode=$1 index=$2 image
    image=$(wallpaper_path "${mode}" "${index}") || return
    "${compositor_adapter}" wallpaper-set "${image}" >/dev/null || return
    write_atomic "${desktop_index_file}" "${index}" || return
    write_atomic "${desktop_path_file}" "${image}"
}

reload_palette_consumers() {
    pkill -USR2 -x waybar 2>/dev/null || true
    # A Control Center callback can own this transaction synchronously. Calling
    # back into the same GApplication before that callback returns deadlocks the
    # command-line handoff, so the owning process performs its own reload.
    if [[ ${HYPERLAB_THEME_SKIP_CONTROL_CENTER_RELOAD:-0} != 1 ]]; then
        /usr/local/bin/privatestack-hyperlab-domains --reload-theme >/dev/null 2>&1 || true
    fi
}

signal_wallpaper_mode() { pkill -SIGRTMIN+9 -x waybar 2>/dev/null || true; }
signal_controls() { pkill -SIGRTMIN+11 -x waybar 2>/dev/null || true; }

signal_quickshell_appearance() {
    [[ -x /usr/bin/qs ]] || return 0
    /usr/bin/qs -c hyperlab ipc call appearance refresh >/dev/null 2>&1 || true
}

migrate_theme() {
    local stored
    stored=$(saved_theme)
    if removed_theme "${stored}"; then
        write_atomic "${personal_pool_file}" "${stored}" || return
        write_atomic "${theme_file}" trust-model || return
    fi
}

# With the lock held: shows the saved choice at its saved index.
restore_wallpaper() {
    local mode index count
    migrate_theme || return
    mode=$(current_mode) || return
    count=$(active_wallpaper_count "${mode}") || return
    index=$(read_index "${count}") || return
    set_desktop_wallpaper "${mode}" "${index}"
}

# Every try takes the lock and reads the choice again: one made between two
# tries wins.
wallpaper_start() {
    local attempt
    for attempt in {1..10}; do
        if with_wallpaper_lock restore_wallpaper; then
            return 0
        fi
        [[ ${attempt} == 10 ]] || sleep 0.2
    done
    printf 'Could not set the session wallpaper.\n' >&2
    return 1
}

session_start() {
    install_active_palette "$(current_theme)"
    wallpaper_start
    reload_palette_consumers
    signal_quickshell_appearance
    signal_wallpaper_mode
    signal_controls
}

set_theme() {
    local theme=$1
    valid_theme "${theme}" || { printf 'usage: %s set %s\n' "$0" "${themes[*]}" >&2; return 2; }
    migrate_theme
    write_atomic "${theme_file}" "${theme}"
    install_active_palette "${theme}"
    with_wallpaper_lock restore_wallpaper
    reload_palette_consumers
    signal_quickshell_appearance
    signal_wallpaper_mode
    signal_controls
    # A Control Center-owned transaction keeps its visible surface alive and
    # flushes the compositor reload only after dismissal. The old environment
    # name remains a compatibility fallback during the Sway migration.
    defer_reload=${HYPERLAB_THEME_DEFER_COMPOSITOR_RELOAD:-${HYPERLAB_THEME_DEFER_SWAY_RELOAD:-0}}
    if [[ ${defer_reload} != 1 ]]; then
        "${compositor_adapter}" reload >/dev/null
    fi
    notify "Theme: ${theme^^}" ||
        printf 'notification withheld: product name unavailable or delivery failed\n' >&2
}

cycle_theme() {
    local current next=trust-model i
    # One installed theme: nothing to cycle, and nothing to reload.
    if (( ${#themes[@]} == 1 )); then
        notify "Theme: ${themes[0]^^} is the only installed theme" ||
            printf 'notification withheld: product name unavailable or delivery failed\n' >&2
        return 0
    fi
    current=$(current_theme)
    for i in "${!themes[@]}"; do
        if [[ ${themes[$i]} == "${current}" ]]; then next=${themes[$(( (i + 1) % ${#themes[@]} ))]}; break; fi
    done
    set_theme "${next}"
}

# With the lock held: shows the mode and saves it as the choice.
change_mode() {
    local mode=$1 index count
    # The choice could not be read back from there.
    [[ ! -L ${config_dir} ]] || {
        printf 'The settings folder is a link: %s\n' "${config_dir}" >&2
        return 1
    }
    count=$(active_wallpaper_count "${mode}") || return
    index=$(read_index "${count}") || return
    set_desktop_wallpaper "${mode}" "${index}" || return
    write_atomic "${wallpaper_mode_file}" "${mode}"
}

# After the lock is released: tells the shell, the bar and the user.
announce_mode() {
    local mode=$1
    signal_quickshell_appearance
    signal_wallpaper_mode
    signal_controls
    if [[ ${mode} == personal ]] && (( $(personal_wallpaper_count) == 0 )); then
        notify "Personal wallpaper unavailable. Showing the Trust Model pool." ||
            printf 'notification withheld: product name unavailable or delivery failed\n' >&2
    else
        notify "Wallpaper: ${mode^^}" ||
            printf 'notification withheld: product name unavailable or delivery failed\n' >&2
    fi
}

set_mode() {
    local mode=$1
    valid_mode "${mode}" || { printf 'usage: %s mode-set public|personal|product\n' "$0" >&2; return 2; }
    with_wallpaper_lock change_mode "${mode}" || return
    announce_mode "${mode}"
}

# With the lock held: chooses the source after the saved one, and leaves it in
# the caller's next_mode.
change_to_next_mode() {
    local mode
    mode=$(current_mode) || return
    case ${mode} in
        public)
            next_mode=product
            if (( $(personal_wallpaper_count) > 0 )); then
                next_mode=personal
            fi
            ;;
        personal) next_mode=product ;;
        *) next_mode=public ;;
    esac
    change_mode "${next_mode}"
}

toggle_mode() {
    local next_mode=''
    with_wallpaper_lock change_to_next_mode || return
    announce_mode "${next_mode}"
}

mode_json() {
    case $(current_mode) in
        product)
            printf '{"text":"Guardian","tooltip":"Custosphera wallpaper · click: next source","class":"product"}\n'
            ;;
        public)
            printf '{"text":"AUTO","tooltip":"Trust Model pool · next reviewed HOST candidate on rotation · click: next source","class":"trust-model"}\n'
            ;;
        personal)
            if (( $(personal_wallpaper_count) > 0 )); then
                printf '{"text":"PVT","tooltip":"Local personal wallpaper · click: next source","class":"personal"}\n'
            else
                printf '{"text":"PVT?","tooltip":"Personal wallpaper unavailable · showing the Trust Model pool","class":"fallback"}\n'
            fi
            ;;
    esac
}

current_rgb_mode() {
    local value=off
    if [[ -r ${rgb_mode_file} ]]; then
        IFS= read -r value <"${rgb_mode_file}" || true
    fi
    valid_rgb_mode "${value}" || value=off
    printf '%s\n' "${value}"
}

# The focus accent actuator re-reads this file; it chooses a source only and
# never names a trust identity.
set_rgb_mode() {
    local mode=$1
    valid_rgb_mode "${mode}" || { printf 'usage: %s rgb-mode-set off|system-trust|focus-trust\n' "$0" >&2; return 2; }
    write_atomic "${rgb_mode_file}" "${mode}"
    signal_quickshell_appearance
    if [[ ${mode} != off && $(current_theme) != trust-model ]]; then
        notify "Keyboard lighting: ${mode^^} (applies with the trust-model theme)" ||
            printf 'notification withheld: product name unavailable or delivery failed\n' >&2
    else
        notify "Keyboard lighting: ${mode^^}" ||
            printf 'notification withheld: product name unavailable or delivery failed\n' >&2
    fi
}

toggle_rgb_mode() {
    case $(current_rgb_mode) in
        off) set_rgb_mode system-trust ;;
        system-trust) set_rgb_mode focus-trust ;;
        *) set_rgb_mode off ;;
    esac
}

# With the lock held: shows the next image of the saved choice, and leaves
# what it showed in the caller's mode, index and count.
advance_wallpaper() {
    mode=$(current_mode) || return
    count=$(active_wallpaper_count "${mode}") || return
    index=$(read_index "${count}") || return
    index=$(( (index + 1) % count ))
    set_desktop_wallpaper "${mode}" "${index}"
}

next_wallpaper() {
    local quiet=${1:-} mode='' index=0 count=1
    with_wallpaper_lock advance_wallpaper || return
    [[ ${quiet} == --quiet ]] ||
        notify "Wallpaper ${mode^^} $(( index + 1 ))/${count}" ||
            printf 'notification withheld: product name unavailable or delivery failed\n' >&2
}

lock_image() {
    [[ -f ${product_lock_image} && -r ${product_lock_image} ]] || return 1
    printf '%s\n' "${product_lock_image}"
}

run_daemon() {
    [[ ${rotation_seconds} =~ ^[0-9]+$ ]] || { printf 'HYPERLAB_WALLPAPER_INTERVAL must be an integer.\n' >&2; return 2; }
    (( rotation_seconds >= 30 )) || { printf 'Minimum supported interval: 30 seconds.\n' >&2; return 2; }
    exec 9>"${daemon_lock}"; flock -n 9 || exit 0
    while true; do
        delay=${rotation_seconds}
        if [[ $(current_mode) != personal ]]; then
            delay=${trust_rotation_seconds}
        fi
        sleep "${delay}"
        # A change that fails leaves the image; the next rotation tries again.
        next_wallpaper --quiet || continue
    done
}

case ${1:-status} in
    status|current) current_theme ;;
    session-start|apply) session_start ;;
    wallpaper-start) wallpaper_start ;;
    set) set_theme "${2:-}" ;;
    toggle|cycle) cycle_theme ;;
    next) next_wallpaper ;;
    lock-image) lock_image ;;
    mode) current_mode ;;
    mode-get) saved_mode ;;
    mode-set) set_mode "${2:-}" ;;
    mode-toggle) toggle_mode ;;
    mode-json) mode_json ;;
    rgb-mode) current_rgb_mode ;;
    rgb-mode-set) set_rgb_mode "${2:-}" ;;
    rgb-mode-toggle) toggle_rgb_mode ;;
    daemon) run_daemon ;;
    *) printf 'usage: %s {status|session-start|wallpaper-start|set THEME|cycle|next|lock-image|mode|mode-get|mode-set MODE|mode-toggle|mode-json|rgb-mode|rgb-mode-set MODE|rgb-mode-toggle|daemon}\n' "$0" >&2; exit 2 ;;
esac
