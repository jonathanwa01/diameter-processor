import struct
import unittest

import numpy as np

from src.errors import MeasurementError, WrongFormatError
from src.utils import (
    FRAME_LENGTH,
    FRAME_MAGIC,
    HEADER,
    OUTPUT_COUNT,
    PIXEL_COUNT,
    PIXEL_START,
    calculate_diameter_mm,
    calculate_diameter_pixels,
    decode_tcd2_frame,
    measure_peak_width,
)


def make_frame(
    shadow_runs: tuple[tuple[int, int], ...] = ((100, 199),),
    *,
    background: int = 1800,
    shadow: int = 3600,
) -> bytes:
    outputs = np.full(OUTPUT_COUNT, background, dtype="<u2")
    outputs[16:29] = 3690
    pixels = np.full(PIXEL_COUNT, background, dtype="<u2")
    for start, end in shadow_runs:
        pixels[start : end + 1] = shadow
    outputs[PIXEL_START : PIXEL_START + PIXEL_COUNT] = pixels
    header = HEADER.pack(3, 0, 0, 0, 0, 1, 100, OUTPUT_COUNT)
    return FRAME_MAGIC + header + outputs.tobytes()


class CalculateDiameterTests(unittest.TestCase):
    def test_decodes_frame_and_returns_diameter_in_pixels(self):
        frame = make_frame()

        self.assertEqual(len(frame), FRAME_LENGTH)
        self.assertAlmostEqual(calculate_diameter_pixels(frame), 100.0)

    def test_decodes_tcd2_metadata_and_active_pixels(self):
        decoded = decode_tcd2_frame(make_frame())

        self.assertEqual(decoded.frames, 3)
        self.assertEqual(decoded.exposure_us, 100)
        self.assertEqual(decoded.pixels.shape, (PIXEL_COUNT,))
        self.assertEqual(decoded.pixels[100], 3600)
        self.assertEqual(decoded.pixels[99], 1800)

    def test_interpolates_edges_between_pixels(self):
        pixels = np.full(PIXEL_COUNT, 1800, dtype="<u2")
        pixels[100] = 2600
        pixels[101:200] = 3600
        pixels[200] = 2600
        outputs = np.full(OUTPUT_COUNT, 1800, dtype="<u2")
        outputs[16:29] = 3690
        outputs[PIXEL_START : PIXEL_START + PIXEL_COUNT] = pixels
        header = HEADER.pack(3, 0, 0, 0, 0, 1, 100, OUTPUT_COUNT)
        frame = FRAME_MAGIC + header + outputs.tobytes()

        self.assertAlmostEqual(calculate_diameter_pixels(frame), 99.8)

    def test_converts_pixel_diameter_to_millimeters(self):
        self.assertAlmostEqual(calculate_diameter_mm(100, 0.01), 1.0)

    def test_rejects_wrong_frame_length(self):
        with self.assertRaisesRegex(WrongFormatError, "must be 7422 bytes"):
            calculate_diameter_pixels(b"short")

    def test_rejects_wrong_magic(self):
        frame = b"BAD!" + make_frame()[len(FRAME_MAGIC) :]

        with self.assertRaisesRegex(WrongFormatError, "invalid magic"):
            calculate_diameter_pixels(frame)

    def test_rejects_incorrect_output_count(self):
        frame = bytearray(make_frame())
        struct.pack_into(
            "<H", frame, len(FRAME_MAGIC) + HEADER.size - 2, OUTPUT_COUNT - 1
        )

        with self.assertRaisesRegex(WrongFormatError, "must contain 3694 outputs"):
            calculate_diameter_pixels(bytes(frame))

    def test_rejects_adc_codes_outside_12_bit_range(self):
        outputs = np.frombuffer(
            make_frame(),
            dtype="<u2",
            count=OUTPUT_COUNT,
            offset=len(FRAME_MAGIC) + HEADER.size,
        ).copy()
        outputs[PIXEL_START] = 4096
        header = HEADER.pack(3, 0, 0, 0, 0, 1, 100, OUTPUT_COUNT)
        frame = FRAME_MAGIC + header + outputs.tobytes()

        with self.assertRaisesRegex(WrongFormatError, "greater than 4095"):
            calculate_diameter_pixels(frame)

    def test_rejects_frame_without_shadow_contrast(self):
        frame = make_frame(shadow_runs=(), background=1800, shadow=1800)

        with self.assertRaisesRegex(MeasurementError, "separable bright and shadow"):
            calculate_diameter_pixels(frame)

    def test_rejects_multiple_shadow_regions(self):
        frame = make_frame(shadow_runs=((100, 199), (500, 599)))

        with self.assertRaisesRegex(MeasurementError, "exactly one contiguous"):
            calculate_diameter_pixels(frame)

    def test_rejects_shadow_clipped_at_sensor_edge(self):
        frame = make_frame(shadow_runs=((0, 99),))

        with self.assertRaisesRegex(MeasurementError, "clipped"):
            calculate_diameter_pixels(frame)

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
