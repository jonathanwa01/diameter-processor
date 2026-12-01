import argparse
import logging
from collections.abc import Sequence
from pathlib import Path

from .config import load_config
from .mqtt_client import run_mqtt

LOG_FILE = Path("diameter-processor.log")


def _only_info(record: logging.LogRecord) -> bool:
    return record.levelno == logging.INFO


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
    log_options = parser.add_mutually_exclusive_group()
    log_options.add_argument(
        "--verbose", action="store_true", help="Enable debug logging."
    )
    log_options.add_argument(
        "--info-only",
        action="store_true",
        help="Show only INFO-level log messages.",
    )
    args = parser.parse_args(argv)

    log_level = logging.DEBUG if args.verbose else logging.INFO
    console_handler = logging.StreamHandler()
    console_handler.setLevel(log_level)
    file_handler = logging.FileHandler(LOG_FILE, mode="w", encoding="utf-8")
    file_handler.setLevel(log_level)
    if args.info_only:
        console_handler.addFilter(_only_info)
        file_handler.addFilter(_only_info)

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
