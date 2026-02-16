import RPi.GPIO as GPIO
import time
import math
import statistics

PIN = 5
ADJUSTMENT = 1.18
radius_cm = 9.0
wind_interval = 5
BOUNCE_MS = 20     # debounce for reed switch

wind_count = 0
store_speeds = []

GPIO.setmode(GPIO.BCM)
GPIO.setup(PIN, GPIO.IN, pull_up_down=GPIO.PUD_UP)   # use your external pull-up


# called automatically on every pulse
def spin(channel):
    global wind_count
    wind_count += 1


def calculate_speed(count, time_sec):
    circumference_cm = 2 * math.pi * radius_cm
    rotations = count / 2.0   # two pulses per rev
    dist_km = (circumference_cm * rotations) / 100000
    return (dist_km / time_sec) * 3600 * ADJUSTMENT


# attach interrupt
GPIO.add_event_detect(
    PIN,
    GPIO.BOTH,
    # callback=spin,
    # bouncetime=BOUNCE_MS
)
print(GPIO.event_detected(PIN))


try:
    while True:
        start_count = wind_count
        time.sleep(wind_interval)

        count = wind_count - start_count
        speed = calculate_speed(count, wind_interval)

        store_speeds.append(speed)

        gust = max(store_speeds)
        avg = statistics.mean(store_speeds)

        print(f"{avg:.2f} km/h   gust {gust:.2f}")

except KeyboardInterrupt:
    GPIO.cleanup()