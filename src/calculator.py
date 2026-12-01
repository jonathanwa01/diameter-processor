import logging
import struct

import numpy as np
from numpy.typing import NDArray

FRAME_MAGIC = b"TCD2"
OUTPUT_COUNT = 3694
PIXEL_START = 32
PIXEL_COUNT = 3648
ADC_MAX = 4095
HEADER = struct.Struct("<7IH")
OUTPUTS = struct.Struct(f"<{OUTPUT_COUNT}H")
FRAME_DATA_OFFSET = len(FRAME_MAGIC) + HEADER.size
FRAME_LENGTH = FRAME_DATA_OFFSET + OUTPUTS.size

logger = logging.getLogger(__name__)


class WrongFormatError(ValueError):
    """Raised when a sensor frame does not match the expected format."""


class MeasurementError(ValueError):
    """Raised when a valid measurement cannot be calculated."""


def _otsu_threshold(pixels: NDArray[np.uint16]) -> int:
    """
    Compute the Otsu threshold for a histogram of pixel values.
    This threshold separates bright and shadow pixels by maximizing the
    between-class variance.
    """
    histogram = np.bincount(pixels, minlength=ADC_MAX + 1).astype(np.float64)
    levels = np.arange(ADC_MAX + 1, dtype=np.float64)
    background_count = np.cumsum(histogram)
    background_sum = np.cumsum(histogram * levels)
    foreground_count = pixels.size - background_count
    valid_thresholds = (background_count > 0) & (foreground_count > 0)
    if not np.any(valid_thresholds):
        raise MeasurementError("Frame has no separable bright and shadow pixel levels.")

    total_sum = background_sum[-1]
    background_mean = np.divide(
        background_sum,
        background_count,
        out=np.zeros_like(background_sum),
        where=background_count > 0,
    )
    foreground_mean = np.divide(
        total_sum - background_sum,
        foreground_count,
        out=np.zeros_like(foreground_count),
        where=foreground_count > 0,
    )
    variance = (
        background_count
        * foreground_count
        * np.square(background_mean - foreground_mean)
    )
    variance[~valid_thresholds] = -1
    return int(np.argmax(variance))


def _edge_position(
    x0: int,
    code0: int,
    x1: int,
    code1: int,
    threshold: float,
) -> float:
    """Interpolate a threshold crossing between two pixel codes."""
    if code0 == code1:
        raise MeasurementError("Cannot interpolate between two identical pixel codes.")
    return x0 + (threshold - code0) / (code1 - code0) * (x1 - x0)


def calculate_diameter_pixels(raw_payload: bytes | bytearray) -> float:
    """Decode one TCD2 frame and return its shadow width in pixels."""
    if len(raw_payload) != FRAME_LENGTH:
        raise WrongFormatError(f"TCD2 frame must be {FRAME_LENGTH} bytes.")
    if not raw_payload.startswith(FRAME_MAGIC):
        raise WrongFormatError("TCD2 frame has an invalid magic header.")

    output_count = HEADER.unpack_from(raw_payload, len(FRAME_MAGIC))[-1]
    if output_count != OUTPUT_COUNT:
        raise WrongFormatError(f"TCD2 frame must contain {OUTPUT_COUNT} outputs.")

    outputs = np.frombuffer(
        raw_payload,
        dtype="<u2",
        count=OUTPUT_COUNT,
        offset=FRAME_DATA_OFFSET,
    )
    if np.any(outputs > ADC_MAX):
        raise WrongFormatError(
            f"TCD2 frame contains an ADC code greater than {ADC_MAX}."
        )
    logger.debug("Decoded %d outputs from TCD2 frame.", outputs.size)
    pixels = outputs[PIXEL_START : PIXEL_START + PIXEL_COUNT]
    logger.debug("Extracted %d pixels from TCD2 frame.", pixels.size)
    split = _otsu_threshold(pixels)
    logger.debug("Computed Otsu threshold: %d", split)
    bright_pixels = pixels[pixels <= split]
    shadow_pixels = pixels[pixels > split]
    if bright_pixels.size == 0 or shadow_pixels.size == 0:
        raise MeasurementError("Frame has no separable bright and shadow pixel levels.")

    bright_level = float(np.median(bright_pixels))
    shadow_level = float(np.median(shadow_pixels))
    if shadow_level <= bright_level:
        raise MeasurementError("Frame does not contain a darker filament shadow.")
    threshold = (bright_level + shadow_level) / 2
    logger.debug(
        "Computed bright level: %.2f, shadow level: %.2f, threshold: %.2f",
        bright_level,
        shadow_level,
        threshold,
    )

    shadow_mask = pixels >= threshold
    transitions = np.diff(np.pad(shadow_mask.astype(np.int8), (1, 1)))
    starts = np.flatnonzero(transitions == 1)
    ends = np.flatnonzero(transitions == -1) - 1
    logger.debug(
        "Detected %d shadow starts and %d shadow ends in the pixel array.",
        starts.size,
        ends.size,
    )
    if starts.size != 1:
        raise MeasurementError(
            "Frame must contain exactly one contiguous filament shadow."
        )

    start = int(starts[0])
    end = int(ends[0])
    if start == 0 or end == pixels.size - 1:
        raise MeasurementError("Filament shadow is clipped by the sensor edge.")

    left_edge = _edge_position(
        start - 1,
        int(pixels[start - 1]),
        start,
        int(pixels[start]),
        threshold,
    )
    right_edge = _edge_position(
        end,
        int(pixels[end]),
        end + 1,
        int(pixels[end + 1]),
        threshold,
    )
    width_pixels = right_edge - left_edge
    if not np.isfinite(width_pixels) or width_pixels <= 0:
        raise MeasurementError("Frame produced an invalid shadow width.")

    return float(width_pixels)


def calculate_diameter_mm(diameter_pixels: float, mm_per_pixel: float) -> float:
    """Convert a pixel diameter to millimeters using the calibrated scale."""
    if (
        not isinstance(diameter_pixels, (int, float))
        or not np.isfinite(diameter_pixels)
        or diameter_pixels <= 0
    ):
        raise MeasurementError(
            "'diameter_pixels' must be a finite value greater than zero."
        )
    if (
        not isinstance(mm_per_pixel, (int, float))
        or not np.isfinite(mm_per_pixel)
        or mm_per_pixel <= 0
    ):
        raise MeasurementError(
            "'measurement.mm_per_pixel' must be a finite value greater than zero."
        )

    return diameter_pixels * mm_per_pixel
