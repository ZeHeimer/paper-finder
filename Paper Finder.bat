@echo off
chcp 65001 >nul
set PYTHONDONTWRITEBYTECODE=1
python "%~dp0paper_finder.py" %*
pause
