import sensirion_i2c_sht3x
from sensirion_i2c_sht3x import Sht3xTemperature, Sht3xHumidity
import smbus2

# Initialize I2C bus (bus 1 is standard on Raspberry Pi)
I2C_BUS = smbus2.SMBus(1)

# Initialize the driver
sensor = sensirion_i2c_sht3x.Sht3xI2cDevice(I2C_BUS)

# Measure and print data
temperature, humidity = sensor.measure_high_precision()
print(f"Temperature: {temperature.degrees_celsius:.2f} °C, Humidity: {humidity.percent:.2f} %RH")