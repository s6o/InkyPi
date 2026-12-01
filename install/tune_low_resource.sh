#!/bin/bash

# =============================================================================
# Script Name: tune_low_resource.sh
# Description: Optional OS tuning for running InkyPi on low-resource boards
#              such as the Raspberry Pi Zero W (single core, 512MB RAM).
#
#              Every change is idempotent and printed as it is applied. Run it
#              again at any time; reboot afterwards for config.txt changes.
#
# Usage: sudo bash install/tune_low_resource.sh [--keep-desktop] [--keep-bluetooth]
#
#   --keep-desktop    Do not switch the boot target to console (multi-user).
#   --keep-bluetooth  Do not disable Bluetooth.
#
# What it does:
#   * Boots to console instead of the desktop (frees ~100MB RAM and CPU).
#   * Disables Wi-Fi power saving (main cause of a sluggish web UI).
#   * Headless display/GPU settings in config.txt: gpu_mem=16, no KMS driver,
#     no camera/display auto-detect, audio off, Bluetooth off.
#   * Disables services and timers InkyPi does not need (bluetooth, cups,
#     udisks2, NFS client helpers, man-db/apt-daily timers, ...).
#   * Enables the memory cgroup (cmdline.txt) so inkypi.service's
#     MemoryHigh/MemoryMax limits take effect.
#   * Sets the CPU governor to "performance" so renders run at full clock.
#   * Keeps the systemd journal on the SD card, so the logs from before an
#     unexpected reboot can still be read (`journalctl -b -1`), and caps its
#     size to limit SD card writes.
#   * Lengthens the systemd hardware watchdog from 1 to 5 minutes. On a single
#     core board the back-to-back daemon-reloads NetworkManager triggers at
#     boot can stall systemd for over a minute, and the 1 minute watchdog then
#     resets the board mid-boot, sometimes several times in a row.
#
# To undo: re-enable the services with `systemctl enable --now <name>`,
# restore /boot/firmware/config.txt and cmdline.txt from their .inkypi.bak, remove
# /etc/NetworkManager/conf.d/99-inkypi-wifi-powersave.conf,
# /etc/systemd/journald.conf.d/99-inkypi.conf,
# /etc/systemd/system.conf.d/99-inkypi-watchdog.conf, /etc/cloud/cloud-init.disabled
# and the inkypi-cpu-governor
# service, and run `systemctl set-default graphical.target`.
# =============================================================================

set -u

KEEP_DESKTOP=false
KEEP_BLUETOOTH=false
for arg in "$@"; do
  case $arg in
    --keep-desktop) KEEP_DESKTOP=true ;;
    --keep-bluetooth) KEEP_BLUETOOTH=true ;;
    *) echo "Unknown option: $arg" >&2; exit 1 ;;
  esac
done

if [ "$EUID" -ne 0 ]; then
  echo "ERROR: Please run with sudo." >&2
  exit 1
fi

CONFIG_TXT=/boot/firmware/config.txt
[ -f "$CONFIG_TXT" ] || CONFIG_TXT=/boot/config.txt

step() { echo -e "\e[1m==> $1\e[0m"; }

# Set key=value in the [all] section of config.txt (appended at the end, which
# is always [all] on Raspberry Pi OS), replacing any existing uncommented value.
set_config_txt() {
  local key=$1 value=$2
  if grep -qE "^[[:space:]]*${key}=" "$CONFIG_TXT"; then
    sed -i -E "s|^[[:space:]]*${key}=.*|${key}=${value}|" "$CONFIG_TXT"
  else
    echo "${key}=${value}" >> "$CONFIG_TXT"
  fi
  echo "    ${key}=${value}"
}

# Comment out a line (exact match) in config.txt if present.
comment_config_txt() {
  local line=$1
  if grep -qxF "$line" "$CONFIG_TXT"; then
    sed -i "s|^${line}\$|#${line}  # disabled by InkyPi tune_low_resource.sh|" "$CONFIG_TXT"
    echo "    commented out: $line"
  fi
}

ensure_config_line() {
  local line=$1
  grep -qxF "$line" "$CONFIG_TXT" || echo "$line" >> "$CONFIG_TXT"
  echo "    $line"
}

disable_unit() {
  local unit=$1
  if systemctl list-unit-files "$unit" --no-legend 2>/dev/null | grep -q .; then
    systemctl disable --now "$unit" >/dev/null 2>&1 && echo "    disabled $unit"
  fi
}

# -----------------------------------------------------------------------------
if [ "$KEEP_DESKTOP" = false ]; then
  step "Boot to console instead of the desktop"
  systemctl set-default multi-user.target >/dev/null
  echo "    default target: $(systemctl get-default) (takes effect after reboot)"
fi

# -----------------------------------------------------------------------------
step "Disable Wi-Fi power saving"
if [ -d /etc/NetworkManager/conf.d ]; then
  cat > /etc/NetworkManager/conf.d/99-inkypi-wifi-powersave.conf <<EOF
# Written by InkyPi tune_low_resource.sh - Wi-Fi power saving makes the web UI
# very slow to respond on a Pi Zero W. 2 = disable.
[connection]
wifi.powersave = 2
EOF
  echo "    NetworkManager wifi.powersave = 2"
fi
if command -v iw >/dev/null; then
  iw dev wlan0 set power_save off 2>/dev/null && echo "    wlan0 power_save off (now)"
fi

# -----------------------------------------------------------------------------
step "Headless GPU/display settings in $CONFIG_TXT"
[ -f "$CONFIG_TXT.inkypi.bak" ] || cp "$CONFIG_TXT" "$CONFIG_TXT.inkypi.bak"
echo "    backup: $CONFIG_TXT.inkypi.bak"
comment_config_txt "dtoverlay=vc4-kms-v3d"
comment_config_txt "dtparam=audio=on"
set_config_txt camera_auto_detect 0
set_config_txt display_auto_detect 0
set_config_txt gpu_mem 16
if [ "$KEEP_BLUETOOTH" = false ]; then
  ensure_config_line "dtoverlay=disable-bt"
fi

# -----------------------------------------------------------------------------
# Raspberry Pi kernels boot with cgroup_disable=memory, which silently turns
# off MemoryHigh/MemoryMax in inkypi.service. Without them a runaway render can
# starve the whole OS (SSH, WiFi) until the watchdog resets the board; with
# them only InkyPi is reclaimed or restarted.
CMDLINE_TXT=$(dirname "$CONFIG_TXT")/cmdline.txt
if [ -f "$CMDLINE_TXT" ]; then
  step "Enable the memory cgroup in $CMDLINE_TXT"
  if grep -qw "cgroup_enable=memory" "$CMDLINE_TXT"; then
    echo "    already enabled"
  else
    [ -f "$CMDLINE_TXT.inkypi.bak" ] || cp "$CMDLINE_TXT" "$CMDLINE_TXT.inkypi.bak"
    sed -i '1 s/$/ cgroup_enable=memory/' "$CMDLINE_TXT"
    echo "    added cgroup_enable=memory (backup: $CMDLINE_TXT.inkypi.bak)"
  fi
fi

# -----------------------------------------------------------------------------
step "Disable services and timers not needed by InkyPi"
UNITS=(
  cups.service cups-browsed.service cups.socket cups.path
  udisks2.service
  rpcbind.service rpcbind.socket nfs-blkmap.service nfs-client.target
  ModemManager.service
  triggerhappy.service triggerhappy.socket
  man-db.timer
  apt-daily.timer apt-daily-upgrade.timer
  dpkg-db-backup.timer
)
if [ "$KEEP_BLUETOOTH" = false ]; then
  UNITS+=(bluetooth.service hciuart.service)
fi
for unit in "${UNITS[@]}"; do
  disable_unit "$unit"
done
echo "    note: automatic apt updates are now off; run 'sudo apt update && sudo apt upgrade' manually."

# -----------------------------------------------------------------------------
# Raspberry Pi OS (Trixie) uses cloud-init only to apply the Raspberry Pi Imager
# first-boot settings, yet it runs on every boot (~40s on a Pi Zero). Once the
# first boot has completed it can be disabled.
if [ -d /etc/cloud ] && [ -f /var/lib/cloud/instance/boot-finished ]; then
  step "Disable cloud-init (first boot already completed)"
  touch /etc/cloud/cloud-init.disabled
  echo "    created /etc/cloud/cloud-init.disabled (delete it to re-enable)"
fi

# -----------------------------------------------------------------------------
step "CPU governor: performance"
cat > /etc/systemd/system/inkypi-cpu-governor.service <<EOF
[Unit]
Description=Set CPU governor to performance for InkyPi

[Service]
Type=oneshot
ExecStart=/bin/sh -c 'for g in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do echo performance > "\$g"; done'

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now inkypi-cpu-governor.service >/dev/null 2>&1
echo "    governor: $(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>/dev/null)"

# -----------------------------------------------------------------------------
step "Hardware watchdog timeout"
# Raspberry Pi OS sets RuntimeWatchdogSec=1m (40-rpi-enable-watchdog.conf). A real
# hang still resets the board, just after 5 minutes instead of 1.
mkdir -p /etc/systemd/system.conf.d
cat > /etc/systemd/system.conf.d/99-inkypi-watchdog.conf <<EOF
# Written by InkyPi tune_low_resource.sh - tolerate slow boot-time reloads.
[Manager]
RuntimeWatchdogSec=5min
RebootWatchdogSec=10min
EOF
systemctl daemon-reexec
echo "    RuntimeWatchdogSec=$(systemctl show -p RuntimeWatchdogUSec --value)"

# -----------------------------------------------------------------------------
step "Persistent, size-capped journal"
# Raspberry Pi OS keeps the journal in RAM only, so the logs that would explain
# a crash or watchdog reset are lost on reboot. Keep it on disk, capped at 32M.
mkdir -p /etc/systemd/journald.conf.d /var/log/journal
cat > /etc/systemd/journald.conf.d/99-inkypi.conf <<EOF
# Written by InkyPi tune_low_resource.sh - persistent journal, few SD card writes.
[Journal]
Storage=persistent
SystemMaxUse=32M
RuntimeMaxUse=16M
EOF
systemd-tmpfiles --create --prefix /var/log/journal >/dev/null 2>&1 || true
systemctl restart systemd-journald
journalctl --flush >/dev/null 2>&1 || true
echo "    Storage=persistent SystemMaxUse=32M RuntimeMaxUse=16M"

echo
echo "Done. Reboot to apply the config.txt and boot target changes: sudo reboot"
