# hamnet

Backyard weather station on a Raspberry Pi Zero 2 W. A Python collector reads a
rack of environmental sensors, logs everything to SQLite, exposes current
values as Prometheus metrics, and ships them to a central VictoriaMetrics /
Grafana stack on the LAN.

```
 sensors ──┐                               ┌── Grafana  (dashboards from
           │                               │    hamnet-dashboards repo)
 weather_station.py ──> weather.db ──> exporter.py ──> vmagent ──> VictoriaMetrics
 (GPIO/I2C, 5s loop)   (SQLite, WAL)   (:8000/metrics)  (scrape 5s, remote_write)
```

> **Status / forking note:** this is a live personal deployment. The current
> pull-based architecture (SQLite → exporter → vmagent scrape) is expected to
> evolve — see [Roadmap](#roadmap--known-issues). Structural changes will be
> made on a fork first; `main` here reflects what is running.

## Repository layout

| Path | What |
|---|---|
| `weather_station.py` | Collector. Reads all sensors every 5 s, writes one row per cycle to `weather.db`. Self-heals per-sensor (re-inits failed sensors each loop), logs sensor health flags into the DB. |
| `exporter.py` | Prometheus exporter. Reads the latest DB row every 5 s and serves it on `http://0.0.0.0:8000/metrics`. |
| `vmagent.yml` | vmagent scrape config (scrapes `localhost:8000` every 5 s). The remote_write URL is passed as a vmagent CLI flag in the systemd unit, not in this file. |
| `setup.sh` | ⚠️ **Out of date and currently broken** — see [Setup](#setup). Do not run it expecting a working install. |
| `dev-scripts/` | One-off bring-up/debug scripts per sensor, old exporter versions, DB diagnostics. Not part of the runtime. |

Dashboards live in a separate repo: **[rob-hamnett/hamnet-dashboards](https://github.com/rob-hamnett/hamnet-dashboards)**,
synced into Grafana by the monitoring stack (refreshed every ~5 min).

## Hardware

| Sensor | Interface | Address / pin | Measures |
|---|---|---|---|
| BME280 (Waveshare) | I2C (`i2c-1`) | `0x76`/`0x77` auto | Temp, pressure, humidity (enclosure) |
| SHT30 | I2C (`i2c-1`) | `0x44` | Temp, humidity (ambient reference) |
| ALS-MPM-2F | ADS1115 analog | A1, gain 1 | Absolute pressure (voltage out) |
| Wind vane | ADS1115 analog | A2, gain 1 | Direction, via calibrated voltage table |
| ADS1115 | I2C (`i2c-1`) | `0x48` (default) | 16-bit ADC for the two analog sensors |
| Anemometer | GPIO | GPIO 5 (rising edges) | Wind speed, 2.4 km/h per Hz |
| Tipping bucket | GPIO | GPIO 6 (falling edges) | Rain, 0.2794 mm per tip |
| SPS30 particulate | **isolated** I2C (`i2c-gpio` bus 4) | `0x69` | PM1/2.5/4/10, number concentrations, typical size |

GPIO edges are counted via the **pigpio daemon** (`pigpiod`), not in-process.

### Device tree requirements (`/boot/firmware/config.txt`)

```ini
dtparam=i2c_arm=on
dtoverlay=i2c-gpio,bus=4,i2c_gpio_sda=23,i2c_gpio_scl=24
```

The SPS30 sits on its own bit-banged bus (SDA 23 / SCL 24) so hangs on the
main sensor bus can't take it down, and vice versa. The collector recovers a
wedged bus after an `ETIMEDOUT` by running `i2cdetect` against it (needs
`i2c-tools`).

## Data flow

1. **Collector** (`weather_station.py`, `INTERVAL = 5`) writes one row per
   cycle into `weather.db` (`readings` table, 27 columns: timestamp, all
   readings, plus per-sensor `*_up` health flags). SQLite runs in WAL mode
   with a 20 s busy timeout so the exporter can read while the collector
   writes.
2. **Exporter** (`exporter.py`) selects the latest row, mirrors it into
   Prometheus gauges, and stamps every series with
   `{sensor, mfg, addr, location}` labels. Down/unreadable values are set to
   NaN (never removed from the metric family). Sensor health is exposed as
   `sensor_up{sensor="..."}`.
3. **vmagent** scrapes `:8000/metrics` every 5 s and fans out via
   `-remoteWrite.url` to VictoriaMetrics (`192.168.1.5:8428/api/v1/write`).
4. **Grafana + vmalert** read from VictoriaMetrics. Dashboards are bound to
   the datasource UID `P4169E866C3094E38`; a vmalert recording rule
   (`weather:rain_depth_percent`) exists downstream — check it before
   changing rain semantics.

### Metrics (selected)

| Metric | Type | Notes |
|---|---|---|
| `temp_c`, `humidity_percent`, `pressure_hpa` | Gauge | Labelled per sensor (bme280, sht30…) |
| `wind_kmh`, `wind_gust_kmh`, `wind_dir_deg` | Gauge | Gust == avg over interval |
| `voltage_v` | Gauge | ALS-MPM-2F raw output |
| `rain_tips_total` | Counter | Interval-based tips (see Known issues) |
| `pm_ug_m3{size=…}`, `nc_count{size=…}`, `particle_size_um` | Gauge | SPS30 |
| `sensor_up{sensor=…}` | Gauge | 1 = ok, from collector health flags |
| `exporter_up`, `exporter_scrapes_total`, `exporter_errors_total`, `exporter_db_read_seconds`, `exporter_last_scrape_seconds` | Gauge/Counter | Exporter self-health |

## Setup

> ⚠️ **`setup.sh` does not work as-is.** Known breakage:
> - The `vmagent.service` heredoc is missing its closing `EOF`, which swallows
>   the NTP, `daemon-reload` and `systemctl enable` steps — no services get
>   enabled.
> - Missing Python deps: `adafruit-circuitpython-blinka` (provides `board` /
>   `busio`), `adafruit-circuitpython-ads1x15`, `i2c-tools` (bus recovery).
> - Never touches `/boot/firmware/config.txt` (the `i2c-gpio` overlay and
>   `i2c_arm` are mandatory — see above).
> - Hardcodes the `arm64` vmagent build (fails on a 32-bit OS image), hardcodes
>   the remote_write IP, assumes the repo is already at `/home/pi/hamnet`, and
>   uses `wget` without installing it.
>
> A rewrite is planned; until then, follow the manual steps below.

**Manual install on a fresh Raspberry Pi OS Lite:**

```bash
# 1. OS config: enable i2c + the SPS30 bit-bang bus, then reboot
sudo raspi-config nonint do_i2c 0
echo 'dtoverlay=i2c-gpio,bus=4,i2c_gpio_sda=23,i2c_gpio_scl=24' | sudo tee -a /boot/firmware/config.txt
sudo reboot

# 2. Packages + pigpio daemon
sudo apt update && sudo apt install -y git python3-venv i2c-tools pigpio
sudo systemctl enable --now pigpiod

# 3. App + venv
git clone https://github.com/rob-hamnett/hamnet ~/hamnet && cd ~/hamnet
python3 -m venv .venv
.venv/bin/pip install prometheus_client pigpio smbus2 \
    sensirion-i2c-sps30 adafruit-circuitpython-blinka \
    adafruit-circuitpython-ads1x15

# 4. vmagent — match the build to `uname -m` (aarch64 → arm64, armv7l → armv7)
ARCH=$(uname -m); [ "$ARCH" = aarch64 ] && VMA=arm64 || VMA=armv7
curl -sL "https://github.com/VictoriaMetrics/VictoriaMetrics/releases/latest/download/vmutils-linux-$VMA.tar.gz" | sudo tar xz -C /usr/local/bin vmagent-prod
sudo ln -sf /usr/local/bin/vmagent-prod /usr/local/bin/vmagent

# 5. systemd units for weather_station.py, exporter.py and vmagent
#    (vmagent: -promscrape.config=$HOME/hamnet/vmagent.yml
#             -remoteWrite.url=http://<VM_HOST>:8428/api/v1/write)
```

NTP matters: rows are timestamped with wall-clock strings, and the collector's
wind/rain windows assume a sane clock (`sudo timedatectl set-ntp true`).

## Roadmap / known issues

Tracked items from the December 2026 review (fixes land per-commit):

- **Collector wind bias:** anemometer speed divides by the constant `INTERVAL`
  but the real loop time stretches (SPS30 polling can take up to 3 s), so wind
  is overreported exactly when the station is struggling. Use real elapsed time.
- **Rain accounting:** `rain_tips_total` is rebuilt from per-interval deltas
  with a wall-clock debounce in the exporter — it can double-count or drop.
  Plan: collector keeps a cumulative `rain_mm` total, exporter mirrors it as
  `rain_mm_total`; dashboards already fall back to that.
- **Exporter cascade:** a failure in the SPS30 block aborts the rest of the
  update (health flags + rain never refresh while SPS30 is down). Needs
  per-sensor guards.
- **Schema:** add UTC epoch `ts_ms` and cumulative `rain_mm_cum` via
  `ALTER TABLE` (never recreate the DB); use an explicit column list on INSERT
  instead of 27 positional placeholders.
- **Collector liveness alerting:** export `collector_last_sample_timestamp_seconds`
  so Grafana/vmalert can catch a silent collector.
- **setup.sh rewrite** (or replace with documented systemd units).
- **Parked architecture change:** collector pushes samples straight to
  vmagent/VM `/api/v1/import/prometheus`, SQLite demoted to LAN archive +
  replay buffer, exporter retired. This is why structural changes will happen
  on a fork first.

## License

No license specified yet — all rights reserved by the author.
