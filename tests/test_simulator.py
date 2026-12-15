import unittest

import numpy as np

from scripts.simulate_sensor import DEFAULT_EXPOSURE_US, make_synthetic_reading
from src.utils import (
    PIXEL_COUNT,
    PIXEL_PAYLOAD_LENGTH,
    calculate_diameter_pixels,
    decode_pixel_reading,
    measure_peak_width,
)


class SyntheticSensorReadingTests(unittest.TestCase):
    def test_builds_valid_reading_with_clear_configured_peak(self):
        reading = make_synthetic_reading(
            12,
            center_pixel=1500,
            peak_width_pixels=80,
            noise_stddev=0,
            exposure_us=DEFAULT_EXPOSURE_US,
            rng=np.random.default_rng(7),
        )

        self.assertEqual(len(reading), PIXEL_PAYLOAD_LENGTH)
        decoded = decode_pixel_reading(reading)
        self.assertEqual(decoded.sequence, 12)
        self.assertEqual(decoded.exposure_us, DEFAULT_EXPOSURE_US)
        self.assertEqual(decoded.pixels.shape, (PIXEL_COUNT,))
        self.assertEqual(int(decoded.pixels.max()), 3690)

        peak_indices = np.flatnonzero(decoded.pixels == 3690)
        self.assertEqual(peak_indices.size, 80)
        self.assertEqual(peak_indices[-1] - peak_indices[0] + 1, peak_indices.size)
        self.assertEqual(int(decoded.pixels[peak_indices[0] - 1]), 1850)
        self.assertEqual(int(decoded.pixels[peak_indices[-1] + 1]), 1850)
        self.assertGreater(calculate_diameter_pixels(reading), 0)
        measured_peak = measure_peak_width(decoded.pixels)
        measured_center = (
            measured_peak.left_edge_pixel + measured_peak.right_edge_pixel
        ) / 2
        self.assertAlmostEqual(measured_center, 1500, delta=1)
        self.assertAlmostEqual(measured_peak.width_pixels, 80, delta=4)

    def test_rejects_peak_that_would_be_clipped_by_sensor_edge(self):
        with self.assertRaisesRegex(ValueError, "fit inside the sensor"):
            make_synthetic_reading(1, center_pixel=20, peak_width_pixels=100)


if __name__ == "__main__":
    unittest.main()
