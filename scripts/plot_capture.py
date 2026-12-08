#!/usr/bin/env python3
"""Plot pixel captures saved from the MQTT viewer's binary payloads.

Usage: python3 scripts/plot_capture.py [capture.bin] [--frame-index 0] [--save plot.png]
"""

import argparse
import struct
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.errors import MeasurementError, WrongFormatError
from src.utils import calculate_diameter_pixels, measure_peak_width

PIXEL_COUNT = 3648
HEADER = struct.Struct("<IQI")
RECORD_SIZE = HEADER.size + 2 * PIXEL_COUNT
ADC_MAX = 4095


def read_capture(
    path: Path,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, bytes]:
    """Read concatenated MQTT pixel payloads and return metadata and pixel rows."""
    data = path.read_bytes()
    if not data or len(data) % RECORD_SIZE:
        raise ValueError(
            f"{path} must contain one or more complete {RECORD_SIZE}-byte readings "
            f"(got {len(data)} bytes)"
        )

    frame_count = len(data) // RECORD_SIZE
    sequences = np.empty(frame_count, dtype=np.uint32)
    uptimes_us = np.empty(frame_count, dtype=np.uint64)
    exposures_us = np.empty(frame_count, dtype=np.uint32)
    pixels = np.empty((frame_count, PIXEL_COUNT), dtype=np.uint16)

    for index, offset in enumerate(range(0, len(data), RECORD_SIZE)):
        sequence, uptime_us, exposure_us = HEADER.unpack_from(data, offset)
        sequences[index] = sequence
        uptimes_us[index] = uptime_us
        exposures_us[index] = exposure_us
        pixels[index] = np.frombuffer(
            data, dtype="<u2", count=PIXEL_COUNT, offset=offset + HEADER.size
        )

    if np.any(uptimes_us[1:] <= uptimes_us[:-1]):
        raise ValueError("capture uptime must increase for every reading")
    if np.any(pixels > ADC_MAX):
        raise ValueError(f"pixel values must be 12-bit ADC codes (0-{ADC_MAX})")

    elapsed_s = (uptimes_us - uptimes_us[0]).astype(np.float64) / 1_000_000
    return sequences, elapsed_s, exposures_us, pixels, data


def time_edges(elapsed_s: np.ndarray) -> np.ndarray:
    """Calculate frame boundaries from capture timestamps for the heatmap."""
    if len(elapsed_s) == 1:
        return np.array([elapsed_s[0] - 0.5, elapsed_s[0] + 0.5])

    edges = np.empty(len(elapsed_s) + 1)
    edges[1:-1] = (elapsed_s[:-1] + elapsed_s[1:]) / 2
    edges[0] = elapsed_s[0] - (elapsed_s[1] - elapsed_s[0]) / 2
    edges[-1] = elapsed_s[-1] + (elapsed_s[-1] - elapsed_s[-2]) / 2
    return edges


def main() -> int:
    parser = argparse.ArgumentParser(description="Plot pixel captures saved from the MQTT viewer's binary payloads.")
    parser.add_argument("capture", nargs="?", type=Path, default=Path("data/capture.bin"))
    parser.add_argument("--save", type=Path, help="also save the plot to this image file")
    parser.add_argument(
        "--frame-index",
        type=int,
        default=0,
        help="zero-based frame to measure (default: first frame)",
    )
    args = parser.parse_args()

    sequences, elapsed_s, exposures_us, pixels, capture_data = read_capture(
        args.capture
    )
    if not 0 <= args.frame_index < len(sequences):
        parser.error(
            f"--frame-index must be between 0 and {len(sequences) - 1} "
            f"(got {args.frame_index})"
        )
    record_offset = args.frame_index * RECORD_SIZE
    raw_record = capture_data[record_offset : record_offset + RECORD_SIZE]
    try:
        diameter_pixels = calculate_diameter_pixels(raw_record)
    except (MeasurementError, WrongFormatError) as error:
        print(
            f"calculate_diameter_pixels could not measure capture record "
            f"{args.frame_index}: {type(error).__name__}: {error}"
        )
    else:
        print(
            f"Calculated diameter width: {diameter_pixels:.2f} pixels "
            f"(frame {args.frame_index})."
        )

    measurement = measure_peak_width(pixels[args.frame_index])
    print(
        f"Frame {args.frame_index} (sequence {sequences[args.frame_index]}, "
        f"exposure {exposures_us[args.frame_index]} µs): "
        f"peak {measurement.peak_adc} ADC at pixel {measurement.peak_pixel}; "
        f"half-prominence edges {measurement.left_edge_pixel:.2f} and "
        f"{measurement.right_edge_pixel:.2f}; "
        f"width {measurement.width_pixels:.2f} pixels."
    )

    figure, (heatmap_axes, profile_axes) = plt.subplots(
        2, 1, figsize=(12, 8), gridspec_kw={"height_ratios": [3, 2]}, layout="constrained"
    )

    image = heatmap_axes.pcolormesh(
        np.arange(PIXEL_COUNT + 1) + 0.5,
        time_edges(elapsed_s),
        pixels,
        shading="flat",
        cmap="viridis",
        vmin=0,
        vmax=ADC_MAX,
        rasterized=True,
    )
    figure.colorbar(image, ax=heatmap_axes, label="ADC code (lower = brighter)")
    heatmap_axes.set(
        xlabel="Pixel (S1-S3648)",
        ylabel="Elapsed capture time (s)",
        title=f"{len(sequences)} readings, sequence {sequences[0]}-{sequences[-1]}",
        xlim=(0.5, PIXEL_COUNT + 0.5),
    )

    selected_index = args.frame_index
    profile_axes.plot(
        np.arange(1, PIXEL_COUNT + 1),
        pixels[selected_index],
        label=f"frame {selected_index} ({elapsed_s[selected_index]:.2f} s)",
    )
    profile_axes.axhline(
        measurement.half_height_adc,
        color="tab:red",
        linestyle="--",
        label="half-prominence level",
    )
    profile_axes.axvline(measurement.left_edge_pixel, color="tab:green", linestyle=":")
    profile_axes.axvline(measurement.right_edge_pixel, color="tab:green", linestyle=":")
    profile_axes.plot(
        measurement.peak_pixel,
        measurement.peak_adc,
        marker="o",
        color="tab:red",
        linestyle="none",
        label="peak",
    )
    profile_axes.set(
        xlabel="Pixel (S1-S3648)",
        ylabel="ADC code (lower = brighter)",
        ylim=(0, ADC_MAX),
        xlim=(1, PIXEL_COUNT),
    )
    profile_axes.legend()

    exposure_range = (int(exposures_us.min()), int(exposures_us.max()))
    exposure_label = (
        f"{exposure_range[0]} µs"
        if exposure_range[0] == exposure_range[1]
        else f"{exposure_range[0]}-{exposure_range[1]} µs"
    )
    figure.suptitle(
        f"{args.capture} — frame {args.frame_index}, "
        f"{elapsed_s[-1]:.2f} s capture, exposure {exposure_label}"
    )
    if args.save:
        figure.savefig(args.save, dpi=150)
    plt.show()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
