import fs from "node:fs/promises";
import { createRequire } from "node:module";
import path from "node:path";
import { pathToFileURL } from "node:url";

const DEFAULT_NODE_MODULES =
  "C:\\Users\\admin\\.cache\\codex-runtimes\\codex-primary-runtime\\dependencies\\node\\node_modules";

const COLUMNS = {
  unifiedVideoId: "\u7edf\u4e00\u89c6\u9891ID",
  originalLink: "\u539f\u59cb\u94fe\u63a5",
  title: "\u6807\u9898",
  creator: "\u8fbe\u4eba\u6635\u79f0",
  productName: "\u5546\u54c1\u540d\u79f0",
  publishTime: "\u53d1\u5e03\u65f6\u95f4",
  playCount: "\u64ad\u653e\u91cf",
  likeCount: "\u70b9\u8d5e\u6570",
  commentCount: "\u8bc4\u8bba\u6570",
  shareCount: "\u5206\u4eab\u6570",
  sourceFile: "\u6765\u6e90\u6587\u4ef6",
  sourceKeyword: "\u6765\u6e90\u5173\u952e\u8bcd",
  sourceLabel: "\u6765\u6e90\u6807\u7b7e",
  sourceTaskId: "\u6765\u6e90\u4efb\u52a1ID",
  sourceRowCount: "\u6765\u6e90\u6b21\u6570",
  downloadStatus: "\u4e0b\u8f7d\u72b6\u6001",
  localVideoPath: "\u672c\u5730\u89c6\u9891\u8def\u5f84",
  groupDir: "\u5206\u7ec4\u76ee\u5f55",
  errorReason: "\u9519\u8bef\u539f\u56e0",
};

const MANIFEST_COLUMNS = [
  ["package_sequence", "Package Sequence"],
  ["unified_video_id", "Unified Video ID"],
  ["original_url", "TikTok URL"],
  ["title", "Title"],
  ["creator", "Creator"],
  ["product_name", "Product Name"],
  ["publish_time", "Publish Time"],
  ["play_count", "Play Count"],
  ["like_count", "Like Count"],
  ["comment_count", "Comment Count"],
  ["share_count", "Share Count"],
  ["source_keyword", "Source Keyword"],
  ["source_label", "Source Label"],
  ["source_file", "Source File"],
  ["download_status", "Download Status"],
  ["package_item_dir", "Package Item Dir"],
  ["package_video_path", "Package Video Path"],
  ["package_metadata_json_path", "Package Metadata JSON Path"],
  ["package_metadata_csv_path", "Package Metadata CSV Path"],
  ["original_video_path", "Original Video Path"],
  ["original_group_dir", "Original Group Dir"],
  ["metadata_status", "Metadata Status"],
];

function parseArgs(argv) {
  const args = {};
  for (let index = 0; index < argv.length; index += 1) {
    const token = argv[index];
    if (!token.startsWith("--")) {
      continue;
    }
    const key = token.slice(2);
    const next = argv[index + 1];
    if (!next || next.startsWith("--")) {
      args[key] = "true";
    } else {
      args[key] = next;
      index += 1;
    }
  }
  if (!args["success-csv"]) {
    throw new Error("Missing --success-csv");
  }
  if (!args["output-dir"]) {
    const successCsv = path.resolve(args["success-csv"]);
    args["output-dir"] = path.join(path.dirname(path.dirname(successCsv)), "success_videos");
  }
  return args;
}

function parseCsv(text) {
  const rows = [];
  let row = [];
  let field = "";
  let quoted = false;
  const input = text.replace(/^\uFEFF/, "");
  for (let index = 0; index < input.length; index += 1) {
    const char = input[index];
    const next = input[index + 1];
    if (quoted) {
      if (char === '"' && next === '"') {
        field += '"';
        index += 1;
      } else if (char === '"') {
        quoted = false;
      } else {
        field += char;
      }
      continue;
    }
    if (char === '"') {
      quoted = true;
    } else if (char === ",") {
      row.push(field);
      field = "";
    } else if (char === "\r") {
      if (next === "\n") {
        index += 1;
      }
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
    } else if (char === "\n") {
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
    } else {
      field += char;
    }
  }
  if (field || row.length > 0) {
    row.push(field);
    rows.push(row);
  }
  const [headers, ...dataRows] = rows.filter((candidate) => candidate.some((value) => value !== ""));
  return dataRows.map((dataRow) => Object.fromEntries(headers.map((header, index) => [header, dataRow[index] || ""])));
}

function csvEscape(value) {
  const text = value === null || value === undefined ? "" : String(value);
  if (/[",\r\n]/.test(text)) {
    return `"${text.replaceAll('"', '""')}"`;
  }
  return text;
}

function toCsv(rows, columns = MANIFEST_COLUMNS) {
  const headers = columns.map(([, label]) => label);
  const keys = columns.map(([key]) => key);
  const lines = [headers.map(csvEscape).join(",")];
  for (const row of rows) {
    lines.push(keys.map((key) => csvEscape(row[key])).join(","));
  }
  return `\uFEFF${lines.join("\r\n")}\r\n`;
}

function safeName(value, fallback) {
  const text = String(value || fallback).trim().replace(/[<>:"/\\|?*\x00-\x1F]/g, "_");
  return text.slice(0, 160) || fallback;
}

async function exists(filePath) {
  try {
    await fs.access(filePath);
    return true;
  } catch {
    return false;
  }
}

async function copyIfExists(source, target) {
  if (!(await exists(source))) {
    return "";
  }
  await fs.copyFile(source, target);
  return path.resolve(target);
}

function successRecord(row) {
  const status = String(row[COLUMNS.downloadStatus] || "").trim().toLowerCase();
  const localPath = String(row[COLUMNS.localVideoPath] || "").trim();
  return status === "success" && localPath.toLowerCase().endsWith(".mp4");
}

async function packageRow(row, index, outputDir) {
  const originalVideoPath = path.resolve(String(row[COLUMNS.localVideoPath] || "").trim());
  const originalGroupDir = String(row[COLUMNS.groupDir] || path.dirname(originalVideoPath)).trim();
  if (!(await exists(originalVideoPath))) {
    throw new Error(`Missing video file: ${originalVideoPath}`);
  }

  const groupName = safeName(path.basename(originalGroupDir), `video_${String(index).padStart(3, "0")}`);
  const itemDir = path.join(outputDir, groupName);
  await fs.mkdir(itemDir, { recursive: true });

  const packageVideoPath = path.join(itemDir, path.basename(originalVideoPath));
  await fs.copyFile(originalVideoPath, packageVideoPath);

  const originalMetadataJson = path.join(originalGroupDir, "metadata.json");
  const originalMetadataCsv = path.join(originalGroupDir, "metadata.csv");
  const packageMetadataJson = await copyIfExists(originalMetadataJson, path.join(itemDir, "metadata.json"));
  const packageMetadataCsv = await copyIfExists(originalMetadataCsv, path.join(itemDir, "metadata.csv"));
  const metadataStatus = packageMetadataJson && packageMetadataCsv ? "complete" : "partial_or_missing";

  return {
    package_sequence: String(index).padStart(3, "0"),
    unified_video_id: row[COLUMNS.unifiedVideoId] || "",
    original_url: row[COLUMNS.originalLink] || "",
    title: row[COLUMNS.title] || "",
    creator: row[COLUMNS.creator] || "",
    product_name: row[COLUMNS.productName] || "",
    publish_time: row[COLUMNS.publishTime] || "",
    play_count: row[COLUMNS.playCount] || "",
    like_count: row[COLUMNS.likeCount] || "",
    comment_count: row[COLUMNS.commentCount] || "",
    share_count: row[COLUMNS.shareCount] || "",
    source_keyword: row[COLUMNS.sourceKeyword] || "",
    source_label: row[COLUMNS.sourceLabel] || "",
    source_file: row[COLUMNS.sourceFile] || "",
    download_status: row[COLUMNS.downloadStatus] || "",
    package_item_dir: path.resolve(itemDir),
    package_video_path: path.resolve(packageVideoPath),
    package_metadata_json_path: packageMetadataJson,
    package_metadata_csv_path: packageMetadataCsv,
    original_video_path: originalVideoPath,
    original_group_dir: path.resolve(originalGroupDir),
    metadata_status: metadataStatus,
  };
}

async function loadArtifactTool(args) {
  const roots = [args["node-modules"], process.env.WORKSPACE_NODE_MODULES, DEFAULT_NODE_MODULES].filter(Boolean);
  const require = createRequire(import.meta.url);
  for (const root of roots) {
    for (const base of [root, path.dirname(root)]) {
      try {
        const resolved = require.resolve("@oai/artifact-tool", { paths: [base] });
        return import(pathToFileURL(resolved).href);
      } catch {
        // Try the next candidate.
      }
    }
  }
  throw new Error("Could not resolve @oai/artifact-tool. Pass --node-modules or set WORKSPACE_NODE_MODULES.");
}

async function exportXlsx(csvText, xlsxPath, args) {
  const { SpreadsheetFile, Workbook } = await loadArtifactTool(args);
  const workbook = await Workbook.fromCSV(csvText.replace(/^\uFEFF/, ""), { sheetName: "Success Videos" });
  const output = await SpreadsheetFile.exportXlsx(workbook);
  await output.save(xlsxPath);
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const successCsv = path.resolve(args["success-csv"]);
  const outputDir = path.resolve(args["output-dir"]);
  await fs.mkdir(outputDir, { recursive: true });

  const sourceRows = parseCsv(await fs.readFile(successCsv, "utf8"));
  const selectedRows = sourceRows.filter(successRecord);
  const manifestRows = [];
  for (const [index, row] of selectedRows.entries()) {
    manifestRows.push(await packageRow(row, index + 1, outputDir));
  }

  const manifestCsvPath = path.join(outputDir, "success_video_manifest.csv");
  const manifestXlsxPath = path.join(outputDir, "success_video_manifest.xlsx");
  const manifestJsonPath = path.join(outputDir, "success_video_manifest.json");
  const csvText = toCsv(manifestRows);
  await fs.writeFile(manifestCsvPath, csvText, "utf8");
  await exportXlsx(csvText, manifestXlsxPath, args);
  await fs.writeFile(
    manifestJsonPath,
    `${JSON.stringify(
      {
        source_csv: successCsv,
        output_dir: outputDir,
        total_source_rows: sourceRows.length,
        packaged_rows: manifestRows.length,
        skipped_rows: sourceRows.length - selectedRows.length,
        items: manifestRows,
      },
      null,
      2,
    )}\n`,
    "utf8",
  );

  console.log(
    JSON.stringify(
      {
        sourceRows: sourceRows.length,
        packagedRows: manifestRows.length,
        outputDir,
        manifestCsvPath,
        manifestXlsxPath,
        manifestJsonPath,
      },
      null,
      2,
    ),
  );
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
