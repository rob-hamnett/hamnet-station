#!/usr/bin/env bash
# =============================================================
# hamnet weather station — one-shot setup
# Target: Raspberry Pi Zero 2 W, Raspberry Pi OS Lite (Bookworm+)
#
# Run as the deploy user, NOT with sudo:   ./setup.sh
# The script calls sudo itself where needed. It is idempotent:
# safe to re-run any number of times to repair an install.
#
# Config: edit the block below, or export env vars first, e.g.
#   VM_HOST=192.168.1.50 ./setup.sh
# =============================================================
set -euo pipefail

APPDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$APPDIR/.venv"
RUN_USER="$(whoami)"

VM_HOST="${VM_HOST:-192.168.1.5}"   # VictoriaMetrics server
VM_PORT="${VM_PORT:-8428}"

CONFIG_TXT="/boot/firmware/config.txt"
I2C_OVERLAY="dtparam=i2c_arm=on"
SPS30_OVERLAY="dtoverlay=i2c-gpio,bus=4,i2c_gpio_sda=23,i2c_gpio_scl=24"

step() { echo "=== $* ==="; }

# -------------------------------------------------------------
# 1. Device tree overlays (must exist before sensors work)
# -------------------------------------------------------------
step "Checking $CONFIG_TXT"
NEED_REBOOT=0
ensure_overlay() {
    if grep -qxF "$1" "$CONFIG_TXT"; then
        echo "  ok: $1"
    else
        echo "  adding: $1"
        echo "$1" | sudo tee -a "$CONFIG_TXT" >/dev/null
        NEED_REBOOT=1
    fi
}
ensure_overlay "$I2C_OVERLAY"
ensure_overlay "$SPS30_OVERLAY"

if [ "$NEED_REBOOT" -eq 1 ]; then
    echo
    echo "Device tree changed. REBOOT NOW, then run ./setup.sh again:"
    echo "    sudo reboot"
    exit 0
fi

# -------------------------------------------------------------
# 2. System packages + pigpio daemon
# -------------------------------------------------------------
step "Installing system packages"
sudo apt-get update
sudo apt-get install -y git curl python3 python3-venv python3-pip \
    i2c-tools pigpio

sudo systemctl enable --now pigpiod

# -------------------------------------------------------------
# 3. Python venv + libraries
# -------------------------------------------------------------
step "Creating venv in $VENV"
[ -d "$VENV" ] || python3 -m venv "$VENV"
"$VENV/bin/pip" install --upgrade pip

step "Installing python libraries"
# blinka provides board/busio; i2c-tools (above) is used by the
# collector's ETIMEDOUT bus-recovery routine.
"$VENV/bin/pip" install \
    smbus2 \
    spidev \
    prometheus_client \
    pigpio \
    sensirion-i2c-sps30 \
    adafruit-circuitpython-blinka \
    adafruit-circuitpython-ads1x15

# -------------------------------------------------------------
# 4. vmagent (pick the build matching the OS, not the board)
# -------------------------------------------------------------
if command -v /usr/local/bin/vmagent >/dev/null 2>&1; then
    step "vmagent already installed: $(/usr/local/bin/vmagent --version | head -1)"
else
    step "Installing vmagent"
    case "$(uname -m)" in
        aarch64) VM_ARCH=arm64 ;;
        armv7l)  VM_ARCH=armv7 ;;
        armv6l)  VM_ARCH=arm   ;;
        *) echo "unsupported arch: $(uname -m)" >&2; exit 1 ;;
    esac
    curl -fsSL "https://github.com/VictoriaMetrics/VictoriaMetrics/releases/latest/download/vmutils-linux-$VM_ARCH.tar.gz" \
        | sudo tar xz -C /usr/local/bin vmagent-prod
    sudo ln -sf /usr/local/bin/vmagent-prod /usr/local/bin/vmagent
fi

# -------------------------------------------------------------
# 5. systemd units
# -------------------------------------------------------------
step "Writing systemd units"

sudo tee /etc/systemd/system/weather_station.service >/dev/null <<EOF
[Unit]
Description=Hamnet weather station collector
After=network-online.target pigpiod.service
Wants=network-online.target

[Service]
User=$RUN_USER
WorkingDirectory=$APPDIR
ExecStart=$VENV/bin/python $APPDIR/weather_station.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo tee /etc/systemd/system/weather_exporter.service >/dev/null <<EOF
[Unit]
Description=Hamnet weather Prometheus exporter
After=weather_station.service

[Service]
User=$RUN_USER
WorkingDirectory=$APPDIR
ExecStart=$VENV/bin/python $APPDIR/exporter.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo tee /etc/systemd/system/vmagent.service >/dev/null <<EOF
[Unit]
Description=VictoriaMetrics agent (hamnet)
After=network-online.target weather_exporter.service
Wants=network-online.target

[Service]
User=$RUN_USER
WorkingDirectory=$APPDIR
ExecStart=/usr/local/bin/vmagent \\
  -promscrape.config=$APPDIR/vmagent.yml \\
  -remoteWrite.url=http://$VM_HOST:$VM_PORT/api/v1/write \\
  -remoteWrite.showErrors
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

# -------------------------------------------------------------
# 6. Enable everything
# -------------------------------------------------------------
step "Enabling services + NTP"
sudo timedatectl set-ntp true
sudo systemctl daemon-reload
sudo systemctl enable --now weather_station weather_exporter vmagent

step "Done"
echo "Check with:"
echo "    systemctl status weather_station weather_exporter vmagent"
echo "    curl -s localhost:8000/metrics | head"
