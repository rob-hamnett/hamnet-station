#!/usr/bin/env python3
import time
import sqlite3
import struct
import pigpio
from smbus2 import SMBus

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

INTERVAL = 15
I2C_BUS = 1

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
        gust = speed  # simple model; can be extended
        self.wind_count = 0
        return speed, gust

class WindVane:
    def __init__(self, channel: AnalogIn, voltage_max=3.3):
        self.channel = channel
        self.voltage_max = voltage_max

    def read(self):
        # Generic linear mapping 0V = 0°, voltage_max = 360°
        return (self.channel.voltage / self.voltage_max) * 360.0

# --------------------------
# Submersible Pressure classes
# --------------------------
class ALSMPM2F:
    def __init__(self, channel: AnalogIn, vref=3.3):
        self.channel = channel
        self.vref = vref

    def read(self):
        # Return voltage as raw; user can scale to hPa as needed
        return self.channel.voltage

# --------------------------
# BME280 raw class
# --------------------------
class BME280:
    ADDRS = [0x76, 0x77]

    def __init__(self, bus):
        self.bus = bus
        self.addr = self._detect()
        self.cal = self._read_cal()
        self.bus.write_byte_data(self.addr, 0xF2, 1)
        self.bus.write_byte_data(self.addr, 0xF4, 0x27)
        print(f"BME280 @ 0x{self.addr:02X}")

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
        var1 = t_fine-128000
        var2 = var1*var1*c["P6"]
        var2 += (var1*c["P5"])<<17
        var2 += c["P4"]<<35
        var1 = ((var1*var1*c["P3"])>>8)+(var1*c["P2"]<<12)
        var1 = (((1<<47)+var1)*c["P1"])>>33
        p = 1048576-adc_p
        p = (((p<<31)-var2)*3125)//var1
        pressure = p/25600
        h = t_fine-76800
        h = (((((adc_h<<14)-(c["H4"]<<20)-(c["H5"]*h))+16384)>>15)*
             (((((((h*c["H6"])>>10)*(((h*c["H3"])>>11)+32768))>>10)+2097152)*c["H2"]+8192)>>14))
        humidity = max(0,min(100,h/1024))
        return T, pressure, humidity

# --------------------------
# Main loop
# --------------------------
def main():
    bus = SMBus(I2C_BUS)
    bme = BME280(bus)
    pi = pigpio.pi()
    wr = Anemometer(pi, wind_pin=5)
    tb = TippingBucket(pi, tip_pin=6)

    # WindVane and ALS-MPM-2F via ADS1115
    i2c = busio.I2C(board.SCL, board.SDA)
    ads = ADS1115(i2c)
    ads.gain = 1
    wind_vane = WindVane(AnalogIn(ads, 2))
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

    # SQLite
    conn = sqlite3.connect("weather.db")
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS readings(
        ts TEXT,
        temp REAL,
        press REAL,
        hum REAL,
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
        als_p = als_pressure.read()
        wind, gust = wr.read(INTERVAL)
        wind_dir = wind_vane.read()
        rain = tb.read()

        # SPS30
        if sps.read_data_ready_flag():
            mc_1p0, mc_2p5, mc_4p0, mc_10p0, \
            nc_0p5, nc_1p0, nc_2p5, nc_4p0, nc_10p0, typ_size = sps.read_measurement_values_uint16()
        else:
            mc_1p0=mc_2p5=mc_4p0=mc_10p0=0
            nc_0p5=nc_1p0=nc_2p5=nc_4p0=nc_10p0=typ_size=0

        cur.execute("""
        INSERT INTO readings VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (time.strftime("%F %T"), t, p, h, als_p,
              wind, gust, wind_dir, rain,
              mc_1p0, mc_2p5, mc_4p0, mc_10p0,
              nc_0p5, nc_1p0, nc_2p5, nc_4p0, nc_10p0, typ_size))
        conn.commit()
        print(f"T={t:.1f}C W={wind:.1f}km/h Dir={wind_dir:.0f}° Rain={rain:.2f}mm PM2.5={mc_2p5}")
        time.sleep(max(0, INTERVAL-(time.time()-start)))

if __name__=="__main__":
    main()
