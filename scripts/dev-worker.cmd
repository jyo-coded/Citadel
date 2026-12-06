@echo off
rem Local development worker: jobs, scheduler, evaluation with Ollama (reads backend\.env).
cd /d "%~dp0..\backend"
".venv\Scripts\python.exe" -m app.worker.main
