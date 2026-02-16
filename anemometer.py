import pigpio
import time
import math
import statistics

# -----------------------
# Config
# -----------------------
PIN = 5                 # BCM number
ADJUSTMENT = 1.18
radius_cm = 9.0
wind_interval = 5        # seconds
DEBOUNCE_SEC = 0.02      # 20 ms

# -----------------------
# State
# -----------------------
wind_count = 0
last_edge_time = 0
store_speeds = []

# -----------------------
# Helpers
# -----------------------
def calculate_speed(count, seconds):
    circumference_cm = 2 * math.pi * radius_cm
    rotations = count / 2.0
    dist_km = (circumference_cm * rotations) / 100000
    return (dist_km / seconds) * 3600 * ADJUSTMENT

# -----------------------
# Pigpio setup
# -----------------------
pi = pigpio.pi()
if not pi.connected:
    raise RuntimeError("Pigpio daemon not running! Run: sudo pigpiod")

pi.set_mode(PIN, pigpio.INPUT)
pi.set_pull_up_down(PIN, pigpio.PUD_UP)

# Callback for falling edges with software debounce
def spin(gpio, level, tick):
    global wind_count, last_edge_time
    if level == 0:  # falling edge
        now = time.time()
        if now - last_edge_time > DEBOUNCE_SEC:
            wind_count += 1
            last_edge_time = now

cb = pi.callback(PIN, pigpio.FALLING_EDGE, spin)

# -----------------------
# Main loop
# -----------------------
print("Wind monitor running... Ctrl+C to stop")
interval_start = time.time()

try:
    while True:
        time.sleep(0.1)
        now = time.time()
        if now - interval_start >= wind_interval:
            count = wind_count
            speed = calculate_speed(count, wind_interval)
            store_speeds.append(speed)

            gust = max(store_speeds)
            avg = statistics.mean(store_speeds)

            print(f"{avg:.2f} km/h   gust {gust:.2f}")

            wind_count = 0
            interval_start = now

except KeyboardInterrupt:
    pass

finally:
    cb.cancel()
    pi.stop()
    