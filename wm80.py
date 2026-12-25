#!/usr/bin/env python3
"""wm80 - Linux configuration tool for the Deltaco Gaming WM80 mouse.

A port of the Windows "Deltaco_Gaming_WM80 V2" driver. The protocol was
recovered from the original binary: every setting is a 33-byte HID feature
report (report ID 0x0C) sent to the vendor interface of the USB cable
(248a:5b2e) or the 2.4 GHz receiver (248a:5b2f). Bluetooth does not expose
this interface, so it cannot be configured over Bluetooth.

Packet layout (index 0 is the report ID):
    [0]=0x0C [1]=0x01 [2]=cmd [3]=0x00 [4]=seq [5]=1 write / 0 read
    [6]=payload length [7..32]=payload
"""
import argparse
import fcntl
import glob
import os
import sys
import time

VID = 0x248A
PIDS = {0x5B2E: "USB cable", 0x5B2F: "2.4G receiver"}
REPORT_ID = 0x0C
REPORT_LEN = 33

# ---- linux/hidraw.h ioctls ------------------------------------------------


def _iowr(nr, size):
    return (3 << 30) | (size << 16) | (ord("H") << 8) | nr


def HIDIOCSFEATURE(n):
    return _iowr(0x06, n)


def HIDIOCGFEATURE(n):
    return _iowr(0x07, n)


# ---- protocol --------------------------------------------------------------
CMD_KEY = 0x04
CMD_DPI = 0x05
CMD_DPI_COLOR = 0x06
CMD_POLLING = 0x07
CMD_LIGHTING = 0x08
CMD_LIFTOFF = 0x09
CMD_DEBOUNCE = 0x0A
CMD_POWER = 0x0B
CMD_POWER2 = 0x0C
CMD_RESET = 0x0F
CMD_STATUS = 0x20

# status byte 13 -> PixArt sensor. The Windows driver falls back to its
# built-in default (PAW3212) when the byte is not recognised.
SENSOR_IDS = {0x04: 0x3104, 0x25: 0x3325, 0x27: 0x3327, 0x12: 0x3212,
              0x35: 0x3335, 0x60: 0x3360, 0x70: 0x3370, 0x89: 0x3389,
              0x95: 0x3395, 0x99: 0x3399}
DEFAULT_SENSOR = 0x3212

MAX_DPI_LEVELS = 5
POLLING = {125: 8, 250: 4, 500: 2, 1000: 1}      # Hz -> report interval (ms)

# Physical buttons in device slot order. The Windows driver swaps its
# profile entries 3/4 when sending, so slot 3 is the "back" button.
BUTTONS = ["left", "right", "middle", "back", "forward", "dpi", "top"]
DEFAULT_KEYS = ["left", "right", "middle", "back", "forward", "dpi-loop",
                "switch-0x60-03"]

# Button functions: name -> 3-byte code.
# Confirmed from the driver's menu tables (0x61d4cf..0x61d50b).
KEYCODES = {
    "left":        (0x10, 0x01, 0x00),
    "right":       (0x10, 0x02, 0x00),
    "middle":      (0x10, 0x04, 0x00),
    "back":        (0x10, 0x08, 0x00),
    "forward":     (0x10, 0x10, 0x00),
    "triple-click": (0x30, 0x32, 0x03),
    "disable":     (0x00, 0x00, 0x00),
    "dpi-loop":    (0x40, 0x01, 0x00),      # factory default of the DPI button
    "switch-0x60-03": (0x60, 0x03, 0x00),   # factory default of the top button
    "switch-0x60-04": (0x60, 0x04, 0x00),   # "Switch effect" menu entry
}
# Multimedia submenu: type 0x50, code 1..11 in menu order (names follow the
# order of the driver's language file and are not verified on hardware).
for i, n in enumerate(["media-select", "prev-track", "next-track", "stop",
                       "play-pause", "mute", "volume-up", "volume-down",
                       "mail", "calculator", "my-computer"], 1):
    KEYCODES[n] = (0x50, i, 0x00)

# Lighting effects (index = mode byte). Names are inferred from the driver
# (mode 1 is "Colorful Streaming" in the factory profile) - see README.
LIGHT_MODES = {
    0: "off", 1: "streaming", 2: "breathing", 3: "steady", 4: "neon",
    5: "tail", 6: "colorful-steady", 7: "flicker", 8: "tailing", 9: "wave",
}

# sensor -> (code of first entry, [DPI values]); code increases by 1 per entry.
# Extracted by emulating the Windows driver's table builder (FUN_00408680).
DPI_TABLES = {
    0x3104: (0, [100, 200, 300, 400, 500, 600, 700, 800, 900, 1000, 1100, 1200, 1300,
            1400, 1500, 1600, 1700, 1800, 1900, 2000, 2100, 2200, 2300, 2400,
            2500, 2600, 2700, 2800, 2900, 3000, 3100, 3200, 3300, 3400, 3500,
            3600, 3700, 3800, 3900, 4000, 4500, 4800, 5500, 6000, 6500, 7000,
            7500, 8000]),
    0x3325: (1, [200, 300, 400, 500, 600, 700, 800, 900, 1000, 1100, 1200, 1300,
            1400, 1500, 1600, 1700, 1800, 1900, 2000, 2100, 2200, 2300, 2400,
            2500, 2600, 2700, 2800, 2900, 3000, 3100, 3200, 3300, 3400, 3500,
            3600, 3700, 3800, 3900, 4000, 4100, 4200, 4300, 4400, 4500, 4600,
            4700, 4800, 4900, 5000, 5500, 6000, 6400, 7000, 7500, 8000, 8500,
            9000, 9500, 10000]),
    0x3327: (1, [200, 300, 400, 500, 600, 700, 800, 900, 1000, 1100, 1200, 1300,
            1400, 1500, 1600, 1700, 1800, 1900, 2000, 2100, 2200, 2300, 2400,
            2500, 2600, 2700, 2800, 2900, 3000, 3100, 3200, 3300, 3400, 3500,
            3600, 3700, 3800, 3900, 4000, 4100, 4200, 4300, 4400, 4500, 4600,
            4700, 4800, 4900, 5000, 5100, 5200, 5300, 5400, 5500, 5600, 5700,
            5800, 5900, 6000, 6100, 6200, 6500, 7000, 7500, 8000, 8500, 9000,
            9500, 10000, 10500, 11000, 11500, 12000, 12400]),
    0x3212: (1, [200, 300, 400, 500, 600, 700, 800, 900, 1000, 1100, 1200, 1300,
            1400, 1500, 1600, 1700, 1800, 1900, 2000, 2100, 2200, 2300, 2400,
            3000, 3100, 3200, 3300, 3400, 3500, 3600, 3700, 3800, 3900, 4000,
            4100, 4200, 4300, 4400, 4500, 4600, 4700, 4800]),
    0x3335: (0, [100, 200, 300, 400, 500, 600, 700, 800, 900, 1000, 1100, 1200, 1300,
            1400, 1500, 1600, 1700, 1800, 1900, 2000, 2100, 2200, 2300, 2400,
            2500, 2600, 2700, 2800, 2900, 3000, 3100, 3200, 3300, 3400, 3500,
            3600, 3700, 3800, 3900, 4000, 4100, 4200, 4300, 4400, 4500, 4600,
            4700, 4800, 4900, 5000, 5100, 5200, 5300, 5400, 5500, 5600, 5700,
            5800, 5900, 6000, 6100, 6200, 6300, 6400, 6500, 6600, 6700, 6800,
            6900, 7000, 7100, 7200, 7300, 7400, 7500, 7600, 7700, 7800, 7900,
            8000, 8100, 8200, 8300, 8400, 8500, 8600, 8700, 8800, 8900, 9000,
            9100, 9200, 9300, 9400, 9500, 9600, 9700, 9800, 9900, 10000, 10100,
            10200, 10300, 10400, 10500, 10600, 10700, 10800, 10900, 11000, 11100,
            11200, 11300, 11400, 11500, 11600, 11700, 11800, 11900, 12000, 12100,
            12200, 12300, 12400, 12500, 12600, 12700, 12800, 12900, 13000, 13100,
            13200, 13300, 13400, 13500, 13600, 13700, 13800, 13900, 14000, 14100,
            14200, 14300, 14400, 14500, 14600, 14700, 14800, 14900, 15000, 15100,
            15200, 15300, 15400, 15500, 15600, 15700, 15800, 15900, 16000]),
    0x3360: (0, [100, 200, 300, 400, 500, 600, 700, 800, 900, 1000, 1100, 1200, 1300,
            1400, 1500, 1600, 1700, 1800, 1900, 2000, 2100, 2200, 2300, 2400,
            2500, 2600, 2700, 2800, 2900, 3000, 3100, 3200, 3300, 3400, 3500,
            3600, 3700, 3800, 3900, 4000, 4100, 4200, 4300, 4400, 4500, 4600,
            4700, 4800, 4900, 5000, 5100, 5200, 5300, 5400, 5500, 5600, 5700,
            5800, 5900, 6000, 6100, 6200, 6300, 6400, 6500, 6600, 6700, 6800,
            6900, 7000, 7100, 7200, 7300, 7400, 7500, 7600, 7700, 7800, 7900,
            8000, 8100, 8200, 8300, 8400, 8500, 8600, 8700, 8800, 8900, 9000,
            9100, 9200, 9300, 9400, 9500, 9600, 9700, 9800, 9900, 10000, 10100,
            10200, 10300, 10400, 10500, 10600, 10700, 10800, 10900, 11000, 11100,
            11200, 11300, 11400, 11500, 11600, 11700, 11800, 11900, 12000, 24000]),
    0x3370: (0, [50, 100, 150, 200, 250, 300, 350, 400, 450, 500, 550, 600, 650, 700,
            750, 800, 850, 900, 950, 1000, 1050, 1100, 1150, 1200, 1250, 1300,
            1350, 1400, 1450, 1500, 1550, 1600, 1650, 1700, 1750, 1800, 1850,
            1900, 1950, 2000, 2050, 2100, 2150, 2200, 2250, 2300, 2350, 2400,
            2450, 2500, 2550, 2600, 2650, 2700, 2750, 2800, 2850, 2900, 2950,
            3000, 3050, 3100, 3150, 3200, 3250, 3300, 3350, 3400, 3450, 3500,
            3550, 3600, 3650, 3700, 3750, 3800, 3850, 3900, 3950, 4000, 4050,
            4100, 4150, 4200, 4250, 4300, 4350, 4400, 4450, 4500, 4550, 4600,
            4650, 4700, 4750, 4800, 4850, 4900, 4950, 5000, 5050, 5100, 5150,
            5200, 5250, 5300, 5350, 5400, 5450, 5500, 5550, 5600, 5650, 5700,
            5750, 5800, 5850, 5900, 5950, 6000, 6050, 6100, 6150, 6200, 6250,
            6300, 6350, 6400, 6450, 6500, 6550, 6600, 6650, 6700, 6750, 6800,
            6850, 6900, 6950, 7000, 7050, 7100, 7150, 7200, 7250, 7300, 7350,
            7400, 7450, 7500, 7550, 7600, 7650, 7700, 7750, 7800, 7850, 7900,
            7950, 8000, 8050, 8100, 8150, 8200, 8250, 8300, 8350, 8400, 8450,
            8500, 8550, 8600, 8650, 8700, 8750, 8800, 8850, 8900, 8950, 9000,
            9050, 9100, 9150, 9200, 9250, 9300, 9350, 9400, 9450, 9500, 9550,
            9600, 9650, 9700, 9750, 9800, 9850, 9900, 9950, 10000, 10100, 10200,
            10300, 10400, 10500, 10600, 10700, 10800, 10900, 11000, 11100, 11200,
            11300, 11400, 11500, 11600, 11700, 11800, 11900, 12000, 12100, 12200,
            12300, 12400, 12500, 12600, 12700, 12800, 12900, 13000, 13100, 13200,
            13300, 13400, 13500, 13600, 13700, 13800, 13900, 14000, 14100, 14200,
            14300, 14400, 14500, 14600, 14700, 14800, 14900, 15000, 15100, 15200,
            15300, 15400, 15500, 15600, 15700, 15800, 15900, 16000, 16100, 16200,
            16300, 16400, 16500, 16600, 16700, 16800, 16900, 17000, 17100, 17200,
            17300, 17400, 17500, 17600, 17700, 17800, 17900, 18000, 18100, 18200,
            18300, 18400, 18500, 18600, 18700, 18800, 18900, 19000]),
    0x3389: (0, [100, 200, 300, 400, 500, 600, 700, 800, 900, 1000, 1100, 1200, 1300,
            1400, 1500, 1600, 1700, 1800, 1900, 2000, 2100, 2200, 2300, 2400,
            2500, 2600, 2700, 2800, 2900, 3000, 3100, 3200, 3300, 3400, 3500,
            3600, 3700, 3800, 3900, 4000, 4100, 4200, 4300, 4400, 4500, 4600,
            4700, 4800, 4900, 5000, 5100, 5200, 5300, 5400, 5500, 5600, 5700,
            5800, 5900, 6000, 6100, 6200, 6300, 6400, 6500, 6600, 6700, 6800,
            6900, 7000, 7100, 7200, 7300, 7400, 7500, 7600, 7700, 7800, 7900,
            8000, 8100, 8200, 8300, 8400, 8500, 8600, 8700, 8800, 8900, 9000,
            9100, 9200, 9300, 9400, 9500, 9600, 9700, 9800, 9900, 10000, 10100,
            10200, 10300, 10400, 10500, 10600, 10700, 10800, 10900, 11000, 11100,
            11200, 11300, 11400, 11500, 11600, 11700, 11800, 11900, 12000, 12100,
            12200, 12300, 12400, 12500, 12600, 12700, 12800, 12900, 13000, 13100,
            13200, 13300, 13400, 13500, 13600, 13700, 13800, 13900, 14000, 14100,
            14200, 14300, 14400, 14500, 14600, 14700, 14800, 14900, 15000, 15100,
            15200, 15300, 15400, 15500, 15600, 15700, 15800, 15900, 16000]),
    0x3395: (0, [50, 100, 150, 200, 250, 300, 350, 400, 450, 500, 550, 600, 650, 700,
            750, 800, 850, 900, 950, 1000, 1050, 1100, 1150, 1200, 1250, 1300,
            1350, 1400, 1450, 1500, 1550, 1600, 1650, 1700, 1750, 1800, 1850,
            1900, 1950, 2000, 2050, 2100, 2150, 2200, 2250, 2300, 2350, 2400,
            2450, 2500, 2550, 2600, 2650, 2700, 2750, 2800, 2850, 2900, 2950,
            3000, 3050, 3100, 3150, 3200, 3250, 3300, 3350, 3400, 3450, 3500,
            3550, 3600, 3650, 3700, 3750, 3800, 3850, 3900, 3950, 4000, 4050,
            4100, 4150, 4200, 4250, 4300, 4350, 4400, 4450, 4500, 4550, 4600,
            4650, 4700, 4750, 4800, 4850, 4900, 4950, 5000, 5050, 5100, 5150,
            5200, 5250, 5300, 5350, 5400, 5450, 5500, 5550, 5600, 5650, 5700,
            5750, 5800, 5850, 5900, 5950, 6000, 6050, 6100, 6150, 6200, 6250,
            6300, 6350, 6400, 6450, 6500, 6550, 6600, 6650, 6700, 6750, 6800,
            6850, 6900, 6950, 7000, 7050, 7100, 7150, 7200, 7250, 7300, 7350,
            7400, 7450, 7500, 7550, 7600, 7650, 7700, 7750, 7800, 7850, 7900,
            7950, 8000, 8050, 8100, 8150, 8200, 8250, 8300, 8350, 8400, 8450,
            8500, 8550, 8600, 8650, 8700, 8750, 8800, 8850, 8900, 8950, 9000,
            9050, 9100, 9150, 9200, 9250, 9300, 9350, 9400, 9450, 9500, 9550,
            9600, 9650, 9700, 9750, 9800, 9850, 9900, 9950, 10000, 10050, 10100,
            10150, 10200, 10250, 10300, 10350, 10400, 10450, 10500, 10550, 10600,
            10650, 10700, 10750, 10800, 10850, 10900, 10950, 11000, 11050, 11100,
            11150, 11200, 11250, 11300, 11350, 11400, 11450, 11500, 11550, 11600,
            11650, 11700, 11750, 11800, 11850, 11900, 11950, 12000, 12050, 12100,
            12150, 12200, 12250, 12300, 12350, 12400, 12450, 12500, 12550, 12600,
            12650, 12700, 12750, 12800, 12850, 12900, 12950, 13000, 13050, 13100,
            13150, 13200, 13250, 13300, 13350, 13400, 13450, 13500, 13550, 13600,
            13650, 13700, 13750, 13800, 13850, 13900, 13950, 14000, 14050, 14100,
            14150, 14200, 14250, 14300, 14350, 14400, 14450, 14500, 14550, 14600,
            14650, 14700, 14750, 14800, 14850, 14900, 14950, 15000, 15050, 15100,
            15150, 15200, 15250, 15300, 15350, 15400, 15450, 15500, 15550, 15600,
            15650, 15700, 15750, 15800, 15850, 15900, 15950, 16000, 16050, 16100,
            16150, 16200, 16250, 16300, 16350, 16400, 16450, 16500, 16550, 16600,
            16650, 16700, 16750, 16800, 16850, 16900, 16950, 17000, 17050, 17100,
            17150, 17200, 17250, 17300, 17350, 17400, 17450, 17500, 17550, 17600,
            17650, 17700, 17750, 17800, 17850, 17900, 17950, 18000, 18050, 18100,
            18150, 18200, 18250, 18300, 18350, 18400, 18450, 18500, 18550, 18600,
            18650, 18700, 18750, 18800, 18850, 18900, 18950, 19000, 19050, 19100,
            19150, 19200, 19250, 19300, 19350, 19400, 19450, 19500, 19550, 19600,
            19650, 19700, 19750, 19800, 19850, 19900, 19950, 20000, 20050, 20100,
            20150, 20200, 20250, 20300, 20350, 20400, 20450, 20500, 20550, 20600,
            20650, 20700, 20750, 20800, 20850, 20900, 20950, 21000, 21050, 21100,
            21150, 21200, 21250, 21300, 21350, 21400, 21450, 21500, 21550, 21600,
            21650, 21700, 21750, 21800, 21850, 21900, 21950, 22000, 22050, 22100,
            22150, 22200, 22250, 22300, 22350, 22400, 22450, 22500, 22550, 22600,
            22650, 22700, 22750, 22800, 22850, 22900, 22950, 23000, 23050, 23100,
            23150, 23200, 23250, 23300, 23350, 23400, 23450, 23500, 23550, 23600,
            23650, 23700, 23750, 23800, 23850, 23900, 23950, 24000, 24050, 24100,
            24150, 24200, 24250, 24300, 24350, 24400, 24450, 24500, 24550, 24600,
            24650, 24700, 24750, 24800, 24850, 24900, 24950, 25000, 25050, 25100,
            25150, 25200, 25250, 25300, 25350, 25400, 25450, 25500, 25550, 25600,
            25650, 25700, 25750, 25800, 25850, 25900, 25950, 26000]),
    0x3399: (0, [50, 100, 150, 200, 250, 300, 350, 400, 450, 500, 550, 600, 650, 700,
            750, 800, 850, 900, 950, 1000, 1050, 1100, 1150, 1200, 1250, 1300,
            1350, 1400, 1450, 1500, 1550, 1600, 1650, 1700, 1750, 1800, 1850,
            1900, 1950, 2000, 2050, 2100, 2150, 2200, 2250, 2300, 2350, 2400,
            2450, 2500, 2550, 2600, 2650, 2700, 2750, 2800, 2850, 2900, 2950,
            3000, 3050, 3100, 3150, 3200, 3250, 3300, 3350, 3400, 3450, 3500,
            3550, 3600, 3650, 3700, 3750, 3800, 3850, 3900, 3950, 4000, 4050,
            4100, 4150, 4200, 4250, 4300, 4350, 4400, 4450, 4500, 4550, 4600,
            4650, 4700, 4750, 4800, 4850, 4900, 4950, 5000, 5050, 5100, 5150,
            5200, 5250, 5300, 5350, 5400, 5450, 5500, 5550, 5600, 5650, 5700,
            5750, 5800, 5850, 5900, 5950, 6000, 6050, 6100, 6150, 6200, 6250,
            6300, 6350, 6400, 6450, 6500, 6550, 6600, 6650, 6700, 6750, 6800,
            6850, 6900, 6950, 7000, 7050, 7100, 7150, 7200, 7250, 7300, 7350,
            7400, 7450, 7500, 7550, 7600, 7650, 7700, 7750, 7800, 7850, 7900,
            7950, 8000, 8050, 8100, 8150, 8200, 8250, 8300, 8350, 8400, 8450,
            8500, 8550, 8600, 8650, 8700, 8750, 8800, 8850, 8900, 8950, 9000,
            9050, 9100, 9150, 9200, 9250, 9300, 9350, 9400, 9450, 9500, 9550,
            9600, 9650, 9700, 9750, 9800, 9850, 9900, 9950, 10000, 10050, 10100,
            10150, 10200, 10250, 10300, 10350, 10400, 10450, 10500, 10550, 10600,
            10650, 10700, 10750, 10800, 10850, 10900, 10950, 11000, 11050, 11100,
            11150, 11200, 11250, 11300, 11350, 11400, 11450, 11500, 11550, 11600,
            11650, 11700, 11750, 11800, 11850, 11900, 11950, 12000, 12050, 12100,
            12150, 12200, 12250, 12300, 12350, 12400, 12450, 12500, 12550, 12600,
            12650, 12700, 12750, 12800, 12850, 12900, 12950, 13000, 13050, 13100,
            13150, 13200, 13250, 13300, 13350, 13400, 13450, 13500, 13550, 13600,
            13650, 13700, 13750, 13800, 13850, 13900, 13950, 14000, 14050, 14100,
            14150, 14200, 14250, 14300, 14350, 14400, 14450, 14500, 14550, 14600,
            14650, 14700, 14750, 14800, 14850, 14900, 14950, 15000, 15050, 15100,
            15150, 15200, 15250, 15300, 15350, 15400, 15450, 15500, 15550, 15600,
            15650, 15700, 15750, 15800, 15850, 15900, 15950, 16000, 16050, 16100,
            16150, 16200, 16250, 16300, 16350, 16400, 16450, 16500, 16550, 16600,
            16650, 16700, 16750, 16800, 16850, 16900, 16950, 17000, 17050, 17100,
            17150, 17200, 17250, 17300, 17350, 17400, 17450, 17500, 17550, 17600,
            17650, 17700, 17750, 17800, 17850, 17900, 17950, 18000, 18050, 18100,
            18150, 18200, 18250, 18300, 18350, 18400, 18450, 18500, 18550, 18600,
            18650, 18700, 18750, 18800, 18850, 18900, 18950, 19000, 19050, 19100,
            19150, 19200, 19250, 19300, 19350, 19400, 19450, 19500, 19550, 19600,
            19650, 19700, 19750, 19800, 19850, 19900, 19950, 20000]),
}


# ---- device access ---------------------------------------------------------
def find_devices():
    """[(devnode, pid, role)]; role 'config' = interface with report 0x0C."""
    out = []
    for node in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        try:
            with open(os.path.join(node, "device/uevent")) as f:
                ue = dict(l.strip().split("=", 1) for l in f if "=" in l)
            _, vid, pid = ue["HID_ID"].split(":")
            vid, pid = int(vid, 16), int(pid, 16)
            if vid != VID or pid not in PIDS:
                continue
            with open(os.path.join(node, "device/report_descriptor"), "rb") as f:
                rd = f.read()
        except (OSError, KeyError, ValueError):
            continue
        cfg = b"\x85\x0c" in rd and b"\x95\x20\xb1\x02" in rd
        out.append(("/dev/" + os.path.basename(node), pid,
                    "config" if cfg else "other"))
    return out


class WM80:
    def __init__(self, path=None, verbose=False, dry_run=False):
        self.verbose = verbose
        self.dry_run = dry_run
        self.seq = 0
        self.fd = None
        self.kind = "?"
        if dry_run:
            self.path = "(dry run)"
            return
        if path is None:
            cands = [d for d in find_devices() if d[2] == "config"]
            if not cands:
                sys.exit("WM80 not found. Connect the USB cable or the 2.4G "
                         "receiver (Bluetooth cannot be configured).")
            path, pid, _ = cands[0]
            self.kind = PIDS[pid]
        self.path = path
        try:
            self.fd = os.open(path, os.O_RDWR)
        except PermissionError:
            sys.exit(f"Permission denied on {path}: install 70-wm80.rules "
                     "(see README) or run as root.")
        # The mouse ignores writes until the host has polled its status
        # (the Windows driver polls it continuously on a timer).
        self._status_raw = self.query(CMD_STATUS)

    def _set(self, buf):
        if self.verbose or self.dry_run:
            print(">>", bytes(buf).hex(" "), file=sys.stderr)
        if not self.dry_run:
            fcntl.ioctl(self.fd, HIDIOCSFEATURE(len(buf)), buf)

    def _get(self):
        buf = bytearray([0xFF] * REPORT_LEN)
        buf[0] = REPORT_ID
        fcntl.ioctl(self.fd, HIDIOCGFEATURE(len(buf)), buf)
        if self.verbose:
            print("<<", buf.hex(" "), file=sys.stderr)
        return bytes(buf)

    def _packet(self, cmd, payload, write, length=None):
        if len(payload) > REPORT_LEN - 7:
            raise ValueError("payload too long")
        buf = bytearray(REPORT_LEN)
        buf[0:7] = bytes([REPORT_ID, 0x01, cmd, 0x00, self.seq & 0xFF,
                          1 if write else 0,
                          len(payload) if length is None else length])
        buf[7:7 + len(payload)] = payload
        self.seq += 1
        return buf

    def send(self, cmd, payload=b"", length=None):
        self._set(self._packet(cmd, bytes(payload), True, length))
        time.sleep(0.06)          # the Windows driver waits 60 ms per packet

    def query(self, cmd):
        r = b""
        for _ in range(3):
            self._set(self._packet(cmd, b"", False))
            time.sleep(0.01)
            r = self._get()
            if r[2] == cmd and r[6] != 0:
                break
        return r

    # ---- reads --------------------------------------------------------------
    def status(self):
        r = self._status_raw if getattr(self, "_status_raw", None) else self.query(CMD_STATUS)
        self._status_raw = None
        # Layout of the V3 driver's parser (matches the tested mouse):
        # 15 sensor id, 16 DPI-related (meaning unclear), 18 battery %,
        # 19 charge state (1 charging, 2 full), 21 mouse online.
        full = r[19] == 2
        return {
            "raw": r,
            "valid": r[2] == CMD_STATUS and r[6] != 0,
            "online": r[21] != 0,
            "battery": 100 if full else r[18],
            "charge": {1: "charging", 2: "full"}.get(r[19], "on battery"),
            "dpi_levels": r[16] & 0x0F,
            "dpi_active": r[16] >> 4,
            "sensor": SENSOR_IDS.get(r[15]),
            "sensor_id": r[15],
        }

    def sensor(self, override=None):
        if override:
            return override
        if self.dry_run:
            return DEFAULT_SENSOR
        return self.status()["sensor"] or DEFAULT_SENSOR

    # ---- writes -------------------------------------------------------------
    def set_key(self, slot, code):
        self.send(CMD_KEY, bytes([slot, *code]))

    def set_dpi(self, codes, current):
        """V3 layout: [levels | active<<4, enabled mask, 5 x u16 code, 0...]."""
        n = len(codes)
        if not 1 <= n <= MAX_DPI_LEVELS:
            raise ValueError(f"1..{MAX_DPI_LEVELS} DPI levels")
        if not 0 <= current < n:
            raise ValueError("current level out of range")
        data = bytearray(16)
        for i, c in enumerate(codes):
            data[2 * i:2 * i + 2] = bytes([c & 0xFF, c >> 8])
        payload = bytes([n | (current + 1) << 4, (1 << n) - 1]) + bytes(data)
        self.send(CMD_DPI, payload)

    def set_dpi_colors(self, colors):
        colors = (list(colors) + [(0xFF, 0xFF, 0xFF)] * 8)[:8]
        self.send(CMD_DPI_COLOR, b"".join(bytes(c) for c in colors))

    def set_polling(self, hz):
        self.send(CMD_POLLING, bytes([POLLING[hz]]))

    def set_lighting(self, mode, speed=0, brightness=0, colors=(), direction=0):
        """speed/brightness are UI indexes (0-based, low/high nibble 1..)."""
        sb = ((brightness + 1) & 0xF) << 4 | ((speed + 1) & 0xF)
        data = b""
        if mode == 1:
            data = bytes([direction])
        elif mode == 2:
            cs = list(colors)[:7] or [(0xFF, 0, 0)]
            data = bytes([len(cs)]) + b"".join(bytes(c) for c in cs)
        elif mode == 3:
            data = bytes((list(colors) or [(0xFF, 0xFF, 0xFF)])[0])
        elif mode == 6:
            cs = (list(colors) + [(0, 0, 0)] * 7)[:7]
            data = b"".join(bytes(c) for c in cs)
        elif mode == 7:
            cs = (list(colors) + [(0, 0, 0)] * 2)[:2]
            data = b"".join(bytes(c) for c in cs)
            # Matches the driver, which overwrites the first byte with 0.
            data = b"\x00" + data[1:] + bytes(15)
        payload = bytes([mode, sb]) + data
        length = {6: 0x17, 7: 0x17}.get(mode, len(payload))
        self.send(CMD_LIGHTING, payload, length=length)

    def set_liftoff(self, mm):
        self.send(CMD_LIFTOFF, bytes([1 if mm == 1 else 2]), length=2)

    def set_debounce(self, ms):
        self.send(CMD_DEBOUNCE, bytes([max(0, min(255, ms // 2))]))

    def set_power(self, a, b):
        self.send(CMD_POWER, bytes([a, b]))

    def set_power2(self, v):
        self.send(CMD_POWER2, bytes([v]))

    def factory_reset(self):
        self.send(CMD_RESET, b"\xff")


# ---- helpers ---------------------------------------------------------------
def parse_color(s):
    s = s.lstrip("#")
    named = {"red": "ff0000", "green": "00ff00", "blue": "0000ff",
             "white": "ffffff", "yellow": "ffff00", "cyan": "00ffff",
             "magenta": "ff00ff", "black": "000000", "off": "000000"}
    s = named.get(s.lower(), s)
    if len(s) != 6:
        raise argparse.ArgumentTypeError(f"bad colour {s!r} (use RRGGBB)")
    return tuple(bytes.fromhex(s))


def dpi_code(sensor, dpi):
    first, vals = DPI_TABLES[sensor]
    best = min(range(len(vals)), key=lambda i: abs(vals[i] - dpi))
    if vals[best] != dpi:
        print(f"note: {dpi} DPI not available on PAW{sensor:04X}, "
              f"using {vals[best]}", file=sys.stderr)
    return first + best


def parse_key(s):
    if s in KEYCODES:
        return KEYCODES[s]
    try:
        b = bytes.fromhex(s.replace(":", ""))
        if len(b) == 3:
            return tuple(b)
    except ValueError:
        pass
    raise argparse.ArgumentTypeError(
        f"unknown function {s!r}; use one of {', '.join(KEYCODES)} "
        "or a raw 6-digit hex code")


def parse_sensor(s):
    v = int(s, 16) if s.lower().startswith("0x") else int(s, 16)
    if v not in DPI_TABLES:
        raise argparse.ArgumentTypeError(
            "sensor must be one of " + ", ".join(f"{k:04X}" for k in DPI_TABLES))
    return v


# ---- commands --------------------------------------------------------------
def open_dev(a):
    return WM80(a.device, a.verbose, getattr(a, "dry_run", False))


def cmd_list(a):
    devs = find_devices()
    if not devs:
        print("no WM80 devices found")
    for p, pid, role in devs:
        print(f"{p}  {VID:04x}:{pid:04x}  {PIDS[pid]:14s} {role}")


def cmd_status(a):
    m = open_dev(a)
    s = m.status()
    print(f"device    : {m.path} ({m.kind})")
    print(f"mouse     : {'online' if s['valid'] and s['online'] else 'offline (move it to wake it)'}")
    print(f"battery   : {s['battery']}% ({s['charge']})")
    sen = s["sensor"]
    print("sensor    : " + (f"PAW{sen:04X}" if sen else
                            f"not reported, using PAW{DEFAULT_SENSOR:04X} table "
                            "(same fallback as the Windows driver)"))
    print("raw       :", s["raw"].hex(" "))


def cmd_dpi(a):
    m = open_dev(a)
    sen = m.sensor(a.sensor)
    codes = [dpi_code(sen, v) for v in a.levels]
    if len(codes) == 1:
        print("note: only one DPI level set; the DPI button will have nothing "
              "to cycle. List all levels, e.g. 'wm80 dpi 800 1600 3200'.",
              file=sys.stderr)
    m.set_dpi(codes, a.current - 1)
    if a.colors:
        m.set_dpi_colors(a.colors)


def cmd_dpi_list(a):
    sens = [a.sensor] if a.sensor else sorted(DPI_TABLES)
    for s in sens:
        vals = DPI_TABLES[s][1]
        print(f"PAW{s:04X}: {vals[0]}..{vals[-1]}  ({len(vals)} steps): "
              + " ".join(map(str, vals)))


def cmd_dpi_colors(a):
    open_dev(a).set_dpi_colors(a.colors)


def cmd_polling(a):
    open_dev(a).set_polling(a.rate)


def cmd_light(a):
    mode = a.mode if isinstance(a.mode, int) else None
    if mode is None:
        rev = {v: k for k, v in LIGHT_MODES.items()}
        mode = rev[a.mode]
    open_dev(a).set_lighting(mode, a.speed - 1, a.brightness - 1, a.color,
                             a.direction)


def cmd_key(a):
    slot = BUTTONS.index(a.button)
    open_dev(a).set_key(slot, a.function)


def cmd_keys(a):
    for i, b in enumerate(BUTTONS):
        print(f"  {b:8s} (slot {i}) default: {DEFAULT_KEYS[i]}")
    print("\nfunctions:")
    for n, c in KEYCODES.items():
        print(f"  {n:16s} {bytes(c).hex()}")


def cmd_liftoff(a):
    open_dev(a).set_liftoff(a.mm)


def cmd_debounce(a):
    open_dev(a).set_debounce(a.ms)


def cmd_reset(a):
    if not a.yes:
        sys.exit("this restores the mouse to factory settings; add --yes")
    open_dev(a).factory_reset()


def cmd_defaults(a):
    """Write the driver's factory profile (Profile1 / default0.psf)."""
    m = open_dev(a)
    for i, k in enumerate(DEFAULT_KEYS):
        m.set_key(i, KEYCODES[k])
    sen = m.sensor(a.sensor)
    first, vals = DPI_TABLES[sen]
    # default0.psf stores table indexes 08 0E 16 1E 30 32 and current level 3
    idx = [min(i, len(vals) - 1) for i in (0x08, 0x0E, 0x16, 0x1E, 0x30, 0x32)]
    codes = [first + i for i in idx]
    m.set_dpi(codes[:MAX_DPI_LEVELS], 2)
    m.set_dpi_colors([parse_color(c) for c in
                      ("ff0000", "00ff00", "0000ff", "00ffff", "ffff00", "ff00ff",
                       "ffffff", "ffffff")])
    m.set_polling(500)


def cmd_raw(a):
    a.verbose = True
    m = open_dev(a)
    payload = bytes.fromhex("".join(a.payload))
    if a.read:
        m.query(int(a.cmd, 0))
    else:
        m.send(int(a.cmd, 0), payload)


def main():
    p = argparse.ArgumentParser(
        prog="wm80", description="Configure the Deltaco Gaming WM80 mouse.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="examples:\n"
               "  wm80 status\n"
               "  wm80 dpi 800 1600 3200 --current 2\n"
               "  wm80 polling 1000\n"
               "  wm80 light steady --color 00ffff --brightness 3\n"
               "  wm80 key forward volume-up\n")
    p.add_argument("-d", "--device", help="hidraw node (default: auto-detect)")
    p.add_argument("-v", "--verbose", action="store_true",
                   help="print the raw HID traffic")
    p.add_argument("-n", "--dry-run", action="store_true",
                   help="print packets instead of sending them")
    sp = p.add_subparsers(dest="cmd", required=True, metavar="command")

    sp.add_parser("list", help="list WM80 hidraw nodes").set_defaults(f=cmd_list)
    sp.add_parser("status", help="battery, connection, DPI level").set_defaults(f=cmd_status)

    s = sp.add_parser("dpi", help="set DPI levels (1-5) and the active level")
    s.add_argument("levels", type=int, nargs="+", metavar="DPI")
    s.add_argument("-c", "--current", type=int, default=1,
                   help="active level, 1-based (default 1)")
    s.add_argument("--colors", type=parse_color, nargs="+", metavar="RRGGBB",
                   help="indicator colour per level")
    s.add_argument("--sensor", type=parse_sensor,
                   help="override sensor (hex, e.g. 3212)")
    s.set_defaults(f=cmd_dpi)

    s = sp.add_parser("dpi-list", help="show the DPI steps per sensor")
    s.add_argument("--sensor", type=parse_sensor)
    s.set_defaults(f=cmd_dpi_list)

    s = sp.add_parser("dpi-colors", help="DPI indicator colours (up to 8)")
    s.add_argument("colors", type=parse_color, nargs="+", metavar="RRGGBB")
    s.set_defaults(f=cmd_dpi_colors)

    s = sp.add_parser("polling", help="polling rate")
    s.add_argument("rate", type=int, choices=sorted(POLLING))
    s.set_defaults(f=cmd_polling)

    s = sp.add_parser("light", help="lighting effect (EXPERIMENTAL: not working on the tested mouse)")
    s.add_argument("mode", type=lambda v: int(v) if v.isdigit() else v,
                   help="name or number 0-9: " + ", ".join(
                       f"{k}={v}" for k, v in LIGHT_MODES.items()))
    s.add_argument("-s", "--speed", type=int, default=2, help="1-5 (default 2)")
    s.add_argument("-b", "--brightness", type=int, default=2, help="1-5 (default 2)")
    s.add_argument("--color", type=parse_color, nargs="+", default=[],
                   metavar="RRGGBB", help="colour(s): steady 1, breathing up to "
                   "7, colorful-steady 7, flicker 2")
    s.add_argument("--direction", type=int, default=0, choices=(0, 1),
                   help="streaming direction")
    s.set_defaults(f=cmd_light)

    s = sp.add_parser("key", help="assign a function to a button")
    s.add_argument("button", choices=BUTTONS)
    s.add_argument("function", type=parse_key,
                   help="function name (see 'keys') or raw hex like 501600")
    s.set_defaults(f=cmd_key)

    sp.add_parser("keys", help="list buttons and functions").set_defaults(f=cmd_keys)

    s = sp.add_parser("liftoff", help="lift-off distance")
    s.add_argument("mm", type=int, choices=(1, 2))
    s.set_defaults(f=cmd_liftoff)

    s = sp.add_parser("debounce", help="button debounce time (even ms)")
    s.add_argument("ms", type=int)
    s.set_defaults(f=cmd_debounce)

    s = sp.add_parser("defaults", help="write the driver's factory profile")
    s.add_argument("--sensor", type=parse_sensor)
    s.set_defaults(f=cmd_defaults)

    s = sp.add_parser("reset", help="factory reset (command 0x0F)")
    s.add_argument("--yes", action="store_true")
    s.set_defaults(f=cmd_reset)

    s = sp.add_parser("raw", help="send a raw command (debugging)")
    s.add_argument("cmd", help="command byte, e.g. 0x07")
    s.add_argument("payload", nargs="*", help="hex payload")
    s.add_argument("--read", action="store_true", help="read reply instead")
    s.set_defaults(f=cmd_raw)

    a = p.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
