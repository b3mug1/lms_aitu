from __future__ import annotations

import logging
import re
import sys
import time
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path

_LOG_LINE_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}Z?)\s*\|\s*"
    r"(?P<level>[A-Z]+)\s*\|\s*(?P<logger>[^|]+?)\s*\|\s*(?P<message>.*)$"
)
_REDACT_COOKIE_RE = re.compile(r"(MoodleSession=)[A-Za-z0-9._-]+", re.IGNORECASE)
_REDACT_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._-]+", re.IGNORECASE)
_LEVEL_ORDER = {
    "DEBUG": 10,
    "INFO": 20,
    "WARNING": 30,
    "ERROR": 40,
    "CRITICAL": 50,
}


class _UtcFormatter(logging.Formatter):
    converter = staticmethod(time.gmtime)


def _redact(text: str) -> str:
    text = _REDACT_COOKIE_RE.sub(r"\1[redacted]", text)
    return _REDACT_BEARER_RE.sub(r"\1[redacted]", text)


def attach_file_log_handler(
    logger_obj: logging.Logger,
    log_file: str | Path,
    level: str = "INFO",
) -> None:
    """Attach a UTF-8 rotating UTC file handler to the given logger if not already present."""
    path = Path(log_file)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        resolved = path.resolve()
        for existing in logger_obj.handlers:
            if isinstance(existing, RotatingFileHandler) and Path(existing.baseFilename).resolve() == resolved:
                return
        handler = RotatingFileHandler(
            resolved,
            maxBytes=1_000_000,
            backupCount=2,
            encoding="utf-8",
        )
    except OSError as exc:
        logging.getLogger(__name__).warning("Could not open service log %s: %s", path, exc)
        return

    handler.setLevel(getattr(logging, level.upper(), logging.INFO))
    handler.setFormatter(
        _UtcFormatter(
            "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%SZ",
        )
    )
    logger_obj.addHandler(handler)


def setup_logging(level: str = "INFO", log_file: str | Path | None = None) -> None:
    """Configure structured root logging and optional rotating service log file."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=numeric_level,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
        force=True,
    )
    if log_file is not None:
        attach_file_log_handler(logging.getLogger(), log_file, level=level)
    # Reduce noisy transport debug logs unless explicitly requested
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)


def _parse_log_file(path: Path, service: str, tail_lines: int) -> list[tuple[int, dict[str, str]]]:
    if not path.is_file():
        return []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            lines = list(deque(fh, maxlen=tail_lines))
    except OSError:
        return []

    entries: list[tuple[int, dict[str, str]]] = []
    for idx, raw in enumerate(lines):
        line = raw.rstrip("\r\n")
        if not line:
            continue
        match = _LOG_LINE_RE.match(line)
        if match:
            ts = match.group("ts").replace(" ", "T")
            if not ts.endswith("Z"):
                ts += "Z"
            entries.append(
                (
                    idx,
                    {
                        "timestamp": ts,
                        "level": match.group("level").strip().upper(),
                        "service": service,
                        "logger": match.group("logger").strip(),
                        "message": _redact(match.group("message").strip()),
                    },
                )
            )
        elif entries:
            prev = entries[-1][1]
            if len(prev["message"]) < 2000:
                prev["message"] = f"{prev['message']}\n{_redact(line)}"
    return entries


def read_service_logs(
    log_dir: str | Path,
    *,
    service: str = "all",
    level: str = "ALL",
    limit: int = 120,
) -> list[dict[str, str]]:
    """Read recent structured entries across bot and device API rotating log files."""
    base_dir = Path(log_dir)
    sources = {
        "bot": base_dir / "bot.log",
        "device-api": base_dir / "device-api.log",
    }
    selected = sources.items() if service == "all" else [(service, sources[service])] if service in sources else []
    min_level = _LEVEL_ORDER.get(level.upper(), 0)
    tail_lines = max(limit * 4, 400)

    combined: list[tuple[str, int, dict[str, str]]] = []
    for svc_name, path in selected:
        parsed = _parse_log_file(path, svc_name, tail_lines)
        if len(parsed) < limit:
            backup = Path(f"{path}.1")
            if backup.is_file():
                parsed = _parse_log_file(backup, svc_name, tail_lines) + [
                    (1_000_000 + idx, item) for idx, item in parsed
                ]
        for order_idx, item in parsed:
            item_level = _LEVEL_ORDER.get(item["level"], 20)
            if item_level < min_level:
                continue
            combined.append((item["timestamp"], order_idx, item))

    combined.sort(key=lambda row: (row[0], row[1]), reverse=True)
    return [row[2] for row in combined[:limit]]
