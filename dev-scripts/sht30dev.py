from smbus2 import SMBus
import time

# SHT30 I2C address (0x44 or 0x45)
ADDR = 0x44
CMD_HIGHREP = [0x2C, 0x06]  # high repeatability measure

with SMBus(1) as bus:
    # trigger measurement
    bus.write_i2c_block_data(ADDR, CMD_HIGHREP[0], [CMD_HIGHREP[1]])
    time.sleep(0.015)  # wait 15 ms

    # read 6 bytes: temp MSB, temp LSB, temp CRC, hum MSB, hum LSB, hum CRC
    data = bus.read_i2c_block_data(ADDR, 0, 6)

# parse raw
temp_raw = data[0] << 8 | data[1]
hum_raw = data[3] << 8 | data[4]

temp_c = -45 + (175 * (temp_raw / 65535))
hum = 100 * (hum_raw / 65535)

print(f"{temp_c:.2f} °C, {hum:.2f} %RH")
