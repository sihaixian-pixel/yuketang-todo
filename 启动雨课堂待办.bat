@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
  start "" ".venv\Scripts\pythonw.exe" -m yuketang_todo.cli serve
) else (
  uv run yuketang-todo serve
)
