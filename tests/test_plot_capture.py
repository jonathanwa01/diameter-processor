import unittest

from scripts.plot_capture import exposure_payload


class ExposurePayloadTests(unittest.TestCase):
    def test_accepts_inclusive_producer_exposure_bounds(self):
        self.assertEqual(exposure_payload("10"), b"10")
        self.assertEqual(exposure_payload(" 1000000 "), b"1000000")

    def test_rejects_non_integer_and_out_of_range_exposure(self):
        for value in ("", "1.5", "9", "1000001"):
            with self.subTest(value=value):
                self.assertIsNone(exposure_payload(value))


if __name__ == "__main__":
    unittest.main()
