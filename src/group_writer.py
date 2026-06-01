from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from src.constants import (
    COMMENT_COUNT,
    CREATOR,
    DOWNLOAD_STATUS,
    ERROR_REASON,
    GROUP_DIR,
    LIKE_COUNT,
    LOCAL_VIDEO_PATH,
    METADATA_CSV_PATH,
    METADATA_JSON_PATH,
    ORIGINAL_LINK,
    PLAY_COUNT,
    PRODUCT_NAME,
    PUBLISH_TIME,
    SEQUENCE_KEY,
    SHARE_COUNT,
    SOURCE_ROW_KEY,
    TITLE,
    VIDEO_ID_KEY,
)
from src.utils import sanitize_filename, to_plain_str


STANDARD_FIELDS = [
    ORIGINAL_LINK,
    TITLE,
    CREATOR,
    PRODUCT_NAME,
    PUBLISH_TIME,
    PLAY_COUNT,
    LIKE_COUNT,
    COMMENT_COUNT,
    SHARE_COUNT,
]


@dataclass(frozen=True)
class GroupPaths:
    group_dir: Path
    video_template: Path
    metadata_json: Path
    metadata_csv: Path
    base_name: str


class GroupWriter:
    def __init__(self, videos_dir: Path, source_file: Path, link_column: str) -> None:
        self.videos_dir = videos_dir
        self.source_file = source_file
        self.link_column = link_column
        self.videos_dir.mkdir(parents=True, exist_ok=True)

    def paths_for_record(self, record: dict[str, Any]) -> GroupPaths:
        base_name = self._base_name(record)
        group_dir = self.videos_dir / base_name
        return GroupPaths(
            group_dir=group_dir,
            video_template=group_dir / f"{base_name}.%(ext)s",
            metadata_json=group_dir / "metadata.json",
            metadata_csv=group_dir / "metadata.csv",
            base_name=base_name,
        )

    def write_metadata(
        self,
        record: dict[str, Any],
        status: str,
        local_video_path: str = "",
        error: str = "",
    ) -> GroupPaths:
        paths = self.paths_for_record(record)
        paths.group_dir.mkdir(parents=True, exist_ok=True)

        source_row = record.get(SOURCE_ROW_KEY, {})
        if not isinstance(source_row, dict):
            source_row = {}

        standard_fields = {
            field: to_plain_str(record.get(field, "")) for field in STANDARD_FIELDS
        }

        metadata = {
            "source_file": str(self.source_file.resolve()),
            "link_column": self.link_column,
            "group_dir": str(paths.group_dir.resolve()),
            "source_row": source_row,
            "standard_fields": standard_fields,
            "download": {
                DOWNLOAD_STATUS: status,
                LOCAL_VIDEO_PATH: local_video_path,
                ERROR_REASON: error,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            },
        }

        paths.metadata_json.write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        csv_row = dict(source_row)
        csv_row.update(standard_fields)
        csv_row[DOWNLOAD_STATUS] = status
        csv_row[LOCAL_VIDEO_PATH] = local_video_path
        csv_row[GROUP_DIR] = str(paths.group_dir.resolve())
        csv_row[METADATA_JSON_PATH] = str(paths.metadata_json.resolve())
        csv_row[METADATA_CSV_PATH] = str(paths.metadata_csv.resolve())
        csv_row[ERROR_REASON] = error
        pd.DataFrame([csv_row]).to_csv(paths.metadata_csv, index=False, encoding="utf-8-sig")
        return paths

    def organize_existing_video(
        self,
        record: dict[str, Any],
        existing_video_path: str,
    ) -> str:
        paths = self.paths_for_record(record)
        paths.group_dir.mkdir(parents=True, exist_ok=True)

        current_path = Path(existing_video_path)
        if not current_path.exists():
            found = self._find_existing_group_file(paths, record)
            return str(found.resolve()) if found else existing_video_path

        target_path = paths.group_dir / f"{paths.base_name}{current_path.suffix}"
        try:
            if current_path.resolve() == target_path.resolve():
                return str(target_path.resolve())
        except FileNotFoundError:
            pass

        if target_path.exists():
            return str(target_path.resolve())

        current_path.replace(target_path)
        return str(target_path.resolve())

    def _find_existing_group_file(
        self,
        paths: GroupPaths,
        record: dict[str, Any],
    ) -> Path | None:
        video_id = to_plain_str(record.get(VIDEO_ID_KEY, ""))
        if video_id:
            matches = sorted(paths.group_dir.glob(f"*{video_id}.*"))
            for match in matches:
                if match.is_file() and match.name not in {"metadata.json", "metadata.csv"}:
                    return match

        for match in sorted(paths.group_dir.iterdir()) if paths.group_dir.exists() else []:
            if match.is_file() and match.name not in {"metadata.json", "metadata.csv"}:
                return match
        return None

    def _base_name(self, record: dict[str, Any]) -> str:
        sequence = self._sequence(record)
        creator = sanitize_filename(record.get(CREATOR, ""), max_length=50)
        play_count = sanitize_filename(record.get(PLAY_COUNT, ""), max_length=24)
        video_id = to_plain_str(record.get(VIDEO_ID_KEY, ""))

        if not video_id:
            video_id = self._short_hash(to_plain_str(record.get(ORIGINAL_LINK, "")))

        if creator and play_count:
            raw_name = f"{sequence:03d}_{creator}_{play_count}_{video_id}"
        else:
            raw_name = f"{sequence:03d}_video_{video_id}"

        return sanitize_filename(raw_name, max_length=150) or f"{sequence:03d}_video"

    def _sequence(self, record: dict[str, Any]) -> int:
        try:
            return int(record.get(SEQUENCE_KEY, 0))
        except (TypeError, ValueError):
            return 0

    def _short_hash(self, value: str) -> str:
        return hashlib.sha1(value.encode("utf-8")).hexdigest()[:12]
