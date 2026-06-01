from __future__ import annotations

import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any


INVALID_FILENAME_CHARS = r'<>:"/\|?*'


def ensure_directories(output_dir: Path) -> dict[str, Path]:
    videos_dir = output_dir / "videos"
    logs_dir = output_dir / "logs"
    result_dir = output_dir / "result"

    for directory in (videos_dir, logs_dir, result_dir):
        directory.mkdir(parents=True, exist_ok=True)

    return {
        "base": output_dir,
        "videos": videos_dir,
        "logs": logs_dir,
        "result": result_dir,
    }


def setup_logging(logs_dir: Path) -> Path:
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = logs_dir / f"download_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.handlers.clear()

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.INFO)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(logging.Formatter("%(levelname)s | %(message)s"))
    console_handler.setLevel(logging.INFO)

    root_logger.addHandler(file_handler)
    root_logger.addHandler(console_handler)
    return log_file


def to_plain_str(value: Any) -> str:
    if value is None:
        return ""

    try:
        import pandas as pd

        if pd.isna(value):
            return ""
    except Exception:
        pass

    text = str(value).strip()
    if text.lower() in {"nan", "none", "nat"}:
        return ""
    return text


def normalize_column_name(value: str) -> str:
    return re.sub(r"\s+", "", to_plain_str(value)).lower()


def sanitize_filename(value: Any, max_length: int = 80) -> str:
    text = to_plain_str(value)
    if not text:
        return ""

    translation = str.maketrans({char: "_" for char in INVALID_FILENAME_CHARS})
    text = text.translate(translation)
    text = re.sub(r"[\x00-\x1f]", "_", text)
    text = re.sub(r"\s+", "_", text)
    text = re.sub(r"_+", "_", text).strip(" ._")

    if len(text) > max_length:
        text = text[:max_length].rstrip(" ._")

    return text
