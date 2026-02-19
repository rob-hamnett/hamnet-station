#!/usr/bin/env python3
from prometheus_client import start_http_server, Gauge
import sqlite3
import time

DB_FILE = "weather.db"
PORT = 8000
POLL_INTERVAL = 5

metrics = {
    "temp": Gauge("weather_temp_c","BME280 Temperature C"),
    "press": Gauge("weather_pressure_hpa","BME280 Pressure hPa"),
    "hum": Gauge("weather_humidity_percent","BME280 Humidity %"),
    "pm1": Gauge("sps30_pm1_ug_m3","SPS30 PM1.0 µg/m³"),
    "pm2_5": Gauge("sps30_pm2_5_ug_m3","SPS30 PM2.5 µg/m³"),
    "pm4": Gauge("sps30_pm4_ug_m3","SPS30 PM4 µg/m³"),
    "pm10": Gauge("sps30_pm10_ug_m3","SPS30 PM10 µg/m³"),
    "nc0_5": Gauge("sps30_nc0_5","SPS30 NC0.5"),
    "nc1": Gauge("sps30_nc1","SPS30 NC1"),
    "nc2_5": Gauge("sps30_nc2_5","SPS30 NC2.5"),
    "nc4": Gauge("sps30_nc4","SPS30 NC4"),
    "nc10": Gauge("sps30_nc10","SPS30 NC10"),
    "typ_size": Gauge("sps30_typical_particle_size_um","SPS30 Typical particle size µm"),
    "wind": Gauge("weather_wind_kmh","Wind speed km/h"),
    "gust": Gauge("weather_wind_gust_kmh","Wind gust km/h"),
    "rain": Gauge("weather_rain_mm","Precipitation mm"),
}

def read_latest():
    conn=sqlite3.connect(DB_FILE)
    cur=conn.cursor()
    cur.execute("SELECT * FROM readings ORDER BY ts DESC LIMIT 1")
    row=cur.fetchone()
    conn.close()
    if row is None:
        return None
    keys = list(metrics.keys())
    return dict(zip(keys,row[1:]))

def main():
    start_http_server(PORT)
    print(f"Exporter running at http://0.0.0.0:{PORT}/metrics")
    while True:
        data = read_latest()
        if data:
            for k,g in metrics.items():
                g.set(data[k])
        time.sleep(POLL_INTERVAL)

if __name__=="__main__":
    main()
