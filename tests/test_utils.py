import unittest

import numpy as np

from src.errors import MeasurementError, WrongFormatError
from src.utils import (
    PIXEL_COUNT,
    PIXEL_HEADER,
    PIXEL_PAYLOAD_LENGTH,
    calculate_diameter_mm,
    calculate_diameter_pixels,
    decode_pixel_reading,
    measure_peak_width,
)


def make_reading(
    shadow_runs: tuple[tuple[int, int], ...] = ((100, 199),),
    *,
    background: int = 1800,
    shadow: int = 3600,
) -> bytes:
    pixels = np.full(PIXEL_COUNT, background, dtype="<u2")
    for start, end in shadow_runs:
        pixels[start : end + 1] = shadow
    header = PIXEL_HEADER.pack(3, 300_000, 100)
    return header + pixels.tobytes()


class CalculateDiameterTests(unittest.TestCase):
    def test_decodes_reading_and_returns_diameter_in_pixels(self):
        reading = make_reading()

        self.assertEqual(len(reading), PIXEL_PAYLOAD_LENGTH)
        self.assertAlmostEqual(calculate_diameter_pixels(reading), 100.0)

    def test_decodes_metadata_and_active_pixels(self):
        decoded = decode_pixel_reading(make_reading())

        self.assertEqual(decoded.sequence, 3)
        self.assertEqual(decoded.uptime_us, 300_000)
        self.assertEqual(decoded.exposure_us, 100)
        self.assertEqual(decoded.pixels.shape, (PIXEL_COUNT,))
        self.assertEqual(decoded.pixels[100], 3600)
        self.assertEqual(decoded.pixels[99], 1800)

    def test_interpolates_edges_between_pixels(self):
        pixels = np.full(PIXEL_COUNT, 1800, dtype="<u2")
        pixels[100] = 2600
        pixels[101:200] = 3600
        pixels[200] = 2600
        reading = PIXEL_HEADER.pack(3, 300_000, 100) + pixels.tobytes()

        self.assertAlmostEqual(calculate_diameter_pixels(reading), 99.8)

    def test_converts_pixel_diameter_to_millimeters(self):
        self.assertAlmostEqual(calculate_diameter_mm(100, 0.01), 1.0)

    def test_rejects_wrong_reading_length(self):
        with self.assertRaisesRegex(WrongFormatError, "must be 7312 bytes"):
            calculate_diameter_pixels(b"short")

    def test_rejects_adc_codes_outside_12_bit_range(self):
        pixels = np.frombuffer(
            make_reading(),
            dtype="<u2",
            count=PIXEL_COUNT,
            offset=PIXEL_HEADER.size,
        ).copy()
        pixels[0] = 4096
        reading = PIXEL_HEADER.pack(3, 300_000, 100) + pixels.tobytes()

        with self.assertRaisesRegex(WrongFormatError, "greater than 4095"):
            calculate_diameter_pixels(reading)

    def test_rejects_frame_without_shadow_contrast(self):
        reading = make_reading(shadow_runs=(), background=1800, shadow=1800)

        with self.assertRaisesRegex(MeasurementError, "separable bright and shadow"):
            calculate_diameter_pixels(reading)

    def test_rejects_multiple_shadow_regions(self):
        reading = make_reading(shadow_runs=((100, 199), (500, 599)))

        with self.assertRaisesRegex(MeasurementError, "exactly one contiguous"):
            calculate_diameter_pixels(reading)

    def test_rejects_shadow_clipped_at_sensor_edge(self):
        reading = make_reading(shadow_runs=((0, 99),))

        with self.assertRaisesRegex(MeasurementError, "clipped"):
            calculate_diameter_pixels(reading)

    def test_requires_positive_calibration(self):
        with self.assertRaisesRegex(MeasurementError, "greater than zero"):
            calculate_diameter_mm(100, 0)

    def test_rejects_invalid_pixel_diameter(self):
        with self.assertRaisesRegex(MeasurementError, "diameter_pixels"):
            calculate_diameter_mm(0, 0.01)


class MeasurePeakWidthTests(unittest.TestCase):
    def test_measures_widest_bounded_peak_at_half_prominence(self):
        pixels = np.full(200, 1000, dtype=np.uint16)
        pixels[60:140] = 3000

        measurement = measure_peak_width(pixels)

        self.assertEqual(measurement.peak_pixel, 61)
        self.assertEqual(measurement.peak_adc, 3000)
        self.assertAlmostEqual(measurement.left_edge_pixel, 60.5)
        self.assertAlmostEqual(measurement.right_edge_pixel, 140.5)
        self.assertAlmostEqual(measurement.width_pixels, 80.0)


if __name__ == "__main__":
    unittest.main()
