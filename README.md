# diameter-processor

An MQTT processor for converting TCD1304 sensor readings into calibrated
filament-diameter measurements.

## Project layout

- `config/config.dev.yaml` documents local broker and topic settings.
- `src/config.py` loads and validates the YAML configuration.
- `src/mqtt_client.py` subscribes to the input topic and publishes transformed payloads.
- `src/utils.py` contains the pixel-reading diameter calculation and reusable peak-width measurement.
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

Use `--verbose` to enable debug logging. Each run creates a timestamped log file
in `./.log`, named `diameter-processor-YYYYMMDD-HHMMSS-ffffff.log`. The log
directory is ignored by Git.

```shell
uv run main.py --config config/config.yaml --verbose
```

Run the unit tests with:

```shell
uv run -m unittest discover -s tests
```

## Run with Docker Compose

Start the broker and processor together with:

```shell
docker compose up --build
```

The broker listens on all host interfaces at port 1883 by default so the
producer at `192.168.50.2` can connect through the configured direct Ethernet
interface at `192.168.50.1`. The host interface must be configured as
`192.168.50.1/24` before starting the stack. Restrict the published port to the
local machine when the sensor is not attached:

```shell
MQTT_BIND_ADDRESS=127.0.0.1 docker compose up --build
```

Because this broker is exposed on the host network, do not use this Compose
stack on an untrusted or shared network.

The processor connects to the broker as `mosquitto:1883` on the Compose network.
The sensor publishes pixel readings to `optical-diameter/sensor/pixels`; the
processor publishes an ASCII decimal diameter in millimeters to
`sensors/diameter`. If the broker requires credentials, export `MQTT_USERNAME`
and `MQTT_PASSWORD` before starting Compose.

### Run a local broker and simulator in Docker

To test the processor without the sensor or the producer's Compose project, start
the standalone simulation stack:

```shell
docker compose -f compose.simulator.yaml up --build
```

This starts Mosquitto, the processor, and the synthetic sensor publisher. The
simulator sends readings to `optical-diameter/sensor/pixels`; the processor logs its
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

The plotting script supports saved captures, a live view of the processor's
configured MQTT input topic, and a live view of its processed diameter output.
The raw-input view displays a rolling pixel heatmap, the latest 3648-pixel
profile, the current shadow-width estimate, and producer health counters. The
heatmap's vertical axis is local delivery order, not calibrated time or
filament length; pixel readings do not include a wall-clock timestamp or motion
reference.

With the Compose stack running, use the host-side development configuration to
plot raw sensor frames:

```shell
uv run python scripts/plot_capture.py --live --config config/config.dev.yaml
```

To plot the processor's calculated diameter values from the configured output
topic, run:

```shell
uv run python scripts/plot_capture.py --live-output --config config/config.dev.yaml
```

The output plot retains the latest 100 measurements by default; change this
with `--history`, for example `--history 200`. The raw-input plot also
subscribes to `optical-diameter/sensor/health`. Its exposure field sends the
producer's documented command to `optical-diameter/sensor/exposure/set`; the
exposure shown in the plot is taken from each received reading. This is a
visualization of the incoming data, not a validation of measurement accuracy.

## Synthetic MQTT sensor

To exercise the processor without the sensor, run a synthetic pixel-reading
publisher against a local MQTT broker:

```shell
uv run python scripts/simulate_sensor.py --host localhost
```

It publishes valid 7312-byte readings to `optical-diameter/sensor/pixels` at 10 readings/s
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

The processor validates the producer's 7312-byte pixel reading, reads the little-endian sequence, uptime, exposure, and 3648 ADC samples, and uses pixels S1–S3648. It estimates the bright-background and darker-shadow levels, sets the edge threshold halfway between them, and interpolates the two threshold crossings to calculate a shadow width in pixels. A separate conversion applies `measurement.mm_per_pixel` to produce the diameter in millimeters. The method assumes one contiguous darker filament shadow in the reading.

Malformed frames, missing contrast, multiple shadows, and shadows clipped by the sensor edge are logged and not published. This is an initial measurement method; validate it against recorded sensor frames and reference diameters before relying on its measurements. The firmware repository supplies the frame protocol but does not provide a diameter algorithm or optical calibration.

## Sensor producer contract

The canonical Rust sensor/MQTT contract is documented in
[docs/producer-contract.md](docs/producer-contract.md). It records the binary pixel-reading layout, MQTT topics and QoS, sensor sample indices, exposure behavior, capture cadence, and consumer-side calibration implications.
