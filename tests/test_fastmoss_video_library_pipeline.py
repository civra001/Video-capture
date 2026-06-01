from __future__ import annotations

import unittest
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd

from fastmoss_video_library_pipeline import (
    CREATOR,
    DOWNLOAD_STATUS,
    FAILED_AUDIO_ONLY,
    GROUP_DIR,
    LOCAL_VIDEO_PATH,
    ORIGINAL_LINK,
    PLAY_COUNT,
    SEQUENCE_KEY,
    SOURCE_FILE,
    SOURCE_KEYWORD,
    TITLE,
    VIDEO_ID_KEY,
    apply_existing_status,
    choose_link_column,
    download_records,
    library_paths,
    is_existing_success,
    is_supported_video_path,
    merge_records,
    load_source_dataset,
    parse_count,
    select_records_for_run,
    write_success_file,
    write_retry_file,
    write_enriched_tables,
)
from src.downloader import DownloadOutcome, VideoDownloader
from src.excel_reader import _promote_embedded_header_row


class FastMossVideoLibraryPipelineTests(unittest.TestCase):
    def test_library_paths_resolves_relative_output_dir(self) -> None:
        with TemporaryDirectory() as temp_dir:
            original_cwd = Path.cwd()
            try:
                os.chdir(temp_dir)
                paths = library_paths(Path("video_library"))
            finally:
                os.chdir(original_cwd)

            self.assertTrue(paths["base"].is_absolute())
            self.assertEqual(paths["base"], Path(temp_dir).resolve() / "video_library")

    def test_choose_link_column_prefers_video_links_over_creator_profile(self) -> None:
        df = pd.DataFrame(
            [
                {
                    "TikTok官网达人主页": "https://www.tiktok.com/@creator",
                    "TikTok官网视频主页": "https://www.tiktok.com/@creator/video/111",
                }
            ]
        )

        self.assertEqual(choose_link_column(df, ""), "TikTok官网视频主页")

    def test_promotes_echotik_embedded_header_row(self) -> None:
        df = pd.DataFrame(
            [
                {
                    "导出自EchoTik.live，专业的TikTok数据分析工具": "视频描述",
                    "Unnamed: 1": "视频链接",
                    "Unnamed: 5": "播放量",
                },
                {
                    "导出自EchoTik.live，专业的TikTok数据分析工具": "sample title",
                    "Unnamed: 1": "https://tiktok.com/@a/video/111",
                    "Unnamed: 5": "1234",
                },
            ]
        )

        promoted = _promote_embedded_header_row(df)

        self.assertEqual(list(promoted.columns), ["视频描述", "视频链接", "播放量"])
        self.assertEqual(len(promoted), 1)
        self.assertEqual(promoted.loc[0, "播放量"], "1234")

    def test_merges_duplicate_video_ids_across_sources(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_a = root / "face_cleanser.csv"
            source_b = root / "face_wash.csv"
            pd.DataFrame(
                [
                    {
                        "TikTok官网视频主页": "https://www.tiktok.com/@a/video/111",
                        "视频标题": "cleanser one",
                        "达人昵称": "creator a",
                    },
                    {
                        "TikTok官网视频主页": "https://www.tiktok.com/@b/video/222",
                        "视频标题": "cleanser two",
                        "达人昵称": "creator b",
                    },
                ]
            ).to_csv(source_a, index=False, encoding="utf-8-sig")
            pd.DataFrame(
                [
                    {
                        "TikTok官网视频主页": "https://www.tiktok.com/@a/video/111",
                        "视频标题": "duplicate cleaner",
                        "达人昵称": "creator a",
                    },
                    {
                        "TikTok官网视频主页": "https://www.tiktok.com/@c/video/333",
                        "视频标题": "cleanser three",
                        "达人昵称": "creator c",
                    },
                ]
            ).to_csv(source_b, index=False, encoding="utf-8-sig")

            datasets = [
                load_source_dataset(source_a, source_keyword="face cleanser"),
                load_source_dataset(source_b, source_keyword="face wash"),
            ]
            records = merge_records(datasets)

            self.assertEqual(len(records), 3)
            duplicate = next(record for record in records if record["统一视频ID"] == "111")
            self.assertIn("face cleanser", duplicate[SOURCE_KEYWORD])
            self.assertIn("face wash", duplicate[SOURCE_KEYWORD])
            self.assertEqual(duplicate["来源次数"], "2")

    def test_enriched_table_appends_download_columns(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "sample.csv"
            pd.DataFrame(
                [
                    {
                        "TikTok官网视频主页": "https://www.tiktok.com/@a/video/111",
                        "视频标题": "cleanser one",
                    }
                ]
            ).to_csv(source, index=False, encoding="utf-8-sig")
            dataset = load_source_dataset(source, source_keyword="face cleanser")
            records = merge_records([dataset])
            records[0][DOWNLOAD_STATUS] = "success"
            records[0][LOCAL_VIDEO_PATH] = str(root / "videos" / "111.mp4")

            output_paths = write_enriched_tables(
                [dataset],
                {records[0]["原始链接"]: records[0]},
                root / "enriched",
                write_xlsx=False,
            )

            self.assertEqual(len(output_paths), 1)
            enriched = pd.read_csv(output_paths[0], dtype=str, keep_default_na=False)
            self.assertIn(LOCAL_VIDEO_PATH, enriched.columns)
            self.assertEqual(enriched.loc[0, DOWNLOAD_STATUS], "success")
            self.assertTrue(enriched.loc[0, LOCAL_VIDEO_PATH].endswith("111.mp4"))

    def test_success_file_keeps_only_existing_video_success(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            video_path = root / "111.mp4"
            video_path.write_bytes(b"video")
            audio_path = root / "222.m4a"
            audio_path.write_bytes(b"audio")
            records = [
                {
                    ORIGINAL_LINK: "https://www.tiktok.com/@a/video/111",
                    DOWNLOAD_STATUS: "success",
                    LOCAL_VIDEO_PATH: str(video_path),
                },
                {
                    ORIGINAL_LINK: "https://www.tiktok.com/@b/video/222",
                    DOWNLOAD_STATUS: FAILED_AUDIO_ONLY,
                    LOCAL_VIDEO_PATH: str(audio_path),
                },
                {
                    ORIGINAL_LINK: "https://www.tiktok.com/@c/video/333",
                    DOWNLOAD_STATUS: "failed",
                    LOCAL_VIDEO_PATH: "",
                },
            ]

            success_path = root / "successful_videos.csv"
            write_success_file(success_path, records)

            success_df = pd.read_csv(success_path, dtype=str, keep_default_na=False)
            self.assertEqual(len(success_df), 1)
            self.assertEqual(success_df.loc[0, ORIGINAL_LINK], "https://www.tiktok.com/@a/video/111")
            self.assertEqual(success_df.loc[0, DOWNLOAD_STATUS], "success")
            self.assertTrue(success_df.loc[0, LOCAL_VIDEO_PATH].endswith("111.mp4"))

    def test_success_only_enriched_table_drops_failed_rows(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "sample.csv"
            pd.DataFrame(
                [
                    {
                        "TikTok瀹樼綉瑙嗛涓婚〉": "https://www.tiktok.com/@a/video/111",
                        "瑙嗛鏍囬": "cleanser one",
                    },
                    {
                        "TikTok瀹樼綉瑙嗛涓婚〉": "https://www.tiktok.com/@b/video/222",
                        "瑙嗛鏍囬": "cleanser two",
                    },
                ]
            ).to_csv(source, index=False, encoding="utf-8-sig")
            video_path = root / "videos" / "111.mp4"
            video_path.parent.mkdir(parents=True)
            video_path.write_bytes(b"video")
            dataset = load_source_dataset(source, source_keyword="face cleanser")
            records = merge_records([dataset])
            records_by_link = {record[ORIGINAL_LINK]: record for record in records}
            records_by_link["https://www.tiktok.com/@a/video/111"][DOWNLOAD_STATUS] = "success"
            records_by_link["https://www.tiktok.com/@a/video/111"][LOCAL_VIDEO_PATH] = str(video_path)
            records_by_link["https://www.tiktok.com/@b/video/222"][DOWNLOAD_STATUS] = FAILED_AUDIO_ONLY
            records_by_link["https://www.tiktok.com/@b/video/222"][LOCAL_VIDEO_PATH] = str(root / "222.m4a")

            output_paths = write_enriched_tables(
                [dataset],
                records_by_link,
                root / "success_only",
                write_xlsx=False,
                row_filter=is_existing_success,
                output_suffix="_success_only",
            )

            self.assertEqual(len(output_paths), 1)
            success_only = pd.read_csv(output_paths[0], dtype=str, keep_default_na=False)
            self.assertEqual(len(success_only), 1)
            self.assertEqual(success_only.loc[0, DOWNLOAD_STATUS], "success")
            self.assertTrue(success_only.loc[0, LOCAL_VIDEO_PATH].endswith("111.mp4"))

    def test_audio_only_success_is_downgraded_and_retryable(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            audio_path = root / "111.m4a"
            audio_path.write_bytes(b"audio")
            video_path = root / "222.mp4"
            video_path.write_bytes(b"video")
            records = [
                {
                    "原始链接": "https://www.tiktok.com/@a/video/111",
                    "下载状态": "",
                    "本地视频路径": "",
                },
                {
                    "原始链接": "https://www.tiktok.com/@b/video/222",
                    "下载状态": "",
                    "本地视频路径": "",
                },
            ]
            existing = {
                "https://www.tiktok.com/@a/video/111": {
                    "下载状态": "success",
                    "本地视频路径": str(audio_path),
                },
                "https://www.tiktok.com/@b/video/222": {
                    "下载状态": "success",
                    "本地视频路径": str(video_path),
                },
            }

            apply_existing_status(records, existing)

            self.assertEqual(records[0][DOWNLOAD_STATUS], FAILED_AUDIO_ONLY)
            self.assertEqual(records[1][DOWNLOAD_STATUS], "success")
            self.assertFalse(is_supported_video_path(str(audio_path)))
            self.assertTrue(is_supported_video_path(str(video_path)))

            retry_records = select_records_for_run(records, limit=None, retry_failed=True)
            self.assertEqual([record["原始链接"] for record in retry_records], ["https://www.tiktok.com/@a/video/111"])

            retry_path = root / "retry_failed.csv"
            write_retry_file(retry_path, records)
            retry_df = pd.read_csv(retry_path, dtype=str, keep_default_na=False)
            self.assertEqual(retry_df.loc[0, DOWNLOAD_STATUS], FAILED_AUDIO_ONLY)

    def test_parse_count_supports_common_play_count_formats(self) -> None:
        self.assertEqual(parse_count("1,234"), 1234)
        self.assertEqual(parse_count("1.5万"), 15000)
        self.assertEqual(parse_count("2k"), 2000)
        self.assertEqual(parse_count("3.2M"), 3200000)
        self.assertEqual(parse_count(""), 0)

    def test_select_records_for_run_filters_by_min_play_count(self) -> None:
        records = [
            {
                ORIGINAL_LINK: "https://www.tiktok.com/@a/video/111",
                PLAY_COUNT: "999",
            },
            {
                ORIGINAL_LINK: "https://www.tiktok.com/@b/video/222",
                PLAY_COUNT: "1,000",
            },
            {
                ORIGINAL_LINK: "https://www.tiktok.com/@c/video/333",
                PLAY_COUNT: "1.5万",
            },
        ]

        selected = select_records_for_run(records, limit=None, retry_failed=False, min_play_count=1000)

        self.assertEqual(
            [record[ORIGINAL_LINK] for record in selected],
            [
                "https://www.tiktok.com/@b/video/222",
                "https://www.tiktok.com/@c/video/333",
            ],
        )
        self.assertEqual(records[0][DOWNLOAD_STATUS], "skipped_low_play_count")

    def test_dry_run_does_not_overwrite_failed_audio_only_status(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            record = {
                "原始链接": "https://www.tiktok.com/@a/video/111",
                DOWNLOAD_STATUS: FAILED_AUDIO_ONLY,
                LOCAL_VIDEO_PATH: str(root / "111.m4a"),
                "分组目录": "",
                "错误原因": "Downloaded file is not a supported video file",
            }

            download_records(
                [record],
                [record],
                root / "videos",
                root / "result" / "download_result.csv",
                dry_run=True,
            )

            self.assertEqual(record[DOWNLOAD_STATUS], FAILED_AUDIO_ONLY)

    def test_flat_videos_download_records_writes_directly_under_videos_dir(self) -> None:
        class FakeDownloader:
            def __init__(self, videos_dir: Path) -> None:
                self.videos_dir = videos_dir

            def download(
                self,
                url: str,
                index: int,
                record: dict[str, str],
                output_template: Path | None = None,
            ) -> DownloadOutcome:
                assert output_template is not None
                output_path = Path(str(output_template).replace("%(ext)s", "mp4").replace("%(id)s", "111"))
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_bytes(b"video")
                return DownloadOutcome(success=True, local_path=str(output_path.resolve()))

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            videos_dir = root / "videos"
            record = {
                ORIGINAL_LINK: "https://www.tiktok.com/@a/video/111",
                TITLE: "sample",
                CREATOR: "creator",
                PLAY_COUNT: "1000",
                VIDEO_ID_KEY: "111",
                SEQUENCE_KEY: 1,
                SOURCE_FILE: str(root / "source.xlsx"),
                "_link_column": "TikTok video",
            }

            with patch("src.downloader.VideoDownloader", FakeDownloader):
                download_records(
                    [record],
                    [record],
                    videos_dir,
                    root / "result" / "download_result.csv",
                    dry_run=False,
                    flat_videos=True,
                )

            local_path = Path(record[LOCAL_VIDEO_PATH])
            self.assertEqual(record[DOWNLOAD_STATUS], "success")
            self.assertEqual(local_path.parent, videos_dir)
            self.assertEqual(record[GROUP_DIR], str(videos_dir.resolve()))
            self.assertEqual([path for path in videos_dir.iterdir() if path.is_dir()], [])

    def test_tikwm_fallback_picks_video_url(self) -> None:
        payload = {
            "code": 0,
            "data": {
                "music": "https://example.com/audio.mp3",
                "play": "https://example.com/video.mp4",
                "wmplay": "https://example.com/watermarked.mp4",
            },
        }

        self.assertEqual(
            VideoDownloader._pick_tikwm_video_url(payload),
            "https://example.com/video.mp4",
        )

    def test_fallback_output_template_renders_mp4(self) -> None:
        output = VideoDownloader._render_output_path(
            Path("videos") / "001_creator_%(id)s.%(ext)s",
            "7519058126541180167",
            "mp4",
        )

        self.assertEqual(output, Path("videos") / "001_creator_7519058126541180167.mp4")


if __name__ == "__main__":
    unittest.main()
