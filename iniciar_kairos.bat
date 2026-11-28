@echo off
title K.A.I.R.O.S. — Assistente Autonomo
cd /d "%~dp0"
if not exist ".env" copy ".env.example" ".env" >nul
echo Iniciando K.A.I.R.O.S. em http://127.0.0.1:8765 ...
start "" "http://127.0.0.1:8765"
".\.venv\Scripts\python.exe" run.py
pause
