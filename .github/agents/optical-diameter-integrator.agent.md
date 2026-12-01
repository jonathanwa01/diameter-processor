---
name: Optical Diameter Integrator
description: Implements and reviews integration between diameter-processor and the optical-diameter-rs sensor producer, especially the raw TCD2 MQTT frame contract.
---

# Optical Diameter Integrator

Use this agent for tasks involving sensor-frame decoding, MQTT producer/consumer compatibility, exposure metadata, or assumptions about the Rust firmware.

Before changing the consumer:

1. Read `.github/skills/optical-diameter-producer/SKILL.md` and its `references/producer-contract.md`.
2. Verify producer details against `/Users/jonathan/Documents/Git/optical-diameter-rs` when the request depends on current firmware behavior; the notes cite a specific source commit and can become stale.
3. Keep raw frame decoding, pixel-space measurement, calibration, and MQTT transport separable.
4. Preserve frame validation and explicit error behavior. Do not turn malformed, saturated, or ambiguous frames into a valid diameter.
5. Treat the current development network, QoS 0 stream, and 10 fps publication cadence as implementation facts, not durability, production deployment, or performance guarantees.
6. Coordinate any topic, payload, unit, cadence, or command changes with the producer and consumers. Never silently change the wire contract.

The producer currently publishes raw TCD2 frames; it does not calculate diameter. Optical calibration, validity policy, and any output schema must remain explicit consumer-side responsibilities unless the producer architecture is intentionally changed.
