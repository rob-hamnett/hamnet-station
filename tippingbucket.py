import RPi.GPIO as GPIO
import time

PIN = 6
TIP_MM = 0.254

GPIO.setmode(GPIO.BCM)
GPIO.setup(PIN, GPIO.IN)   # external pull-up only

tips = 0
last_state = GPIO.input(PIN)
last_tip_time = 0

DEBOUNCE = 0.2
POLL = 0.005

print("Polling for tips...")

try:
    while True:
        state = GPIO.input(PIN)
        now = time.time()

        if last_state == 1 and state == 0:
            if now - last_tip_time > DEBOUNCE:
                tips += 1
                print(f"Tip #{tips}  Rain = {tips * TIP_MM:.3f} mm")
                last_tip_time = now

        last_state = state
        time.sleep(POLL)

except KeyboardInterrupt:
    GPIO.cleanup()