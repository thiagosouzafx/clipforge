@echo off
rem Launcher do ClipForge (Windows): usa o Python da .venv, de qualquer pasta.
setlocal
set "CLIPFORGE_HOME=%~dp0"
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
set "PYTHONIOENCODING=utf-8"
"%~dp0.venv\Scripts\python.exe" -m clipforge.cli %*
exit /b %ERRORLEVEL%
