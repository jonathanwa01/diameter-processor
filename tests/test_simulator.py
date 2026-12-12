import unittest

import numpy as np

from scripts.simulate_sensor import DEFAULT_EXPOSURE_US, make_synthetic_frame
from src.utils import (
    FRAME_LENGTH,
    PIXEL_COUNT,
    calculate_diameter_pixels,
    decode_tcd2_frame,
    measure_peak_width,
)


class SyntheticSensorFrameTests(unittest.TestCase):
    def test_builds_valid_tcd2_frame_with_clear_configured_peak(self):
        frame = make_synthetic_frame(
            12,
            center_pixel=1500,
            peak_width_pixels=80,
            noise_stddev=0,
            exposure_us=DEFAULT_EXPOSURE_US,
            rng=np.random.default_rng(7),
        )

        self.assertEqual(len(frame), FRAME_LENGTH)
        decoded = decode_tcd2_frame(frame)
        self.assertEqual(decoded.frames, 12)
        self.assertEqual(decoded.exposure_us, DEFAULT_EXPOSURE_US)
        self.assertEqual(decoded.pixels.shape, (PIXEL_COUNT,))
        self.assertEqual(int(decoded.pixels.max()), 3690)

        peak_indices = np.flatnonzero(decoded.pixels == 3690)
        self.assertEqual(peak_indices.size, 80)
        self.assertEqual(peak_indices[-1] - peak_indices[0] + 1, peak_indices.size)
        self.assertEqual(int(decoded.pixels[peak_indices[0] - 1]), 1850)
        self.assertEqual(int(decoded.pixels[peak_indices[-1] + 1]), 1850)
        self.assertGreater(calculate_diameter_pixels(frame), 0)
        measured_peak = measure_peak_width(decoded.pixels)
        measured_center = (
            measured_peak.left_edge_pixel + measured_peak.right_edge_pixel
        ) / 2
        self.assertAlmostEqual(measured_center, 1500, delta=1)
        self.assertAlmostEqual(measured_peak.width_pixels, 80, delta=4)

    def test_rejects_peak_that_would_be_clipped_by_sensor_edge(self):
        with self.assertRaisesRegex(ValueError, "fit inside the sensor"):
            make_synthetic_frame(1, center_pixel=20, peak_width_pixels=100)


if __name__ == "__main__":
    unittest.main()
