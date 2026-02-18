#!/usr/bin/env python3

import time
import signal
import sqlite3
import pigpio
import board
import busio
import smbus2

import adafruit_ads1x15.ads1115 as ADS
from adafruit_ads1x15.analog_in import AnalogIn

from bme280 import BME280
from SHT30 import SHT30
from SPS30 import SPS30


DB = "weather.db"
INTERVAL = 15

running = True


# -------------------------------------------------
# graceful shutdown
# -------------------------------------------------
def stop(sig, frame):
    global running
    running = False


signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGTERM, stop)


# -------------------------------------------------
# hardware init
# -------------------------------------------------
i2c = busio.I2C(board.SCL, board.SDA)
ads = ADS.ADS1115(i2c)

pi = pigpio.pi()
if not pi.connected:
    raise RuntimeError("pigpio not running")


# sensors
bme = BME280(bme280_addr=0x77)
sht = SHT30(i2c, 0x44)
sps = SPS30(i2c, 0x69)

pressure_chan = AnalogIn(ads, ADS.P2)
vane_chan = AnalogIn(ads, ADS.P3)


# -------------------------------------------------
# rain gauge
# -------------------------------------------------
TIP_PIN = 17
TIP_MM = 0.2794

tips = 0


def tip_cb(gpio, level, tick):
    global tips
    if level == 0:
        tips += 1


pi.set_mode(TIP_PIN, pigpio.INPUT)
pi.set_pull_up_down(TIP_PIN, pigpio.PUD_UP)
pi.callback(TIP_PIN, pigpio.FALLING_EDGE, tip_cb)


# -------------------------------------------------
# wind
# -------------------------------------------------
WIND_PIN = 27
wind_count = 0


def wind_cb(gpio, level, tick):
    global wind_count
    if level == 1:
        wind_count += 1


pi.set_mode(WIND_PIN, pigpio.INPUT)
pi.set_pull_up_down(WIND_PIN, pigpio.PUD_UP)
pi.callback(WIND_PIN, pigpio.RISING_EDGE, wind_cb)


# -------------------------------------------------
# db
# -------------------------------------------------
conn = sqlite3.connect(DB)
cur = conn.cursor()


# -------------------------------------------------
# main loop
# -------------------------------------------------
while running:
    start = time.time()

    ts = int(time.time())

    # sensors
    bme_temp = bme.temperature
    bme_press = bme.pressure
    bme_hum = bme.humidity

    sht_temp, sht_hum = sht.read()
    pm25 = sps.get_pm2_5()

    pressure_v = pressure_chan.voltage
    wind_dir = vane_chan.voltage * 360.0

    # wind speed
    rev_per_sec = wind_count / INTERVAL
    wind_speed = rev_per_sec * 2.6
    gust = wind_count
    wind_count = 0

    # rain
    rain_mm = tips * TIP_MM
    tips = 0

    cur.execute("""
        INSERT INTO readings VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
    """, (
        ts,
        bme_temp,
        bme_press,
        bme_hum,
        sht_temp,
        sht_hum,
        pm25,
        pressure_v,
        wind_speed,
        gust,
        wind_dir,
        rain_mm
    ))

    conn.commit()

    sleep_time = INTERVAL - (time.time() - start)
    if sleep_time > 0:
        time.sleep(sleep_time)


conn.close()