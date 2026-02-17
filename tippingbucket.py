import pigpio
import time

# -----------------------
# Config
# -----------------------
PIN = 6               # BCM pin for tipping bucket
TIP_MM = 0.254        # Rain per tip in mm
DEBOUNCE_SEC = 0.2    # 200 ms debounce

# -----------------------
# State
# -----------------------
tips = 0
last_tip_time = 0

# -----------------------
# Pigpio setup
# -----------------------
pi = pigpio.pi()
if not pi.connected:
    raise RuntimeError("Pigpio daemon not running! Run: sudo pigpiod")

pi.set_mode(PIN, pigpio.INPUT)
pi.set_pull_up_down(PIN, pigpio.PUD_UP)

# -----------------------
# Callback for falling edges
# -----------------------
def tip_callback(gpio, level, tick):
    global tips, last_tip_time
    if level == 0:  # falling edge (tip)
        now = time.time()
        if now - last_tip_time > DEBOUNCE_SEC:
            tips += 1
            print(f"Tip #{tips}  Rain = {tips * TIP_MM:.3f} mm")
            last_tip_time = now

cb = pi.callback(PIN, pigpio.FALLING_EDGE, tip_callback)

# -----------------------
# Keep script running
# -----------------------
print("Waiting for rain tips... Ctrl+C to stop")
try:
    while True:
        time.sleep(1)  # just sleep, pigpio handles interrupts

except KeyboardInterrupt:
    pass

finally:
    cb.cancel()
    pi.stop()