"""Expected operational failures with messages safe for the console."""
from typing import Any


class TrackerError(Exception):
    """A failure the command line can report without a traceback."""


class ConfigurationError(TrackerError, ValueError):
    """The application settings cannot be loaded or saved."""


class DisplayError(TrackerError):
    """The panel could not be initialized, written or put to sleep."""


class NetworkSetupError(TrackerError):
    """The setup network or its configuration portal could not run."""


class DataError(TrackerError):
    """A provider failure with optional redacted details for the panel."""

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        """Keep diagnostics separate from the short console message."""
        super().__init__(message)
        self.details = details
        self.status: int | None = None
        self.retry_at = 0.0
        self.transport = False


class WeatherError(DataError):
    """OpenWeather request or response failure."""


class TideError(DataError):
    """NOAA observation or tide prediction failure."""
