import logging
import struct
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from src.errors import MeasurementError, WrongFormatError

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


@dataclass(frozen=True)
class PeakMeasurement:
    peak_pixel: int
    peak_adc: int
    half_height_adc: float
    left_edge_pixel: float
    right_edge_pixel: float
    width_pixels: float


@dataclass(frozen=True)
class Tcd2Frame:
    frames: int
    unpublished: int
    implausible: int
    late: int
    overruns: int
    starts: int
    exposure_us: int
    pixels: NDArray[np.uint16]


def decode_tcd2_frame(raw_payload: bytes | bytearray) -> Tcd2Frame:
    """Validate and decode active pixels and metadata from one TCD2 frame.

    Args:
        raw_payload: A bytes or bytearray object containing the raw TCD2 frame data.

    Returns:
        A Tcd2Frame dataclass containing the decoded metadata and pixel values.

    Raises:
        WrongFormatError: If the frame is not the expected length, does not start with
            the correct magic header, or contains invalid pixel values.
    """
    if len(raw_payload) != FRAME_LENGTH:
        raise WrongFormatError(f"TCD2 frame must be {FRAME_LENGTH} bytes.")
    if not raw_payload.startswith(FRAME_MAGIC):
        raise WrongFormatError("TCD2 frame has an invalid magic header.")

    (
        frames,
        unpublished,
        implausible,
        late,
        overruns,
        starts,
        exposure_us,
        output_count,
    ) = HEADER.unpack_from(raw_payload, len(FRAME_MAGIC))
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

    return Tcd2Frame(
        frames=frames,
        unpublished=unpublished,
        implausible=implausible,
        late=late,
        overruns=overruns,
        starts=starts,
        exposure_us=exposure_us,
        pixels=outputs[PIXEL_START : PIXEL_START + PIXEL_COUNT],
    )


def _otsu_threshold(pixels: NDArray[np.uint16]) -> int:
    """
    Compute the Otsu threshold for a histogram of pixel values.
    This threshold separates bright and shadow pixels by maximizing the
    between-class variance.

    Args:
        pixels: A 1D numpy array of pixel values (uint16).

    Returns:
        The computed Otsu threshold as an integer.

    Raises:
        MeasurementError: If the pixel array does not contain separable bright and shadow levels.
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


def measure_peak_width(pixels: NDArray[np.uint16]) -> PeakMeasurement:
    """
    Measure the widest interior high-ADC feature at half prominence.
    The function identifies the peak pixel, computes the half-height ADC value,
    and finds the left and right edge pixel positions where the signal crosses
    the half-height value.

    Args:
        pixels: A 1D numpy array of pixel values (uint16).

    Returns:
        A PeakMeasurement dataclass containing the peak pixel index, peak ADC value
        half-height ADC value, left and right edge pixel positions, and width in pixels.

    Raises:
        MeasurementError: If the pixel array does not contain a valid peak or if the
            peak width cannot be computed.
    """
    threshold = _otsu_threshold(pixels)
    above_threshold = pixels > threshold
    transitions = np.diff(np.pad(above_threshold.astype(np.int8), (1, 1)))
    starts = np.flatnonzero(transitions == 1)
    ends = np.flatnonzero(transitions == -1) - 1
    interior_runs = [
        (int(start), int(end))
        for start, end in zip(starts, ends, strict=False)
        if start > 0 and end < pixels.size - 1
    ]
    if not interior_runs:
        raise MeasurementError("Frame has no fully bounded high-ADC peak.")

    start, end = max(interior_runs, key=lambda run: run[1] - run[0])
    peak_index = start + int(np.argmax(pixels[start : end + 1]))
    peak_adc = int(pixels[peak_index])

    flank_width = 60
    flank_gap = 5
    left_flank = pixels[max(0, start - flank_width - flank_gap) : start - flank_gap]
    right_flank = pixels[
        end + flank_gap + 1 : min(pixels.size, end + flank_gap + flank_width + 1)
    ]
    if left_flank.size == 0 or right_flank.size == 0:
        raise MeasurementError(
            "Peak does not have enough neighboring samples for a baseline."
        )
    baseline_adc = (float(np.median(left_flank)) + float(np.median(right_flank))) / 2
    half_height_adc = baseline_adc + (peak_adc - baseline_adc) / 2

    rising = np.flatnonzero(
        (pixels[:-1] < half_height_adc) & (pixels[1:] >= half_height_adc)
    )
    falling = np.flatnonzero(
        (pixels[:-1] >= half_height_adc) & (pixels[1:] < half_height_adc)
    )
    left_candidates = rising[rising < peak_index]
    right_candidates = falling[falling >= peak_index]
    if left_candidates.size == 0 or right_candidates.size == 0:
        raise MeasurementError("Peak is missing a half-prominence edge crossing.")

    def interpolate_crossing(index: int) -> float:
        first = float(pixels[index])
        second = float(pixels[index + 1])
        return index + 1 + (half_height_adc - first) / (second - first)

    left_edge_pixel = interpolate_crossing(int(left_candidates[-1]))
    right_edge_pixel = interpolate_crossing(int(right_candidates[0]))
    width_pixels = right_edge_pixel - left_edge_pixel
    if not np.isfinite(width_pixels) or width_pixels <= 0:
        raise MeasurementError("Frame produced an invalid peak width.")

    return PeakMeasurement(
        peak_pixel=peak_index + 1,
        peak_adc=peak_adc,
        half_height_adc=half_height_adc,
        left_edge_pixel=left_edge_pixel,
        right_edge_pixel=right_edge_pixel,
        width_pixels=width_pixels,
    )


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
    pixels = decode_tcd2_frame(raw_payload).pixels
    logger.debug("Decoded %d active pixels from TCD2 frame.", pixels.size)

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

    return width_pixels


def calculate_diameter_mm(diameter_pixels: float, mm_per_pixel: float) -> float:
    """Convert a shadow width in pixels to millimeters."""
    if not np.isfinite(diameter_pixels) or diameter_pixels <= 0:
        raise MeasurementError("Invalid shadow width in pixels.")
    if not np.isfinite(mm_per_pixel) or mm_per_pixel <= 0:
        raise MeasurementError("Invalid millimeters per pixel conversion factor.")
    return diameter_pixels * mm_per_pixel
