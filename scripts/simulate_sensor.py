#!/usr/bin/env python3
"""Publish synthetic TCD2 sensor frames over MQTT."""

import argparse
import logging
import math
import os
import sys
import time
from pathlib import Path
from threading import Event

import numpy as np
import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.utils import (
    ADC_MAX,
    FRAME_MAGIC,
    HEADER,
    OUTPUT_COUNT,
    PIXEL_COUNT,
    PIXEL_START,
)

DEFAULT_TOPIC = "optical-diameter/frame"
DEFAULT_EXPOSURE_US = 100
BASELINE_ADC = 1850
PEAK_ADC = 3690
DARK_REFERENCE_ADC = 3690
DEFAULT_NOISE_STDDEV = 20
DEFAULT_CENTER_JITTER_PIXELS = 20
DEFAULT_PEAK_ADC_JITTER = 100
DEFAULT_PEAK_WIDTH_JITTER_PIXELS = 10
logger = logging.getLogger(__name__)


def make_synthetic_frame(
    frame_number: int,
    *,
    center_pixel: float = PIXEL_COUNT / 2,
    peak_width_pixels: float = 100,
    peak_adc: float = PEAK_ADC,
    center_jitter_pixels: float = 0,
    peak_adc_jitter: float = 0,
    peak_width_jitter_pixels: float = 0,
    noise_stddev: float = DEFAULT_NOISE_STDDEV,
    exposure_us: int = DEFAULT_EXPOSURE_US,
    rng: np.random.Generator | None = None,
) -> bytes:
    """Build one noisy TCD2 frame with a sharp-edged peak and configurable variation.

    Args:
        frame_number: The frame number to encode in the header.
        center_pixel: The center of the peak in 1-based sensor pixels.
        peak_width_pixels: The width of the rectangular peak in pixels.
        peak_adc: The peak ADC value of the rectangular peak.
        center_jitter_pixels: The maximum random shift of the peak center in pixels.
        peak_adc_jitter: The maximum random shift of the peak ADC value.
        peak_width_jitter_pixels: The maximum random shift of the peak width in pixels.
        noise_stddev: The standard deviation of Gaussian noise to add to each pixel.
        exposure_us: The exposure time in microseconds.
        rng: An optional numpy random number generator for reproducibility.

    Returns:
        A bytes object containing the synthetic TCD2 frame.
    """
    if not 0 <= frame_number <= 0xFFFFFFFF:
        raise ValueError("frame_number must fit in an unsigned 32-bit integer.")
    if not math.isfinite(center_pixel) or not 1 <= center_pixel <= PIXEL_COUNT:
        raise ValueError(f"center_pixel must be between 1 and {PIXEL_COUNT}.")
    if not math.isfinite(peak_width_pixels) or peak_width_pixels <= 0:
        raise ValueError("peak_width_pixels must be finite and greater than zero.")
    if not math.isfinite(peak_adc) or not BASELINE_ADC < peak_adc <= ADC_MAX:
        raise ValueError(f"peak_adc must be between {BASELINE_ADC} and {ADC_MAX}.")
    variations = (
        center_jitter_pixels,
        peak_adc_jitter,
        peak_width_jitter_pixels,
    )
    if any(not math.isfinite(value) or value < 0 for value in variations):
        raise ValueError("Peak variation values must be finite and non-negative.")
    if not math.isfinite(noise_stddev) or noise_stddev < 0:
        raise ValueError("noise_stddev must be finite and non-negative.")
    if peak_width_pixels <= peak_width_jitter_pixels:
        raise ValueError("Peak-width variation must not reduce the width to zero.")
    largest_half_width = (peak_width_pixels + peak_width_jitter_pixels) / 2
    if (
        center_pixel - center_jitter_pixels - largest_half_width < 1
        or center_pixel + center_jitter_pixels + largest_half_width > PIXEL_COUNT
    ):
        raise ValueError(
            "The varied peak's half-height width must fit inside the sensor."
        )

    generator = rng if rng is not None else np.random.default_rng()
    if (
        peak_adc - peak_adc_jitter <= BASELINE_ADC
        or peak_adc + peak_adc_jitter > ADC_MAX
    ):
        raise ValueError(
            "Peak-height variation must stay above baseline and below ADC_MAX."
        )
    center_pixel += generator.uniform(-center_jitter_pixels, center_jitter_pixels)
    peak_adc += generator.uniform(-peak_adc_jitter, peak_adc_jitter)
    peak_width_pixels += generator.uniform(
        -peak_width_jitter_pixels, peak_width_jitter_pixels
    )
    pixel_positions = np.arange(1, PIXEL_COUNT + 1, dtype=np.float64)
    peak_start = center_pixel - peak_width_pixels / 2
    peak_end = center_pixel + peak_width_pixels / 2
    peak = np.where(
        (pixel_positions >= peak_start) & (pixel_positions < peak_end),
        peak_adc,
        BASELINE_ADC,
    )
    if noise_stddev:
        peak += generator.normal(0, noise_stddev, PIXEL_COUNT)
    pixels = np.clip(np.rint(peak), 0, ADC_MAX).astype("<u2")

    outputs = np.full(OUTPUT_COUNT, BASELINE_ADC, dtype="<u2")
    outputs[16:29] = DARK_REFERENCE_ADC
    outputs[PIXEL_START : PIXEL_START + PIXEL_COUNT] = pixels
    header = HEADER.pack(
        frame_number,
        0,
        0,
        0,
        0,
        1,
        exposure_us,
        OUTPUT_COUNT,
    )
    return FRAME_MAGIC + header + outputs.tobytes()


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Publish synthetic TCD2 frames to an MQTT broker."
    )
    parser.add_argument("--host", default="localhost", help="MQTT broker host")
    parser.add_argument("--port", type=int, default=1883, help="MQTT broker port")
    parser.add_argument(
        "--topic", default=DEFAULT_TOPIC, help="frame topic (default: %(default)s)"
    )
    parser.add_argument(
        "--rate",
        type=float,
        default=10,
        help="frames per second (default: %(default)s)",
    )
    parser.add_argument(
        "--frames",
        type=int,
        default=0,
        help="number of frames; 0 publishes until interrupted (default)",
    )
    parser.add_argument(
        "--peak-center",
        type=float,
        default=PIXEL_COUNT / 2,
        help="peak center in 1-based sensor pixels (default: %(default)s)",
    )
    parser.add_argument(
        "--peak-width",
        type=float,
        default=100,
        help="rectangular peak width in pixels (default: %(default)s)",
    )
    parser.add_argument(
        "--peak-center-jitter",
        type=float,
        default=DEFAULT_CENTER_JITTER_PIXELS,
        help="maximum random center shift in pixels (default: %(default)s)",
    )
    parser.add_argument(
        "--peak-height-jitter",
        type=float,
        default=DEFAULT_PEAK_ADC_JITTER,
        help="maximum random peak ADC shift (default: %(default)s)",
    )
    parser.add_argument(
        "--peak-width-jitter",
        type=float,
        default=DEFAULT_PEAK_WIDTH_JITTER_PIXELS,
        help="maximum random FWHM shift in pixels (default: %(default)s)",
    )
    parser.add_argument(
        "--noise",
        type=float,
        default=DEFAULT_NOISE_STDDEV,
        help="Gaussian noise standard deviation in ADC codes (default: %(default)s)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        help="optional random seed for reproducible synthetic frames",
    )
    args = parser.parse_args()
    if not args.host.strip() or not args.topic.strip():
        parser.error("--host and --topic must be non-empty.")
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535.")
    if not math.isfinite(args.rate) or args.rate <= 0:
        parser.error("--rate must be finite and greater than zero.")
    if args.frames < 0:
        parser.error("--frames must be zero or greater.")
    try:
        # Validate that the synthetic frame parameters are valid by generating one frame.
        make_synthetic_frame(
            1,
            center_pixel=args.peak_center,
            peak_width_pixels=args.peak_width,
            center_jitter_pixels=args.peak_center_jitter,
            peak_adc_jitter=args.peak_height_jitter,
            peak_width_jitter_pixels=args.peak_width_jitter,
            noise_stddev=args.noise,
        )
    except ValueError as error:
        parser.error(str(error))
    return args


def main() -> int:
    args = _arguments()
    username = os.environ.get("MQTT_USERNAME")
    password = os.environ.get("MQTT_PASSWORD")
    if (username is None) != (password is None):
        raise ValueError("Set both MQTT_USERNAME and MQTT_PASSWORD, or neither.")

    client = mqtt.Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        client_id="diameter-simulator",
        protocol=mqtt.MQTTv5,
    )
    if username is not None and password is not None:
        client.username_pw_set(username, password)

    connected = Event()
    published = Event()
    connection_errors: list[str] = []

    def on_connect(
        _client: mqtt.Client,
        _userdata: object,
        _flags: mqtt.ConnectFlags,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        if reason_code.is_failure:
            connection_errors.append(str(reason_code))
        connected.set()

    def on_publish(
        _client: mqtt.Client,
        _userdata: object,
        _message_id: int,
        _reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        published.set()

    client.on_connect = on_connect
    client.on_publish = on_publish
    logger.info("Connecting to MQTT broker %s:%d", args.host, args.port)
    client.connect(args.host, args.port, keepalive=30)
    client.loop_start()

    published_count = 0
    try:
        if not connected.wait(timeout=10):
            raise TimeoutError("Timed out waiting for the MQTT broker connection.")
        if connection_errors:
            raise ConnectionError(
                f"MQTT connection was rejected: {connection_errors[-1]}"
            )

        interval = 1 / args.rate
        next_publish_at = time.monotonic()
        rng = np.random.default_rng(args.seed)
        while args.frames == 0 or published_count < args.frames:
            if published_count:
                next_publish_at += interval
                time.sleep(max(0, next_publish_at - time.monotonic()))

            frame_number = (published_count % 0xFFFFFFFF) + 1
            payload = make_synthetic_frame(
                frame_number,
                center_pixel=args.peak_center,
                peak_width_pixels=args.peak_width,
                center_jitter_pixels=args.peak_center_jitter,
                peak_adc_jitter=args.peak_height_jitter,
                peak_width_jitter_pixels=args.peak_width_jitter,
                noise_stddev=args.noise,
                rng=rng,
            )
            published.clear()
            info = client.publish(args.topic, payload, qos=0)
            if info.rc != mqtt.MQTT_ERR_SUCCESS:
                raise RuntimeError(f"MQTT publish failed with code {info.rc}.")
            if not published.wait(timeout=5):
                raise TimeoutError("Timed out while publishing an MQTT frame.")

            published_count += 1
            logger.info(
                "Published frame %d (%d bytes) to %s",
                frame_number,
                len(payload),
                args.topic,
            )
    except KeyboardInterrupt:
        logger.info("Simulator stopped after %d frames.", published_count)
    finally:
        client.disconnect()
        client.loop_stop()
    return 0


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    raise SystemExit(main())
