# Rust sensor producer contract

This note records the producer behavior relevant to `diameter-processor`. It is based on the current local `optical-diameter` source. Recheck the source before relying on these facts after a producer update.

## System boundary and current status

- Producer hardware: ST NUCLEO-G474RE / STM32G474RET6, TCD1304DG linear CCD, and WIZ550io Ethernet module using a W5500.
- Rust firmware configures acquisition and streams raw frames through MQTT. The device does not publish computed diameters.
- `src/measurement.rs` in the producer is an idle stub. Diameter computation, filtering, calibration, and measurement validity remain consumer-side work.
- Each reading contains a single line of 3648 photosensitive samples. It is a projected-width signal, not a 2D cross-section or an ovality measurement.
- The detector's 8 µm pitch is not the object-space calibration. Do not derive a filament diameter in millimeters from that pitch alone.

## MQTT contract

The firmware uses MQTT 5 over TCP. Its current development settings in `src/config.rs` are:

| Topic | Direction | Payload |
|---|---|---|
| `optical-diameter/status` | device → broker | `online` or broker-sent `offline` |
| `optical-diameter/sensor/pixels` | device → broker | Binary pixel reading |
| `optical-diameter/sensor/health` | device → broker | JSON capture counters |
| `optical-diameter/sensor/exposure` | device → broker | Decimal exposure in microseconds |
| `optical-diameter/sensor/exposure/set` | broker → device | Decimal exposure in microseconds |

- Current broker address is `192.168.50.1:1883`; client ID is `optical-diameter`; keep-alive is 30 seconds.
- Current development network config gives the device `192.168.50.2/24` with no gateway; the PC is expected at `192.168.50.1/24`.
- The pixel publisher sends at QoS 0, approximately once every 100 ms (about 10 readings/s). This is a live stream, not a durable event log.
- Sensor acquisition can be faster than publication (about 135 frames/s at the default exposure). MQTT chooses fresh frames on its schedule; frames can be skipped. A single-slot channel also avoids building a queue behind a slow consumer.
- Health is published about once per second. The JSON keys are `uptime_s`, `readings`, `rejected`, `overruns`, and `restarts`.
- The development Mosquitto config enables anonymous access and binds only the development computer's direct-cable address and localhost. It is not suitable for a shared or production network.

## Binary pixel-reading format

The complete payload is exactly 7312 bytes. All integer fields and ADC samples are little-endian.

| Byte offset | Size | Meaning |
|---:|---:|---|
| 0 | 4 | Sequence number, `u32` |
| 4 | 8 | Capture uptime, `u64` microseconds |
| 12 | 4 | Exposure for this reading, `u32` microseconds |
| 16 | 7296 | 3648 raw ADC outputs, each `u16`, S1 first |

Expected decode shape in Python:

```python
header = struct.Struct("<IQI")
sequence, uptime_us, exposure_us = header.unpack_from(payload)
pixels = np.frombuffer(payload, dtype="<u2", count=3648, offset=16)
```

Validate the payload length before consuming samples. ADC samples are nominally 12-bit codes in `0..=4095`; reject codes outside that range. The sequence is a message number; gaps indicate lost MQTT deliveries and do not provide a wall-clock timestamp.

## Sample layout and interpretation

There are 3648 active pixels at 8 µm detector pitch (29.184 mm total detector length). The board sets `OutputPolarity::Direct`: the analog output decreases with increased light, so lower ADC code means brighter. This polarity is not carried in the MQTT payload; it comes from the current hardware/front-end configuration.

The producer's TCD1304 library computes a rounded mean and spread for the shielded dark-reference outputs for acquisition health checks. It does not apply those corrections to or normalize the raw MQTT samples. Pixel nonuniformity is documented (up to 10% PRNU and odd/even differences); flat-field correction requires a suitable reference frame and is not implemented by this raw stream.

## Exposure, capture timing, and health

- Default exposure is 100 µs; current accepted runtime range is 10 µs through 1,000,000 µs inclusive.
- Exposure commands are plain decimal integer text in microseconds; surrounding whitespace is accepted. Non-numeric or out-of-range commands are logged and ignored.
- The exposure shown in the frame header is the exposure actually used for that frame. Do not assume a command was applied until this field changes.
- An accepted exposure change restarts capture using the shortest valid frame period for that exposure.
- The master clock is currently 2 MHz. At 100 µs exposure the shortest frame period is 7.4 ms (about 135 captures/s); the MQTT publisher rate remains about 10/s.
- The monitor discards the first two frames after a start, counts implausible dark-reference spread, late frames, overruns, starts, and frames not handed off. Three consecutive implausible frames cause a capture restart.
- The sensor and ADC/DMA own frame alignment. A flat or invalid frame may arise from acquisition/alignment or saturation; consumers should report invalid processing rather than emit a plausible-looking measurement.
- Practical producer notes report saturation in ordinary room light at 100 µs on this bench setup. This is setup-specific guidance, not a universal exposure recommendation.

## Consumer-side implications

- Treat each valid frame as one instantaneous line readout with exposure metadata; the format has no wall-clock timestamp, device identifier, calibrated diameter, or motion/length coordinate.
- Do not infer filament length position from frame count or timestamps without a motion reference or an explicit speed assumption.
- A consumer can observe sequence gaps and health counters to diagnose dropped readings and restarted capture behavior, but these values are not a durable event history.
- The output diameter schema, units, calibration provenance, quality flags, and invalid-frame policy are consumer integration decisions; coordinate them with downstream subscribers.

## Source references

Producer repository: <https://git.tu-berlin.de/j.t.leh/optical-diameter>

Verified producer sources at commit `d4139355fd535f784bbfed060699171a6865dcfb`:

- `src/mqtt.rs`: topic behavior, pixel-reading encoding, cadence, QoS, reconnect behavior.
- `src/config.rs`: current network, broker, client ID, and topic settings.
- `src/sensor.rs`: exposure bounds/default, sample clock, frame monitor configuration, capture metadata.
- `src/board.rs`: current sensor supply and output polarity.
- `src/measurement.rs`: unimplemented measurement task.
- `libs/tcd1304/frame.rs`, `monitor.rs`, and `timing.rs`: output layout, dark reference, health counters, and timing constraints.
- `tools/mosquitto.conf`: development-only broker binding and anonymous access.

