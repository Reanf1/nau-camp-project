"""启动器和 Uvicorn 共用文件日志配置。"""
import logging.config
from pathlib import Path

LOG_FILE = Path(__file__).resolve().parents[3] / "logs" / "backend.log"
_console = False
_level = "INFO"


def uvicorn_log_config() -> dict:
    handlers = {"file": {"class": "logging.FileHandler", "filename": str(LOG_FILE),
                         "encoding": "utf-8", "formatter": "standard"}}
    if _console:
        handlers["console"] = {"class": "logging.StreamHandler", "formatter": "standard"}
    return {
        "version": 1, "disable_existing_loggers": False,
        "formatters": {"standard": {"format": "%(asctime)s | %(levelname)s | %(name)s | %(message)s"}},
        "handlers": handlers, "root": {"level": _level, "handlers": list(handlers)},
        "loggers": {name: {"handlers": [], "propagate": True} for name in ("uvicorn", "uvicorn.error", "uvicorn.access")},
    }


def setup_logging(console: bool = False, level: str = "INFO") -> None:
    global _console, _level
    _console, _level = console, level.upper()
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    logging.config.dictConfig(uvicorn_log_config())
