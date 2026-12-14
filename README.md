# diameter-processor

An MQTT processor for converting TCD1304 sensor frames into calibrated
filament-diameter measurements.

## Project layout

- `config/config.example.yaml` documents broker and topic settings.
- `src/config.py` loads and validates the YAML configuration.
- `src/mqtt_client.py` subscribes to the input topic and publishes transformed payloads.
- `src/utils.py` contains the TCD2 diameter calculation and reusable peak-width measurement.
- `tests/` contains unit tests that do not require a live MQTT broker.

## Setup

Install `uv` with the official installer:

```shell
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Then sync the project's dependencies from the repository root:

```shell
uv sync
```

This will create a virtual environment under `.venv`.

## Configure and run

Configure the config file `config/config.example.yaml`, then set the broker host and input/output topics. Set `measurement mm_per_pixel` to a calibrated object-plane scale in millimeters per pixel; the application rejects a missing or non-positive value rather than emitting an uncalibrated diameter. The real config file is git-ignored. For an authenticated broker, provide both `MQTT_USERNAME` and `MQTT_PASSWORD` through the environment rather than storing credentials in YAML.

Run the processor from the repository root:

```shell
uv run main.py --config config/config.yaml
```

Use `--info-only` to display INFO-level messages only; this also suppresses
warnings and errors. Use `--verbose` to enable debug logging instead. These
options cannot be combined. Logs are written to `diameter-processor.log` in the
current working directory, with the selected verbosity, and the file is
overwritten each time the processor starts.

```shell
uv run main.py --config config/config.yaml --info-only
uv run main.py --config config/config.yaml --verbose
```

Run the unit tests with:

```shell
uv run -m unittest discover -s tests
```

## Run with Docker Compose

When the optical-diameter producer container project is already running, start the processor on the producer's broker network with:

```shell
docker compose up --build
```

The producer broker is available to the processor as `mosquitto:1883` on the external `optical-diameter_default` network. The sensor publishes frames to `optical-diameter/frame`; the processor publishes an ASCII decimal diameter in millimeters to `sensors/diameter`. Both Compose projects must use the default network name from their project directories. If the broker requires credentials, export `MQTT_USERNAME` and `MQTT_PASSWORD` before starting Compose.

### Run a local broker and simulator in Docker

To test the processor without the sensor or the producer's Compose project, start
the standalone simulation stack:

```shell
docker compose -f compose.simulator.yaml up --build
```

This starts Mosquitto, the processor, and the synthetic sensor publisher. The
simulator sends frames to `optical-diameter/frame`; the processor logs its
calculated measurements and publishes them to `sensors/diameter`. The broker is
available to host tools at `localhost:1883`. To inspect published measurements
from another terminal:

```shell
mosquitto_sub -h localhost -p 1883 -t sensors/diameter
```

Stop the stack with Ctrl+C, then run `docker compose -f compose.simulator.yaml
down`. This local broker allows anonymous access and is bound to the host's
loopback interface only; do not use it as a production broker.
## Live sensor plot

The plotting script supports both saved captures and a live view of the
processor's configured MQTT input topic. The live view displays a rolling
pixel heatmap, the latest 3648-pixel profile, the current shadow-width
estimate, and producer health counters. The heatmap's vertical axis is local
delivery order, not calibrated time or filament length; TCD2 frames do not
include a wall-clock timestamp or motion reference.

Create `config/config.yaml` from the example, set the correct broker address
and input topic, and set `measurement.mm_per_pixel` from an optical
object-plane calibration. Then run:

```shell
uv run python scripts/plot_capture.py --live --config config/config.yaml
```

The live plot also subscribes to `optical-diameter/stats`. Its exposure field
sends the producer's documented command to `optical-diameter/exposure/set`;
the exposure shown in the plot is taken from each received frame. The
heatmap retains the latest 100 frames by default; change this with
`--history`, for example `--history 200`. This is a visualization of the
incoming raw ADC stream, not a validation of measurement accuracy.

## Synthetic MQTT sensor

To exercise the processor without the sensor, run a synthetic TCD2 frame
publisher against a local MQTT broker:

```shell
uv run python scripts/simulate_sensor.py --host localhost
```

It publishes valid 7422-byte frames to `optical-diameter/frame` at 10 frames/s
using MQTT 5 and QoS 0. Each frame has 3648 active pixels with a high-ADC
rectangular peak and abrupt edges (100 pixels wide by default), Gaussian noise
(20 ADC-code standard deviation by default), and 100 µs exposure metadata. The
peak center, height, and width vary frame-to-frame by default; use
`--peak-center-jitter`, `--peak-height-jitter`, and `--peak-width-jitter` to
adjust their variation. `--noise`, `--peak-center`, `--peak-width`, `--rate`,
`--topic`, and `--seed` also configure the stream. Stop the continuous stream
with Ctrl+C, or use `--frames 20` to publish a finite number. Use
`--host mosquitto` when running on the producer's Docker network.

Install the development tools and enable the Ruff pre-commit hooks with:

```shell
uv sync --group dev
uv run pre-commit install
```

Run the hooks against all files with:

```shell
uv run pre-commit run --all-files
```

## Security note

This project is a university prototype designed for a private local Ethernet network and is not intended to be run on a production network. It was developed locally for isolated lab use, and no passwords or similar security controls are configured for the MQTT broker or sensor connection. Do not expose this project on a shared, public, or production network.

## Frame decoding and measurement

The processor validates the producer's 7422-byte `TCD2` frame, reads the little-endian output count and ADC samples, and uses active pixels S1–S3648 (outputs 32–3679). It estimates the bright-background and darker-shadow levels, sets the edge threshold halfway between them, and interpolates the two threshold crossings to calculate a shadow width in pixels. A separate conversion applies `measurement.mm_per_pixel` to produce the diameter in millimeters. The method assumes one contiguous darker filament shadow in the frame.

Malformed frames, missing contrast, multiple shadows, and shadows clipped by the sensor edge are logged and not published. This is an initial measurement method; validate it against recorded sensor frames and reference diameters before relying on its measurements. The firmware repository supplies the frame protocol but does not provide a diameter algorithm or optical calibration.

## Sensor producer contract

The canonical Rust sensor/MQTT contract is documented in
[docs/producer-contract.md](docs/producer-contract.md). It records the binary `TCD2` frame layout, MQTT topics and QoS, sensor sample indices, exposure behavior, capture cadence, and consumer-side calibration implications.
