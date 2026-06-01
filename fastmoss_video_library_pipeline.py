from __future__ import annotations

import argparse
import glob
import logging
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from src.constants import (
    COMMENT_COUNT,
    CREATOR,
    DOWNLOAD_STATUS,
    ERROR_REASON,
    GROUP_DIR,
    LIKE_COUNT,
    LOCAL_VIDEO_PATH,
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
from src.excel_reader import (
    build_video_records,
    detect_link_columns,
    extract_tiktok_urls,
    extract_video_id,
    load_excel,
    resolve_column_name,
)
from src.group_writer import GroupWriter
from src.result_writer import ResultWriter
from src.utils import setup_logging, to_plain_str


SOURCE_FILE = "来源文件"
SOURCE_KEYWORD = "来源关键词"
SOURCE_LABEL = "来源标签"
SOURCE_TASK_ID = "来源任务ID"
SOURCE_ROW_COUNT = "来源次数"
UNIFIED_VIDEO_ID = "统一视频ID"
FAILED_AUDIO_ONLY = "failed_audio_only"
VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}

ENRICHED_COLUMNS = [
    UNIFIED_VIDEO_ID,
    DOWNLOAD_STATUS,
    LOCAL_VIDEO_PATH,
    GROUP_DIR,
    ERROR_REASON,
    SOURCE_FILE,
    SOURCE_KEYWORD,
    SOURCE_LABEL,
    SOURCE_TASK_ID,
]

MASTER_COLUMNS = [
    UNIFIED_VIDEO_ID,
    ORIGINAL_LINK,
    TITLE,
    CREATOR,
    PRODUCT_NAME,
    PUBLISH_TIME,
    PLAY_COUNT,
    LIKE_COUNT,
    COMMENT_COUNT,
    SHARE_COUNT,
    SOURCE_FILE,
    SOURCE_KEYWORD,
    SOURCE_LABEL,
    SOURCE_TASK_ID,
    SOURCE_ROW_COUNT,
    DOWNLOAD_STATUS,
    LOCAL_VIDEO_PATH,
    GROUP_DIR,
    ERROR_REASON,
]


@dataclass
class SourceDataset:
    file_path: Path
    source_keyword: str
    source_label: str
    source_task_id: str
    link_column: str
    df: pd.DataFrame
    records: list[dict[str, Any]]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Merge multiple FastMoss exports, dedupe by TikTok video, download to a "
            "unified local video library, and write enriched source tables."
        )
    )
    parser.add_argument(
        "--input",
        action="append",
        required=True,
        help="Input .xlsx/.csv path or glob. Can be passed multiple times.",
    )
    parser.add_argument(
        "--output-dir",
        default="video_library",
        help="Unified video library output directory.",
    )
    parser.add_argument(
        "--link-column",
        default="",
        help="Optional explicit TikTok video URL column name.",
    )
    parser.add_argument(
        "--source-keyword",
        default="",
        help="Optional keyword tag for all inputs. Defaults to the input filename stem.",
    )
    parser.add_argument(
        "--source-label",
        default="",
        help="Optional source label for all inputs. Defaults to the input filename stem.",
    )
    parser.add_argument(
        "--source-task-id",
        default="",
        help="Optional source task id for all inputs.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Limit number of unique videos processed in this run.",
    )
    parser.add_argument(
        "--min-play-count",
        type=int,
        default=0,
        help="Only download videos with playback count greater than or equal to this value. Use 0 to disable.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Merge and write outputs without downloading videos.",
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="Only retry rows previously marked failed in the master result.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Number of parallel download workers. Keep low to reduce TikTok rate-limit risk.",
    )
    parser.add_argument(
        "--flat-videos",
        action="store_true",
        help="Write downloaded video files directly under videos/ instead of one folder per video.",
    )
    parser.add_argument(
        "--no-enriched-xlsx",
        action="store_true",
        help="Only write enriched CSV files, not .xlsx copies.",
    )
    return parser.parse_args()


def expand_input_patterns(patterns: list[str]) -> list[Path]:
    paths: list[Path] = []
    for pattern in patterns:
        path = Path(pattern).expanduser()
        if any(char in str(path) for char in "*?[]"):
            matches = sorted(glob.glob(str(path), recursive=True))
            paths.extend(Path(match) for match in matches if Path(match).is_file())
        elif path.is_file():
            paths.append(path)
        else:
            raise FileNotFoundError(f"Input file not found: {pattern}")

    unique_paths: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        resolved = str(path.resolve()).lower()
        if resolved in seen:
            continue
        seen.add(resolved)
        unique_paths.append(path.resolve())
    return unique_paths


def library_paths(output_dir: Path) -> dict[str, Path]:
    output_dir = output_dir.expanduser().resolve()
    paths = {
        "base": output_dir,
        "videos": output_dir / "videos",
        "result": output_dir / "result",
        "enriched": output_dir / "result" / "enriched",
        "success_only": output_dir / "result" / "success_only",
        "logs": output_dir / "logs",
    }
    for path in paths.values():
        path.mkdir(parents=True, exist_ok=True)
    return paths


def load_table(file_path: Path) -> pd.DataFrame:
    suffix = file_path.suffix.lower()
    if suffix == ".xlsx":
        return load_excel(file_path)
    if suffix == ".csv":
        return pd.read_csv(file_path, dtype=str, keep_default_na=False, encoding="utf-8-sig").fillna("")
    raise ValueError(f"Unsupported input type: {file_path}. Use .xlsx or .csv.")


def choose_link_column(df: pd.DataFrame, explicit_column: str) -> str:
    if explicit_column:
        resolved = resolve_column_name(df.columns, explicit_column)
        if resolved is None:
            columns = ", ".join(str(column) for column in df.columns)
            raise ValueError(f"Could not find link column '{explicit_column}'. Available columns: {columns}")
        return resolved

    candidates = detect_link_columns(df)
    candidates = [candidate for candidate in candidates if int(candidate["tiktok_cells"]) > 0]
    if not candidates:
        columns = ", ".join(str(column) for column in df.columns)
        raise ValueError(
            "No TikTok video URL column was detected. This input cannot be downloaded "
            f"without a TikTok link column. Available columns: {columns}"
        )

    ranked: list[tuple[int, int, int, str]] = []
    for candidate in candidates:
        column = str(candidate["column"])
        series = df[column].map(to_plain_str)
        video_cells = int(series.str.contains("/video/", case=False, regex=False).sum())
        name_score = 1 if any(token in column.lower() for token in ("视频", "video")) else 0
        ranked.append(
            (
                video_cells,
                name_score,
                int(candidate["tiktok_cells"]),
                column,
            )
        )

    ranked.sort(reverse=True)
    return ranked[0][3]


def source_value(default: str, override: str) -> str:
    return override.strip() or default


def load_source_dataset(
    file_path: Path,
    explicit_link_column: str = "",
    source_keyword: str = "",
    source_label: str = "",
    source_task_id: str = "",
) -> SourceDataset:
    df = load_table(file_path)
    link_column = choose_link_column(df, explicit_link_column)
    records = build_video_records(df, link_column)
    keyword = source_value(file_path.stem, source_keyword)
    label = source_value(file_path.stem, source_label)
    task_id = source_value("", source_task_id)

    for record in records:
        record[SOURCE_FILE] = str(file_path.resolve())
        record[SOURCE_KEYWORD] = keyword
        record[SOURCE_LABEL] = label
        record[SOURCE_TASK_ID] = task_id
        record["_link_column"] = link_column

    return SourceDataset(
        file_path=file_path,
        source_keyword=keyword,
        source_label=label,
        source_task_id=task_id,
        link_column=link_column,
        df=df,
        records=records,
    )


def record_key(record: dict[str, Any]) -> str:
    video_id = to_plain_str(record.get(VIDEO_ID_KEY, ""))
    if video_id:
        return f"id:{video_id}"
    return f"url:{to_plain_str(record.get(ORIGINAL_LINK, '')).lower()}"


def join_values(values: set[str]) -> str:
    return " | ".join(sorted(value for value in values if value))


def merge_records(datasets: list[SourceDataset]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    source_sets: dict[str, dict[str, set[str]]] = {}

    for dataset in datasets:
        for record in dataset.records:
            key = record_key(record)
            if key not in merged:
                merged[key] = dict(record)
                merged[key][SOURCE_ROW_COUNT] = "0"
                source_sets[key] = {
                    SOURCE_FILE: set(),
                    SOURCE_KEYWORD: set(),
                    SOURCE_LABEL: set(),
                    SOURCE_TASK_ID: set(),
                }

            target = merged[key]
            for field in (TITLE, CREATOR, PRODUCT_NAME, PUBLISH_TIME, PLAY_COUNT, LIKE_COUNT, COMMENT_COUNT, SHARE_COUNT):
                if not to_plain_str(target.get(field, "")) and to_plain_str(record.get(field, "")):
                    target[field] = record[field]

            source_sets[key][SOURCE_FILE].add(to_plain_str(record.get(SOURCE_FILE, "")))
            source_sets[key][SOURCE_KEYWORD].add(to_plain_str(record.get(SOURCE_KEYWORD, "")))
            source_sets[key][SOURCE_LABEL].add(to_plain_str(record.get(SOURCE_LABEL, "")))
            source_sets[key][SOURCE_TASK_ID].add(to_plain_str(record.get(SOURCE_TASK_ID, "")))
            target[SOURCE_ROW_COUNT] = str(int(target.get(SOURCE_ROW_COUNT, "0") or "0") + 1)

    rows = list(merged.values())
    rows.sort(key=lambda row: to_plain_str(row.get(ORIGINAL_LINK, "")))
    for index, row in enumerate(rows, start=1):
        key = record_key(row)
        row[SEQUENCE_KEY] = index
        row[UNIFIED_VIDEO_ID] = to_plain_str(row.get(VIDEO_ID_KEY, "")) or record_key(row).replace(":", "_")
        for field in (SOURCE_FILE, SOURCE_KEYWORD, SOURCE_LABEL, SOURCE_TASK_ID):
            row[field] = join_values(source_sets[key][field])
    return rows


def load_existing_master(master_path: Path) -> dict[str, dict[str, str]]:
    if not master_path.exists():
        return {}
    df = pd.read_csv(master_path, dtype=str, keep_default_na=False, encoding="utf-8-sig").fillna("")
    rows: dict[str, dict[str, str]] = {}
    for _, row in df.iterrows():
        link = to_plain_str(row.get(ORIGINAL_LINK, ""))
        if link:
            rows[link] = {str(column): to_plain_str(row.get(column, "")) for column in df.columns}
    return rows


def apply_existing_status(records: list[dict[str, Any]], existing: dict[str, dict[str, str]]) -> None:
    for record in records:
        existing_row = existing.get(to_plain_str(record.get(ORIGINAL_LINK, "")))
        if not existing_row:
            continue
        for field in (DOWNLOAD_STATUS, LOCAL_VIDEO_PATH, GROUP_DIR, ERROR_REASON):
            value = to_plain_str(existing_row.get(field, ""))
            if value:
                record[field] = value
        status = to_plain_str(record.get(DOWNLOAD_STATUS, "")).lower()
        local_path = to_plain_str(record.get(LOCAL_VIDEO_PATH, ""))
        if local_path and is_existing_non_video_path(local_path) and not status.startswith("failed"):
            record[DOWNLOAD_STATUS] = FAILED_AUDIO_ONLY
            record[ERROR_REASON] = (
                "Existing downloaded file is not a supported video file: "
                f"{local_path}"
            )


def is_existing_success(record: dict[str, Any]) -> bool:
    if to_plain_str(record.get(DOWNLOAD_STATUS, "")).lower() != "success":
        return False
    local_path = to_plain_str(record.get(LOCAL_VIDEO_PATH, ""))
    return is_supported_video_path(local_path)


def is_supported_video_path(local_path: str) -> bool:
    path_text = to_plain_str(local_path)
    if not path_text:
        return False
    path = Path(path_text)
    return path.exists() and path.suffix.lower() in VIDEO_EXTENSIONS


def is_existing_non_video_path(local_path: str) -> bool:
    path_text = to_plain_str(local_path)
    if not path_text:
        return False
    path = Path(path_text)
    return path.exists() and path.suffix.lower() not in VIDEO_EXTENSIONS


def select_records_for_run(
    records: list[dict[str, Any]],
    limit: int | None,
    retry_failed: bool,
    min_play_count: int = 0,
) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    for record in records:
        status = to_plain_str(record.get(DOWNLOAD_STATUS, "")).lower()
        if retry_failed and not status.startswith("failed"):
            continue
        if not retry_failed and is_existing_success(record):
            continue
        if min_play_count > 0 and parse_count(record.get(PLAY_COUNT, "")) < min_play_count:
            record.setdefault(DOWNLOAD_STATUS, "skipped_low_play_count")
            continue
        selected.append(record)

    if limit is not None:
        selected = selected[:limit]
    return selected


def parse_count(value: Any) -> int:
    text = to_plain_str(value).replace(",", "").replace(" ", "")
    if not text:
        return 0

    multiplier = 1.0
    lowered = text.lower()
    suffix_multipliers = (
        ("万", 10000),
        ("w", 10000),
        ("k", 1000),
        ("m", 1000000),
    )
    for suffix, suffix_multiplier in suffix_multipliers:
        if lowered.endswith(suffix):
            multiplier = float(suffix_multiplier)
            text = text[: -len(suffix)]
            break

    match = re.search(r"\d+(?:\.\d+)?", text)
    if not match:
        return 0
    return int(float(match.group(0)) * multiplier)


def result_row(record: dict[str, Any]) -> dict[str, str]:
    row = {column: "" for column in MASTER_COLUMNS}
    for column in MASTER_COLUMNS:
        row[column] = to_plain_str(record.get(column, ""))
    return row


def write_master(master_path: Path, records: list[dict[str, Any]]) -> None:
    rows = [result_row(record) for record in records]
    pd.DataFrame(rows, columns=MASTER_COLUMNS).to_csv(master_path, index=False, encoding="utf-8-sig")


def write_retry_file(retry_path: Path, records: list[dict[str, Any]]) -> None:
    failed = [
        result_row(record)
        for record in records
        if to_plain_str(record.get(DOWNLOAD_STATUS, "")).lower().startswith("failed")
    ]
    pd.DataFrame(failed, columns=MASTER_COLUMNS).to_csv(retry_path, index=False, encoding="utf-8-sig")


def write_success_file(success_path: Path, records: list[dict[str, Any]]) -> None:
    success_rows = [result_row(record) for record in records if is_existing_success(record)]
    pd.DataFrame(success_rows, columns=MASTER_COLUMNS).to_csv(success_path, index=False, encoding="utf-8-sig")


def source_row_link(row: pd.Series, link_column: str) -> str:
    links = extract_tiktok_urls(to_plain_str(row.get(link_column, "")))
    return links[0] if links else ""


def output_enriched_stem(dataset: SourceDataset) -> str:
    return dataset.file_path.stem.replace(" ", "_")


def write_enriched_tables(
    datasets: list[SourceDataset],
    result_by_link: dict[str, dict[str, Any]],
    output_dir: Path,
    write_xlsx: bool,
    row_filter: Callable[[dict[str, Any]], bool] | None = None,
    output_suffix: str = "_enriched",
) -> list[Path]:
    written: list[Path] = []
    output_dir.mkdir(parents=True, exist_ok=True)

    for dataset in datasets:
        enriched = dataset.df.copy()
        for column in ENRICHED_COLUMNS:
            if column not in enriched.columns:
                enriched[column] = ""

        keep_row_indexes: list[Any] = []
        for row_index, row in enriched.iterrows():
            link = source_row_link(row, dataset.link_column)
            result = result_by_link.get(link)
            if not result:
                enriched.at[row_index, DOWNLOAD_STATUS] = "no_tiktok_link"
                enriched.at[row_index, SOURCE_FILE] = str(dataset.file_path.resolve())
                enriched.at[row_index, SOURCE_KEYWORD] = dataset.source_keyword
                enriched.at[row_index, SOURCE_LABEL] = dataset.source_label
                enriched.at[row_index, SOURCE_TASK_ID] = dataset.source_task_id
                continue

            for column in ENRICHED_COLUMNS:
                enriched.at[row_index, column] = to_plain_str(result.get(column, ""))

            if row_filter is None or row_filter(result):
                keep_row_indexes.append(row_index)

        if row_filter is not None:
            enriched = enriched.loc[keep_row_indexes].copy()

        csv_path = output_dir / f"{output_enriched_stem(dataset)}{output_suffix}.csv"
        enriched.to_csv(csv_path, index=False, encoding="utf-8-sig")
        written.append(csv_path)

        if write_xlsx:
            xlsx_path = output_dir / f"{output_enriched_stem(dataset)}{output_suffix}.xlsx"
            enriched.to_excel(xlsx_path, index=False, engine="openpyxl")
            written.append(xlsx_path)

    return written


def download_records(
    records: list[dict[str, Any]],
    selected_records: list[dict[str, Any]],
    videos_dir: Path,
    result_path: Path,
    dry_run: bool,
    workers: int = 1,
    flat_videos: bool = False,
) -> None:
    result_writer = ResultWriter(result_path)

    if dry_run:
        for record in selected_records:
            status = to_plain_str(record.get(DOWNLOAD_STATUS, "")).lower()
            if not status or status == "pending":
                record[DOWNLOAD_STATUS] = "dry_run"
            record.setdefault(LOCAL_VIDEO_PATH, "")
            record.setdefault(GROUP_DIR, "")
            record.setdefault(ERROR_REASON, "")
        return

    try:
        from src.downloader import VideoDownloader
    except ImportError as exc:
        raise RuntimeError(f"Missing downloader dependency: {exc}") from exc

    result_lock = threading.Lock()

    def write_result(record: dict[str, Any]) -> None:
        with result_lock:
            result_writer.upsert(
                {
                    ORIGINAL_LINK: to_plain_str(record.get(ORIGINAL_LINK, "")),
                    TITLE: to_plain_str(record.get(TITLE, "")),
                    CREATOR: to_plain_str(record.get(CREATOR, "")),
                    PRODUCT_NAME: to_plain_str(record.get(PRODUCT_NAME, "")),
                    PUBLISH_TIME: to_plain_str(record.get(PUBLISH_TIME, "")),
                    PLAY_COUNT: to_plain_str(record.get(PLAY_COUNT, "")),
                    LIKE_COUNT: to_plain_str(record.get(LIKE_COUNT, "")),
                    COMMENT_COUNT: to_plain_str(record.get(COMMENT_COUNT, "")),
                    SHARE_COUNT: to_plain_str(record.get(SHARE_COUNT, "")),
                    DOWNLOAD_STATUS: to_plain_str(record.get(DOWNLOAD_STATUS, "")),
                    LOCAL_VIDEO_PATH: to_plain_str(record.get(LOCAL_VIDEO_PATH, "")),
                    GROUP_DIR: to_plain_str(record.get(GROUP_DIR, "")),
                    ERROR_REASON: to_plain_str(record.get(ERROR_REASON, "")),
                }
            )

    def download_one(record: dict[str, Any]) -> None:
        downloader = VideoDownloader(videos_dir)
        source_file = Path(to_plain_str(record.get(SOURCE_FILE, "")).split(" | ")[0] or "source.xlsx")
        link_column = to_plain_str(record.get("_link_column", "TikTok官网视频主页"))
        group_writer = GroupWriter(videos_dir, source_file, link_column)
        group_paths = group_writer.paths_for_record(record)
        output_template = (
            videos_dir / f"{group_paths.base_name}.%(ext)s"
            if flat_videos
            else group_paths.video_template
        )
        link = to_plain_str(record.get(ORIGINAL_LINK, ""))
        logging.info("Downloading unified video %s: %s", record.get(UNIFIED_VIDEO_ID, ""), link)
        outcome = downloader.download(
            link,
            index=int(record.get(SEQUENCE_KEY, 0) or 0),
            record=record,
            output_template=output_template,
        )

        if outcome.success and is_supported_video_path(outcome.local_path):
            if flat_videos:
                group_dir = str(videos_dir.resolve())
            else:
                group_paths = group_writer.write_metadata(record, status="success", local_video_path=outcome.local_path)
                group_dir = str(group_paths.group_dir.resolve())
            record[DOWNLOAD_STATUS] = "success"
            record[LOCAL_VIDEO_PATH] = outcome.local_path
            record[GROUP_DIR] = group_dir
            record[ERROR_REASON] = ""
        elif outcome.success:
            error = f"Downloaded file is not a supported video file: {outcome.local_path}"
            if flat_videos:
                group_dir = str(videos_dir.resolve())
            else:
                group_paths = group_writer.write_metadata(
                    record,
                    status=FAILED_AUDIO_ONLY,
                    local_video_path=outcome.local_path,
                    error=error,
                )
                group_dir = str(group_paths.group_dir.resolve())
            record[DOWNLOAD_STATUS] = FAILED_AUDIO_ONLY
            record[LOCAL_VIDEO_PATH] = outcome.local_path
            record[GROUP_DIR] = group_dir
            record[ERROR_REASON] = error
        else:
            if flat_videos:
                group_dir = str(videos_dir.resolve())
            else:
                group_paths = group_writer.write_metadata(record, status="failed", error=outcome.error)
                group_dir = str(group_paths.group_dir.resolve())
            record[DOWNLOAD_STATUS] = "failed"
            record[LOCAL_VIDEO_PATH] = ""
            record[GROUP_DIR] = group_dir
            record[ERROR_REASON] = outcome.error

        write_result(record)

    worker_count = max(1, workers)
    if worker_count == 1 or len(selected_records) <= 1:
        for record in selected_records:
            download_one(record)
    else:
        logging.info("Downloading with %s parallel workers.", worker_count)
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            futures = [executor.submit(download_one, record) for record in selected_records]
            for future in as_completed(futures):
                future.result()

    for record in records:
        if record not in selected_records:
            record.setdefault(DOWNLOAD_STATUS, "skipped_existing" if is_existing_success(record) else "")
            record.setdefault(LOCAL_VIDEO_PATH, "")
            record.setdefault(GROUP_DIR, "")
            record.setdefault(ERROR_REASON, "")


def run_pipeline(args: argparse.Namespace) -> dict[str, Any]:
    if args.limit is not None and args.limit < 1:
        raise ValueError("--limit must be greater than 0.")
    if args.workers < 1:
        raise ValueError("--workers must be greater than 0.")
    if args.min_play_count < 0:
        raise ValueError("--min-play-count must be 0 or greater.")

    output_dir = Path(args.output_dir)
    paths = library_paths(output_dir)
    log_file = setup_logging(paths["logs"])
    logging.info("Log file: %s", log_file)
    if args.flat_videos:
        logging.info("Flat video output enabled: %s", paths["videos"])

    input_paths = expand_input_patterns(args.input)
    datasets = [
        load_source_dataset(
            path,
            explicit_link_column=args.link_column,
            source_keyword=args.source_keyword,
            source_label=args.source_label,
            source_task_id=args.source_task_id,
        )
        for path in input_paths
    ]
    records = merge_records(datasets)
    master_path = paths["result"] / "video_library_master.csv"
    retry_path = paths["result"] / "retry_failed.csv"
    success_path = paths["result"] / "successful_videos.csv"
    download_result_path = paths["result"] / "download_result.csv"

    apply_existing_status(records, load_existing_master(master_path))
    selected_records = select_records_for_run(records, args.limit, args.retry_failed, args.min_play_count)
    download_records(
        records,
        selected_records,
        paths["videos"],
        download_result_path,
        args.dry_run,
        args.workers,
        flat_videos=args.flat_videos,
    )

    result_by_link = {
        to_plain_str(record.get(ORIGINAL_LINK, "")): record
        for record in records
        if to_plain_str(record.get(ORIGINAL_LINK, ""))
    }
    enriched_paths = write_enriched_tables(
        datasets,
        result_by_link,
        paths["enriched"],
        write_xlsx=not args.no_enriched_xlsx,
    )
    success_enriched_paths = write_enriched_tables(
        datasets,
        result_by_link,
        paths["success_only"],
        write_xlsx=not args.no_enriched_xlsx,
        row_filter=is_existing_success,
        output_suffix="_success_only",
    )
    write_success_file(success_path, records)
    write_master(master_path, records)
    write_retry_file(retry_path, records)

    status_counts = pd.Series([to_plain_str(record.get(DOWNLOAD_STATUS, "")) for record in records]).value_counts().to_dict()
    return {
        "inputs": [str(path.resolve()) for path in input_paths],
        "unique_videos": len(records),
        "selected_videos": len(selected_records),
        "status_counts": status_counts,
        "master_path": str(master_path.resolve()),
        "retry_path": str(retry_path.resolve()),
        "success_path": str(success_path.resolve()),
        "download_result_path": str(download_result_path.resolve()),
        "enriched_paths": [str(path.resolve()) for path in enriched_paths],
        "success_enriched_paths": [str(path.resolve()) for path in success_enriched_paths],
        "log_file": str(log_file.resolve()),
    }


def main() -> int:
    args = parse_args()
    try:
        result = run_pipeline(args)
    except Exception as exc:
        print(f"Video library pipeline failed: {exc}", file=sys.stderr)
        return 1

    print(f"Inputs: {len(result['inputs'])}")
    print(f"Unique videos: {result['unique_videos']}")
    print(f"Selected this run: {result['selected_videos']}")
    print(f"Status counts: {result['status_counts']}")
    print(f"Master: {result['master_path']}")
    print(f"Retry failed: {result['retry_path']}")
    print(f"Successful videos: {result['success_path']}")
    print("Enriched outputs:")
    for path in result["enriched_paths"]:
        print(f"  {path}")
    print("Success-only enriched outputs:")
    for path in result["success_enriched_paths"]:
        print(f"  {path}")
    print(f"Log file: {result['log_file']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
