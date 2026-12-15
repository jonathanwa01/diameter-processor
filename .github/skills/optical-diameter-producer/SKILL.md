---
name: optical-diameter-producer
description: Use when working with raw MQTT readings from the optical-diameter Rust sensor firmware, including pixel payload decoding, layout, exposure commands, producer cadence, and integration assumptions.
---

# Optical diameter sensor producer

Use this skill when changing the consumer's frame decoder, MQTT integration, or assumptions about the sensor data. The producer is the separate Rust repository at `/Users/jonathan/Documents/Git/optical-diameter`.

Read [the producer contract](../../../docs/producer-contract.md) for the verified wire format, topic contract, sensor layout, runtime behavior, and source provenance.

## Integration guardrails

- Treat the Rust producer's raw pixel-reading format as the input contract; preserve exact offsets, little-endian encodings, and rejection of malformed readings.
- The producer publishes raw ADC codes, not a diameter. The firmware's `measurement.rs` is currently a stub; do not assume it applies calibration or filters the frames.
- `optical-diameter/sensor/pixels` is published at QoS 0. Readings can be lost; do not promise durable delivery, replay, or exactly-once processing.
- The frame cadence is about 10 frames/s, while the sensor can capture faster. The producer intentionally selects fresh frames and may skip frames; its `unpublished` counter is not by itself a sensor-failure signal.
- Interpret frame indices and ADC polarity from the producer contract. The current board is configured for direct polarity (lower code means brighter), but this is an analog-front-end assumption, not metadata in each frame.
- The 8 µm sensor pitch is detector-plane pixel spacing, not a calibrated object-plane scale. Keep `mm_per_pixel` based on optical calibration and reference measurements.
- The development IP addresses, anonymous broker, and QoS choices are implementation settings, not a production deployment/security guarantee.
- If changing topic names, payload fields, units, cadence, or exposure semantics, coordinate the producer and consumer together. Do not silently alter the wire contract.

