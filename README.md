# Video Acquisition

This project is now scoped to one job:

1. Read FastMoss exported `.xlsx` / `.csv` tables that already contain TikTok video links.
2. Download and organize the videos into a local library.
3. Produce a clean success-only delivery package containing only successfully downloaded `.mp4` files and matching metadata.

It does not run FastMoss browser export automation and does not analyze video content.

## Core Files

- `fastmoss_video_library_pipeline.py`  
  Batch pipeline: load exports, dedupe by TikTok video ID, download videos, write full result tables and success-only tables.
- `tools/build_success_video_package.mjs`  
  Delivery packager: copy successful `.mp4` files and metadata into a clean `success_videos/` folder.
- `src/`  
  Shared helpers for reading exports, downloading videos, writing metadata and result tables.
- `tests/test_fastmoss_video_library_pipeline.py`  
  Regression tests for the current pipeline.

## Current Delivery Output

The current cleanser batch output is:

```text
video_library/face_cleanser_20260527/
  result/
    download_result.csv
    retry_failed.csv
    successful_videos.csv
    success_only/
      *_success_only.csv
      *_success_only.xlsx
  success_videos/
    success_video_manifest.csv
    success_video_manifest.xlsx
    success_video_manifest.json
    <one folder per successful video>/
      *.mp4
      metadata.json
      metadata.csv
```

The `result/` tables preserve audit and retry state. The `success_videos/` folder is the clean handoff package for downstream analysis.

## Run Pipeline

```powershell
cd "D:\Automation\Video Acquisition"

.\.venv\Scripts\python.exe fastmoss_video_library_pipeline.py `
  --input "fastmoss_exports\raw\hot_video\beauty_personal_care\period_7d\export_date_20260523\**\*.xlsx" `
  --output-dir "video_library\face_cleanser_20260527" `
  --link-column "TikTok官网视频主页" `
  --source-keyword "face cleanser"
```

Useful options:

```powershell
# Preview first 5 records without downloading.
.\.venv\Scripts\python.exe fastmoss_video_library_pipeline.py `
  --input "<export path or glob>" `
  --output-dir "<library output dir>" `
  --link-column "<TikTok video link column>" `
  --dry-run `
  --limit 5

# Retry failed records only.
.\.venv\Scripts\python.exe fastmoss_video_library_pipeline.py `
  --input "<export path or glob>" `
  --output-dir "<library output dir>" `
  --link-column "<TikTok video link column>" `
  --retry-failed

# Download all videos directly into one videos/ folder.
.\.venv\Scripts\python.exe fastmoss_video_library_pipeline.py `
  --input "<export path or glob>" `
  --output-dir "<library output dir>" `
  --flat-videos

# Download only videos at or above a play-count threshold.
# Use 0 to disable this filter.
.\.venv\Scripts\python.exe fastmoss_video_library_pipeline.py `
  --input "<export path or glob>" `
  --output-dir "<library output dir>" `
  --min-play-count 1000 `
  --flat-videos
```

## Local UI

For running outside Codex, double-click:

```text
start_echotik_video_packager_web.cmd
```

The default UI is a local Web UI inspired by the Stitch visual design. It runs on
`127.0.0.1`, opens in your browser, and calls the same local Python pipeline. It
lets you import one EchoTik/FastMoss `.xlsx` or `.csv` export, preview rows, map
the video URL column, choose the output folder, configure workers and retry mode,
and run the pipeline.

By default the UI puts all downloaded videos directly into one `videos/` folder
and builds the clean `success_videos/` package after a successful non-dry-run
download. Failed, skipped, unavailable, and audio-only rows remain in the
`result/` tables for debugging and retry, but they are excluded from the success
package.

For downstream handoff, use:

```text
<output folder>/success_videos/videos/
```

The manifest files in `success_videos/` preserve the source URL, product fields,
download status, and final local path for each packaged video.

The older compatibility launcher still works:

```text
start_fastmoss_downloader_ui.cmd
start_echotik_video_packager.cmd
```

## Build Success Package

```powershell
.\.venv\Scripts\python.exe `
  tools\build_success_video_package.py `
  --success-csv "video_library\face_cleanser_20260527\result\successful_videos.csv" `
  --output-dir "video_library\face_cleanser_20260527\success_videos"
```

## Build Portable Program Package

Create a standalone folder and zip under `dist/`:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools\build_portable_package.ps1
```

The portable output is:

```text
dist/EchoTikVideoPackager/
  EchoTik Video Packager.cmd
  .venv/
  fastmoss_video_library_pipeline.py
  src/
  tools/
```

`EchoTik Video Packager.cmd` launches the visual Web UI. The package also
includes `EchoTik Video Packager Legacy WinForms.cmd` as a fallback. This package
includes its own Python virtual environment and does not require Node.js. It
intentionally excludes historical `run_logs/`, `video_library/`, and export data.

## Validate

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

Current expected delivery state:

```text
success video folders: 37
mp4 files: 37
metadata.json files: 37
metadata.csv files: 37
manifest rows: 37
```

## Boundary

Keep this repository boring and inspectable:

- No video-content analysis here.
- No FastMoss browser/RPA export automation here.
- No model calls here.
- Preserve complete result tables for retry/debug.
- Use `success_videos/` as the clean downstream handoff.
