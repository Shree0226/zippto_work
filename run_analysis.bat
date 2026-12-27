@echo off
cd /d "%~dp0"
python -m pip install -r requirements.txt
python analysis\build_analysis.py
pause
