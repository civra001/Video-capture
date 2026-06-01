from __future__ import annotations

import json
import mimetypes
import os
import shutil
import subprocess
import sys
import threading
import time
import warnings
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

import pandas as pd

with warnings.catch_warnings():
    warnings.simplefilter("ignore", DeprecationWarning)
    import cgi

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB_ROOT = Path(__file__).resolve().parent / "web_ui"
WORK_ROOT = REPO_ROOT / "web_work"
UPLOAD_ROOT = WORK_ROOT / "uploads"
PIPELINE_SCRIPT = REPO_ROOT / "fastmoss_video_library_pipeline.py"
PACKAGE_SCRIPT = REPO_ROOT / "tools" / "build_success_video_package.py"

sys.path.insert(0, str(REPO_ROOT))

from src.excel_reader import _promote_embedded_header_row, detect_link_columns  # noqa: E402


STATE_LOCK = threading.Lock()
STATE: dict[str, object] = {
    "batchStatus": "Idle",
    "activeStep": "import",
    "preview": None,
    "job": None,
    "logs": [],
    "summary": None,
}


def append_log(message: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {message}"
    with STATE_LOCK:
        logs = list(STATE.get("logs", []))
        logs.append(line)
        STATE["logs"] = logs[-500:]


def set_state(**updates: object) -> None:
    with STATE_LOCK:
        STATE.update(updates)


def json_response(handler: BaseHTTPRequestHandler, payload: object, status: int = 200) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


def read_json(handler: BaseHTTPRequestHandler) -> dict[str, object]:
    length = int(handler.headers.get("Content-Length", "0"))
    raw = handler.rfile.read(length) if length else b"{}"
    return json.loads(raw.decode("utf-8") or "{}")


def read_table(file_path: Path) -> pd.DataFrame:
    suffix = file_path.suffix.lower()
    if suffix == ".xlsx":
        df = pd.read_excel(file_path, engine="openpyxl", dtype=str).fillna("")
        return _promote_embedded_header_row(df)
    if suffix == ".csv":
        return pd.read_csv(file_path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    raise ValueError("Only .xlsx and .csv files are supported.")


def table_preview(file_path: Path) -> dict[str, object]:
    df = read_table(file_path)
    candidates = detect_link_columns(df)
    preview_rows = df.head(10).fillna("").astype(str).to_dict(orient="records")
    columns = [str(column) for column in df.columns]
    candidate_column = str(candidates[0]["column"]) if candidates else ""
    validation = validate_column(df, candidate_column) if candidate_column else {
        "validUrls": 0,
        "emptyRows": len(df),
        "duplicateUrls": 0,
        "unsupportedRows": len(df),
    }
    return {
        "filePath": str(file_path),
        "fileName": file_path.name,
        "totalRows": int(len(df)),
        "columns": columns,
        "previewRows": preview_rows,
        "linkCandidates": candidates,
        "selectedLinkColumn": candidate_column,
        "validation": validation,
    }


def validate_column(df: pd.DataFrame, column: str) -> dict[str, int]:
    if not column or column not in df.columns:
        return {"validUrls": 0, "emptyRows": int(len(df)), "duplicateUrls": 0, "unsupportedRows": int(len(df))}
    values = df[column].fillna("").astype(str).str.strip()
    non_empty = values[values != ""]
    valid = non_empty[non_empty.str.contains("tiktok.com", case=False, regex=False)]
    duplicate_count = int(valid.duplicated().sum())
    return {
        "validUrls": int(len(valid)),
        "emptyRows": int(len(values) - len(non_empty)),
        "duplicateUrls": duplicate_count,
        "unsupportedRows": int(len(non_empty) - len(valid)),
    }


def result_summary(output_dir: Path) -> dict[str, object]:
    result_dir = output_dir / "result"
    success_csv = result_dir / "successful_videos.csv"
    retry_csv = result_dir / "retry_failed.csv"
    master_csv = result_dir / "video_library_master.csv"
    success_count = len(pd.read_csv(success_csv, dtype=str, keep_default_na=False)) if success_csv.exists() else 0
    failed_count = len(pd.read_csv(retry_csv, dtype=str, keep_default_na=False)) if retry_csv.exists() else 0
    total_count = len(pd.read_csv(master_csv, dtype=str, keep_default_na=False)) if master_csv.exists() else success_count + failed_count
    skipped_count = max(0, total_count - success_count - failed_count)
    return {
        "total": int(total_count),
        "success": int(success_count),
        "failed": int(failed_count),
        "skipped": int(skipped_count),
        "successCsv": str(success_csv),
        "retryCsv": str(retry_csv),
        "masterCsv": str(master_csv),
        "successVideosDir": str(output_dir / "success_videos"),
    }


def run_job(config: dict[str, object]) -> None:
    input_path = Path(str(config["inputPath"]))
    output_dir = Path(str(config["outputDir"])).resolve()
    link_column = str(config.get("linkColumn", "")).strip()
    min_play_count = str(config.get("minPlayCount", "0")).strip() or "0"
    workers = str(config.get("workers", "4")).strip() or "4"
    limit = str(config.get("limit", "")).strip()
    dry_run = bool(config.get("dryRun", False))
    retry_failed = bool(config.get("retryFailed", False))
    build_package = bool(config.get("buildPackage", True))
    flat_videos = bool(config.get("flatVideos", True))

    set_state(batchStatus="Running", activeStep="download", summary=None)
    append_log("[INFO] Starting download pipeline")

    args = [
        sys.executable,
        str(PIPELINE_SCRIPT),
        "--input",
        str(input_path),
        "--output-dir",
        str(output_dir),
        "--min-play-count",
        min_play_count,
        "--workers",
        workers,
    ]
    if link_column:
        args += ["--link-column", link_column]
    if limit:
        args += ["--limit", limit]
    if retry_failed:
        args.append("--retry-failed")
    if dry_run:
        args.append("--dry-run")
    if flat_videos:
        args.append("--flat-videos")

    append_log("[CMD] " + " ".join(f'"{arg}"' if " " in arg else arg for arg in args))
    process = subprocess.Popen(
        args,
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert process.stdout is not None
    for line in process.stdout:
        append_log(line.rstrip())
    exit_code = process.wait()
    append_log(f"[INFO] Pipeline exit code: {exit_code}")

    if exit_code == 0 and build_package and not dry_run:
        set_state(activeStep="package")
        package_args = [
            sys.executable,
            str(PACKAGE_SCRIPT),
            "--success-csv",
            str(output_dir / "result" / "successful_videos.csv"),
            "--output-dir",
            str(output_dir / "success_videos"),
        ]
        append_log("[INFO] Building success_videos package")
        append_log("[CMD] " + " ".join(f'"{arg}"' if " " in arg else arg for arg in package_args))
        package = subprocess.Popen(
            package_args,
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert package.stdout is not None
        for line in package.stdout:
            append_log(line.rstrip())
        package_code = package.wait()
        append_log(f"[INFO] Package exit code: {package_code}")
        exit_code = package_code
    elif dry_run:
        append_log("[INFO] Package skipped: dry run")

    summary = result_summary(output_dir)
    set_state(
        batchStatus="Completed" if exit_code == 0 else "Failed",
        activeStep="review" if exit_code == 0 else "download",
        summary=summary,
        job={"exitCode": exit_code, "outputDir": str(output_dir), "finishedAt": time.time()},
    )


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/state":
            with STATE_LOCK:
                payload = dict(STATE)
            json_response(self, payload)
            return
        if parsed.path == "/api/open-output":
            with STATE_LOCK:
                summary = STATE.get("summary") or {}
            target = Path(str(summary.get("successVideosDir") or REPO_ROOT))
            if not target.exists():
                target = target.parent if target.parent.exists() else REPO_ROOT
            subprocess.Popen(["explorer.exe", str(target)])
            json_response(self, {"ok": True, "path": str(target)})
            return
        self.serve_static(parsed.path)

    def do_POST(self) -> None:
        try:
            if self.path == "/api/preview":
                self.handle_preview()
                return
            if self.path == "/api/validate-column":
                payload = read_json(self)
                preview = STATE.get("preview") or {}
                file_path = Path(str(preview.get("filePath") or payload.get("filePath") or ""))
                df = read_table(file_path)
                json_response(self, {"validation": validate_column(df, str(payload.get("column", "")))})
                return
            if self.path == "/api/start":
                payload = read_json(self)
                if int(payload.get("workers", 4)) > 8:
                    raise ValueError("Workers must be 8 or less.")
                set_state(batchStatus="Starting", logs=[], activeStep="download")
                thread = threading.Thread(target=run_job, args=(payload,), daemon=True)
                thread.start()
                json_response(self, {"ok": True})
                return
            json_response(self, {"error": "Not found"}, 404)
        except Exception as exc:
            append_log(f"[ERROR] {exc}")
            json_response(self, {"error": str(exc)}, 400)

    def handle_preview(self) -> None:
        content_type = self.headers.get("Content-Type", "")
        if content_type.startswith("multipart/form-data"):
            form = cgi.FieldStorage(fp=self.rfile, headers=self.headers, environ={"REQUEST_METHOD": "POST"})
            file_item = form["file"] if "file" in form else None
            path_item = form["path"].value if "path" in form else ""
            if file_item is not None and getattr(file_item, "filename", ""):
                UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
                filename = Path(file_item.filename).name
                target = UPLOAD_ROOT / f"{int(time.time())}_{filename}"
                with target.open("wb") as output:
                    shutil.copyfileobj(file_item.file, output)
                preview = table_preview(target)
            elif path_item:
                preview = table_preview(Path(path_item))
            else:
                raise ValueError("Choose a file or provide a local path.")
        else:
            payload = read_json(self)
            preview = table_preview(Path(str(payload.get("path", ""))))
        set_state(preview=preview, activeStep="map", batchStatus="Ready")
        json_response(self, {"preview": preview})

    def serve_static(self, request_path: str) -> None:
        relative = "index.html" if request_path in ("", "/") else unquote(request_path.lstrip("/"))
        target = (WEB_ROOT / relative).resolve()
        if WEB_ROOT.resolve() not in [target, *target.parents] or not target.exists() or not target.is_file():
            self.send_error(404)
            return
        data = target.read_bytes()
        mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        return


def main() -> None:
    port = int(os.environ.get("ECHOTIK_PACKAGER_PORT", "8765"))
    WORK_ROOT.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"EchoTik Video Packager running at {url}")
    if os.environ.get("ECHOTIK_PACKAGER_NO_BROWSER") != "1":
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    server.serve_forever()


if __name__ == "__main__":
    main()
