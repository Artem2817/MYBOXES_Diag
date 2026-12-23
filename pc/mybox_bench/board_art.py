"""Screen regions on the orthogonal Mini rev1.2 Draftsman views."""

# Pixel coordinates in the two 802×1160 crops from Myboxes_H743_mini_rev1.2.pdf
# (5a11dd9), registered against the manufactured MINI cbc62c2 PCB and owner BOM.
# These are viewing regions, not pad coordinates or a connection specification.
SIZE = (802, 1160)
FRONT = {
    'cam': (34, 1040, 170, 1123), 'vtx': (187, 1040, 324, 1123),
    'adc': (342, 1040, 503, 1123), 'gps2': (519, 1040, 726, 1123),
    'can1': (27, 347, 111, 505), 'can1_transceiver': (164, 245, 280, 344),
    'power': (594, 349, 756, 654), 'sd': (42, 525, 331, 794),
    'osd': (156, 811, 345, 935), 'led': (374, 580, 399, 622),
    'boot': (680, 741, 779, 832), 'pwm': (53, 47, 721, 197),
    'rcin': (674, 48, 721, 197),
    **{f'pwm.{n}': (54 + (n - 1) * 47.7, 48, 100 + (n - 1) * 47.7, 197)
       for n in range(1, 14)},
}
BACK = {
    'telem1': (698, 397, 781, 602), 'telem2': (389, 1040, 596, 1124),
    'aux': (694, 627, 781, 787), 'gps1': (71, 1040, 371, 1124),
    'i2c': (614, 1040, 775, 1124), 'can2': (55, 577, 144, 736),
    'usb': (20, 369, 161, 541), 'imu0': (443, 364, 500, 429),
    'imu_power': (565, 451, 610, 497), 'baro0': (354, 326, 403, 383),
    'heater_power': (377, 516, 439, 570),
    'heater.1': ((445, 262), (468, 239), (513, 284), (491, 307)),
    'heater.2': (455, 497, 520, 532),
    'heater.3': ((319, 459), (341, 437), (389, 483), (365, 507)),
    'heater.4': (348, 229, 411, 264),
    'mcu': ((404, 617), (593, 807), (404, 1000), (211, 807)),
    # Rotated SOIC envelope includes both rows of pins; not an axis-aligned box.
    'can2_transceiver': ((255, 501), (329, 575), (243, 661), (169, 587)),
}
REGIONS = {'top': FRONT, 'bottom': BACK}
