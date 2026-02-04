from gpiozero import Button
from signal import pause

wind_speed_sensor = Button(5, pull_up=True, bounce_time=0.01)

wind_count = 0

def spin():
    global wind_count
    wind_count += 1
    print("spin", wind_count)

wind_speed_sensor.when_pressed = spin

pause()
