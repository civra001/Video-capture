from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path

import pandas as pd


COLUMNS = {
    "unified_video_id": "\u7edf\u4e00\u89c6\u9891ID",
    "original_url": "\u539f\u59cb\u94fe\u63a5",
    "title": "\u6807\u9898",
    "creator": "\u8fbe\u4eba\u6635\u79f0",
    "product_name": "\u5546\u54c1\u540d\u79f0",
    "publish_time": "\u53d1\u5e03\u65f6\u95f4",
    "play_count": "\u64ad\u653e\u91cf",
    "like_count": "\u70b9\u8d5e\u6570",
    "comment_count": "\u8bc4\u8bba\u6570",
    "share_count": "\u5206\u4eab\u6570",
    "source_file": "\u6765\u6e90\u6587\u4ef6",
    "source_keyword": "\u6765\u6e90\u5173\u952e\u8bcd",
    "source_label": "\u6765\u6e90\u6807\u7b7e",
    "download_status": "\u4e0b\u8f7d\u72b6\u6001",
    "local_video_path": "\u672c\u5730\u89c6\u9891\u8def\u5f84",
    "group_dir": "\u5206\u7ec4\u76ee\u5f55",
}

MANIFEST_COLUMNS = [
    ("package_sequence", "Package Sequence"),
    ("unified_video_id", "Unified Video ID"),
    ("original_url", "TikTok URL"),
    ("title", "Title"),
    ("creator", "Creator"),
    ("product_name", "Product Name"),
    ("publish_time", "Publish Time"),
    ("play_count", "Play Count"),
    ("like_count", "Like Count"),
    ("comment_count", "Comment Count"),
    ("share_count", "Share Count"),
    ("source_keyword", "Source Keyword"),
    ("source_label", "Source Label"),
    ("source_file", "Source File"),
    ("download_status", "Download Status"),
    ("package_item_dir", "Package Item Dir"),
    ("package_video_path", "Package Video Path"),
    ("package_metadata_json_path", "Package Metadata JSON Path"),
    ("package_metadata_csv_path", "Package Metadata CSV Path"),
    ("original_video_path", "Original Video Path"),
    ("original_group_dir", "Original Group Dir"),
    ("metadata_status", "Metadata Status"),
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build a success-only video package.")
    parser.add_argument("--success-csv", required=True, help="Path to result/successful_videos.csv.")
    parser.add_argument(
        "--output-dir",
        default="",
        help="Package output directory. Defaults to <batch>/success_videos.",
    )
    return parser.parse_args()


def safe_name(value: object, fallback: str) -> str:
    text = str(value or fallback).strip()
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text)
    return text[:160] or fallback


def read_value(row: pd.Series, column: str) -> str:
    value = row.get(column, "")
    if pd.isna(value):
        return ""
    return str(value)


def is_success_row(row: pd.Series) -> bool:
    status = read_value(row, COLUMNS["download_status"]).strip().lower()
    local_path = read_value(row, COLUMNS["local_video_path"]).strip().lower()
    return status == "success" and local_path.endswith(".mp4")


def copy_if_exists(source: Path, target: Path) -> str:
    if not source.exists():
        return ""
    shutil.copy2(source, target)
    return str(target.resolve())


def package_row(row: pd.Series, index: int, output_dir: Path) -> dict[str, str]:
    original_video_path = Path(read_value(row, COLUMNS["local_video_path"]).strip()).resolve()
    if not original_video_path.exists():
        raise FileNotFoundError(f"Missing video file: {original_video_path}")

    original_group_dir_text = read_value(row, COLUMNS["group_dir"]).strip()
    original_group_dir = Path(original_group_dir_text).resolve() if original_group_dir_text else original_video_path.parent
    original_metadata_json = original_group_dir / "metadata.json"
    original_metadata_csv = original_group_dir / "metadata.csv"
    flat_output = original_group_dir == original_video_path.parent and not original_metadata_json.exists()
    item_dir = output_dir / "videos" if flat_output else output_dir / safe_name(original_group_dir.name, f"video_{index:03d}")
    item_dir.mkdir(parents=True, exist_ok=True)

    package_video_path = item_dir / original_video_path.name
    shutil.copy2(original_video_path, package_video_path)

    package_metadata_json = copy_if_exists(original_metadata_json, item_dir / "metadata.json")
    package_metadata_csv = copy_if_exists(original_metadata_csv, item_dir / "metadata.csv")
    metadata_status = "complete" if package_metadata_json and package_metadata_csv else "partial_or_missing"

    return {
        "package_sequence": f"{index:03d}",
        "unified_video_id": read_value(row, COLUMNS["unified_video_id"]),
        "original_url": read_value(row, COLUMNS["original_url"]),
        "title": read_value(row, COLUMNS["title"]),
        "creator": read_value(row, COLUMNS["creator"]),
        "product_name": read_value(row, COLUMNS["product_name"]),
        "publish_time": read_value(row, COLUMNS["publish_time"]),
        "play_count": read_value(row, COLUMNS["play_count"]),
        "like_count": read_value(row, COLUMNS["like_count"]),
        "comment_count": read_value(row, COLUMNS["comment_count"]),
        "share_count": read_value(row, COLUMNS["share_count"]),
        "source_keyword": read_value(row, COLUMNS["source_keyword"]),
        "source_label": read_value(row, COLUMNS["source_label"]),
        "source_file": read_value(row, COLUMNS["source_file"]),
        "download_status": read_value(row, COLUMNS["download_status"]),
        "package_item_dir": str(item_dir.resolve()),
        "package_video_path": str(package_video_path.resolve()),
        "package_metadata_json_path": package_metadata_json,
        "package_metadata_csv_path": package_metadata_csv,
        "original_video_path": str(original_video_path),
        "original_group_dir": str(original_group_dir.resolve()),
        "metadata_status": metadata_status,
    }


def main() -> None:
    args = parse_args()
    success_csv = Path(args.success_csv).resolve()
    output_dir = Path(args.output_dir).resolve() if args.output_dir else success_csv.parent.parent / "success_videos"
    output_dir.mkdir(parents=True, exist_ok=True)

    source_df = pd.read_csv(success_csv, dtype=str, keep_default_na=False)
    selected_df = source_df[source_df.apply(is_success_row, axis=1)].copy()

    manifest_rows = [
        package_row(row, index, output_dir)
        for index, (_, row) in enumerate(selected_df.iterrows(), start=1)
    ]

    manifest_labels = [label for _, label in MANIFEST_COLUMNS]
    manifest_keys = [key for key, _ in MANIFEST_COLUMNS]
    manifest_df = pd.DataFrame(manifest_rows, columns=manifest_keys)
    manifest_df.columns = manifest_labels

    manifest_csv_path = output_dir / "success_video_manifest.csv"
    manifest_xlsx_path = output_dir / "success_video_manifest.xlsx"
    manifest_json_path = output_dir / "success_video_manifest.json"

    manifest_df.to_csv(manifest_csv_path, index=False, encoding="utf-8-sig")
    manifest_df.to_excel(manifest_xlsx_path, index=False)
    manifest_json_path.write_text(
        json.dumps(
            {
                "source_csv": str(success_csv),
                "output_dir": str(output_dir.resolve()),
                "source_rows": int(len(source_df)),
                "packaged_rows": len(manifest_rows),
                "skipped_rows": int(len(source_df) - len(selected_df)),
                "items": manifest_rows,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print(
        json.dumps(
            {
                "sourceRows": int(len(source_df)),
                "packagedRows": len(manifest_rows),
                "outputDir": str(output_dir.resolve()),
                "manifestCsvPath": str(manifest_csv_path.resolve()),
                "manifestXlsxPath": str(manifest_xlsx_path.resolve()),
                "manifestJsonPath": str(manifest_json_path.resolve()),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
