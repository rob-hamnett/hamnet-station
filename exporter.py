#!/usr/bin/env python3
import time
import traceback
import sqlite3
import os
from datetime import datetime
from prometheus_client import start_http_server, Gauge, Counter

# -----------------------------
# Config
# -----------------------------
DB_FILE = os.path.join(os.path.dirname(__file__), "weather.db")
PORT = 9090
POLL_INTERVAL = 5.0
STALE_THRESHOLD = 60

# -----------------------------
# Metrics (names preserved)
# -----------------------------
sensor_up = Gauge('weather_sensor_up', 'Sensor health', ['sensor', 'type'])

# ✅ Keep name but convert to Counter behavior
rain_total = Counter('weather_rain_accumulated_mm', 'Total rain since start (mm)')
# ➕ New interval metric
rain_interval = Gauge('weather_rain_interval_mm', 'Rain per scrape (mm)')

exporter_scrapes = Counter('weather_exporter_scrapes_total', 'Scrapes')
exporter_errors = Counter('weather_exporter_errors_total', 'Errors')
exporter_up = Gauge('weather_exporter_up', 'Exporter health')
exporter_last_scrape = Gauge('weather_exporter_last_scrape_duration_seconds', 'Scrape duration')

temp_c    = Gauge('weather_temp_c', 'Temperature (°C)', ['sensor', 'type'])
humidity  = Gauge('weather_humidity_pct', 'Humidity (%)', ['sensor', 'type'])
pressure  = Gauge('weather_pressure_hpa', 'Pressure (hPa)', ['sensor', 'type'])
voltage   = Gauge('weather_voltage_v', 'Voltage (V)', ['sensor', 'type'])
wind_speed = Gauge('weather_wind_speed_ms', 'Wind speed (m/s)', ['sensor', 'type'])
wind_gust  = Gauge('weather_wind_gust_ms', 'Wind gust (m/s)', ['sensor', 'type'])
wind_dir   = Gauge('weather_wind_dir_deg', 'Wind direction (°)', ['sensor', 'type'])
pm         = Gauge('weather_pm_ug_m3', 'PM (µg/m³)', ['sensor', 'type', 'size'])
nc         = Gauge('weather_nc_per_dl', 'Particle count', ['sensor', 'type', 'size'])
particle_size = Gauge('weather_particle_size_um', 'Particle size (µm)', ['sensor', 'type'])

# -----------------------------
# Helpers
# -----------------------------
def safe_set(g, labels, v):
    try:
        if v is None:
            g.labels(*labels).set(float('nan'))
        else:
            g.labels(*labels).set(float(v))
    except:
        pass

def read_latest(conn):
    cur = conn.cursor()
    cur.execute("""
        SELECT ts,
               temp_c, humidity, pressure, bme_up,
               temp_c_sht, humidity_sht, sht_up,
               voltage_als, als_up,
               wind_speed, wind_gust, wind_dir, wind_up,
               pm1, pm2_5, pm4, pm10,
               nc0_5, nc1, nc2_5, nc4, nc10,
               particle_size, sps_up,
               rain_mm, rain_up
        FROM readings
        ORDER BY ts DESC
        LIMIT 1
    """)
    return cur.fetchone()

# -----------------------------
# Main
# -----------------------------
def main():
    start_http_server(PORT)
    print(f"Exporter running on :{PORT}")

    conn = sqlite3.connect(DB_FILE, timeout=20, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=DELETE;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=20000;")

    # ✅ rain state tracking
    last_rain = None

    while True:
        start = time.time()
        exporter_scrapes.inc()

        try:
            row = read_latest(conn)
            if not row:
                time.sleep(1)
                continue

            (
                ts,
                bme_t, bme_h, bme_p, bme_up,
                sht_t, sht_h, sht_up,
                als_v, als_up,
                wind_s, gust_s, wind_d, wind_up,
                pm1, pm2_5, pm4, pm10,
                nc0_5, nc1, nc2_5, nc4, nc10,
                typ_size, sps_up,
                rain_mm, rain_up
            ) = row

            try:
                ts_epoch = datetime.fromisoformat(ts).timestamp()
            except:
                ts_epoch = time.time()

            stale = (time.time() - ts_epoch) > STALE_THRESHOLD

            def ok(v): return (v == 1) and not stale

            bme_ok = ok(bme_up)
            sht_ok = ok(sht_up)
            als_ok = ok(als_up)
            wind_ok = ok(wind_up)
            sps_ok = ok(sps_up)
            rain_ok = ok(rain_up)

            # -------------------------
            # sensor_up
            # -------------------------
            sensor_up.labels("bme280","temp_c").set(1 if bme_ok else 0)
            sensor_up.labels("sht30","temp_c").set(1 if sht_ok else 0)
            sensor_up.labels("alsmpm2f","voltage").set(1 if als_ok else 0)
            sensor_up.labels("anemometer","wind_speed").set(1 if wind_ok else 0)
            sensor_up.labels("windvane","wind_dir").set(1 if wind_ok else 0)
            sensor_up.labels("sps30","pm2_5").set(1 if sps_ok else 0)
            sensor_up.labels("tippingbucket","rain_mm").set(1 if rain_ok else 0)

            # -------------------------
            # values
            # -------------------------
            safe_set(temp_c, ("bme280","temp_c"), bme_t if bme_ok else None)
            safe_set(humidity, ("bme280","humidity"), bme_h if bme_ok else None)
            safe_set(pressure, ("bme280","pressure"), bme_p if bme_ok else None)

            safe_set(temp_c, ("sht30","temp_c"), sht_t if sht_ok else None)
            safe_set(humidity, ("sht30","humidity"), sht_h if sht_ok else None)

            safe_set(voltage, ("alsmpm2f","voltage"), als_v if als_ok else None)

            safe_set(wind_speed, ("anemometer","wind_speed"), wind_s if wind_ok else None)
            safe_set(wind_gust, ("anemometer","wind_gust"), gust_s if wind_ok else None)
            safe_set(wind_dir, ("windvane","wind_dir"), wind_d if wind_ok else None)

            if sps_ok:
                for size, val in zip(["1.0","2.5","4.0","10"], [pm1, pm2_5, pm4, pm10]):
                    safe_set(pm, ("sps30","pm",size), val)
                for size, val in zip(["0.5","1.0","2.5","4.0","10"], [nc0_5, nc1, nc2_5, nc4, nc10]):
                    safe_set(nc, ("sps30","nc",size), val)
                safe_set(particle_size, ("sps30","particle_size"), typ_size)
            else:
                for s in ["1.0","2.5","4.0","10"]:
                    safe_set(pm, ("sps30","pm",s), None)
                for s in ["0.5","1.0","2.5","4.0","10"]:
                    safe_set(nc, ("sps30","nc",s), None)
                safe_set(particle_size, ("sps30","particle_size"), None)

            # -------------------------
            # 🌧️ Rain (FIXED)
            # -------------------------
            if rain_ok and rain_mm is not None:
                try:
                    curr = float(rain_mm)
                except:
                    curr = 0.0

                if last_rain is None:
                    delta = 0.0
                else:
                    delta = curr - last_rain
                    if delta < 0:
                        delta = 0.0  # reset protection

                last_rain = curr

                # interval metric
                rain_interval.set(delta)

                # total counter
                if delta > 0:
                    rain_total.inc(delta)

            else:
                rain_interval.set(float('nan'))

            exporter_up.set(1)

        except Exception:
            exporter_errors.inc()
            exporter_up.set(0)
            traceback.print_exc()

        exporter_last_scrape.set(time.time() - start)
        time.sleep(max(0, POLL_INTERVAL - (time.time() - start)))

if __name__ == "__main__":
    main()