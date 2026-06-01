const state = {
  preview: null,
  activeStep: "import",
};

const titles = {
  import: ["Data Ingestion", "Import target .xlsx or .csv files."],
  map: ["Step 2: Map Columns", "Map imported columns to the required system fields."],
  download: ["Download", "Configure output and run the local batch pipeline."],
  review: ["Batch Results Summary", "Review processing outcomes before final packaging."],
  package: ["Package Success Videos", "Open the clean success_videos handoff folder."],
};

function $(id) {
  return document.getElementById(id);
}

function setStep(step) {
  state.activeStep = step;
  document.querySelectorAll(".screen").forEach((screen) => screen.classList.toggle("active", screen.id === step));
  document.querySelectorAll(".nav-item").forEach((item) => item.classList.toggle("active", item.dataset.step === step));
  $("pageTitle").textContent = titles[step][0];
  $("pageSubtitle").textContent = titles[step][1];
}

function renderPreview(preview) {
  state.preview = preview;
  $("fileMeta").innerHTML = `
    <dt>Filename</dt><dd>${escapeHtml(preview.fileName)}</dd>
    <dt>Total rows</dt><dd>${preview.totalRows}</dd>
    <dt>Selected URL column</dt><dd>${escapeHtml(preview.selectedLinkColumn || "-")}</dd>
  `;
  const table = $("previewTable");
  const columns = preview.columns.slice(0, 8);
  table.innerHTML = `
    <thead><tr>${columns.map((column) => `<th>${escapeHtml(column)}</th>`).join("")}</tr></thead>
    <tbody>
      ${preview.previewRows.map((row) => `<tr>${columns.map((column) => `<td title="${escapeAttr(row[column] || "")}">${escapeHtml(row[column] || "")}</td>`).join("")}</tr>`).join("")}
    </tbody>
  `;
  const select = $("linkColumn");
  select.innerHTML = preview.columns.map((column) => `<option value="${escapeAttr(column)}">${escapeHtml(column)}</option>`).join("");
  if (preview.selectedLinkColumn) {
    select.value = preview.selectedLinkColumn;
  }
  $("outputDir").value = defaultOutputDir(preview.fileName);
  renderValidation(preview.validation);
  setStep("map");
}

function renderValidation(validation) {
  $("validUrls").textContent = validation.validUrls || 0;
  $("emptyRows").textContent = validation.emptyRows || 0;
  $("duplicateUrls").textContent = validation.duplicateUrls || 0;
  $("unsupportedRows").textContent = validation.unsupportedRows || 0;
}

function defaultOutputDir(fileName) {
  const stem = (fileName || "echotik_batch").replace(/\.[^.]+$/, "").replace(/[^a-zA-Z0-9_-]+/g, "_");
  return `video_library\\${stem}`;
}

async function refreshState() {
  const response = await fetch("/api/state");
  const payload = await response.json();
  $("batchStatus").textContent = payload.batchStatus || "Idle";
  if (payload.logs) {
    $("logBox").textContent = payload.logs.join("\n");
    $("logBox").scrollTop = $("logBox").scrollHeight;
  }
  if (payload.summary) {
    renderSummary(payload.summary);
  }
  if (
    payload.activeStep &&
    payload.activeStep !== state.activeStep &&
    ["Starting", "Running"].includes(payload.batchStatus || "")
  ) {
    setStep(payload.activeStep);
  }
}

function renderSummary(summary) {
  $("successCount").textContent = summary.success || 0;
  $("failedCount").textContent = summary.failed || 0;
  $("skippedCount").textContent = summary.skipped || 0;
  $("resultPaths").innerHTML = `
    <div>Master: ${escapeHtml(summary.masterCsv || "")}</div>
    <div>Successful: ${escapeHtml(summary.successCsv || "")}</div>
    <div>Retry failed: ${escapeHtml(summary.retryCsv || "")}</div>
    <div>Package: ${escapeHtml(summary.successVideosDir || "")}</div>
  `;
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[char]));
}

function escapeAttr(value) {
  return escapeHtml(value).replace(/`/g, "&#96;");
}

document.querySelectorAll(".nav-item").forEach((button) => {
  button.addEventListener("click", () => setStep(button.dataset.step));
});
document.querySelectorAll("[data-jump]").forEach((button) => {
  button.addEventListener("click", () => setStep(button.dataset.jump));
});

$("previewForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData();
  const file = $("fileInput").files[0];
  if (file) {
    form.append("file", file);
  }
  form.append("path", $("manualPath").value);
  const response = await fetch("/api/preview", { method: "POST", body: form });
  const payload = await response.json();
  if (!response.ok) {
    alert(payload.error || "Import failed");
    return;
  }
  renderPreview(payload.preview);
});

$("linkColumn").addEventListener("change", async () => {
  const response = await fetch("/api/validate-column", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ column: $("linkColumn").value }),
  });
  const payload = await response.json();
  if (response.ok) {
    renderValidation(payload.validation);
  }
});

$("confirmMapping").addEventListener("click", () => setStep("download"));

$("startJob").addEventListener("click", async () => {
  if (!state.preview) {
    alert("Import a table first.");
    setStep("import");
    return;
  }
  const payload = {
    inputPath: state.preview.filePath,
    outputDir: $("outputDir").value,
    linkColumn: $("linkColumn").value,
    workers: Number($("workers").value || 4),
    limit: $("limit").value,
    minPlayCount: $("minPlayCount").value || "0",
    flatVideos: $("flatVideos").checked,
    retryFailed: $("retryFailed").checked,
    dryRun: $("dryRun").checked,
    buildPackage: $("buildPackage").checked,
  };
  const response = await fetch("/api/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const result = await response.json();
  if (!response.ok) {
    alert(result.error || "Start failed");
    return;
  }
  setStep("download");
});

async function openOutput() {
  await fetch("/api/open-output");
}

$("openOutput").addEventListener("click", openOutput);
$("openOutputSide").addEventListener("click", openOutput);
$("openPackage").addEventListener("click", openOutput);

setInterval(refreshState, 1000);
refreshState();
