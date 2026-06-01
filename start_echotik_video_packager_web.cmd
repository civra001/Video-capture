@echo off
setlocal
cd /d "%~dp0"
".venv\Scripts\python.exe" "tools\echotik_video_packager_web.py"
endlocal
