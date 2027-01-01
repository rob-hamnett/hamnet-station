#!/usr/bin/env python3
import time
import sqlite3
import struct
import pigpio
import bisect
import traceback
import errno as errno_mod
import subprocess
from smbus2 import SMBus
from statistics import median

from sensirion_i2c_driver import LinuxI2cTransceiver, I2cConnection, CrcCalculator
from sensirion_driver_adapters.i2c_adapter.i2c_channel import I2cChannel
from sensirion_i2c_sps30.device import Sps30Device
from sensirion_i2c_sps30.commands import OutputFormat

INTERVAL     = 5
I2C_BUS      = 1
SPS30_I2C    = "/dev/i2c-1"   # isolated i2c-gpio overlay bus — see README
DB_FILE      = "weather.db"
ERROR_LOG    = "weather_errors.csv"

WIND_PIN     = 5
TIP_PIN      = 6

SPS30_DATA_READY_TIMEOUT = 3.0   # seconds to wait for SPS30 data-ready flag

# =========================================================
# LOGGING
# =========================================================
def log_error(e):
    with open(ERROR_LOG, "a") as f:
        f.write(f"{time.strftime('%F %T')},{str(e).replace(',', ';')}\n")


def is_bus_timeout(e):
    """True when an OSError carries ETIMEDOUT (errno 110)."""
    return isinstance(e, OSError) and e.errno == errno_mod.ETIMEDOUT


def i2c_bus_recover(bus_num=1):
    """
    Best-effort I2C bus recovery after ETIMEDOUT.
    Running i2cdetect clocks the bus enough to un-wedge most stuck devices.
    Does NOT guarantee recovery if a device is physically holding SDA low.
    """
    try:
        subprocess.run(
            ["i2cdetect", "-y", str(bus_num)],
            timeout=5,
            capture_output=True,
        )
    except Exception as e:
        log_error(f"i2c_bus_recover failed: {e}")


def safe_read(fn, n):
    """Call fn(), return n-tuple of values or n-tuple of None on any exception."""
    try:
        val = fn()
        if isinstance(val, (tuple, list)):
            return tuple(val)
        return (val,)
    except Exception as e:
        log_error(e)
        if is_bus_timeout(e):
            i2c_bus_recover()
        return (None,) * n


# =========================================================
# SHT30
# =========================================================
class SHT30:
    ADDR = 0x44
    CMD  = [0x2C, 0x06]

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

    def probe(self):
        try:
            self.bus.write_i2c_block_data(self.ADDR, self.CMD[0], [self.CMD[1]])
            return True
        except Exception:
            return False

    def read(self):
        self.bus.write_i2c_block_data(self.ADDR, self.CMD[0], [self.CMD[1]])
        time.sleep(0.02)
        d = self.bus.read_i2c_block_data(self.ADDR, 0, 6)
        if self._crc(d[0:2]) != d[2] or self._crc(d[3:5]) != d[5]:
            raise RuntimeError("SHT30 CRC failed")
        t_raw = (d[0] << 8) | d[1]
        h_raw = (d[3] << 8) | d[4]
        temp  = -45 + 175 * (t_raw / 65535)
        hum   = 100 * (h_raw / 65535)
        return temp, hum


# =========================================================
# BME280
# =========================================================
class BME280:
    ADDRS = [0x76, 0x77]

    def __init__(self, bus):
        self.bus    = bus
        self.addr   = self._detect()
        self.cal    = self._read_cal()
        self.bus.write_byte_data(self.addr, 0xF2, 0x01)
        self.bus.write_byte_data(self.addr, 0xF4, 0x27)
        self.t_fine = 0

    def _detect(self):
        for a in self.ADDRS:
            try:
                if self.bus.read_byte_data(a, 0xD0) == 0x60:
                    return a
            except Exception:
                pass
        raise RuntimeError("BME280 not found")

    def probe(self):
        try:
            return self.bus.read_byte_data(self.addr, 0xD0) == 0x60
        except Exception:
            return False

    def _read_cal(self):
        d1  = self.bus.read_i2c_block_data(self.addr, 0x88, 24)
        d2  = self.bus.read_i2c_block_data(self.addr, 0xA1, 1)
        d3  = self.bus.read_i2c_block_data(self.addr, 0xE1, 7)
        buf = bytes(d1 + d2 + d3)
        c   = {}
        c["T1"], c["T2"], c["T3"] = struct.unpack_from("<Hhh", buf, 0)
        (c["P1"], c["P2"], c["P3"], c["P4"], c["P5"],
         c["P6"], c["P7"], c["P8"], c["P9"]) = struct.unpack_from("<Hhhhhhhhh", buf, 6)
        c["H1"] = buf[24]
        e        = buf[25:]
        c["H2"], c["H3"] = struct.unpack_from("<hB", e, 0)
        c["H4"] = (e[3] << 4) | (e[4] & 0x0F)
        c["H5"] = (e[5] << 4) | (e[4] >> 4)
        c["H6"] = struct.unpack_from("<b", e, 6)[0]
        return c

    def read(self):
        data  = self.bus.read_i2c_block_data(self.addr, 0xF7, 8)
        adc_p = (data[0] << 12) | (data[1] << 4) | (data[2] >> 4)
        adc_t = (data[3] << 12) | (data[4] << 4) | (data[5] >> 4)
        adc_h = (data[6] << 8) | data[7]
        c = self.cal

        var1 = (((adc_t >> 3) - (c["T1"] << 1)) * c["T2"]) >> 11
        var2 = (((((adc_t >> 4) - c["T1"]) * ((adc_t >> 4) - c["T1"])) >> 12) * c["T3"]) >> 14
        self.t_fine = var1 + var2
        T    = ((self.t_fine * 5 + 128) >> 8) / 100.0

        var1 = self.t_fine - 128000
        var2 = var1 * var1 * c["P6"]
        var2 += (var1 * c["P5"]) << 17
        var2 += c["P4"] << 35
        var1 = ((var1 * var1 * c["P3"]) >> 8) + ((var1 * c["P2"]) << 12)
        var1 = (((1 << 47) + var1) * c["P1"]) >> 33
        p    = 1048576 - adc_p
        p    = (((p << 31) - var2) * 3125) // var1
        var1 = (c["P9"] * (p >> 13) * (p >> 13)) >> 25
        var2 = (c["P8"] * p) >> 19
        p    = ((p + var1 + var2) >> 8) + (c["P7"] << 4)
        pressure = p / 25600.0

        h = self.t_fine - 76800
        h = (((((adc_h << 14) - (c["H4"] << 20) - (c["H5"] * h)) + 16384) >> 15) *
             (((((((h * c["H6"]) >> 10) * (((h * c["H3"]) >> 11) + 32768)) >> 10) + 2097152) *
               c["H2"] + 8192) >> 14))
        h = h - (((((h >> 15) * (h >> 15)) >> 7) * c["H1"]) >> 4)
        h = max(0, min(h, 419430400))
        humidity = (h >> 12) / 1024.0

        return T, pressure, humidity


# =========================================================
# TippingBucket
# =========================================================
class TippingBucket:
    def __init__(self, pi, tip_pin, tip_mm=0.2794, debounce=0.5):
        self.tip_mm        = tip_mm
        self.tips          = 0
        self.last_tip_time = 0
        self.pi            = pi
        self.debounce      = debounce
        pi.set_mode(tip_pin, pigpio.INPUT)
        pi.set_pull_up_down(tip_pin, pigpio.PUD_UP)
        pi.callback(tip_pin, pigpio.FALLING_EDGE, self._callback)

    def _callback(self, gpio, level, tick):
        now = time.time()
        if now - self.last_tip_time > self.debounce:
            self.tips         += 1
            self.last_tip_time = now

    def read(self):
        rain      = self.tips * self.tip_mm
        self.tips = 0
        return rain


# =========================================================
# Anemometer
# =========================================================
class Anemometer:
    def __init__(self, pi, wind_pin, kmh_per_hz=2.4):
        self.kmh_per_hz = kmh_per_hz
        self.wind_count = 0
        self.pi         = pi
        pi.set_mode(wind_pin, pigpio.INPUT)
        pi.set_pull_up_down(wind_pin, pigpio.PUD_UP)
        pi.callback(wind_pin, pigpio.RISING_EDGE, self._callback)

    def _callback(self, gpio, level, tick):
        self.wind_count += 1

    def read(self, interval_s):
        # interval_s MUST be the real elapsed time since the previous read.
        # The main loop is longer than INTERVAL (the SPS30 blocking read can
        # add up to ~3 s), so dividing by a constant inflated speed ~40-60%.
        if interval_s <= 0:
            interval_s = 1e-6
        freq            = self.wind_count / interval_s
        speed           = freq * self.kmh_per_hz
        self.wind_count = 0
        return speed, speed   # gust == avg speed over interval


# =========================================================
# CalibratedWindVane
# =========================================================
class CalibratedWindVane:
    DEFAULT_TABLE = {
        2.84: 0.0,   2.07: 22.5,  2.00: 45.0,  0.52: 67.5,
        0.57: 90.0,  0.41: 112.5, 1.04: 135.0, 0.75: 157.5,
        1.47: 180.0, 1.30: 202.5, 2.51: 225.0, 2.44: 247.5,
        3.12: 270.0, 2.92: 292.5, 3.03: 315.0, 2.67: 337.5,
    }

    def __init__(self, channel, table=None, samples=7, hysteresis=0.08):
        self.channel    = channel
        self.samples    = samples
        self.hysteresis = hysteresis
        self.table      = table or self.DEFAULT_TABLE
        self._sorted    = sorted(self.table.items())
        self._voltages  = [v for v, _ in self._sorted]
        self._last_voltage   = None
        self._last_direction = None

    def _median_voltage(self):
        vals = [self.channel.voltage for _ in range(self.samples)]
        return median(vals)

    def _nearest(self, voltage):
        pos = bisect.bisect_left(self._voltages, voltage)
        if pos == 0:
            return self._sorted[0]
        if pos == len(self._voltages):
            return self._sorted[-1]
        before, after = self._sorted[pos - 1], self._sorted[pos]
        return before if abs(voltage - before[0]) <= abs(voltage - after[0]) else after

    def read(self):
        v = self._median_voltage()
        if self._last_voltage is None or abs(v - self._last_voltage) >= self.hysteresis:
            volt, deg = self._nearest(v)
            self._last_voltage, self._last_direction = volt, deg
        return self._last_direction


# =========================================================
# ALS-MPM-2F
# =========================================================
class ALSMPM2F:
    def __init__(self, channel, vref=3.3):
        self.channel = channel
        self.vref    = vref

    def read(self):
        v = self.channel.voltage
        if v is None:
            raise RuntimeError("ALS-MPM-2F read returned None")
        return v


# =========================================================
# SPS30  (on isolated bus SPS30_I2C)
# =========================================================
def init_sps():
    """
    Initialise SPS30 on its dedicated i2c-gpio bus.
    Requires in /boot/firmware/config.txt:
        dtoverlay=i2c-gpio,bus=4,i2c_gpio_sda=23,i2c_gpio_scl=24
    """
    i2c_trans = LinuxI2cTransceiver(SPS30_I2C)
    channel   = I2cChannel(
        I2cConnection(i2c_trans),
        slave_address=0x69,
        crc=CrcCalculator(8, 0x31, 0xFF, 0x00),
    )
    sps = Sps30Device(channel)
    try:
        sps.stop_measurement()
    except Exception:
        pass
    sps.start_measurement(OutputFormat(1280))
    return sps


def read_sps(sps, timeout=SPS30_DATA_READY_TIMEOUT):
    """
    Poll data-ready flag with a wall-clock timeout, then read measurements.
    Returns 10-tuple: pm1, pm2.5, pm4, pm10, nc0.5, nc1, nc2.5, nc4, nc10, typ_size
    read_measurement_values_uint16() returns a plain positional tuple on this
    library version — verified by inspection.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if sps.read_data_ready_flag():
                m = sps.read_measurement_values_uint16()
                # m is a plain tuple:
                # (pm1, pm2.5, pm4, pm10, nc0.5, nc1, nc2.5, nc4, nc10, typ_size)
                if len(m) != 10:
                    raise RuntimeError(f"SPS30 unexpected tuple length {len(m)}: {m}")
                return tuple(m)
        except OSError as e:
            raise RuntimeError(f"SPS30 OSError during poll: {e}") from e
        time.sleep(0.1)
    raise RuntimeError("SPS30 data-ready timeout")


# =========================================================
# Database
# =========================================================
SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    ts         TEXT,
    temp       REAL,  press     REAL,  hum       REAL,
    sht_temp   REAL,  sht_hum   REAL,
    als_press  REAL,
    wind_speed REAL,  wind_gust REAL,  wind_dir  REAL,
    rain       REAL,
    pm1        REAL,  pm2_5     REAL,  pm4       REAL,  pm10      REAL,
    nc0_5      REAL,  nc1       REAL,  nc2_5     REAL,  nc4       REAL,  nc10 REAL,
    typ_size   REAL,
    bme_up     INTEGER, sht_up  INTEGER, als_up   INTEGER,
    wind_up    INTEGER, rain_up INTEGER, sps_up   INTEGER
)
"""

# 27 columns:
# ts(1) | temp press hum(3) | sht_temp sht_hum(2) | als_press(1)
# | wind_speed wind_gust wind_dir(3) | rain(1)
# | pm1 pm2_5 pm4 pm10(4) | nc0_5 nc1 nc2_5 nc4 nc10(5) | typ_size(1)
# | bme_up sht_up als_up wind_up rain_up sps_up(6)
# = 1+3+2+1+3+1+4+5+1+6 = 27
INSERT_SQL = "INSERT INTO readings VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"


# =========================================================
# Main
# =========================================================
def main():
    bus = SMBus(I2C_BUS)

    # --- BME280 ---
    bme = None
    try:
        bme = BME280(bus)
    except Exception as e:
        log_error(e)

    # --- SHT30 (no init needed, stateless) ---
    sht = SHT30(bus)

    # --- pigpio ---
    pi = pigpio.pi()
    if not pi.connected:
        raise RuntimeError("Cannot connect to pigpio daemon")

    wr = Anemometer(pi, WIND_PIN)
    tb = TippingBucket(pi, TIP_PIN)

    # --- ADS1115 + wind vane + ALS ---
    wind_vane    = None
    als_pressure = None
    try:
        import board, busio
        from adafruit_ads1x15.ads1115 import ADS1115
        from adafruit_ads1x15.analog_in import AnalogIn
        i2c_ads      = busio.I2C(board.SCL, board.SDA)
        ads          = ADS1115(i2c_ads)
        ads.gain     = 1
        wind_vane    = CalibratedWindVane(AnalogIn(ads, 2))
        als_pressure = ALSMPM2F(AnalogIn(ads, 1))
    except Exception as e:
        log_error(e)

    # --- SPS30 on isolated bus ---
    sps = None
    try:
        sps = init_sps()
    except Exception as e:
        log_error(e)

    # --- DB ---
    conn = sqlite3.connect(
    DB_FILE,
    timeout=20,
    isolation_level=None  # autocommit mode
    )
    cur = conn.cursor()

    # WAL mode prevents reader/writer blocking (critical)
    cur.execute("PRAGMA journal_mode=WAL;")
    cur.execute("PRAGMA synchronous=NORMAL;")
    cur.execute("PRAGMA busy_timeout=20000;")

    cur.execute(SCHEMA)
    conn.commit()

    # -------------------------------------------------------
    # Real-time reference for wind speed: wind_count accumulates since the
    # LAST wind read, not since loop_start, so track that moment separately.
    last_wind_ts = time.time()
    while True:
        loop_start = time.time()
        try:

            # ---- BME280 — re-init if previously failed ----
            if bme is None:
                try:
                    bme = BME280(bus)
                except Exception:
                    pass   # still None; will retry next cycle

            t, p, h = safe_read(bme.read, 3) if bme is not None else (None, None, None)
            bme_up  = 1 if t is not None else 0
            if t is None:
                bme = None   # force re-init next cycle

            # ---- SHT30 ----
            sht_t, sht_h = safe_read(sht.read, 2)
            sht_up = 1 if sht_t is not None else 0

            # ---- ALS / wind vane ----
            als_p    = safe_read(als_pressure.read, 1)[0] if als_pressure else None
            wind_dir = safe_read(wind_vane.read,    1)[0] if wind_vane    else None
            als_up   = 1 if als_p    is not None else 0

            # ---- Anemometer + rain (GPIO counters — always present) ----
            # Use elapsed time since the previous wind read as the interval so
            # the pulse-frequency denominator matches how long the counter ran.
            now_wind     = time.time()
            wind_interval = now_wind - last_wind_ts
            last_wind_ts   = now_wind
            wind_s, gust_s = safe_read(lambda: wr.read(wind_interval), 2)
            rain_mm        = safe_read(tb.read, 1)[0]
            wind_up = 1 if wind_s  is not None else 0
            rain_up = 1 if rain_mm is not None else 0

            # ---- SPS30 — re-init if previously failed ----
            vals   = (None,) * 10
            sps_up = 0

            if sps is None:
                try:
                    sps = init_sps()
                except Exception as e:
                    log_error(e)

            if sps is not None:
                try:
                    vals   = read_sps(sps)
                    sps_up = 1
                except Exception as e:
                    log_error(e)
                    sps = None   # force re-init next cycle

            # ---- Write to DB ----
            try:
                cur.execute(INSERT_SQL, (
                    time.strftime("%F %T"),
                    t, p, h,
                    sht_t, sht_h,
                    als_p,
                    wind_s, gust_s, wind_dir,
                    rain_mm,
                    *vals,
                    bme_up, sht_up, als_up, wind_up, rain_up, sps_up,
                ))
                conn.commit()
            except Exception as e:
                log_error(f"DB WRITE FAILED: {e}")

            print(
                f"BME={t:.2f}C"        if t        is not None else "BME=--",
                f"SHT={sht_t:.2f}C"   if sht_t    is not None else "SHT=--",
                f"Wind={wind_s:.1f}"   if wind_s   is not None else "Wind=--",
                f"Rain={rain_mm:.2f}"  if rain_mm  is not None else "Rain=--",
                f"PM2.5={vals[1]}"     if vals[1]  is not None else "PM2.5=--",
            )

        except Exception:
            log_error(traceback.format_exc())

        elapsed = time.time() - loop_start
        time.sleep(max(0.0, INTERVAL - elapsed))


if __name__ == "__main__":
    main()
