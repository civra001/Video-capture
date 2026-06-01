Set-StrictMode -Version 3.0
$ErrorActionPreference = "Stop"

$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$distRoot = Join-Path $repoRoot "dist"
$packageRoot = Join-Path $distRoot "EchoTikVideoPackager"
$zipPath = Join-Path $distRoot "EchoTikVideoPackager.zip"

if (Test-Path -LiteralPath $packageRoot) {
    Remove-Item -LiteralPath $packageRoot -Recurse -Force
}
if (Test-Path -LiteralPath $zipPath) {
    Remove-Item -LiteralPath $zipPath -Force
}

New-Item -ItemType Directory -Path $packageRoot | Out-Null
New-Item -ItemType Directory -Path (Join-Path $packageRoot "tools") | Out-Null

$files = @(
    "fastmoss_video_library_pipeline.py",
    "requirements.txt",
    "README.md",
    "start_echotik_video_packager.cmd",
    "start_echotik_video_packager_web.cmd"
)

foreach ($file in $files) {
    Copy-Item -LiteralPath (Join-Path $repoRoot $file) -Destination (Join-Path $packageRoot $file) -Force
}

Copy-Item -LiteralPath (Join-Path $repoRoot "src") -Destination (Join-Path $packageRoot "src") -Recurse -Force
Copy-Item -LiteralPath (Join-Path $repoRoot ".venv") -Destination (Join-Path $packageRoot ".venv") -Recurse -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "tools\fastmoss_download_ui.ps1") -Destination (Join-Path $packageRoot "tools\fastmoss_download_ui.ps1") -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "tools\build_success_video_package.py") -Destination (Join-Path $packageRoot "tools\build_success_video_package.py") -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "tools\echotik_video_packager_web.py") -Destination (Join-Path $packageRoot "tools\echotik_video_packager_web.py") -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "tools\web_ui") -Destination (Join-Path $packageRoot "tools\web_ui") -Recurse -Force

$launcher = @"
@echo off
setlocal
cd /d "%~dp0"
".venv\Scripts\python.exe" "tools\echotik_video_packager_web.py"
endlocal
"@
Set-Content -LiteralPath (Join-Path $packageRoot "EchoTik Video Packager.cmd") -Value $launcher -Encoding ASCII

$legacyLauncher = @"
@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\fastmoss_download_ui.ps1"
endlocal
"@
Set-Content -LiteralPath (Join-Path $packageRoot "EchoTik Video Packager Legacy WinForms.cmd") -Value $legacyLauncher -Encoding ASCII

$packageReadme = @"
# EchoTik Video Packager Portable

Double-click:

EchoTik Video Packager.cmd

This portable package contains its own Python virtual environment and does not
require Node.js. The default launcher starts a local Web UI at 127.0.0.1 and
opens it in your browser. It does not include historical run logs, downloaded
videos, or source export files.

If the browser UI cannot open, use:

EchoTik Video Packager Legacy WinForms.cmd

Recommended first run:

1. Choose one EchoTik .xlsx or .csv file.
2. Set Limit to 3.
3. Keep Workers at 4 or lower.
4. Keep "Build success_videos package after download" enabled.
5. Start download.

Outputs are written under the selected output folder:

result/
success_videos/
success_videos/videos/
"@
Set-Content -LiteralPath (Join-Path $packageRoot "README_PORTABLE.md") -Value $packageReadme -Encoding UTF8

Compress-Archive -LiteralPath $packageRoot -DestinationPath $zipPath -Force

Write-Host "Portable package created:"
Write-Host $packageRoot
Write-Host "Zip created:"
Write-Host $zipPath
