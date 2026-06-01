from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

import pandas as pd
from openpyxl import load_workbook

from src.constants import (
    COMMENT_COUNT,
    CREATOR,
    LIKE_COUNT,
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
from src.utils import normalize_column_name, to_plain_str


LINK_COLUMN_KEYWORDS = ("链接", "视频链接", "url", "video", "tiktok")

FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    TITLE: ("标题", "视频标题", "内容", "描述", "title", "desc", "description"),
    CREATOR: (
        "达人昵称",
        "达人名称",
        "达人",
        "作者",
        "账号昵称",
        "昵称",
        "creator",
        "author",
        "user",
        "username",
        "nickname",
        "influencer",
    ),
    PRODUCT_NAME: ("商品名称", "商品", "产品名称", "product", "product name", "item"),
    PUBLISH_TIME: (
        "发布时间",
        "发布日期",
        "发布于",
        "publish",
        "publish time",
        "create time",
        "created time",
        "date",
        "time",
    ),
    PLAY_COUNT: ("播放量", "播放", "播放次数", "观看数", "views", "view count", "plays"),
    LIKE_COUNT: ("点赞数", "点赞", "like", "likes", "like count"),
    COMMENT_COUNT: ("评论数", "评论", "comment", "comments", "comment count"),
    SHARE_COUNT: ("分享数", "分享", "share", "shares", "share count"),
}

TIKTOK_URL_RE = re.compile(
    r"((?:https?://)?(?:(?:www|m|vm|vt)\.)?tiktok\.com/[^\s<>'\"\]\)]+)",
    re.IGNORECASE,
)


def load_excel(file_path: Path) -> pd.DataFrame:
    if not file_path.exists():
        raise FileNotFoundError(f"Excel file not found: {file_path}")
    if file_path.suffix.lower() != ".xlsx":
        raise ValueError("Only .xlsx files are supported in this MVP.")

    df = pd.read_excel(file_path, engine="openpyxl", dtype=str)
    df = df.fillna("")
    _inject_hyperlink_targets(df, file_path)
    df = _promote_embedded_header_row(df)
    return df


def _promote_embedded_header_row(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df

    first_row = [to_plain_str(value) for value in df.iloc[0].tolist()]
    normalized_first_row = {normalize_column_name(value) for value in first_row if value}
    header_tokens = {
        normalize_column_name(value)
        for value in (
            "视频链接",
            "播放量",
            "达人名称",
            "点赞数",
            "评论数",
            "转发数",
            "发布时间",
        )
    }
    token_hits = len(normalized_first_row & header_tokens)
    unnamed_columns = sum(1 for column in df.columns if str(column).startswith("Unnamed:"))

    if token_hits < 2 or unnamed_columns == 0:
        return df

    promoted = df.iloc[1:].copy()
    promoted.columns = [
        value if value else str(original)
        for value, original in zip(first_row, df.columns)
    ]
    return promoted.reset_index(drop=True).fillna("")


def _inject_hyperlink_targets(df: pd.DataFrame, file_path: Path) -> None:
    """Replace empty/non-link cell values with Excel hyperlink targets when present."""
    workbook = load_workbook(file_path, read_only=False, data_only=True)
    try:
        worksheet = workbook.worksheets[0]

        max_rows = min(len(df), max(worksheet.max_row - 1, 0))
        max_cols = min(len(df.columns), worksheet.max_column)

        for row_index in range(max_rows):
            excel_row = row_index + 2
            for col_index in range(max_cols):
                cell = worksheet.cell(row=excel_row, column=col_index + 1)
                if not cell.hyperlink or not cell.hyperlink.target:
                    continue
                target = str(cell.hyperlink.target)
                if "tiktok.com" not in target.lower():
                    continue

                current_value = to_plain_str(df.iat[row_index, col_index])
                if "tiktok.com" not in current_value.lower():
                    df.iat[row_index, col_index] = target
    finally:
        workbook.close()


def detect_link_columns(df: pd.DataFrame) -> list[dict[str, object]]:
    candidates: list[dict[str, object]] = []

    for column in df.columns:
        column_text = str(column)
        normalized_column = normalize_column_name(column_text)
        keyword_match = any(
            normalize_column_name(keyword) in normalized_column
            for keyword in LINK_COLUMN_KEYWORDS
        )

        series = df[column].map(to_plain_str)
        tiktok_cells = int(series.str.contains("tiktok.com", case=False, regex=False).sum())

        if keyword_match or tiktok_cells > 0:
            candidates.append(
                {
                    "column": column_text,
                    "keyword_match": keyword_match,
                    "tiktok_cells": tiktok_cells,
                    "non_empty_cells": int((series != "").sum()),
                }
            )

    return sorted(
        candidates,
        key=lambda item: (
            int(item["tiktok_cells"]),
            bool(item["keyword_match"]),
            int(item["non_empty_cells"]),
        ),
        reverse=True,
    )


def resolve_column_name(columns: Iterable[object], requested: str) -> str | None:
    requested_normalized = normalize_column_name(requested)
    for column in columns:
        column_text = str(column)
        if column_text == requested:
            return column_text
        if normalize_column_name(column_text) == requested_normalized:
            return column_text
    return None


def build_video_records(df: pd.DataFrame, link_column: str) -> list[dict[str, object]]:
    resolved_link_column = resolve_column_name(df.columns, link_column)
    if resolved_link_column is None:
        raise ValueError(f"Link column not found: {link_column}")

    alias_mapping = _resolve_field_columns(df.columns)
    records: list[dict[str, object]] = []
    seen_links: set[str] = set()

    for _, row in df.iterrows():
        raw_value = to_plain_str(row.get(resolved_link_column, ""))
        links = extract_tiktok_urls(raw_value)
        if not links:
            continue

        link = links[0]
        if link in seen_links:
            continue
        seen_links.add(link)

        source_row = {str(column): to_plain_str(row.get(column, "")) for column in df.columns}
        record: dict[str, object] = {
            ORIGINAL_LINK: link,
            TITLE: "",
            CREATOR: "",
            PRODUCT_NAME: "",
            PUBLISH_TIME: "",
            PLAY_COUNT: "",
            LIKE_COUNT: "",
            COMMENT_COUNT: "",
            SHARE_COUNT: "",
            SOURCE_ROW_KEY: source_row,
            SEQUENCE_KEY: len(records) + 1,
            VIDEO_ID_KEY: extract_video_id(link),
        }

        for output_field, source_column in alias_mapping.items():
            record[output_field] = to_plain_str(row.get(source_column, ""))

        records.append(record)

    return records


def extract_tiktok_urls(value: str) -> list[str]:
    text = to_plain_str(value)
    if not text:
        return []

    urls: list[str] = []
    for match in TIKTOK_URL_RE.finditer(text):
        url = match.group(1).strip().rstrip(".,;，。)")
        if not url.lower().startswith(("http://", "https://")):
            url = "https://" + url
        urls.append(url)
    return urls


def extract_video_id(url: str) -> str:
    match = re.search(r"/video/(\d+)", to_plain_str(url))
    if match:
        return match.group(1)
    return ""


def _resolve_field_columns(columns: Iterable[object]) -> dict[str, str]:
    normalized_columns = {normalize_column_name(str(column)): str(column) for column in columns}
    mapping: dict[str, str] = {}

    for output_field, aliases in FIELD_ALIASES.items():
        for alias in aliases:
            normalized_alias = normalize_column_name(alias)
            if normalized_alias in normalized_columns:
                mapping[output_field] = normalized_columns[normalized_alias]
                break

        if output_field in mapping:
            continue

        for normalized_column, original_column in normalized_columns.items():
            if any(normalize_column_name(alias) in normalized_column for alias in aliases):
                mapping[output_field] = original_column
                break

    return mapping
