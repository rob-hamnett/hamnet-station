import time
import board
import busio
from adafruit_ads1x15.ads1115 import ADS1115
from adafruit_ads1x15.analog_in import AnalogIn

i2c = busio.I2C(board.SCL, board.SDA)
ads = ADS1115(i2c)

ads.gain = 1   # ±4.096V for 0–3.3V sensor

chan = AnalogIn(ads, 2)  # channel A2

while True:
    print(chan.voltage)
    time.sleep(0.5)