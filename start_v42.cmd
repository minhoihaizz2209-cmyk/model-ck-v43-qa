@echo off
rem Bam dup de khoi dong model-ck V4.2 (backend, worker) va mo dashboard.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0START_V42.ps1" %*
pause
