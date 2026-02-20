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


# =========================================================
# Exporter self metrics
# =========================================================

exporter_up = Gauge("exporter_up", "Exporter health")
exporter_last_scrape = Gauge("exporter_last_scrape_seconds", "Last scrape duration")
exporter_scrapes = Counter("exporter_scrapes_total", "Total scrapes")
exporter_errors = Counter("exporter_errors_total", "Exporter errors")
exporter_db_time = Gauge("exporter_db_read_seconds", "SQLite read time")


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

            if row:
                (
                    ts,
                    bme_t, bme_p, bme_h,
                    sht_t, sht_h,
                    als_v,
                    wind_s, gust_s, dir_s, rain_mm,
                    pm1, pm2_5, pm4, pm10,
                    nc0_5, nc1, nc2_5, nc4, nc10, typ_size
                ) = row


                # ---------------- BME280 ----------------
                temp_c.labels("bme280","waveshare","x77","enclosure").set(bme_t)
                humidity.labels("bme280","waveshare","x77","enclosure").set(bme_h)
                pressure.labels("bme280","waveshare","x77","enclosure").set(bme_p)


                # ---------------- SHT30 ----------------
                temp_c.labels("sht30","sensirion","x44","boom").set(sht_t)
                humidity.labels("sht30","sensirion","x44","boom").set(sht_h)


                # ---------------- ALS ----------------
                voltage.labels("alsmpm2f","als","a1","enclosure").set(als_v)


                # ---------------- Wind ----------------
                wind.labels("anemometer","argent","5","boom").set(wind_s)
                gust.labels("anemometer","argent","5","boom").set(gust_s)
                wind_dir.labels("windvane","argent","a2","boom").set(dir_s)


                # ---------------- Rain (Counter) ----------------
                if rain_mm > 0:
                    rain.labels("tippingbucket","argent","6","boom").inc(rain_mm)


                # ---------------- SPS30 ----------------
                sps = ("sps30","sensirion","x69","sensor-housing")

                pm.labels(*sps, "1.0").set(pm1)
                pm.labels(*sps, "2.5").set(pm2_5)
                pm.labels(*sps, "4.0").set(pm4)
                pm.labels(*sps, "10").set(pm10)

                nc.labels(*sps, "0.5").set(nc0_5)
                nc.labels(*sps, "1").set(nc1)
                nc.labels(*sps, "2.5").set(nc2_5)
                nc.labels(*sps, "4").set(nc4)
                nc.labels(*sps, "10").set(nc10)

                particle_size.labels(*sps).set(typ_size)

            exporter_up.set(1)

        except Exception:
            exporter_errors.inc()
            exporter_up.set(0)

        exporter_last_scrape.set(time.time() - loop_start)
        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()
