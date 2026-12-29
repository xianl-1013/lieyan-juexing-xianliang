@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "python_bin=python"
if exist ".venv\Scripts\python.exe" set "python_bin=%CD%\.venv\Scripts\python.exe"
"%python_bin%" "local_server\start_admin.py"
set "result=%ERRORLEVEL%"
if not "%result%"=="0" pause
popd
exit /b %result%
