#!/usr/bin/env python3
"""Plot saved pixel captures or view producer readings live over MQTT.

Usage:
  python3 scripts/plot_capture.py [capture.bin] [--frame-index 0] [--save plot.png]
  python3 scripts/plot_capture.py --live [--config config/config.yaml]
"""

import argparse
import json
import logging
import struct
import sys
import threading
import time
from collections import deque
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import paho.mqtt.client as mqtt
from matplotlib.widgets import TextBox
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.config import AppConfig, load_config
from src.errors import MeasurementError, WrongFormatError
from src.utils import (
    ADC_MAX,
    PIXEL_COUNT,
    calculate_diameter_mm,
    calculate_diameter_pixels,
    decode_pixel_reading,
    measure_peak_width,
)

CAPTURE_HEADER = struct.Struct("<IQI")
CAPTURE_RECORD_SIZE = CAPTURE_HEADER.size + 2 * PIXEL_COUNT
LIVE_HEALTH_TOPIC = "optical-diameter/sensor/health"
EXPOSURE_SET_TOPIC = "optical-diameter/exposure/set"
EXPOSURE_RANGE_US = (10, 1_000_000)
logger = logging.getLogger(__name__)


def parse_diameter_payload(payload: bytes) -> float:
    """Parse an ASCII diameter value published by the processor."""
    try:
        diameter_mm = float(payload.decode("ascii").strip())
    except (UnicodeDecodeError, ValueError) as error:
        raise ValueError("diameter payload must be an ASCII number") from error
    if not np.isfinite(diameter_mm):
        raise ValueError("diameter payload must be finite")
    return diameter_mm


def read_capture(
    path: Path,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, bytes]:
    """Read concatenated MQTT pixel payloads and return metadata and pixel rows."""
    data = path.read_bytes()
    if not data or len(data) % CAPTURE_RECORD_SIZE:
        raise ValueError(
            f"{path} must contain one or more complete "
            f"{CAPTURE_RECORD_SIZE}-byte readings "
            f"(got {len(data)} bytes)"
        )

    frame_count = len(data) // CAPTURE_RECORD_SIZE
    sequences = np.empty(frame_count, dtype=np.uint32)
    uptimes_us = np.empty(frame_count, dtype=np.uint64)
    exposures_us = np.empty(frame_count, dtype=np.uint32)
    pixels = np.empty((frame_count, PIXEL_COUNT), dtype=np.uint16)

    for index, offset in enumerate(range(0, len(data), CAPTURE_RECORD_SIZE)):
        sequence, uptime_us, exposure_us = CAPTURE_HEADER.unpack_from(data, offset)
        sequences[index] = sequence
        uptimes_us[index] = uptime_us
        exposures_us[index] = exposure_us
        pixels[index] = np.frombuffer(
            data,
            dtype="<u2",
            count=PIXEL_COUNT,
            offset=offset + CAPTURE_HEADER.size,
        )

    if np.any(uptimes_us[1:] <= uptimes_us[:-1]):
        raise ValueError("capture uptime must increase for every reading")
    if np.any(pixels > ADC_MAX):
        raise ValueError(f"pixel values must be 12-bit ADC codes (0-{ADC_MAX})")

    elapsed_s = (uptimes_us - uptimes_us[0]).astype(np.float64) / 1_000_000
    return sequences, elapsed_s, exposures_us, pixels, data


def exposure_payload(text: str) -> bytes | None:
    """Return a producer-compatible exposure command, or None if invalid."""
    try:
        exposure_us = int(text.strip())
    except ValueError:
        return None
    low, high = EXPOSURE_RANGE_US
    return str(exposure_us).encode() if low <= exposure_us <= high else None


def run_live(config: AppConfig, history_size: int) -> int:
    """Plot incoming pixel readings and their current diameter estimate."""
    incoming_frames: deque[bytes] = deque(maxlen=history_size * 2)
    lock = threading.Lock()
    latest_health: bytes | None = None

    client = mqtt.Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        client_id=f"{config.mqtt.client_id}-plotter",
    )
    if config.mqtt.username is not None and config.mqtt.password is not None:
        client.username_pw_set(config.mqtt.username, config.mqtt.password)

    def on_connect(
        connected_client: mqtt.Client,
        _userdata: object,
        _flags: object,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        if reason_code.is_failure:
            logger.error("MQTT connection failed: %s", reason_code)
            return
        for topic in (config.topics.input, LIVE_HEALTH_TOPIC):
            result, _message_id = connected_client.subscribe(topic, qos=0)
            if result != mqtt.MQTT_ERR_SUCCESS:
                logger.error("Could not subscribe to topic %s (code %s)", topic, result)

    def on_message(
        _client: mqtt.Client,
        _userdata: object,
        message: mqtt.MQTTMessage,
    ) -> None:
        nonlocal latest_health
        with lock:
            if message.topic == config.topics.input:
                incoming_frames.append(bytes(message.payload))
            elif message.topic == LIVE_HEALTH_TOPIC:
                latest_health = bytes(message.payload)

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(
        config.mqtt.host,
        config.mqtt.port,
        config.mqtt.keepalive_seconds,
    )
    client.loop_start()

    try:
        plt.ion()
        figure, (heatmap_axes, profile_axes) = plt.subplots(
            2,
            1,
            figsize=(12, 8),
            gridspec_kw={"height_ratios": [3, 2]},
        )
        figure.subplots_adjust(bottom=0.18, hspace=0.3)
        (profile_line,) = profile_axes.plot(
            np.arange(1, PIXEL_COUNT + 1),
            np.zeros(PIXEL_COUNT),
            label="ADC profile",
        )
        (peak_marker,) = profile_axes.plot(
            [], [], marker="o", color="tab:red", linestyle="none", label="Peak"
        )
        left_edge_line = profile_axes.axvline(
            1, color="tab:green", linestyle=":", label="Left half-prominence edge"
        )
        right_edge_line = profile_axes.axvline(
            1, color="tab:orange", linestyle=":", label="Right half-prominence edge"
        )
        half_prominence_line = profile_axes.axhline(
            0, color="tab:purple", linestyle="--", label="Half-prominence level"
        )
        peak_artists = (
            peak_marker,
            left_edge_line,
            right_edge_line,
            half_prominence_line,
        )
        for artist in peak_artists:
            artist.set_visible(False)
        profile_axes.set(
            xlabel="Pixel (S1-S3648)",
            ylabel="ADC code (lower = brighter)",
            ylim=(0, ADC_MAX),
            xlim=(1, PIXEL_COUNT),
        )
        profile_axes.set_title("Waiting for sensor frames")
        peak_text = profile_axes.text(
            0.015,
            0.98,
            "Peak measurement: waiting",
            transform=profile_axes.transAxes,
            va="top",
            bbox={"facecolor": "white", "alpha": 0.85, "edgecolor": "none"},
        )
        profile_axes.legend(loc="upper right")
        heatmap_axes.set(
            xlabel="Pixel (S1-S3648)",
            ylabel="Recent delivered frames",
            xlim=(0.5, PIXEL_COUNT + 0.5),
        )
        figure.suptitle(f"Live MQTT stream: {config.topics.input}")

        low, high = EXPOSURE_RANGE_US
        exposure_box = TextBox(
            figure.add_axes((0.23, 0.04, 0.2, 0.06)),
            "Exposure [µs] ",
            initial="100",
        )
        status_text = figure.text(0.47, 0.055, f"Enter {low}-{high} µs")
        health_text = figure.text(0.02, 0.94, "Producer stats: waiting")

        def set_exposure(text: str) -> None:
            """Send a new exposure command to the producer over MQTT."""
            payload = exposure_payload(text)
            if payload is None:
                status_text.set_text(f"Invalid exposure: enter {low}-{high} µs")
                return
            info = client.publish(EXPOSURE_SET_TOPIC, payload, qos=0)
            if info.rc != mqtt.MQTT_ERR_SUCCESS:
                status_text.set_text(f"Exposure publish failed (code {info.rc})")
            else:
                status_text.set_text(
                    f"Requested {payload.decode()} µs; waiting for frame confirmation"
                )

        exposure_box.on_submit(set_exposure)

        history: deque[np.ndarray] = deque(maxlen=history_size)
        heatmap = None
        while plt.fignum_exists(figure.number):
            with lock:
                pending_frames = list(incoming_frames)
                incoming_frames.clear()
                new_health = latest_health
                latest_health = None

            for payload in pending_frames:
                try:
                    frame = decode_pixel_reading(payload)
                except WrongFormatError as error:
                    logger.warning("Ignoring invalid frame from MQTT: %s", error)
                    continue
                history.append(frame.pixels.copy())
                profile_line.set_ydata(frame.pixels)
                profile_axes.set_title(
                    f"Reading {frame.sequence} · exposure {frame.exposure_us} µs"
                )
                try:
                    peak_measurement = measure_peak_width(frame.pixels)
                except MeasurementError as error:
                    for artist in peak_artists:
                        artist.set_visible(False)
                    peak_text.set_text(f"Peak measurement unavailable: {error}")
                else:
                    peak_marker.set_data(
                        [peak_measurement.peak_pixel], [peak_measurement.peak_adc]
                    )
                    left_edge_line.set_xdata([peak_measurement.left_edge_pixel] * 2)
                    right_edge_line.set_xdata([peak_measurement.right_edge_pixel] * 2)
                    half_prominence_line.set_ydata(
                        [peak_measurement.half_height_adc] * 2
                    )
                    for artist in peak_artists:
                        artist.set_visible(True)
                    peak_text.set_text(
                        f"peak_pixel={peak_measurement.peak_pixel}, "
                        f"peak_adc={peak_measurement.peak_adc}\n"
                        f"left_edge_pixel={peak_measurement.left_edge_pixel:.2f}, "
                        f"right_edge_pixel={peak_measurement.right_edge_pixel:.2f}\n"
                        f"half-prominence width={peak_measurement.width_pixels:.2f} px"
                    )
                try:
                    diameter_pixels = calculate_diameter_pixels(payload)
                    diameter_mm = calculate_diameter_mm(
                        diameter_pixels, config.measurement.mm_per_pixel
                    )
                except MeasurementError as error:
                    status_text.set_text(f"Measurement unavailable: {error}")
                else:
                    status_text.set_text(
                        f"Width {diameter_pixels:.2f} px / {diameter_mm:.4f} mm"
                    )

                if history:
                    pixel_history = np.stack(history)
                    bottom = 0.5
                    top = len(history) + 0.5
                    if heatmap is None:
                        heatmap = heatmap_axes.imshow(
                            pixel_history,
                            origin="lower",
                            aspect="auto",
                            interpolation="nearest",
                            extent=(0.5, PIXEL_COUNT + 0.5, bottom, top),
                            vmin=0,
                            vmax=ADC_MAX,
                            cmap="viridis",
                        )
                        figure.colorbar(
                            heatmap,
                            ax=heatmap_axes,
                            label="ADC code (lower = brighter)",
                        )
                    else:
                        heatmap.set_data(pixel_history)
                        heatmap.set_extent((0.5, PIXEL_COUNT + 0.5, bottom, top))
                    heatmap_axes.set_ylim(bottom, top)
                    heatmap_axes.set_ylabel(
                        "Recent delivered frames (oldest at bottom)"
                    )

            if new_health is not None:
                try:
                    health = json.loads(new_health)
                    if not isinstance(health, dict):
                        raise ValueError("health payload must be a JSON object")
                except (UnicodeDecodeError, ValueError) as error:
                    logger.warning("Ignoring invalid producer health: %s", error)
                else:
                    fields = (
                        "uptime_s",
                        "readings",
                        "rejected",
                        "overruns",
                        "restarts",
                    )
                    health_text.set_text(
                        "Producer health: "
                        + " · ".join(
                            f"{key} {health[key]}" for key in fields if key in health
                        )
                    )

            if pending_frames or new_health is not None:
                figure.canvas.draw_idle()
            plt.pause(0.02)
    finally:
        client.loop_stop()
        client.disconnect()
    return 0


def run_live_output(config: AppConfig, history_size: int) -> int:
    """Plot diameter measurements published by the processor over MQTT."""
    measurements: deque[tuple[float, float]] = deque(maxlen=history_size)
    lock = threading.Lock()

    client = mqtt.Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        client_id=f"{config.mqtt.client_id}-output-plotter",
    )
    if config.mqtt.username is not None and config.mqtt.password is not None:
        client.username_pw_set(config.mqtt.username, config.mqtt.password)

    def on_connect(
        connected_client: mqtt.Client,
        _userdata: object,
        _flags: object,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        if reason_code.is_failure:
            logger.error("MQTT connection failed: %s", reason_code)
            return
        result, _message_id = connected_client.subscribe(config.topics.output, qos=0)
        if result != mqtt.MQTT_ERR_SUCCESS:
            logger.error(
                "Could not subscribe to topic %s (code %s)",
                config.topics.output,
                result,
            )

    def on_message(
        _client: mqtt.Client,
        _userdata: object,
        message: mqtt.MQTTMessage,
    ) -> None:
        try:
            diameter_mm = parse_diameter_payload(bytes(message.payload))
        except ValueError as error:
            logger.warning("Ignoring invalid diameter from MQTT: %s", error)
            return
        with lock:
            measurements.append((time.monotonic(), diameter_mm))

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(
        config.mqtt.host,
        config.mqtt.port,
        config.mqtt.keepalive_seconds,
    )
    client.loop_start()

    try:
        plt.ion()
        figure, axes = plt.subplots(figsize=(12, 6), layout="constrained")
        (diameter_line,) = axes.plot([], [], color="tab:blue", linewidth=1.5)
        axes.set(
            xlabel="Elapsed time (s)",
            ylabel="Diameter (mm)",
            title=f"Waiting for measurements on {config.topics.output}",
        )
        axes.grid(True, alpha=0.25)
        status_text = figure.text(0.02, 0.94, "Measurements: waiting")
        started_at = time.monotonic()

        while plt.fignum_exists(figure.number):
            with lock:
                pending = list(measurements)

            if pending:
                elapsed_s = np.array([timestamp - started_at for timestamp, _ in pending])
                diameters_mm = np.array([diameter for _, diameter in pending])
                diameter_line.set_data(elapsed_s, diameters_mm)
                axes.relim()
                axes.autoscale_view()
                axes.set_title(f"Live diameter: {config.topics.output}")
                status_text.set_text(
                    f"Measurements: {len(diameters_mm)} · latest: "
                    f"{diameters_mm[-1]:.4f} mm"
                )
                figure.canvas.draw_idle()
            plt.pause(0.02)
    finally:
        client.loop_stop()
        client.disconnect()
    return 0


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
    parser = argparse.ArgumentParser(
        description="Plot saved captures, raw sensor frames, or processed diameter output"
    )
    parser.add_argument("capture", nargs="?", type=Path, help="saved capture file")
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--live",
        action="store_true",
        help=(
            "subscribe to the configured MQTT input topic and plot incoming pixel readings"
        ),
    )
    mode_group.add_argument(
        "--live-output",
        action="store_true",
        help="subscribe to the configured MQTT output topic and plot diameter values",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config/config.docker.yaml"),
        help="MQTT and calibration config for live mode",
    )
    parser.add_argument(
        "--history",
        type=int,
        default=100,
        help="number of recent live samples shown (default: 100)",
    )
    parser.add_argument(
        "--save", type=Path, help="also save the plot to this image file"
    )
    parser.add_argument(
        "--frame-index",
        type=int,
        default=0,
        help="zero-based frame to measure (default: first frame)",
    )
    args = parser.parse_args()

    if args.live or args.live_output:
        if args.capture is not None or args.save is not None or args.frame_index != 0:
            parser.error("live modes cannot be combined with capture-mode arguments")
        if args.history < 1:
            parser.error("--history must be at least 1")
        logging.basicConfig(level=logging.INFO)
        config = load_config(args.config)
        if args.live_output:
            return run_live_output(config, args.history)
        return run_live(config, args.history)

    args.capture = args.capture or Path("data/capture.bin")
    sequences, elapsed_s, exposures_us, pixels, capture_data = read_capture(
        args.capture
    )
    if not 0 <= args.frame_index < len(sequences):
        parser.error(
            f"--frame-index must be between 0 and {len(sequences) - 1} "
            f"(got {args.frame_index})"
        )
    record_offset = args.frame_index * CAPTURE_RECORD_SIZE
    raw_record = capture_data[record_offset : record_offset + CAPTURE_RECORD_SIZE]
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
        2,
        1,
        figsize=(12, 8),
        gridspec_kw={"height_ratios": [3, 2]},
        layout="constrained",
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
