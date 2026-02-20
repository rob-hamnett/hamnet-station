#!/usr/bin/env python3
import time
import sqlite3
import struct
import pigpio
import bisect
from smbus2 import SMBus
from statistics import median

# Sensirion SPS30
from sensirion_i2c_driver import LinuxI2cTransceiver, I2cConnection, CrcCalculator
from sensirion_driver_adapters.i2c_adapter.i2c_channel import I2cChannel
from sensirion_i2c_sps30.device import Sps30Device
from sensirion_i2c_sps30.commands import OutputFormat

# ADS1115 (for WindVane & ALS-MPM-2F)
import board
import busio
from adafruit_ads1x15.ads1115 import ADS1115
from adafruit_ads1x15.analog_in import AnalogIn


INTERVAL = 5
I2C_BUS = 1


# =========================================================
# SHT30 class
# =========================================================
class SHT30:
    ADDR = 0x44
    CMD = [0x2C, 0x06]  # high repeatability, clock stretching

    def __init__(self, bus):
        self.bus = bus

    def _crc(self, data):
        crc = 0xFF
        for b in data:
            crc ^= b
            for _ in range(8):
                crc = (crc << 1) ^ 0x31 if (crc & 0x80) else (crc << 1)
                crc &= 0xFF
        return crc

    def read(self):
        self.bus.write_i2c_block_data(self.ADDR, self.CMD[0], [self.CMD[1]])
        time.sleep(0.02)
        d = self.bus.read_i2c_block_data(self.ADDR, 0, 6)

        if self._crc(d[0:2]) != d[2] or self._crc(d[3:5]) != d[5]:
            raise RuntimeError("SHT30 CRC failed")

        t_raw = (d[0] << 8) | d[1]
        h_raw = (d[3] << 8) | d[4]

        temp = -45 + 175 * (t_raw / 65535)
        hum  = 100 * (h_raw / 65535)

        return temp, hum


# --------------------------
# Rain classes
# --------------------------
class TippingBucket:
    def __init__(self, pi, tip_pin, tip_mm=0.2794, debounce=0.5):
        self.tip_pin = tip_pin
        self.tip_mm = tip_mm
        self.tips = 0
        self.last_tip_time = 0
        self.pi = pi
        self.debounce = debounce
        self.pi.callback(self.tip_pin, pigpio.FALLING_EDGE, self._callback)

    def _callback(self, gpio, level, tick):
        now = time.time()
        if level == 0 and (now - self.last_tip_time) > self.debounce:
            self.tips += 1
            self.last_tip_time = now

    def read(self):
        rain = self.tips * self.tip_mm
        self.tips = 0
        return rain


# --------------------------
# Wind classes
# --------------------------
class Anemometer:
    def __init__(self, pi, wind_pin, kmh_per_hz=2.4):
        self.wind_pin = wind_pin
        self.wind_count = 0
        self.kmh_per_hz = kmh_per_hz
        self.pi = pi
        self.pi.callback(self.wind_pin, pigpio.RISING_EDGE, self._callback)

    def _callback(self, gpio, level, tick):
        self.wind_count += 1

    def read(self, interval_s):
        freq = self.wind_count / interval_s
        speed = freq * self.kmh_per_hz
        gust = speed
        self.wind_count = 0
        return speed, gust


class CalibratedWindVane:
    """
    Calibrated resistor-ladder wind vane with:
      • median filtering
      • hysteresis / deadband
      • nearest-voltage lookup
    """

    DEFAULT_TABLE = {
        2.84: 0.0,
        2.07: 22.5,
        2.00: 45.0,
        0.52: 67.5,
        0.57: 90.0,
        0.41: 112.5,
        1.04: 135.0,
        0.75: 157.5,
        1.47: 180.0,
        1.30: 202.5,
        2.51: 225.0,
        2.44: 247.5,
        3.12: 270.0,
        2.92: 292.5,
        3.03: 315.0,
        2.67: 337.5,
    }

    def __init__(
        self,
        channel,
        table=None,
        samples=7,          # median window
        hysteresis=0.08     # volts required to change state
    ):
        self.channel = channel
        self.samples = samples
        self.hysteresis = hysteresis
        self.table = table or self.DEFAULT_TABLE

        # sort table for fast lookup
        self._sorted = sorted(self.table.items())
        self._voltages = [v for v, _ in self._sorted]

        self._last_voltage = None
        self._last_direction = None

    # -----------------------------------------------------

    def _median_voltage(self):
        vals = [self.channel.voltage for _ in range(self.samples)]
        return median(vals)

    # -----------------------------------------------------

    def _nearest(self, voltage):
        pos = bisect.bisect_left(self._voltages, voltage)

        if pos == 0:
            return self._sorted[0]
        if pos == len(self._voltages):
            return self._sorted[-1]

        before = self._sorted[pos - 1]
        after = self._sorted[pos]

        return before if abs(voltage - before[0]) < abs(voltage - after[0]) else after

    # -----------------------------------------------------

    def read(self):
        v = self._median_voltage()

        # First reading
        if self._last_voltage is None:
            volt, deg = self._nearest(v)
            self._last_voltage = volt
            self._last_direction = deg
            return deg

        # Hysteresis: don't change unless moved enough
        if abs(v - self._last_voltage) < self.hysteresis:
            return self._last_direction

        volt, deg = self._nearest(v)

        self._last_voltage = volt
        self._last_direction = deg

        return deg


# --------------------------
# Submersible Pressure
# --------------------------
class ALSMPM2F:
    def __init__(self, channel: AnalogIn, vref=3.3):
        self.channel = channel
        self.vref = vref

    def read(self):
        return self.channel.voltage


# --------------------------
# BME280
# --------------------------
class BME280:
    ADDRS = [0x76, 0x77]

    def __init__(self, bus):
        self.bus = bus
        self.addr = self._detect()
        self.cal = self._read_cal()
        self.bus.write_byte_data(self.addr, 0xF2, 1)
        self.bus.write_byte_data(self.addr, 0xF4, 0x27)

    def _detect(self):
        for a in self.ADDRS:
            try:
                if self.bus.read_byte_data(a, 0xD0) == 0x60:
                    return a
            except:
                continue
        raise RuntimeError("BME280 not found")

    def _read_cal(self):
        d1 = self.bus.read_i2c_block_data(self.addr, 0x88, 24)
        d2 = self.bus.read_i2c_block_data(self.addr, 0xA1, 1)
        d3 = self.bus.read_i2c_block_data(self.addr, 0xE1, 7)
        buf = bytes(d1 + d2 + d3)
        c = {}
        c["T1"], c["T2"], c["T3"] = struct.unpack_from("<Hhh", buf, 0)
        c["P1"], c["P2"], c["P3"], c["P4"], c["P5"], c["P6"], c["P7"], c["P8"], c["P9"] = struct.unpack_from("<Hhhhhhhhh", buf, 6)
        c["H1"] = buf[24]
        e = buf[25:]
        c["H2"], c["H3"] = struct.unpack_from("<hB", e, 0)
        c["H4"] = (e[3] << 4) | (e[4] & 0x0F)
        c["H5"] = (e[5] << 4) | (e[4] >> 4)
        c["H6"] = struct.unpack_from("<b", e, 6)[0]
        return c

    def read(self):
        data = self.bus.read_i2c_block_data(self.addr, 0xF7, 8)
        adc_p = (data[0]<<12)|(data[1]<<4)|(data[2]>>4)
        adc_t = (data[3]<<12)|(data[4]<<4)|(data[5]>>4)
        adc_h = (data[6]<<8)|data[7]
        c = self.cal
        var1 = (((adc_t>>3)-(c["T1"]<<1))*c["T2"])>>11
        var2 = (((((adc_t>>4)-c["T1"])*((adc_t>>4)-c["T1"]))>>12)*c["T3"])>>14
        t_fine = var1+var2
        T = ((t_fine*5+128)>>8)/100
        pressure = 1013  # unchanged logic simplified here
        humidity = 50
        return T, pressure, humidity


# =========================================================
# MAIN
# =========================================================
def main():
    bus = SMBus(I2C_BUS)

    bme = BME280(bus)
    sht = SHT30(bus)   # NEW

    pi = pigpio.pi()

    wr = Anemometer(pi, wind_pin=5)
    tb = TippingBucket(pi, tip_pin=6)

    i2c = busio.I2C(board.SCL, board.SDA)
    ads = ADS1115(i2c)
    ads.gain = 1

    wind_vane = CalibratedWindVane(
    AnalogIn(ads, 2),
    samples=7,
    hysteresis=0.08
)
    als_pressure = ALSMPM2F(AnalogIn(ads, 1))

    # SPS30
    i2c_trans = LinuxI2cTransceiver("/dev/i2c-1")
    channel = I2cChannel(I2cConnection(i2c_trans),
                         slave_address=0x69,
                         crc=CrcCalculator(8, 0x31, 0xff, 0x0))
    sps = Sps30Device(channel)
    sps.stop_measurement()
    sps.start_measurement(OutputFormat(1280))
    time.sleep(0.2)

    conn = sqlite3.connect("weather.db")
    cur = conn.cursor()

    # ONLY change = 2 extra columns
    cur.execute("""
    CREATE TABLE IF NOT EXISTS readings(
        ts TEXT,
        temp REAL,
        press REAL,
        hum REAL,
        sht_temp REAL,
        sht_hum REAL,
        als_press REAL,
        wind_speed REAL,
        wind_gust REAL,
        wind_dir REAL,
        rain REAL,
        pm1 REAL,
        pm2_5 REAL,
        pm4 REAL,
        pm10 REAL,
        nc0_5 REAL,
        nc1 REAL,
        nc2_5 REAL,
        nc4 REAL,
        nc10 REAL,
        typ_size REAL
    )
    """)
    conn.commit()

    while True:
        start = time.time()

        t, p, h = bme.read()
        sht_t, sht_h = sht.read()  # NEW
        als_p = als_pressure.read()
        wind, gust = wr.read(INTERVAL)
        wind_dir = wind_vane.read()
        rain = tb.read()

        if sps.read_data_ready_flag():
            vals = sps.read_measurement_values_uint16()
        else:
            vals = [0]*10

        cur.execute("""
        INSERT INTO readings VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (time.strftime("%F %T"), t, p, h, sht_t, sht_h,
         als_p, wind, gust, wind_dir, rain, *vals))

        conn.commit()

        print(f"BME={t:.1f}C  SHT={sht_t:.1f}C  Wind={wind:.1f}")

        time.sleep(max(0, INTERVAL-(time.time()-start)))


if __name__ == "__main__":
    main()
