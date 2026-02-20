#!/usr/bin/env python3
from prometheus_client import start_http_server, Gauge, Counter
import sqlite3
import time

DB_FILE = "weather.db"
PORT = 8000
POLL_INTERVAL = 5

LABELS = ["sensor", "mfg", "addr", "location"]

# =========================================================
# Sensor metrics
# =========================================================
temp_c = Gauge("temp_c", "Temperature Celsius", LABELS)
humidity = Gauge("humidity_percent", "Relative humidity %", LABELS)
pressure = Gauge("pressure_hpa", "Pressure hPa", LABELS)
voltage = Gauge("voltage_v", "Analog voltage", LABELS)

wind = Gauge("wind_kmh", "Wind speed km/h", LABELS)
gust = Gauge("wind_gust_kmh", "Wind gust km/h", LABELS)
wind_dir = Gauge("wind_dir_deg", "Wind direction degrees", LABELS)

rain = Counter("rain_mm_total", "Total rainfall mm", LABELS)

pm = Gauge("pm_ug_m3", "Mass concentration µg/m³", LABELS + ["size"])
nc = Gauge("nc_count", "Number concentration", LABELS + ["size"])
particle_size = Gauge("particle_size_um", "Typical particle size µm", LABELS)

sensor_up = Gauge("sensor_up", "Sensor health (1=ok,0=down)", LABELS)

# =========================================================
# Exporter self metrics
# =========================================================
exporter_up = Gauge("exporter_up", "Exporter health")
exporter_last_scrape = Gauge("exporter_last_scrape_seconds", "Last scrape duration")
exporter_scrapes = Counter("exporter_scrapes_total", "Total scrapes")
exporter_errors = Counter("exporter_errors_total", "Exporter errors")
exporter_db_time = Gauge("exporter_db_read_seconds", "SQLite read time")

# =========================================================
# Track last timestamp per persistent sensor
last_update = {
    "bme280": 0,
    "sht30": 0,
    "alsmpm2f": 0,
    "anemometer": 0,
    "windvane": 0,
    "sps30": 0
}

# =========================================================
def read_latest():
    start = time.time()
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("SELECT * FROM readings ORDER BY ts DESC LIMIT 1")
    row = cur.fetchone()
    conn.close()
    exporter_db_time.set(time.time() - start)
    return row

# =========================================================
def main():
    start_http_server(PORT)
    print(f"Exporter running at http://0.0.0.0:{PORT}/metrics")

    while True:
        loop_start = time.time()
        exporter_scrapes.inc()

        try:
            row = read_latest()
            now = time.time()

            if row:
                (
                    ts,
                    bme_t, bme_p, bme_h,
                    sht_t, sht_h,
                    als_v,
                    wind_s, gust_s, dir_s, rain_mm,
                    pm1, pm2_5, pm4, pm10,
                    nc0_5, nc1, nc2_5, nc4, nc10, typ_size,
                    bme_up, sht_up, als_up, wind_up, rain_up, sps_up
                ) = row

                ts_epoch = time.mktime(time.strptime(ts, "%Y-%m-%d %H:%M:%S"))

                # ---------------- BME280 ----------------
                labels_bme = ("bme280","waveshare","x77","enclosure")
                temp_c.labels(*labels_bme).set(bme_t)
                humidity.labels(*labels_bme).set(bme_h)
                pressure.labels(*labels_bme).set(bme_p)
                sensor_up.labels(*labels_bme).set(bme_up)
                last_update["bme280"] = ts_epoch

                # ---------------- SHT30 ----------------
                labels_sht = ("sht30","sensirion","x44","boom")
                temp_c.labels(*labels_sht).set(sht_t)
                humidity.labels(*labels_sht).set(sht_h)
                sensor_up.labels(*labels_sht).set(sht_up)
                last_update["sht30"] = ts_epoch

                # ---------------- ALS ----------------
                labels_als = ("alsmpm2f","als","a1","enclosure")
                voltage.labels(*labels_als).set(als_v)
                sensor_up.labels(*labels_als).set(als_up)
                last_update["alsmpm2f"] = ts_epoch

                # ---------------- Wind ----------------
                labels_wind = ("anemometer","argent","5","boom")
                wind.labels(*labels_wind).set(wind_s)
                gust.labels(*labels_wind).set(gust_s)
                sensor_up.labels(*labels_wind).set(wind_up)
                last_update["anemometer"] = ts_epoch

                labels_vane = ("windvane","argent","a2","boom")
                wind_dir.labels(*labels_vane).set(dir_s)
                sensor_up.labels(*labels_vane).set(wind_up)
                last_update["windvane"] = ts_epoch

                # ---------------- SPS30 ----------------
                labels_sps = ("sps30","sensirion","x69","sensor-housing")
                pm.labels(*labels_sps, "1.0").set(pm1)
                pm.labels(*labels_sps, "2.5").set(pm2_5)
                pm.labels(*labels_sps, "4.0").set(pm4)
                pm.labels(*labels_sps, "10").set(pm10)
                nc.labels(*labels_sps, "0.5").set(nc0_5)
                nc.labels(*labels_sps, "1").set(nc1)
                nc.labels(*labels_sps, "2.5").set(nc2_5)
                nc.labels(*labels_sps, "4").set(nc4)
                nc.labels(*labels_sps, "10").set(nc10)
                particle_size.labels(*labels_sps).set(typ_size)
                sensor_up.labels(*labels_sps).set(sps_up)
                last_update["sps30"] = ts_epoch

                # ---------------- Rain (TippingBucket, transient) ----------------
                labels_rain = ("tippingbucket","argent","6","boom")
                if rain_mm > 0:
                    rain.labels(*labels_rain).inc(rain_mm)
                # tipping bucket not tracked for stale

            # ---------------- check for stale sensors ----------------
            for sensor, ts_last in last_update.items():
                if now - ts_last > 2 * POLL_INTERVAL:
                    if sensor == "bme280":
                        sensor_up.labels("bme280","waveshare","x77","enclosure").set(0)
                    elif sensor == "sht30":
                        sensor_up.labels("sht30","sensirion","x44","boom").set(0)
                    elif sensor == "alsmpm2f":
                        sensor_up.labels("alsmpm2f","als","a1","enclosure").set(0)
                    elif sensor == "anemometer":
                        sensor_up.labels("anemometer","argent","5","boom").set(0)
                    elif sensor == "windvane":
                        sensor_up.labels("windvane","argent","a2","boom").set(0)
                    elif sensor == "sps30":
                        sensor_up.labels("sps30","sensirion","x69","sensor-housing").set(0)

            exporter_up.set(1)

        except Exception:
            exporter_errors.inc()
            exporter_up.set(0)

        exporter_last_scrape.set(time.time() - loop_start)
        time.sleep(POLL_INTERVAL)

if __name__ == "__main__":
    main()
    