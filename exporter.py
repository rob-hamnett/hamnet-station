from prometheus_client import start_http_server, Gauge
import time
import db

g_temp = Gauge("weather_temp_c", "Temperature C")
g_hum = Gauge("weather_humidity_percent", "Humidity")
g_press = Gauge("weather_pressure_v", "Pressure voltage")
g_wind = Gauge("weather_wind_speed_mps", "Wind speed")
g_gust = Gauge("weather_wind_gust", "Wind gust")
g_rain = Gauge("weather_rain_mm", "Rainfall mm")
g_pm = Gauge("weather_pm25", "PM2.5")


def update():
    row = db.get_latest()
    if not row:
        return

    (
        ts, t, p, h,
        st, sh,
        pm, press,
        wind, gust, dir_,
        rain
    ) = row

    g_temp.set(t)
    g_hum.set(h)
    g_press.set(press)
    g_wind.set(wind)
    g_gust.set(gust)
    g_rain.set(rain)
    g_pm.set(pm)


if __name__ == "__main__":
    start_http_server(9101)

    while True:
        update()
        time.sleep(5)