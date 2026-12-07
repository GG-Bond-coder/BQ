@echo off
setlocal DisableDelayedExpansion
set "GUI_PY=%PERSONAL_QUANT_GUI_PYTHON%"
if not defined GUI_PY set "GUI_PY=D:\veighna_studio\python.exe"
if not exist "%GUI_PY%" (
  echo BILLIONAIRE QUANT: Python was not found.
  echo Set PERSONAL_QUANT_GUI_PYTHON to a Python interpreter with PySide6.
  echo Checked: "%GUI_PY%"
  if not "%~1"=="--check" pause
  exit /b 1
)
pushd "%~dp0"
if errorlevel 1 exit /b 1
set "PYTHONUTF8=1"
"%GUI_PY%" "%~dp0scripts\launch_gui.py" %*
set "RESULT=%ERRORLEVEL%"
popd
if "%~1"=="--check" exit /b %RESULT%
echo.
echo BILLIONAIRE QUANT exit status: %RESULT%
if not "%RESULT%"=="0" echo See local\gui\launch-error.log for details.
pause
exit /b %RESULT%
