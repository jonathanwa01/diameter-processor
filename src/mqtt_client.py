import logging

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from src.errors import MeasurementError, WrongFormatError

from .config import AppConfig
from .utils import calculate_diameter_mm, calculate_diameter_pixels

logger = logging.getLogger(__name__)


def run_mqtt(config: AppConfig) -> None:
    """Subscribe to the configured input topic and publish transformed payloads."""
    client = mqtt.Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        client_id=config.mqtt.client_id,
    )
    if config.mqtt.username is not None and config.mqtt.password is not None:
        client.username_pw_set(config.mqtt.username, config.mqtt.password)

    def on_connect(
        client: mqtt.Client,
        userdata: object,
        flags: mqtt.ConnectFlags,
        reason_code: ReasonCode,
        properties: Properties | None,
    ) -> None:
        if reason_code.is_failure:
            logger.error("MQTT connection failed: %s", reason_code)
            return
        result, message_id = client.subscribe(config.topics.input, qos=0)
        if result != mqtt.MQTT_ERR_SUCCESS:
            logger.error(
                "Could not subscribe to topic %s (code %s)", config.topics.input, result
            )
            return
        logger.info("Subscribed to %s (message id %s)", config.topics.input, message_id)

    def on_message(
        client: mqtt.Client,
        userdata: object,
        message: mqtt.MQTTMessage,
    ) -> None:
        try:
            try:
                diameter_pixels = calculate_diameter_pixels(message.payload)
            except MeasurementError as e:
                logger.warning(
                    "Failed to calculate diameter for message from %s: %s",
                    message.topic,
                    e,
                )
                return
            except WrongFormatError as e:
                logger.warning(
                    "Received message with wrong format from %s: %s", message.topic, e
                )
                return

            logger.info(
                "Received %s bytes from %s, calculated diameter: %.2f pixels",
                len(message.payload),
                message.topic,
                diameter_pixels,
            )

            diameter_mm = calculate_diameter_mm(
                diameter_pixels, config.measurement.mm_per_pixel
            )
            logger.info(
                "Received %s bytes from %s, calculated diameter: %.2f mm",
                len(message.payload),
                message.topic,
                diameter_mm,
            )
            info = client.publish(config.topics.output, diameter_mm, qos=1)
            if info.rc != mqtt.MQTT_ERR_SUCCESS:
                raise RuntimeError(f"MQTT publish failed with code {info.rc}.")
        except Exception:
            logger.exception("Failed to process MQTT message from %s", message.topic)

    client.on_connect = on_connect
    client.on_message = on_message

    logger.info(
        "Connecting to MQTT broker %s:%s",
        config.mqtt.host,
        config.mqtt.port,
    )
    client.connect(
        config.mqtt.host,
        config.mqtt.port,
        config.mqtt.keepalive_seconds,
    )
    logger.info(
        "Connected to MQTT broker %s:%s",
        config.mqtt.host,
        config.mqtt.port,
    )
    client.loop_forever()
