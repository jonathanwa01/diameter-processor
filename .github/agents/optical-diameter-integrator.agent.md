---
name: Optical Diameter Integrator
description: Implements and reviews integration between diameter-processor and the optical-diameter-rs sensor producer, especially the raw pixel MQTT contract.
---

# Optical Diameter Integrator

Use this agent for tasks involving sensor-reading decoding, MQTT producer/consumer compatibility, exposure metadata, or assumptions about the Rust firmware.

Before changing the consumer:

1. Read `.github/skills/optical-diameter-producer/SKILL.md` and the canonical [producer contract](../../docs/producer-contract.md).
2. Keep raw reading decoding, pixel-space measurement, calibration, and MQTT transport separable.
3. Preserve reading validation and explicit error behavior. Do not turn malformed, saturated, or ambiguous readings into a valid diameter.
4. Treat the current development network, QoS 0 stream, and 10 fps publication cadence as implementation facts, not durability, production deployment, or performance guarantees.
5. Coordinate any topic, payload, unit, cadence, or command changes with the producer and consumers. Never silently change the wire contract.

The producer currently publishes raw 7312-byte pixel readings; it does not calculate diameter. Optical calibration, validity policy, and any output schema must remain explicit consumer-side responsibilities unless the producer architecture is intentionally changed.
