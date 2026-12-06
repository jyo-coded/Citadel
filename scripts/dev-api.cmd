@echo off
rem Local development API server on http://127.0.0.1:8017 (reads backend\.env).
rem First time: cd backend, python -m venv .venv, .venv\Scripts\pip install -e ".[dev]"
cd /d "%~dp0..\backend"
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8017
