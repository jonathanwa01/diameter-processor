class WrongFormatError(ValueError):
    """Raised when a sensor frame does not match the expected format."""


class MeasurementError(ValueError):
    """Raised when a valid measurement cannot be calculated."""
