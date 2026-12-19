@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if not errorlevel 1 (
  python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul
  if not errorlevel 1 goto path_python
)
where py >nul 2>nul
if not errorlevel 1 (
  py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul
  if not errorlevel 1 goto launcher_python
)

set "NIGHTWAY_LOCAL_PYTHON="
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
  if exist "%%~fD\python.exe" (
    "%%~fD\python.exe" -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul
    if not errorlevel 1 (
      set "NIGHTWAY_LOCAL_PYTHON=%%~fD\python.exe"
      "%%~fD\python.exe" -c "import sys; sys.path.insert(0, 'scripts'); from run_demo import missing_dependencies; sys.exit(bool(missing_dependencies()))" >nul 2>nul
      if not errorlevel 1 goto local_python
    )
  )
)
if defined NIGHTWAY_LOCAL_PYTHON goto local_python
echo Python 3.10 or newer is required. Install Python and add it to PATH.
set "NIGHTWAY_EXIT=1"
goto finish

:path_python
python scripts\run_demo.py %*
goto capture_exit

:launcher_python
py -3 scripts\run_demo.py %*
goto capture_exit

:local_python
"%NIGHTWAY_LOCAL_PYTHON%" scripts\run_demo.py %*

:capture_exit
set "NIGHTWAY_EXIT=%errorlevel%"

:finish
if not "%NIGHTWAY_EXIT%"=="0" (
  echo.
  echo NightWay demo failed. Review the message above.
  pause
)
exit /b %NIGHTWAY_EXIT%
