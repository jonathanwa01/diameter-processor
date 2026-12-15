import unittest
from types import SimpleNamespace
from unittest.mock import patch

import paho.mqtt.client as mqtt

from scripts.simulate_sensor import make_synthetic_reading
from src.config import AppConfig, MeasurementSettings, MqttSettings, TopicSettings
from src.mqtt_client import run_mqtt


class FakeMqttClient:
    def __init__(self, input_topic: str, input_payload: bytes):
        self.input_topic = input_topic
        self.input_payload = input_payload
        self.subscriptions: list[tuple[str, int]] = []
        self.published: list[tuple[str, object, int]] = []
        self.on_connect = None
        self.on_message = None

    def subscribe(self, topic: str, qos: int) -> tuple[int, int]:
        self.subscriptions.append((topic, qos))
        return mqtt.MQTT_ERR_SUCCESS, 1

    def publish(self, topic: str, payload: object, qos: int) -> object:
        self.published.append((topic, payload, qos))
        return SimpleNamespace(rc=mqtt.MQTT_ERR_SUCCESS)

    def connect(self, host: str, port: int, keepalive: int) -> None:
        self.connection = (host, port, keepalive)

    def loop_forever(self) -> None:
        self.on_connect(
            self,
            None,
            object(),
            SimpleNamespace(is_failure=False),
            None,
        )
        self.on_message(
            self,
            None,
            SimpleNamespace(topic=self.input_topic, payload=self.input_payload),
        )


class MqttClientTests(unittest.TestCase):
    def test_subscribes_to_pixel_topic_and_publishes_diameter(self):
        config = AppConfig(
            mqtt=MqttSettings(
                host="broker",
                port=1883,
                keepalive_seconds=60,
                client_id="test-client",
                username=None,
                password=None,
            ),
            topics=TopicSettings(
                input="optical-diameter/sensor/pixels",
                output="sensors/diameter",
            ),
            measurement=MeasurementSettings(mm_per_pixel=0.008),
        )
        payload = make_synthetic_reading(
            1,
            center_pixel=1500,
            peak_width_pixels=100,
            noise_stddev=0,
        )
        client = FakeMqttClient(config.topics.input, payload)

        with patch("src.mqtt_client.mqtt.Client", return_value=client):
            run_mqtt(config)

        self.assertEqual(client.subscriptions, [(config.topics.input, 0)])
        self.assertEqual(len(client.published), 1)
        topic, diameter_mm, qos = client.published[0]
        self.assertEqual(topic, config.topics.output)
        self.assertEqual(qos, 1)
        self.assertAlmostEqual(diameter_mm, 0.8)


if __name__ == "__main__":
    unittest.main()
