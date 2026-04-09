#!/usr/bin/env python3
from prometheus_client import start_http_server, Gauge, Counter
import sqlite3
import time
import os
import traceback

DB_FILE = os.path.join(os.path.dirname(__file__), "weather.db")
PORT = 8000
POLL_INTERVAL = 5

# =========================================================
# Prometheus Metrics (MATCH ORIGINAL NAMES)
# =========================================================

temp_c       = Gauge("temp_c", "Temperature Celsius", ["sensor"])
humidity     = Gauge("humidity_percent", "Humidity %", ["sensor"])
pressure     = Gauge("pressure_hpa", "Pressure hPa", ["sensor"])

sht_temp_c   = Gauge("sht_temp_c", "SHT30 Temperature", ["sensor"])
sht_hum      = Gauge("sht_humidity_percent", "SHT30 Humidity", ["sensor"])

voltage      = Gauge("voltage_v", "ALS MPM2F Voltage", ["sensor"])

wind_speed   = Gauge("wind_kmh", "Wind speed km/h", ["sensor"])
wind_gust    = Gauge("wind_gust_kmh", "Wind gust km/h", ["sensor"])
wind_dir     = Gauge("wind_dir_deg", "Wind direction", ["sensor"])

rain_total   = Counter("rain_mm_total", "Total rainfall mm")
rain_interval = Gauge("rain_mm_interval", "Rain per interval mm")

pm1          = Gauge("pm1_ug_m3", "PM1", ["sensor"])
pm25         = Gauge("pm2_5_ug_m3", "PM2.5", ["sensor"])
pm4          = Gauge("pm4_ug_m3", "PM4", ["sensor"])
pm10         = Gauge("pm10_ug_m3", "PM10", ["sensor"])

nc05         = Gauge("nc0_5", "Particle count 0.5", ["sensor"])
nc1          = Gauge("nc1", "Particle count 1", ["sensor"])
nc25         = Gauge("nc2_5", "Particle count 2.5", ["sensor"])
nc4          = Gauge("nc4", "Particle count 4", ["sensor"])
nc10         = Gauge("nc10", "Particle count 10", ["sensor"])

particle_size = Gauge("particle_size_um", "Particle size", ["sensor"])

sensor_up    = Gauge("sensor_up", "Sensor status", ["sensor"])

exporter_up   = Gauge("exporter_up", "Exporter status")
exporter_scrapes = Counter("exporter_scrapes_total", "Scrapes")
exporter_errors  = Counter("exporter_errors_total", "Errors")

# =========================================================
# DB HELPERS
# =========================================================

def read_latest(conn):
    cur = conn.cursor()
    cur.execute("""
        SELECT *
        FROM readings
        ORDER BY ts DESC
        LIMIT 1
    """)
    return cur.fetchone()

def safe_set(gauge, labels, value):
    try:
        if value is None:
            return
        gauge.labels(*labels).set(float(value))
    except:
        pass

# =========================================================
# MAIN
# =========================================================

def main():
    start_http_server(PORT)
    print(f"Exporter running on :{PORT}")

    conn = sqlite3.connect(DB_FILE, timeout=10, check_same_thread=False)

    last_rain = None

    while True:
        start = time.time()
        exporter_scrapes.inc()

        try:
            row = read_latest(conn)

            if row:
                (
                    ts,
                    temp, press, hum,
                    sht_temp, sht_hum,
                    als_press,
                    wind_s, wind_g, wind_d,
                    rain,
                    pm1_v, pm25_v, pm4_v, pm10_v,
                    nc05_v, nc1_v, nc25_v, nc4_v, nc10_v,
                    typ_size,
                    bme_up, sht_up, als_up, wind_up, rain_up, sps_up
                ) = row

                # -------------------------
                # BME280
                # -------------------------
                safe_set(temp_c, ["bme280"], temp)
                safe_set(humidity, ["bme280"], hum)
                safe_set(pressure, ["bme280"], press)

                sensor_up.labels("bme280").set(bme_up or 0)

                # -------------------------
                # SHT30
                # -------------------------
                safe_set(sht_temp_c, ["sht30"], sht_temp)
                safe_set(sht_hum, ["sht30"], sht_hum)

                sensor_up.labels("sht30").set(sht_up or 0)

                # -------------------------
                # ALS / voltage
                # -------------------------
                safe_set(voltage, ["als"], als_press)
                sensor_up.labels("als").set(als_up or 0)

                # -------------------------
                # Wind
                # -------------------------
                safe_set(wind_speed, ["wind"], wind_s)
                safe_set(wind_gust, ["wind"], wind_g)
                safe_set(wind_dir, ["wind"], wind_d)

                sensor_up.labels("wind").set(wind_up or 0)

                # -------------------------
                # Rain (FIXED interval logic)
                # -------------------------
                if rain is not None:
                    if last_rain is None:
                        delta = 0.0
                    else:
                        delta = rain - last_rain
                        if delta < 0:
                            delta = 0.0

                    last_rain = rain

                    rain_interval.set(delta)
                    if delta > 0:
                        rain_total.inc(delta)

                # -------------------------
                # PM sensors
                # -------------------------
                safe_set(pm1,  ["sps30"], pm1_v)
                safe_set(pm25, ["sps30"], pm25_v)
                safe_set(pm4,  ["sps30"], pm4_v)
                safe_set(pm10, ["sps30"], pm10_v)

                safe_set(nc05, ["sps30"], nc05_v)
                safe_set(nc1,  ["sps30"], nc1_v)
                safe_set(nc25, ["sps30"], nc25_v)
                safe_set(nc4,  ["sps30"], nc4_v)
                safe_set(nc10, ["sps30"], nc10_v)

                safe_set(particle_size, ["sps30"], typ_size)

                sensor_up.labels("sps30").set(sps_up or 0)

                exporter_up.set(1)

        except Exception:
            exporter_errors.inc()
            exporter_up.set(0)
            traceback.print_exc()

        time.sleep(max(0, POLL_INTERVAL - (time.time() - start)))


if __name__ == "__main__":
    main()
    