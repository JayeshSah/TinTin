@echo off
setlocal
set "ROOT=%~dp0"
if defined TINTIN_PYTHON (set "PY=%TINTIN_PYTHON%") else set "PY=%ROOT%.venv\Scripts\python.exe"
if not exist "%PY%" goto missing
if not exist "%ROOT%jarvis.py" goto missing
if not exist "%ROOT%settings.py" goto missing
cd /d "%ROOT%" || goto missing
rem A stale legacy preference is harmless only with the verified disabled idle lifecycle.
"%PY%" -B -c "import settings,sys,jarvis; sys.exit(1 if settings.load()['listen'] and getattr(jarvis,'IDLE_WAKE_LIFECYCLE_VERIFIED',True) is not False else 0)"
if errorlevel 1 goto failed
if /i "%~1"=="--check" (
  echo TinTin source preflight passed. No app, call or audio started.
  exit /b 0
)
set "TINTIN_MARK3_AUDIO_TEST="
if /i "%~1"=="--live" set "TINTIN_MARK3_AUDIO_TEST=1"
set "TINTIN_MARK3_KITTEN_VISUAL_APPROVED=1"
set "TINTIN_MARK3_KITTEN_SESSION=companion"
set "TINTIN_MARK3_ANIMATION_DRAFT=0"
"%PY%" -B -c "from jarvis import run; run()"
if errorlevel 1 goto failed
exit /b 0
:missing
echo TinTin source or Python is missing. Create .venv or set TINTIN_PYTHON; see README.
:failed
if /i "%~1"=="--check" exit /b 1
pause
exit /b 1
