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
import base64
import gzip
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
SOURCE_HASH = '39e2ce1ce1fa3ad69472e6b780d87d2d7cb10c9bd90e96d1cd3331a9b9edc332'
KNOWN_HASHES = {SOURCE_HASH,
                'b19d3bc4af0bf8e93e37bc618da2bedeaacbbf4b68edf4b5d3ef8b263cfc26a3',
                'e2b0b1b231b2fba24e3f4baacacec827eec709bfbe019b4fd47162b3f930a381',
                '0bd45de237931a3d3a0697bab77fb3580c370e0cc332e0b6e38f9604e733ca4e',
                '86e658ce7e2242ca6157a31bbb1ff4bd63a47e5a7aa99107addcb264e534f561'}
FIRMWARE_HASHES = {
    'box_extras.so': '5365ce78cff4d0e5fb480ee1366addfae227606ee7b28f16d97da3224d490cd3',
    'box_stepper.so': 'd3168f9067cf81bad1b5ad86c2219b72de66a5a8d68bea10e141fbe407cda867',
}
CUTTER_SOURCE = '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'
URL = 'http://127.0.0.1:7125'
# Reviewed macro regions: pre-recut, original recut revisions, unified retry.
RECUT_REGIONS = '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'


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


def preflight(allow_recovered_retry=False):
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
    hub = status['box_extras']
    recovered = False
    if allow_recovered_retry and sv['retry_step'] is not None:
        match = re.fullmatch(r'QDE_004_009_([0-3])', str(sv['retry_step']))
        slot = 'slot' + match.group(1) if match else None
        if match and sv.get('box_count') == 1 and sv.get('enable_box') == 1:
            hall = query('hall_filament_width_sensor')['hall_filament_width_sensor']
            recovered = (sv.get('last_load_slot') in ('slot-1', slot)
                         and sv.get('slot_sync') == 'slot-1'
                         and all(sv.get('slot%d' % i) in (0, 1) for i in range(4))
                         and all(sv.get('slot%d' % i, 0) in (0, 1) for i in range(4, 16))
                         and hub.get('b_endstop_state') == 1 and hub.get('e_endstop_state') == 0
                         and 0 <= float(hall['Diameter']) <= 0.5
                         and sv.get('load_retry_num', 0) >= 1000 and sv['load_retry_num'] % 1000 == 0)
    require(int(hub['box_button_state']) == 0 and int(sv['is_tool_change']) == 0
            and (sv['retry_step'] is None or recovered),
            'AMS busy or recovery pending; resolve through normal Box controls')
    if recovered:
        print('Known recovered retry marker preserved; startup will recheck it normally.')
    require(not api('/server/job_queue/status')['queued_jobs'], 'A print is queued')
    return info, status['configfile']['config'].get(SECTION)


def disabled(value):
    return str(value).strip().lower() in ('false', '0', 'no', 'off')


def config_for(original, active, install, repeat_blade=True):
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
                             'repeat_blade: %s\n' % ('true' if repeat_blade else 'false')] if install else []) + keep
    elif install:
        start = next((i for i, line in enumerate(lines) if line.startswith('#*#')), len(lines))
        if start and not lines[start - 1].endswith(('\n', '\r')):
            lines[start - 1] += '\n'
        lines[start:start] = ['\n[plus4_cutter_tension]\n', 'enable: false\n',
                              'repeat_blade: %s\n' % ('true' if repeat_blade else 'false'), '\n']
    return ''.join(lines).encode('utf-8')


def read_source(script_dir):
    local = Path(script_dir) / 'Fluidd' / 'klipper-extras' / SOURCE_FILE
    if local.is_file():
        data = local.read_bytes()
    else:
        data = gzip.decompress(base64.b64decode(CUTTER_SOURCE))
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
        require(not live.get('busy') and not live.get('stroke_busy') and not live.get('retry_busy', False) and live.get('enabled') is False,
                'Cutter busy or feeder hold enabled')
    # Do not remove the shared prerequisite while end-of-print retry is
    # configured or active. Refuse inconsistent runtime/disk state.
    retain_shared = False
    macro_snapshot = None
    macro = config.parent / 'gcode_macro.cfg'
    if not install and macro.exists():
        macro = recut_macro_path(config)
        macro_snapshot = macro.read_bytes()
        if b'variable_end_unload_retry:' in macro_snapshot:
            recut_macro_for(macro_snapshot, False)
            live_retry = query('gcode_macro PRINT_END')['gcode_macro PRINT_END'].get('end_unload_retry')
            require(live_retry in (0, 1), 'Unknown live Cut / Unload Retry setting')
            retain_shared = (b'variable_end_unload_retry: 1\n' in macro_snapshot or live_retry == 1)
    if retain_shared:
        require(active is not None and old_source is not None and digest(old_source) == SOURCE_HASH
                and live.get('compatible') is True, 'Recut prerequisite inconsistent; use Cut / Unload Retry controls first')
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
    desired = config_for(original, active, install or retain_shared, repeat_blade=install)
    old_pid = unit_pid()
    latest, latest_active = preflight()
    require(locate(latest) == (config, extras, target) and latest_active == active
            and config.read_bytes() == original and
            (macro_snapshot is None or macro.read_bytes() == macro_snapshot) and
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
        if not install and not retain_shared and target.exists():
            target.unlink()
        require(config.read_bytes() == desired
                and (target.read_bytes() == (source if install else old_source)
                     if install or retain_shared else not target.exists()),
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
            elif retain_shared:
                runtime = query(SECTION)[SECTION]
                require(current_active is not None and runtime.get('compatible') is True
                        and runtime.get('stroke_enabled') is False and runtime.get('enabled') is False
                        and digest(target.read_bytes()) == SOURCE_HASH
                        and macro.read_bytes() == macro_snapshot,
                        'Shared cutter prerequisite verification failed')
                print('PASS: Double Cut disabled; Cut / Unload Retry prerequisite retained')
                return
            else:
                require(current_active is None and not target.exists() and
                        SECTION not in api('/printer/objects/list')['objects'],
                        'Cutter extension still loaded')
            print('PASS: Double Cut ' + ('installed and enabled' if install else 'uninstalled; stock cutting restored'))
            return
        except Exception as error:
            last_error = str(error)
    raise RuntimeError('Restart/verification incomplete; do not print. Backup: %s; last status: %s' % (backup, last_error))



def recut_macro_path(config):
    macro = config.parent / 'gcode_macro.cfg'
    require(macro.is_file() and not macro.is_symlink()
            and re.search(r'^\[include gcode_macro\.cfg\]\s*$', config.read_text(), re.M),
            'Cannot identify the regular included live gcode_macro.cfg')
    return macro


def recut_macro_for(original, enable):
    text = original.decode('utf-8')
    regions = json.loads(gzip.decompress(base64.b64decode(RECUT_REGIONS)))
    flag = 'variable_end_unload_retry: '
    normalized = text.replace(flag + '1\n', flag + '0\n')
    # Preserve all bytes outside the exact reviewed sections, including Z offset.
    if flag in text or '[gcode_macro _PLUS_END_RECUT]' in text:
        require(text.count(flag + '0\n') + text.count(flag + '1\n') == 1,
                'Unexpected recut option or duplicate section')
        matching = next((revision for revision in regions[1:] if all(
            normalized.count(b.replace(flag + '1\n', flag + '0\n')) == 1 for b in revision)), None)
        require(matching is not None, 'Unrecognized recut macro revision; refusing to edit')
        if enable and matching != regions[-1]:
            for before, after in zip(matching, regions[-1]):
                normalized = normalized.replace(before.replace(flag + '1\n', flag + '0\n'),
                                                after.replace(flag + '1\n', flag + '0\n'), 1)
        return normalized.replace(flag + '0\n', flag + ('1\n' if enable else '0\n'), 1).encode()
    if not enable:
        return original
    require(all(text.count(b) == 1 for b in regions[0]),
            'Unrecognized pre-recut macro regions; install the matching repository macros first')
    for before, after in zip(regions[0], regions[-1]):
        text = text.replace(before, after, 1)
    return text.encode()


def recut_status():
    info = api('/printer/info')
    config, _, target = locate(info)
    text = recut_macro_path(config).read_text()
    matches = re.findall(r'^variable_end_unload_retry: ([01])$', text, re.M)
    if not matches:
        print('Cut / Unload Retry: not installed')
        return
    require(len(matches) == 1, 'Duplicate recut options')
    recut_macro_for(text.encode(), False)
    runtime = query('gcode_macro PRINT_END')['gcode_macro PRINT_END'].get('end_unload_retry')
    active = query('configfile')['configfile']['config'].get(SECTION)
    compatible = (active is not None and target.is_file() and digest(target.read_bytes()) == SOURCE_HASH
                  and query(SECTION)[SECTION].get('compatible') is True)
    print('Cut / Unload Retry startup:', 'enabled' if matches[0] == '1' else 'disabled')
    print('Runtime setting:', runtime)
    print('Shared cutter extension compatible:', compatible)
    if active is not None:
        cutter = query(SECTION)[SECTION]
        print('Unified tool-change/end retry compatible:', cutter.get('retry_compatible', False))
        print('Last unload retry:', cutter.get('retry_last', 'not available'))
        print('Reason:', cutter.get('retry_reason', 'older extension'))


def recut_change(enable, script_dir, backup_root):
    info, active = preflight(allow_recovered_retry=True)
    config, extras, target = locate(info)
    macro = recut_macro_path(config)
    originals = {macro: macro.read_bytes(), config: config.read_bytes(),
                 target: target.read_bytes() if target.exists() else None}
    desired = {macro: recut_macro_for(originals[macro], enable)}
    if not enable and desired[macro] == originals[macro] and b'variable_end_unload_retry:' not in originals[macro]:
        print('Cut / Unload Retry: not installed')
        return
    if active is not None:
        runtime = query(SECTION)[SECTION]
        require(runtime.get('busy') is False and runtime.get('stroke_busy') is False
                and not runtime.get('retry_busy', False), 'Cutter busy')
    if enable:
        for name, expected in FIRMWARE_HASHES.items():
            path = extras / name
            require(path.is_file() and digest(path.read_bytes()) == expected, 'Unsupported firmware: ' + name)
        if active is None:
            # Install only the shared prerequisite, with both other options off.
            require(originals[target] is None or digest(originals[target]) in KNOWN_HASHES,
                    'Unknown cutter extra; refusing overwrite')
            desired[target] = read_source(script_dir)
            desired[config] = config_for(originals[config], None, True, repeat_blade=False)
        else:
            require(originals[target] is not None and digest(originals[target]) in KNOWN_HASHES
                    and runtime.get('compatible') is True,
                    'Shared cutter extra incompatible; refusing to overwrite')
            if digest(originals[target]) != SOURCE_HASH:
                desired[target] = read_source(script_dir)
            else:
                require(runtime.get('retry_compatible') is True,
                        'Unified unload retry is not compatible with this running firmware')
    expected = int(enable)
    already = query('gcode_macro PRINT_END')['gcode_macro PRINT_END'].get('end_unload_retry')
    if all(originals[path] == data for path, data in desired.items()) and already == expected:
        print('Cut / Unload Retry already configured and active:', bool(enable))
        return
    old_pid = unit_pid()
    latest, latest_active = preflight(allow_recovered_retry=True)
    require(locate(latest) == (config, extras, target) and latest_active == active
            and all((p.read_bytes() if p.exists() else None) == value for p, value in originals.items()),
            'Printer files changed during preflight')
    backup_base = Path(backup_root) / 'end-recut'
    backup_base.mkdir(parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix='change-', dir=str(backup_base)))
    metadata = {}
    for path in desired:
        if originals[path] is not None:
            shutil.copy2(str(path), str(backup / path.name))
            require((backup / path.name).read_bytes() == originals[path], 'Backup verification failed')
        metadata[path] = path.stat() if path.exists() else (extras/'box_extras.so').stat()
    print('Backup:', backup, flush=True)
    written = []
    try:
        for path, data in desired.items():
            if originals[path] != data:
                atomic_write(path, data, metadata[path])
                written.append(path)
            require(path.read_bytes() == data, 'Write verification failed')
    except BaseException:
        for path in reversed(written):
            if originals[path] is None:
                require(path.read_bytes() == desired[path], 'File changed; restore manually')
                path.unlink()
            else:
                atomic_write(path, originals[path], metadata[path])
        raise
    print('Restarting Klipper to apply persistent retry setting...', flush=True)
    subprocess.run(['systemctl', 'restart', 'klipper.service'], check=True)
    last_error = 'not ready'
    for _ in range(40):
        time.sleep(2)
        try:
            require(api('/printer/info').get('state') == 'ready', 'Klipper not ready')
            require(unit_pid() != old_pid, 'Klipper process did not restart')
            require(all(p.read_bytes() == d for p,d in desired.items()), 'Config changed during restart')
            settings = query('gcode_macro PRINT_END')['gcode_macro PRINT_END']
            require(settings.get('end_unload_retry') == expected, 'Recut setting not active')
            if enable:
                runtime = query(SECTION)[SECTION]
                require(runtime.get('compatible') is True and runtime.get('retry_compatible') is True,
                        'Unified unload retry compatibility failed: ' + str(runtime))
            print('PASS: Cut / Unload Retry ' + ('enabled persistently' if enable else 'disabled persistently'))
            return
        except Exception as error:
            last_error = str(error)
    raise RuntimeError('Restart/verification incomplete; do not print. Backup: %s; last status: %s' % (backup, last_error))


def main():
    action, script_dir, backup_root = sys.argv[1:]
    if action == 'status':
        status_report()
    elif action == 'recut-status':
        recut_status()
    elif action in ('recut-enable', 'recut-disable'):
        recut_change(action == 'recut-enable', script_dir, backup_root)
    else:
        require(action in ('install', 'uninstall'), 'Unknown action')
        change(action == 'install', script_dir, backup_root)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('Cutter controls: ' + str(error), file=sys.stderr)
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
        echo "2. Disable Double Cut / remove if unused"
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

recut_menu() {
    local choice
    while true; do
        clear
        echo "QiDi Plus4 - Cut / Unload Retry"
        echo "1. Install / enable tool-change and print-end retry"
        echo "2. Disable persistent retry"
        echo "3. View Cut / Unload Retry status"
        echo "4. Back"
        read -r -p "Selection [1-4]: " choice
        case "$choice" in
            1|2)
                echo "Only reviewed filament macros/shared cutter prerequisite are changed; Klipper restarts."
                if ask_yes_no "Printer idle, no queued jobs, all heaters off, filament path clear?" n; then
                    if [ "$choice" = "1" ]; then
                        cutter_action recut-enable || echo "Enable not verified. Retain output and backups."
                    else
                        cutter_action recut-disable || echo "Disable not verified. Retain output and backups."
                    fi
                else
                    echo "Cancelled."
                fi
                ;;
            3) cutter_action recut-status || echo "Status unavailable." ;;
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
        echo "5. Cut / Unload Retry"
        echo "6. Exit"
        echo

        read -r -p "Selection [1-6]: " choice

        case "$choice" in
            1) do_apply_menu ;;
            2) do_undo_menu ;;
            3) status_report ;;
            4) cutter_menu ;;
            5) recut_menu ;;
            6|q|Q) clear; exit 0 ;;
            *) echo "Invalid selection."; sleep 1 ;;
        esac
    done
}

main_menu
