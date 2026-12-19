#!/usr/bin/env bash
set -euo pipefail

# plus4-optional-tuning.sh
# Interactive QiDi Plus4 optional host-load tuning.
#
# Run:
#   ./plus4-optional-tuning.sh
#
# No arguments needed. The script opens a menu.

BACKUP_ROOT="/root/plus4-optional-tuning-backups"
STAMP="$(date +%Y%m%d-%H%M%S)"

DO_OLD_TUNING_DISABLE=0
DO_CPU_PERFORMANCE=0
DO_SERVICE_WEIGHTS=0
DO_STRICT_AFFINITY=0
DO_QIDI_SCREEN_DISABLE=0
DO_XINDI_LIMIT=0
DO_OBICO_LIMIT=0
DO_OBICO_STREAMING=0
DO_CLOCK_RECOVERY=0
DO_WIFI_DISABLE=0

XINDI_CPU_QUOTA="25%"
OBICO_CPU_QUOTA="50%"

declare -a MENU_LABELS=()
declare -a MENU_GROUPS=()
declare -a MENU_SELECTED=()
declare -a RESTART_SERVICES=()

require_root() {
    if [ "${EUID}" -ne 0 ]; then
        exec sudo bash "$0"
    fi
}

service_exists() {
    local unit="$1"

    systemctl list-unit-files --no-legend "$unit" 2>/dev/null \
        | awk '{print $1}' \
        | grep -Fxq "$unit"
}

ask_yes_no() {
    local prompt="$1"
    local default="${2:-n}"
    local answer=""

    while true; do
        if [ "$default" = "y" ]; then
            read -r -p "$prompt [Y/n]: " answer
            answer="${answer:-y}"
        else
            read -r -p "$prompt [y/N]: " answer
            answer="${answer:-n}"
        fi

        case "$answer" in
            y|Y|yes|YES|Yes) return 0 ;;
            n|N|no|NO|No) return 1 ;;
            *) echo "Answer yes or no." ;;
        esac
    done
}

ask_value() {
    local prompt="$1"
    local default="$2"
    local answer=""

    read -r -p "$prompt [$default]: " answer
    printf '%s\n' "${answer:-$default}"
}

backup_path() {
    local src="$1"
    local dst_dir="$2"

    if [ -e "$src" ]; then
        mkdir -p "$dst_dir/$(dirname "$src")"
        cp -a "$src" "$dst_dir/$src"
    fi
}

backup_current_state() {
    local backup_dir="$BACKUP_ROOT/$STAMP"

    mkdir -p "$backup_dir"

    backup_path "/etc/systemd/system/klipper.service.d/override.conf" "$backup_dir"
    backup_path "/etc/systemd/system/moonraker.service.d/override.conf" "$backup_dir"
    backup_path "/etc/systemd/system/webcamd.service.d/override.conf" "$backup_dir"
    backup_path "/etc/systemd/system/nginx.service.d/override.conf" "$backup_dir"
    backup_path "/etc/systemd/system/makerbase-client.service" "$backup_dir"
    backup_path "/etc/systemd/system/makerbase-client.service.d/override.conf" "$backup_dir"
    backup_path "/etc/systemd/system/plus4-qidi-screen-sleep.service" "$backup_dir"
    backup_path "/usr/local/sbin/plus4-qidi-screen-sleep" "$backup_dir"
    backup_path "/etc/systemd/system/moonraker-obico.service.d/override.conf" "$backup_dir"
    backup_path "/etc/systemd/system/plus4-cpu-performance.service" "$backup_dir"
    backup_path "/usr/local/sbin/plus4-cpu-performance" "$backup_dir"
    backup_path "/home/mks/printer_data/config/moonraker-obico.cfg" "$backup_dir"
    backup_path "/etc/systemd/timesyncd.conf.d/plus4-clock-recovery.conf" "$backup_dir"
    backup_path "/etc/default/cpufrequtils" "$backup_dir"
    backup_path "/etc/init.d/tuning" "$backup_dir"

    echo "$backup_dir" > "$BACKUP_ROOT/latest"
    echo "Backup saved: $backup_dir"
}

add_restart_service() {
    local unit="$1"
    local existing=""

    service_exists "$unit" || return 0

    for existing in "${RESTART_SERVICES[@]}"; do
        if [ "$existing" = "$unit" ]; then
            return 0
        fi
    done

    RESTART_SERVICES+=("$unit")
}

restart_changed_services() {
    local unit=""
    local restarted=0

    for unit in "${RESTART_SERVICES[@]}"; do
        if [ "$(systemctl is-enabled "$unit" 2>/dev/null || true)" = "masked" ]; then
            echo "Skipping restart: $unit is masked"
            continue
        fi

        if ! systemctl is-active --quiet "$unit" 2>/dev/null; then
            echo "Skipping restart: $unit is not active"
            continue
        fi

        if [ "$restarted" -eq 0 ]; then
            echo
            echo "Restarting changed services:"
            restarted=1
        fi

        echo "  $unit"

        if ! systemctl restart "$unit"; then
            echo "Warning: failed to restart $unit"
            systemctl --no-pager --full status "$unit" 2>&1 || true
        fi
    done
}

write_if_changed() {
    local dest="$1"
    local tmp=""

    tmp="$(mktemp)"
    cat > "$tmp"

    if [ -f "$dest" ] && cmp -s "$tmp" "$dest"; then
        rm -f "$tmp"
        echo "Already current: $dest"
        return 1
    fi

    mkdir -p "$(dirname "$dest")"
    cp "$tmp" "$dest"
    rm -f "$tmp"
    echo "Updated: $dest"
    return 0
}

old_tuning_present() {
    [ -x /etc/init.d/tuning ]
}

old_tuning_enabled() {
    find /etc/rc*.d -maxdepth 1 -type l -name "S*tuning" 2>/dev/null | grep -q .
}

old_tuning_disabled() {
    if ! old_tuning_present; then
        return 0
    fi

    ! old_tuning_enabled
}

all_governors_performance() {
    local f=""
    local found=0

    for f in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
        [ -e "$f" ] || continue
        found=1

        if [ "$(cat "$f" 2>/dev/null)" != "performance" ]; then
            return 1
        fi
    done

    [ "$found" -eq 1 ]
}

cpu_performance_applied() {
    [ -f /etc/systemd/system/plus4-cpu-performance.service ] \
        && [ -x /usr/local/sbin/plus4-cpu-performance ] \
        && all_governors_performance
}

core_weights_applied() {
    grep -Fxq "CPUWeight=700" /etc/systemd/system/klipper.service.d/override.conf 2>/dev/null \
        && grep -Fxq "CPUWeight=80" /etc/systemd/system/moonraker.service.d/override.conf 2>/dev/null \
        && grep -Fxq "Nice=2" /etc/systemd/system/webcamd.service.d/override.conf 2>/dev/null \
        && grep -Fxq "Nice=1" /etc/systemd/system/nginx.service.d/override.conf 2>/dev/null
}

strict_affinity_applied() {
    grep -Fxq "CPUAffinity=1 2" /etc/systemd/system/klipper.service.d/override.conf 2>/dev/null \
        && grep -Fxq "CPUAffinity=3" /etc/systemd/system/moonraker.service.d/override.conf 2>/dev/null \
        && grep -Fxq "CPUAffinity=3" /etc/systemd/system/webcamd.service.d/override.conf 2>/dev/null \
        && grep -Fxq "CPUAffinity=3" /etc/systemd/system/nginx.service.d/override.conf 2>/dev/null
}

xindi_limit_applied() {
    local file="/etc/systemd/system/makerbase-client.service.d/override.conf"

    grep -Fxq "Nice=5" "$file" 2>/dev/null \
        && grep -Fxq "CPUWeight=10" "$file" 2>/dev/null \
        && grep -Fxq "CPUQuota=${XINDI_CPU_QUOTA}" "$file" 2>/dev/null \
        && grep -Fxq "CPUAffinity=0" "$file" 2>/dev/null
}

qidi_screen_boot_sleep_applied() {
    [ -x /usr/local/sbin/plus4-qidi-screen-sleep ] \
        && [ -f /etc/systemd/system/plus4-qidi-screen-sleep.service ] \
        && systemctl is-enabled --quiet plus4-qidi-screen-sleep.service 2>/dev/null
}

qidi_screen_disabled() {
    local enabled_state=""

    enabled_state="$(systemctl is-enabled makerbase-client.service 2>/dev/null || true)"

    if [ "$enabled_state" != "masked" ]; then
        return 1
    fi

    if systemctl is-active --quiet makerbase-client.service 2>/dev/null; then
        return 1
    fi

    if pgrep -f '/root/xindi/build/xindi|/root/xindi/build/start.sh|/root/QIDILink-client/udp_server' >/dev/null 2>&1; then
        return 1
    fi

    qidi_screen_boot_sleep_applied
}

qidi_screen_processes_running() {
    pgrep -f '/root/xindi/build/xindi|/root/xindi/build/start.sh|/root/QIDILink-client/udp_server' >/dev/null 2>&1
}

obico_limit_applied() {
    local file="/etc/systemd/system/moonraker-obico.service.d/override.conf"

    grep -Fxq "Nice=5" "$file" 2>/dev/null \
        && grep -Fxq "CPUWeight=30" "$file" 2>/dev/null \
        && grep -Fxq "CPUQuota=${OBICO_CPU_QUOTA}" "$file" 2>/dev/null
}

obico_streaming_disabled() {
    local cfg="/home/mks/printer_data/config/moonraker-obico.cfg"

    [ -f "$cfg" ] \
        && grep -Eiq '^[[:space:]]*disable_video_streaming[[:space:]]*=[[:space:]]*True[[:space:]]*$' "$cfg"
}

obico_logging_info() {
    local cfg="/home/mks/printer_data/config/moonraker-obico.cfg"

    [ -f "$cfg" ] \
        && grep -Eiq '^[[:space:]]*level[[:space:]]*=[[:space:]]*INFO[[:space:]]*$' "$cfg"
}

clock_recovery_applied() {
    local file="/etc/systemd/timesyncd.conf.d/plus4-clock-recovery.conf"

    [ -f "$file" ] \
        && grep -Fxq "[Time]" "$file" \
        && grep -Fxq "NTP=162.159.200.1 162.159.200.123" "$file"
}

wifi_disable_applied() {
    local wlan_down=0
    local service_quiet=0

    if ip link show wlan0 >/dev/null 2>&1; then
        if ! ip -br link show wlan0 2>/dev/null | awk '{print $2}' | grep -q "UP"; then
            wlan_down=1
        fi
    else
        wlan_down=1
    fi

    if ! service_exists "makerbase-wlan0.service"; then
        service_quiet=1
    elif ! systemctl is-enabled --quiet makerbase-wlan0.service 2>/dev/null \
        && ! systemctl is-active --quiet makerbase-wlan0.service 2>/dev/null; then
        service_quiet=1
    fi

    [ "$wlan_down" -eq 1 ] && [ "$service_quiet" -eq 1 ]
}

apply_disable_old_tuning() {
    if ! old_tuning_present; then
        echo "Already done: old community tuning script is not installed"
        return 0
    fi

    if old_tuning_disabled; then
        echo "Already done: old community tuning boot script is disabled"
        return 0
    fi

    if command -v update-rc.d >/dev/null 2>&1; then
        update-rc.d tuning disable
        echo "Disabled: old community /etc/init.d/tuning boot script"
    else
        echo "Cannot disable old tuning automatically: update-rc.d not found"
    fi
}

undo_disable_old_tuning() {
    if ! old_tuning_present; then
        echo "Already done: old community tuning script is not installed"
        return 0
    fi

    if old_tuning_enabled; then
        echo "Already done: old community tuning boot script is enabled"
        return 0
    fi

    if command -v update-rc.d >/dev/null 2>&1; then
        update-rc.d tuning enable
        echo "Re-enabled: old community /etc/init.d/tuning boot script"
    else
        echo "Cannot re-enable old tuning automatically: update-rc.d not found"
    fi
}

install_cpu_performance_service() {
    if cpu_performance_applied; then
        echo "Already done: CPU performance governor service"
        return 0
    fi

    write_if_changed /usr/local/sbin/plus4-cpu-performance <<'EOF' || true
#!/bin/sh
set -eu

if command -v cpufreq-set >/dev/null 2>&1; then
    cpufreq-set -g performance || true
    cpufreq-set -d 1200Mhz || true
fi

for f in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
    [ -w "$f" ] && echo performance > "$f" || true
done
EOF

    chmod 755 /usr/local/sbin/plus4-cpu-performance

    write_if_changed /etc/systemd/system/plus4-cpu-performance.service <<'EOF' || true
[Unit]
Description=QiDi Plus4 CPU performance governor
After=multi-user.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/plus4-cpu-performance
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF

    systemctl daemon-reload
    systemctl enable plus4-cpu-performance.service >/dev/null
    systemctl restart plus4-cpu-performance.service
}

install_core_service_weights() {
    if [ "$DO_STRICT_AFFINITY" = "1" ] && strict_affinity_applied && core_weights_applied; then
        echo "Already done: strict CPU affinity mode"
        return 0
    fi

    if [ "$DO_STRICT_AFFINITY" = "0" ] && core_weights_applied && ! strict_affinity_applied; then
        echo "Already done: core service CPU weights-only mode"
        return 0
    fi

    if [ "$DO_STRICT_AFFINITY" = "1" ]; then
        write_if_changed /etc/systemd/system/klipper.service.d/override.conf <<'EOF' || true
[Service]
CPUAccounting=true
CPUWeight=700
CPUAffinity=1 2
EOF

        write_if_changed /etc/systemd/system/moonraker.service.d/override.conf <<'EOF' || true
[Service]
CPUAccounting=true
CPUWeight=80
CPUAffinity=3
EOF

        write_if_changed /etc/systemd/system/webcamd.service.d/override.conf <<'EOF' || true
[Service]
Nice=2
CPUAccounting=true
CPUWeight=10
CPUAffinity=3
EOF

        write_if_changed /etc/systemd/system/nginx.service.d/override.conf <<'EOF' || true
[Service]
Nice=1
CPUAccounting=true
CPUWeight=30
CPUAffinity=3
EOF
    else
        write_if_changed /etc/systemd/system/klipper.service.d/override.conf <<'EOF' || true
[Service]
CPUAccounting=true
CPUWeight=700
EOF

        write_if_changed /etc/systemd/system/moonraker.service.d/override.conf <<'EOF' || true
[Service]
CPUAccounting=true
CPUWeight=80
EOF

        write_if_changed /etc/systemd/system/webcamd.service.d/override.conf <<'EOF' || true
[Service]
Nice=2
CPUAccounting=true
CPUWeight=10
EOF

        write_if_changed /etc/systemd/system/nginx.service.d/override.conf <<'EOF' || true
[Service]
Nice=1
CPUAccounting=true
CPUWeight=30
EOF
    fi

    add_restart_service "klipper.service"
    add_restart_service "moonraker.service"
    add_restart_service "webcamd.service"
    add_restart_service "nginx.service"

    systemctl daemon-reload
}

qidi_screen_set_sleep() {
    local state="$1"
    local tty="${2:-/dev/ttyS1}"

    case "$state" in
        0|1) ;;
        *)
            echo "Warning: invalid QIDI display sleep state: $state"
            return 0
            ;;
    esac

    if [ ! -c "$tty" ]; then
        echo "Warning: QIDI display serial device not found: $tty"
        return 0
    fi

    if ! command -v timeout >/dev/null 2>&1; then
        echo "Warning: timeout command not found; skipping QIDI display sleep command"
        return 0
    fi

    if ! stty -F "$tty" 115200 raw -echo clocal; then
        echo "Warning: could not configure QIDI display serial device: $tty"
        return 0
    fi

    if ! timeout 3 sh -c 'printf "sleep=%s\377\377\377" "$2" > "$1"' sh "$tty" "$state"; then
        echo "Warning: QIDI display sleep command failed or timed out"
        return 0
    fi

    if [ "$state" = "1" ]; then
        echo "Put QIDI display to sleep"
    else
        echo "Woke QIDI display"
    fi
}

install_qidi_screen_boot_sleep() {
    write_if_changed /usr/local/sbin/plus4-qidi-screen-sleep <<'EOF' || true
#!/bin/sh
set -u

unit="makerbase-client.service"
tty="/dev/ttyS1"

enabled_state="$(systemctl is-enabled "$unit" 2>/dev/null || true)"
[ "$enabled_state" = "masked" ] || exit 0

tries=0
while [ ! -c "$tty" ] && [ "$tries" -lt 20 ]; do
    sleep 1
    tries=$((tries + 1))
done

if [ ! -c "$tty" ]; then
    echo "QIDI display sleep skipped: $tty did not appear"
    exit 0
fi

# The host UART can exist before the TJC panel has finished its own boot.
sleep 5

enabled_state="$(systemctl is-enabled "$unit" 2>/dev/null || true)"
[ "$enabled_state" = "masked" ] || exit 0

if pgrep -f '/root/xindi/build/xindi|/root/xindi/build/start.sh|/root/QIDILink-client/udp_server' >/dev/null 2>&1; then
    echo "QIDI display sleep skipped: screen process is running"
    exit 0
fi

command -v timeout >/dev/null 2>&1 || exit 0

timeout 3 stty -F "$tty" 115200 raw -echo clocal || exit 0

if timeout 3 sh -c 'printf "sleep=1\377\377\377" > "$1"' sh "$tty"; then
    echo "QIDI display sleep command sent"
else
    echo "QIDI display sleep command failed or timed out"
fi

exit 0
EOF

    chmod 755 /usr/local/sbin/plus4-qidi-screen-sleep

    write_if_changed /etc/systemd/system/plus4-qidi-screen-sleep.service <<'EOF' || true
[Unit]
Description=QiDi Plus4 display sleep when stock screen service is disabled
After=local-fs.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/plus4-qidi-screen-sleep
RemainAfterExit=yes
TimeoutStartSec=35

[Install]
WantedBy=multi-user.target
EOF

    systemctl daemon-reload

    if ! systemctl enable plus4-qidi-screen-sleep.service >/dev/null 2>&1; then
        echo "Warning: could not enable plus4-qidi-screen-sleep.service for boot"
        return 0
    fi

    echo "Enabled: QIDI display sleep at boot while stock screen service is masked"
}

remove_qidi_screen_boot_sleep() {
    local removed=0

    systemctl disable --now plus4-qidi-screen-sleep.service >/dev/null 2>&1 || true

    if [ -f /etc/systemd/system/plus4-qidi-screen-sleep.service ]; then
        rm -f /etc/systemd/system/plus4-qidi-screen-sleep.service
        removed=1
    fi

    if [ -f /usr/local/sbin/plus4-qidi-screen-sleep ]; then
        rm -f /usr/local/sbin/plus4-qidi-screen-sleep
        removed=1
    fi

    systemctl daemon-reload

    if [ "$removed" -eq 1 ]; then
        echo "Removed: QIDI display sleep-at-boot helper"
    fi
}

disable_qidi_screen_service() {
    install_qidi_screen_boot_sleep

    if qidi_screen_disabled; then
        echo "Already done: QIDI screen service / xindi is disabled and masked"
        qidi_screen_set_sleep 1
        return 0
    fi

    systemctl disable --now makerbase-client.service >/dev/null 2>&1 || true

    pkill -f '/root/xindi/build/xindi' >/dev/null 2>&1 || true
    pkill -f '/root/xindi/build/start.sh' >/dev/null 2>&1 || true
    pkill -f '/root/QIDILink-client/udp_server' >/dev/null 2>&1 || true

    sleep 1
    qidi_screen_set_sleep 1

    systemctl mask makerbase-client.service >/dev/null 2>&1 || true
    systemctl daemon-reload
    echo "Disabled: QIDI screen service / xindi / QIDILink stack"
}

enable_qidi_screen_service() {
    local unit="makerbase-client.service"

    remove_qidi_screen_boot_sleep

    systemctl unmask "$unit" >/dev/null 2>&1 || true
    systemctl daemon-reload

    if ! service_exists "$unit"; then
        echo "Cannot re-enable QIDI screen service: $unit not found"
        return 0
    fi

    if ! systemctl enable "$unit" >/dev/null 2>&1; then
        echo "Warning: could not enable $unit for boot"
        systemctl is-enabled "$unit" 2>/dev/null || true
    fi

    systemctl stop "$unit" >/dev/null 2>&1 || true
    pkill -f '/root/xindi/build/xindi' >/dev/null 2>&1 || true
    pkill -f '/root/xindi/build/start.sh' >/dev/null 2>&1 || true
    pkill -f '/root/QIDILink-client/udp_server' >/dev/null 2>&1 || true

    sleep 1
    qidi_screen_set_sleep 0

    systemctl reset-failed "$unit" >/dev/null 2>&1 || true

    if ! systemctl restart "$unit"; then
        echo "Failed: QIDI screen service / xindi did not start"
        systemctl --no-pager --full status "$unit" 2>&1 || true
        journalctl -u "$unit" -n 40 --no-pager 2>&1 || true
        return 0
    fi

    sleep 2

    if ! systemctl is-active --quiet "$unit"; then
        echo "Failed: $unit is not active after restart"
        systemctl --no-pager --full status "$unit" 2>&1 || true
        journalctl -u "$unit" -n 40 --no-pager 2>&1 || true
        return 0
    fi

    echo "Re-enabled: QIDI screen service / xindi stack"

    if qidi_screen_processes_running; then
        echo "Verified: QIDI screen / xindi process is running"
    else
        echo "Warning: $unit is active, but no expected xindi/QIDILink process was detected yet"
    fi
}

install_xindi_limit() {
    if xindi_limit_applied; then
        echo "Already done: xindi / makerbase-client limit"
        return 0
    fi

    write_if_changed /etc/systemd/system/makerbase-client.service.d/override.conf <<EOF || true
[Service]
Nice=5
CPUAccounting=true
CPUWeight=10
CPUQuota=${XINDI_CPU_QUOTA}
CPUAffinity=0
EOF

    add_restart_service "makerbase-client.service"
    systemctl daemon-reload
}

install_obico_limit() {
    if ! service_exists "moonraker-obico.service"; then
        echo "Skipping: moonraker-obico.service not found"
        return 0
    fi

    if obico_limit_applied; then
        echo "Already done: Obico CPU limit"
        return 0
    fi

    write_if_changed /etc/systemd/system/moonraker-obico.service.d/override.conf <<EOF || true
[Service]
Nice=5
CPUAccounting=true
CPUWeight=30
CPUQuota=${OBICO_CPU_QUOTA}
EOF

    add_restart_service "moonraker-obico.service"
    systemctl daemon-reload
}

patch_obico_streaming_disabled() {
    local cfg="/home/mks/printer_data/config/moonraker-obico.cfg"

    if [ ! -f "$cfg" ]; then
        echo "Skipping: $cfg not found"
        return 0
    fi

    if obico_streaming_disabled && obico_logging_info; then
        echo "Already done: Obico live video streaming disabled and logging INFO"
        return 0
    fi

    python3 - "$cfg" <<'PY'
import sys
from pathlib import Path

path = Path(sys.argv[1])
lines = path.read_text(encoding="utf-8").splitlines()

def rebuild_sections(current_lines):
    sections = {}
    for i, line in enumerate(current_lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            sections[stripped[1:-1].strip()] = i
    return sections

sections = rebuild_sections(lines)

def ensure_section(section):
    global lines, sections
    if section not in sections:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"[{section}]")
        sections = rebuild_sections(lines)

def set_key(section, key, value):
    global lines, sections
    ensure_section(section)

    start = sections[section] + 1
    end = len(lines)

    for _, idx in sections.items():
        if idx > sections[section]:
            end = min(end, idx)

    for i in range(start, end):
        stripped = lines[i].strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue

        current_key = stripped.split("=", 1)[0].strip().lower()
        if current_key == key.lower():
            lines[i] = f"{key} = {value}"
            return

    lines.insert(end, f"{key} = {value}")
    sections = rebuild_sections(lines)

set_key("webcam", "disable_video_streaming", "True")
set_key("logging", "level", "INFO")

path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
PY

    add_restart_service "moonraker-obico.service"
    echo "Updated: Obico live video streaming disabled and logging INFO"
}

patch_obico_streaming_enabled() {
    local cfg="/home/mks/printer_data/config/moonraker-obico.cfg"

    if [ ! -f "$cfg" ]; then
        echo "Skipping: $cfg not found"
        return 0
    fi

    if ! grep -Eiq '^[[:space:]]*disable_video_streaming[[:space:]]*=[[:space:]]*True[[:space:]]*$' "$cfg"; then
        echo "Already done: Obico live video streaming is enabled or not disabled by config"
        return 0
    fi

    python3 - "$cfg" <<'PY'
import sys
from pathlib import Path

path = Path(sys.argv[1])
lines = path.read_text(encoding="utf-8").splitlines()

def rebuild_sections(current_lines):
    sections = {}
    for i, line in enumerate(current_lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            sections[stripped[1:-1].strip()] = i
    return sections

sections = rebuild_sections(lines)

if "webcam" not in sections:
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    raise SystemExit(0)

start = sections["webcam"] + 1
end = len(lines)

for _, idx in sections.items():
    if idx > sections["webcam"]:
        end = min(end, idx)

for i in range(start, end):
    stripped = lines[i].strip()
    if not stripped or stripped.startswith("#") or "=" not in stripped:
        continue

    key = stripped.split("=", 1)[0].strip().lower()
    if key == "disable_video_streaming":
        lines[i] = "disable_video_streaming = False"
        break

path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
PY

    add_restart_service "moonraker-obico.service"
    echo "Updated: Obico live video streaming enabled"
}

install_clock_recovery() {
    local file="/etc/systemd/timesyncd.conf.d/plus4-clock-recovery.conf"

    if ! service_exists "systemd-timesyncd.service"; then
        echo "Skipping: systemd-timesyncd.service not found"
        return 0
    fi

    if clock_recovery_applied; then
        echo "Already done: DNS-independent clock recovery"
        return 0
    fi

    write_if_changed "$file" <<'EOF' || true
[Time]
NTP=162.159.200.1 162.159.200.123
EOF

    add_restart_service "systemd-timesyncd.service"
    echo "Configured: DNS-independent clock recovery using fixed Cloudflare NTP IPs"
}

disable_wifi_if_safe() {
    if wifi_disable_applied; then
        echo "Already done: Wi-Fi service/interface disabled"
        return 0
    fi

    local eth_has_ip="0"
    local ssh_iface=""

    if ip -4 addr show eth0 2>/dev/null | grep -q "inet "; then
        eth_has_ip="1"
    fi

    if [ -n "${SSH_CLIENT:-}" ]; then
        local ssh_ip
        ssh_ip="$(echo "$SSH_CLIENT" | awk '{print $1}')"
        ssh_iface="$(ip route get "$ssh_ip" 2>/dev/null | awk '{for (i=1;i<=NF;i++) if ($i=="dev") print $(i+1); exit}')"
    fi

    if [ "$ssh_iface" = "wlan0" ]; then
        echo "Skipping Wi-Fi disable: current SSH session appears to use wlan0"
        return 0
    fi

    if [ "$eth_has_ip" != "1" ]; then
        echo "Skipping Wi-Fi disable: eth0 has no IPv4 address"
        return 0
    fi

    if service_exists "makerbase-wlan0.service"; then
        systemctl disable makerbase-wlan0.service >/dev/null 2>&1 || true
        systemctl stop makerbase-wlan0.service >/dev/null 2>&1 || true
    fi

    ip link set wlan0 down 2>/dev/null || true
    echo "Disabled: Wi-Fi service/interface"
}

undo_cpu_performance() {
    if [ ! -f /etc/systemd/system/plus4-cpu-performance.service ] && [ ! -f /usr/local/sbin/plus4-cpu-performance ]; then
        echo "Already done: CPU performance governor service is not installed"
        return 0
    fi

    systemctl disable --now plus4-cpu-performance.service >/dev/null 2>&1 || true
    rm -f /etc/systemd/system/plus4-cpu-performance.service
    rm -f /usr/local/sbin/plus4-cpu-performance
    systemctl daemon-reload

    echo "Removed: CPU performance governor service"
}

undo_core_service_weights() {
    local removed=0
    local file=""

    for file in \
        /etc/systemd/system/klipper.service.d/override.conf \
        /etc/systemd/system/moonraker.service.d/override.conf \
        /etc/systemd/system/webcamd.service.d/override.conf \
        /etc/systemd/system/nginx.service.d/override.conf; do
        if [ -f "$file" ]; then
            rm -f "$file"
            removed=1
            echo "Removed: $file"
        fi
    done

    rmdir \
        /etc/systemd/system/klipper.service.d \
        /etc/systemd/system/moonraker.service.d \
        /etc/systemd/system/webcamd.service.d \
        /etc/systemd/system/nginx.service.d \
        2>/dev/null || true

    if [ "$removed" -eq 0 ]; then
        echo "Already done: core service weights / strict affinity are not installed"
        return 0
    fi

    add_restart_service "klipper.service"
    add_restart_service "moonraker.service"
    add_restart_service "webcamd.service"
    add_restart_service "nginx.service"
    systemctl daemon-reload
}

undo_xindi_limit() {
    local file="/etc/systemd/system/makerbase-client.service.d/override.conf"

    if [ ! -f "$file" ]; then
        echo "Already done: xindi / makerbase-client limit is not installed"
        return 0
    fi

    rm -f "$file"
    rmdir /etc/systemd/system/makerbase-client.service.d 2>/dev/null || true

    add_restart_service "makerbase-client.service"
    systemctl daemon-reload
    echo "Removed: xindi / makerbase-client limit"
}

undo_obico_limit() {
    local file="/etc/systemd/system/moonraker-obico.service.d/override.conf"

    if [ ! -f "$file" ]; then
        echo "Already done: Obico CPU limit is not installed"
        return 0
    fi

    rm -f "$file"
    rmdir /etc/systemd/system/moonraker-obico.service.d 2>/dev/null || true

    add_restart_service "moonraker-obico.service"
    systemctl daemon-reload
    echo "Removed: Obico CPU limit"
}

undo_clock_recovery() {
    local file="/etc/systemd/timesyncd.conf.d/plus4-clock-recovery.conf"

    if [ ! -f "$file" ]; then
        echo "Already done: DNS-independent clock recovery is not installed"
        return 0
    fi

    rm -f "$file"
    rmdir /etc/systemd/timesyncd.conf.d 2>/dev/null || true
    add_restart_service "systemd-timesyncd.service"
    echo "Removed: DNS-independent clock recovery"
}

undo_wifi_disable() {
    if service_exists "makerbase-wlan0.service"; then
        systemctl enable makerbase-wlan0.service >/dev/null 2>&1 || true
        systemctl start makerbase-wlan0.service >/dev/null 2>&1 || true
    fi

    ip link set wlan0 up 2>/dev/null || true
    echo "Re-enabled: makerbase-wlan0.service / wlan0"
}

resolve_scheduling_conflict() {
    if [ "$DO_SERVICE_WEIGHTS" = "1" ] && [ "$DO_STRICT_AFFINITY" = "1" ]; then
        echo
        echo "Scheduling mode conflict:"
        echo "You selected both scheduling modes."
        echo
        echo "Core weights only:"
        echo "  Safer. Gives Klipper priority without pinning services to fixed CPU cores."
        echo
        echo "Strict affinity:"
        echo "  More aggressive. Includes core weights and pins services to specific CPU cores."
        echo
        echo "Pick one mode."
        echo

        if ask_yes_no "Use strict CPU affinity instead of weights-only mode?" "n"; then
            DO_SERVICE_WEIGHTS=0
            DO_STRICT_AFFINITY=1
            echo "Selected scheduling mode: strict CPU affinity."
        else
            DO_SERVICE_WEIGHTS=1
            DO_STRICT_AFFINITY=0
            echo "Selected scheduling mode: core weights only."
        fi
    fi
}

resolve_qidi_screen_conflict() {
    if [ "$DO_QIDI_SCREEN_DISABLE" = "1" ] && [ "$DO_XINDI_LIMIT" = "1" ]; then
        echo
        echo "QIDI screen service conflict:"
        echo "You selected both disable and CPU-limit for the screen service."
        echo "Disable wins because a stopped/masked service cannot also be limited."
        DO_XINDI_LIMIT=0
    fi
}

render_checkbox_menu() {
    local current="$1"
    local title="$2"
    local checked
    local prefix
    local marker
    local i
    local last_group=""

    clear
    echo "$title"
    echo
    echo "All items start unchecked."
    echo "Use Up/Down or j/k to move."
    echo "Use Space or number keys to toggle."
    echo "Press Enter to continue."
    echo "Press q to go back."
    echo

    for i in "${!MENU_LABELS[@]}"; do
        if [ "${MENU_GROUPS[i]}" != "$last_group" ]; then
            last_group="${MENU_GROUPS[i]}"
            echo
            echo "== $last_group =="
        fi

        checked="[ ]"

        if [ "${MENU_SELECTED[i]}" = "1" ]; then
            checked="[x]"
        fi

        prefix="  "

        if [ "$i" -eq "$current" ]; then
            prefix="> "
        fi

        marker=$((i + 1))
        printf "%s%s %d. %s\n" "$prefix" "$checked" "$marker" "${MENU_LABELS[i]}"
    done

    echo
}

toggle_menu_item() {
    local index="$1"

    if [ "${MENU_SELECTED[index]}" = "1" ]; then
        MENU_SELECTED[index]=0
    else
        MENU_SELECTED[index]=1
    fi
}

checkbox_menu() {
    local title="$1"

    if [ ! -t 0 ]; then
        echo "Interactive mode requires a terminal."
        exit 1
    fi

    local current=0
    local key=""
    local rest=""
    local max_index
    local idx

    max_index=$((${#MENU_LABELS[@]} - 1))

    while true; do
        render_checkbox_menu "$current" "$title"

        key=""
        rest=""
        IFS= read -rsn1 key || true

        case "$key" in
            "")
                break
                ;;
            " ")
                toggle_menu_item "$current"
                ;;
            q|Q)
                return 1
                ;;
            j|J)
                if [ "$current" -lt "$max_index" ]; then
                    current=$((current + 1))
                else
                    current=0
                fi
                ;;
            k|K)
                if [ "$current" -gt 0 ]; then
                    current=$((current - 1))
                else
                    current="$max_index"
                fi
                ;;
            1|2|3|4|5|6|7|8|9)
                idx=$((key - 1))
                if [ "$idx" -le "$max_index" ]; then
                    toggle_menu_item "$idx"
                fi
                ;;
            0)
                idx=9
                if [ "$idx" -le "$max_index" ]; then
                    toggle_menu_item "$idx"
                fi
                ;;
            $'\e')
                IFS= read -rsn2 -t 0.1 rest || true
                case "$rest" in
                    "[A")
                        if [ "$current" -gt 0 ]; then
                            current=$((current - 1))
                        else
                            current="$max_index"
                        fi
                        ;;
                    "[B")
                        if [ "$current" -lt "$max_index" ]; then
                            current=$((current + 1))
                        else
                            current=0
                        fi
                        ;;
                esac
                ;;
        esac
    done

    clear
    return 0
}

select_apply_options() {
    MENU_LABELS=(
        "Disable old community /etc/init.d/tuning boot script"
        "Force CPU governor to performance using this script"
        "Apply core service CPU weights only"
        "Apply strict CPU affinity instead of weights-only mode"
        "Disable QIDI screen service / xindi completely"
        "Limit QIDI screen service / xindi on CPU 0"
        "Keep Obico running but lower priority and cap CPU"
        "Disable Obico live video streaming"
        "Enable DNS-independent clock recovery"
        "Disable Wi-Fi service/interface if Ethernet is active"
    )

    MENU_GROUPS=(
        "Migration"
        "CPU"
        "Advanced service scheduling"
        "Advanced service scheduling"
        "QIDI screen service"
        "QIDI screen service"
        "Obico"
        "Obico"
        "Network"
        "Network"
    )

    MENU_SELECTED=(0 0 0 0 0 0 0 0 0 0)

    checkbox_menu "QiDi Plus4 Optional Tuning - Apply" || return 1

    DO_OLD_TUNING_DISABLE="${MENU_SELECTED[0]}"
    DO_CPU_PERFORMANCE="${MENU_SELECTED[1]}"
    DO_SERVICE_WEIGHTS="${MENU_SELECTED[2]}"
    DO_STRICT_AFFINITY="${MENU_SELECTED[3]}"
    DO_QIDI_SCREEN_DISABLE="${MENU_SELECTED[4]}"
    DO_XINDI_LIMIT="${MENU_SELECTED[5]}"
    DO_OBICO_LIMIT="${MENU_SELECTED[6]}"
    DO_OBICO_STREAMING="${MENU_SELECTED[7]}"
    DO_CLOCK_RECOVERY="${MENU_SELECTED[8]}"
    DO_WIFI_DISABLE="${MENU_SELECTED[9]}"

    resolve_scheduling_conflict
    resolve_qidi_screen_conflict

    if [ "$DO_XINDI_LIMIT" = "1" ]; then
        XINDI_CPU_QUOTA="$(ask_value "xindi CPU quota" "$XINDI_CPU_QUOTA")"
    fi

    if [ "$DO_OBICO_LIMIT" = "1" ]; then
        OBICO_CPU_QUOTA="$(ask_value "Obico CPU quota" "$OBICO_CPU_QUOTA")"
    fi

    if [ "$DO_OLD_TUNING_DISABLE$DO_CPU_PERFORMANCE$DO_SERVICE_WEIGHTS$DO_STRICT_AFFINITY$DO_QIDI_SCREEN_DISABLE$DO_XINDI_LIMIT$DO_OBICO_LIMIT$DO_OBICO_STREAMING$DO_CLOCK_RECOVERY$DO_WIFI_DISABLE" = "0000000000" ]; then
        echo "Nothing selected."
        return 1
    fi
}

select_undo_options() {
    MENU_LABELS=(
        "Re-enable old community /etc/init.d/tuning boot script"
        "Undo CPU performance governor service from this script"
        "Undo core service CPU weights and strict affinity"
        "Re-enable QIDI screen service / xindi"
        "Undo QIDI screen service / xindi systemd limit"
        "Undo Obico CPU limit"
        "Re-enable Obico live video streaming"
        "Undo DNS-independent clock recovery"
        "Re-enable Wi-Fi service/interface"
    )

    MENU_GROUPS=(
        "Migration"
        "CPU"
        "Advanced service scheduling"
        "QIDI screen service"
        "QIDI screen service"
        "Obico"
        "Obico"
        "Network"
        "Network"
    )

    MENU_SELECTED=(0 0 0 0 0 0 0 0 0)

    checkbox_menu "QiDi Plus4 Optional Tuning - Undo" || return 1

    DO_OLD_TUNING_DISABLE="${MENU_SELECTED[0]}"
    DO_CPU_PERFORMANCE="${MENU_SELECTED[1]}"
    DO_SERVICE_WEIGHTS="${MENU_SELECTED[2]}"
    DO_STRICT_AFFINITY=0
    DO_QIDI_SCREEN_DISABLE="${MENU_SELECTED[3]}"
    DO_XINDI_LIMIT="${MENU_SELECTED[4]}"
    DO_OBICO_LIMIT="${MENU_SELECTED[5]}"
    DO_OBICO_STREAMING="${MENU_SELECTED[6]}"
    DO_CLOCK_RECOVERY="${MENU_SELECTED[7]}"
    DO_WIFI_DISABLE="${MENU_SELECTED[8]}"

    if [ "$DO_OLD_TUNING_DISABLE$DO_CPU_PERFORMANCE$DO_SERVICE_WEIGHTS$DO_QIDI_SCREEN_DISABLE$DO_XINDI_LIMIT$DO_OBICO_LIMIT$DO_OBICO_STREAMING$DO_CLOCK_RECOVERY$DO_WIFI_DISABLE" = "000000000" ]; then
        echo "Nothing selected."
        return 1
    fi
}

show_apply_plan() {
    echo
    echo "===== APPLY PLAN ====="

    if [ "$DO_OLD_TUNING_DISABLE" = "1" ]; then
        old_tuning_disabled && echo "- Old community tuning boot script: already done" || echo "- Old community tuning boot script: will disable"
    fi

    if [ "$DO_CPU_PERFORMANCE" = "1" ]; then
        cpu_performance_applied && echo "- CPU governor performance service: already done" || echo "- CPU governor performance service: will apply"
    fi

    if [ "$DO_SERVICE_WEIGHTS" = "1" ]; then
        if core_weights_applied && ! strict_affinity_applied; then
            echo "- Core service CPU weights-only mode: already done"
        else
            echo "- Core service CPU weights-only mode: will apply/update"
        fi
    fi

    if [ "$DO_STRICT_AFFINITY" = "1" ]; then
        if strict_affinity_applied && core_weights_applied; then
            echo "- Strict CPU affinity mode: already done"
        else
            echo "- Strict CPU affinity mode: will apply/update"
            echo "  - Klipper CPU 1/2"
            echo "  - Moonraker/nginx/webcamd CPU 3"
            echo "  - Includes core CPU weights"
        fi
    fi

    if [ "$DO_QIDI_SCREEN_DISABLE" = "1" ]; then
        qidi_screen_disabled && echo "- QIDI screen service / xindi: already disabled and persistent" || echo "- QIDI screen service / xindi: will disable/mask and persist screen sleep across boot"
    fi

    if [ "$DO_XINDI_LIMIT" = "1" ]; then
        xindi_limit_applied && echo "- xindi/makerbase-client limit: already done" || echo "- xindi/makerbase-client limit: will apply/update"
    fi

    if [ "$DO_OBICO_LIMIT" = "1" ]; then
        obico_limit_applied && echo "- Obico CPU limit: already done" || echo "- Obico CPU limit: will apply/update"
    fi

    if [ "$DO_OBICO_STREAMING" = "1" ]; then
        if obico_streaming_disabled && obico_logging_info; then
            echo "- Obico streaming disabled + logging INFO: already done"
        else
            echo "- Obico streaming disabled + logging INFO: will apply/update"
        fi
    fi

    if [ "$DO_CLOCK_RECOVERY" = "1" ]; then
        clock_recovery_applied && echo "- DNS-independent clock recovery: already done" || echo "- DNS-independent clock recovery: will apply"
    fi

    if [ "$DO_WIFI_DISABLE" = "1" ]; then
        wifi_disable_applied && echo "- Wi-Fi disable: already done" || echo "- Wi-Fi disable: will apply if safe"
    fi

    echo "- Backup current files before changes"
    echo "- Restart only changed/touched services"
    echo
}

show_undo_plan() {
    echo
    echo "===== UNDO PLAN ====="
    [ "$DO_OLD_TUNING_DISABLE" = "1" ] && echo "- Re-enable old community tuning boot script"
    [ "$DO_CPU_PERFORMANCE" = "1" ] && echo "- Remove CPU performance governor service from this script"
    [ "$DO_SERVICE_WEIGHTS" = "1" ] && echo "- Remove core service weights and strict affinity overrides"
    [ "$DO_QIDI_SCREEN_DISABLE" = "1" ] && echo "- Remove boot screen-sleep helper and re-enable QIDI screen service / xindi"
    [ "$DO_XINDI_LIMIT" = "1" ] && echo "- Remove xindi/makerbase-client systemd limit"
    [ "$DO_OBICO_LIMIT" = "1" ] && echo "- Remove Obico CPU limit"
    [ "$DO_OBICO_STREAMING" = "1" ] && echo "- Set Obico disable_video_streaming=False"
    [ "$DO_CLOCK_RECOVERY" = "1" ] && echo "- Remove DNS-independent clock recovery"
    [ "$DO_WIFI_DISABLE" = "1" ] && echo "- Re-enable makerbase-wlan0.service and wlan0"
    echo "- Backup current files before undo"
    echo "- Restart only changed/touched services"
    echo
}

do_apply_menu() {
    clear
    select_apply_options || return 0
    show_apply_plan

    if ! ask_yes_no "Commit/apply these selected changes now?" "n"; then
        echo "Aborted. No changes applied."
        read -r -p "Press Enter to continue..." _
        return 0
    fi

    mkdir -p "$BACKUP_ROOT"
    backup_current_state

    [ "$DO_OLD_TUNING_DISABLE" = "1" ] && apply_disable_old_tuning
    [ "$DO_CPU_PERFORMANCE" = "1" ] && install_cpu_performance_service

    if [ "$DO_SERVICE_WEIGHTS" = "1" ] || [ "$DO_STRICT_AFFINITY" = "1" ]; then
        install_core_service_weights
    fi

    [ "$DO_QIDI_SCREEN_DISABLE" = "1" ] && disable_qidi_screen_service
    [ "$DO_XINDI_LIMIT" = "1" ] && install_xindi_limit
    [ "$DO_OBICO_LIMIT" = "1" ] && install_obico_limit
    [ "$DO_OBICO_STREAMING" = "1" ] && patch_obico_streaming_disabled
    [ "$DO_CLOCK_RECOVERY" = "1" ] && install_clock_recovery
    [ "$DO_WIFI_DISABLE" = "1" ] && disable_wifi_if_safe

    restart_changed_services

    echo
    echo "Applied selected Plus4 optional tuning changes."
    read -r -p "Press Enter to continue..." _
}

do_undo_menu() {
    clear
    select_undo_options || return 0
    show_undo_plan

    if ! ask_yes_no "Commit/undo these selected changes now?" "n"; then
        echo "Aborted. No changes undone."
        read -r -p "Press Enter to continue..." _
        return 0
    fi

    mkdir -p "$BACKUP_ROOT"
    backup_current_state

    [ "$DO_OLD_TUNING_DISABLE" = "1" ] && undo_disable_old_tuning
    [ "$DO_CPU_PERFORMANCE" = "1" ] && undo_cpu_performance
    [ "$DO_SERVICE_WEIGHTS" = "1" ] && undo_core_service_weights
    [ "$DO_QIDI_SCREEN_DISABLE" = "1" ] && enable_qidi_screen_service
    [ "$DO_XINDI_LIMIT" = "1" ] && undo_xindi_limit
    [ "$DO_OBICO_LIMIT" = "1" ] && undo_obico_limit
    [ "$DO_OBICO_STREAMING" = "1" ] && patch_obico_streaming_enabled
    [ "$DO_CLOCK_RECOVERY" = "1" ] && undo_clock_recovery
    [ "$DO_WIFI_DISABLE" = "1" ] && undo_wifi_disable

    restart_changed_services

    echo
    echo "Undone selected Plus4 optional tuning changes."
    read -r -p "Press Enter to continue..." _
}

print_matching_services() {
    local pattern="klippy|xindi|makerbase|moonraker|obico|janus|mjpg|webcam|nginx|tailscale|udp_server|ffmpeg|aic|wlan"

    ps -eo pid,ppid,ni,psr,stat,%cpu,%mem,comm,args --sort=-%cpu \
        | awk -v pat="$pattern" 'NR == 1 || ($0 ~ pat && $0 !~ /awk -v pat/)'
}

plain_status_summary() {
    echo "===== EASY STATUS ====="

    old_tuning_disabled \
        && echo "Old community tuning boot script: disabled or not installed" \
        || echo "Old community tuning boot script: ENABLED"

    cpu_performance_applied \
        && echo "CPU performance service from this script: applied" \
        || echo "CPU performance service from this script: not applied"

    all_governors_performance \
        && echo "CPU governor right now: performance" \
        || echo "CPU governor right now: not fully performance"

    if core_weights_applied && ! strict_affinity_applied; then
        echo "Scheduling mode: core weights only"
    elif core_weights_applied && strict_affinity_applied; then
        echo "Scheduling mode: strict CPU affinity"
    else
        echo "Scheduling mode: not applied"
    fi

    qidi_screen_disabled \
        && echo "QIDI screen service / xindi: disabled, masked, and boot-persistent" \
        || echo "QIDI screen service / xindi: enabled or not fully disabled"

    qidi_screen_processes_running \
        && echo "QIDI screen/QIDILink processes: running" \
        || echo "QIDI screen/QIDILink processes: not running"

    xindi_limit_applied \
        && echo "xindi systemd limit on CPU 0: applied" \
        || echo "xindi systemd limit on CPU 0: not applied"

    obico_limit_applied \
        && echo "Obico CPU limit: applied" \
        || echo "Obico CPU limit: not applied"

    obico_streaming_disabled \
        && echo "Obico live video streaming: disabled" \
        || echo "Obico live video streaming: enabled or not configured"

    obico_logging_info \
        && echo "Obico logging level INFO: applied" \
        || echo "Obico logging level INFO: not applied"

    clock_recovery_applied \
        && echo "DNS-independent clock recovery: applied" \
        || echo "DNS-independent clock recovery: not applied"

    wifi_disable_applied \
        && echo "Wi-Fi service/interface: disabled" \
        || echo "Wi-Fi service/interface: not fully disabled"

    echo
}

status_report() {
    clear

    echo "===== TIME / UPTIME / LOAD ====="
    date
    uptime
    echo

    echo "===== MEMORY ====="
    free -h
    echo

    plain_status_summary

    echo "===== NETWORK ====="
    ip -br addr
    echo

    echo "===== TOP PRINT / NETWORK SERVICES ====="
    print_matching_services
    echo

    echo "===== OBICO CONFIG ====="
    grep -nEi "disable_video_streaming|snapshot_url|stream_url|level" /home/mks/printer_data/config/moonraker-obico.cfg 2>/dev/null || true
    echo

    read -r -p "Press Enter to continue..." _
}

cutter_action() {
    local action="$1"
    local script_dir
    script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || return 1
    if ! command -v python3 >/dev/null; then
        echo "Python 3 is required for Double Cut management."
        return 1
    fi
    python3 - "$action" "$script_dir" "$BACKUP_ROOT" <<'PLUS4_CUTTER_PY'
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

SECTION = 'plus4_cutter_tension'
SOURCE_FILE = 'plus4_cutter_tension.py'
SOURCE_HASH = 'e2b0b1b231b2fba24e3f4baacacec827eec709bfbe019b4fd47162b3f930a381'
KNOWN_HASHES = {SOURCE_HASH,
                '0bd45de237931a3d3a0697bab77fb3580c370e0cc332e0b6e38f9604e733ca4e',
                '86e658ce7e2242ca6157a31bbb1ff4bd63a47e5a7aa99107addcb264e534f561'}
FIRMWARE_HASHES = {
    'box_extras.so': '5365ce78cff4d0e5fb480ee1366addfae227606ee7b28f16d97da3224d490cd3',
    'box_stepper.so': 'd3168f9067cf81bad1b5ad86c2219b72de66a5a8d68bea10e141fbe407cda867',
}
SOURCE_URL = ('https://raw.githubusercontent.com/dillacorn/QiDi_Plus4/main/'
              'Fluidd/klipper-extras/' + SOURCE_FILE)
URL = 'http://127.0.0.1:7125'


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def api(path):
    with urllib.request.urlopen(URL + path, timeout=10) as response:
        return json.load(response)['result']


def query(*names):
    return api('/printer/objects/query?' + '&'.join(
        urllib.parse.quote(name, safe='') for name in names))['status']


def locate(info):
    config = Path(info['config_file'])
    extras = Path(info['klipper_path']) / 'klippy' / 'extras'
    require(config.is_absolute() and config.is_file() and not config.is_symlink(),
            'Unable to identify a regular live printer.cfg')
    require(extras.is_absolute() and extras.is_dir(), 'Klipper extras directory unavailable')
    target = extras / SOURCE_FILE
    require(not target.is_symlink() and (not target.exists() or target.is_file()),
            'Cutter extra path is not a regular file')
    return config, extras, target


def preflight():
    info = api('/printer/info')
    require(info.get('state') == 'ready', 'Klipper must be ready')
    status = query('print_stats', 'virtual_sdcard', 'pause_resume', 'heaters',
                   'box_extras', 'save_variables', 'configfile')
    require(status['print_stats']['state'] in ('standby', 'complete', 'cancelled', 'error')
            and status['virtual_sdcard']['is_active'] is False
            and status['pause_resume']['is_paused'] is False, 'Printer is not idle')
    heaters = status['heaters']['available_heaters']
    require(isinstance(heaters, list) and 'extruder' in heaters and 'heater_bed' in heaters,
            'Unable to identify all heater targets')
    values = query(*heaters)
    require(all(float(values[name]['target']) == 0 for name in heaters), 'A heater is active')
    sv = status['save_variables']['variables']
    require(int(status['box_extras']['box_button_state']) == 0
            and int(sv['is_tool_change']) == 0 and sv['retry_step'] is None,
            'AMS busy or recovery pending; resolve through normal Box controls')
    require(not api('/server/job_queue/status')['queued_jobs'], 'A print is queued')
    return info, status['configfile']['config'].get(SECTION)


def disabled(value):
    return str(value).strip().lower() in ('false', '0', 'no', 'off')


def config_for(original, active, install):
    # Only a root-file section with known options is eligible. Never rewrite
    # other sections, includes, user calibration, or automatic SAVE_CONFIG.
    text = original.decode('utf-8')
    lines = text.splitlines(keepends=True)
    header = re.compile(r'^\s*\[plus4_cutter_tension\]\s*(?:[#;].*)?$')
    boundary = re.compile(r'^\s*\[|^#\*#')
    matches = [i for i, line in enumerate(lines) if header.fullmatch(line.rstrip('\r\n'))]
    require(len(matches) <= 1, 'Duplicate cutter sections')
    require(bool(matches) == (active is not None), 'Cutter section is included or inconsistent; edit manually')
    if active is not None:
        require(set(active) <= {'enable', 'repeat_blade'}, 'Unknown cutter config options')
        require(disabled(active.get('enable', False)), 'Feeder hold is enabled; disable it separately first')
        start = matches[0]
        end = next((i for i in range(start + 1, len(lines)) if boundary.match(lines[i])), len(lines))
        options = []
        for i in range(start + 1, end):
            clean = lines[i].strip()
            if not clean or clean.startswith(('#', ';')):
                continue
            match = re.fullmatch(r'(enable|repeat_blade)\s*[:=]\s*(true|false|yes|no|on|off|0|1)\s*(?:[#;].*)?', clean, re.I)
            require(match is not None and match.group(1).lower() not in options,
                    'Unexpected cutter section content; refusing to rewrite')
            options.append(match.group(1).lower())
        # Keep comments and blank lines; replace only header/known options.
        keep = [line for line in lines[start + 1:end] if not line.strip() or line.lstrip().startswith(('#', ';'))]
        lines[start:end] = (['[plus4_cutter_tension]\n', 'enable: false\n',
                             'repeat_blade: true\n'] if install else []) + keep
    elif install:
        start = next((i for i, line in enumerate(lines) if line.startswith('#*#')), len(lines))
        if start and not lines[start - 1].endswith(('\n', '\r')):
            lines[start - 1] += '\n'
        lines[start:start] = ['\n[plus4_cutter_tension]\n', 'enable: false\n',
                              'repeat_blade: true\n', '\n']
    return ''.join(lines).encode('utf-8')


def read_source(script_dir):
    local = Path(script_dir) / 'Fluidd' / 'klipper-extras' / SOURCE_FILE
    if local.is_file():
        data = local.read_bytes()
    else:
        with urllib.request.urlopen(SOURCE_URL, timeout=20) as response:
            data = response.read(100000)
    require(digest(data) == SOURCE_HASH, 'Cutter source hash mismatch; use the matching helper release')
    compile(data, SOURCE_FILE, 'exec')
    return data


def atomic_write(path, data, metadata):
    require(not path.is_symlink(), 'Refusing to overwrite a symlink')
    fd, tmp = tempfile.mkstemp(prefix='.' + path.name + '.', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(tmp, stat.S_IMODE(metadata.st_mode))
        os.chown(tmp, metadata.st_uid, metadata.st_gid)
        os.replace(tmp, str(path))
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def unit_pid():
    output = subprocess.check_output(['systemctl', 'show', 'klipper.service',
                                      '-p', 'LoadState', '-p', 'ActiveState',
                                      '-p', 'MainPID', '-p', 'ExecStart'], text=True)
    props = dict(line.split('=', 1) for line in output.splitlines() if '=' in line)
    require(props.get('LoadState') == 'loaded' and props.get('ActiveState') == 'active'
            and '/home/mks/klippy-env/bin/python' in props.get('ExecStart', ''),
            'Unrecognized Klipper service')
    pid = int(props['MainPID'])
    require(pid > 0, 'Klipper has no running PID')
    return pid


def status_report():
    info = api('/printer/info')
    config, extras, target = locate(info)
    active = query('configfile')['configfile']['config'].get(SECTION)
    if not target.exists() and active is None:
        print('Double Cut: not installed (stock cutting)')
        return
    fingerprint = digest(target.read_bytes()) if target.exists() else None
    print('Double Cut file:', 'current' if fingerprint == SOURCE_HASH else
          'known older revision' if fingerprint in KNOWN_HASHES else 'missing or unrecognized')
    print('Enabled at startup:', bool(active is not None and not disabled(active.get('repeat_blade', False))))
    if active is not None:
        runtime = query(SECTION)[SECTION]
        print('Runtime compatible:', runtime.get('stroke_compatible', 'not available'))
        print('Runtime enabled:', runtime.get('stroke_enabled', 'not available'))
        print('Last cut:', runtime.get('stroke_last', 'not available'))
        print('Reason:', runtime.get('stroke_reason', runtime.get('reason', 'not available')))
    else:
        print('No active cutter config section; stock cutting')


def change(install, script_dir, backup_root):
    info, active = preflight()
    config, extras, target = locate(info)
    original = config.read_bytes()
    old_source = target.read_bytes() if target.exists() else None
    require(old_source is None or digest(old_source) in KNOWN_HASHES,
            'Unrecognized existing cutter extension; refusing to overwrite/remove')
    if active is not None:
        live = query(SECTION)[SECTION]
        require(not live.get('busy') and not live.get('stroke_busy') and live.get('enabled') is False,
                'Cutter busy or feeder hold enabled')
    if install:
        for name, expected in FIRMWARE_HASHES.items():
            path = extras / name
            require(path.is_file() and digest(path.read_bytes()) == expected,
                    'Unsupported firmware module: ' + name)
        source = read_source(script_dir)
    else:
        source = None
        if active is None and old_source is None:
            print('Double Cut: already uninstalled')
            return
    desired = config_for(original, active, install)
    old_pid = unit_pid()
    latest, latest_active = preflight()
    require(locate(latest) == (config, extras, target) and latest_active == active
            and config.read_bytes() == original and
            (target.read_bytes() if target.exists() else None) == old_source,
            'Printer files or config changed during preflight')
    backup_base = Path(backup_root) / 'double-cut'
    backup_base.mkdir(parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix='change-', dir=str(backup_base)))
    shutil.copy2(str(config), str(backup / 'printer.cfg'))
    if old_source is not None:
        shutil.copy2(str(target), str(backup / SOURCE_FILE))
    print('Backup:', backup, flush=True)
    config_metadata = config.stat()
    file_metadata = target.stat() if target.exists() else (extras / 'box_extras.so').stat() if install else None
    try:
        if install:
            atomic_write(target, source, file_metadata)
        if desired != original:
            atomic_write(config, desired, config_metadata)
        if not install and target.exists():
            target.unlink()
        require(config.read_bytes() == desired
                and (target.read_bytes() == source if install else not target.exists()),
                'Written files failed verification')
    except BaseException:
        if old_source is not None:
            atomic_write(target, old_source, file_metadata)
        elif target.exists() and digest(target.read_bytes()) == SOURCE_HASH:
            target.unlink()
        if config.read_bytes() != original:
            atomic_write(config, original, config_metadata)
        raise
    print('Restarting Klipper service to reload Python...', flush=True)
    subprocess.run(['systemctl', 'restart', 'klipper.service'], check=True)
    last_error = 'not ready'
    for _ in range(40):
        time.sleep(2)
        try:
            current = api('/printer/info')
            if current.get('state') != 'ready':
                last_error = current.get('state_message', 'not ready')
                continue
            require(unit_pid() != old_pid, 'Klipper process did not restart')
            current_active = query('configfile')['configfile']['config'].get(SECTION)
            require(config.read_bytes() == desired, 'Config changed during restart')
            if install:
                runtime = query(SECTION)[SECTION]
                require(current_active is not None
                        and runtime.get('stroke_compatible') is True
                        and runtime.get('stroke_enabled') is True
                        and runtime.get('enabled') is False
                        and digest(target.read_bytes()) == SOURCE_HASH,
                        'Double Cut runtime/config verification failed: ' + str(runtime))
            else:
                require(current_active is None and not target.exists() and
                        SECTION not in api('/printer/objects/list')['objects'],
                        'Cutter extension still loaded')
            print('PASS: Double Cut ' + ('installed and enabled' if install else 'uninstalled; stock cutting restored'))
            return
        except Exception as error:
            last_error = str(error)
    raise RuntimeError('Restart/verification incomplete; do not print. Backup: %s; last status: %s' % (backup, last_error))


def main():
    action, script_dir, backup_root = sys.argv[1:]
    if action == 'status':
        status_report()
    else:
        require(action in ('install', 'uninstall'), 'Unknown action')
        change(action == 'install', script_dir, backup_root)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('Double Cut: ' + str(error), file=sys.stderr)
        sys.exit(1)
PLUS4_CUTTER_PY
}

cutter_menu() {
    local choice
    while true; do
        clear
        echo "QiDi Plus4 - Double Cut"
        echo
        echo "1. Install / enable Double Cut"
        echo "2. Uninstall / restore stock cutting"
        echo "3. View Double Cut status"
        echo "4. Back"
        read -r -p "Selection [1-4]: " choice
        case "$choice" in
            1|2)
                echo "This changes only the cutter extension/config and restarts Klipper."
                if ask_yes_no "Printer idle, no queued jobs, all heaters off, filament path clear?" n; then
                    if [ "$choice" = "1" ]; then
                        cutter_action install || echo "Install not verified. Retain output and backups."
                    else
                        cutter_action uninstall || echo "Uninstall not verified. Retain output and backups."
                    fi
                else
                    echo "Cancelled."
                fi
                ;;
            3) cutter_action status || echo "Status unavailable." ;;
            4|q|Q) return 0 ;;
            *) echo "Invalid selection." ;;
        esac
        read -r -p "Press Enter to continue..." _
    done
}

main_menu() {
    require_root

    while true; do
        clear
        echo "QiDi Plus4 Optional Tuning"
        echo
        echo "Choose a section:"
        echo
        echo "1. Apply optimizations"
        echo "2. Undo optimizations"
        echo "3. View status"
        echo "4. Double Cut"
        echo "5. Exit"
        echo

        read -r -p "Selection [1-5]: " choice

        case "$choice" in
            1) do_apply_menu ;;
            2) do_undo_menu ;;
            3) status_report ;;
            4) cutter_menu ;;
            5|q|Q) clear; exit 0 ;;
            *) echo "Invalid selection."; sleep 1 ;;
        esac
    done
}

main_menu
