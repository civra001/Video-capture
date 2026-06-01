from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

try:
    import yt_dlp
    from yt_dlp.utils import DownloadError
except ImportError:  # pragma: no cover - handled at runtime for clearer CLI errors.
    yt_dlp = None  # type: ignore[assignment]
    DownloadError = Exception  # type: ignore[assignment]

from src.constants import CREATOR, PLAY_COUNT
from src.utils import sanitize_filename

VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
TIKWM_API_URL = "https://www.tikwm.com/api/?url={url}"
TIKWM_MIN_REQUEST_INTERVAL_SECONDS = 1.2
_TIKWM_REQUEST_LOCK = threading.Lock()
_TIKWM_LAST_REQUEST_AT = 0.0
HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125 Safari/537.36"
    ),
    "Referer": "https://www.tiktok.com/",
}


@dataclass
class DownloadOutcome:
    success: bool
    local_path: str = ""
    error: str = ""


class YtDlpLogger:
    def __init__(self, logger: logging.Logger) -> None:
        self.logger = logger

    def debug(self, message: str) -> None:
        if message.startswith("[debug] "):
            self.logger.debug(message)
        else:
            self.logger.info(message)

    def warning(self, message: str) -> None:
        self.logger.warning(message)

    def error(self, message: str) -> None:
        self.logger.error(message)


class VideoDownloader:
    def __init__(self, videos_dir: Path) -> None:
        if yt_dlp is None:
            raise RuntimeError(
                "yt-dlp is not installed. Run: pip install -r requirements.txt"
            )

        self.videos_dir = videos_dir
        self.videos_dir.mkdir(parents=True, exist_ok=True)
        self.logger = logging.getLogger("fastmoss_video_downloader.yt_dlp")

    def download(
        self,
        url: str,
        index: int,
        record: dict[str, Any],
        output_template: Path | None = None,
    ) -> DownloadOutcome:
        outtmpl = output_template or self._build_output_template(index, record)
        outtmpl.parent.mkdir(parents=True, exist_ok=True)
        options: dict[str, Any] = {
            "format": "best[ext=mp4]/best",
            "outtmpl": str(outtmpl),
            "retries": 3,
            "ignoreerrors": True,
            "quiet": False,
            "no_warnings": False,
            "noplaylist": True,
            "continuedl": True,
            "windowsfilenames": True,
            "logger": YtDlpLogger(self.logger),
            "progress_hooks": [self._progress_hook],
        }

        try:
            with yt_dlp.YoutubeDL(options) as ydl:  # type: ignore[union-attr]
                info = ydl.extract_info(url, download=True)
                if info is None:
                    return self._download_with_tikwm_fallback(
                        url,
                        outtmpl,
                        video_id=self._extract_video_id(url),
                        previous_error="yt-dlp returned no video info.",
                    )

                downloaded_path = self._locate_downloaded_file(info, ydl)
                if downloaded_path:
                    if downloaded_path.suffix.lower() not in VIDEO_EXTENSIONS:
                        return self._download_with_tikwm_fallback(
                            url,
                            outtmpl,
                            video_id=str(info.get("id") or self._extract_video_id(url)),
                            previous_error=(
                                "yt-dlp downloaded a non-video file: "
                                f"{downloaded_path}"
                            ),
                        )
                    return DownloadOutcome(
                        success=True,
                        local_path=str(downloaded_path.resolve()),
                    )

                return self._download_with_tikwm_fallback(
                    url,
                    outtmpl,
                    video_id=str(info.get("id") or self._extract_video_id(url)),
                    previous_error="Download finished but local file could not be located.",
                )
        except DownloadError as exc:
            return self._download_with_tikwm_fallback(
                url,
                outtmpl,
                video_id=self._extract_video_id(url),
                previous_error=str(exc),
            )
        except Exception as exc:  # Keep the batch running on unexpected per-link failures.
            self.logger.exception("Unexpected download failure for %s", url)
            return DownloadOutcome(success=False, error=str(exc))

    def _build_output_template(self, index: int, record: dict[str, Any]) -> Path:
        creator = sanitize_filename(record.get(CREATOR, ""))
        play_count = sanitize_filename(record.get(PLAY_COUNT, ""))

        if creator and play_count:
            filename = f"{index}_{creator}_{play_count}_%(id)s.%(ext)s"
        else:
            filename = f"{index}_video_%(id)s.%(ext)s"

        return self.videos_dir / filename

    def _locate_downloaded_file(self, info: dict[str, Any], ydl: Any) -> Path | None:
        requested_downloads = info.get("requested_downloads") or []
        for item in requested_downloads:
            for key in ("filepath", "filename"):
                value = item.get(key)
                if value:
                    path = Path(value)
                    if path.exists():
                        return path

        for key in ("filepath", "_filename", "filename"):
            value = info.get(key)
            if value:
                path = Path(value)
                if path.exists():
                    return path

        try:
            prepared = Path(ydl.prepare_filename(info))
            if prepared.exists():
                return prepared
        except Exception:
            self.logger.debug("Could not prepare filename from yt-dlp info.", exc_info=True)

        video_id = info.get("id")
        if video_id:
            matches = sorted(self.videos_dir.glob(f"*_{video_id}.*"))
            for match in matches:
                if match.is_file():
                    return match

        return None

    def _download_with_tikwm_fallback(
        self,
        url: str,
        output_template: Path,
        video_id: str,
        previous_error: str,
    ) -> DownloadOutcome:
        self.logger.info("Trying TikWM fallback for %s after: %s", url, previous_error)
        try:
            video_url = self._fetch_tikwm_video_url(url)
            output_path = self._render_output_path(output_template, video_id, "mp4")
            output_path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = output_path.with_suffix(output_path.suffix + ".part")
            self._download_direct_video(video_url, temp_path)
            temp_path.replace(output_path)
            self.logger.info("TikWM fallback finished writing: %s", output_path)
            return DownloadOutcome(success=True, local_path=str(output_path.resolve()))
        except Exception as exc:
            error = f"{previous_error} TikWM fallback failed: {exc}"
            self.logger.warning(error)
            return DownloadOutcome(success=False, error=error)

    def _fetch_tikwm_video_url(self, url: str) -> str:
        last_error: Exception | None = None
        for _ in range(3):
            payload = self._request_tikwm_payload(url)
            try:
                return self._pick_tikwm_video_url(payload)
            except RuntimeError as exc:
                last_error = exc
                if "limit" not in str(exc).lower():
                    break
                time.sleep(TIKWM_MIN_REQUEST_INTERVAL_SECONDS)
        raise RuntimeError(str(last_error) if last_error else "TikWM fallback failed.")

    def _request_tikwm_payload(self, url: str) -> dict[str, Any]:
        global _TIKWM_LAST_REQUEST_AT

        api_url = TIKWM_API_URL.format(url=quote(url, safe=""))
        request = Request(api_url, headers=HTTP_HEADERS)
        with _TIKWM_REQUEST_LOCK:
            elapsed = time.monotonic() - _TIKWM_LAST_REQUEST_AT
            if elapsed < TIKWM_MIN_REQUEST_INTERVAL_SECONDS:
                time.sleep(TIKWM_MIN_REQUEST_INTERVAL_SECONDS - elapsed)
            with urlopen(request, timeout=30) as response:
                payload = json.loads(response.read().decode("utf-8", errors="replace"))
            _TIKWM_LAST_REQUEST_AT = time.monotonic()
        return payload

    @staticmethod
    def _pick_tikwm_video_url(payload: dict[str, Any]) -> str:
        if payload.get("code") not in (0, "0"):
            raise RuntimeError(f"TikWM returned code={payload.get('code')} msg={payload.get('msg')}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise RuntimeError("TikWM response missing data object.")

        for key in ("play", "hdplay", "wmplay"):
            value = data.get(key)
            if isinstance(value, str) and value.startswith(("http://", "https://")):
                return value
        raise RuntimeError("TikWM response did not include a video URL.")

    def _download_direct_video(self, video_url: str, output_path: Path) -> None:
        request = Request(video_url, headers=HTTP_HEADERS)
        try:
            with urlopen(request, timeout=120) as response, output_path.open("wb") as file:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    file.write(chunk)
        except URLError as exc:
            raise RuntimeError(f"direct video download failed: {exc}") from exc

        if not output_path.exists() or output_path.stat().st_size == 0:
            raise RuntimeError("direct video download produced an empty file.")

    @staticmethod
    def _render_output_path(output_template: Path, video_id: str, ext: str) -> Path:
        rendered = str(output_template)
        rendered = rendered.replace("%(id)s", video_id or "unknown")
        rendered = rendered.replace("%(ext)s", ext)
        return Path(rendered)

    @staticmethod
    def _extract_video_id(url: str) -> str:
        match = re.search(r"/video/(\d+)", url)
        return match.group(1) if match else ""

    def _progress_hook(self, data: dict[str, Any]) -> None:
        status = data.get("status")
        if status == "finished":
            filename = data.get("filename", "")
            self.logger.info("yt-dlp finished writing: %s", filename)
        elif status == "error":
            self.logger.error("yt-dlp reported an error during download.")
