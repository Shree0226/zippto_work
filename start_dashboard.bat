@echo off
cd /d "%~dp0frontend"
start http://localhost:8000
python -m http.server 8000
