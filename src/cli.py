import argparse
import logging
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from .config import load_config
from .mqtt_client import run_mqtt

LOG_DIR = Path("./.log")


def create_log_file() -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    return LOG_DIR / f"diameter-processor-{timestamp}.log"


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Process diameter sensor MQTT messages."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config/config.example.yaml"),
        help="Path to the YAML configuration file.",
    )
    parser.add_argument(
        "--verbose", action="store_true", help="Enable debug logging."
    )
    args = parser.parse_args(argv)

    log_level = logging.DEBUG if args.verbose else logging.INFO
    console_handler = logging.StreamHandler()
    console_handler.setLevel(log_level)
    file_handler = logging.FileHandler(create_log_file(), mode="w", encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    logging.basicConfig(
        level=logging.DEBUG,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[console_handler, file_handler],
        force=True,
    )
    logging.info("Using configuration file: %s", args.config)

    config = load_config(args.config)
    try:
        run_mqtt(config)
    except ConnectionRefusedError as e:
        logging.exception("Could not connect to MQTT broker: %s", e)
        raise SystemExit(1) from e
