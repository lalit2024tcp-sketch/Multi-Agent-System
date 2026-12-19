"""Console logging for the application package."""

import logging

from app.core.config import Settings, get_settings

_LEVELS = {
    "development": logging.DEBUG,
    "testing": logging.WARNING,
    "production": logging.INFO,
}
_HANDLER_NAME = "acme.application.console"
_FORMAT = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"


def setup_logging(settings: Settings | None = None) -> None:
    """Configure the app logger once, using the selected environment's level."""
    if settings is None:
        settings = get_settings()
    level = _LEVELS[settings.environment]
    logger = logging.getLogger("app")
    handler = next((h for h in logger.handlers if h.get_name() == _HANDLER_NAME), None)
    if handler is None:
        handler = logging.StreamHandler()
        handler.set_name(_HANDLER_NAME)
        logger.addHandler(handler)
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter(_FORMAT))
    logger.setLevel(level)
    logger.propagate = False
