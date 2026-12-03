import logging
import os
from logging.handlers import RotatingFileHandler

_LOGGER_NAME = "laista"
_FORMAT = logging.Formatter("%(asctime)s %(levelname)s [%(module)s] %(message)s")


def get_logger(log_path=None):
    logger = logging.getLogger(_LOGGER_NAME)
    if not logger.handlers:
        logger.setLevel(os.environ.get("LOG_LEVEL", "INFO").upper())
        logger.propagate = False
        stream = logging.StreamHandler()
        stream.setFormatter(_FORMAT)
        logger.addHandler(stream)

    if log_path and not any(isinstance(h, RotatingFileHandler) for h in logger.handlers):
        os.makedirs(log_path, exist_ok=True)
        handler = RotatingFileHandler(os.path.join(str(log_path), "laista.log"),
                                      maxBytes=5 * 1024 * 1024, backupCount=10, encoding="utf-8")
        handler.setFormatter(_FORMAT)
        logger.addHandler(handler)
    return logger
