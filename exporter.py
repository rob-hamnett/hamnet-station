#!/usr/bin/env python3
import time
import traceback
import sqlite3
import os
import warnings
from datetime import datetime

# Prometheus
from prometheus_client import start_http_server, Gauge, Counter

# -----------------------------
# Configuration (adjust to your paths & hardware)
# -----------------------------
DB_FILE = "/var/data/weather.db-wal"  # SQLite DB path
PORT = 9090
POLL_INTERVAL = 5.0  # seconds between DB polling
STALE_THRESHOLD = 60  # seconds before a sensor is marked stale

# -----------------------------
# Metrics (exported)
# -----------------------------
# Per-sensor up status
sensor_up = Gauge('weather_sensor_up', 'Whether the sensor reported valid data in last scrape',
                  ['sensor', 'type'])

# Sensor readings (e.g., temp_c, humidity, pressure, wind_speed, pm2_5, etc.)
# We'll define them generically per sensor/type (e.g., bme280_temp_c, sps30_pm2_5)
readings = {}

# Rain accumulator (Gauge with no labels — cumulative)
rain_total = Gauge('weather_rain_accumulated_mm', 'Total rain since last reset (mm)')

# Exporter health
exporter_scrapes = Counter('weather_exporter_scrapes_total', 'Total number of scrape iterations')
exporter_errors = Counter('weather_exporter_errors_total', 'Total number of scrape errors')
exporter_up = Gauge('weather_exporter_up', 'Whether exporter is running')
exporter_last_scrape = Gauge('weather_exporter_last_scrape_duration_seconds', 'Duration of last scrape')

# -----------------------------
# Sensor label templates (for metric labels)
# -----------------------------
SENSOR_LABELS = {
    "bme280":      ("bme280",),
    "sht30":       ("sht30",),
    "alsmpm2f":    ("alsmpm2f",),
    "anemometer":  ("anemometer",),
    "windvane":    ("windvane",),
    "sps30":       ("sps30",),
    "tippingbucket": ("tippingbucket",),
}

# Map DB columns → sensor names
DB_COLUMN_MAP = {
    'ts': 'ts',
    'temp_c': ('bme280', 'temp_c'),
    'humidity': ('bme280', 'humidity'),
    'pressure': ('bme280', 'pressure'),
    'bme_up': 'bme_up',

    'temp_c_sht': ('sht30', 'temp_c'),
    'humidity_sht': ('sht30', 'humidity'),
    'sht_up': 'sht_up',

    'voltage_als': ('alsmpm2f', 'voltage'),
    'als_up': 'als_up',

    'wind_speed': ('anemometer', 'wind_speed'),
    'wind_gust': ('anemometer', 'wind_gust'),
    'wind_up': 'wind_up',

    'wind_dir': ('windvane', 'wind_dir'),
    'wind_vane_up': 'windvane_up',  # optional; may share wind_up

    'pm1': ('sps30', 'pm1_0'),
    'pm2_5': ('sps30', 'pm2_5'),
    'pm4': ('sps30', 'pm4_0'),
    'pm10': ('sps30', 'pm10'),
    'nc0_5': ('sps30', 'nc0_5'),
    'nc1': ('sps30', 'nc1_0'),
    'nc2_5': ('sps30', 'nc2_5'),
    'nc4': ('sps30', 'nc4_0'),
    'nc10': ('sps30', 'nc10'),
    'particle_size': ('sps30', 'particle_size'),
    'sps_up': 'sps_up',

    'rain_mm': 'rain_mm',
    'rain_up': 'rain_up',
}

# -----------------------------
# Helper functions
# -----------------------------
def safe_set(gauge, labels, value):
    if value is not None:
        try:
            gauge.labels(*labels).set(float(value))
        except (TypeError, ValueError):
            # Silently skip bad values (e.g., None, invalid float)
            pass

def read_latest(conn):
    """
    Fetch the *latest* row (by ts DESC) from the sensor table.
    Returns a tuple matching your expected order:
    (ts, temp_c, humidity, pressure, bme_up,
     temp_c_sht, humidity_sht, sht_up,
     voltage_als, als_up,
     wind_speed, wind_gust, wind_up,
     wind_dir, wind_vane_up,  # (or wind_up for both)
     pm1, pm2_5, pm4, pm10,
     nc0_5, nc1, nc2_5, nc4, nc10,
     particle_size, sps_up,
     rain_mm, rain_up)
    """
    cur = conn.cursor()
    try:
        cur.execute('''
            SELECT ts,
                   temp_c, humidity, pressure, bme_up,
                   temp_c_sht, humidity_sht, sht_up,
                   voltage_als, als_up,
                   wind_speed, wind_gust, wind_up,
                   wind_dir, wind_vane_up,
                   pm1, pm2_5, pm4, pm10,
                   nc0_5, nc1, nc2_5, nc4, nc10,
                   particle_size, sps_up,
                   rain_mm, rain_up
            FROM sensor_data
            ORDER BY ts DESC
            LIMIT 1
        ''')
        row = cur.fetchone()
        return row
    except Exception as e:
        # Log and raise (will be caught in main loop)
        raise RuntimeError(f"Failed to read latest row from DB: {e}")

# -----------------------------
# Main
# -----------------------------
def main():
    start_http_server(PORT)
    print(f"Exporter running at http://0.0.0.0:{PORT}/metrics")

    # 🔧 SQLite WAL mode + robustness tuning
    conn = sqlite3.connect(
        DB_FILE,
        timeout=20,            # seconds — failsafe
        isolation_level=None,  # autocommit (required for PRAGMAs in most drivers)
        check_same_thread=False
    )

    cur = conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL;")
    cur.execute("PRAGMA synchronous=NORMAL;")
    cur.execute("PRAGMA busy_timeout=20000;")
    # Optional: increase cache size if RAM permits (~64MB on Pi Zero)
    # cur.execute("PRAGMA cache_size=-64000;")
    conn.commit()  # apply PRAGMAs

    last_ts = {k: 0.0 for k in SENSOR_LABELS}
    rain_accum = 0.0

    # Pre-create gauge references for sensor types (to avoid repeated label construction)
    # You could also build these dynamically — keeping it explicit for clarity.
    temp_c    = Gauge('weather_temp_c', 'Temperature (°C)', ['sensor', 'type'])
    humidity  = Gauge('weather_humidity_pct', 'Relative humidity (%)', ['sensor', 'type'])
    pressure  = Gauge('weather_pressure_hpa', 'Pressure (hPa)', ['sensor', 'type'])
    voltage   = Gauge('weather_voltage_v', 'Voltage (V)', ['sensor', 'type'])
    wind_speed = Gauge('weather_wind_speed_ms', 'Wind speed (m/s)', ['sensor', 'type'])
    wind_gust  = Gauge('weather_wind_gust_ms', 'Wind gust (m/s)', ['sensor', 'type'])
    wind_dir   = Gauge('weather_wind_dir_deg', 'Wind direction (°)', ['sensor', 'type'])
    pm         = Gauge('weather_pm_ug_m3', 'Particulate matter (µg/m³)', ['sensor', 'type', 'size'])
    nc         = Gauge('weather_nc_per_dl', 'Particle count (/dL)', ['sensor', 'type', 'size'])
    particle_size = Gauge('weather_particle_size_um', 'Typical particle size (µm)', ['sensor', 'type'])

    while True:
        loop_start = time.time()
        exporter_scrapes.inc()
        try:
            row = read_latest(conn)
            if row is None:
                time.sleep(0.5)
                continue

            (ts,
             temp_c_val, humidity_val, pressure_val, bme_up,
             sht_t, sht_h, sht_up,
             als_v, als_up,
             wind_speed_val, gust_val, wind_up_val,
             wind_dir_val, wind_vane_up,  # ⚠️ note: you may use wind_up_val for both
             pm1, pm2_5, pm4, pm10,
             nc0_5, nc1, nc2_5, nc4, nc10,
             typ_size,
             sps_up,
             rain_mm, rain_up) = row

            # Convert timestamp
            try:
                ts_epoch = datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
            except Exception:
                ts_epoch = time.time()

            # Sensor status (up/down)
            # If up==1 means OK, else up==0 or None → stale
            bme_ok = bme_up == 1
            sht_ok = sht_up == 1
            als_ok = als_up == 1
            wind_ok = wind_up_val == 1 or wind_vane_up == 1  # any ok?
            sps_ok = sps_up == 1
            rain_ok = rain_up == 1

            # -----------------------------
            # Update sensor up status metrics
            # -----------------------------
            sensor_up.labels("bme280", "temp_c").set(bme_ok)
            sensor_up.labels("bme280", "humidity").set(bme_ok)
            sensor_up.labels("bme280", "pressure").set(bme_ok)

            sensor_up.labels("sht30", "temp_c").set(sht_ok)
            sensor_up.labels("sht30", "humidity").set(sht_ok)

            sensor_up.labels("alsmpm2f", "voltage").set(als_ok)

            sensor_up.labels("anemometer", "wind_speed").set(wind_ok)
            sensor_up.labels("anemometer", "wind_gust").set(wind_ok)
            sensor_up.labels("windvane", "wind_dir").set(wind_ok)

            sensor_up.labels("sps30", "pm1_0").set(sps_ok)
            sensor_up.labels("sps30", "pm2_5").set(sps_ok)
            sensor_up.labels("sps30", "pm4_0").set(sps_ok)
            sensor_up.labels("sps30", "pm10").set(sps_ok)
            sensor_up.labels("sps30", "nc0_5").set(sps_ok)
            sensor_up.labels("sps30", "nc1_0").set(sps_ok)
            sensor_up.labels("sps30", "nc2_5").set(sps_ok)
            sensor_up.labels("sps30", "nc4_0").set(sps_ok)
            sensor_up.labels("sps30", "nc10").set(sps_ok)
            sensor_up.labels("sps30", "particle_size").set(sps_ok)

            sensor_up.labels("tippingbucket", "rain_mm").set(rain_ok)

            # -----------------------------
            # Sensor readings (Gauges)
            # -----------------------------
            # BME280
            if bme_ok:
                safe_set(temp_c,    ("bme280","temp_c"),    temp_c_val)
                safe_set(humidity,  ("bme280","humidity"),  humidity_val)
                safe_set(pressure,  ("bme280","pressure"),  pressure_val)
            else:
                # Clear stale sensors
                temp_c.labels("bme280","temp_c").set(float('nan'))
                humidity.labels("bme280","humidity").set(float('nan'))
                pressure.labels("bme280","pressure").set(float('nan'))

            # SHT30
            if sht_ok:
                safe_set(temp_c,    ("sht30","temp_c"),    sht_t)
                safe_set(humidity,  ("sht30","humidity"),  sht_h)
            else:
                temp_c.labels("sht30","temp_c").set(float('nan'))
                humidity.labels("sht30","humidity").set(float('nan'))

            # ALSMPM2F
            if als_ok:
                safe_set(voltage,   ("alsmpm2f","voltage"), als_v)
            else:
                voltage.labels("alsmpm2f","voltage").set(float('nan'))

            # Wind
            if wind_ok:
                safe_set(wind_speed, ("anemometer","wind_speed"), wind_speed_val)
                safe_set(wind_gust,  ("anemometer","wind_gust"),  gust_val)
                safe_set(wind_dir,   ("windvane","wind_dir"),     wind_dir_val)
            else:
                wind_speed.labels("anemometer","wind_speed").set(float('nan'))
                wind_gust.labels("anemometer","wind_gust").set(float('nan'))
                wind_dir.labels("windvane","wind_dir").set(float('nan'))

            # SPS30
            if sps_ok:
                safe_set(pm, ("sps30","pm","1.0"), pm1)
                safe_set(pm, ("sps30","pm","2.5"), pm2_5)
                safe_set(pm, ("sps30","pm","4.0"), pm4)
                safe_set(pm, ("sps30","pm","10"),  pm10)
                safe_set(nc, ("sps30","nc","0.5"), nc0_5)
                safe_set(nc, ("sps30","nc","1.0"), nc1)
                safe_set(nc, ("sps30","nc","2.5"), nc2_5)
                safe_set(nc, ("sps30","nc","4.0"), nc4)
                safe_set(nc, ("sps30","nc","10"),  nc10)
                safe_set(particle_size, ("sps30","particle_size"), typ_size)
            else:
                for size in ["1.0","2.5","4.0","10"]:
                    pm.labels("sps30","pm",size).set(float('nan'))
                for size in ["0.5","1.0","2.5","4.0","10"]:
                    nc.labels("sps30","nc",size).set(float('nan'))
                particle_size.labels("sps30","particle_size").set(float('nan'))

            # Rain: only update if not stale, otherwise preserve old value (Gauge is cumulative)
            if rain_ok and rain_mm is not None:
                # If rain_mm increased vs last read, update cumulative sum
                try:
                    curr = float(rain_mm)
                except (TypeError, ValueError):
                    curr = 0.0
                if curr > rain_accum:
                    rain_accum = curr
                    rain_total.set(rain_accum)
            elif not rain_ok:
                # Mark stale (optional — rain_total stays at last known)
                pass

            # Exporter health
            exporter_up.set(1)
            exporter_last_scrape.set(time.time() - loop_start)

        except Exception as e:
            exporter_errors.inc()
            exporter_up.set(0)
            print(f"❌ Error in scrape loop: {e}")
            traceback.print_exc()

        # Sleep for desired interval (minus elapsed time)
        elapsed = time.time() - loop_start
        sleep_for = max(0.0, POLL_INTERVAL - elapsed)
        time.sleep(sleep_for)

if __name__ == "__main__":
    main()
