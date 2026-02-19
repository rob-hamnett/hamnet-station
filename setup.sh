#!/usr/bin/env bash
set -e

APPDIR=/home/pi/hamnet
VENV=$APPDIR/.venv

echo "=== Installing system packages ==="
sudo apt update
sudo apt install -y python3 python3-venv python3-pip curl wget sqlite3

echo "=== Creating venv ==="
python3 -m venv $VENV
$VENV/bin/pip install --upgrade pip

echo "=== Installing python libs ==="
$VENV/bin/pip install \
    smbus2 \
    spidev \
    prometheus_client \
    adafruit-circuitpython-bme280 \
    sps30

echo "=== Installing vmagent ==="
cd /tmp
wget https://github.com/VictoriaMetrics/VictoriaMetrics/releases/latest/download/vmutils-linux-arm64.tar.gz
tar xzf vmutils-linux-arm64.tar.gz
sudo mv vmagent-prod /usr/local/bin/vmagent
sudo chmod +x /usr/local/bin/vmagent

echo "=== Creating systemd services ==="

sudo tee /etc/systemd/system/weather_station.service >/dev/null <<EOF
[Unit]
Description=Weather Station Logger
After=network.target pigpiod.service

[Service]
User=pi
WorkingDirectory=$APPDIR
ExecStart=$VENV/bin/python weather_station.py
Restart=always

[Install]
WantedBy=multi-user.target
EOF


sudo tee /etc/systemd/system/weather_exporter.service >/dev/null <<EOF
[Unit]
Description=Weather Exporter
After=weather_station.service

[Service]
User=pi
WorkingDirectory=$APPDIR
ExecStart=$VENV/bin/python exporter.py
Restart=always

[Install]
WantedBy=multi-user.target
EOF


sudo tee /etc/systemd/system/vmagent.service >/dev/null <<EOF
[Unit]
Description=vmagent
After=network.target

[Service]
User=pi
ExecStart=/usr/local/bin/vmagent -promscrape.config=$APPDIR/vmagent.yml
Restart=always

[Install]
WantedBy=multi-user.target
EOF


echo "=== Enable services ==="
sudo systemctl daemon-reload
sudo systemctl enable weather_station weather_exporter vmagent

echo "=== Done. Reboot recommended ==="