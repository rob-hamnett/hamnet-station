from gpiozero import Button
from signal import pause

tipping_bucket = Button(6, pull_up=True, bounce_time=0.01)

tip_count = 0

def tip():
    global tip_count
    tip_count += 1
    print("tip ", wind_count)

tipping_bucket.when_pressed = tip

pause()
