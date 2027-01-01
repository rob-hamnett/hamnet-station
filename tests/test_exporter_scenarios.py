#!/usr/bin/env python3
"""Offline simulation of exporter.py's loop. One scenario per process:
  export_sim.py clean | nullsps | dbfail
"""
import sys, time, os, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(tempfile.gettempdir())

import exporter

exporter.POLL_INTERVAL = 0
exporter.start_http_server = lambda port: None

COLS = 27
IDX = dict(zip(
    ["ts","bme_t","bme_p","bme_h","sht_t","sht_h","als_v","wind_s","gust_s",
     "dir_s","rain_mm","pm1","pm2_5","pm4","pm10","nc0_5","nc1","nc2_5","nc4",
     "nc10","typ_size","bme_up","sht_up","als_up","wind_up","rain_up","sps_up"],
    range(COLS)))

def mkrow(**kw):
    row = [None] * COLS
    for k, v in kw.items():
        row[IDX[k]] = v
    return tuple(row)

class FakeCursor:
    def __init__(self, rows, fail): self._rows, self._fail, self._i = list(rows), fail, 0
    def execute(self, *a):
        if self._fail: raise OSError("disk I/O error")
        return self
    def fetchone(self):
        if self._i < len(self._rows):
            r = self._rows[self._i]; self._i += 1; return r
        return None

class FakeConn:
    def __init__(self, rows, fail=False): self._c = FakeCursor(rows, fail)
    def cursor(self): return self._c

class Stop(Exception): pass

def run(rows, fail=False, extra_iters=1):
    exporter.sqlite3.connect = lambda *a, **k: FakeConn(rows, fail)
    n = {"i": 0}
    target = len(rows) + extra_iters
    def fake_sleep(*_):
        n["i"] += 1
        if n["i"] > target: raise Stop()
    exporter.time.sleep = fake_sleep
    try:
        exporter.main()
    except Stop:
        pass
    return n["i"]

def gv(gauge, *labels): return gauge.labels(*labels)._value.get()

scenario = sys.argv[1]
ok = True

if scenario == "clean":
    run([mkrow(ts=1.0, bme_t=20.0, bme_p=1010.0, bme_h=50.0, sht_t=21.0,
               sht_h=55.0, als_v=3.3, wind_s=10.0, gust_s=15.0, dir_s=180.0,
               rain_mm=0.0, pm1=1.0, pm2_5=2.0, pm4=3.0, pm10=4.0,
               nc0_5=1.0, nc1=2.0, nc2_5=3.0, nc4=4.0, nc10=5.0, typ_size=0.5,
               bme_up=1, sht_up=1, als_up=1, wind_up=1, rain_up=1, sps_up=1)])
    up = exporter.exporter_up._value.get()
    errs = exporter.exporter_errors._value.get()
    print(f"exporter_up={up} errors={errs} temp={gv(exporter.temp_c, *exporter.SENSOR_LABELS['bme280'])}")
    ok = up == 1 and errs == 0

elif scenario == "nullsps":
    # THE CASCADE BUG: sps30 columns NULL (sensor timed out upstream)
    run([mkrow(ts=2.0, bme_t=20.0, bme_h=50.0, sht_t=21.0, als_v=3.3,
               wind_s=10.0, gust_s=15.0, dir_s=180.0, rain_mm=0.0,
               pm1=None, pm2_5=None, pm4=None, pm10=None,
               nc0_5=None, nc1=None, nc2_5=None, nc4=None, nc10=None, typ_size=None,
               bme_up=1, sht_up=1, als_up=1, wind_up=1, rain_up=1, sps_up=0)])
    up = exporter.exporter_up._value.get()
    errs = exporter.exporter_errors._value.get()
    t = gv(exporter.temp_c, *exporter.SENSOR_LABELS["bme280"])
    spm = gv(exporter.pm, *exporter.SENSOR_LABELS["sps30"], "2.5")
    sup_bme = gv(exporter.sensor_up, *exporter.SENSOR_LABELS["bme280"])
    sup_tb = gv(exporter.sensor_up, *exporter.SENSOR_LABELS["tippingbucket"])
    print(f"exporter_up={up} errors={errs} temp={t} sps_pm25={spm} "
          f"sensor_up(bme)={sup_bme} sensor_up(tippingbucket)={sup_tb}")
    ok = (up == 1 and errs == 0 and t == 20.0
          and spm != spm  # NaN
          and sup_bme == 1 and sup_tb == 1)  # no cascade: later metrics still updated

elif scenario == "dbfail":
    run([], fail=True, extra_iters=2)
    up = exporter.exporter_up._value.get()
    errs = exporter.exporter_errors._value.get()
    print(f"exporter_up={up} errors={errs}")
    ok = up == 0 and errs >= 1

print("PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
