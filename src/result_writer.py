from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.constants import DOWNLOAD_STATUS, LOCAL_VIDEO_PATH, ORIGINAL_LINK, RESULT_COLUMNS


class ResultWriter:
    def __init__(self, result_path: Path) -> None:
        self.result_path = result_path
        self.result_path.parent.mkdir(parents=True, exist_ok=True)
        self.rows_by_link: dict[str, dict[str, str]] = {}
        self._load_existing()

    def get_status(self, link: str) -> str:
        row = self.rows_by_link.get(link, {})
        return row.get(DOWNLOAD_STATUS, "").strip().lower()

    def get_row(self, link: str) -> dict[str, str] | None:
        row = self.rows_by_link.get(link)
        if not row:
            return None
        return dict(row)

    def is_success(self, link: str) -> bool:
        row = self.rows_by_link.get(link)
        if not row:
            return False
        if row.get(DOWNLOAD_STATUS, "").strip().lower() != "success":
            return False

        local_path = row.get(LOCAL_VIDEO_PATH, "").strip()
        if not local_path:
            return False
        return Path(local_path).exists()

    def upsert(self, row: dict[str, str]) -> None:
        link = row.get(ORIGINAL_LINK, "").strip()
        if not link:
            raise ValueError(f"Result row must include {ORIGINAL_LINK}.")

        normalized_row = {column: str(row.get(column, "")) for column in RESULT_COLUMNS}
        self.rows_by_link[link] = normalized_row
        self.save()

    def save(self) -> None:
        rows = list(self.rows_by_link.values())
        df = pd.DataFrame(rows, columns=RESULT_COLUMNS)
        temp_path = self.result_path.with_suffix(".tmp.csv")
        df.to_csv(temp_path, index=False, encoding="utf-8-sig")
        temp_path.replace(self.result_path)

    def _load_existing(self) -> None:
        if not self.result_path.exists():
            return

        df = pd.read_csv(
            self.result_path,
            dtype=str,
            keep_default_na=False,
            encoding="utf-8-sig",
        )

        for column in RESULT_COLUMNS:
            if column not in df.columns:
                df[column] = ""

        for _, row in df.iterrows():
            link = str(row.get(ORIGINAL_LINK, "")).strip()
            if not link:
                continue
            self.rows_by_link[link] = {
                column: str(row.get(column, "")) for column in RESULT_COLUMNS
            }
