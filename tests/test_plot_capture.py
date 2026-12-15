import unittest

from scripts.plot_capture import exposure_payload, parse_diameter_payload


class DiameterPayloadTests(unittest.TestCase):
    def test_parses_ascii_diameter(self):
        self.assertEqual(parse_diameter_payload(b"1.2345"), 1.2345)

    def test_rejects_invalid_diameter_payloads(self):
        for payload in (b"", b"not-a-number", b"nan", b"inf", b"\xff"):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                parse_diameter_payload(payload)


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
