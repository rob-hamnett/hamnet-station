#!/usr/bin/env python3
from prometheus_client import start_http_server, Gauge, Counter
import sqlite3
import time
import traceback
import math

DB_FILE      = "weather.db"
PORT         = 8000
POLL_INTERVAL = 5

LABELS = ["sensor", "mfg", "addr", "location"]

# =========================================================
# Sensor metrics (UNCHANGED)
# =========================================================
temp_c        = Gauge("temp_c", "Temperature Celsius", LABELS)
humidity      = Gauge("humidity_percent", "Relative humidity %", LABELS)
pressure      = Gauge("pressure_hpa", "Pressure hPa", LABELS)
voltage       = Gauge("voltage_v", "Analog voltage", LABELS)

wind_speed    = Gauge("wind_kmh", "Wind speed km/h", LABELS)
wind_gust     = Gauge("wind_gust_kmh", "Wind gust km/h", LABELS)
wind_dir      = Gauge("wind_dir_deg", "Wind direction degrees", LABELS)

rain_tip      = Counter("rain_tips_total", "Rain gauge tips", LABELS)

pm            = Gauge("pm_ug_m3", "Mass concentration µg/m³", LABELS + ["size"])
nc            = Gauge("nc_count", "Number concentration", LABELS + ["size"])
particle_size = Gauge("particle_size_um", "Typical particle size µm", LABELS)

sensor_up     = Gauge("sensor_up", "Sensor health (1=ok, 0=down)", LABELS)

# =========================================================
# Exporter metrics
# =========================================================
exporter_up          = Gauge("exporter_up", "Exporter health")
exporter_last_scrape = Gauge("exporter_last_scrape_seconds", "Scrape duration")
exporter_scrapes     = Counter("exporter_scrapes_total", "Total scrapes")
exporter_errors      = Counter("exporter_errors_total", "Errors")
exporter_db_time     = Gauge("exporter_db_read_seconds", "DB read time")

# =========================================================
# Static labels
# =========================================================
SENSOR_LABELS = {
    "bme280":        ("bme280", "waveshare", "x77", "enclosure"),
    "sht30":         ("sht30", "sensirion", "x44", "ambient"),
    "alsmpm2f":      ("alsmpm2f", "als", "a1", "enclosure"),
    "anemometer":    ("anemometer", "argent", "5", "boom"),
    "windvane":      ("windvane", "argent", "a2", "boom"),
    "sps30":         ("sps30", "sensirion", "x69", "sensor-housing"),
    "tippingbucket": ("tippingbucket", "argent", "6", "boom"),
}

SPS30_PM_SIZES = ("1.0", "2.5", "4.0", "10")
SPS30_NC_SIZES = ("0.5", "1", "2.5", "4", "10")

STALE_THRESHOLD = 2 * POLL_INTERVAL

# =========================================================
# DB
# =========================================================
def read_latest(conn):
    t0 = time.time()
    cur = conn.cursor()
    cur.execute("""
        SELECT *
        FROM readings
        ORDER BY ts DESC, rowid DESC
        LIMIT 1
    """)
    row = cur.fetchone()
    exporter_db_time.set(time.time() - t0)
    return row

# =========================================================
# Helpers (NO REMOVE / NO RESTORE ANYMORE)
# =========================================================
def set_or_nan(gauge, labels, value):
    if value is None:
        gauge.labels(*labels).set(float("nan"))
    else:
        gauge.labels(*labels).set(value)

def or_nan(value):
    # Gauge.set(None) raises TypeError; NULLs must not abort the update loop.
    return float("nan") if value is None else value

def log_error():
    with open("exporter_errors.log", "a") as f:
        f.write(traceback.format_exc() + "\n")

# =========================================================
# MAIN
# =========================================================
def main():
    start_http_server(PORT)
    print(f"Exporter running at http://0.0.0.0:{PORT}/metrics")

    conn = sqlite3.connect(DB_FILE, check_same_thread=False)

    last_rain_ts = None
    was_up = {k: None for k in SENSOR_LABELS}

    while True:
        loop_start = time.time()
        exporter_scrapes.inc()

        # A failed DB read is the only condition that marks the exporter down.
        try:
            row = read_latest(conn)
        except Exception:
            exporter_errors.inc()
            exporter_up.set(0)
            log_error()
            exporter_last_scrape.set(time.time() - loop_start)
            time.sleep(max(0.0, POLL_INTERVAL - (time.time() - loop_start)))
            continue

        try:
            if row:
                (
                    ts,
                    bme_t, bme_p, bme_h,
                    sht_t, sht_h,
                    als_v,
                    wind_s, gust_s, dir_s,
                    rain_mm,
                    pm1, pm2_5, pm4, pm10,
                    nc0_5, nc1, nc2_5, nc4, nc10, typ_size,
                    bme_up, sht_up, als_up, wind_up, rain_up, sps_up,
                ) = row

                labels_map = SENSOR_LABELS

                # ----------------------------
                # Sensors (NO remove/restore)
                # ----------------------------
                set_or_nan(temp_c, labels_map["bme280"], bme_t)
                set_or_nan(humidity, labels_map["bme280"], bme_h)
                set_or_nan(pressure, labels_map["bme280"], bme_p)

                set_or_nan(temp_c, labels_map["sht30"], sht_t)
                set_or_nan(humidity, labels_map["sht30"], sht_h)

                set_or_nan(voltage, labels_map["alsmpm2f"], als_v)

                set_or_nan(wind_speed, labels_map["anemometer"], wind_s)
                set_or_nan(wind_gust, labels_map["anemometer"], gust_s)

                set_or_nan(wind_dir, labels_map["windvane"], dir_s)

                # SPS30 (NULL-safe: a dead SPS30 row must not abort the loop)
                for size, val in zip(SPS30_PM_SIZES, (pm1, pm2_5, pm4, pm10)):
                    pm.labels(*labels_map["sps30"], size).set(or_nan(val))

                for size, val in zip(SPS30_NC_SIZES, (nc0_5, nc1, nc2_5, nc4, nc10)):
                    nc.labels(*labels_map["sps30"], size).set(or_nan(val))

                particle_size.labels(*labels_map["sps30"]).set(or_nan(typ_size))

                # ----------------------------
                # Sensor UP flags
                # ----------------------------
                up_flags = {
                    "bme280": bme_up,
                    "sht30": sht_up,
                    "alsmpm2f": als_up,
                    "anemometer": wind_up,
                    "windvane": wind_up,
                    "sps30": sps_up,
                    "tippingbucket": rain_up,
                }

                for sensor, is_up in up_flags.items():
                    sensor_up.labels(*SENSOR_LABELS[sensor]).set(is_up or 0)

                # ----------------------------
                # RAIN (FIXED: interval tipping)
                # ----------------------------
                L = SENSOR_LABELS["tippingbucket"]

                if rain_mm and rain_mm > 0:
                    now = time.time()

                    # debounce logic: only count if separated by interval
                    if last_rain_ts is None or (now - last_rain_ts) >= 5:
                        rain_tip.labels(*L).inc()
                        last_rain_ts = now

        except Exception:
            # Applying metrics failed (bad row content), but the exporter and
            # its DB access are healthy: count the error, stay up, and keep
            # updating every other metric on the next loop.
            exporter_errors.inc()
            log_error()

        exporter_up.set(1)

        exporter_last_scrape.set(time.time() - loop_start)
        time.sleep(max(0.0, POLL_INTERVAL - (time.time() - loop_start)))


if __name__ == "__main__":
    main()
